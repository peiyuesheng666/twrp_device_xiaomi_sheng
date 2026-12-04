#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# FunctionFS can become ready again while the Type-C port is disconnected or
# serving an OTG device. Never start the gadget controller in either state.
gadget=/config/usb_gadget/g1
role=/sys/class/usb_role/a600000.ssusb-role-switch/role
controller=$(getprop sys.usb.controller)
[ -n "$controller" ] || exit 0

ready() {
    [ "$(getprop sys.usb.config)" = mtp,adb ] &&
    [ "$(getprop sys.usb.configfs)" = 1 ] &&
    [ "$(getprop sys.usb.ffs.ready)" = 1 ] &&
    [ "$(getprop sys.usb.ffs.mtp.ready)" = 1 ] &&
    [ "$(cat "$role" 2>/dev/null)" = device ]
}

ready || exit 0
lock=/tmp/sheng303-usb-mtp.lock
mkdir "$lock" 2>/dev/null || exit 0
trap 'rmdir "$lock"' EXIT
ready || exit 0

mtp_link=$gadget/configs/b.1/f1
adb_link=$gadget/configs/b.1/f2
bound=$(cat "$gadget/UDC") || exit 1
if [ "$bound" = "$controller" ]; then
    # Rewriting UDC also invokes the Qualcomm PHY resume path. A repeated
    # FunctionFS ready notification must not restart an already bound gadget.
    if [ "$(readlink -f "$mtp_link")" = "$gadget/functions/ffs.mtp" ] &&
       [ "$(readlink -f "$adb_link")" = "$gadget/functions/ffs.adb" ]; then
        ready && setprop sys.usb.state mtp,adb
    fi
    exit 0
fi
case "$bound" in ''|none) ;; *) exit 1 ;; esac

link_function() {
    if [ -L "$2" ]; then
        # Configfs exposes relative targets even when ln used an absolute path.
        [ "$(readlink -f "$2")" = "$1" ]
    else
        ln -s "$1" "$2"
    fi
}

# Recovery's mksh may issue the trailing newline as a separate write, which
# numeric configfs stores reject. Send each attribute value without a newline.
printf '%s' 0x18D1 > "$gadget/idVendor" || exit 1
printf '%s' 0x4EE2 > "$gadget/idProduct" || exit 1
printf '%s' mtp_adb > "$gadget/configs/b.1/strings/0x409/configuration" || exit 1
link_function "$gadget/functions/ffs.mtp" "$mtp_link" || exit 1
link_function "$gadget/functions/ffs.adb" "$adb_link" || exit 1
# Recheck after configuring FunctionFS: unplug or an explicit USB-mode change
# may have arrived while this helper was preparing the unbound gadget.
ready || exit 0
printf '%s' "$controller" > "$gadget/UDC" || exit 1
ready && setprop sys.usb.state mtp,adb
exit 0
