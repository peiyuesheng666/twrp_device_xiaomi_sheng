#!/usr/bin/env python3
"""Audit the built sheng boot image without touching a device."""
import argparse
import hashlib
import json
import struct
import subprocess
from pathlib import Path

def cpio_files(data):
    files = {}
    offset = 0
    while offset + 110 <= len(data):
        h = data[offset:offset+110]
        assert h[:6] in (b'070701', b'070702'), offset
        values = [int(h[6+i*8:14+i*8],16) for i in range(13)]
        size,namesize = values[6], values[11]
        offset += 110
        name = data[offset:offset+namesize-1].decode().removeprefix('./')
        offset = (offset+namesize+3)&~3
        value = data[offset:offset+size]
        offset = (offset+size+3)&~3
        if name == 'TRAILER!!!':
            return files
        assert not name.startswith('/') and '..' not in Path(name).parts
        files[name] = value
    raise RuntimeError('Missing cpio trailer')

def main():
    p=argparse.ArgumentParser()
    p.add_argument('image',type=Path)
    p.add_argument('--tree',type=Path,required=True)
    p.add_argument('--report',type=Path,required=True)
    a=p.parse_args()
    data=a.image.read_bytes()
    assert data[:8]==b'ANDROID!'
    kernel_size=struct.unpack_from('<I',data,8)[0]
    ramdisk_size=struct.unpack_from('<I',data,16)[0]
    page=struct.unpack_from('<I',data,36)[0]
    version=struct.unpack_from('<I',data,40)[0]
    assert page==4096 and version==2
    assert len(data)<=104857600
    kernel=data[page:page+kernel_size]
    expected=(a.tree/'prebuilt/stock303/Image.gz').read_bytes()
    assert kernel==expected, 'Kernel differs from stock303 payload'
    ramdisk_start=page+((kernel_size+page-1)//page)*page
    ramdisk=data[ramdisk_start:ramdisk_start+ramdisk_size]
    decoded=subprocess.check_output(['zstd','-d','-q','-c'],input=ramdisk)
    files=cpio_files(decoded)
    fstab=files.get('system/etc/recovery.fstab', files.get('etc/recovery.fstab', b'')).decode()
    assert fstab== (a.tree/'recovery.fstab').read_text()
    logical_names = {'system','system_ext','product','mi_ext','odm','vendor','system_dlkm','vendor_dlkm'}
    logical_lines = {line.split()[0]:line for line in fstab.splitlines()
                     if len(line.split()) >= 5 and line.split()[0] in logical_names}
    assert set(logical_lines) == logical_names
    assert all('backup=1' in line.split()[-1].split(',') for line in logical_lines.values())
    assert 'wait,slotselect,flashimg=0,wipeingui=0,canbewiped=0,backup=0' in fstab
    assert not any(' /cache ' in line for line in fstab.splitlines())
    assert '/devices/platform/soc/a600000.ssusb* /usb-otg auto' in fstab
    assert '/dev/block/sda1' not in fstab
    for tool in ['mount.ntfs', 'fsck.ntfs', 'mkfs.ntfs']:
        assert files['system/bin/' + tool].startswith(b'\x7fELF'), tool
    for lib in ['libntfs-3g.so', 'libfuse-lite.so']:
        assert any(name.endswith('/' + lib) and content.startswith(b'\x7fELF')
                   for name, content in files.items()), lib
    binaries=[v for k,v in files.items() if k.endswith('/recovery') and v.startswith(b'\x7fELF')]
    assert binaries, 'Recovery ELF missing'
    binary=binaries[0]
    for message in [b'persist is protected from wiping',b'persist is protected from image flashing',
                    b'Raw image partitions cannot be reformatted']:
        assert message in binary, message
    assert not any('PBAM00' in name or 'a5-stock' in name for name in files)
    for path in ['init.recovery.sheng303.rc','init.recovery.sheng303.crypto.rc','init.recovery.usb.rc']:
        assert path in files
    assert files['system/bin/sheng303-usb-mtp'] == (a.tree/'scripts/sheng303-usb-mtp.sh').read_bytes()
    assert files['system/bin/sheng303-usb-role'] == (a.tree/'scripts/sheng303-usb-role.sh').read_bytes()
    assert files['system/bin/sheng303-usb-enumeration'] == (a.tree/'scripts/sheng303-usb-enumeration.sh').read_bytes()
    assert files['system/bin/sheng303-touch'] == (a.tree/'scripts/sheng303-touch.sh').read_bytes()
    touch_firmware = 'lib/firmware/novatek_nt36532_n81a_fw_csot.bin'
    assert files[touch_firmware] == (a.tree/'recovery/root'/touch_firmware).read_bytes()
    assert files['init.recovery.usb.rc'] == (a.tree/'recovery/root/init.recovery.usb.rc').read_bytes()
    core = files.get('system/etc/init/hw/init.rc', files.get('init.rc', b''))
    assert b'# PBAM00 Android 12 USB ownership' not in core
    for mode in [b'adb', b'sideload', b'fastboot']:
        header = b'on property:sys.usb.config=' + mode + b' && property:sys.usb.ffs.ready=1 && property:sys.usb.configfs=1\n'
        action = core[core.index(header):].split(b'\non ', 1)[0]
        assert b'sheng303-usb-mtp' in action and b'write /config/usb_gadget/g1/UDC' not in action, mode
    assert b'sys.sheng.usb.role=device' in files['init.recovery.usb.rc']
    assert b'start sheng303-usb-enumeration' in files['init.recovery.usb.rc']
    assert b'service sheng303-usb-enumeration /system/bin/sh /system/bin/sheng303-usb-enumeration' in files['init.recovery.usb.rc']
    report={'image':a.image.name,'size_bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),
        'header_version':version,'pagesize':page,'kernel_matches_stock303':True,
        'ramdisk_compression':'zstd','ramdisk_entries':len(files),'fstab_matches_source':True,
        'partition_protection_compiled':True,'logical_backup_partitions':sorted(logical_names),
        'other_device_payload_absent':True,
        'ntfs_tools_and_libraries_present':True,
        'mtp_role_and_rebind_guard_packaged':True,
        'adb_sideload_fastboot_guards_and_role_monitor_packaged':True,
        'bounded_superspeed_enumeration_retry_packaged':True,
        'touch_startup_and_firmware_match_source':True,
        'cache_mapping_absent':True,'device_boot_tested':False}
    a.report.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))

if __name__=='__main__':
    main()
