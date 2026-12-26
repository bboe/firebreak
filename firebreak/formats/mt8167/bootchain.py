from __future__ import annotations

import hashlib
import struct
from pathlib import Path

from firebreak.formats.mt8167.firmware import idme_records
from firebreak.ui import FatalError

_HERE = Path(__file__).parent

BLOCK = 0x40000
TEE1_SIZE = 0x500000
TEE1_BLOCKS = {0, 1, 2, 3, 4, 11}

DONOR_PRELOADER_SIZE = 184320
DONOR_PRELOADER_SHA = (
    "a5b30bff5dc20e7f426e45197b77f175a6d986ecb9329c6e96767b21a04cd2a5"
)
DONOR_ATF_SIZE = 59392
DONOR_ATF_SHA = (
    "7a67d27a1daf5738d0ebeae3c2b9eb9646381f65936b13af8cbeb2f8ff0cd039"
)

BRIDGE_SHA = (
    "350f7636646ab3795cb84670dcd81e55341fde76005f45ef983d3c7fb40e8350"
)
BOOTSTRAP_PATCH_SHA = (
    "e04802b321e06f62320e04d3880b47bac63eb34c1a4bfb815b77ba958e249b15"
)
UART_STUB_SHA = (
    "ef54169c680801a2375e8c3074febb0591afdeb813697177c1d1c58bf48a1bac"
)
BLOCK4_STUBS_SHA = (
    "0811006d175b4013e2a9ad85a5a02dbca6ae17779e473864fe60ea536e9f94fd"
)

BLOCK0_SHA = (
    "a2d51efe724fd297a65f21812919902f9de5d3e56afb908009e845f91ec9e504"
)
ZERO_BLOCK_SHA = (
    "8a39d2abd3999ab73c34db2476849cddf303ce389b35826850f9a700589b4a90"
)
BLOCK4_BASE_SHA = (
    "f8eee8ed46f43d7bb9f4166c7157490af9857151451fbd3ba8f4f589b34c934b"
)
OEM_CODE_SHA = (
    "c9c9da590777086f95c12ef7471dfc333bd1b6f5c5e7cf512223394e91327cc7"
)

OEM_CODE_OFFSET = 33536
OEM_CODE_SIZE = 150784
LK_HEADER_SIZE = 0x200

CONTEXT = 0x42000080
CTRL = 0x21500D
READ = 0x213B95
READ_COMMANDS = (0, 5, 0x30, 0x70, 0x90, 0xE0, 0xEC, 0xEE, 0xFF)

ENTRY = 0x46C00000
STAGE_SIZE = 0x10000
NAND_PAGE = 0x1000
PAGE = 0x800
MTK_HDR = 0x200
BOOT_A = 0x01300000
BOOT_B = 0x02740000
BOOT_SIZE = 0x00F40000
MISC = 0x00A00000
MISC_RECORD = 0x40000
MISC_RECORDS = 8
MISC_IMAGE = 0x47000000
BOOT_IMAGE = 0x48000000
KERNEL_ADDR = 0x40008000
RAMDISK_ADDR = 0x44000000
TAGS_ADDR = 0x4E000000
BCB_MAGIC = 0x42424100
MAGIC_ANDR = 0x52444E41
MAGIC_OID = 0x2144494F
MTK_MAGIC = 0x58881688
ZIMAGE_MAGIC = 0x016F2818
BRIDGE_OFFSET = 0x14000
MEID_OFFSET = 0x15100
OEM_OFFSET = 0x16000
DOWNLOAD_CHUNK = 0x400000
FALLBACK = 0x200000

LK_SELECTORS: dict[bytes, bytes] = {
    b"0180001500020021": b"amzn,crumpet-mp-prq",
    b"0180001400020018": b"amzn,crumpet-pvt",
    b"0180001300020018": b"amzn,crumpet-dvt",
    b"0180000210020018": b"amzn,crumpet-evt1",
    b"0180000200020018": b"amzn,crumpet-evt",
    b"0180000100020018": b"amzn,crumpet-hvt",
    b"ffffff0000000000": b"amzn,crumpet",
}
ALLOWED_BOARDS = {b"amzn,crumpet-pvt", b"amzn,crumpet-mp-prq"}
DUMMY_MEID = b"EchoMuseDummyID1"

BRIDGE_PATCH_ATF_E600 = (
    (0x02C4, 0xE3A02CD6, 0xE3A02CE6),
    (0x02D4, 0xE2861B36, 0xE2861B3A),
    (0x0500, 0x1AFFFFB8, 0xE320F000),
)

BOOTSTRAP_PATCH_SIZE = 0x11F80 - 0xFA00
BOOTSTRAP_DONOR_RANGES = (
    (0x10700 - 0xFA00, 0x1E70C, 132),
    (0x10784 - 0xFA00, 0x1CEC0, 84),
)

BLOCK4_ENTRY_CHANGES: dict[int, tuple[int, int]] = {
    0x10C38: (0x18000000, 0x10C0000),
    0x10C40: (0x43000000, ENTRY),
    0x10C50: (0x43000000, ENTRY),
    0x10C98: (0x43000000, ENTRY),
}
BLOCK4_SIZE_OFFSETS = (0x10C3C, 0x10C54)

TEE2_PHYSICAL = 0x2240000
TEE2_SIZE = 0x500000
ATF_SIZE_DEFAULT = 0xD600
ATF_SIZE_LARGE = 0xE600
TEE_SIZE_DEFAULT = 0x232C00
FIRMWARE_ENTRY = 0x40C005E0
MEID_LENGTH = 16
ARM_BRANCH_TUPLE = 3
ARM_LDR_MAX = 4096
GATE_BOUNDARY = 0x1800


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_asset(name: str, expected: str) -> bytes:
    data = (_HERE / name).read_bytes()
    if _sha(data) != expected:
        raise FatalError(message=f"changed firmware asset: {name}")
    return data


def carrier_lk_header() -> bytes:
    header = struct.pack(
        "<II32s10I",
        MTK_MAGIC,
        0x00103580,
        b"lk",
        0xFFFFFFFF,
        0,
        0x58891689,
        LK_HEADER_SIZE,
        1,
        0,
        0,
        0x10,
        0,
        0,
    )
    return header + b"\xff" * (LK_HEADER_SIZE - len(header))


def tee1_block0(*, donor_atf: bytes) -> bytes:
    if len(donor_atf) != DONOR_ATF_SIZE or _sha(donor_atf) != DONOR_ATF_SHA:
        raise FatalError(message="unexpected donor ATF for TEE1 block 0")
    pad = BLOCK - len(donor_atf) - LK_HEADER_SIZE
    block = donor_atf + carrier_lk_header() + bytes(pad)
    if _sha(block) != BLOCK0_SHA:
        raise FatalError(message="constructed TEE1 block 0 hash mismatch")
    return block


def tee1_zero_block() -> bytes:
    block = bytes(BLOCK)
    if _sha(block) != ZERO_BLOCK_SHA:
        raise FatalError(message="zero block hash mismatch")
    return block


def firmware_bridge(*, atf_size: int = ATF_SIZE_DEFAULT) -> bytes:
    raw = _load_asset("firmware-bridge.bin", BRIDGE_SHA)
    if atf_size == ATF_SIZE_DEFAULT:
        return raw
    if atf_size != ATF_SIZE_LARGE:
        raise FatalError(
            message=f"unsupported ATF container size: {atf_size:#x}"
        )
    bridge = bytearray(raw)
    for offset, old_word, new_word in BRIDGE_PATCH_ATF_E600:
        actual = struct.unpack_from("<I", bridge, offset)[0]
        if actual != old_word:
            raise FatalError(
                message=f"unexpected bridge instruction at {offset:#x}"
            )
        struct.pack_into("<I", bridge, offset, new_word)
    return bytes(bridge)


def block4_bootstrap(*, donor_preloader: bytes) -> bytes:
    if (
        len(donor_preloader) != DONOR_PRELOADER_SIZE
        or _sha(donor_preloader) != DONOR_PRELOADER_SHA
    ):
        raise FatalError(message="unexpected donor preloader for block 4")
    patch = bytearray(
        _load_asset("block4-bootstrap-patch.bin", BOOTSTRAP_PATCH_SHA)
    )
    if len(patch) != BOOTSTRAP_PATCH_SIZE:
        raise FatalError(message="unexpected bootstrap patch length")
    for patch_off, donor_off, size in BOOTSTRAP_DONOR_RANGES:
        patch[patch_off : patch_off + size] = donor_preloader[
            donor_off : donor_off + size
        ]
    block = bytes(0xFA00) + bytes(patch) + b"\xff" * (BLOCK - 0x11F80)
    if _sha(block) != BLOCK4_BASE_SHA:
        raise FatalError(message="block 4 base hash mismatch")
    return block


def oem_code_from_boot0(*, boot0: bytes) -> bytes:
    if len(boot0) < OEM_CODE_OFFSET + OEM_CODE_SIZE:
        raise FatalError(message="boot0 too short for OEM code extraction")
    oem = boot0[OEM_CODE_OFFSET : OEM_CODE_OFFSET + OEM_CODE_SIZE]
    if _sha(oem) != OEM_CODE_SHA:
        raise FatalError(message="OEM preloader code hash mismatch")
    return oem


def resolve_board(*, idme: bytes) -> bytes:
    records = idme_records(data=idme)
    board_id = records.get("board_id")
    if board_id is None or not board_id.get("exported"):
        raise FatalError(message="missing factory board_id in IDME")
    selector = LK_SELECTORS.get(board_id["value"])
    if selector not in ALLOWED_BOARDS:
        raise FatalError(message="unsupported factory board selector")
    return selector


def assemble_arm(
    base: int,
    instructions: list[int | tuple[int, int] | tuple[str, int, int]],
    literals: list[int],
) -> bytes:
    words = list(instructions)
    pool = base + len(words) * 4
    for index, value in enumerate(words):
        if isinstance(value, tuple):
            if len(value) == ARM_BRANCH_TUPLE:
                _, condition, target = value
                words[index] = (
                    condition << 28
                    | 0x0A000000
                    | ((target - index - 2) & 0xFFFFFF)
                )
            else:
                register, literal = value
                offset = pool + literal * 4 - (base + index * 4 + 8)
                if not 0 <= offset < ARM_LDR_MAX:
                    raise FatalError(message="ARM literal out of range")
                words[index] = 0xE59F0000 | register << 12 | offset
    return struct.pack(f"<{len(words)}I", *words) + struct.pack(
        f"<{len(literals)}I", *literals
    )


def _emit_uart(
    code: list[object],
    literals: list[int],
    char: str,
    base: int,
) -> None:
    code.extend((0xE92D0003, (0, len(literals))))
    literals.append(ord(char))
    displacement = ((base + 0x1A00) - (base + len(code) * 4 + 8)) // 4
    code.extend((0xEB000000 | (displacement & 0xFFFFFF), 0xE8BD0003))


def _load_reg(
    code: list[object],
    literals: list[int],
    register: int,
    value: int,
) -> None:
    code.append((register, len(literals)))
    literals.append(value)


def _call_reg(
    code: list[object],
    literals: list[int],
    address: int,
) -> None:
    _load_reg(code, literals, 12, address)
    code.append(0xE12FFF3C)


def _branch(code: list[object], condition: int, label: str) -> None:
    code.append(("b", condition, label))


def _build_environment_checks(
    code: list[object],
    literals: list[int],
    base: int,
) -> None:
    _load_reg(code, literals, 13, 0x237F00)
    _load_reg(code, literals, 9, base + 0x2000)
    _emit_uart(code, literals, "S", base)
    code.extend(
        (
            0xE3A0A000,
            0xE10F4000,
            0xEE115F10,
            0xEE106F10,
            0xE5894014,
            0xE5895018,
            0xE589601C,
            0xE20400FF,
            0xE35000D3,
            ("b", 1, "halt"),
            0xE3150005,
            ("b", 1, "halt"),
        )
    )
    _load_reg(code, literals, 0, 0x410FD041)
    code.extend((0xE1560000, ("b", 1, "halt")))
    checks = (
        (0x98, 0x20000000),
        (0x9C, 4096),
        (0xA0, 256),
        (0xA4, BLOCK),
        (0xC4, 64),
        (0xDC, 0x42002040),
        (0xE0, 0x42003040),
        (0x14, CTRL),
        (0x74, 0x214E01),
    )
    for offset, value in checks:
        _load_reg(code, literals, 0, CONTEXT + offset)
        code.append(0xE5901000)
        _load_reg(code, literals, 2, value)
        code.extend((0xE1510002, ("b", 1, "fail")))


def _build_watchdog_disable(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    _load_reg(code, literals, 0, 0x10007000)
    code.extend(
        (0xE5901000, 0xE5891034, 0xE3110001, ("b", 0, "wdt_was_off"))
    )
    _emit_uart(code, literals, "W", base)
    _branch(code, 14, "disable_wdt")
    labels["wdt_was_off"] = len(code)
    _emit_uart(code, literals, "w", base)
    labels["disable_wdt"] = len(code)
    _load_reg(code, literals, 1, 0x22000000)
    code.extend(
        (0xE5801000, 0xE5901000, 0xE5891038, 0xE3110001, ("b", 1, "fail"))
    )


def _build_donor_patches(
    code: list[object],
    literals: list[int],
    donor: bytes,
) -> list[tuple[int, int]]:
    patches = (
        (0x2110F4, (0x47702000,)),
        (0x213BB8, (0x43C0201D, 0xBF004770)),
        (0x213E3C, (0x43C0201D, 0xBF004770)),
        (CONTEXT + 0x14, (CTRL + 0x1800 - CTRL,)),
    )
    restores: list[tuple[int, int]] = []
    for address, values in patches:
        for index, value in enumerate(values):
            _load_reg(code, literals, 0, address + index * 4)
            _load_reg(code, literals, 1, value)
            code.append(0xE5801000)
            if address == CONTEXT + 0x14:
                prior = CTRL
            else:
                prior = struct.unpack_from(
                    "<I", donor, 0x8300 + address - 0x201000 + index * 4
                )[0]
            restores.append((address + index * 4, prior))
    code.extend(
        (
            0xE3A0A001,
            0xE3A00000,
            0xF57FF04F,
            0xEE070F15,
            0xF57FF04F,
            0xF57FF06F,
        )
    )
    return restores


def _build_read_call(
    code: list[object],
    literals: list[int],
    base: int,
) -> None:
    _load_reg(code, literals, 0, CONTEXT)
    _load_reg(code, literals, 1, base + 0x2100)
    _call_reg(code, literals, READ)
    code.extend((0xE5890020, 0xE3500000, ("b", 4, "fail")))
    _load_reg(code, literals, 0, base + 0x2000 + 36)
    code.extend((0xE5900000, 0xE3500000, ("b", 1, "fail")))


def _build_read_object(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
    *,
    regs: tuple[int, int, int],
) -> None:
    phys_reg, size_reg, dest_reg = regs
    tag = f"zero_ops_{len(labels)}"
    _load_reg(code, literals, 0, base + 0x2100)
    code.extend((0xE3A01000, 0xE3A0200C))
    labels[tag] = len(code)
    code.extend((0xE4801004, 0xE2522001, ("b", 1, tag)))
    _load_reg(code, literals, 0, base + 0x2100)
    code.extend((0xE3A01004, 0xE5801000))
    code.extend((0xE1A01000 | phys_reg, 0xE5801008))
    _load_reg(code, literals, 2, NAND_PAGE - 1)
    code.extend(
        (
            0xE0801002 | (size_reg << 16),
            0xE1A01621,
            0xE1A01601,
            0xE5801010,
        )
    )
    code.extend((0xE1A01000 | dest_reg, 0xE5801018))
    _build_read_call(code, literals, base)


def _build_misc_scan(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    _load_reg(code, literals, 4, 0)
    _load_reg(code, literals, 5, MISC)
    _load_reg(code, literals, 6, NAND_PAGE)
    _load_reg(code, literals, 7, MISC_IMAGE)
    labels["misc_scan"] = len(code)
    _emit_uart(code, literals, "1", base)
    _build_read_object(code, literals, labels, base, regs=(5, 6, 7))
    _emit_uart(code, literals, "m", base)
    code.append(0xE5970360)
    _load_reg(code, literals, 1, BCB_MAGIC)
    code.extend((0xE1500001, ("b", 1, "misc_next")))
    code.append(0xE5D70364)
    code.extend((0xE3500001, ("b", 0, "slot_found")))
    labels["misc_next"] = len(code)
    _load_reg(code, literals, 1, MISC_RECORD)
    code.extend(
        (
            0xE0855001,
            0xE2844001,
            0xE3540008,
            ("b", 1, "misc_scan"),
            ("b", 14, "fail"),
        )
    )


def _build_slot_selection(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    labels["slot_found"] = len(code)
    _emit_uart(code, literals, "F", base)
    code.extend(
        (
            0xE5D74365,
            0xE5D75366,
            0xE204600F,
            0xE205700F,
            0xE1560007,
            ("b", 3, "firmware_prefer_b"),
            0xE3560000,
            ("b", 1, "slot_a"),
            ("b", 14, "fail"),
        )
    )
    labels["firmware_prefer_b"] = len(code)
    code.extend((0xE3570000, ("b", 1, "slot_b"), ("b", 14, "fail")))
    labels["slot_a"] = len(code)
    _load_reg(code, literals, 5, BOOT_A)
    _emit_uart(code, literals, "A", base)
    _load_reg(code, literals, 0, MISC_IMAGE + 0x365)
    code.extend((0xE5D00000, 0xE2000070, 0xE1A00220, 0xE2800030))
    _call_reg(code, literals, base + 0x1A00)
    _branch(code, 14, "boot")
    labels["slot_b"] = len(code)
    _load_reg(code, literals, 5, BOOT_B)
    _emit_uart(code, literals, "B", base)
    _load_reg(code, literals, 0, MISC_IMAGE + 0x366)
    code.extend((0xE5D00000, 0xE2000070, 0xE1A00220, 0xE2800030))
    _call_reg(code, literals, base + 0x1A00)


def _build_boot_read(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    labels["boot"] = len(code)
    _load_reg(code, literals, 4, BOOT_SIZE)
    _load_reg(code, literals, 7, BOOT_IMAGE)
    labels["boot_read"] = len(code)
    _load_reg(code, literals, 6, DOWNLOAD_CHUNK)
    code.extend((0xE1540006, ("b", 2, "boot_read_size"), 0xE1A06004))
    labels["boot_read_size"] = len(code)
    _build_read_object(code, literals, labels, base, regs=(5, 6, 7))
    _emit_uart(code, literals, "b", base)
    code.extend(
        (
            0xE0855006,
            0xE0877006,
            0xE0444006,
            0xE3540000,
            ("b", 1, "boot_read"),
        )
    )


def _build_boot_validation(
    code: list[object],
    literals: list[int],
    base: int,
) -> None:
    _emit_uart(code, literals, "R", base)
    _load_reg(code, literals, 4, BOOT_IMAGE)
    code.append(0xE5940000)
    _load_reg(code, literals, 1, MAGIC_ANDR)
    code.extend((0xE1500001, ("b", 1, "fail")))
    code.append(0xE5940004)
    _load_reg(code, literals, 1, MAGIC_OID)
    code.extend((0xE1500001, ("b", 1, "fail")))
    for offset in (0x18, 0x28):
        code.append(0xE5940000 | offset)
        code.extend((0xE3500000, ("b", 1, "fail")))
    code.append(0xE5940024)
    _load_reg(code, literals, 1, PAGE)
    code.extend((0xE1500001, ("b", 1, "fail")))
    code.extend((0xE5946008, 0xE594700C, 0xE5948010, 0xE594A014, 0xE594B020))
    _load_reg(code, literals, 1, MTK_HDR)
    code.extend((0xE1560001, ("b", 9, "fail")))
    _load_reg(code, literals, 1, 0x01000000)
    code.extend(
        (
            0xE1560001,
            ("b", 8, "fail"),
            0xE3580000,
            ("b", 0, "fail"),
            0xE1580001,
            ("b", 8, "fail"),
        )
    )
    _load_reg(code, literals, 1, DOWNLOAD_CHUNK)
    code.extend((0xE1580001, ("b", 8, "fail")))
    for register, address in (
        (7, KERNEL_ADDR),
        (10, RAMDISK_ADDR),
        (11, TAGS_ADDR),
    ):
        _load_reg(code, literals, 1, address)
        code.extend((0xE1500001 | (register << 16), ("b", 1, "fail")))
    _load_reg(code, literals, 0, BOOT_IMAGE + PAGE)
    code.append(0xE5901000)
    _load_reg(code, literals, 2, MTK_MAGIC)
    code.extend((0xE1510002, ("b", 1, "fail")))
    code.append(0xE5901004)
    _load_reg(code, literals, 2, MTK_HDR)
    code.extend((0xE0462002, 0xE1510002, ("b", 1, "fail")))
    code.append(0xE5940A24)
    _load_reg(code, literals, 1, ZIMAGE_MAGIC)
    code.extend((0xE1500001, ("b", 1, "fail")))
    _load_reg(code, literals, 0, BOOT_IMAGE + PAGE)
    _load_reg(code, literals, 1, PAGE - 1)
    code.append(0xE0862001)
    _load_reg(code, literals, 1, 0xFFFFF800)
    code.extend((0xE0022001, 0xE0800002))
    _load_reg(code, literals, 1, BOOT_IMAGE + BOOT_SIZE)
    code.extend((0xE0411000, 0xE1580001, ("b", 8, "fail")))
    code.extend(
        (
            0xE5D01000,
            0xE351001F,
            ("b", 1, "fail"),
            0xE5D01001,
            0xE351008B,
            ("b", 1, "fail"),
            0xE5D01002,
            0xE3510008,
            ("b", 1, "fail"),
        )
    )


def _build_copy_data(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
    *,
    dtb_params: tuple[int, int, int, int, int],
) -> None:
    dtb_len, slot_off, ubi_block_off, ubi_vol_off, initrd_end_off = dtb_params
    _emit_uart(code, literals, "H", base)
    code.extend((0xE1A0100A, 0xE1A02008))
    labels["copy_ramdisk"] = len(code)
    code.extend((0xE4D03001, 0xE4C13001, 0xE2522001, ("b", 1, "copy_ramdisk")))
    _emit_uart(code, literals, "h", base)
    _load_reg(code, literals, 0, BOOT_IMAGE + PAGE + MTK_HDR)
    code.extend((0xE1A01007, 0xE2462C02))
    labels["copy_kernel"] = len(code)
    code.extend((0xE4D03001, 0xE4C13001, 0xE2522001, ("b", 1, "copy_kernel")))
    _emit_uart(code, literals, "k", base)
    _load_reg(code, literals, 0, base + 0x2400)
    code.extend((0xE1A0100B, 0xE3A02000))
    _load_reg(code, literals, 2, dtb_len)
    labels["copy_dtb"] = len(code)
    code.extend((0xE4D03001, 0xE4C13001, 0xE2522001, ("b", 1, "copy_dtb")))
    _load_reg(code, literals, 0, BOOT_B + BOOT_SIZE)
    code.extend((0xE1550000, ("b", 1, "dtb_done")))
    for offset, char in (
        (slot_off, "b"),
        (ubi_block_off, "1"),
        (ubi_vol_off, "1"),
    ):
        _load_reg(code, literals, 0, offset)
        code.append(0xE08B0000)
        _load_reg(code, literals, 1, ord(char))
        code.append(0xE5C01000)
    labels["dtb_done"] = len(code)
    _load_reg(code, literals, 0, TAGS_ADDR + initrd_end_off)
    code.extend((0xE08A1008, 0xE6BF1F31, 0xE5801000))
    _emit_uart(code, literals, "d", base)


def _publish_cache(
    code: list[object],
    labels: dict[str, int],
    base_reg: int,
    size_reg: int,
    tag: str,
) -> None:
    code.extend(
        (
            0xE1A04000 | base_reg,
            0xE0805000 | (base_reg << 16) | size_reg,
            0xE2455001,
            0xE3E0301F,
            0xE0055003,
            0xE2855020,
            0xE0044003,
        )
    )
    label = f"publish_{tag}_{len(labels)}"
    labels[label] = len(code)
    code.extend(
        (0xEE074F9A, 0xE2844020, 0xE1540005, ("b", 3, label), 0xF57FF04F)
    )


def _copy_words(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    *,
    copy: tuple[int, int, int, str],
) -> None:
    source, destination, size, tag = copy
    _load_reg(code, literals, 0, source)
    _load_reg(code, literals, 1, destination)
    _load_reg(code, literals, 2, size)
    labels[tag] = len(code)
    code.extend((0xE4903004, 0xE4813004, 0xE2522004, ("b", 1, tag)))


def _build_firmware_prepare(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
    config: dict[str, object],
) -> None:
    _emit_uart(code, literals, "p", base)
    labels["firmware_prepare"] = len(code)
    _load_reg(code, literals, 4, TEE2_SIZE)
    _load_reg(code, literals, 5, TEE2_PHYSICAL)
    _load_reg(code, literals, 7, 0x49000000)
    _emit_uart(code, literals, "2", base)
    labels["firmware_read"] = len(code)
    _load_reg(code, literals, 6, DOWNLOAD_CHUNK)
    code.extend((0xE1540006, ("b", 2, "firmware_read_size"), 0xE1A06004))
    labels["firmware_read_size"] = len(code)
    _build_read_object(code, literals, labels, base, regs=(5, 6, 7))
    _emit_uart(code, literals, "e", base)
    code.extend(
        (
            0xE0855006,
            0xE0877006,
            0xE0444006,
            0xE3540000,
            ("b", 1, "firmware_read"),
        )
    )
    _emit_uart(code, literals, "t", base)
    bridge = config["bridge"]
    _copy_words(
        code, literals, labels,
        copy=(base + BRIDGE_OFFSET, 0x40C00000, len(bridge), "copy_bridge"),
    )
    atf_size = int(config.get("atf_size", ATF_SIZE_DEFAULT))
    tee_size = int(config.get("tee_size", TEE_SIZE_DEFAULT))
    tee_src = 0x49000200 + atf_size + 0x200
    tee_dst = 0x40C35200 + atf_size + 0x200
    oem = config["oem"]
    _copy_words(
        code, literals, labels,
        copy=(base + OEM_OFFSET, 0x40C10000, len(oem), "copy_oem"),
    )
    _copy_words(
        code, literals, labels,
        copy=(0x49000200, 0x40C35200, atf_size, "copy_atf_container"),
    )
    _copy_words(
        code, literals, labels,
        copy=(tee_src, tee_dst, tee_size, "copy_tee_container"),
    )


def _build_meid_check(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    _load_reg(code, literals, 0, base + MEID_OFFSET)
    _load_reg(code, literals, 1, 0x40C0F10C)
    code.extend((0xE3A02000, 0xE3E03000))
    for i in range(4):
        code.extend(
            (
                0xE5904000 | (i * 4),
                0xE5814000 | (i * 4),
                0xE1822004,
                0xE0033004,
            )
        )
    code.extend(
        (
            0xE3520000,
            ("b", 0, "meid_zero"),
            0xE3730001,
            ("b", 0, "meid_erased"),
        )
    )
    _emit_uart(code, literals, "M", base)
    for offset, value in ((0, 0x43505549), (4, 1), (8, 0x8167)):
        _load_reg(code, literals, 0, 0x40C0F100 + offset)
        _load_reg(code, literals, 1, value)
        code.append(0xE5801000)
    _load_reg(code, literals, 0, 0x40C00000)
    _load_reg(code, literals, 2, 0x280000)
    _publish_cache(code, labels, 0, 2, "firmware")


def _build_cleanup_and_jump(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
    restores: list[tuple[int, int]],
) -> None:
    _emit_uart(code, literals, "J", base)
    code.extend((0xE3A00000, 0xE5890010, ("b", 14, "cleanup")))
    labels["meid_zero"] = len(code)
    _emit_uart(code, literals, "Z", base)
    _branch(code, 14, "fail")
    labels["meid_erased"] = len(code)
    _emit_uart(code, literals, "E", base)
    labels["fail"] = len(code)
    _emit_uart(code, literals, "X", base)
    code.extend((0xE3A00001, 0xE5890010))
    labels["cleanup"] = len(code)
    for address, value in restores:
        _load_reg(code, literals, 0, address)
        _load_reg(code, literals, 1, value)
        code.append(0xE5801000)
    code.extend(
        (
            0xEE115F10,
            0xE3C55005,
            0xE3C55A01,
            0xEE015F10,
            0xE3A00000,
            0xF57FF04F,
            0xEE070F15,
            0xF57FF04F,
            0xF57FF06F,
            0xE5990010,
            0xE3500000,
            ("b", 1, "fallback"),
        )
    )
    _emit_uart(code, literals, "K", base)
    _load_reg(code, literals, 15, FIRMWARE_ENTRY)
    labels["fallback"] = len(code)
    _load_reg(code, literals, 15, FALLBACK)
    labels["halt"] = len(code)
    code.extend((0xE320F003, ("b", 14, "halt")))


def _build_gate(base: int) -> bytes:
    gate_base = base + 0x1800
    frame = base + 0x2000
    gate: list[int | tuple[int, int] | tuple[str, int, int]] = [
        0xE202C006,
        0xE35C0002,
        ("b", 1, -1),
        0xE201C0FF,
    ]
    for command in READ_COMMANDS:
        gate.extend((0xE35C0000 | command, ("b", 0, -1)))
    gate.extend(((3, 0), 0xE593C000, 0xE28CC001, 0xE583C000, 0xE5831004, 0xE12FFF1E))
    allowed = len(gate)
    gate.append((15, 1))
    gate = [
        ("b", word[1], allowed)
        if isinstance(word, tuple) and len(word) == ARM_BRANCH_TUPLE
        else word
        for word in gate
    ]
    return assemble_arm(gate_base, gate, [frame + 36, CTRL])


def _dtb_patch_offsets(dtb: bytes) -> tuple[int, int, int]:
    patterns = (
        (b"androidboot.slot_suffix=_a", b"a"),
        (b"ubi.block=1,0", b"0"),
        (b"ubiblock1_0", b"0"),
    )
    offsets = []
    for pattern, expected in patterns:
        start = dtb.find(pattern)
        if start < 0 or dtb.find(pattern, start + 1) >= 0:
            raise FatalError(
                message=f"DTB patch target missing or ambiguous: {pattern!r}"
            )
        end = start + len(pattern) - 1
        if dtb[end : end + 1] != expected:
            raise FatalError(message=f"unexpected DTB byte at patch offset {end}")
        offsets.append(end)
    return tuple(offsets)  # type: ignore[return-value]


def _resolve_code(
    code: list[object],
    labels: dict[str, int],
) -> list[int | tuple[int, int] | tuple[str, int, int]]:
    return [
        ("b", word[1], labels[word[2]])
        if isinstance(word, tuple) and len(word) == ARM_BRANCH_TUPLE
        else word
        for word in code
    ]


def _assemble_image(
    *,
    body: bytes,
    config: dict[str, object],
) -> bytes:
    dtb: bytes = config["dtb"]
    bridge: bytes = config["bridge"]
    meid: bytes = config["meid"]
    oem: bytes = config["oem"]
    gate = _build_gate(ENTRY)
    uart_stub = _load_asset("uart-stub.bin", UART_STUB_SHA)
    image = bytearray(b"\xff" * BLOCK)
    image[: 0x2400] = bytes(0x2400)
    image[: len(body)] = body
    image[0x1800 : 0x1800 + len(gate)] = gate
    image[0x1A00 : 0x1A00 + len(uart_stub)] = uart_stub
    stub = [
        0xE3A00000, 0xE3A01000, 0xE59F2000,
        0xE59FF000, TAGS_ADDR, KERNEL_ADDR,
    ]
    struct.pack_into(
        "<14I", image, 0x2000,
        1, 0, 0, 0, 0, 0, 0xFFFFFFFF, 0, 0,
        CONTEXT, MISC_IMAGE, 0, 0, 0,
    )
    image[0x2000 : 0x2000 + 8] = b"CRPNLD01"
    struct.pack_into(
        "<12I", image, 0x2100,
        4, 0, MISC, 0, NAND_PAGE, 0, MISC_IMAGE, 0, 0, 0, 0, 0,
    )
    struct.pack_into(f"<{len(stub)}I", image, 0x2300, *stub)
    image[0x2400 : 0x2400 + len(dtb)] = dtb
    image[BRIDGE_OFFSET : BRIDGE_OFFSET + len(bridge)] = bridge
    image[MEID_OFFSET : MEID_OFFSET + MEID_LENGTH] = meid
    image[OEM_OFFSET : OEM_OFFSET + len(oem)] = oem
    return bytes(image)


def slot_loader(*, config: dict[str, object]) -> bytes:
    dtb: bytes = config["dtb"]
    meid: bytes = config["meid"]
    donor: bytes = config["donor"]
    initrd_end_offset: int = config["initrd_end_offset"]
    if len(meid) != MEID_LENGTH or meid in {bytes(MEID_LENGTH), b"\xff" * MEID_LENGTH}:
        raise FatalError(message="firmware requires a valid MEID")
    if 0x2400 + len(dtb) > BRIDGE_OFFSET:
        raise FatalError(message="DTB exceeds slot loader bridge boundary")
    base = ENTRY
    code: list[object] = []
    literals: list[int] = []
    labels: dict[str, int] = {}
    patch_offsets = _dtb_patch_offsets(dtb)
    _build_environment_checks(code, literals, base)
    _build_watchdog_disable(code, literals, labels, base)
    restores = _build_donor_patches(code, literals, donor)
    _build_misc_scan(code, literals, labels, base)
    _build_slot_selection(code, literals, labels, base)
    _build_boot_read(code, literals, labels, base)
    _build_boot_validation(code, literals, base)
    _build_copy_data(
        code, literals, labels, base,
        dtb_params=(len(dtb), *patch_offsets, initrd_end_offset),
    )
    _publish_cache(code, labels, 7, 2, "kernel")
    _load_reg(code, literals, 2, MTK_HDR)
    code.append(0xE0462002)
    _publish_cache(code, labels, 7, 2, "kernel2")
    _publish_cache(code, labels, 10, 8, "ramdisk")
    _load_reg(code, literals, 2, len(dtb))
    _publish_cache(code, labels, 11, 2, "dtb")
    _build_firmware_prepare(code, literals, labels, base, config)
    _build_meid_check(code, literals, labels, base)
    _build_cleanup_and_jump(code, literals, labels, base, restores)
    resolved = _resolve_code(code, labels)
    body = assemble_arm(base, resolved, literals)
    if len(body) >= GATE_BOUNDARY:
        raise FatalError(message="slot loader body exceeds gate boundary")
    return _assemble_image(body=body, config=config)


def block4_firmware(
    *,
    donor_preloader: bytes,
    block11: bytes,
) -> bytes:
    block = bytearray(block4_bootstrap(donor_preloader=donor_preloader))
    for offset, (old, new) in BLOCK4_ENTRY_CHANGES.items():
        actual = struct.unpack_from("<I", block, offset)[0]
        if actual != old:
            raise FatalError(
                message=f"unexpected block4 instruction at {offset:#x}"
            )
        struct.pack_into("<I", block, offset, new)
    for offset in BLOCK4_SIZE_OFFSETS:
        actual = struct.unpack_from("<I", block, offset)[0]
        if actual != BLOCK:
            raise FatalError(
                message=f"unexpected block4 size at {offset:#x}"
            )
    block[0x11000 : 0x11020] = hashlib.sha256(block11).digest()
    stubs = _load_asset("block4-stubs.bin", BLOCK4_STUBS_SHA)
    block[0x10808 : 0x1080C] = stubs[0:4]
    block[0x10B48 : 0x10B4C] = stubs[4:8]
    block[0x11100 : 0x11140] = stubs[8 : 8 + 0x40]
    block[0x11140 : 0x11180] = stubs[0x48 : 0x48 + 0x40]
    block[0x11180 : 0x11200] = stubs[0x88 : 0x88 + 0x80]
    read_literal = block.index(
        struct.pack("<I", READ), 0x10800, 0x10D00
    )
    if block.count(struct.pack("<I", READ), 0x10800, 0x10D00) != 1:
        raise FatalError(message="READ literal not unique in block4")
    struct.pack_into("<I", block, read_literal, 0x200F80)
    return bytes(block)


def tee1_candidate(
    *,
    config: dict[str, object],
    tee1_backup: bytes,
    donor_preloader: bytes,
    donor_atf: bytes,
) -> tuple[bytes, dict[str, object]]:
    if len(tee1_backup) != TEE1_SIZE:
        raise FatalError(message="wrong TEE1 backup length")
    block11 = slot_loader(config=config)
    block4 = block4_firmware(
        donor_preloader=donor_preloader, block11=block11
    )
    tee1 = bytearray(tee1_backup)
    tee1[0x000000 : 0x040000] = tee1_block0(donor_atf=donor_atf)
    zero = tee1_zero_block()
    for index in (1, 2, 3):
        tee1[index * BLOCK : (index + 1) * BLOCK] = zero
    tee1[0x100000 : 0x140000] = block4
    tee1[0x2C0000 : 0x300000] = block11
    manifest = {
        "block4_sha256": _sha(block4),
        "block11_sha256": _sha(block11),
        "full_tee1_sha256": _sha(bytes(tee1)),
    }
    return bytes(tee1), manifest
