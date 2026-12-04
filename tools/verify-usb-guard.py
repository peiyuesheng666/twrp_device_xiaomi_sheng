#!/usr/bin/env python3
"""Exercise every guarded USB mode and the physical-role notification loop.

Temporary files emulate configfs/sysfs; this does not test a controller or PHY.
"""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_startup(tree, action_list):
    startup = [a for a in action_list if any('--start-connected-device' in c for c in a['commands'])]
    assert len(startup) == 1 and startup[0]['condition'] == 'property:sys.sheng303.hardware.ready=1'
    assert not any(c[0] == 'write' and c[1].endswith('/mode')
                   for a in action_list for c in a['commands']), 'Unconditional role override remains'
    results = []
    for case in ['connected', 'custom_platform', 'not_ready', 'host', 'device',
                 'unplugged', 'typec_host', 'missing_typec', 'role_changed']:
        with tempfile.TemporaryDirectory(prefix='sheng-startup-') as folder:
            root = Path(folder)
            role = root / 'sys/class/usb_role/a600000.ssusb-role-switch/role'
            role.parent.mkdir(parents=True)
            initial_role = case if case in ['host', 'device'] else 'none'
            role.write_text(initial_role)
            online = root / 'sys/class/power_supply/usb/online'
            online.parent.mkdir(parents=True)
            online.write_text('0' if case == 'unplugged' else '1')
            data_role = root / 'sys/class/typec/port0/data_role'
            data_role.parent.mkdir(parents=True)
            if case != 'missing_typec':
                data_role.write_text('[host] device' if case == 'typec_host' else 'host [device]')
            platform = 'custom.ssusb' if case == 'custom_platform' else 'a600000.ssusb'
            mode = root / ('sys/bus/platform/devices/' + platform + '/mode')
            mode.parent.mkdir(parents=True)
            mode.write_text('untouched')
            mockbin = root / 'bin'
            mockbin.mkdir()
            getter = mockbin / 'getprop'
            getter.write_text('#!/bin/sh\ncase "$1" in\n'
                              'sys.sheng303.hardware.ready) printf "%s" "$MOCK_READY" ;;\n'
                              'ro.boot.usb.dwc3_msm)\n'
                              '  if [ "$MOCK_CASE" = role_changed ]; then printf host > "$MOCK_ROLE"; fi\n'
                              '  printf "%s" "$MOCK_PLATFORM" ;;\n'
                              'esac\n')
            getter.chmod(0o755)
            binder = root / 'binder.sh'
            binder.write_text((tree / 'scripts/sheng303-usb-mtp.sh').read_text()
                              .replace('/sys/', str(root) + '/sys/'))
            env = dict(os.environ, PATH=str(mockbin) + ':' + os.environ['PATH'],
                       MOCK_READY='0' if case == 'not_ready' else '1',
                       MOCK_PLATFORM=platform if case == 'custom_platform' else '',
                       MOCK_CASE=case, MOCK_ROLE=str(role))
            result = subprocess.run(['bash', str(binder), '--start-connected-device'],
                                    env=env, capture_output=True, text=True)
            assert result.returncode == 0, (case, result.stderr)
            assert mode.read_text() == ('peripheral' if case in ['connected', 'custom_platform'] else 'untouched'), case
            results.append(case)
    return results


def verify_adbd_roles(action_list):
    """Replay actual init service actions for OTG and computer reconnects."""
    cases = []
    for role in ['host', 'none', 'device']:
        for mode in ['adb', 'mtp,adb', 'none', 'fastboot']:
            props = {'sys.sheng.usb.role': role, 'sys.usb.config': mode,
                     'sys.usb.configfs': '1', 'init.svc.adbd': 'running',
                     'sys.usb.ffs.ready': '1'}
            for event in ['sys.sheng.usb.role', 'init.svc.adbd']:
                commands = []
                lifecycle = []
                for action in action_list:
                    terms = action['condition'].split(' && ')
                    if not any(t.startswith('property:' + event + '=') for t in terms):
                        continue
                    if all(t.startswith('property:') and
                           props.get(t[9:].split('=', 1)[0]) == t.split('=', 1)[1]
                           for t in terms):
                        lifecycle.extend(action['commands'])
                        commands.extend(c for c in action['commands']
                                        if c in [['start', 'adbd'], ['stop', 'adbd']])
                if role == 'host':
                    assert commands and all(c == ['stop', 'adbd'] for c in commands), (role, mode, event)
                    # Invalidate the old descriptors before stopping the service;
                    # MTP can reopen its endpoints while adbd is still stopped.
                    for index, command in enumerate(lifecycle):
                        if command == ['stop', 'adbd']:
                            assert ['setprop', 'sys.usb.ffs.ready', '0'] in lifecycle[:index], (role, mode, event, lifecycle)
                elif role == 'device' and mode in ['adb', 'mtp,adb'] and event == 'sys.sheng.usb.role':
                    assert commands == [['start', 'adbd']], (role, mode, commands)
                else:
                    assert not commands, (role, mode, event, commands)
                cases.append(role + ':' + mode + ':' + event)
    stopped = [a for a in action_list if a['condition'] == 'property:init.svc.adbd=stopped']
    assert any(['setprop', 'sys.usb.ffs.ready', '0'] in a['commands'] for a in stopped), 'adbd exit leaves stale FunctionFS readiness'
    return cases


def verify(tree, source):
    boot = load(tree / 'tools/verify_usb_boot_order.py', 'usb_boot')
    patcher = load(tree / 'tools/apply-usb-guard.py', 'usb_patch')
    core = source / 'bootable/recovery/etc/init.rc'
    for line in (tree / 'recovery/root/init.recovery.usb.rc').read_text().splitlines():
        if line.strip().startswith('restart_period '):
            assert int(line.split()[1]) >= 5, 'Android 12 init requires restart_period >= 5'
    assert patcher.patch(core.read_text()) == core.read_text(), 'Guard patch missing or not idempotent'
    action_list = boot.actions(core) + boot.actions(tree / 'recovery/root/init.recovery.usb.rc')
    startup_results = verify_startup(tree, action_list)
    adbd_role_results = verify_adbd_roles(action_list)
    for mode in ['adb', 'sideload', 'fastboot', 'mtp,adb']:
        candidates = [a for a in action_list
                      if f'property:sys.usb.config={mode}' in a['condition'].split(' && ')
                      and 'property:sys.usb.configfs=1' in a['condition'].split(' && ')]
        binding = [a for a in candidates if any('sheng303-usb-mtp' in ' '.join(c) for c in a['commands'])]
        assert len(binding) == 2, (mode, binding)
        assert any('sys.sheng.usb.role=device' in a['condition'] for a in binding), mode
        assert all(not any(c[0] in ['write', 'symlink'] for c in a['commands']) for a in binding), mode
    # The only remaining core UDC write is the upstream explicit disconnect.
    assert [c for a in boot.actions(core) for c in a['commands']
            if c[:2] == ['write', '/config/usb_gadget/g1/UDC']] == [
                ['write', '/config/usb_gadget/g1/UDC', 'none']]
    source_text = (tree / 'scripts/sheng303-usb-mtp.sh').read_text()
    results = []
    cases = ['fresh', 'bound', 'relative', 'wrong_link', 'foreign_binding',
             'host', 'none', 'ffs_not_ready', 'configfs_disabled', 'mtp_not_ready',
             'role_changed', 'mode_changed', 'concurrent', 'stale_second_link']
    for mode in ['adb', 'sideload', 'fastboot', 'mtp,adb']:
        first = 'mtp' if mode == 'mtp,adb' else 'fastboot' if mode == 'fastboot' else 'adb'
        for case in cases:
            with tempfile.TemporaryDirectory(prefix='sheng-guard-') as folder:
                root = Path(folder)
                gadget = root / 'config/usb_gadget/g1'
                config = gadget / 'configs/b.1'
                (config / 'strings/0x409').mkdir(parents=True)
                for function in ['adb', 'mtp', 'fastboot']:
                    (gadget / ('functions/ffs.' + function)).mkdir(parents=True)
                role = root / 'sys/class/usb_role/a600000.ssusb-role-switch/role'
                role.parent.mkdir(parents=True)
                role.write_text(case if case in ['host', 'none'] else 'device')
                (root / 'tmp').mkdir()
                lock = root / 'tmp/sheng303-usb-mtp.lock'
                held_lock = None
                if case == 'concurrent':
                    held_lock = lock.open('w')
                    fcntl.flock(held_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                props = root / 'props'
                props.mkdir()
                values = {'sys.usb.controller': 'a600000.dwc3', 'sys.usb.config': mode,
                          'sys.usb.configfs': '0' if case == 'configfs_disabled' else '1',
                          'sys.usb.ffs.ready': '0' if case == 'ffs_not_ready' else '1',
                          'sys.usb.ffs.mtp.ready': '0' if case == 'mtp_not_ready' else '1',
                          'sys.usb.state': 'before'}
                for key, value in values.items():
                    (props / key).write_text(value)
                udc = gadget / 'UDC'
                bound = 'a600000.dwc3' if case == 'bound' else 'other' if case == 'foreign_binding' else ''
                udc.write_text(bound)
                before = udc.stat().st_mtime_ns
                for name in ['idVendor', 'idProduct']:
                    (gadget / name).write_text('untouched')
                if case in ['bound', 'relative', 'wrong_link', 'stale_second_link']:
                    functions = [('f1', first)]
                    if mode == 'mtp,adb':
                        functions.append(('f2', 'adb'))
                    elif case == 'stale_second_link':
                        functions.append(('f2', 'mtp'))
                    for name, function in functions:
                        if case == 'wrong_link' and name == 'f1':
                            function = 'fastboot' if first != 'fastboot' else 'adb'
                        target = gadget / ('functions/ffs.' + function)
                        (config / name).symlink_to(os.path.relpath(target, config))
                script = source_text.replace('/config/', str(root) + '/config/').replace('/sys/', str(root) + '/sys/').replace('/tmp/sheng303', str(root) + '/tmp/sheng303')
                (root / 'binder.sh').write_text(script)
                mockbin = root / 'bin'
                mockbin.mkdir()
                commands = {
                    'getprop': '#!/bin/sh\ncat "$MOCK_PROPS/$1"\n',
                    'setprop': '#!/bin/sh\nprintf "%s" "$2" > "$MOCK_PROPS/$1"\n',
                    'ln': '#!/bin/sh\n/bin/ln "$@" || exit 1\n'
                          'if [ "$MOCK_CASE" = role_changed ]; then printf host > "$MOCK_ROLE"; fi\n'
                          'if [ "$MOCK_CASE" = mode_changed ]; then printf none > "$MOCK_PROPS/sys.usb.config"; fi\n',
                }
                for name, command in commands.items():
                    path = mockbin / name
                    path.write_text(command)
                    path.chmod(0o755)
                env = dict(os.environ, PATH=str(mockbin) + ':' + os.environ['PATH'],
                           MOCK_PROPS=str(props), MOCK_ROLE=str(role), MOCK_CASE=case)
                result = subprocess.run(['bash', str(root / 'binder.sh')], env=env, capture_output=True, text=True)
                fail = case in ['wrong_link', 'foreign_binding'] or (case == 'stale_second_link' and mode != 'mtp,adb')
                assert result.returncode == int(fail), (mode, case, result.stderr)
                bind = case in ['fresh', 'relative'] or (case == 'mtp_not_ready' and mode != 'mtp,adb') or (case == 'stale_second_link' and mode == 'mtp,adb')
                success = bind or case == 'bound'
                assert udc.read_text() == ('a600000.dwc3' if bind else bound), (mode, case)
                if not bind:
                    assert udc.stat().st_mtime_ns == before, (mode, case, 'rebound')
                assert (props / 'sys.usb.state').read_text() == (mode if success else 'before'), (mode, case)
                if bind:
                    assert (config / 'f1').resolve() == gadget / ('functions/ffs.' + first)
                    assert (gadget / 'idProduct').read_text() == ('0x4EE2' if mode == 'mtp,adb' else '0x4EE0' if mode == 'fastboot' else '0xD001')
                    if mode == 'mtp,adb':
                        assert (config / 'f2').resolve() == gadget / 'functions/ffs.adb'
                    else:
                        assert not (config / 'f2').exists()
                if case in ['bound', 'host', 'none', 'ffs_not_ready', 'configfs_disabled', 'foreign_binding', 'concurrent']:
                    assert (gadget / 'idVendor').read_text() == 'untouched', (mode, case)
                if held_lock:
                    held_lock.close()
                with lock.open('a') as released:
                    fcntl.flock(released, fcntl.LOCK_EX | fcntl.LOCK_NB)
                results.append(mode + ':' + case)
    # Execute the real role loop through none -> host -> device. A late role
    # change must notify init even when all FFS-ready properties were set earlier.
    with tempfile.TemporaryDirectory(prefix='sheng-role-') as folder:
        root = Path(folder)
        role = root / 'role'
        output = root / 'events'
        role.write_text('none\n')
        setter = root / 'setprop'
        setter.write_text('#!/bin/sh\nprintf "%s %s\\n" "$1" "$2" >> "$MOCK_EVENTS"\n')
        setter.chmod(0o755)
        watcher = root / 'watch.sh'
        watcher.write_text((tree / 'scripts/sheng303-usb-role.sh').read_text().replace('/sys/class/usb_role/a600000.ssusb-role-switch/role', str(role)))
        env = dict(os.environ, PATH=str(root) + ':' + os.environ['PATH'], MOCK_EVENTS=str(output))
        process = subprocess.Popen(['bash', str(watcher)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            for value in ['none', 'host', 'device', 'none', 'device']:
                role.write_text(value + '\n')
                deadline = time.monotonic() + 5
                while not output.exists() or output.read_text().splitlines()[-1:] != ['sys.sheng.usb.role ' + value]:
                    assert time.monotonic() < deadline, value
                    time.sleep(0.02)
            time.sleep(0.45)
            assert output.read_text().splitlines() == ['sys.sheng.usb.role ' + value for value in ['none', 'host', 'device', 'none', 'device']]
        finally:
            process.terminate()
            process.communicate(timeout=5)
    return {'guard_cases_passed': results, 'startup_cases_passed': startup_results,
            'adbd_role_cases_passed': adbd_role_results,
            'role_transition_loop_passed': True,
            'core_binding_actions_replaced': True, 'physical_usb_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--tree', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--source', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.tree, args.source), indent=2))
