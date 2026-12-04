# sheng partition menus

TWRP and OrangeFox hide Super from wipe and partition-management lists.
Super remains available for image flashing and backup. Cache is not a real
cache partition on sheng: the old rescue-to-cache mapping is removed entirely.
The seven raw image partitions (boot, init_boot, vendor_boot, recovery, dtbo,
vbmeta, and vbmeta_system) remain in image flashing and backup selectors but are
hidden from advanced wipe and other wipe-like lists. Existing Data,
Dalvik and internal-storage choices remain available. Raw image selectors use
exact partition identifiers.

Recovery requests mtp,adb at boot so ADB does not start in an ADB-only mode
and then get torn down as MTP initializes. MTP enable/disable transitions wait
only for init to acknowledge disconnection before changing descriptors. This
wait is bounded to one second and a failure stops the transition. There is no
fixed settling sleep or synchronous wait for adb/mtp,adb: the guarded init
helper binds asynchronously when the device role and FunctionFS are ready.
In particular, toggling MTP while disconnected or serving OTG must not wait
three seconds for a gadget state that cannot exist in that role.
When stopping MTP, recovery retains the child PID through waitpid and retries
an interrupted wait. It does not pass the cleared mtppid (zero), which could
reap an unrelated child from recovery's process group.

`persist` remains read-only and mountable. It is excluded from image flashing,
manual wipe and partition tools. Both the fstab capabilities and the actual
wipe/image-flash methods enforce this restriction. This protects Recovery's
own operations; arbitrary shell commands or third-party installers are outside
this menu policy.

The mount menu retains the logical filesystems from the official 303 fstab,
metadata, Data and persist, and adds read-only firmware from the active
slot's modem partition. Raw image partitions cannot be mounted as filesystems.

The backup picker explicitly enables the eight mountable logical filesystems:
system, system_ext, product, mi_ext, odm, vendor, system_dlkm and vendor_dlkm. It
also exposes the seven raw image partitions for image backups. Persist and
firmware remain excluded from backup and restore. The Backup and image-flash
selectors show all eight names inside the Super label.

Raw image wipes use the frontend's block-discard implementation instead of
filesystem formatting or rm-rf. Attempts to reformat a raw target are rejected.
Before discarding super, all listed logical filesystems must unmount
successfully; failure stops the operation. The native confirmation flow still
applies. These targets are not added to factory-reset defaults.

## Build and verification

Run `bash device/xiaomi/sheng/tools/build.sh <source-root>` in an Android 12.1
recovery checkout. This applies the common platform fixes and the sheng-only
partition patch, then generates the selected frontend's theme. Partition
changes compile only when `TARGET_DEVICE` is `sheng`.

The build script temporarily limits vendorsetup hooks to sheng so unrelated
device trees cannot export another device's Fox settings or apply other
hardware patches. It removes its temporary allowlist after envsetup.

Run `python3 device/xiaomi/sheng/tools/verify-partition-policy.py --source
<source-root>`. The test compiles the actual frontend mount, backup, image-flash and partition
menu branches plus wipe/flash protection with simulated block I/O. It checks
logical and raw backup entries, hidden advanced-wipe targets, image-flash
visibility, complete Super labels, menu consistency, persist rejection,
absent-device handling, raw-format rejection, unmount failures, discard failures,
and super unmount ordering. It does not
write to physical partitions. A physical-device boot and GUI check is still
required for newly built images.

## NTFS external storage

TW_INCLUDE_NTFS_3G includes mount.ntfs, fsck.ntfs and mkfs.ntfs plus their
shared libraries. The existing frontend NTFS-3G/FUSE mount path supports NTFS
USB storage without depending on an in-kernel NTFS driver. Device mounting
and read/write behavior still require a physical USB drive test.

USB OTG uses the a600000.ssusb sysfs controller path with upstream coldboot
and hotplug discovery. Disk letters are assigned dynamically; internal UFS
devices cannot match this USB-only prefix. Upstream discovers each partition
on the matched disk and falls back to the whole disk for unpartitioned media.

Storage and mount menus retain the upstream predicates (Is_Storage and
Can_Be_Mounted). Removable USB placeholders stay available in the mount list
and install-page storage picker before a disk is present; availability does not
add another filter to those menus.

The sheng /usb-otg sysfs placeholder uses the default TWRP usbotg translation
(USB OTG) in both frontends, instead of being overwritten by the generic
autostorage label (Storage / 存储). Both mount and install pickers consume the
same partition names. Discovered volumes retain their numeric suffixes, and
unrelated sysfs storage keeps the upstream autostorage translation.

The MTP FunctionFS-ready trigger invokes sheng303-usb-mtp. It binds UDC only
while the Type-C role is device, validates both FunctionFS readiness flags,
and avoids rewriting an already bound controller. This prevents readiness
retries from requesting Qualcomm PHY resume while disconnected or in OTG host
mode. The helper also rechecks the role immediately before binding. It does
not force a reported USB speed; SuperSpeed negotiation remains a physical
controller/PHY operation that requires device testing. Run
`python3 tools/verify-usb-mtp.py` for the isolated configfs/sysfs checks.

Configfs function links are compared after readlink -f resolves the kernel's
relative link targets. Attribute values are written without a trailing newline:
on the actual recovery shell, printf '%s\n' to an unbound gadget's idVendor
returns EINVAL, while printf '%s' succeeds. The v8 trace failed at that first
attribute write before reaching UDC. Plain-file checks cannot reproduce this
configfs store behavior; physical MTP and SuperSpeed tests remain necessary.

The same guarded helper now handles ADB, sideload and fastboot. The sheng build
patch replaces all three unconditional core init bind actions; it does not add
a competing binder. Their product IDs and FunctionFS functions stay upstream.
The external-drive trace showed core ADB readiness binding UDC after disconnect,
raising an unbalanced-IRQ warning, then retrying while the port was a host.
The helper validates the current mode and role again before any bind, and
preserves an existing binding instead of repeatedly writing UDC.

A read-only role monitor publishes kernel role transitions to init. Entering
device mode retries the helper, covering FunctionFS readiness arriving before
the role switch. The monitor does not force roles, change PHY settings or
unbind gadgets. Run `python3 tools/verify-usb-guard.py --source <source-root>`
for all four modes, failed and late transitions, and actual role-loop checks.

OrangeFox's OTG callback and file-manager refresh use /usb-otg on sheng,
matching the fstab instead of its hard-coded /usb_otg path. The callback also
finishes unmounting after the block remove event clears Primary_Block_Device.
Other devices retain the original paths and callback behavior. Run
`python3 tools/verify-fox-otg.py --source <orangefox-source-root>` to compile
and exercise the actual callback with simulated insert/remove/reinsert events.
This does not make a disk enumerate when the USB host sees only a hub.

Physical v10 boot exposed a recovery-toolbox difference: toybox mkdir returns
success even when the requested lock directory already exists, so directory
locking did not serialize the two init actions. The binder now keeps a stable
lock-file inode and uses flock. Explicit `9>&9` passes fd 9 through recovery
mksh to the flock process; without that redirection this shell closes the fd
on exec. Native contention and lock-release checks are required in addition
to the host-file tests.

The boot-time peripheral fallback waits for sys.sheng303.hardware.ready and
only acts on a connected Type-C device cable while the kernel role is none.
The v11 trace showed the old property action requesting device mode at 5.07s,
PS5169 caching a failed orientation query (-19) at 5.21s, and ADSP readiness
at 7.79s. Without moving the cable, a native software disconnect/reconnect
after readiness changed current_speed from high-speed to super-speed and
PS5169's orientation from -19 to 1. MiCode's sheng-u-oss ps5169.c confirms
the failed query is cached in flip until disconnect. The fallback leaves an
existing host/device role and disconnected cables alone, and never writes
a speed or orientation override. The role monitor still handles binding.

The stock Novatek no-flash driver registers input at 2.89s but queues its first
firmware load 14 seconds later (16.99s in v11), leaving a gap after the UI opens.
The touch service now requests the driver's existing xm_htc_sw_reset firmware
reload once, after the panel backlight is on and before starting the report
daemon. A RAM marker prevents repeats when that daemon restarts. The native
awake-panel request completed in 99.6ms with fw_ver=19; requesting it while
the panel is asleep fails, so the brightness guard is required. The original
driver boot work remains available. Verify early-boot timing on the device;
host checks cannot establish when a real touch becomes responsive.

The SuperSpeed enumeration monitor retries a stalled ADB or MTP+ADB connection
once through the UDC soft_connect interface. A v15 native failure left the UDC
at default/address zero while the Windows hub still reported the preceding MTP
PID. A one-second soft disconnect followed by connect restored configured
SuperSpeed ADB without changing functions or descriptors. The monitor waits
four half-second observations, checks device role and current FunctionFS
readiness again, and leaves configured, USB 2, host, sideload and fastboot
connections alone. A pending marker lets a restarted monitor finish its own
disconnect only after the device role and readiness return. A mode change
cancels that marker because init owns the new configuration.

Run `python3 tools/verify-usb-enumeration.py` for the synthetic transition checks.
The actual candidate passed eight native GUI MTP toggles with PC ADB protocol
acknowledgements and configured SuperSpeed after each; four stalled returns to
ADB used the retry. This is a bounded recovery for the observed enumeration
failure, not a demonstrated kernel fix or an OTG repair. The latest physical
OTG trace still enumerated only the hub and no downstream disk, so filesystem
mounting cannot succeed yet. Kernel and all 338 modules match the earlier TWRP
image that did enumerate a disk; electrical tuning changes lack evidence.

A subsequent v16 native capture enumerated the 214b:7250 hub and 346d:5678
disk, then mounted both sdg partitions (exFAT and FAT) at USB 2 speed. It also
exposed duplicate child partition objects and simultaneous exfat-fuse commands:
one mount succeeded, the other reported a nonempty mountpoint and fell back
to vfat with zero size. OrangeFox's battery monitor was calling the OTG
callback concurrently with the GUI's hotplug handler. On sheng, polling now
runs once per second on that GUI thread, after queued uevent handling and
before page updates. Other OrangeFox devices keep the battery-thread callback;
TWRP does not have that OrangeFox polling thread. The default USB OTG paths,
names and storage selectors remain unchanged. verify-fox-otg.py checks call
placement and compiles the actual callback and polling code. Real post-change
disk and UI validation is still required; the earlier enumeration failures
must not be described as conclusively repaired by this concurrency fix.
