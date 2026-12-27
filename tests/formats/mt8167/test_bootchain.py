from __future__ import annotations

import hashlib
import struct
from unittest import mock

import pytest

from firebreak.formats.mt8167 import bootchain
from firebreak.formats.mt8167.firmware import serialize_fdt
from firebreak.ui import FatalError

ASSET_DIR = bootchain._HERE  # ruff: ignore[private-member-access]


class _AnyHash:
    __hash__ = None  # type: ignore[assignment]

    def __eq__(self, other: object) -> bool:
        return True

    def __ne__(self, other: object) -> bool:
        return False


class _MultiPatch:
    def __enter__(self) -> bytes:
        self._stack = []
        for obj, attr, val in self._patches:
            p = mock.patch.object(obj, attr, val)
            p.start()
            self._stack.append(p)
        return self._value

    def __exit__(self, *args: object) -> None:
        for p in reversed(self._stack):
            p.stop()

    def __init__(
        self,
        value: bytes,
        *patches: tuple[object, str, str],
    ) -> None:
        self._value = value
        self._patches = patches
        self._stack: list[object] = []


def _crumpet_stock_dtb() -> bytes:
    nodes: dict[str, dict[str, bytes]] = {
        "/": {"compatible": b"amzn,crumpet-pvt\0"},
        "/chosen": {
            "atag,devinfo": bytes(404),
            "bootargs": b"old bootargs slot_suffix=_a doubled\0",
        },
        "/memory@00000000": {
            "device_type": b"memory\0",
            "reg": bytes(32),
            "tee_reserved_mem": bytes(16),
        },
        "/psci": {"compatible": b"psci\0"},
        "/soc": {"compatible": b"mediatek,mtee\0"},
        "/timer": {"interrupts": bytes(48)},
    }
    off_rsv = 0x28
    off_struct = 0x38
    header = struct.pack(">10I", 0xD00DFEED, 0, off_struct, 0, off_rsv, 17, 16, 0, 0, 0)
    header += bytes(off_struct - off_rsv)
    return serialize_fdt(nodes=nodes, template=header)


def _fastboot_slot_config() -> dict[str, object]:
    config = _make_slot_config()
    config["fastboot_args"] = bootchain.prepare_boot_args(raw=_preloader_atags())
    return config


def _firmware_dtb_synthetic(serial: str = "TESTSERIAL123456") -> tuple[bytes, int]:
    with mock.patch.object(
        bootchain, "FIRMWARE_TEMPLATE_SHA", {b"amzn,crumpet-pvt": _AnyHash()}
    ):
        return bootchain.firmware_dtb(
            devinfo=bytes(404),
            idme=_idme_with_led(),
            serial=serial,
            stock_dtb=_crumpet_stock_dtb(),
        )


def _idme_with_led() -> bytes:
    magic = b"beefdeed2.1\0"
    records = (
        (b"board_id\0\0\0\0\0\0\0\0", b"0180001400020018", 1, 0o644),
        (b"ledparams\0\0\0\0\0\0\0", b"ledcalibparams=1,0x42,0xAB", 1, 0o644),
        (b"serial\0\0\0\0\0\0\0\0\0\0", b"TESTSERIAL123456", 1, 0o644),
    )
    count = struct.pack("<I", len(records))
    body = bytearray()
    for name, value, exported, perms in records:
        body += name
        body += struct.pack("<III", len(value), exported, perms)
        body += value
        body += bytes((-len(value)) % 4)
    return magic + count + bytes(body)


def _make_slot_config() -> dict[str, object]:
    dtb = fake_dtb()
    bridge = bootchain.firmware_bridge()
    meid = bytes(range(1, 17))
    oem = bytes(bootchain.OEM_CODE_SIZE)
    donor = bytes(bootchain.DONOR_PRELOADER_SIZE)
    return {
        "atf_size": bootchain.ATF_SIZE_DEFAULT,
        "bridge": bridge,
        "donor": donor,
        "dtb": dtb,
        "initrd_end_offset": 0x104,
        "meid": meid,
        "oem": oem,
        "tee_size": bootchain.TEE_SIZE_DEFAULT,
    }


def _patched_block0_sha() -> _MultiPatch:
    atf = bytes(bootchain.DONOR_ATF_SIZE)
    atf_sha = _sha(atf)
    pad = bootchain.BLOCK - bootchain.DONOR_ATF_SIZE - bootchain.LK_HEADER_SIZE
    block = atf + bootchain.carrier_lk_header() + bytes(pad)
    block_sha = _sha(block)
    return _MultiPatch(
        atf,
        (bootchain, "DONOR_ATF_SHA", atf_sha),
        (bootchain, "BLOCK0_SHA", block_sha),
    )


def _patched_block4_sha() -> _MultiPatch:
    preloader = bytearray(bootchain.DONOR_PRELOADER_SIZE)
    pre_sha = _sha(bytes(preloader))
    real_patch = (ASSET_DIR / "block4-bootstrap-patch.bin").read_bytes()
    patch_data = bytearray(real_patch)
    for patch_off, donor_off, size in bootchain.BOOTSTRAP_DONOR_RANGES:
        patch_data[patch_off : patch_off + size] = preloader[
            donor_off : donor_off + size
        ]
    block = bytes(0xFA00) + bytes(patch_data) + b"\xff" * (bootchain.BLOCK - 0x11F80)
    block_sha = _sha(block)
    return _MultiPatch(
        bytes(preloader),
        (bootchain, "DONOR_PRELOADER_SHA", pre_sha),
        (bootchain, "BLOCK4_BASE_SHA", block_sha),
    )


def _preloader_atags() -> bytes:
    raw = bytearray(bootchain.FASTBOOT_ARGS_SIZE)
    cursor = 0
    for words in ((3, 0x88610001, 0), (3, 0x88610002, 0), (2, 0x88610004)):
        struct.pack_into(f"<{len(words)}I", raw, cursor, *words)
        cursor += len(words) * 4
    struct.pack_into("<2I", raw, cursor, 60, 0x88610005)
    struct.pack_into("<2I", raw, cursor + 8, 1, 0xF9C0000)
    struct.pack_into("<I", raw, cursor + 0x20, 1)
    struct.pack_into("<2Q", raw, cursor + 0x28, 0x40000000, 0xF9C0000)
    struct.pack_into("<2Q", raw, cursor + 0xE0, 0x4F9C0000, 0x40000)
    return bytes(raw)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fake_dtb() -> bytes:
    cmdline = b"androidboot.slot_suffix=_a ubi.block=1,0 ubiblock1_0 console=ttyMT0"
    base = bytearray(0x2000)
    base[0:4] = struct.pack(">I", 0xD00DFEED)
    offset = 0x100
    base[offset : offset + len(cmdline)] = cmdline
    return bytes(base)


def fake_idme_block(
    *,
    board_id: bytes = b"0180001400020018",
) -> bytes:
    magic = b"beefdeed2.1\0"
    count = struct.pack("<I", 1)
    name = b"board_id\0\0\0\0\0\0\0\0"
    length = struct.pack("<I", len(board_id))
    exported = struct.pack("<I", 1)
    permissions = struct.pack("<I", 0o644)
    return magic + count + name + length + exported + permissions + board_id


def test_assemble_arm_branch_encoding() -> None:
    code: list[object] = [0xE320F000, ("b", 14, 0)]
    result = bootchain.assemble_arm(0x1000, code, [])
    words = struct.unpack("<2I", result)
    assert words[1] & 0xFF000000 == 0xEA000000
    displacement = words[1] & 0xFFFFFF
    if displacement >= 0x800000:
        displacement -= 0x1000000
    assert displacement == -3


def test_assemble_arm_condition_codes() -> None:
    target_index = 5
    code: list[object] = [
        ("b", 0, target_index),
        0xE320F000,
        0xE320F000,
        0xE320F000,
        0xE320F000,
        0xE320F000,
    ]
    result = bootchain.assemble_arm(0x1000, code, [])
    words = struct.unpack("<6I", result)
    assert words[0] >> 28 == 0
    displacement = words[0] & 0xFFFFFF
    assert displacement == target_index - 0 - 2


def test_assemble_arm_literal_load() -> None:
    nop = 0xE320F000
    code: list[object] = [(0, 0), nop, nop, nop]
    result = bootchain.assemble_arm(0x1000, code, [0xDEADBEEF])
    words = struct.unpack("<5I", result)
    assert words[4] == 0xDEADBEEF
    assert words[0] & 0xFFFFF000 == 0xE59F0000


def test_assemble_arm_literal_out_of_range() -> None:
    code: list[object] = [(0, 1100)]
    with pytest.raises(FatalError, match="literal out of range"):
        bootchain.assemble_arm(0x1000, code, [0] * 1101)


def test_assemble_arm_multiple_literals() -> None:
    nop = 0xE320F000
    code: list[object] = [(0, 0), (1, 1), nop, nop]
    result = bootchain.assemble_arm(0x1000, code, [0xAAAA, 0xBBBB])
    words = struct.unpack("<6I", result)
    assert words[4] == 0xAAAA
    assert words[5] == 0xBBBB


def test_assemble_arm_nop() -> None:
    result = bootchain.assemble_arm(0x1000, [0xE320F000], [])
    assert result == struct.pack("<I", 0xE320F000)


def test_block4_bootstrap_valid() -> None:
    with _patched_block4_sha() as preloader:
        block = bootchain.block4_bootstrap(donor_preloader=preloader)
    assert len(block) == bootchain.BLOCK


def test_block4_bootstrap_wrong_preloader() -> None:
    with pytest.raises(FatalError, match="unexpected donor preloader"):
        bootchain.block4_bootstrap(donor_preloader=b"bad")


def test_block4_firmware_entry_patched() -> None:
    with _patched_block4_sha() as preloader:
        block11 = bytes(bootchain.BLOCK)
        result = bootchain.block4_firmware(
            block11=block11,
            donor_preloader=preloader,
        )
    for offset, (_, new) in bootchain.BLOCK4_ENTRY_CHANGES.items():
        actual = struct.unpack_from("<I", result, offset)[0]
        assert actual == new


def test_block4_firmware_hash_embedded() -> None:
    with _patched_block4_sha() as preloader:
        pattern = bytes(range(256)) * (bootchain.BLOCK // 256)
        result = bootchain.block4_firmware(
            block11=pattern,
            donor_preloader=preloader,
        )
    expected_hash = hashlib.sha256(pattern).digest()
    assert result[0x11000:0x11020] == expected_hash


def test_block4_firmware_produces_block() -> None:
    with _patched_block4_sha() as preloader:
        block11 = bytes(bootchain.BLOCK)
        result = bootchain.block4_firmware(
            block11=block11,
            donor_preloader=preloader,
        )
    assert len(result) == bootchain.BLOCK


def test_build_gate_deterministic() -> None:
    a = bootchain._build_gate(bootchain.ENTRY)  # ruff: ignore[private-member-access]
    b = bootchain._build_gate(bootchain.ENTRY)  # ruff: ignore[private-member-access]
    assert a == b


def test_build_gate_size() -> None:
    gate = bootchain._build_gate(bootchain.ENTRY)  # ruff: ignore[private-member-access]
    assert len(gate) > 0
    assert len(gate) % 4 == 0


def test_carrier_lk_header_magic() -> None:
    header = bootchain.carrier_lk_header()
    magic = struct.unpack_from("<I", header, 0)[0]
    assert magic == bootchain.MTK_MAGIC


def test_carrier_lk_header_name() -> None:
    header = bootchain.carrier_lk_header()
    assert header[8:10] == b"lk"


def test_carrier_lk_header_padding() -> None:
    header = bootchain.carrier_lk_header()
    assert header[-1] == 0xFF


def test_carrier_lk_header_size() -> None:
    header = bootchain.carrier_lk_header()
    assert len(header) == bootchain.LK_HEADER_SIZE


def test_dtb_patch_offsets_missing() -> None:
    dtb = bytes(0x2000)
    with pytest.raises(FatalError, match="DTB patch target"):
        bootchain._dtb_patch_offsets(dtb)  # ruff: ignore[private-member-access]


def test_dtb_patch_offsets_valid() -> None:
    dtb = fake_dtb()
    offsets = bootchain._dtb_patch_offsets(dtb)  # ruff: ignore[private-member-access]
    assert len(offsets) == 3
    for off in offsets:
        assert isinstance(off, int)


def test_firmware_bridge_default() -> None:
    bridge = bootchain.firmware_bridge()
    assert _sha(bridge) == bootchain.BRIDGE_SHA


def test_firmware_bridge_large_atf() -> None:
    patched = bootchain.firmware_bridge(atf_size=bootchain.ATF_SIZE_LARGE)
    assert len(patched) == len(bootchain.firmware_bridge())
    assert patched != bootchain.firmware_bridge()


def test_firmware_bridge_unsupported() -> None:
    with pytest.raises(FatalError, match="unsupported ATF"):
        bootchain.firmware_bridge(atf_size=0x1234)


def test_firmware_cmdline_bad_led() -> None:
    magic = b"beefdeed2.1\0"
    records = ((b"ledparams\0\0\0\0\0\0\0", b"ledcalibparams=;DROP TABLE", 1, 0o644),)
    count = struct.pack("<I", len(records))
    body = bytearray()
    for name, value, exported, perms in records:
        body += name
        body += struct.pack("<III", len(value), exported, perms)
        body += value
        body += bytes((-len(value)) % 4)
    idme = magic + count + bytes(body)
    with pytest.raises(FatalError, match="LED calibration format"):
        bootchain._firmware_cmdline(  # ruff: ignore[private-member-access]
            idme=idme, serial="X"
        )


def test_firmware_dtb_clean_bootargs() -> None:
    dtb, _ = _firmware_dtb_synthetic()
    assert dtb.count(b"androidboot.slot_suffix=_a") == 1
    assert dtb.count(b"ubi.block=1,0") == 1
    assert dtb.count(b"ubiblock1_0") == 1
    assert b"old bootargs" not in dtb


def test_firmware_dtb_initrd_end_offset() -> None:
    dtb, offset = _firmware_dtb_synthetic()
    value = struct.unpack_from(">I", dtb, offset)[0]
    assert value == bootchain.RAMDISK_ADDR


def test_firmware_dtb_led_and_serial() -> None:
    dtb, _ = _firmware_dtb_synthetic()
    assert b"leds-is31fl3236.ledcalibparams=1,0x42,0xAB" in dtb
    assert b"androidboot.serialno=TESTSERIAL123456" in dtb


def test_firmware_dtb_memory_reg() -> None:
    dtb, _ = _firmware_dtb_synthetic()
    assert bootchain.FIRMWARE_MEMORY_REG in dtb


def test_firmware_dtb_patch_offsets_pass() -> None:
    dtb, _ = _firmware_dtb_synthetic()
    offsets = bootchain._dtb_patch_offsets(dtb)  # ruff: ignore[private-member-access]
    assert len(offsets) == 3


def test_firmware_dtb_reservations() -> None:
    dtb, _ = _firmware_dtb_synthetic()
    for addr, size in bootchain.FIRMWARE_RESERVATIONS:
        marker = struct.pack(">QQ", addr, size)
        assert marker in dtb


def test_oem_code_too_short() -> None:
    with pytest.raises(FatalError, match="boot0 too short"):
        bootchain.oem_code_from_boot0(boot0=b"short")


def test_oem_code_valid() -> None:
    oem = bytes(range(256)) * (bootchain.OEM_CODE_SIZE // 256)
    oem += bytes(bootchain.OEM_CODE_SIZE - len(oem))
    oem_sha = _sha(oem)
    boot0 = bytearray(bootchain.OEM_CODE_OFFSET + bootchain.OEM_CODE_SIZE + 1024)
    start = bootchain.OEM_CODE_OFFSET
    boot0[start : start + len(oem)] = oem
    with mock.patch.object(bootchain, "OEM_CODE_SHA", oem_sha):
        result = bootchain.oem_code_from_boot0(boot0=bytes(boot0))
    assert result == oem


def test_oem_code_wrong_hash() -> None:
    end = bootchain.OEM_CODE_OFFSET + bootchain.OEM_CODE_SIZE
    big = bytes(end)
    with pytest.raises(FatalError, match="OEM preloader code hash"):
        bootchain.oem_code_from_boot0(boot0=big)


def test_prepare_boot_args_bridge_rewrite() -> None:
    result = bootchain.prepare_boot_args(raw=_preloader_atags())
    assert len(result) == bootchain.FASTBOOT_ARGS_SIZE
    assert struct.unpack_from("<2I", result) == (3, bootchain.FASTBOOT_ARGS_TAG)
    assert struct.unpack_from("<I", result, 20)[0] == 99
    assert struct.unpack_from("<I", result, 44)[0] == 0xF7C0000
    assert struct.unpack_from("<2Q", result, 32 + 0xE0) == (0x4F7C0000, 0x640000)


def test_prepare_boot_args_rejects_bad_magic() -> None:
    raw = bytearray(bootchain.FASTBOOT_ARGS_SIZE)
    struct.pack_into("<2I", raw, 0, 3, 0xDEADBEEF)
    with pytest.raises(FatalError, match="missing original preloader ATAG"):
        bootchain.prepare_boot_args(raw=bytes(raw))


def test_prepare_boot_args_rejects_incomplete_list() -> None:
    raw = bytearray(bootchain.FASTBOOT_ARGS_SIZE)
    struct.pack_into("<3I", raw, 0, 3, bootchain.FASTBOOT_ARGS_TAG, 0)
    with pytest.raises(FatalError, match="incomplete preloader ATAG"):
        bootchain.prepare_boot_args(raw=bytes(raw))


def test_prepare_boot_args_rejects_wrong_length() -> None:
    with pytest.raises(FatalError, match="missing original preloader ATAG"):
        bootchain.prepare_boot_args(raw=b"\x00" * 16)


def test_resolve_board_pvt() -> None:
    idme = fake_idme_block(board_id=b"0180001400020018")
    result = bootchain.resolve_board(idme=idme)
    assert result == b"amzn,crumpet-pvt"


def test_resolve_board_unsupported() -> None:
    idme = fake_idme_block(board_id=b"0000000000000000")
    with pytest.raises(FatalError, match="unsupported factory board"):
        bootchain.resolve_board(idme=idme)


def test_select_stock_dtb_found() -> None:
    dtb = _crumpet_stock_dtb()
    kernel = b"\x00" * 16 + dtb + b"\xff" * 32
    with mock.patch.object(
        bootchain, "STOCK_DTB_SHA", {b"amzn,crumpet-pvt": _sha(dtb)}
    ):
        result = bootchain.select_stock_dtb(
            compatible=b"amzn,crumpet-pvt", kernel=kernel
        )
    assert result == dtb


def test_select_stock_dtb_not_in_kernel() -> None:
    with pytest.raises(FatalError, match="no verified"):
        bootchain.select_stock_dtb(compatible=b"amzn,crumpet-pvt", kernel=b"\x00" * 64)


def test_select_stock_dtb_rejects_unsupported() -> None:
    with pytest.raises(FatalError, match="unsupported target compatible"):
        bootchain.select_stock_dtb(compatible=b"amzn,nope", kernel=b"")


def test_slot_loader_deterministic() -> None:
    config = _make_slot_config()
    assert bootchain.slot_loader(config=config) == bootchain.slot_loader(config=config)


def test_slot_loader_dtb_too_large() -> None:
    config = _make_slot_config()
    config["dtb"] = fake_dtb() + bytes(bootchain.BRIDGE_OFFSET)
    with pytest.raises(FatalError, match="DTB exceeds"):
        bootchain.slot_loader(config=config)


def test_slot_loader_erased_meid() -> None:
    config = _make_slot_config()
    config["meid"] = b"\xff" * 16
    with pytest.raises(FatalError, match="valid MEID"):
        bootchain.slot_loader(config=config)


def test_slot_loader_fastboot_places_args_and_stub() -> None:
    result = bootchain.slot_loader(config=_fastboot_slot_config())
    assert len(result) == bootchain.BLOCK
    args = _fastboot_slot_config()["fastboot_args"]
    start = bootchain.FASTBOOT_ARGS_OFFSET
    assert result[start : start + bootchain.FASTBOOT_ARGS_SIZE] == args
    stub = bootchain.FASTBOOT_STUB_OFFSET
    assert result[stub : stub + 4] != b"\x00\x00\x00\x00"


def test_slot_loader_fastboot_rejects_unprepared_args() -> None:
    config = _make_slot_config()
    config["fastboot_args"] = b"\x00" * bootchain.FASTBOOT_ARGS_SIZE
    with pytest.raises(FatalError, match="firmware requires prepared preloader"):
        bootchain.slot_loader(config=config)


def test_slot_loader_header_magic() -> None:
    result = bootchain.slot_loader(config=_make_slot_config())
    assert result[0x2000:0x2008] == b"CRPNLD01"


def test_slot_loader_meid_placed() -> None:
    config = _make_slot_config()
    result = bootchain.slot_loader(config=config)
    start = bootchain.MEID_OFFSET
    assert result[start : start + 16] == config["meid"]


def test_slot_loader_null_meid() -> None:
    config = _make_slot_config()
    config["meid"] = bytes(16)
    with pytest.raises(FatalError, match="valid MEID"):
        bootchain.slot_loader(config=config)


def test_slot_loader_oem_placed() -> None:
    config = _make_slot_config()
    oem = bytes(range(256)) * (bootchain.OEM_CODE_SIZE // 256)
    config["oem"] = oem
    result = bootchain.slot_loader(config=config)
    start = bootchain.OEM_OFFSET
    assert result[start : start + len(oem)] == oem


def test_slot_loader_produces_block() -> None:
    result = bootchain.slot_loader(config=_make_slot_config())
    assert len(result) == bootchain.BLOCK


def test_slot_loader_short_meid() -> None:
    config = _make_slot_config()
    config["meid"] = b"\x01\x02\x03"
    with pytest.raises(FatalError, match="valid MEID"):
        bootchain.slot_loader(config=config)


def test_tee1_block0_valid() -> None:
    with _patched_block0_sha() as atf:
        block = bootchain.tee1_block0(donor_atf=atf)
    assert len(block) == bootchain.BLOCK


def test_tee1_block0_wrong_hash() -> None:
    bad = bytes(bootchain.DONOR_ATF_SIZE)
    with pytest.raises(FatalError, match="unexpected donor ATF"):
        bootchain.tee1_block0(donor_atf=bad)


def test_tee1_block0_wrong_size() -> None:
    with pytest.raises(FatalError, match="unexpected donor ATF"):
        bootchain.tee1_block0(donor_atf=b"short")


def test_tee1_candidate_blocks_zeroed() -> None:
    with (
        _patched_block0_sha() as atf,
        _patched_block4_sha() as preloader,
    ):
        config = _make_slot_config()
        backup = bytearray(bootchain.TEE1_SIZE)
        fill = b"\xaa" * bootchain.BLOCK
        for i in range(1, 4):
            backup[i * bootchain.BLOCK : (i + 1) * bootchain.BLOCK] = fill
        tee1, _ = bootchain.tee1_candidate(
            config=config,
            donor_atf=atf,
            donor_preloader=preloader,
            tee1_backup=bytes(backup),
        )
    for i in range(1, 4):
        start = i * bootchain.BLOCK
        end = start + bootchain.BLOCK
        assert tee1[start:end] == bytes(bootchain.BLOCK)


def test_tee1_candidate_full() -> None:
    with (
        _patched_block0_sha() as atf,
        _patched_block4_sha() as preloader,
    ):
        config = _make_slot_config()
        backup = bytes(bootchain.TEE1_SIZE)
        tee1, manifest = bootchain.tee1_candidate(
            config=config,
            donor_atf=atf,
            donor_preloader=preloader,
            tee1_backup=backup,
        )
    assert len(tee1) == bootchain.TEE1_SIZE
    assert "block4_sha256" in manifest
    assert "block11_sha256" in manifest
    assert "full_tee1_sha256" in manifest


def test_tee1_candidate_untouched_preserved() -> None:
    with (
        _patched_block0_sha() as atf,
        _patched_block4_sha() as preloader,
    ):
        config = _make_slot_config()
        backup = bytearray(bootchain.TEE1_SIZE)
        marker = b"PRESERVED"
        for i in (5, 6, 7, 8, 9, 10):
            pos = i * bootchain.BLOCK
            backup[pos : pos + len(marker)] = marker
        tee1, _ = bootchain.tee1_candidate(
            config=config,
            donor_atf=atf,
            donor_preloader=preloader,
            tee1_backup=bytes(backup),
        )
    for i in (5, 6, 7, 8, 9, 10):
        pos = i * bootchain.BLOCK
        assert tee1[pos : pos + len(marker)] == marker


def test_tee1_candidate_wrong_size() -> None:
    with pytest.raises(FatalError, match="wrong TEE1 backup length"):
        bootchain.tee1_candidate(
            config={},
            donor_atf=b"",
            donor_preloader=b"",
            tee1_backup=b"short",
        )


def test_tee1_zero_block_content() -> None:
    block = bootchain.tee1_zero_block()
    assert block == bytes(bootchain.BLOCK)


def test_tee1_zero_block_size() -> None:
    block = bootchain.tee1_zero_block()
    assert len(block) == bootchain.BLOCK
