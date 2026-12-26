from __future__ import annotations

import gzip
import hashlib
import struct

import pytest

from firebreak.formats.mt8167 import rootadb
from firebreak.ui import FatalError

KERNEL_MIN = rootadb.KERNEL_MIN_SIZE
MTK_HDR = rootadb.MTK_HDR_SIZE
MTK_MAGIC = rootadb.MTK_MAGIC
PAGE = rootadb.BOOT_PAGE_SIZE
ZIMAGE_MAGIC = rootadb.ZIMAGE_MAGIC
_align = rootadb._align  # ruff: ignore[private-member-access]
_build_cpio = rootadb._build_cpio  # ruff: ignore[private-member-access]
_collect_ota_overlays = rootadb._collect_ota_overlays  # ruff: ignore[private-member-access]
_validate_zimage = rootadb._validate_zimage  # ruff: ignore[private-member-access]
_wrap_kernel = rootadb._wrap_kernel  # ruff: ignore[private-member-access]


def _make_adbd_and_manifest() -> tuple[bytes, dict]:
    original = b"\x00" * 4 + b"\xaa\xbb\xcc\xdd" + b"\x00" * 100
    patched = bytearray(original)
    patched[4:8] = b"\x11\x22\x33\x44"
    manifest = {
        "adbd_patches": [
            {
                "expected_hex": "aabbccdd",
                "name": "test-profile",
                "offset": 4,
                "patched_sha256": _sha256(bytes(patched)),
                "replacement_hex": "11223344",
                "source_sha256": _sha256(original),
            }
        ],
    }
    return original, manifest


def _make_boot_image(
    kernel_payload_size: int = 8192,
    *,
    ramdisk: bytes | None = None,
) -> bytes:
    kernel = _make_kernel(kernel_payload_size)
    mtk = _make_mtk_header(len(kernel))
    kernel_section = mtk + kernel
    k_size = len(kernel_section)
    if ramdisk is None:
        ramdisk = gzip.compress(b"fake", mtime=0)
    header = bytearray(PAGE)
    header[:8] = b"ANDROID!"
    struct.pack_into("<I", header, 8, k_size)
    struct.pack_into("<I", header, 12, rootadb.KERNEL_ADDR)
    struct.pack_into("<I", header, 16, len(ramdisk))
    struct.pack_into("<I", header, 20, rootadb.RAMDISK_ADDR)
    struct.pack_into("<I", header, 24, 0)
    struct.pack_into("<I", header, 32, rootadb.TAGS_ADDR)
    struct.pack_into("<I", header, 36, PAGE)
    struct.pack_into("<I", header, 40, 0)
    k_aligned = kernel_section.ljust(
        _align(len(kernel_section), PAGE),
        b"\0",
    )
    r_aligned = ramdisk.ljust(_align(len(ramdisk), PAGE), b"\0")
    return bytes(header) + k_aligned + r_aligned


def _make_kernel(size: int = 8192) -> bytes:
    kernel = bytearray(size)
    struct.pack_into("<3I", kernel, 0x24, ZIMAGE_MAGIC, 0, size)
    return bytes(kernel)


def _make_mtk_header(payload_size: int) -> bytes:
    mtk = bytearray(MTK_HDR)
    struct.pack_into("<II", mtk, 0, MTK_MAGIC, payload_size)
    return bytes(mtk)


def _make_shim(kernel_size: int = 8192) -> bytes:
    shim = bytearray(256)
    struct.pack_into("<I", shim, rootadb.SHIM_SIZE_OFFSET, kernel_size)
    return bytes(shim)


def _make_system_files() -> dict[str, bytes]:
    return {
        "init.mt8167.usb.rc": b"on mt8167\n    start mt\n",
        "init.rc": b"on boot\n    start something\n",
        "init.usb.rc": b"on usb\n    start usb\n",
        "sbin/adbd": b"\x00" * 108,
        "sepolicy": b"\x00" * 64,
    }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_align_rounds_up() -> None:
    assert _align(1, 2048) == 2048
    assert _align(2048, 2048) == 2048
    assert _align(2049, 2048) == 4096
    assert _align(0, 2048) == 0


def test_android_id_changes_with_content() -> None:
    img1 = _make_boot_image(kernel_payload_size=8192)
    img2 = _make_boot_image(kernel_payload_size=16384)
    assert rootadb.android_id(img1) != rootadb.android_id(img2)


def test_android_id_is_deterministic() -> None:
    image = _make_boot_image()
    assert rootadb.android_id(image) == rootadb.android_id(image)


def test_android_id_returns_20_bytes() -> None:
    image = _make_boot_image()
    result = rootadb.android_id(image)
    assert len(result) == 20


def test_build_cpio_contains_directories_and_trailer() -> None:
    files: dict[str, tuple[bytes, int]] = {
        "test_file": (b"content", 0o100644),
    }
    cpio = _build_cpio(files, b"\x7fELF" + b"\0" * 100)
    assert b"070701" in cpio
    assert b"TRAILER!!!\x00" in cpio
    assert b"bin\x00" in cpio
    assert b"dev\x00" in cpio
    assert b"test_file\x00" in cpio
    assert b"bin/busybox\x00" in cpio


def test_build_root_adb_image_board_name(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        rootadb,
        "patch_sepolicy",
        lambda raw, **_: raw,
    )
    original_adbd = b"\x00" * 4 + b"\xaa\xbb\xcc\xdd" + b"\x00" * 100
    patched_adbd = bytearray(original_adbd)
    patched_adbd[4:8] = b"\x11\x22\x33\x44"
    manifest = {
        "adbd_patches": [
            {
                "expected_hex": "aabbccdd",
                "name": "test-profile",
                "offset": 4,
                "patched_sha256": _sha256(bytes(patched_adbd)),
                "replacement_hex": "11223344",
                "source_sha256": _sha256(original_adbd),
            }
        ],
    }
    files = _make_system_files()
    files["sbin/adbd"] = original_adbd
    boot = _make_boot_image()
    source = rootadb.BootSource(
        boot=boot,
        host_key=b"K" * 700 + b"\n",
        system_files=files,
    )
    kit = rootadb.KitAssets(
        busybox=b"\x7fELF" + b"\0" * 100,
        manifest=manifest,
        shim=_make_shim(),
    )
    result = rootadb.build_root_adb_image(source, kit)
    assert result[48:64] == b"USB+WLAN-RootADB"


def test_build_root_adb_image_produces_valid_image(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        rootadb,
        "patch_sepolicy",
        lambda raw, **_: raw,
    )
    original_adbd = b"\x00" * 4 + b"\xaa\xbb\xcc\xdd" + b"\x00" * 100
    patched_adbd = bytearray(original_adbd)
    patched_adbd[4:8] = b"\x11\x22\x33\x44"
    manifest = {
        "adbd_patches": [
            {
                "expected_hex": "aabbccdd",
                "name": "test-profile",
                "offset": 4,
                "patched_sha256": _sha256(bytes(patched_adbd)),
                "replacement_hex": "11223344",
                "source_sha256": _sha256(original_adbd),
            }
        ],
    }
    files = _make_system_files()
    files["sbin/adbd"] = original_adbd
    boot = _make_boot_image()
    source = rootadb.BootSource(
        boot=boot,
        host_key=b"K" * 700 + b"\n",
        system_files=files,
    )
    kit = rootadb.KitAssets(
        busybox=b"\x7fELF" + b"\0" * 100,
        manifest=manifest,
        shim=_make_shim(),
    )
    result = rootadb.build_root_adb_image(source, kit)
    assert result[:8] == b"ANDROID!"
    assert len(result) <= rootadb.BOOT_MAX_SIZE
    k_size = struct.unpack_from("<I", result, 8)[0]
    r_size = struct.unpack_from("<I", result, 16)[0]
    assert k_size > 0
    assert r_size > 0
    r_off = PAGE + _align(k_size, PAGE)
    ramdisk_data = result[r_off : r_off + r_size]
    cpio = gzip.decompress(ramdisk_data)
    assert b"070701" in cpio
    assert b"init\x00" in cpio
    assert b"bin/busybox\x00" in cpio
    assert b"root-adb/sepolicy\x00" in cpio


def test_build_root_adb_image_rejects_missing_system_file() -> None:
    files = _make_system_files()
    del files["sbin/adbd"]
    boot = _make_boot_image()
    source = rootadb.BootSource(
        boot=boot,
        host_key=b"K" * 700 + b"\n",
        system_files=files,
    )
    kit = rootadb.KitAssets(
        busybox=b"\x7fELF" + b"\0" * 100,
        manifest={},
        shim=_make_shim(),
    )
    with pytest.raises(FatalError, match="missing system file"):
        rootadb.build_root_adb_image(source, kit)


def test_build_root_adb_image_with_ota_overlays(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        rootadb,
        "patch_sepolicy",
        lambda raw, **_: raw,
    )
    original_adbd = b"\x00" * 4 + b"\xaa\xbb\xcc\xdd" + b"\x00" * 100
    patched_adbd = bytearray(original_adbd)
    patched_adbd[4:8] = b"\x11\x22\x33\x44"
    manifest = {
        "adbd_patches": [
            {
                "expected_hex": "aabbccdd",
                "name": "test-profile",
                "offset": 4,
                "patched_sha256": _sha256(bytes(patched_adbd)),
                "replacement_hex": "11223344",
                "source_sha256": _sha256(original_adbd),
            }
        ],
    }
    files = _make_system_files()
    files["sbin/adbd"] = original_adbd
    files["init.mt8516.rc"] = b"service otad /bin/otad\n    class main\n"
    boot = _make_boot_image()
    source = rootadb.BootSource(
        boot=boot,
        host_key=b"K" * 700 + b"\n",
        system_files=files,
    )
    kit = rootadb.KitAssets(
        busybox=b"\x7fELF" + b"\0" * 100,
        manifest=manifest,
        shim=_make_shim(),
    )
    result = rootadb.build_root_adb_image(source, kit, block_ota=True)
    assert result[:8] == b"ANDROID!"
    r_off = PAGE + _align(struct.unpack_from("<I", result, 8)[0], PAGE)
    r_size = struct.unpack_from("<I", result, 16)[0]
    cpio = gzip.decompress(result[r_off : r_off + r_size])
    assert b"ota-init.mt8516.rc" in cpio


def test_build_root_adb_image_without_ota(
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        rootadb,
        "patch_sepolicy",
        lambda raw, **_: raw,
    )
    original_adbd = b"\x00" * 4 + b"\xaa\xbb\xcc\xdd" + b"\x00" * 100
    patched_adbd = bytearray(original_adbd)
    patched_adbd[4:8] = b"\x11\x22\x33\x44"
    manifest = {
        "adbd_patches": [
            {
                "expected_hex": "aabbccdd",
                "name": "test-profile",
                "offset": 4,
                "patched_sha256": _sha256(bytes(patched_adbd)),
                "replacement_hex": "11223344",
                "source_sha256": _sha256(original_adbd),
            }
        ],
    }
    files = _make_system_files()
    files["sbin/adbd"] = original_adbd
    boot = _make_boot_image()
    source = rootadb.BootSource(
        boot=boot,
        host_key=b"K" * 700 + b"\n",
        system_files=files,
    )
    kit = rootadb.KitAssets(
        busybox=b"\x7fELF" + b"\0" * 100,
        manifest=manifest,
        shim=_make_shim(),
    )
    result = rootadb.build_root_adb_image(source, kit, block_ota=False)
    assert result[:8] == b"ANDROID!"


def test_collect_ota_overlays_empty_when_disabled() -> None:
    files = _make_system_files()
    result = _collect_ota_overlays(files, block_ota=False)
    assert result == []


def test_collect_ota_overlays_finds_matching_rc() -> None:
    files = _make_system_files()
    files["init.mt8516.rc"] = b"service otad /bin/otad\n    class main\n"
    result = _collect_ota_overlays(files, block_ota=True)
    assert len(result) == 1
    assert result[0][0] == "ota-init.mt8516.rc"


def test_collect_ota_overlays_skips_nonmatching_service() -> None:
    files = _make_system_files()
    files["init.mt8516.rc"] = b"service other /bin/other\n    class main\n"
    result = _collect_ota_overlays(files, block_ota=True)
    assert result == []


def test_disable_service_in_rc_comments_target() -> None:
    rc = (
        b"service otad /system/bin/otad\n"
        b"    class main\n"
        b"    user root\n"
        b"\n"
        b"service other /system/bin/other\n"
        b"    class main\n"
    )
    result = rootadb.disable_service_in_rc(rc, "otad")
    assert result is not None
    assert b"# [ota-blocker] service otad" in result
    assert b"# [ota-blocker]     class main" in result
    assert b"# [ota-blocker]     user root" in result
    assert b"service other /system/bin/other\n" in result
    assert result.count(b"# [ota-blocker]") == 3


def test_disable_service_in_rc_handles_non_indented_line() -> None:
    rc = b"service otad /system/bin/otad\nsomething_not_indented\non boot\n"
    result = rootadb.disable_service_in_rc(rc, "otad")
    assert result is not None
    assert b"something_not_indented\n" in result
    lines = result.split(b"\n")
    for line in lines:
        if b"something_not_indented" in line:
            assert not line.startswith(b"# [ota-blocker]")


def test_disable_service_in_rc_preserves_comments_and_blanks() -> None:
    rc = b"service otad /system/bin/otad\n    # a comment\n\n    class main\n"
    result = rootadb.disable_service_in_rc(rc, "otad")
    assert result is not None
    assert b"    # a comment\n" in result
    assert b"\n" in result


def test_disable_service_in_rc_returns_none_when_absent() -> None:
    rc = b"service other /system/bin/other\n    class main\n"
    result = rootadb.disable_service_in_rc(rc, "otad")
    assert result is None


def test_disable_service_in_rc_stops_at_new_section() -> None:
    rc = b"service otad /system/bin/otad\n    class main\non boot\n    start other\n"
    result = rootadb.disable_service_in_rc(rc, "otad")
    assert result is not None
    assert b"on boot\n" in result
    for line in result.splitlines(keepends=True):
        if line.strip().startswith(b"on boot"):
            assert not line.startswith(b"# [ota-blocker]")
        if b"start other" in line:
            assert not line.startswith(b"# [ota-blocker]")


def test_init_root_adb_rc_includes_ota_block() -> None:
    rc = rootadb.init_root_adb_rc(block_ota=True)
    assert b"stop otad" in rc
    assert b"stop ace_otad" in rc
    assert b"service adbd" in rc


def test_init_root_adb_rc_includes_wlan_firewall() -> None:
    rc = rootadb.init_root_adb_rc()
    assert b"allow-adb-wifi.sh" in rc


def test_init_root_adb_rc_is_ascii() -> None:
    rc = rootadb.init_root_adb_rc()
    rc.decode("ascii")


def test_init_root_adb_rc_without_ota_block() -> None:
    rc = rootadb.init_root_adb_rc(block_ota=False)
    assert b"stop otad" not in rc
    assert b"service adbd" in rc


def test_newc_record_contains_name_and_data() -> None:
    record = rootadb.newc_record("test", b"data", 0o100644)
    assert b"test\0" in record
    assert b"data" in record


def test_newc_record_encodes_file_size() -> None:
    data = b"hello world"
    record = rootadb.newc_record("f", data, 0o100644)
    header_text = record[:110].decode("ascii")
    assert f"{len(data):08x}" in header_text


def test_newc_record_encodes_mode() -> None:
    record = rootadb.newc_record("f", b"", 0o100755)
    header_text = record[:110].decode("ascii")
    assert "000081ed" in header_text


def test_newc_record_header_length() -> None:
    record = rootadb.newc_record("a", b"", 0o40755)
    assert record[:6] == b"070701"
    assert len(record[:110]) == 110


def test_newc_record_pads_to_4_byte_boundary() -> None:
    record = rootadb.newc_record("ab", b"x", 0o100644)
    assert len(record) % 4 == 0


def test_newc_record_starts_with_magic() -> None:
    record = rootadb.newc_record("hello", b"world", 0o100644)
    assert record[:6] == b"070701"


def test_patch_adbd_applies_matching_profile() -> None:
    original, manifest = _make_adbd_and_manifest()
    result, name = rootadb.patch_adbd(original, manifest)
    assert name == "test-profile"
    assert result[4:8] == b"\x11\x22\x33\x44"


def test_patch_adbd_rejects_bad_patched_sha() -> None:
    original, manifest = _make_adbd_and_manifest()
    manifest["adbd_patches"][0]["patched_sha256"] = "badhash"
    with pytest.raises(FatalError, match="patched adbd SHA-256"):
        rootadb.patch_adbd(original, manifest)


def test_patch_adbd_rejects_mismatched_bytes_at_offset() -> None:
    original, manifest = _make_adbd_and_manifest()
    manifest["adbd_patches"][0]["expected_hex"] = "deadbeef"
    with pytest.raises(FatalError, match="adbd bytes do not match"):
        rootadb.patch_adbd(original, manifest)


def test_patch_adbd_rejects_nonmatching_hash() -> None:
    original, manifest = _make_adbd_and_manifest()
    manifest["adbd_patches"][0]["source_sha256"] = "wrong"
    with pytest.raises(FatalError, match="unsupported adbd binary"):
        rootadb.patch_adbd(original, manifest)


def test_patch_adbd_rejects_size_mismatch() -> None:
    original, manifest = _make_adbd_and_manifest()
    manifest["adbd_patches"][0]["replacement_hex"] = "1122"
    with pytest.raises(FatalError, match="adbd patch size mismatch"):
        rootadb.patch_adbd(original, manifest)


def test_patch_adbd_rejects_unknown_binary() -> None:
    with pytest.raises(FatalError, match="unsupported adbd binary"):
        rootadb.patch_adbd(b"unknown_binary_data", {"adbd_patches": []})


def test_validate_adb_key_accepts_valid() -> None:
    key = b"A" * 700 + b" user@host"
    result = rootadb.validate_adb_key(key)
    assert result.endswith(b"\n")
    assert result.startswith(b"A" * 700)


def test_validate_adb_key_rejects_empty() -> None:
    with pytest.raises(FatalError, match="single ASCII line"):
        rootadb.validate_adb_key(b"")


def test_validate_adb_key_rejects_multiline() -> None:
    with pytest.raises(FatalError, match="single ASCII line"):
        rootadb.validate_adb_key(b"A" * 700 + b"\nmore")


def test_validate_adb_key_rejects_private_key() -> None:
    with pytest.raises(FatalError, match="refusing private key"):
        rootadb.validate_adb_key(b"-----BEGIN RSA PRIVATE KEY-----" + b"A" * 700)


def test_validate_adb_key_rejects_short_key() -> None:
    with pytest.raises(FatalError, match="invalid ADB public key"):
        rootadb.validate_adb_key(b"short_key")


def test_validate_adb_key_strips_whitespace() -> None:
    key = b"  " + b"B" * 700 + b"  "
    result = rootadb.validate_adb_key(key)
    assert not result.startswith(b" ")


def test_validate_boot_image_accepts_valid() -> None:
    image = _make_boot_image()
    page, k_size, r_size = rootadb.validate_boot_image(image)
    assert page == PAGE
    assert k_size == MTK_HDR + 8192
    assert r_size > 0


def test_validate_boot_image_rejects_bad_load_addresses() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, 12, 0x12345678)
    with pytest.raises(FatalError, match="unsupported boot image load"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_bad_magic() -> None:
    image = bytearray(_make_boot_image())
    image[:8] = b"NOTANDRD"
    with pytest.raises(FatalError, match="not an Android boot image"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_bad_page_size() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, 36, 4096)
    with pytest.raises(FatalError, match="unsupported page size"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_bad_zimage_bounds() -> None:
    image = bytearray(_make_boot_image())
    zimage_off = PAGE + MTK_HDR + 0x24
    struct.pack_into("<3I", image, zimage_off, ZIMAGE_MAGIC, 1, 8192)
    with pytest.raises(FatalError, match="invalid zImage bounds"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_bad_zimage_magic() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, PAGE + MTK_HDR + 0x24, 0)
    with pytest.raises(FatalError, match="missing ARM zImage magic"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_missing_mtk_header() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, PAGE, 0xDEADBEEF)
    with pytest.raises(FatalError, match="kernel missing MTK header"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_mtk_payload_mismatch() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, PAGE + 4, 999)
    with pytest.raises(FatalError, match="MTK payload size mismatch"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_nonzero_second_size() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, 24, 1)
    with pytest.raises(FatalError, match="second/dt payload"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_boot_image_rejects_too_short() -> None:
    with pytest.raises(FatalError, match="not an Android boot image"):
        rootadb.validate_boot_image(b"ANDROID!" + b"\0" * 100)


def test_validate_boot_image_rejects_truncated() -> None:
    image = _make_boot_image()
    cutoff = PAGE + KERNEL_MIN + MTK_HDR
    with pytest.raises(FatalError, match="boot image truncated"):
        rootadb.validate_boot_image(image[:cutoff])


def test_validate_boot_image_rejects_zero_kernel_size() -> None:
    image = bytearray(_make_boot_image())
    struct.pack_into("<I", image, 8, 0)
    with pytest.raises(FatalError, match="invalid kernel size"):
        rootadb.validate_boot_image(bytes(image))


def test_validate_zimage_rejects_too_small() -> None:
    with pytest.raises(FatalError, match="too small"):
        _validate_zimage(b"\0" * 100, label="test")


def test_wrap_kernel_adds_shim() -> None:
    boot = _make_boot_image()
    page, k_size, _ = rootadb.validate_boot_image(boot)
    shim = _make_shim()
    result = _wrap_kernel(boot, shim, page, k_size)
    assert result[:4] == struct.pack("<I", MTK_MAGIC)
    payload_size = struct.unpack_from("<I", result, 4)[0]
    assert payload_size > 8192


def test_wrap_kernel_detects_already_shimmed() -> None:
    boot = _make_boot_image()
    page, k_size, _ = rootadb.validate_boot_image(boot)
    shim = _make_shim()
    wrapped_once = _wrap_kernel(boot, shim, page, k_size)
    wrapped_k_size = len(wrapped_once)
    shimmed_boot = bytearray(boot[:page])
    struct.pack_into("<I", shimmed_boot, 8, wrapped_k_size)
    kernel_aligned = wrapped_once.ljust(
        _align(wrapped_k_size, page),
        b"\0",
    )
    ramdisk = gzip.compress(b"fake", mtime=0)
    struct.pack_into("<I", shimmed_boot, 16, len(ramdisk))
    ramdisk_aligned = ramdisk.ljust(
        _align(len(ramdisk), page),
        b"\0",
    )
    full = bytes(shimmed_boot) + kernel_aligned + ramdisk_aligned
    result2 = _wrap_kernel(full, shim, page, wrapped_k_size)
    p1_payload = struct.unpack_from("<I", wrapped_once, 4)[0]
    p2_payload = struct.unpack_from("<I", result2, 4)[0]
    assert p1_payload == p2_payload
