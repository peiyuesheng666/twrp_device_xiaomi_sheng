#!/usr/bin/env python3
"""Exercise the actual USB binder against temporary sysfs/configfs files."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile


def verify(tree):
    source = (tree / 'scripts/sheng303-usb-mtp.sh').read_text()
    rc = (tree / 'recovery/root/init.recovery.usb.rc').read_text()
    trigger = rc[rc.index('on property:sys.usb.ffs.ready=1'):]
    assert 'exec_background u:r:recovery:s0 root root -- /system/bin/sh /system/bin/sheng303-usb-mtp' in trigger
    assert 'write /config/usb_gadget/g1/UDC' not in trigger
    assert 'scripts/sheng303-usb-mtp.sh:recovery/root/system/bin/sheng303-usb-mtp' in (tree / 'device.mk').read_text()
    results = []
    for case in ['fresh_device', 'already_bound', 'already_bound_relative_links',
                 'existing_relative_links', 'wrong_function_link', 'host', 'disconnected',
                 'unsupported_mode', 'ffs_not_ready', 'foreign_binding',
                 'role_changed_before_bind', 'concurrent_helper']:
        with tempfile.TemporaryDirectory(prefix='sheng-usb-') as folder:
            root = Path(folder)
            gadget = root / 'config/usb_gadget/g1'
            config = gadget / 'configs/b.1'
            (config / 'strings/0x409').mkdir(parents=True)
            (gadget / 'functions/ffs.mtp').mkdir(parents=True)
            (gadget / 'functions/ffs.adb').mkdir(parents=True)
            role = root / 'sys/class/usb_role/a600000.ssusb-role-switch/role'
            role.parent.mkdir(parents=True)
            role.write_text('host' if case == 'host' else 'none' if case == 'disconnected' else 'device')
            (root / 'tmp').mkdir()
            lock = root / 'tmp/sheng303-usb-mtp.lock'
            held_lock = None
            if case == 'concurrent_helper':
                held_lock = lock.open('w')
                fcntl.flock(held_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            props = root / 'props'
            props.mkdir()
            values = {'sys.usb.controller': 'a600000.dwc3',
                      'sys.usb.config': 'charging' if case == 'unsupported_mode' else 'mtp,adb',
                      'sys.usb.configfs': '1', 'sys.usb.ffs.ready': '1',
                      'sys.usb.ffs.mtp.ready': '0' if case == 'ffs_not_ready' else '1',
                      'sys.usb.state': 'before'}
            for key, value in values.items():
                (props / key).write_text(value)
            bound = 'a600000.dwc3' if case in ['already_bound', 'already_bound_relative_links'] else 'another.controller' if case == 'foreign_binding' else ''
            udc = gadget / 'UDC'
            udc.write_text(bound)
            for path in [gadget / 'idVendor', gadget / 'idProduct', config / 'strings/0x409/configuration']:
                path.write_text('untouched')
            if case in ['already_bound', 'already_bound_relative_links', 'existing_relative_links', 'wrong_function_link']:
                for name, function in [('f1', 'ffs.mtp'), ('f2', 'ffs.adb')]:
                    target = gadget / 'functions' / function
                    if case == 'wrong_function_link' and name == 'f1':
                        target = gadget / 'functions/ffs.adb'
                    (config / name).symlink_to(target if case == 'already_bound' else os.path.relpath(target, config))
            before = udc.stat().st_mtime_ns
            script = source.replace('/config/', str(root) + '/config/').replace('/sys/', str(root) + '/sys/').replace('/tmp/sheng303', str(root) + '/tmp/sheng303')
            (root / 'binder.sh').write_text(script)
            mockbin = root / 'bin'
            mockbin.mkdir()
            commands = {
                'getprop': '#!/bin/sh\ncat "$MOCK_PROPS/$1"\n',
                'setprop': '#!/bin/sh\nprintf "%s" "$2" > "$MOCK_PROPS/$1"\n',
                'ln': '#!/bin/sh\n/bin/ln "$@" || exit 1\nif [ "$MOCK_FLIP_ROLE" = 1 ] && [ "${3##*/}" = f2 ]; then printf host > "$MOCK_ROLE"; fi\n',
            }
            for name, command in commands.items():
                path = mockbin / name
                path.write_text(command)
                path.chmod(0o755)
            env = dict(os.environ, PATH=str(mockbin) + ':' + os.environ['PATH'],
                       MOCK_PROPS=str(props), MOCK_ROLE=str(role),
                       MOCK_FLIP_ROLE='1' if case == 'role_changed_before_bind' else '0')
            result = subprocess.run(['bash', str(root / 'binder.sh')], env=env, capture_output=True, text=True)
            assert result.returncode == (1 if case in ['foreign_binding', 'wrong_function_link'] else 0), (case, result.stderr)
            if case in ['fresh_device', 'existing_relative_links']:
                assert udc.read_text().strip() == 'a600000.dwc3'
                assert (props / 'sys.usb.state').read_text() == 'mtp,adb'
                assert (config / 'f1').resolve() == gadget / 'functions/ffs.mtp'
                assert (config / 'f2').resolve() == gadget / 'functions/ffs.adb'
            else:
                assert udc.read_text() == bound and udc.stat().st_mtime_ns == before, case
                assert (props / 'sys.usb.state').read_text() == ('mtp,adb' if case in ['already_bound', 'already_bound_relative_links'] else 'before'), case
            if case in ['already_bound', 'already_bound_relative_links', 'host', 'disconnected', 'unsupported_mode', 'ffs_not_ready', 'foreign_binding', 'concurrent_helper']:
                assert (gadget / 'idVendor').read_text() == 'untouched', case
            if held_lock:
                held_lock.close()
            # The lock inode remains, but the kernel releases its lock on exit.
            with lock.open('a') as released:
                fcntl.flock(released, fcntl.LOCK_EX | fcntl.LOCK_NB)
            results.append(case)
    return {'actual_binder_cases_passed': results, 'physical_usb3_negotiation_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--tree', type=Path, default=Path(__file__).resolve().parent.parent)
    print(json.dumps(verify(parser.parse_args().tree), indent=2))
