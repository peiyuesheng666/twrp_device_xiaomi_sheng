#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# FunctionFS readiness can precede the physical role change. Retry the guarded
# binder when the kernel enters device mode; never force a Type-C role or speed.
role=/sys/class/usb_role/a600000.ssusb-role-switch/role
previous=
while true; do
    current=
    IFS= read -r current < "$role"
    case "$current" in
        device|host|none)
            if [ "$current" != "$previous" ]; then
                setprop sys.sheng.usb.role "$current"
                previous=$current
            fi
            ;;
    esac
    sleep 0.2
done
