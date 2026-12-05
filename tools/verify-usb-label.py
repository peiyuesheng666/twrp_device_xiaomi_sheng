#!/usr/bin/env python3
"""Compile the frontend's actual sysfs name translation loop."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def verify(source):
    text = (source / 'bootable/recovery/partitionmanager.cpp').read_text()
    start = text.index('std::vector<TWPartition*>::iterator sysfs;', text.index('void TWPartitionManager::Translate_Partition_Display_Names()'))
    end = text.index('// This updates the text', start)
    loop = text[start:end]
    code = r'''
#include <cassert>
#include <string>
#include <vector>
using namespace std;
struct TWPartition { string Mount_Point, Sysfs_Entry, Display_Name, Storage_Name; string SubPartition_Of=""; };
vector<TWPartition*> Partitions;
void Translate_Partition(const char* path, const char* key, const char*, const char* storage_key, const char*) {
 for (auto* p: Partitions) if (p->Mount_Point==path) {
  p->Display_Name=key; p->Storage_Name=storage_key;
 }
}
string gui_lookup(const char* key, const char*) { return key; }
void translate() {
''' + loop + r'''
}
int main() {
 TWPartition usb{"/usb-otg", "/devices/platform/soc/a600000.ssusb*", "Storage", "Storage"};
 TWPartition other{"/other", "/devices/other*", "Other", "Other"};
 TWPartition child{"/usb-otg-1", "", "USB OTG 1", "USB OTG 1"};
 child.SubPartition_Of="/usb-otg";
 Partitions={&usb, &other, &child};
 translate();
 assert(usb.Display_Name=="usbotg" && usb.Storage_Name=="usbotg");
 assert(other.Display_Name=="autostorage" && other.Storage_Name=="autostorage");
 assert(child.Display_Name=="usbotg 1" && child.Storage_Name=="usbotg 1");
}
'''
    with tempfile.TemporaryDirectory(prefix='sheng-usb-label-') as folder:
        path = Path(folder)
        (path / 'test.cpp').write_text(code)
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-DSHENG_PARTITION_POLICY', str(path / 'test.cpp'), '-o', str(path / 'test')], check=True)
        subprocess.run([str(path / 'test')], check=True)
    return {'frontend': source.name, 'actual_sysfs_translation_loop_compiled': True,
            'usb_mount_and_storage_use_default_usbotg_key': True,
            'other_storage_and_volume_suffix_preserved': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    print(json.dumps(verify(parser.parse_args().source), indent=2))
