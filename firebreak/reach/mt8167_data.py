from __future__ import annotations

import struct
import subprocess
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from firebreak.formats.mt8167.bundle import LK_PRELOADER_PROPERTY, fdt_properties
from firebreak.formats.mt8167.firmware import idme_records, mtd_partition
from firebreak.reach.host import adb_shell, command, run
from firebreak.ui import FatalError

if TYPE_CHECKING:
    import pathlib

ALLOWED = frozenset({b"amzn,crumpet-pvt", b"amzn,crumpet-mp-prq"})
ARTIFACTS = ("lk-capture.bin", "idme.bin", "devinfo.bin", "stock-lk.dtb")
BOOT0_NAME = "brhgptpl_0"
BOOT0_SIZE = 0x40000
CAPTURE_MAGIC = b"EMLKv3\0\0"
DEVINFO_MARKER = 100
DEVINFO_SIZE = 404
DEVINFO_WORDS = 101
FDT_CAP = 0xF000
IDME_PARTITION = 0x200000
MIN_FDT = 40
PREFIX = 8 + DEVINFO_SIZE + 4
CAPTURE_SIZE = PREFIX + FDT_CAP
PROPERTY = "echomuse,lk-device-data"
RECOVERY_DEVICES = frozenset({"crumpet", "doebrite"})
ROLLBACK_WORDS = (54, 55)
SELECTORS = {
    b"0180000100020018": b"amzn,crumpet-hvt",
    b"0180000200020018": b"amzn,crumpet-evt",
    b"0180000210020018": b"amzn,crumpet-evt1",
    b"0180001300020018": b"amzn,crumpet-dvt",
    b"0180001400020018": b"amzn,crumpet-pvt",
    b"0180001500020021": b"amzn,crumpet-mp-prq",
    b"ffffff0000000000": b"amzn,crumpet",
}
SERIAL_LENGTH = 16


@dataclass(frozen=True)
class DeviceData:
    board_compatible: bytes
    devinfo: bytes
    idme: bytes
    meid: bytes | None
    reference_fdt: bytes
    serial: str
    preloader_atags: bytes | None = None


def collect(*, work: pathlib.Path) -> DeviceData:
    recovery_gate()
    nodes = fdt_properties(data=read_binary(source="/sys/firmware/fdt"))
    if b"amzn,crumpet-pvt\0" not in nodes["/"].get("compatible", b""):
        raise FatalError(message="the recovery board tree is not a crumpet PVT")
    node = mtd_partition(name="idme_nand", size=IDME_PARTITION, table=mtd_table())
    idme = read_idme(node=node)
    data = validate(capture=nodes["/chosen"][PROPERTY], idme=idme)
    if nodes["/chosen"].get("atag,devinfo") != data.devinfo:
        raise FatalError(message="recovery devinfo export disagrees with the capture")
    atags = nodes["/chosen"].get(LK_PRELOADER_PROPERTY)
    if atags is not None:
        data = replace(data, preloader_atags=atags)
    work.mkdir(exist_ok=True, parents=True)
    payloads = (nodes["/chosen"][PROPERTY], idme, data.devinfo, data.reference_fdt)
    for name, payload in zip(ARTIFACTS, payloads, strict=True):
        (work / name).write_bytes(payload)
    return data


def cross_check(
    *, fdt: dict[str, dict[str, bytes]], records: dict[str, dict[str, object]]
) -> tuple[int, bool]:
    matched, board_id_matched = 0, False
    for path, props in fdt.items():
        if not path.startswith("/idme/") or "value" not in props:
            continue
        name = path.split(sep="/")[2]
        record = records.get(name)
        if record is None:
            raise FatalError(message="stock-LK IDME names a record the MTD lacks")
        permission = struct.pack(">I", record["permissions"])
        if props["value"].rstrip(b"\0") != record["value"].rstrip(b"\0") or (
            props["permission"] != permission
        ):
            raise FatalError(message="stock-LK and MTD IDME disagree")
        board_id_matched = board_id_matched or name == "board_id"
        matched += 1
    return matched, board_id_matched


def getprop(*, name: str) -> str:
    return adb_shell(command=f"getprop {name}", timeout=30)


def mtd_table() -> str:
    return adb_shell(command="cat /proc/mtd", timeout=30)


def parse_capture(*, data: bytes) -> tuple[bytes, bytes]:
    if len(data) != CAPTURE_SIZE or data[:8] != CAPTURE_MAGIC:
        raise FatalError(message="missing the original-LK device capture")
    devinfo = data[8 : 8 + DEVINFO_SIZE]
    (size,) = struct.unpack_from("<I", data, 8 + DEVINFO_SIZE)
    if not MIN_FDT <= size <= FDT_CAP or struct.unpack_from("<I", devinfo)[0] != (
        DEVINFO_MARKER
    ):
        raise FatalError(message="invalid devinfo or FDT capture")
    fdt = data[PREFIX : PREFIX + size]
    if fdt_properties(data=fdt).get("/chosen", {}).get("atag,devinfo") != devinfo:
        raise FatalError(message="the LK FDT devinfo differs from the reader")
    return devinfo, fdt


def read_binary(*, source: str) -> bytes:
    return command(
        arguments=["adb", "exec-out", "cat", source],
        standard_error=subprocess.DEVNULL,
        standard_input=subprocess.DEVNULL,
        standard_output=subprocess.PIPE,
        timeout=120,
    ).stdout


def read_idme(*, node: str) -> bytes:
    idme = read_binary(source=node)
    if idme != read_binary(source=node):
        raise FatalError(message="the IDME partition read back differently")
    return idme


def read_nand(*, node: str, size: int) -> bytes:
    data = command(
        arguments=["adb", "exec-out", "nanddump", "-l", str(size), "-f", "-", node],
        standard_error=subprocess.DEVNULL,
        standard_input=subprocess.DEVNULL,
        standard_output=subprocess.PIPE,
        timeout=120,
    ).stdout
    if len(data) < size:
        raise FatalError(
            message=f"NAND read returned {len(data)} bytes, expected at least {size}"
        )
    return data[:size]


def recovery_gate() -> None:
    state = run(arguments=["adb", "get-state"], timeout=30).stdout.strip()
    if (
        state != "recovery"
        or getprop(name="ro.product.device") not in RECOVERY_DEVICES
        or not getprop(name="ro.echo.recovery")
    ):
        raise FatalError(message="expected the qualified Echo MT8167 RAM recovery")


def validate(*, capture: bytes, idme: bytes) -> DeviceData:
    devinfo, fdt = parse_capture(data=capture)
    if len(idme) != IDME_PARTITION:
        raise FatalError(message="unexpected IDME partition length")
    records = idme_records(data=idme)
    serial = records["serial"]["value"].rstrip(b"\0").decode("ascii")
    if len(serial) != SERIAL_LENGTH or not serial.isalnum():
        raise FatalError(message="invalid factory serial")
    board_id = records.get("board_id")
    if board_id is None or not board_id["exported"]:
        raise FatalError(message="missing exported factory board_id")
    selector = SELECTORS.get(board_id["value"])
    if selector not in ALLOWED:
        raise FatalError(message="unsupported factory board selector")
    words = struct.unpack(f"<{DEVINFO_WORDS}I", devinfo)
    if tuple(words[index] for index in ROLLBACK_WORDS) != (1, 0):
        raise FatalError(message="unsupported rollback profile; no writes allowed")
    matched, board_id_matched = cross_check(
        fdt=fdt_properties(data=fdt), records=records
    )
    exported = sum(bool(record["exported"]) for record in records.values())
    if not board_id_matched or matched != exported:
        raise FatalError(message="incomplete original LK IDME export")
    return DeviceData(
        board_compatible=selector,
        devinfo=devinfo,
        idme=idme,
        meid=None,
        reference_fdt=fdt,
        serial=serial,
    )
