#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Some SuperSpeed MTP -> ADB transitions remain at address zero while the PC
# retains the previous MTP device. Retry that unconfigured connection once.
# A configured connection and every OTG host connection are left alone.
gadget=/config/usb_gadget/g1
udc=/sys/class/udc/a600000.dwc3
role=/sys/class/usb_role/a600000.ssusb-role-switch/role
pending=/tmp/sheng303-usb-enumeration.pending
count=0
attempted=0
previous=

read_value() {
    value=
    IFS= read -r value 2>/dev/null < "$1"
}

ready() {
    [ "$(getprop sys.usb.config)" = "$mode" ] &&
    [ "$(getprop sys.usb.state)" = "$mode" ] &&
    [ "$(getprop sys.usb.configfs)" = 1 ] &&
    [ "$(getprop sys.usb.ffs.ready)" = 1 ] || return 1
    [ "$mode" != mtp,adb ] || [ "$(getprop sys.usb.ffs.mtp.ready)" = 1 ] || return 1
    read_value "$role"
    [ "$value" = device ] || return 1
    read_value "$udc/current_speed"
    case "$value" in super-speed|super-speed-plus) ;; *) return 1 ;; esac
    read_value "$gadget/UDC"
    [ "$value" = a600000.dwc3 ]
}

while true; do
    read_value "$udc/state"
    state=$value
    if [ "$state" = configured ]; then
        count=0
        attempted=0
        previous=
        [ ! -e "$pending" ] || rm -f "$pending"
    elif [ -e "$pending" ]; then
        mode=$(getprop sys.usb.config)
        read_value "$pending"
        if [ "$value" != "$mode" ]; then
            # A new mode unbinds the old gadget and creates its own connection.
            rm -f "$pending"
        elif ready; then
            # A role change during the disconnect must wait for device role and
            # fresh FunctionFS descriptors before completing this operation.
            if printf '%s' connect > "$udc/soft_connect"; then
                rm -f "$pending"
            fi
        fi
    elif [ "$state" = default ]; then
        mode=$(getprop sys.usb.config)
        case "$mode" in adb|mtp,adb) ;; *) count=0; sleep 0.5; continue ;; esac
        if [ "$mode" != "$previous" ]; then
            count=0
            attempted=0
            previous=$mode
        fi
        if [ "$attempted" = 0 ] && ready; then
            count=$((count + 1))
            if [ "$count" -ge 4 ]; then
                attempted=1
                # Recheck immediately before changing the gadget connection.
                read_value "$udc/state"
                if [ "$value" = default ] && ready; then
                    printf '%s\n' "$mode" > "$pending"
                    if printf '%s' disconnect > "$udc/soft_connect"; then
                        log -t sheng-usb "Retrying stalled $mode enumeration once"
                        sleep 1
                    else
                        rm -f "$pending"
                    fi
                fi
            fi
        else
            count=0
        fi
    else
        count=0
        # A new unbound configuration is a distinct connection attempt.
        read_value "$gadget/UDC"
        if [ "$value" != a600000.dwc3 ]; then
            attempted=0
            previous=
        fi
    fi
    sleep 0.5
done
