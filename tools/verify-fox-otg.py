#!/usr/bin/env python3
"""Compile OrangeFox's actual OTG callback with simulated block presence."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def verify(source):
    text = (source / 'bootable/recovery/partitionmanager.cpp').read_text()
    start = text.index('void TWPartitionManager::Check_UsbOtg_Status() {')
    end = text.index('\nstd::pair<string, string>', start)
    callback = text[start:end]
    marker = text.index('// Match the sheng fstab')
    macros = text[marker:text.index('#endif', marker) + len('#endif')]
    code = r'''
#include <cassert>
#include <string>
using namespace std;
''' + macros + r'''
bool exists = false;
int mounts = 0, unmounts = 0, refreshes = 0, toggles = 0;
bool mtp_enabled = true;
struct TWPartition {
 string Primary_Block_Device, Alternate_Block_Device;
 bool Is_Present = false;
 int Size = 0, Used = 0, Free = 0;
 bool Mount(bool) { ++mounts; return true; }
 bool UnMount(bool) { ++unmounts; return true; }
} usb;
struct TWFunc {
 static bool Path_Exists(const string& path) { return exists && path == "/dev/block/sdg"; }
 static bool Toggle_MTP(bool value) { ++toggles; bool before=mtp_enabled; mtp_enabled=value; return before; }
};
struct DataManager { static string GetStrValue(const char*) { return SHENG_FOX_USB_OTG_PATH; } };
struct PageManager { static string GetCurrentPage() { return "filemanagerlist"; } };
void gui_changePage(const char*) { ++refreshes; }
struct TWPartitionManager {
 TWPartition* Find_Partition_By_Path(const string& path) {
  assert(path == SHENG_FOX_USB_OTG_PATH); return &usb;
 }
 void Check_UsbOtg_Status();
};
''' + callback + r'''
int main() {
 TWPartitionManager manager;
 manager.Check_UsbOtg_Status();
 assert(mounts==0 && unmounts==0 && toggles==0);
 exists=true; usb.Is_Present=true;
 usb.Primary_Block_Device=usb.Alternate_Block_Device="/dev/block/sdg";
 manager.Check_UsbOtg_Status();
 assert(mounts==1 && unmounts==0 && refreshes==1 && !mtp_enabled);
 manager.Check_UsbOtg_Status();
 assert(mounts==1 && toggles==1);
 // Actual Handle_Uevent(remove) clears the primary path before the callback.
 exists=false; usb.Primary_Block_Device=""; usb.Is_Present=false;
 manager.Check_UsbOtg_Status();
 assert(unmounts==1 && refreshes==2 && mtp_enabled);
 manager.Check_UsbOtg_Status();
 assert(unmounts==1 && toggles==2);
 exists=true; usb.Primary_Block_Device="/dev/block/sdg";
 manager.Check_UsbOtg_Status();
 assert(mounts==2 && refreshes==3 && !mtp_enabled);
}
'''
    with tempfile.TemporaryDirectory(prefix='sheng-fox-otg-') as folder:
        path = Path(folder)
        (path / 'test.cpp').write_text(code)
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-DSHENG_PARTITION_POLICY', str(path / 'test.cpp'), '-o', str(path / 'test')], check=True)
        subprocess.run([str(path / 'test')], check=True)
    return {'actual_fox_otg_callback_compiled': True,
            'fstab_path_lookup_mount_unmount_and_reconnect_passed': True,
            'physical_disk_enumeration_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    print(json.dumps(verify(parser.parse_args().source), indent=2))
