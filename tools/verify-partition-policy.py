#!/usr/bin/env python3
"""Compile actual frontend menu branches and wipe guards with mock block I/O."""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

def body(text, offset):
    start = text.index('{', offset)
    depth = 1
    end = start + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]

def verify(source, tree):
    recovery = source/'bootable/recovery'
    manager = (recovery/'partitionmanager.cpp').read_text()
    usb = (recovery/'partitionmanager.cpp').read_text()
    assert 'property_set("sys.usb.config", "none");' in usb
    assert 'property_get("sys.usb.state", state, "");' in usb
    assert 'usleep(250000);' not in usb
    assert 'sheng_wait_for_usb_state(' not in usb
    assert usb.count('sheng_wait_for_usb_disconnect()') == 3
    init_rc = (tree/'recovery/root/init.recovery.sheng303.rc').read_text()
    assert 'setprop sys.usb.config mtp,adb' in init_rc
    assert 'setprop sys.usb.config adb' not in init_rc
    lists = manager[manager.index('void TWPartitionManager::Get_Partition_List'):]
    branches = []
    names = []
    for name in ['mount', 'storage', 'backup', 'part_option', 'wipe', 'flashimg']:
        token = 'if (ListType == "'+name+'")'
        if token not in lists:
            continue
        block = body(lists, lists.index(token))
        if name == 'flashimg':
            offset = block.index('for (iter =')
            block = '{\n' + block[offset:block.index('{', offset)] + body(block, offset) + '\n}'
        branches.append('if (ListType == "'+name+'") '+block)
        names.append(name)
    partition = (recovery/'partition.cpp').read_text()
    wipe = partition[partition.index('bool TWPartition::Wipe(string New_File_System) {'):]
    guard = wipe[:wipe.index('\n\tbool wiped =')] + '\n return true;\n}'
    flash = partition[partition.index('bool TWPartition::Flash_Image('):]
    flash_guard = flash[:flash.index('\n\tstring Restore_File_System')] + '\n (void)part_settings; return true;\n}'
    fstab = (tree/'recovery.fstab').read_text()
    assert not any(' /cache ' in line for line in fstab.splitlines())
    assert 'TW_INCLUDE_NTFS_3G := true' in (tree/'BoardConfig.mk').read_text()
    assert '/persist ext4 ro,' in fstab
    persist = next(line for line in fstab.splitlines() if ' /persist ' in line)
    assert all(flag in persist for flag in ['canbewiped=0','wipeingui=0','flashimg=0'])
    firmware = next(line for line in fstab.splitlines() if ' /firmware ' in line)
    assert 'slotselect' in firmware and 'ro,' in firmware
    assert 'superPartition->Wipe_During_Factory_Reset = false;' in manager
    raw_entries = [line for line in fstab.splitlines() if 'slotselect,flashimg=1' in line]
    assert len(raw_entries) == 7
    assert all('wipeingui=0,canbewiped=1,backup=1' in line for line in raw_entries)
    logical_names = ['system', 'system_ext', 'product', 'mi_ext', 'odm', 'vendor',
                     'system_dlkm', 'vendor_dlkm']
    logical_entries = {line.split()[0]: line for line in fstab.splitlines()
                       if len(line.split()) >= 5 and line.split()[0] in logical_names}
    assert set(logical_entries) == set(logical_names)
    assert all('backup=1' in logical_entries[name].split()[-1].split(',')
               for name in logical_names)
    assert 'max_display_size = list_size - 1;' in manager
    assert ('if ((*iter)->Mount_Point != "/super")' in manager
            or 'if ((*iter)->Mount_Point == "/super")' in manager)
    super_start = manager.index('superPartition->Backup_Display_Name = "Super (";')
    super_end_marker = 'superPartition->Backup_Display_Name += ")";'
    super_end = manager.index(super_end_marker, super_start) + len(super_end_marker)
    super_label_code = manager[super_start:super_end]
    super_parts = [line.split()[0] for line in fstab.splitlines()
                   if len(line.split()) >= 5 and line.split()[0] in logical_names]
    expected_super_label = 'Super (' + ' '.join(super_parts) + ')'
    cpp = r'''
#include <cassert>
#include <cstdio>
#include <map>
#include <string>
#include <vector>
using namespace std;
int discards=0, unmounts=0;
bool discard_ok=true, unmount_ok=true;
void gui_err(const char*) {}
string gui_parse_text(const char* text) { return text; }
struct Msg { explicit Msg(const char*) {} Msg& operator()(const string&) { return *this; } };
void gui_msg(const Msg&) {}
struct PartitionList { string Display_Name, Mount_Point; int selected=0; unsigned long long PartitionSize=0; bool isFiles=false; };
struct DataManager {
 static int GetIntValue(const char*) { return 0; }
 static string GetCurrentStoragePath() { return "/data"; }
};
const int BM_FILES=0;
struct PartitionSettings {};
struct TWPartition {
 string Mount_Point, Display_Name, Backup_Display_Name, Backup_Path, Storage_Name, SubPartition_Of, Storage_Path;
 string Current_File_System="emmc", Actual_Block_Device="mock";
 unsigned long long Backup_Size=1048576, Free=1048576;
 bool Can_Be_Mounted=false, Can_Be_Backed_Up=false, Wipe_Available_in_GUI=false;
 bool Is_SubPartition=false, Has_SubPartition=false;
 bool Is_Present=true, Has_Android_Secure=false, Has_Data_Media=false, Is_Storage=false;
 bool Can_Flash_Img=false, Can_Be_Wiped=false, Can_Be_Adv_Backed_Up=false;
 int Backup_Method=0;
 bool still_mounted=false;
 bool Is_Mounted() { return still_mounted; }
 bool UnMount(bool) { ++unmounts; return unmount_ok; }
 void Find_Actual_Block_Device() {}
 bool BlkDiscard() { ++discards; return discard_ok; }
 bool Wipe(string New_File_System);
 bool Flash_Image(PartitionSettings* part_settings);
};
struct MockManager {
 map<string,TWPartition*> items;
 TWPartition* Find_Partition_By_Path(const string& path) {
  auto it=items.find(path); return it==items.end()?nullptr:it->second;
 }
} PartitionManager;
vector<TWPartition*> Partitions;
vector<string> Super_Partition_List;
string build_super_label() {
 TWPartition storage;
 TWPartition* superPartition=&storage;
'''+super_label_code+r'''
 return storage.Backup_Display_Name;
}
void get_list(string ListType, vector<PartitionList>* Partition_List) {
 vector<TWPartition*>::iterator iter;
'''+ '\nelse '.join(branches) + '\n}\n' + guard + '\n' + flash_guard + r'''
int main() {
 SUPER_NAMES_INIT
 assert(build_super_label()==SUPER_EXPECTED);
 vector<TWPartition> raw(8);
 const char* paths[]={"/boot","/init_boot","/vendor_boot","/recovery","/dtbo","/vbmeta","/vbmeta_system","/super"};
 for (int i=0;i<8;++i) {
  auto& p=raw[i]; p.Mount_Point=paths[i]; p.Backup_Path=paths[i];
  p.Display_Name=string(paths[i]).substr(1); p.Backup_Display_Name=p.Display_Name;
  p.Can_Flash_Img=p.Can_Be_Wiped=p.Wipe_Available_in_GUI=true;
  p.Can_Be_Backed_Up=true;
  if (i==7) p.Backup_Display_Name=build_super_label();
  Partitions.push_back(&p);
 }
 TWPartition persist, firmware, cache;
 cache.Mount_Point=cache.Backup_Path="/cache";
 cache.Wipe_Available_in_GUI=true;
 Partitions.push_back(&cache);
 vector<TWPartition> logicals(8);
 const char* logical_paths[]={"/system","/system_ext","/product","/mi_ext","/odm","/vendor","/system_dlkm","/vendor_dlkm"};
 for (int i=0;i<8;++i) {
  auto& p=logicals[i]; p.Mount_Point=p.Backup_Path=logical_paths[i];
  p.Display_Name=p.Backup_Display_Name=logical_paths[i]+1;
  p.Can_Be_Mounted=p.Can_Be_Backed_Up=true;
  Partitions.push_back(&p);
 }
 persist.Mount_Point=persist.Backup_Path="/persist";
 persist.Can_Be_Mounted=true;
 firmware.Mount_Point=firmware.Backup_Path="/firmware";
 firmware.Can_Be_Mounted=true;
 Partitions.push_back(&persist); Partitions.push_back(&firmware);
 for (const char* name : {"wipe","part_option"}) {
  vector<PartitionList> list; get_list(name,&list);
  if (list.empty()) continue;
  map<string,bool> found;
  for (auto& p:list) found[p.Mount_Point]=true;
  for (int i=0;i<7;++i) assert(!found.count(paths[i]));
  assert(!found.count("/super")); assert(!found.count("/cache"));
  assert(!found.count("/persist")); assert(!found.count("/firmware"));
 }
 vector<PartitionList> imageTargets; get_list("flashimg",&imageTargets);
 map<string,bool> imageFound;
 for (auto& p:imageTargets) imageFound[p.Mount_Point]=true;
 for (int i=0;i<7;++i) assert(imageFound.count(paths[i]));
 assert(imageFound.count("/super"));
 assert(!imageFound.count("/persist") && !imageFound.count("/firmware"));
 vector<PartitionList> mounts; get_list("mount",&mounts);
 assert(mounts.size()==10);
 // Upstream retains removable placeholders even before a disk is present.
 TWPartition missing, parent, usb1, usb2, bare;
 missing.Mount_Point=missing.Storage_Path="/usb-missing";
 missing.Display_Name=missing.Storage_Name="Storage";
 missing.Is_Storage=missing.Can_Be_Mounted=true; missing.Is_Present=false;
 parent.Mount_Point=parent.Storage_Path="/usb-parent";
 parent.Display_Name=parent.Storage_Name="Storage";
 parent.Is_Storage=parent.Is_Present=true; parent.Can_Be_Mounted=false;
 usb1.Mount_Point=usb1.Storage_Path="/usb-otg-1";
 usb1.Display_Name=usb1.Storage_Name="Storage 1";
 usb1.Is_Storage=usb1.Is_Present=usb1.Can_Be_Mounted=true;
 usb1.Is_SubPartition=true; usb1.SubPartition_Of="/usb-otg";
 usb2=usb1; usb2.Mount_Point=usb2.Storage_Path="/usb-otg-2";
 usb2.Display_Name=usb2.Storage_Name="Storage 2";
 bare.Mount_Point=bare.Storage_Path="/usb-otg";
 bare.Display_Name=bare.Storage_Name="Storage";
 bare.Is_Storage=bare.Is_Present=bare.Can_Be_Mounted=true;
 for (auto* item : {&missing, &parent, &usb1, &usb2, &bare}) Partitions.push_back(item);
 for (const char* name : {"mount", "storage"}) {
  vector<PartitionList> list; get_list(name,&list);
  map<string,string> found;
  for (auto& p:list) found[p.Mount_Point]=p.Display_Name;
  assert(found.count("/usb-missing"));
  assert(found.count("/usb-parent") == (string(name)=="storage"));
  assert(found.at("/usb-otg-1").rfind("Storage 1",0)==0);
  assert(found.at("/usb-otg-2").rfind("Storage 2",0)==0);
  assert(found.at("/usb-otg").rfind("Storage",0)==0);
 }
 bare.Actual_Block_Device.clear();
 vector<PartitionList> detached; get_list("storage",&detached);
 bool listed=false;
 for (auto& item:detached) if (item.Mount_Point=="/usb-otg") listed=true;
 assert(listed == EXPECT_USB_PLACEHOLDER);
 for (int i=0; i<5; ++i) Partitions.pop_back();
 vector<PartitionList> backups; get_list("backup",&backups);
 map<string,string> backed;
 for (auto& p:backups) backed[p.Mount_Point]=p.Display_Name;
 for (auto path:logical_paths) assert(backed.count(path));
 for (int i=0;i<7;++i) assert(backed.count(paths[i]));
 assert(!backed.count("/persist") && !backed.count("/firmware"));
 assert(backed.count("/super") && backed["/super"].rfind(SUPER_EXPECTED,0)==0);
 vector<PartitionList> images; get_list("flashimg",&images);
 for (auto& p:images) if (p.Mount_Point=="/super") assert(p.Display_Name==SUPER_EXPECTED);
 raw[0].Is_Present=false;
 for (const char* name : {"wipe","flashimg","part_option"}) {
  vector<PartitionList> list; get_list(name,&list);
  for (auto& p:list) assert(p.Mount_Point!="/boot");
 }
 assert(!persist.Wipe("ext4")); assert(discards==0);
 assert(!persist.Flash_Image(nullptr)); assert(raw[0].Flash_Image(nullptr));
 assert(!raw[0].Wipe("emmc")); assert(discards==0);
 raw[0].Is_Present=true;
 assert(!raw[0].Wipe("ext4")); assert(discards==0);
 unmount_ok=false; assert(!raw[0].Wipe("emmc")); assert(discards==0);
 unmount_ok=true; assert(raw[0].Wipe("emmc")); assert(discards==1);
 discard_ok=false; assert(!raw[0].Wipe("emmc")); assert(discards==2);
 discard_ok=true; PartitionManager.items["/system"]=&logicals[0];
 unmount_ok=false; assert(!raw[7].Wipe("emmc")); assert(discards==2);
 unmount_ok=true; logicals[0].still_mounted=true;
 assert(!raw[7].Wipe("emmc")); assert(discards==2);
 logicals[0].still_mounted=false; assert(raw[7].Wipe("emmc")); assert(discards==3);
}
'''
    super_names_init='Super_Partition_List = {'+', '.join(json.dumps(x) for x in super_parts)+'};'
    cpp=cpp.replace('EXPECT_USB_PLACEHOLDER', 'true' if (recovery/'orangefox.mk').is_file() else 'false')
    cpp=cpp.replace('SUPER_NAMES_INIT', super_names_init)
    cpp=cpp.replace('SUPER_EXPECTED', json.dumps(expected_super_label))
    with tempfile.TemporaryDirectory(prefix='sheng-policy-') as folder:
        path = Path(folder)
        (path/'test.cpp').write_text(cpp)
        subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',
            '-DSHENG_PARTITION_POLICY',str(path/'test.cpp'),'-o',str(path/'test')],check=True)
        subprocess.run([str(path/'test')],check=True)
    return {'frontend':source.name,'actual_menu_branches_compiled':names,
        'usb_mode_transitions_wait_for_gadget_state':True,
        'usb_placeholder_visibility_matches_frontend':True,
        'multiple_usb_partitions_and_bare_disks_visible':True,
        'actual_wipe_guard_compiled':True,'menu_consistency':True,
        'eight_logical_and_seven_raw_partitions_backupable':True,
        'seven_raw_targets_hidden_from_wipe_lists_but_flashable':True,
        'full_super_label_in_backup_and_image_picker':True,
        'persist_wipe_and_flash_rejected':True,'raw_format_rejected':True,
        'absent_and_unmount_failure_rejected':True,'discard_error_propagated':True,
        'super_volumes_unmounted':True,'physical_partition_io':False}

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',required=True,type=Path)
    parser.add_argument('--tree',type=Path,default=Path(__file__).resolve().parent.parent)
    args=parser.parse_args()
    print(json.dumps(verify(args.source,args.tree),indent=2))
