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
    # OrangeFox quick locations look for /usb_otg. Multi-partition media
    # has numbered mount points, so link to the largest mounted volume.
    if [ "$current" = host ]; then
        best=0
        target=
        while read -r dev path rest; do
            case "$path" in /usb-otg|/usb-otg-[0-9]*) ;; *) continue ;; esac
            size=$(stat -f -c %b "$path" 2>/dev/null) || continue
            if [ "$size" -gt "$best" ]; then best=$size; target=$path; fi
        done < /proc/mounts
        if [ -n "$target" ]; then
            if [ ! -e /usb_otg ] || [ -L /usb_otg ]; then
                [ "$(readlink /usb_otg)" = "$target" ] || ln -snf "$target" /usb_otg
            fi
        elif [ -L /usb_otg ]; then unlink /usb_otg; fi
    elif [ -L /usb_otg ]; then unlink /usb_otg; fi
    sleep 0.2
done
