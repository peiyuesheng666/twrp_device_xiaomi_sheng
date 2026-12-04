#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# FunctionFS can become ready again while the Type-C port is disconnected or
# serving an OTG device. Never start the gadget controller in either state.
# Wait for ADSP before the boot-time role fallback. An earlier peripheral
# request makes PS5169 cache a failed CC orientation query until disconnect.
if [ "${1:-}" = --start-connected-device ]; then
    [ "$(getprop sys.sheng303.hardware.ready)" = 1 ] || exit 0
    role=/sys/class/usb_role/a600000.ssusb-role-switch/role
    [ "$(cat "$role" 2>/dev/null)" = none ] || exit 0
    [ "$(cat /sys/class/power_supply/usb/online 2>/dev/null)" = 1 ] || exit 0
    case "$(cat /sys/class/typec/port0/data_role 2>/dev/null)" in
        *'[device]'*) ;;
        *) exit 0 ;;
    esac
    platform=$(getprop ro.boot.usb.dwc3_msm)
    [ -n "$platform" ] || platform=a600000.ssusb
    [ "$(cat "$role" 2>/dev/null)" = none ] || exit 0
    printf '%s' peripheral > "/sys/bus/platform/devices/$platform/mode"
    exit $?
fi

gadget=/config/usb_gadget/g1
role=/sys/class/usb_role/a600000.ssusb-role-switch/role
controller=$(getprop sys.usb.controller)
[ -n "$controller" ] || exit 0
mode=$(getprop sys.usb.config)
case "$mode" in
    mtp,adb) product=0x4EE2; configuration=mtp_adb; first=ffs.mtp; second=ffs.adb ;;
    adb|sideload) product=0xD001; configuration=adb; first=ffs.adb; second= ;;
    fastboot) product=0x4EE0; configuration=fastboot; first=ffs.fastboot; second= ;;
    *) exit 0 ;;
esac

ready() {
    [ "$(getprop sys.usb.config)" = "$mode" ] &&
    [ "$(getprop sys.usb.configfs)" = 1 ] &&
    [ "$(getprop sys.usb.ffs.ready)" = 1 ] &&
    [ "$(cat "$role" 2>/dev/null)" = device ] || return 1
    [ "$mode" != mtp,adb ] || [ "$(getprop sys.usb.ffs.mtp.ready)" = 1 ]
}

ready || exit 0
lock=/tmp/sheng303-usb-mtp.lock
# Recovery's toybox mkdir reports success for an existing directory. Use a
# kernel lock, and explicitly pass fd 9 through mksh's close-on-exec handling.
# Keep the inode in place so overlapping invocations always lock the same file.
exec 9>"$lock" || exit 1
flock -n 9 9>&9 || exit 0
ready || exit 0

first_link=$gadget/configs/b.1/f1
second_link=$gadget/configs/b.1/f2
links_match() {
    [ "$(readlink -f "$first_link")" = "$gadget/functions/$first" ] || return 1
    if [ -n "$second" ]; then
        [ "$(readlink -f "$second_link")" = "$gadget/functions/$second" ]
    else
        [ ! -e "$second_link" ] && [ ! -L "$second_link" ]
    fi
}
bound=$(cat "$gadget/UDC") || exit 1
if [ "$bound" = "$controller" ]; then
    # Rewriting UDC also invokes the Qualcomm PHY resume path. A repeated
    # FunctionFS ready notification must not restart an already bound gadget.
    if links_match; then
        ready && setprop sys.usb.state "$mode"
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
printf '%s' "$product" > "$gadget/idProduct" || exit 1
printf '%s' "$configuration" > "$gadget/configs/b.1/strings/0x409/configuration" || exit 1
link_function "$gadget/functions/$first" "$first_link" || exit 1
if [ -n "$second" ]; then
    link_function "$gadget/functions/$second" "$second_link" || exit 1
fi
links_match || exit 1
# Recheck after configuring FunctionFS: unplug or an explicit USB-mode change
# may have arrived while this helper was preparing the unbound gadget.
ready || exit 0
printf '%s' "$controller" > "$gadget/UDC" || exit 1
ready && setprop sys.usb.state "$mode"
exit 0
