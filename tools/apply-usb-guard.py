#!/usr/bin/env python3
"""Replace the frontend's unconditional configfs bind actions for sheng builds."""
import argparse
from pathlib import Path


def patch(text):
    for mode, product, function in [('adb', '0xD001', 'adb'),
                                     ('sideload', '0xD001', 'adb'),
                                     ('fastboot', '0x4EE0', 'fastboot')]:
        header = (f'on property:sys.usb.config={mode} && '
                  'property:sys.usb.ffs.ready=1 && property:sys.usb.configfs=1\n')
        old = (header + f'    write /config/usb_gadget/g1/idProduct {product}\n'
               f'    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration "{function}"\n'
               f'    symlink /config/usb_gadget/g1/functions/ffs.{function} /config/usb_gadget/g1/configs/b.1/f1\n'
               '    write /config/usb_gadget/g1/UDC ${sys.usb.controller}\n'
               '    setprop sys.usb.state ${sys.usb.config}\n')
        new = (header + '    # sheng: FunctionFS can become ready in OTG host mode.\n'
               '    exec_background u:r:recovery:s0 root root -- /system/bin/sh /system/bin/sheng303-usb-mtp\n')
        if new in text:
            if text.count(new) != 1 or old in text:
                raise RuntimeError('Duplicate USB action: ' + mode)
            continue
        if text.count(old) != 1:
            raise RuntimeError('Unsupported core USB action: ' + mode)
        text = text.replace(old, new)
    return text


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    args = parser.parse_args()
    core = args.source / 'bootable/recovery/etc/init.rc'
    before = core.read_text()
    after = patch(before)
    if after != before:
        core.write_text(after)
    print('Applied guarded ADB, sideload and fastboot configfs binding')
