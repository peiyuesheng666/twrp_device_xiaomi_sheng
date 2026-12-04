#!/usr/bin/env python3
"""Apply sheng-only partition policy to Android 12.1 TWRP and OrangeFox."""
import argparse
import re
from pathlib import Path

def insert(text, old, new):
    if new in text:
        return text
    if text.count(old) != 1:
        raise RuntimeError('Unsupported partition source context: ' + old[:90])
    return text.replace(old, new)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True, type=Path)
    args = parser.parse_args()
    recovery = args.source/'bootable/recovery'
    updates = {}
    makefile = recovery/'Android.mk'
    updates[makefile] = insert(makefile.read_text(),
        'LOCAL_CFLAGS += -DPLATFORM_SDK_VERSION=$(PLATFORM_SDK_VERSION)',
        'LOCAL_CFLAGS += -DPLATFORM_SDK_VERSION=$(PLATFORM_SDK_VERSION)\n'
        'ifeq ($(TARGET_DEVICE),sheng)\n'
        'LOCAL_CFLAGS += -DSHENG_PARTITION_POLICY\nendif')
    manager = recovery/'partitionmanager.cpp'
    text = manager.read_text()
    text = insert(text, '\tsuperPartition->Can_Flash_Img = true;',
        '\tsuperPartition->Can_Flash_Img = true;\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\t// Same explicit targets in flash, partition management and wipe.\n'
        '\tsuperPartition->Fstab_File_System = "emmc";\n'
        '\tsuperPartition->Can_Be_Wiped = true;\n'
        '\tsuperPartition->Wipe_Available_in_GUI = true;\n'
        '\tsuperPartition->Wipe_During_Factory_Reset = false;\n'
        '#endif')
    text = insert(text, 'int max_display_size = 3; // total of 4 items since we start at 0',
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\tint max_display_size = list_size - 1; // show every actual sheng logical partition\n'
        '#else\n'
        '\tint max_display_size = 3; // total of 4 items since we start at 0\n'
        '#endif')
    # Keep the raw recovery images restorable/flashable but out of wipe tools.
    wipe_start = 'if ((*iter)->Wipe_Available_in_GUI && !(*iter)->Is_SubPartition)'
    wipe_policy = (
        'if ((*iter)->Wipe_Available_in_GUI && !(*iter)->Is_SubPartition\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '                && (*iter)->Is_Present && (*iter)->Mount_Point != "/persist"\n'
        '#endif\n                )')
    if wipe_start in text:
        text = text.replace(wipe_start, wipe_policy)
    else:
        pattern = re.compile(
            r'(if \(\(\*iter\)->Wipe_Available_in_GUI && !\(\*iter\)->Is_SubPartition\s*\n'
            r'#ifdef SHENG_PARTITION_POLICY\n)(.*?)(#endif\s*\n\s*\)\s*\{)', re.S)
        matches = list(pattern.finditer(text))
        if not matches:
            raise RuntimeError('Unsupported wipe-menu predicate in partitionmanager.cpp')
        additions = [
        ]
        for match in reversed(matches):
            conditions = match.group(2)
            conditions += ''.join(line for line in additions
                                  if line.split('"')[1] not in conditions)
            text = text[:match.start(2)] + conditions + text[match.end(2):]
    flash_start = 'if ((*iter)->Can_Flash_Img && (*iter)->Is_Present) {'
    flash_policy = ('if ((*iter)->Can_Flash_Img && (*iter)->Is_Present\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '                && (*iter)->Mount_Point != "/persist"\n'
        '#endif\n                ) {')
    if flash_start in text:
        text = text.replace(flash_start, flash_policy)
    elif '(*iter)->Can_Flash_Img && (*iter)->Is_Present' not in text:
        raise RuntimeError('Unsupported image-flash predicate in partitionmanager.cpp')
    updates[manager] = text
    partition = recovery/'partition.cpp'
    text = partition.read_text()
    text = insert(text, 'bool TWPartition::Wipe(string New_File_System) {',
        'bool TWPartition::Wipe(string New_File_System) {\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\t// Enforce calibration protection even for scripted wipe requests.\n'
        '\tif (Mount_Point == "/persist") {\n'
        '\t\tgui_err("persist is protected from wiping");\n'
        '\t\treturn false;\n\t}\n'
        '\t// Raw image targets have no filesystem to format or rm -rf.\n'
        '\tif (Can_Be_Wiped && Can_Flash_Img && Current_File_System == "emmc") {\n'
        '\t\tif (New_File_System != "emmc") {\n'
        '\t\t\tgui_err("Raw image partitions cannot be reformatted");\n'
        '\t\t\treturn false;\n\t\t}\n'
        '\t\tif (Mount_Point == "/super") {\n'
        '\t\t\tconst char* volumes[] = {"/system", "/system_root", "/system_ext", "/product", "/vendor", "/odm", "/vendor_dlkm", "/system_dlkm", "/mi_ext"};\n'
        '\t\t\tfor (const char* volume : volumes) {\n'
        '\t\t\t\tTWPartition* part = PartitionManager.Find_Partition_By_Path(volume);\n'
        '\t\t\t\tif (part && (!part->UnMount(true) || part->Is_Mounted())) return false;\n'
        '\t\t\t}\n\t\t}\n'
        '\t\tFind_Actual_Block_Device();\n'
        '\t\tif (!Is_Present || Actual_Block_Device.empty() || !UnMount(true)) return false;\n'
        '\t\tgui_msg(Msg("wiping=Wiping {1}")(Display_Name));\n'
        '\t\treturn BlkDiscard();\n\t}\n'
        '#endif')
    signature = 'bool TWPartition::Flash_Image(PartitionSettings *part_settings) {'
    if signature not in text:
        signature = 'bool TWPartition::Flash_Image(PartitionSettings* part_settings) {'
    text = insert(text, signature, signature + '\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\tif (Mount_Point == "/persist") {\n'
        '\t\tgui_err("persist is protected from image flashing");\n'
        '\t\treturn false;\n\t}\n'
        '#endif')
    updates[partition] = text
    for path, content in updates.items():
        if path.read_text() != content:
            path.write_text(content)
    print('Applied sheng partition menu consistency and persist protection')

if __name__ == '__main__':
    main()
