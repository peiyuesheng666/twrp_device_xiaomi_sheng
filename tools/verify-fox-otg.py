#!/usr/bin/env python3
"""Compile OrangeFox's actual OTG callback with simulated block presence."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def verify(source):
    text = (source / 'bootable/recovery/partitionmanager.cpp').read_text()
    battery = (source / 'bootable/recovery/twrp.cpp').read_text()
    assert '#ifndef SHENG_PARTITION_POLICY\n\t\t\tPartitionManager.Check_UsbOtg_Status();\n#endif' in battery
    gui = (source / 'bootable/recovery/gui/gui.cpp').read_text()
    assert gui.count('PartitionManager.Check_UsbOtg_Status_On_Gui();') == 1
    loop = gui[gui.index('static int runPages('):]
    assert loop.index('PartitionManager.read_uevent();') < loop.index('PartitionManager.Check_UsbOtg_Status_On_Gui();') < loop.index('PageManager::Update();')
    poll_start = text.index('void TWPartitionManager::Check_UsbOtg_Status_On_Gui() {')
    start = text.index('void TWPartitionManager::Check_UsbOtg_Status() {')
    end = text.index('\nstd::pair<string, string>', start)
    poller = text[poll_start:start]
    callback = text[start:end]
    callback = callback.replace('Check_UsbOtg_Status() {', 'Check_UsbOtg_Status() {\n ++polls;', 1)
    marker = text.index('// Match the sheng fstab')
    macros = text[marker:text.index('#endif', marker) + len('#endif')]
    code = r'''
#include <cassert>
#include <chrono>
#include <string>
#include <thread>
using namespace std;
''' + macros + r'''
bool exists = false;
int polls = 0;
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
 void Check_UsbOtg_Status_On_Gui();
};
''' + poller + callback + r'''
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
 polls = 0;
 manager.Check_UsbOtg_Status_On_Gui();
 assert(polls == 1);
 for (int i = 0; i < 500; ++i) manager.Check_UsbOtg_Status_On_Gui();
 assert(polls == 1);
 std::this_thread::sleep_for(std::chrono::milliseconds(1050));
 manager.Check_UsbOtg_Status_On_Gui();
 assert(polls == 2);
}
'''
    with tempfile.TemporaryDirectory(prefix='sheng-fox-otg-') as folder:
        path = Path(folder)
        (path / 'test.cpp').write_text(code)
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        '-DSHENG_PARTITION_POLICY', str(path / 'test.cpp'), '-o', str(path / 'test')], check=True)
        subprocess.run([str(path / 'test')], check=True)
        # libguitwrp is built separately; the new method is declared for all
        # Fox builds but must do nothing when the sheng policy is disabled.
        other = r'''
#include <cassert>
#include <chrono>
int polls = 0;
struct TWPartitionManager {
 void Check_UsbOtg_Status() { ++polls; }
 void Check_UsbOtg_Status_On_Gui();
};
''' + poller + r'''
int main() {
 TWPartitionManager manager;
 manager.Check_UsbOtg_Status_On_Gui();
 assert(polls == 0);
}
'''
        (path / 'other.cpp').write_text(other)
        subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                        str(path / 'other.cpp'), '-o', str(path / 'other')], check=True)
        subprocess.run([str(path / 'other')], check=True)
    return {'actual_fox_otg_callback_compiled': True,
            'fstab_path_lookup_mount_unmount_and_reconnect_passed': True,
            'otg_polling_moved_from_battery_to_gui_thread': True,
            'gui_polling_throttled_to_once_per_second': True,
            'other_devices_keep_original_polling': True,
            'physical_disk_enumeration_tested': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    print(json.dumps(verify(parser.parse_args().source), indent=2))
