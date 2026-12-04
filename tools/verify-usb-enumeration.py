#!/usr/bin/env python3
"""Exercise the shipped recovery monitor against synthetic sysfs transitions."""
import os
from pathlib import Path
import subprocess
import tempfile
import time

tree = Path(__file__).resolve().parent.parent
source = (tree / 'scripts/sheng303-usb-enumeration.sh').read_text()

def run(case):
    with tempfile.TemporaryDirectory(prefix='sheng-enumeration-') as folder:
        root = Path(folder)
        def write(path, text):
            file = root / path.lstrip('/')
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text + '\n')
        props = {'sys.usb.config':'adb', 'sys.usb.state':'adb',
                 'sys.usb.configfs':'1', 'sys.usb.ffs.ready':'1',
                 'sys.usb.ffs.mtp.ready':'0'}
        if case == 'mtp':
            props.update({'sys.usb.config':'mtp,adb', 'sys.usb.state':'mtp,adb',
                          'sys.usb.ffs.mtp.ready':'1'})
        if case == 'mtp_not_ready':
            props.update({'sys.usb.config':'mtp,adb', 'sys.usb.state':'mtp,adb'})
        if case == 'adb_not_ready': props['sys.usb.ffs.ready'] = '0'
        if case == 'fastboot': props.update({'sys.usb.config':'fastboot', 'sys.usb.state':'fastboot'})
        if case == 'state_not_ready': props['sys.usb.state'] = 'none'
        for key,value in props.items(): write('props/' + key,value)
        role = 'host' if case == 'host' else 'none' if case == 'none' else 'device'
        write('sys/class/usb_role/a600000.ssusb-role-switch/role',role)
        state = 'configured' if case == 'configured' else 'not attached' if case == 'not_attached' else 'default'
        write('sys/class/udc/a600000.dwc3/state',state)
        write('sys/class/udc/a600000.dwc3/current_speed','high-speed' if case == 'usb2' else 'super-speed')
        write('sys/class/udc/a600000.dwc3/soft_connect','unchanged')
        write('config/usb_gadget/g1/UDC','other' if case == 'foreign_udc' else 'a600000.dwc3')
        (root / 'tmp').mkdir()
        (root / 'bin').mkdir()
        for name,body in {
            'getprop':'#!/bin/sh\ncat "$MOCK_ROOT/props/$1"\n',
            'log':'#!/bin/sh\nprintf "%s\\n" "$*" >> "$MOCK_ROOT/events"\n',
        }.items():
            path=root/'bin'/name;path.write_text(body);path.chmod(0o755)
        script=source.replace('/config/',str(root)+'/config/').replace('/sys/',str(root)+'/sys/').replace('/tmp/sheng303',str(root)+'/tmp/sheng303')
        script=script.replace('sleep 0.5','sleep 0.025').replace('sleep 1','sleep 0.10')
        (root/'monitor.sh').write_text(script)
        env=dict(os.environ,MOCK_ROOT=str(root),PATH=str(root/'bin')+':'+os.environ['PATH'])
        process=subprocess.Popen(['bash',str(root/'monitor.sh')],env=env,stderr=subprocess.PIPE)
        soft=root/'sys/class/udc/a600000.dwc3/soft_connect'
        pending=root/'tmp/sheng303-usb-enumeration.pending'
        try:
            deadline=time.monotonic()+0.75
            changed=False
            saw_disconnect=False
            while time.monotonic()<deadline:
                command=soft.read_text().strip()
                if command=='disconnect':
                    saw_disconnect=True
                    if not changed and case in ['role_changed','mode_changed']:
                        changed=True
                        if case=='role_changed':
                            write('sys/class/usb_role/a600000.ssusb-role-switch/role','host')
                            write('props/sys.usb.ffs.ready','0')
                        else:
                            write('props/sys.usb.config','none')
                            write('props/sys.usb.state','none')
                time.sleep(0.005)
            should_retry=case in ['adb','mtp','role_changed','mode_changed','resume_device']
            assert saw_disconnect==should_retry,(case,soft.read_text())
            if case in ['role_changed','mode_changed']:
                assert soft.read_text().strip()=='disconnect',case
                if case=='role_changed':
                    assert pending.exists()
                    write('sys/class/usb_role/a600000.ssusb-role-switch/role','device')
                    time.sleep(0.08)
                    assert soft.read_text().strip()=='disconnect','must wait for fresh FFS'
                    write('props/sys.usb.ffs.ready','1')
                    time.sleep(0.15)
                    assert soft.read_text().strip()=='connect','resume pending device connection'
                else:
                    assert not pending.exists(),'new mode owns the new connection'
            elif should_retry:
                assert soft.read_text().strip()=='connect',case
                events=(root/'events').read_text().splitlines()
                assert len(events)==1,(case,'unbounded retry',events)
                assert not pending.exists()
            else:
                assert soft.read_text().strip()=='unchanged',case
        finally:
            process.terminate()
            _,errors=process.communicate(timeout=3)
            assert not errors,(case,errors.decode())

cases=['adb','mtp','configured','host','none','not_attached','foreign_udc','usb2',
       'adb_not_ready','mtp_not_ready','state_not_ready','fastboot',
       'role_changed','mode_changed']
for case in cases:run(case)
print('PASS: '+', '.join(cases))
