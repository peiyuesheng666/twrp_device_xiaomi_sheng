#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
mkdir -p /tmp/sheng303
exec >> /tmp/sheng303/touch.log 2>&1
echo "Touch service start: $(cat /proc/uptime)"
i=0
while [ ! -c /dev/xiaomi-touch ] && [ "$i" -lt 100 ]; do
    sleep 0.1
    i=$((i+1))
done
[ -c /dev/xiaomi-touch ] || { echo "No /dev/xiaomi-touch after 10 seconds"; exit 1; }
# The stock no-flash driver queues its first firmware load 14 seconds after
# probe. Use its existing, mutex-protected reload interface once the panel is
# awake, before starting the report daemon. Never reload on a daemon restart.
attempt=/tmp/sheng303/touch-fw-attempted
firmware=/lib/firmware/novatek_nt36532_n81a_fw_csot.bin
if [ ! -e "$attempt" ] && [ -r "$firmware" ] && [ -w /proc/xm_htc_sw_reset ]; then
    panel_wait=0
    while [ "$panel_wait" -lt 30 ]; do
        brightness=0
        IFS= read -r brightness < /sys/class/backlight/panel0-backlight/brightness
        if [ "$brightness" -gt 0 ] 2>/dev/null; then
            : > "$attempt"
            echo "Early touch firmware start: $(cat /proc/uptime)"
            if printf '%s' 1 > /proc/xm_htc_sw_reset; then
                cat /proc/nvt_fw_version || echo 'Early touch firmware version unavailable'
            else
                echo 'Early touch firmware request failed; keeping stock boot update'
            fi
            echo "Early touch firmware end: $(cat /proc/uptime)"
            break
        fi
        sleep 0.1
        panel_wait=$((panel_wait+1))
    done
fi
echo "Touch report daemon start: $(cat /proc/uptime)"
exec /system/bin/sh /system/bin/sheng303-run /odm/bin/touch_report_debug
