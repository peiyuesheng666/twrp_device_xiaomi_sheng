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

USB_HELPER = '''#ifdef SHENG_PARTITION_POLICY
static bool sheng_wait_for_usb_disconnect() {
    char state[PROPERTY_VALUE_MAX] = {};
    for (int attempt = 0; attempt < 100; ++attempt) {
        property_get("sys.usb.state", state, "");
        if (strcmp(state, "none") == 0) return true;
        usleep(10000);
    }
    LOGERR("Timed out disconnecting USB (current '%s')\\n", state);
    return false;
}
#endif
'''

def patch_usb_modes(text):
    for header in ["#include <cutils/properties.h>", "#include <string.h>", "#include <unistd.h>"]:
        if header not in text:
            includes = list(re.finditer(r"^#include[^\n]*$", text, re.M))
            if includes:
                end = includes[-1].end()
                text = text[:end] + "\n" + header + text[end:]
            else:
                text = header + "\n" + text
    edits = []
    for name in ["Enable_MTP", "Disable_MTP"]:
        matches = list(re.finditer(r"\b" + name + r"\s*\([^;{}]*\)\s*\{", text))
        if len(matches) != 1:
            raise RuntimeError("Expected exactly one " + name + " definition in partitionmanager.cpp")
        match = matches[0]
        open_brace = text.index("{", match.start())
        depth, end = 1, open_brace + 1
        while depth:
            if text[end] == "{":
                depth += 1
            elif text[end] == "}":
                depth -= 1
            end += 1
        body = text[open_brace + 1:end - 1]
        # Migrate the previous synchronous configuration waits. A disconnected
        # port or OTG host deliberately never reaches an active gadget state.
        body = re.sub(
            r'(?m)^[ \t]*#ifdef SHENG_PARTITION_POLICY\n[ \t]*'
            r'(property_set\("sys.usb.config", "(?:adb|mtp,adb)"\);)\n'
            r'(?:[ \t]*sheng_wait_for_usb_state\([^\n]*\);\n)?'
            r'[ \t]*#else\n[ \t]*\1\n[ \t]*#endif', r'\t\1', body)
        body = re.sub(
            r'(?m)^[ \t]*#ifdef SHENG_PARTITION_POLICY\n[ \t]*'
            r'sheng_wait_for_usb_state\("(?:none|mtp,adb)", "(?:disconnect|MTP startup)"\);\n'
            r'(?:[ \t]*usleep\(250000\);\n)?[ \t]*#endif\n?', '', body)
        if 'sheng_wait_for_usb_disconnect()' not in body:
            marker = 'property_set("sys.usb.config", "none");'
            if body.count(marker) != 1:
                raise RuntimeError("Expected one USB disconnect in " + name)
            cleanup = '\t\t\tclose(mtppipe[0]);\n\t\t\tclose(mtppipe[1]);\n' if name == 'Enable_MTP' else ''
            body = body.replace(marker, marker + '\n#ifdef SHENG_PARTITION_POLICY\n'
                '\t\tif (!sheng_wait_for_usb_disconnect()) {\n' + cleanup +
                '\t\t\treturn false;\n\t\t}\n#endif', 1)
        if name == 'Disable_MTP' and 'const pid_t child = mtppid;' not in body:
            original = ('\t\tkill(mtppid, SIGKILL);\n\t\tmtppid = 0;\n'
                "\t\t// We don't care about the exit value, but this prevents a zombie process\n"
                '\t\twaitpid(mtppid, &status, 0);')
            body = insert(body, original,
                '#ifdef SHENG_PARTITION_POLICY\n'
                '\t\tconst pid_t child = mtppid;\n'
                '\t\tkill(child, SIGKILL);\n\t\tmtppid = 0;\n'
                '\t\t// Reap this MTP child, never another recovery subprocess.\n'
                '\t\twhile (waitpid(child, &status, 0) == -1 && errno == EINTR) {}\n'
                '#else\n' + original + '\n#endif')
        edits.append((open_brace + 1, end - 1, body))
    for start, end, body in reversed(edits):
        text = text[:start] + body + text[end:]
    helper_match = re.search(r'#ifdef SHENG_PARTITION_POLICY\nstatic (?:void sheng_wait_for_usb_state\(|bool sheng_wait_for_usb_disconnect\()', text)
    helper_start = helper_match.start() if helper_match else -1
    if helper_start >= 0:
        helper_end = text.find("\n#endif", helper_start)
        if helper_end < 0:
            raise RuntimeError("Unterminated USB state helper")
        suffix = text[helper_end + len("\n#endif"):].lstrip("\n")
        text = text[:helper_start] + USB_HELPER.rstrip() + "\n\n" + suffix
    else:
        match = re.search(r"\bEnable_MTP\s*\([^;{}]*\)\s*\{", text)
        if not match:
            raise RuntimeError("Unable to place USB state helper before Enable_MTP")
        line_start = text.rfind("\n", 0, match.start()) + 1
        text = text[:line_start] + USB_HELPER + "\n" + text[line_start:]
    return text


def patch_fox_otg_path(text):
    marker = '// Match the sheng fstab while preserving other OrangeFox devices.'
    if marker not in text:
        if text.count('"/usb_otg"') != 4:
            raise RuntimeError('Unsupported OrangeFox OTG path references')
        text = text.replace('"/usb_otg"', 'SHENG_FOX_USB_OTG_PATH')
        text = (marker + '\n#ifdef SHENG_PARTITION_POLICY\n'
                '#define SHENG_FOX_USB_OTG_PATH "/usb-otg"\n'
                '#else\n#define SHENG_FOX_USB_OTG_PATH "/usb_otg"\n#endif\n' + text)
    lookup = '\tstatic TWPartition* usbotg = Find_Partition_By_Path("usb_otg");'
    text = insert(text, lookup,
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\tstatic TWPartition* usbotg = Find_Partition_By_Path(SHENG_FOX_USB_OTG_PATH);\n'
        '#else\n' + lookup + '\n#endif')
    # Hotplug removal clears Primary_Block_Device before this UI callback.
    # Continue using the cached device paths long enough to unmount it.
    removal = '\t} else return;\n\n\tif (TWFunc::Path_Exists(usbotg_prim)'
    text = insert(text, removal,
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\t} else if (!usbotg_mounted) return;\n'
        '#else\n\t} else return;\n#endif\n\n'
        '\tif (TWFunc::Path_Exists(usbotg_prim)')
    return text

def patch_fox_otg_thread(recovery, updates):
    # The battery thread could discover the same child partition concurrently
    # with GUI hotplug handling, racing two FUSE mounts at the same path.
    battery = recovery/'twrp.cpp'
    call = '\t\t\tPartitionManager.Check_UsbOtg_Status();'
    updates[battery] = insert(battery.read_text(), call,
        '#ifndef SHENG_PARTITION_POLICY\n' + call + '\n#endif')
    header = recovery/'partitions.hpp'
    declaration = '\tvoid Check_UsbOtg_Status();'
    updates[header] = insert(header.read_text(), declaration,
        declaration + '\n\tvoid Check_UsbOtg_Status_On_Gui();')
    gui = recovery/'gui/gui.cpp'
    anchor = '\n\t\tif (!gForceRender.get_value())'
    updates[gui] = insert(gui.read_text(), anchor,
        '\n\t\t// Serialize OTG polling with read_uevent on this GUI thread.\n'
        '\t\tPartitionManager.Check_UsbOtg_Status_On_Gui();\n' + anchor)
    manager = recovery/'partitionmanager.cpp'
    text = updates[manager]
    text = insert(text, '#include <stdio.h>', '#include <stdio.h>\n#include <chrono>')
    updates[manager] = insert(text, 'void TWPartitionManager::Check_UsbOtg_Status() {',
        'void TWPartitionManager::Check_UsbOtg_Status_On_Gui() {\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\tstatic auto next_check = std::chrono::steady_clock::time_point::min();\n'
        '\tconst auto now = std::chrono::steady_clock::now();\n'
        '\tif (now < next_check) return;\n'
        '\tnext_check = now + std::chrono::seconds(1);\n'
        '\tCheck_UsbOtg_Status();\n'
        '#endif\n}\n\n'
        'void TWPartitionManager::Check_UsbOtg_Status() {')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True, type=Path)
    args = parser.parse_args()
    recovery = args.source/'bootable/recovery'
    updates = {}
    usb = recovery/'partitionmanager.cpp'
    updates[usb] = patch_usb_modes(usb.read_text())
    if (recovery/'orangefox.mk').is_file():
        updates[usb] = patch_fox_otg_path(updates[usb])
    makefile = recovery/'Android.mk'
    updates[makefile] = insert(makefile.read_text(),
        'LOCAL_CFLAGS += -DPLATFORM_SDK_VERSION=$(PLATFORM_SDK_VERSION)',
        'LOCAL_CFLAGS += -DPLATFORM_SDK_VERSION=$(PLATFORM_SDK_VERSION)\n'
        'ifeq ($(TARGET_DEVICE),sheng)\n'
        'LOCAL_CFLAGS += -DSHENG_PARTITION_POLICY\nendif')
    manager = recovery/'partitionmanager.cpp'
    text = updates[manager]
    # Migrate the previous menu policy without duplicating its block.
    text = text.replace('// Same explicit targets in flash, partition management and wipe.', '// Super remains an image target, hidden from wipe tools.')
    text = text.replace('superPartition->Wipe_Available_in_GUI = true;', 'superPartition->Wipe_Available_in_GUI = false;')
    text = insert(text, '\tsuperPartition->Can_Flash_Img = true;',
        '\tsuperPartition->Can_Flash_Img = true;\n'
        '#ifdef SHENG_PARTITION_POLICY\n'
        '\t// Super remains an image target, hidden from wipe tools.\n'
        '\tsuperPartition->Fstab_File_System = "emmc";\n'
        '\tsuperPartition->Can_Be_Wiped = true;\n'
        '\tsuperPartition->Wipe_Available_in_GUI = false;\n'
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
        '                && (*iter)->Mount_Point != "/cache"\n'
        '                && (*iter)->Mount_Point != "/super"\n'
        '                && (*iter)->Mount_Point != "/boot"\n'
        '                && (*iter)->Mount_Point != "/init_boot"\n'
        '                && (*iter)->Mount_Point != "/vendor_boot"\n'
        '                && (*iter)->Mount_Point != "/recovery"\n'
        '                && (*iter)->Mount_Point != "/dtbo"\n'
        '                && (*iter)->Mount_Point != "/vbmeta"\n'
        '                && (*iter)->Mount_Point != "/vbmeta_system"\n'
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
            '                && (*iter)->Mount_Point != "/cache"\n',
            '                && (*iter)->Mount_Point != "/super"\n',
            '                && (*iter)->Mount_Point != "/boot"\n',
            '                && (*iter)->Mount_Point != "/init_boot"\n',
            '                && (*iter)->Mount_Point != "/vendor_boot"\n',
            '                && (*iter)->Mount_Point != "/recovery"\n',
            '                && (*iter)->Mount_Point != "/dtbo"\n',
            '                && (*iter)->Mount_Point != "/vbmeta"\n',
            '                && (*iter)->Mount_Point != "/vbmeta_system"\n',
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
    # Restore upstream lists, including the removable-storage placeholder.
    # Mount and install/storage pickers must retain their default USB entry.
    menu_start = text.index('void TWPartitionManager::Get_Partition_List(')
    menu_end = text.index('int TWPartitionManager::Fstab_Processed(', menu_start)
    menu = text[menu_start:menu_end]
    storage_predicate = r'if\s*\(\(\*iter\)->Is_Storage(?:\s*&&\s*\(\*iter\)->Is_Present\s*&&\s*\(\*iter\)->Can_Be_Mounted)?\s*\)'
    mount_predicate = r'if\s*\(\(\*iter\)->Can_Be_Mounted(?:\s*&&\s*\(\*iter\)->Is_Present)?\s*\)'
    menu, storage_count = re.subn(storage_predicate,
        'if ((*iter)->Is_Storage)', menu)
    menu, mount_count = re.subn(mount_predicate,
        'if ((*iter)->Can_Be_Mounted)', menu)
    if storage_count != 1 or mount_count != 1:
        raise RuntimeError('Expected one storage and one mount menu predicate')
    anchor = re.search(r'if \(\(\*iter\)->Is_Storage\)\s*\{', menu).group()
    guard = ('\n#ifdef SHENG_PARTITION_POLICY\n'
             '\t\t\t\tif ((*iter)->Mount_Point == "/usb-otg" &&\n'
             '\t\t\t\t    (!(*iter)->Is_Present || (*iter)->Actual_Block_Device.empty())) continue;\n'
             '#endif')
    if guard not in menu:
        if menu.count(anchor) != 1:
            raise RuntimeError('Expected one storage picker')
        menu = menu.replace(anchor, anchor + guard)
    text = text[:menu_start] + menu + text[menu_end:]
    auto_label = 'Translate_Partition((*sysfs)->Mount_Point.c_str(), "autostorage", "Storage", "autostorage", "Storage");'
    usb_label = 'Translate_Partition((*sysfs)->Mount_Point.c_str(), "usbotg", "USB OTG", "usbotg", "USB OTG");'
    # The sysfs fallback otherwise overwrites the fixed USB mount-point name.
    label_marker = '// Keep the sheng USB placeholder named like the default TWRP entry.'
    if label_marker not in text:
        text = text.replace(usb_label, auto_label)
        if text.count(auto_label) != 1:
            raise RuntimeError('Expected one sysfs storage translation')
        text = text.replace(auto_label,
            '#ifdef SHENG_PARTITION_POLICY\n'
            '\t\t\t' + label_marker + '\n'
            '\t\t\tif ((*sysfs)->Mount_Point == "/usb-otg")\n'
            '\t\t\t\t' + usb_label + '\n'
            '\t\t\telse\n'
            '#endif\n\t\t\t\t' + auto_label)
    text = text.replace(usb_label, usb_label.replace('USB OTG', 'External storage'))
    # Refresh labels of already connected volumes on a language change as well.
    loop = 'for (sysfs = Partitions.begin(); sysfs != Partitions.end(); sysfs++) {'
    refresh = '''
#ifdef SHENG_PARTITION_POLICY
        if ((*sysfs)->SubPartition_Of == "/usb-otg" && (*sysfs)->Mount_Point.find("/usb-otg-") == 0) {
            const string name = gui_lookup("usbotg", "External storage") + " " + (*sysfs)->Mount_Point.substr(9);
            (*sysfs)->Display_Name = name;
            (*sysfs)->Storage_Name = name;
            continue;
        }
#endif'''
    if refresh not in text:
        if text.count(loop) != 1:
            raise RuntimeError('Expected one storage translation loop')
        text = text.replace(loop, loop + refresh)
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
    if (recovery/'orangefox.mk').is_file():
        patch_fox_otg_thread(recovery, updates)
    for path, content in updates.items():
        if path.read_text() != content:
            path.write_text(content)
    print('Applied sheng USB handoff, partition menus, and persist protection')

if __name__ == '__main__':
    main()
