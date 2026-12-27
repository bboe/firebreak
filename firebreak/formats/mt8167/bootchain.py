from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path

from firebreak.formats.mt8167.bundle import fdt_properties
from firebreak.formats.mt8167.firmware import idme_records, serialize_fdt
from firebreak.ui import FatalError

_HERE = Path(__file__).parent

ALLOWED_BOARDS = {b"amzn,crumpet-pvt", b"amzn,crumpet-mp-prq"}
ARM_BRANCH_TUPLE = 3
ARM_LDR_MAX = 4096
ASCII_DELETE = 0x7F
ASCII_SPACE = 0x20
ATAG_BOOT_MODE = 0x88610002
ATAG_BOOT_MODE_WORDS = 3
ATAG_LAST = 0x88610016
ATAG_MEMORY = 0x88610005
ATAG_MEMORY_WORDS = 60
ATAG_MIN_WORDS = 2

ATF_SIZE_DEFAULT = 0xD600
ATF_SIZE_LARGE = 0xE600
BCB_MAGIC = 0x42424100
BLOCK = 0x40000

BLOCK0_SHA = "a2d51efe724fd297a65f21812919902f9de5d3e56afb908009e845f91ec9e504"
BLOCK4_BASE_SHA = "f8eee8ed46f43d7bb9f4166c7157490af9857151451fbd3ba8f4f589b34c934b"
BLOCK4_SIZE_OFFSETS = (0x10C3C, 0x10C54)
BLOCK4_STUBS_SHA = "0811006d175b4013e2a9ad85a5a02dbca6ae17779e473864fe60ea536e9f94fd"

BOOTSTRAP_DONOR_RANGES = (
    (0x10700 - 0xFA00, 0x1E70C, 132),
    (0x10784 - 0xFA00, 0x1CEC0, 84),
)
BOOTSTRAP_PATCH_SHA = "e04802b321e06f62320e04d3880b47bac63eb34c1a4bfb815b77ba958e249b15"
BOOTSTRAP_PATCH_SIZE = 0x11F80 - 0xFA00
BOOT_A = 0x01300000

BOOT_B = 0x02740000
BOOT_IMAGE = 0x48000000
BOOT_SIZE = 0x00F40000

BRIDGE_OFFSET = 0x14000
BRIDGE_PATCH_ATF_E600 = (
    (0x02C4, 0xE3A02CD6, 0xE3A02CE6),
    (0x02D4, 0xE2861B36, 0xE2861B3A),
    (0x0500, 0x1AFFFFB8, 0xE320F000),
)
BRIDGE_SHA = "350f7636646ab3795cb84670dcd81e55341fde76005f45ef983d3c7fb40e8350"
CONTEXT = 0x42000080

CTRL = 0x21500D
DONOR_ATF_SHA = "7a67d27a1daf5738d0ebeae3c2b9eb9646381f65936b13af8cbeb2f8ff0cd039"
DONOR_ATF_SIZE = 59392
DONOR_GFH_OFFSET = 0x8000
DONOR_GFH_SIZE_OFFSET = 0x8020
DONOR_PRELOADER_SHA = "a5b30bff5dc20e7f426e45197b77f175a6d986ecb9329c6e96767b21a04cd2a5"
DONOR_PRELOADER_SIZE = 184320
DOWNLOAD_CHUNK = 0x400000
ENTRY = 0x46C00000
BLOCK4_ENTRY_CHANGES: dict[int, tuple[int, int]] = {
    0x10C38: (0x18000000, 0x10C0000),
    0x10C40: (0x43000000, ENTRY),
    0x10C50: (0x43000000, ENTRY),
    0x10C98: (0x43000000, ENTRY),
}
FALLBACK = 0x200000
FASTBOOT_ARGS_OFFSET = 0x3B000
FASTBOOT_ARGS_SIZE = 1024
FASTBOOT_ARGS_TAG = 0x88610001
FASTBOOT_LK_BODY = 233532
FASTBOOT_LK_DST = 0x41E00000
FASTBOOT_LK_STUB_DST = 0x40C00390
FASTBOOT_READ_SIZE = 0x3A000
FASTBOOT_STUB_OFFSET = 0x3B400
FDT_BEGIN_NODE = 1
FDT_END = 9
FDT_END_NODE = 2
FDT_HEADER_MIN = 40
FDT_MAGIC = 0xD00DFEED
FDT_NOP = 4
FDT_PROP = 3
FDT_U32_SIZE = 4
FIRMWARE_CMDLINE = (
    "console=tty0 console=ttyMT0,921600n1 earlycon=uart8250,mmio32,0x11005000"
    " vmalloc=496M androidboot.hardware=mt8167 androidboot.secure_cpu=1"
    " androidboot.unlocked_kernel=false androidboot.pl_version=0x0001"
    " androidboot.tee_version=0x0001 androidboot.lk_version=0x0001"
    " androidboot.prod=1 androidboot.pl_build_desc=9eb982d-20231103_072325"
    " androidboot.lk_build_desc=6f7225e-20230407_002912"
    " androidboot.verifiedbootstate=green bootopt=64S3,32N2,32N2"
    " lowmemorykiller.minfree=1536,2048,4096,8192,16384,16384"
    " lowmemorykiller.adj=0,100,200,300,900,906 buildvariant=user"
    " veritykeyid=id:f3530e18f64d11fc25eb2dd762979f078de990bf"
    " androidboot.selinux=enforce androidboot.veritymode=enforcing"
    " androidboot.slot_suffix=_a rootwait ro init=/init"
    " ubi.mtd=persist,4096,4,0 ubi.mtd=userdata,4096,20,1 skip_initramfs"
    " ubi.block=1,0 root=/dev/dm-0"
    ' dm="system none ro,0 1 android-verity /dev/ubiblock1_0"'
    " leds-is31fl3236.ledcalibparams=0"
)
FIRMWARE_ENTRY = 0x40C005E0
FIRMWARE_MEMORY_REG = struct.pack(">4Q", 0x40000000, 0x0F7C0000, 0x4F800000, 0x00800000)
FIRMWARE_RESERVATIONS = (
    (ENTRY, 0x40000),
    (0x4E000000, 0x20000),
    (0x4FE00000, 0x200000),
)
FIRMWARE_TEE_RESERVED = struct.pack("<2Q", 0x4F7C0000, 0x00040000)
FIRMWARE_TEMPLATE_INITRD_END = 0x4670CFFC
FIRMWARE_TEMPLATE_INITRD_START = 0x45000000
FIRMWARE_TEMPLATE_RESERVATIONS = (
    (0x40000000, 0x8000),
    (0x40C0F000, 0x1000),
    (0x42000000, 0x200000),
    (0x4F7C0000, 0x640000),
)
FIRMWARE_TEMPLATE_SHA = {
    b"amzn,crumpet-mp-prq": (
        "eff84524aa5c2923e722dbe5bd2d2ab95f3a27a34fa0d0eb1bab1f87159a26e0"
    ),
    b"amzn,crumpet-pvt": (
        "c986c803991cf46e8be9f253a4e6c1c1e75cbf2504506a152e369f921676bef2"
    ),
}
FIRMWARE_TIMER_INTERRUPTS = 24
GATE_BOUNDARY = 0x1800
IDME_VALUE_DEPTH = 2
KERNEL_ADDR = 0x40008000
LK_HEADER_SIZE = 0x200
LK_SELECTORS: dict[bytes, bytes] = {
    b"0180001500020021": b"amzn,crumpet-mp-prq",
    b"0180001400020018": b"amzn,crumpet-pvt",
    b"0180001300020018": b"amzn,crumpet-dvt",
    b"0180000210020018": b"amzn,crumpet-evt1",
    b"0180000200020018": b"amzn,crumpet-evt",
    b"0180000100020018": b"amzn,crumpet-hvt",
    b"ffffff0000000000": b"amzn,crumpet",
}
MAGIC_ANDR = 0x52444E41
MAGIC_OID = 0x2144494F
MEID_LENGTH = 16
MEID_OFFSET = 0x15100
MISC = 0x00A00000
MISC_IMAGE = 0x47000000
MISC_RECORD = 0x40000
MISC_RECORDS = 8
MTK_HDR = 0x200
MTK_MAGIC = 0x58881688
NAND_PAGE = 0x1000
OEM_CODE_OFFSET = 33536

OEM_CODE_SHA = "c9c9da590777086f95c12ef7471dfc333bd1b6f5c5e7cf512223394e91327cc7"
OEM_CODE_SIZE = 150784

OEM_OFFSET = 0x16000

PAGE = 0x800
RAMDISK_ADDR = 0x44000000

READ = 0x213B95
READ_COMMANDS = (0, 5, 0x30, 0x70, 0x90, 0xE0, 0xEC, 0xEE, 0xFF)

STAGE_SIZE = 0x10000
STOCK_DTB_SHA = {
    b"amzn,crumpet-mp-prq": (
        "83558e5dc3b48320aadd939b3f6430aeed726996f1f4c08d4acc8e26d0261582"
    ),
    b"amzn,crumpet-pvt": (
        "d83ae5489b7a3bb6b7d1a86dd45192cc2656aed47cb06caf9dae8988f98da766"
    ),
}
TAGS_ADDR = 0x4E000000
TEE1_BLOCKS = {0, 1, 2, 3, 4, 11}
TEE1_SIZE = 0x500000
TEE2_PHYSICAL = 0x2240000
TEE2_SIZE = 0x500000
TEE_SIZE_DEFAULT = 0x232C00
UART_STUB_SHA = "ef54169c680801a2375e8c3074febb0591afdeb813697177c1d1c58bf48a1bac"
ZERO_BLOCK_SHA = "8a39d2abd3999ab73c34db2476849cddf303ce389b35826850f9a700589b4a90"
ZIMAGE_MAGIC = 0x016F2818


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
    image[:0x2400] = bytes(0x2400)
    image[: len(body)] = body
    image[0x1800 : 0x1800 + len(gate)] = gate
    image[0x1A00 : 0x1A00 + len(uart_stub)] = uart_stub
    stub = [
        0xE3A00000,
        0xE3A01000,
        0xE59F2000,
        0xE59FF000,
        TAGS_ADDR,
        KERNEL_ADDR,
    ]
    image[0x2000:0x2040] = b"CRPNLD01" + struct.pack(
        "<14I",
        1,
        0,
        0,
        0,
        0,
        0,
        0xFFFFFFFF,
        0,
        0,
        CONTEXT,
        MISC_IMAGE,
        0,
        0,
        0,
    )
    struct.pack_into(
        "<12I",
        image,
        0x2100,
        4,
        0,
        MISC,
        0,
        NAND_PAGE,
        0,
        MISC_IMAGE,
        0,
        0,
        0,
        0,
        0,
    )
    struct.pack_into(f"<{len(stub)}I", image, 0x2300, *stub)
    image[0x2400 : 0x2400 + len(dtb)] = dtb
    image[BRIDGE_OFFSET : BRIDGE_OFFSET + len(bridge)] = bridge
    image[MEID_OFFSET : MEID_OFFSET + MEID_LENGTH] = meid
    image[OEM_OFFSET : OEM_OFFSET + len(oem)] = oem
    if config.get("fastboot_args") is not None:
        args: bytes = config["fastboot_args"]
        stub = assemble_arm(
            FASTBOOT_LK_STUB_DST, [(4, 0), (15, 1)], [TAGS_ADDR, FASTBOOT_LK_DST]
        )
        image[FASTBOOT_ARGS_OFFSET : FASTBOOT_ARGS_OFFSET + len(args)] = args
        image[FASTBOOT_STUB_OFFSET : FASTBOOT_STUB_OFFSET + 20] = stub.ljust(20, b"\0")
    return bytes(image)


def _branch(code: list[object], condition: int, label: str) -> None:
    code.append(("b", condition, label))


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
    code.extend((
        0xE0855006,
        0xE0877006,
        0xE0444006,
        0xE3540000,
        ("b", 1, "boot_read"),
    ))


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
    code.extend((
        0xE1560001,
        ("b", 8, "fail"),
        0xE3580000,
        ("b", 0, "fail"),
        0xE1580001,
        ("b", 8, "fail"),
    ))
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
    code.extend((
        0xE5D01000,
        0xE351001F,
        ("b", 1, "fail"),
        0xE5D01001,
        0xE351008B,
        ("b", 1, "fail"),
        0xE5D01002,
        0xE3510008,
        ("b", 1, "fail"),
    ))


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
    code.extend((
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
    ))
    _emit_uart(code, literals, "K", base)
    _load_reg(code, literals, 15, FIRMWARE_ENTRY)
    labels["fallback"] = len(code)
    _load_reg(code, literals, 15, FALLBACK)
    labels["halt"] = len(code)
    code.extend((0xE320F003, ("b", 14, "halt")))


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


def _build_donor_patches(
    code: list[object],
    literals: list[int],
    donor: bytes,
    base: int,
) -> list[tuple[int, int]]:
    patches = (
        (0x2110F4, (0x47702000,)),
        (0x213BB8, (0x43C0201D, 0xBF004770)),
        (0x213E3C, (0x43C0201D, 0xBF004770)),
        (CONTEXT + 0x14, (base + 0x1800,)),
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
    code.extend((
        0xE3A0A001,
        0xE3A00000,
        0xF57FF04F,
        0xEE070F15,
        0xF57FF04F,
        0xF57FF06F,
    ))
    return restores


def _build_environment_checks(
    code: list[object],
    literals: list[int],
    base: int,
) -> None:
    _load_reg(code, literals, 13, 0x237F00)
    _load_reg(code, literals, 9, base + 0x2000)
    _emit_uart(code, literals, "S", base)
    code.extend((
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
    ))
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


def _build_fastboot(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
    config: dict[str, object],
) -> None:
    args: bytes = config["fastboot_args"]
    if len(args) != FASTBOOT_ARGS_SIZE or struct.unpack_from("<2I", args) != (
        3,
        FASTBOOT_ARGS_TAG,
    ):
        raise FatalError(message="firmware requires prepared preloader ATAGs")
    _load_reg(code, literals, 0, 0x10005380)
    code.extend((0xE5901000, 0xE3C11D07, 0xE5801000))
    _load_reg(code, literals, 1, 0x400)
    for address in (0x10005028, 0x10005904, 0x10005624, 0x10005524):
        _load_reg(code, literals, 0, address)
        code.append(0xE5801000)
    code.append(0xF57FF04F)
    _load_reg(code, literals, 0, 4096)
    labels["button_settle"] = len(code)
    code.extend((0xE2500001, ("b", 1, "button_settle")))
    _load_reg(code, literals, 0, 0x10005220)
    code.extend((0xE5901000, 0xE3110B01, ("b", 1, "normal_slot")))
    _emit_uart(code, literals, "B", base)
    code.extend((0xE3A00001, 0xE589003C))
    _load_reg(code, literals, 5, 0x100000)
    _load_reg(code, literals, 6, FASTBOOT_READ_SIZE)
    _load_reg(code, literals, 7, BOOT_IMAGE)
    _build_read_object(code, literals, labels, base, regs=(5, 6, 7))
    code.append(0xE5970000)
    _load_reg(code, literals, 1, MTK_MAGIC)
    code.extend((0xE1500001, ("b", 1, "fail"), 0xE5970004))
    _load_reg(code, literals, 1, FASTBOOT_LK_BODY)
    code.extend((0xE1500001, ("b", 1, "fail")))
    _load_reg(code, literals, 0, BOOT_IMAGE + MTK_HDR)
    _load_reg(code, literals, 1, FASTBOOT_LK_DST)
    _load_reg(code, literals, 2, FASTBOOT_LK_BODY)
    labels["copy_lk_body"] = len(code)
    code.extend((0xE4903004, 0xE4813004, 0xE2522004, ("b", 1, "copy_lk_body")))
    _load_reg(code, literals, 0, base + FASTBOOT_ARGS_OFFSET)
    _load_reg(code, literals, 1, TAGS_ADDR)
    _load_reg(code, literals, 2, len(args))
    labels["copy_lk_args"] = len(code)
    code.extend((0xE4903004, 0xE4813004, 0xE2522004, ("b", 1, "copy_lk_args")))
    _branch(code, 14, "firmware_prepare")
    labels["normal_slot"] = len(code)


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
    code.extend((
        0xE0855006,
        0xE0877006,
        0xE0444006,
        0xE3540000,
        ("b", 1, "firmware_read"),
    ))
    _emit_uart(code, literals, "t", base)
    bridge = config["bridge"]
    _copy_words(
        code,
        literals,
        labels,
        copy=(base + BRIDGE_OFFSET, 0x40C00000, len(bridge), "copy_bridge"),
    )
    if config.get("fastboot_args") is not None:
        code.extend((0xE599003C, 0xE3500000, ("b", 0, "bridge_kernel")))
        _copy_words(
            code,
            literals,
            labels,
            copy=(
                base + FASTBOOT_STUB_OFFSET,
                FASTBOOT_LK_STUB_DST,
                20,
                "copy_lk_stub",
            ),
        )
        labels["bridge_kernel"] = len(code)
    atf_size = int(config.get("atf_size", ATF_SIZE_DEFAULT))
    tee_size = int(config.get("tee_size", TEE_SIZE_DEFAULT))
    tee_src = 0x49000200 + atf_size + 0x200
    tee_dst = 0x40C35200 + atf_size + 0x200
    oem = config["oem"]
    _copy_words(
        code,
        literals,
        labels,
        copy=(base + OEM_OFFSET, 0x40C10000, len(oem), "copy_oem"),
    )
    _copy_words(
        code,
        literals,
        labels,
        copy=(0x49000200, 0x40C35200, atf_size, "copy_atf_container"),
    )
    _copy_words(
        code,
        literals,
        labels,
        copy=(tee_src, tee_dst, tee_size, "copy_tee_container"),
    )


def _build_firmware_template(*, compatible: bytes, stock_dtb: bytes) -> bytes:
    if compatible not in FIRMWARE_TEMPLATE_SHA:
        raise FatalError(message=f"unsupported target compatible: {compatible!r}")
    if compatible not in _root_compatible(stock_dtb):
        raise FatalError(message="stock DTB compatible mismatch")
    nodes = fdt_properties(data=stock_dtb)
    nodes["/chosen"]["bootargs"] = b"\x00"
    nodes["/chosen"]["linux,initrd-start"] = struct.pack(
        ">I", FIRMWARE_TEMPLATE_INITRD_START
    )
    nodes["/chosen"]["linux,initrd-end"] = struct.pack(
        ">I", FIRMWARE_TEMPLATE_INITRD_END
    )
    nodes["/memory@00000000"]["reg"] = FIRMWARE_MEMORY_REG
    nodes["/memory@00000000"]["tee_reserved_mem"] = FIRMWARE_TEE_RESERVED
    nodes["/timer"]["interrupts"] = nodes["/timer"]["interrupts"][
        :FIRMWARE_TIMER_INTERRUPTS
    ]
    nodes["/idme"] = {}
    template = bytearray(serialize_fdt(nodes=nodes, template=stock_dtb))
    extra = b"".join(
        struct.pack(">QQ", addr, size) for addr, size in FIRMWARE_TEMPLATE_RESERVATIONS
    )
    _, total, off_struct, off_strings, off_rsv, *_ = struct.unpack_from(
        ">10I", template
    )
    template[off_rsv:off_rsv] = extra
    struct.pack_into(">I", template, 4, total + len(extra))
    struct.pack_into(">I", template, 8, off_struct + len(extra))
    struct.pack_into(">I", template, 12, off_strings + len(extra))
    result = bytes(template)
    if _sha(result) != FIRMWARE_TEMPLATE_SHA[compatible]:
        raise FatalError(message="synthesized firmware template hash mismatch")
    return result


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
        code.extend((
            0xE5904000 | (i * 4),
            0xE5814000 | (i * 4),
            0xE1822004,
            0xE0033004,
        ))
    code.extend((
        0xE3520000,
        ("b", 0, "meid_zero"),
        0xE3730001,
        ("b", 0, "meid_erased"),
    ))
    _emit_uart(code, literals, "M", base)
    for offset, value in ((0, 0x43505549), (4, 1), (8, 0x8167)):
        _load_reg(code, literals, 0, 0x40C0F100 + offset)
        _load_reg(code, literals, 1, value)
        code.append(0xE5801000)
    _load_reg(code, literals, 0, 0x40C00000)
    _load_reg(code, literals, 2, 0x280000)
    _publish_cache(code, labels, 0, 2, "firmware")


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
    code.extend((
        0xE0855001,
        0xE2844001,
        0xE3540008,
        ("b", 1, "misc_scan"),
        ("b", 14, "fail"),
    ))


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
    code.extend((
        0xE0801002 | (size_reg << 16),
        0xE1A01621,
        0xE1A01601,
        0xE5801010,
    ))
    code.extend((0xE1A01000 | dest_reg, 0xE5801018))
    _build_read_call(code, literals, base)


def _build_slot_selection(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    labels["slot_found"] = len(code)
    _emit_uart(code, literals, "F", base)
    code.extend((
        0xE5D74365,
        0xE5D75366,
        0xE204600F,
        0xE205700F,
        0xE1560007,
        ("b", 3, "firmware_prefer_b"),
        0xE3560000,
        ("b", 1, "slot_a"),
        ("b", 14, "fail"),
    ))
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


def _build_watchdog_disable(
    code: list[object],
    literals: list[int],
    labels: dict[str, int],
    base: int,
) -> None:
    _load_reg(code, literals, 0, 0x10007000)
    code.extend((0xE5901000, 0xE5891034, 0xE3110001, ("b", 0, "wdt_was_off")))
    _emit_uart(code, literals, "W", base)
    _branch(code, 14, "disable_wdt")
    labels["wdt_was_off"] = len(code)
    _emit_uart(code, literals, "w", base)
    labels["disable_wdt"] = len(code)
    _load_reg(code, literals, 1, 0x22000000)
    code.extend((0xE5801000, 0xE5901000, 0xE5891038, 0xE3110001, ("b", 1, "fail")))


def _call_reg(
    code: list[object],
    literals: list[int],
    address: int,
) -> None:
    _load_reg(code, literals, 12, address)
    code.append(0xE12FFF3C)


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


def _firmware_cmdline(*, idme: bytes, serial: str) -> bytes:
    records = idme_records(data=idme)
    led = records["ledparams"]["value"].rstrip(b"\0").decode("ascii")
    if not re.fullmatch(r"ledcalibparams=[0-9A-Fa-fXx,]+", led):
        raise FatalError(message="unsupported factory LED calibration format")
    cmdline = re.sub(
        r"leds-is31fl3236\.ledcalibparams=\S+",
        "leds-is31fl3236." + led,
        FIRMWARE_CMDLINE,
    )
    return (cmdline + " androidboot.serialno=" + serial).encode() + b"\0"


def _firmware_idme_additions(
    dtb: bytearray,
    strings: bytes,
    nodes: dict[str, dict[str, bytes]],
    records: dict[str, dict[str, object]],
    idme_end: int,
) -> int:
    additions = bytearray()
    permission_name = strings.index(b"permission\0")
    value_name = strings.index(b"value\0")
    for name, record in records.items():
        if not record["exported"]:
            continue
        existing_node = nodes.get("/idme/" + name)
        if existing_node is not None:
            if existing_node["value"] != record["value"] or existing_node[
                "permission"
            ] != struct.pack(">I", record["permissions"]):
                raise FatalError(message="exported IDME node drifted")
            continue
        name_bytes = name.encode("ascii") + b"\0"
        additions += struct.pack(">I", FDT_BEGIN_NODE) + name_bytes.ljust(
            (len(name_bytes) + 3) & ~3, b"\0"
        )
        additions += struct.pack(
            ">IIII", FDT_PROP, FDT_U32_SIZE, permission_name, record["permissions"]
        )
        value = _idme_text(record)
        additions += struct.pack(">III", FDT_PROP, len(value), value_name)
        additions += value.ljust((len(value) + 3) & ~3, b"\0") + struct.pack(
            ">I", FDT_END_NODE
        )
    dtb[idme_end:idme_end] = additions
    struct.pack_into(
        ">I", dtb, 36, struct.unpack_from(">I", dtb, 36)[0] + len(additions)
    )
    return len(additions)


def _firmware_merge_idme(
    reference: bytes,
    records: dict[str, dict[str, object]],
    devinfo: bytes,
) -> tuple[bytes, dict[str, dict[str, bytes]]]:
    nodes = {
        path: props
        for path, props in fdt_properties(data=reference).items()
        if not path.startswith("/idme/")
    }
    nodes["/chosen"]["atag,devinfo"] = devinfo
    for name, record in records.items():
        if record["exported"]:
            node: dict[str, bytes] = {}
            node["value"] = record["value"]
            node["permission"] = struct.pack(">I", record["permissions"])
            nodes["/idme/" + name] = node
    reference = serialize_fdt(nodes=nodes, template=reference)
    return reference, fdt_properties(data=reference)


def _firmware_prop_edit(  # ruff: ignore[too-many-arguments]
    *,
    cursor: int,
    dtb: bytearray,
    path: list[str],
    records: dict[str, dict[str, object]],
    strings: bytes,
    text_edits: list[tuple[int, int, bytes]],
) -> tuple[int, int | None]:
    length, nameoff = struct.unpack_from(">II", dtb, cursor + 4)
    name = strings[nameoff : strings.index(0, nameoff)]
    changed, initrd_end = 0, None
    if len(path) >= IDME_VALUE_DEPTH and path[-2] == "idme" and name == b"value":
        record = records[path[-1]]
        if dtb[cursor + 12 : cursor + 12 + length] != record["value"]:
            raise FatalError(message="exported IDME value drifted")
        value = _idme_text(record)
        replacement = struct.pack(">III", FDT_PROP, len(value), nameoff) + value.ljust(
            (len(value) + 3) & ~3, b"\0"
        )
        text_edits.append((cursor, cursor + ((12 + length + 3) & ~3), replacement))
    if path[-1].startswith("memory@") and name == b"reg":
        if length != len(FIRMWARE_MEMORY_REG) or struct.unpack_from(
            ">4Q", dtb, cursor + 12
        ) != struct.unpack(">4Q", FIRMWARE_MEMORY_REG):
            raise FatalError(message="firmware memory map drifted")
        changed = 1
    if path[-1] == "chosen" and name in {
        b"linux,initrd-start",
        b"linux,initrd-end",
    }:
        if length != FDT_U32_SIZE:
            raise FatalError(message="unexpected initrd property size")
        struct.pack_into(">I", dtb, cursor + 12, RAMDISK_ADDR)
        if name == b"linux,initrd-end":
            initrd_end = cursor + 12
    return changed, initrd_end


def _firmware_reservations(
    dtb: bytearray,
    off_rsv: int,
    off_struct: int,
    total: int,
    off_strings: int,
) -> int:
    existing = b"".join(
        struct.pack(">QQ", addr, size) for addr, size in FIRMWARE_TEMPLATE_RESERVATIONS
    ) + bytes(16)
    if dtb[off_rsv:off_struct] != existing:
        raise FatalError(message="firmware template reservations drifted")
    extra = b"".join(
        struct.pack(">QQ", addr, size) for addr, size in FIRMWARE_RESERVATIONS
    )
    struct.pack_into(">I", dtb, 4, total + len(extra))
    struct.pack_into(">I", dtb, 8, off_struct + len(extra))
    struct.pack_into(">I", dtb, 12, off_strings + len(extra))
    dtb[off_rsv:off_rsv] = extra
    if len(dtb) != total + len(extra):
        raise FatalError(message="firmware DTB length mismatch")
    if b"mediatek,mtee\0" not in dtb or b"psci\0" not in dtb:
        raise FatalError(message="firmware DTB lost a required node")
    return len(extra)


def _firmware_text_pass(  # ruff: ignore[complex-structure]
    dtb: bytearray,
    strings: bytes,
    off_struct: int,
    off_strings: int,
    records: dict[str, dict[str, object]],
) -> tuple[int, int, int]:
    cursor, path, changed, initrd_end, idme_end = off_struct, [], 0, None, None
    text_edits: list[tuple[int, int, bytes]] = []
    while cursor < off_strings:
        token = struct.unpack_from(">I", dtb, cursor)[0]
        if token == FDT_BEGIN_NODE:
            end = dtb.index(0, cursor + 4)
            path.append(dtb[cursor + 4 : end].decode())
            cursor = (end + 4) & ~3
        elif token == FDT_END_NODE:
            if path[-1] == "idme":
                idme_end = cursor
            path.pop()
            cursor += 4
        elif token == FDT_PROP:
            length = struct.unpack_from(">I", dtb, cursor + 4)[0]
            changed_here, end_off = _firmware_prop_edit(
                cursor=cursor,
                dtb=dtb,
                path=path,
                records=records,
                strings=strings,
                text_edits=text_edits,
            )
            changed += changed_here
            if end_off is not None:
                initrd_end = end_off
            cursor = (cursor + 12 + length + 3) & ~3
        elif token == FDT_NOP:
            cursor += 4
        elif token == FDT_END:
            break
        else:
            raise FatalError(message=f"invalid FDT token {token}")
    if changed != 1 or initrd_end is None or idme_end is None:
        raise FatalError(message="firmware DTB is missing required nodes")
    initrd_end += sum(
        len(value) - (end - start)
        for start, end, value in text_edits
        if start < initrd_end
    )
    idme_end += sum(
        len(value) - (end - start)
        for start, end, value in text_edits
        if start < idme_end
    )
    text_delta = sum(len(value) - (end - start) for start, end, value in text_edits)
    for start, end, value in reversed(text_edits):
        dtb[start:end] = value
    struct.pack_into(">I", dtb, 36, struct.unpack_from(">I", dtb, 36)[0] + text_delta)
    return initrd_end, idme_end, text_delta


def _idme_text(record: dict[str, object]) -> bytes:
    value = record["value"].rstrip(b"\0")
    if any(byte < ASCII_SPACE or byte >= ASCII_DELETE for byte in value):
        raise FatalError(message="this exported IDME record requires ASCII text")
    return value + b"\0"


def _load_asset(name: str, expected: str) -> bytes:
    data = (_HERE / name).read_bytes()
    if _sha(data) != expected:
        raise FatalError(message=f"changed firmware asset: {name}")
    return data


def _load_reg(
    code: list[object],
    literals: list[int],
    register: int,
    value: int,
) -> None:
    code.append((register, len(literals)))
    literals.append(value)


def _publish_cache(
    code: list[object],
    labels: dict[str, int],
    base_reg: int,
    size_reg: int,
    tag: str,
) -> None:
    code.extend((
        0xE1A04000 | base_reg,
        0xE0805000 | (base_reg << 16) | size_reg,
        0xE2455001,
        0xE3E0301F,
        0xE0055003,
        0xE2855020,
        0xE0044003,
    ))
    label = f"publish_{tag}_{len(labels)}"
    labels[label] = len(code)
    code.extend((0xEE074F9A, 0xE2844020, 0xE1540005, ("b", 3, label), 0xF57FF04F))


def _rebuild(blob: bytes, cmdline: bytes) -> bytes:
    (
        magic,
        total,
        off_struct,
        off_strings,
        _off_rsv,
        _version,
        _last,
        _cpid,
        size_strings,
        size_struct,
    ) = struct.unpack_from(">10I", blob, 0)
    if magic != FDT_MAGIC or total != len(blob):
        raise FatalError(message="invalid FDT for rebuild")
    strings = blob[off_strings : off_strings + size_strings]
    out = _rebuild_struct(blob, off_struct, size_struct, strings, cmdline)
    new_strings_off = off_struct + len(out)
    new_total = new_strings_off + len(strings)
    header = bytearray(blob[:off_struct])
    struct.pack_into(">I", header, 4, new_total)
    struct.pack_into(">I", header, 0x0C, new_strings_off)
    struct.pack_into(">I", header, 0x24, len(out))
    return bytes(header) + out + strings


def _rebuild_struct(
    blob: bytes,
    off_struct: int,
    size_struct: int,
    strings: bytes,
    cmdline: bytes,
) -> bytes:
    out = bytearray()
    cursor = off_struct
    path: list[str] = []
    replaced = 0
    while cursor < off_struct + size_struct:
        token = struct.unpack_from(">I", blob, cursor)[0]
        if token == FDT_BEGIN_NODE:
            end = blob.find(b"\0", cursor + 4)
            name = blob[cursor + 4 : end]
            size = (4 + len(name) + 1 + 3) & ~3
            out += blob[cursor : cursor + size]
            path.append(name.decode("latin1"))
            cursor += size
        elif token == FDT_END_NODE:
            out += blob[cursor : cursor + 4]
            path.pop()
            cursor += 4
        elif token == FDT_PROP:
            length, nameoff = struct.unpack_from(">II", blob, cursor + 4)
            end = strings.find(b"\0", nameoff)
            name = strings[nameoff:end].decode("latin1")
            body = (12 + length + 3) & ~3
            if name == "bootargs" and path and path[-1] == "chosen":
                value = cmdline
                body = (12 + len(value) + 3) & ~3
                out += struct.pack(">III", FDT_PROP, len(value), nameoff)
                out += value + b"\0" * (body - 12 - len(value))
                replaced += 1
            else:
                out += blob[cursor : cursor + body]
            cursor += (12 + length + 3) & ~3
        elif token == FDT_NOP:
            out += blob[cursor : cursor + 4]
            cursor += 4
        elif token == FDT_END:
            out += blob[cursor : cursor + 4]
            cursor += 4
            break
        else:
            raise FatalError(message=f"bad FDT token {token:#x} at {cursor:#x}")
    if replaced != 1:
        raise FatalError(message="the firmware DTB has no chosen bootargs")
    return bytes(out)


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


def _rewrite_atag(tag: int, words: int, value: bytearray) -> None:
    if tag == ATAG_BOOT_MODE:
        if words != ATAG_BOOT_MODE_WORDS:
            raise FatalError(message="unexpected native boot-mode tag")
        struct.pack_into("<I", value, 8, 99)
    elif tag == ATAG_MEMORY:
        if words != ATAG_MEMORY_WORDS:
            raise FatalError(message="unexpected native memory tag size")
        rank = struct.unpack_from("<2I", value, 8)
        memory = struct.unpack_from("<2Q", value, 0x28)
        reserved = struct.unpack_from("<2Q", value, 0xE0)
        stock = (rank, memory, reserved) == (
            (1, 0xF9C0000),
            (0x40000000, 0xF9C0000),
            (0x4F9C0000, 0x40000),
        )
        bridge = (rank, memory, reserved) == (
            (1, 0xF7C0000),
            (0x40000000, 0xF7C0000),
            (0x4F7C0000, 0x640000),
        )
        if not (stock or bridge) or struct.unpack_from("<I", value, 0x20)[0] != 1:
            raise FatalError(message="unsupported preloader DRAM/TEE reservations")
        struct.pack_into("<I", value, 12, 0xF7C0000)
        struct.pack_into("<Q", value, 0x30, 0xF7C0000)
        struct.pack_into("<2Q", value, 0xE0, 0x4F7C0000, 0x640000)


def _root_compatible(blob: bytes) -> list[bytes]:
    magic, total = struct.unpack_from(">2I", blob, 0)
    off_struct, off_strings = struct.unpack_from(">2I", blob, 8)
    size_strings = struct.unpack_from(">I", blob, 32)[0]
    if magic != FDT_MAGIC or total != len(blob):
        raise FatalError(message="invalid FDT for compatible lookup")
    strings = blob[off_strings : off_strings + size_strings]
    p, depth = off_struct, 0
    while p < total:
        token = struct.unpack_from(">I", blob, p)[0]
        if token == FDT_BEGIN_NODE:
            end = blob.find(b"\0", p + 4)
            p = (end + 1 + 3) & ~3
            depth += 1
        elif token == FDT_END_NODE:
            depth -= 1
            p += 4
        elif token == FDT_PROP:
            length, nameoff = struct.unpack_from(">II", blob, p + 4)
            end = strings.find(b"\0", nameoff)
            name = strings[nameoff:end]
            value = blob[p + 12 : p + 12 + length]
            p = (p + 12 + length + 3) & ~3
            if depth == 1 and name == b"compatible":
                return value.rstrip(b"\0").split(b"\0")
        elif token == FDT_NOP:
            p += 4
        elif token == FDT_END:
            break
        else:
            raise FatalError(message=f"bad FDT token {token:#x}")
    return []


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
                    condition << 28 | 0x0A000000 | ((target - index - 2) & 0xFFFFFF)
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


def block4_bootstrap(*, donor_preloader: bytes) -> bytes:
    if (
        len(donor_preloader) != DONOR_PRELOADER_SIZE
        or _sha(donor_preloader) != DONOR_PRELOADER_SHA
    ):
        raise FatalError(message="unexpected donor preloader for block 4")
    patch = bytearray(_load_asset("block4-bootstrap-patch.bin", BOOTSTRAP_PATCH_SHA))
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


def block4_firmware(
    *,
    block11: bytes,
    donor_preloader: bytes,
) -> bytes:
    block = bytearray(block4_bootstrap(donor_preloader=donor_preloader))
    for offset, (old, new) in BLOCK4_ENTRY_CHANGES.items():
        actual = struct.unpack_from("<I", block, offset)[0]
        if actual != old:
            raise FatalError(message=f"unexpected block4 instruction at {offset:#x}")
        struct.pack_into("<I", block, offset, new)
    for offset in BLOCK4_SIZE_OFFSETS:
        actual = struct.unpack_from("<I", block, offset)[0]
        if actual != BLOCK:
            raise FatalError(message=f"unexpected block4 size at {offset:#x}")
    block[0x11000:0x11020] = hashlib.sha256(block11).digest()
    stubs = _load_asset("block4-stubs.bin", BLOCK4_STUBS_SHA)
    block[0x10808:0x1080C] = stubs[0:4]
    block[0x10B48:0x10B4C] = stubs[4:8]
    block[0x11100:0x11140] = stubs[8 : 8 + 0x40]
    block[0x11140:0x11180] = stubs[0x48 : 0x48 + 0x40]
    block[0x11180:0x11200] = stubs[0x88 : 0x88 + 0x80]
    read_literal = block.index(struct.pack("<I", READ), 0x10800, 0x10D00)
    if block.count(struct.pack("<I", READ), 0x10800, 0x10D00) != 1:
        raise FatalError(message="READ literal not unique in block4")
    struct.pack_into("<I", block, read_literal, 0x200F80)
    return bytes(block)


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


def device_preloader(*, boot0: bytes, donor_preloader: bytes) -> bytes:
    if len(donor_preloader) != DONOR_PRELOADER_SIZE:
        raise FatalError(message="unexpected donor preloader size")
    if len(boot0) != BLOCK:
        raise FatalError(message="boot0 backup has wrong size")
    end = (
        DONOR_GFH_OFFSET
        + struct.unpack_from("<I", donor_preloader, DONOR_GFH_SIZE_OFFSET)[0]
    )
    if not DONOR_GFH_OFFSET + 0x300 < end <= len(donor_preloader) <= BLOCK:
        raise FatalError(message="invalid donor GFH length in preloader")
    return (
        boot0[:DONOR_GFH_OFFSET] + donor_preloader[DONOR_GFH_OFFSET:end] + boot0[end:]
    )


def firmware_bridge(*, atf_size: int = ATF_SIZE_DEFAULT) -> bytes:
    raw = _load_asset("firmware-bridge.bin", BRIDGE_SHA)
    if atf_size == ATF_SIZE_DEFAULT:
        return raw
    if atf_size != ATF_SIZE_LARGE:
        raise FatalError(message=f"unsupported ATF container size: {atf_size:#x}")
    bridge = bytearray(raw)
    for offset, old_word, new_word in BRIDGE_PATCH_ATF_E600:
        actual = struct.unpack_from("<I", bridge, offset)[0]
        if actual != old_word:
            raise FatalError(message=f"unexpected bridge instruction at {offset:#x}")
        struct.pack_into("<I", bridge, offset, new_word)
    return bytes(bridge)


def firmware_dtb(  # ruff: ignore[too-many-locals]
    *,
    devinfo: bytes,
    idme: bytes,
    serial: str,
    stock_dtb: bytes,
) -> tuple[bytes, int]:
    compatible = resolve_board(idme=idme)
    reference = _build_firmware_template(compatible=compatible, stock_dtb=stock_dtb)
    if _root_compatible(reference) != _root_compatible(stock_dtb):
        raise FatalError(message="firmware template compatible drifted from stock")
    records = idme_records(data=idme)
    reference, nodes = _firmware_merge_idme(reference, records, devinfo)
    cmdline = _firmware_cmdline(idme=idme, serial=serial)
    dtb = bytearray(_rebuild(reference, cmdline))
    _, total, off_struct, off_strings, off_rsv, *_ = struct.unpack_from(">10I", dtb)
    strings = bytes(dtb[off_strings:])
    initrd_end, idme_end, text_delta = _firmware_text_pass(
        dtb, strings, off_struct, off_strings, records
    )
    total += text_delta
    off_strings += text_delta
    added = _firmware_idme_additions(dtb, strings, nodes, records, idme_end)
    if initrd_end >= idme_end:
        initrd_end += added
    total += added
    off_strings += added
    struct.pack_into(">I", dtb, 4, total)
    struct.pack_into(">I", dtb, 12, off_strings)
    extra = _firmware_reservations(dtb, off_rsv, off_struct, total, off_strings)
    return bytes(dtb), initrd_end + extra


def oem_code_from_boot0(*, boot0: bytes) -> bytes:
    if len(boot0) < OEM_CODE_OFFSET + OEM_CODE_SIZE:
        raise FatalError(message="boot0 too short for OEM code extraction")
    oem = boot0[OEM_CODE_OFFSET : OEM_CODE_OFFSET + OEM_CODE_SIZE]
    if _sha(oem) != OEM_CODE_SHA:
        raise FatalError(message="OEM preloader code hash mismatch")
    return oem


def prepare_boot_args(*, raw: bytes) -> bytes:
    if len(raw) != FASTBOOT_ARGS_SIZE or struct.unpack_from("<2I", raw) != (
        3,
        FASTBOOT_ARGS_TAG,
    ):
        raise FatalError(message="missing original preloader ATAG capture")
    cursor, tags, seen = 0, bytearray(), set()
    while cursor + 8 <= FASTBOOT_ARGS_SIZE:
        words, tag = struct.unpack_from("<2I", raw, cursor)
        if words == 0:
            break
        end = cursor + words * 4
        if words < ATAG_MIN_WORDS or end > FASTBOOT_ARGS_SIZE or tag in seen:
            raise FatalError(message="invalid or duplicate preloader ATAG")
        seen.add(tag)
        value = bytearray(raw[cursor:end])
        _rewrite_atag(tag, words, value)
        if FASTBOOT_ARGS_TAG <= tag <= ATAG_LAST:
            tags += value
        cursor = end
    else:
        raise FatalError(message="unterminated preloader ATAG list")
    if not {0x88610001, 0x88610002, 0x88610004, 0x88610005} <= seen or (
        len(tags) + 8 > FASTBOOT_ARGS_SIZE
    ):
        raise FatalError(message="incomplete preloader ATAG list")
    return bytes(tags).ljust(FASTBOOT_ARGS_SIZE, b"\0")


def resolve_board(*, idme: bytes) -> bytes:
    records = idme_records(data=idme)
    board_id = records.get("board_id")
    if board_id is None or not board_id.get("exported"):
        raise FatalError(message="missing factory board_id in IDME")
    selector = LK_SELECTORS.get(board_id["value"])
    if selector not in ALLOWED_BOARDS:
        raise FatalError(message="unsupported factory board selector")
    return selector


def select_stock_dtb(*, compatible: bytes, kernel: bytes) -> bytes:
    if compatible not in STOCK_DTB_SHA:
        raise FatalError(message=f"unsupported target compatible: {compatible!r}")
    pos = 0
    while True:
        off = kernel.find(b"\xd0\x0d\xfe\xed", pos)
        if off < 0:
            break
        pos = off + 4
        if off + 8 > len(kernel):
            break
        total = struct.unpack_from(">I", kernel, off + 4)[0]
        if total < FDT_HEADER_MIN or off + total > len(kernel):
            continue
        blob = kernel[off : off + total]
        if _sha(blob) == STOCK_DTB_SHA[compatible]:
            return blob
    raise FatalError(
        message=f"no verified stock {compatible.decode('ascii', 'replace')} DTB"
        " in the kernel"
    )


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
    restores = _build_donor_patches(code, literals, donor, base)
    if config.get("fastboot_args") is not None:
        _build_fastboot(code, literals, labels, base, config)
    _build_misc_scan(code, literals, labels, base)
    _build_slot_selection(code, literals, labels, base)
    _build_boot_read(code, literals, labels, base)
    _build_boot_validation(code, literals, base)
    _build_copy_data(
        code,
        literals,
        labels,
        base,
        dtb_params=(len(dtb), *patch_offsets, initrd_end_offset),
    )
    _load_reg(code, literals, 2, MTK_HDR)
    code.append(0xE0462002)
    _publish_cache(code, labels, 7, 2, "kernel")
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


def tee1_block0(*, donor_atf: bytes) -> bytes:
    if len(donor_atf) != DONOR_ATF_SIZE or _sha(donor_atf) != DONOR_ATF_SHA:
        raise FatalError(message="unexpected donor ATF for TEE1 block 0")
    pad = BLOCK - len(donor_atf) - LK_HEADER_SIZE
    block = donor_atf + carrier_lk_header() + bytes(pad)
    if _sha(block) != BLOCK0_SHA:
        raise FatalError(message="constructed TEE1 block 0 hash mismatch")
    return block


def tee1_candidate(
    *,
    config: dict[str, object],
    donor_atf: bytes,
    donor_preloader: bytes,
    tee1_backup: bytes,
) -> tuple[bytes, dict[str, object]]:
    if len(tee1_backup) != TEE1_SIZE:
        raise FatalError(message="wrong TEE1 backup length")
    block11 = slot_loader(config=config)
    block4 = block4_firmware(block11=block11, donor_preloader=donor_preloader)
    tee1 = bytearray(tee1_backup)
    tee1[0x000000:0x040000] = tee1_block0(donor_atf=donor_atf)
    zero = tee1_zero_block()
    for index in (1, 2, 3):
        tee1[index * BLOCK : (index + 1) * BLOCK] = zero
    tee1[0x100000:0x140000] = block4
    tee1[0x2C0000:0x300000] = block11
    manifest = {
        "block11_sha256": _sha(block11),
        "block4_sha256": _sha(block4),
        "full_tee1_sha256": _sha(bytes(tee1)),
    }
    return bytes(tee1), manifest


def tee1_zero_block() -> bytes:
    block = bytes(BLOCK)
    if _sha(block) != ZERO_BLOCK_SHA:
        raise FatalError(message="zero block hash mismatch")
    return block
