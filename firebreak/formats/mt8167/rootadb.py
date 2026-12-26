from __future__ import annotations

import gzip
import hashlib
import re
import struct
from pathlib import PurePosixPath
from typing import NamedTuple

from firebreak.formats.mt8167.sepolicy import patch_sepolicy
from firebreak.ui import FatalError

ALLOW_ADB_WIFI_SH = (
    b"#!/sbin/root-adb/busybox sh\n"
    b"set -u\n"
    b"LOG=/system/bin/log\n"
    b"log_err() {\n"
    b'    [ -x "$LOG" ] && "$LOG" -p e -t RootADB'
    b' "$1" 2>/dev/null || true\n'
    b'    echo "ROOT_ADB_FIREWALL: $1"'
    b" >/dev/kmsg 2>/dev/null || true\n"
    b"}\n"
    b"for bin in /system/bin/iptables"
    b" /system/bin/ip6tables; do\n"
    b'    if [ ! -x "$bin" ]; then\n'
    b'        log_err "missing executable $bin"\n'
    b"        continue\n"
    b"    fi\n"
    b'    if ! "$bin" -C INPUT -i wlan0 -p tcp'
    b" --dport 5555 -j ACCEPT 2>/dev/null; then\n"
    b'        "$bin" -I INPUT 1 -i wlan0 -p tcp'
    b" --dport 5555 -j ACCEPT \\\n"
    b'            || log_err "failed INPUT'
    b' tcp/5555 rule via $bin"\n'
    b"    fi\n"
    b'    if ! "$bin" -C OUTPUT -o wlan0 -p tcp'
    b" --sport 5555 -j ACCEPT 2>/dev/null; then\n"
    b'        "$bin" -I OUTPUT 1 -o wlan0 -p tcp'
    b" --sport 5555 -j ACCEPT \\\n"
    b'            || log_err "failed OUTPUT'
    b' tcp/5555 rule via $bin"\n'
    b"    fi\n"
    b"done\n"
)
ANDROID_ID_OFFSET = 576
ANDROID_ID_SIZE = 32
BOOT_MAX_SIZE = 0xF40000
BOOT_PAGE_SIZE = 2048
INIT_SCRIPT = (
    b"#!/bin/busybox sh\n"
    b"set -eu\n"
    b"BB=/bin/busybox\n"
    b"export PATH=/bin\n"
    b"umask 077\n"
    b"rescue() {\n"
    b"    trap - EXIT\n"
    b"    echo CRUMPET_ROOT_ADB_START_FAILED >/dev/console\n"
    b'    while :; do "$BB" sh </dev/console >/dev/console'
    b' 2>&1 || true; "$BB" sleep 1; done\n'
    b"}\n"
    b"trap rescue EXIT\n"
    b'for dir in proc sys dev run state newroot; do "$BB"'
    b' mkdir -p "/$dir"; done\n'
    b'"$BB" mount -t proc -o nosuid,nodev,noexec proc /proc\n'
    b'"$BB" mount -t sysfs -o nosuid,nodev,noexec sysfs /sys\n'
    b'"$BB" mount -t devtmpfs -o nosuid devtmpfs /dev'
    b' || "$BB" mount -t tmpfs -o mode=0755,nosuid tmpfs /dev\n'
    b"[ -c /dev/null ] || "
    b'"$BB" mknod -m 666 /dev/null c 1 3\n'
    b"[ -c /dev/console ] || "
    b'"$BB" mknod -m 600 /dev/console c 5 1\n'
    b'"$BB" mdev -s\n'
    b'"$BB" mount -t tmpfs -o nosuid,nodev,mode=0755 tmpfs /run\n'
    b"exec </dev/null >/dev/console 2>&1\n"
    b"echo CRUMPET_ROOT_ADB_START\n"
    b"slot=\n"
    b'for arg in $("$BB" cat /proc/cmdline); do\n'
    b'    case "$arg" in androidboot.slot_suffix=_a)'
    b" slot=a;; androidboot.slot_suffix=_b) slot=b;; esac\n"
    b"done\n"
    b'case "$slot" in a|b) ;; *) exit 1;; esac\n'
    b"system=\n"
    b"state=\n"
    b"for name in /sys/class/ubi/ubi*_*/name; do\n"
    b'    value=$("$BB" cat "$name")\n'
    b"    node=${name%/name}; node=${node##*/}\n"
    b'    case "$value" in\n'
    b'        "system_$slot") [ -z "$system" ];'
    b" system=$node;;\n"
    b'        userdata) [ -z "$state" ]; state=$node;;\n'
    b"    esac\n"
    b"done\n"
    b'[ -n "$system" ] && [ -n "$state" ]\n'
    b'[ -b "/dev/ubiblock${system#ubi}" ]\n'
    b'"$BB" mount -t squashfs -o ro'
    b' "/dev/ubiblock${system#ubi}" /newroot\n'
    b"/bin/busybox sh /root-adb/install-overlay.sh\n"
    b"for dir in proc sys dev; do\n"
    b'    "$BB" mount --move "/$dir" "/newroot/$dir"\n'
    b"done\n"
    b'"$BB" umount /newroot/sys\n'
    b'"$BB" umount /newroot/proc\n'
    b"trap - EXIT\n"
    b'exec "$BB" switch_root /newroot /init\n'
)
INSTALL_OVERLAY_SH = (
    b"#!/bin/busybox sh\n"
    b"set -eu\n"
    b"BB=/bin/busybox\n"
    b'if ! (cd /newroot && "$BB" sha256sum -c'
    b" /root-adb/checksums); then\n"
    b"    echo ROOT_ADB_SYSTEM_PROFILE_MISMATCH\n"
    b"    exit 0\n"
    b"fi\n"
    b'"$BB" mkdir /root-adb-sbin-original\n'
    b'"$BB" cp -a /newroot/sbin/. /root-adb-sbin-original/\n'
    b'"$BB" mount -t ramfs -o mode=0755,nodev'
    b" ramfs /newroot/sbin\n"
    b'"$BB" cp -a /root-adb-sbin-original/. /newroot/sbin/\n'
    b'"$BB" mkdir -m 0700 /newroot/sbin/root-adb\n'
    b"if [ -f /root-adb/seed-adb.sh ]; then\n"
    b'    "$BB" cp /bin/busybox'
    b" /newroot/sbin/root-adb/busybox\n"
    b'    "$BB" chmod 0755 /newroot/sbin/root-adb/busybox\n'
    b"fi\n"
    b"if [ -f /root-adb/adbd-root ]; then\n"
    b'    "$BB" cp /root-adb/adbd-root /newroot/sbin/adbd\n'
    b"fi\n"
    b"for src in /root-adb/*; do\n"
    b'    [ -f "$src" ] || continue\n'
    b"    name=${src#/root-adb/}\n"
    b'    case "$name" in\n'
    b"        install-overlay.sh|checksums|overlays|adbd-root)"
    b" continue ;;\n"
    b"    esac\n"
    b'    "$BB" cp -p "$src" "/newroot/sbin/root-adb/$name"\n'
    b"done\n"
    b"while IFS=' ' read -r src dst; do\n"
    b'    [ -n "$src" ] || continue\n'
    b'    [ -f "/newroot/sbin/root-adb/$src" ] || continue\n'
    b'    [ -f "/newroot/$dst" ] || continue\n'
    b'    mode=$("$BB" stat -c %a "/newroot/$dst")\n'
    b'    owner=$("$BB" stat -c %u:%g "/newroot/$dst")\n'
    b'    "$BB" chmod "$mode" "/newroot/sbin/root-adb/$src"\n'
    b'    "$BB" chown "$owner" "/newroot/sbin/root-adb/$src"\n'
    b'    "$BB" mount -o bind'
    b' "/newroot/sbin/root-adb/$src" "/newroot/$dst"\n'
    b"done < /root-adb/overlays\n"
    b"echo ROOT_ADB_RAM_OVERLAY_READY\n"
)
KERNEL_ADDR = 0x40008000
KERNEL_MAX_SIZE = 0x01000000
KERNEL_MIN_SIZE = 4096
MTK_HDR_SIZE = 512
MTK_MAGIC = 0x58881688
OTA_BLOCK_RC_SNIPPET = (
    "\n"
    "on boot\n"
    "    stop otad\n"
    "    stop ace_otad\n"
    "    stop update_engine\n"
    "\n"
    "on property:init.svc.otad=running\n"
    "    stop otad\n"
    "\n"
    "on property:init.svc.ace_otad=running\n"
    "    stop ace_otad\n"
    "\n"
    "on property:init.svc.update_engine=running\n"
    "    stop update_engine\n"
)
OTA_RC_SERVICE_MAP = (
    ("system/etc/init/init.ace.otad.rc", "ace_otad"),
    ("system/etc/init/on_demand_update_engine.rc", "update_engine"),
    ("init.mt8516.rc", "otad"),
)
RAMDISK_ADDR = 0x44000000

RAMDISK_MAX_SIZE = 0x400000

REQUIRED_SYSTEM_FILES = (
    "sbin/adbd",
    "init.rc",
    "sepolicy",
    "init.usb.rc",
    "init.mt8167.usb.rc",
)

SEED_ADB_SH = (
    b"#!/sbin/root-adb/busybox sh\n"
    b"set -eu\n"
    b"BB=/sbin/root-adb/busybox\n"
    b"umask 077\n"
    b"for name in /data /data/misc /data/misc/adb"
    b" /data/misc/adb/adb_keys; do\n"
    b'    [ ! -L "$name" ] || exit 1\n'
    b"done\n"
    b'"$BB" mkdir -p /data/misc/adb\n'
    b"keys=/data/misc/adb/adb_keys\n"
    b'if [ ! -e "$keys" ]; then : >"$keys"; fi\n'
    b'[ -f "$keys" ]\n'
    b'if ! "$BB" grep -q -F -x -f'
    b' /sbin/root-adb/host-adb.pub "$keys"; then\n'
    b"    printf '\\\\n' >>\"$keys\"\n"
    b'    "$BB" cat /sbin/root-adb/host-adb.pub >>"$keys"\n'
    b"fi\n"
    b'"$BB" chown 1000:2000 /data/misc/adb "$keys"\n'
    b'"$BB" chmod 2750 /data/misc/adb\n'
    b'"$BB" chmod 0640 "$keys"\n'
    b'"$BB" sync\n'
    b"echo ROOT_ADB_HOST_KEY_READY\n"
    b"[ -e /dev/usb-ffs/adb/ep0 ]\n"
    b"/system/bin/setprop crp.root_adb.keys_ready 1\n"
)

SHIM_PAD = 4096

SHIM_SIZE_OFFSET = 0x2C

TAGS_ADDR = 0x4E000000

USB_STUB = b"# Configured by /sbin/root-adb/init.root-adb.rc\n"

WLAN_ADB_FIREWALL_RC_SNIPPET = (
    "\n"
    "on property:sys.boot_completed=1\n"
    "    exec u:r:su:s0 root root --"
    " /sbin/root-adb/busybox sh /sbin/root-adb/allow-adb-wifi.sh\n"
    "\n"
    "on property:init.svc.def_firewall=stopped\n"
    "    exec u:r:su:s0 root root --"
    " /sbin/root-adb/busybox sh /sbin/root-adb/allow-adb-wifi.sh\n"
    "\n"
    "on property:init.svc.en_p2p_firewall=stopped\n"
    "    exec u:r:su:s0 root root --"
    " /sbin/root-adb/busybox sh /sbin/root-adb/allow-adb-wifi.sh\n"
)

ZIMAGE_MAGIC = 0x016F2818


class _PatchedFiles(NamedTuple):
    adbd: bytes
    sepolicy: bytes


class BootSource(NamedTuple):
    boot: bytes
    system_files: dict[str, bytes]
    host_key: bytes


class KitAssets(NamedTuple):
    shim: bytes
    busybox: bytes
    manifest: dict


def _align(size: int, page: int = BOOT_PAGE_SIZE) -> int:
    return ((size + page - 1) // page) * page


def _build_cpio(
    files: dict[str, tuple[bytes, int]],
    busybox: bytes,
) -> bytes:
    directories = (
        "bin",
        "dev",
        "proc",
        "sys",
        "run",
        "state",
        "newroot",
        "root-adb",
    )
    cpio = b"".join(newc_record(d, b"", 0o40755) for d in directories)
    files["bin/busybox"] = (busybox, 0o100755)
    for name, (value, mode) in files.items():
        cpio += newc_record(name, value, mode)
    cpio += newc_record("TRAILER!!!", b"", 0)
    return cpio


def _build_ramdisk_files(
    source: BootSource,
    *,
    block_ota: bool,
    ota_overlays: list[tuple[str, str, bytes]],
    patched: _PatchedFiles,
) -> dict[str, tuple[bytes, int]]:
    overlay_init_rc = (
        source.system_files["init.rc"] + b"\nimport /sbin/root-adb/init.root-adb.rc\n"
    )
    checked = list(REQUIRED_SYSTEM_FILES)
    for _, dst, _ in ota_overlays:
        if dst not in checked:
            checked.append(dst)
    checksums = "".join(
        f"{_sha256(source.system_files[name])}  {name}\n" for name in checked
    ).encode("ascii")
    overlay_pairs = [
        ("init.rc", "init.rc"),
        ("sepolicy", "sepolicy"),
        ("init.usb.rc", "init.usb.rc"),
        ("init.mt8167.usb.rc", "init.mt8167.usb.rc"),
    ]
    files: dict[str, tuple[bytes, int]] = {
        "init": (INIT_SCRIPT, 0o100755),
        "root-adb/adbd-root": (patched.adbd, 0o100750),
        "root-adb/allow-adb-wifi.sh": (ALLOW_ADB_WIFI_SH, 0o100700),
        "root-adb/checksums": (checksums, 0o100600),
        "root-adb/host-adb.pub": (source.host_key, 0o100600),
        "root-adb/init.mt8167.usb.rc": (USB_STUB, 0o100640),
        "root-adb/init.rc": (overlay_init_rc, 0o100640),
        "root-adb/init.root-adb.rc": (
            init_root_adb_rc(block_ota=block_ota),
            0o100600,
        ),
        "root-adb/init.usb.rc": (USB_STUB, 0o100640),
        "root-adb/install-overlay.sh": (INSTALL_OVERLAY_SH, 0o100700),
        "root-adb/seed-adb.sh": (SEED_ADB_SH, 0o100700),
        "root-adb/sepolicy": (patched.sepolicy, 0o100600),
    }
    for src_name, dst_rel, data in ota_overlays:
        files[f"root-adb/{src_name}"] = (data, 0o100644)
        overlay_pairs.append((src_name, dst_rel))
    files["root-adb/overlays"] = (
        "".join(f"{src} {dst}\n" for src, dst in overlay_pairs).encode("ascii"),
        0o100600,
    )
    return files


def _collect_ota_overlays(
    system_files: dict[str, bytes],
    *,
    block_ota: bool,
) -> list[tuple[str, str, bytes]]:
    if not block_ota:
        return []
    overlays: list[tuple[str, str, bytes]] = []
    for rel, svc_name in OTA_RC_SERVICE_MAP:
        if rel in system_files:
            patched_rc = disable_service_in_rc(system_files[rel], svc_name)
            if patched_rc is not None:
                stem = PurePosixPath(rel).name
                overlays.append((f"ota-{stem}", rel, patched_rc))
    return overlays


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_zimage(payload: bytes, *, label: str) -> None:
    if len(payload) < KERNEL_MIN_SIZE:
        raise FatalError(message=f"{label} too small for ARM zImage")
    magic, z_start, z_end = struct.unpack_from("<3I", payload, 0x24)
    if magic != ZIMAGE_MAGIC:
        raise FatalError(message=f"{label} missing ARM zImage magic")
    if z_start != 0 or not (KERNEL_MIN_SIZE <= z_end <= len(payload)):
        raise FatalError(message=f"{label} has invalid zImage bounds")


def _wrap_kernel(
    source_boot: bytes,
    shim: bytes,
    page: int,
    k_size: int,
) -> bytes:
    raw = source_boot[page + MTK_HDR_SIZE : page + k_size]
    already_shimmed = False
    if len(raw) >= len(shim):
        prior = bytearray(raw[: len(shim)])
        prior[SHIM_SIZE_OFFSET : SHIM_SIZE_OFFSET + 4] = shim[
            SHIM_SIZE_OFFSET : SHIM_SIZE_OFFSET + 4
        ]
        if bytes(prior) == shim:
            already_shimmed = True
    if already_shimmed:
        if len(raw) <= SHIM_PAD:
            raise FatalError(message="boot has only the shim, no kernel")
        kernel = raw[SHIM_PAD:]
    else:
        kernel = raw
    _validate_zimage(kernel, label="underlying kernel")
    wrapped = bytearray(shim.ljust(SHIM_PAD, b"\0") + kernel)
    struct.pack_into("<I", wrapped, SHIM_SIZE_OFFSET, len(wrapped))
    mtk = bytearray(source_boot[page : page + MTK_HDR_SIZE])
    struct.pack_into("<I", mtk, 4, len(wrapped))
    return bytes(mtk) + bytes(wrapped)


def _write_boot_image(
    *,
    kernel_section: bytes,
    page: int,
    ramdisk: bytes,
    source_boot: bytes,
) -> bytes:
    image = bytearray(source_boot[:page])
    struct.pack_into("<I", image, 8, len(kernel_section))
    struct.pack_into("<I", image, 16, len(ramdisk))
    struct.pack_into("<I", image, 24, 0)
    struct.pack_into("<I", image, 40, 0)
    board_name = b"USB+WLAN-RootADB"
    image[48:64] = board_name.ljust(16, b"\0")
    k_aligned = kernel_section.ljust(
        _align(len(kernel_section), page),
        b"\0",
    )
    r_aligned = ramdisk.ljust(_align(len(ramdisk), page), b"\0")
    image += k_aligned + r_aligned
    image[ANDROID_ID_OFFSET : ANDROID_ID_OFFSET + ANDROID_ID_SIZE] = android_id(
        image
    ) + bytes(ANDROID_ID_SIZE - 20)
    result = bytes(image)
    if len(result) > BOOT_MAX_SIZE:
        raise FatalError(message="boot image exceeds size limit")
    return result


def android_id(image: bytes) -> bytes:
    page = struct.unpack_from("<I", image, 36)[0]
    sizes = [struct.unpack_from("<I", image, off)[0] for off in (8, 16, 24, 40)]
    offsets = [page]
    for size in sizes[:-1]:
        offsets.append(offsets[-1] + _align(size, page))
    digest = hashlib.sha1()  # ruff: ignore[hashlib-insecure-hash-function]
    for offset, size in zip(offsets, sizes, strict=True):
        digest.update(image[offset : offset + size])
        digest.update(struct.pack("<I", size))
    return digest.digest()


def build_root_adb_image(
    source: BootSource,
    kit: KitAssets,
    *,
    block_ota: bool = True,
) -> bytes:
    for req in REQUIRED_SYSTEM_FILES:
        if req not in source.system_files:
            raise FatalError(message=f"missing system file: {req}")
    page, k_size, _r_size = validate_boot_image(source.boot)
    kernel_section = _wrap_kernel(source.boot, kit.shim, page, k_size)
    patched_adbd, _profile = patch_adbd(
        source.system_files["sbin/adbd"],
        kit.manifest,
    )
    patched_sepolicy = patch_sepolicy(source.system_files["sepolicy"])
    patched = _PatchedFiles(adbd=patched_adbd, sepolicy=patched_sepolicy)
    ota_overlays = _collect_ota_overlays(
        source.system_files,
        block_ota=block_ota,
    )
    files = _build_ramdisk_files(
        source,
        block_ota=block_ota,
        ota_overlays=ota_overlays,
        patched=patched,
    )
    ramdisk = gzip.compress(_build_cpio(files, kit.busybox), mtime=0)
    if len(ramdisk) > RAMDISK_MAX_SIZE:
        raise FatalError(message="ramdisk exceeds size limit")
    return _write_boot_image(
        kernel_section=kernel_section,
        page=page,
        ramdisk=ramdisk,
        source_boot=source.boot,
    )


def disable_service_in_rc(raw: bytes, service_name: str) -> bytes | None:
    section_re = re.compile(
        rb"^[ \t]*(?:service|on|import)(?:[ \t\r\n]|$)",
    )
    target_re = re.compile(
        rb"^[ \t]*service[ \t]+"
        + re.escape(service_name.encode("ascii"))
        + rb"(?:[ \t\r\n]|$)",
    )
    out: list[bytes] = []
    in_target = False
    changed = False
    prefix = b"# [ota-blocker] "
    for line in raw.splitlines(keepends=True):
        if target_re.match(line):
            out.append(prefix + line)
            in_target = True
            changed = True
        elif not in_target or section_re.match(line):
            out.append(line)
            in_target = False
        elif line.strip() == b"" or line.strip().startswith(b"#"):
            out.append(line)
        elif line[:1] in {b" ", b"\t"}:
            out.append(prefix + line)
        else:
            out.append(line)
            in_target = False
    return b"".join(out) if changed else None


def init_root_adb_rc(*, block_ota: bool = True) -> bytes:
    body = (
        "service adbd /sbin/adbd"
        " --root_seclabel=u:r:su:s0 --device_banner=device\n"
        "    class core\n"
        "    user root\n"
        "    group root shell system log input adb"
        " inet net_bt net_bt_admin sdcard_r sdcard_rw\n"
        "    socket adbd stream 0660 system system\n"
        "    disabled\n"
        "    seclabel u:r:su:s0\n"
        "\n"
        "on post-fs-data\n"
        "    restorecon /sbin/adbd\n"
        "    mkdir /dev/usb-ffs 0770 shell shell\n"
        "    mkdir /dev/usb-ffs/adb 0770 shell shell\n"
        "    restorecon_recursive /dev/usb-ffs\n"
        "    mount functionfs adb"
        " /dev/usb-ffs/adb uid=2000,gid=2000\n"
        "    setprop service.adb.tcp.port 5555\n"
        "    setprop service.adb.root 1\n"
        "    setprop sys.usb.configfs 0\n"
        "    setprop sys.usb.ffs.ready 0\n"
        "    write /sys/devices/platform/mt_usb/cmode 1\n"
        "    write /sys/class/android_usb/android0/enable 0\n"
        "    write /sys/class/android_usb/android0/idVendor"
        " 18d1\n"
        "    write /sys/class/android_usb/android0/idProduct"
        " d001\n"
        "    write /sys/class/android_usb/android0/"
        "iManufacturer Amazon\n"
        "    write /sys/class/android_usb/android0/"
        "iProduct RootADB\n"
        "    write /sys/class/android_usb/android0/"
        "iSerial ${ro.serialno}\n"
        "    write /sys/class/android_usb/android0/"
        "f_ffs/aliases adb\n"
        "    write /sys/class/android_usb/android0/"
        "functions adb\n"
        "    setprop sys.usb.config adb\n"
        "    exec u:r:su:s0 root root --"
        " /sbin/root-adb/busybox sh"
        " /sbin/root-adb/seed-adb.sh\n"
        "\n"
        "on property:crp.root_adb.keys_ready=1\n"
        "    restorecon_recursive /data/misc/adb\n"
        "    start adbd\n"
        "\n"
        "on property:sys.usb.ffs.ready=1\n"
        "    write /sys/class/android_usb/android0/enable 1\n"
        "    setprop sys.usb.state adb\n"
    )
    body += WLAN_ADB_FIREWALL_RC_SNIPPET
    if block_ota:
        body += OTA_BLOCK_RC_SNIPPET
    return body.encode("ascii")


def newc_record(name: str, data: bytes, mode: int) -> bytes:
    encoded = name.encode("utf-8") + b"\0"
    fields = (
        "00000000",
        f"{mode:08x}",
        "00000000",
        "00000000",
        "00000001",
        "00000000",
        f"{len(data):08x}",
        "00000000",
        "00000000",
        "00000000",
        "00000000",
        f"{len(encoded):08x}",
        "00000000",
    )
    header = b"070701" + "".join(fields).encode("ascii")
    pad_h = bytes((-(110 + len(encoded))) % 4)
    pad_d = bytes((-len(data)) % 4)
    return header + encoded + pad_h + data + pad_d


def patch_adbd(original: bytes, manifest: dict) -> tuple[bytes, str]:
    src_hash = _sha256(original)
    for spec in manifest.get("adbd_patches", []):
        if spec["source_sha256"] != src_hash:
            continue
        off = int(spec["offset"])
        expected = bytes.fromhex(spec["expected_hex"])
        replacement = bytes.fromhex(spec["replacement_hex"])
        if len(expected) != len(replacement):
            raise FatalError(message="adbd patch size mismatch")
        if original[off : off + len(expected)] != expected:
            raise FatalError(message="adbd bytes do not match profile")
        patched = bytearray(original)
        patched[off : off + len(replacement)] = replacement
        result = bytes(patched)
        if _sha256(result) != spec["patched_sha256"]:
            raise FatalError(message="patched adbd SHA-256 mismatch")
        return result, spec["name"]
    raise FatalError(
        message=f"unsupported adbd binary (sha256={src_hash})",
    )


def validate_adb_key(raw: bytes) -> bytes:
    text = raw.decode("ascii").strip()
    if not text or "\n" in text or "\r" in text:
        raise FatalError(message="ADB key must be a single ASCII line")
    if "PRIVATE" in text.upper():
        raise FatalError(message="refusing private key; pass adbkey.pub")
    parts = text.split()
    min_key_length = 600
    if not parts or len(parts[0]) < min_key_length:
        raise FatalError(message="invalid ADB public key")
    return (text + "\n").encode("ascii")


def validate_boot_image(image: bytes) -> tuple[int, int, int]:
    if len(image) < SHIM_PAD or image[:8] != b"ANDROID!":
        raise FatalError(message="not an Android boot image")
    fields = struct.unpack_from("<9I", image, 8)
    k_size, k_addr, r_size, r_addr = fields[:4]
    s_size, _s_addr, t_addr, page, dt_size = fields[4:]
    if page != BOOT_PAGE_SIZE:
        raise FatalError(message=f"unsupported page size: {page}")
    if s_size != 0 or dt_size != 0:
        raise FatalError(message="boot image has second/dt payload")
    expected = (KERNEL_ADDR, RAMDISK_ADDR, TAGS_ADDR)
    if (k_addr, r_addr, t_addr) != expected:
        raise FatalError(message="unsupported boot image load addresses")
    if k_size <= MTK_HDR_SIZE or k_size > KERNEL_MAX_SIZE:
        raise FatalError(message=f"invalid kernel size: {k_size}")
    if page + k_size > len(image):
        raise FatalError(message="boot image truncated")
    mtk_magic, mtk_payload = struct.unpack_from("<2I", image, page)
    if mtk_magic != MTK_MAGIC:
        raise FatalError(message="kernel missing MTK header")
    expected_payload = k_size - MTK_HDR_SIZE
    if mtk_payload != expected_payload or mtk_payload < KERNEL_MIN_SIZE:
        raise FatalError(message="MTK payload size mismatch")
    _validate_zimage(
        image[page + MTK_HDR_SIZE : page + k_size],
        label="kernel",
    )
    return page, k_size, r_size
