from __future__ import annotations

import re
import struct

from firebreak.formats.mt8167.bundle import be32, fdt_properties
from firebreak.ui import FatalError

ERASE_SIZE = 0x40000
IDME_BLOCK = 0x40000
IDME_MAGIC = b"beefdeed2.1\0"
IDME_NAME = re.compile(r"[A-Za-z0-9_.-]{1,16}")
IDME_PARTITION = 0x200000
MAX_RECORDS = 256
MAX_VALUE = 65536
PERMISSION_BITS = 0o777
RECORD_HEADER = 28
RECORD_NAME = 16


def idme_block(*, data: bytes) -> dict[str, dict[str, object]]:
    if len(data) < RECORD_NAME or data[:12] != IDME_MAGIC:
        raise FatalError(message="unknown or truncated IDME container")
    (count,) = struct.unpack_from("<I", data, 12)
    if not 1 <= count <= MAX_RECORDS:
        raise FatalError(message="IDME record count outside bound")
    cursor, records = RECORD_NAME, {}
    for _ in range(count):
        if cursor + RECORD_HEADER > len(data):
            raise FatalError(message="truncated IDME record")
        name = data[cursor : cursor + RECORD_NAME].split(b"\0")[0].decode("ascii")
        length, exported, permissions = struct.unpack_from("<III", data, cursor + 16)
        within = cursor + RECORD_HEADER + length <= len(data)
        attributes = exported in {0, 1} and not permissions & ~PERMISSION_BITS
        if (
            not IDME_NAME.fullmatch(name)
            or name in records
            or length > MAX_VALUE
            or not within
            or not attributes
        ):
            raise FatalError(message="invalid IDME record name, bounds or attributes")
        start = cursor + RECORD_HEADER
        records[name] = {
            "bytes": length,
            "exported": exported,
            "offset": cursor,
            "permissions": permissions,
            "value": data[start : start + length],
        }
        cursor = (start + length + 3) & ~3
    return records


def idme_records(*, data: bytes) -> dict[str, dict[str, object]]:
    if len(data) != IDME_PARTITION:
        return idme_block(data=data)
    found = []
    for offset in range(0, len(data), IDME_BLOCK):
        block = data[offset : offset + IDME_BLOCK]
        if block[:12] == IDME_MAGIC:
            found.append(idme_block(data=block))
    if not found:
        raise FatalError(message="no IDME v2.1 container in the partition")
    if any(block != found[0] for block in found[1:]):
        raise FatalError(message="the IDME partition holds disagreeing containers")
    return found[0]


def mtd_partition(*, name: str, size: int, table: str) -> str:
    matches = re.findall(
        r'^mtd([0-9]+): ([0-9a-fA-F]+) ([0-9a-fA-F]+) "' + re.escape(name) + r'"\s*$',
        table,
        re.MULTILINE,
    )
    if (
        len(matches) != 1
        or int(matches[0][1], 16) != size
        or int(matches[0][2], 16) != ERASE_SIZE
    ):
        raise FatalError(message=f"unexpected MTD mapping or geometry: {name}")
    return "/dev/mtd/mtd" + str(int(matches[0][0]))


def serialize_fdt(*, nodes: dict[str, dict[str, bytes]], template: bytes) -> bytes:
    names, body, offsets = bytearray(), bytearray(), {}

    def emit(path: str) -> None:
        label = b"" if path == "/" else path.rsplit(maxsplit=1, sep="/")[1].encode()
        body.extend(
            struct.pack(">I", 1) + (label + b"\0").ljust((len(label) + 4) & ~3, b"\0")
        )
        for key, value in nodes[path].items():
            if key not in offsets:
                offsets[key] = len(names)
                names.extend(key.encode("latin-1") + b"\0")
            body.extend(struct.pack(">III", 3, len(value), offsets[key]))
            body.extend(value + bytes((-len(value)) % 4))
        for child in nodes:
            if child != "/" and (child.rsplit(maxsplit=1, sep="/")[0] or "/") == path:
                emit(child)
        body.extend(struct.pack(">I", 2))

    emit("/")
    body.extend(struct.pack(">I", 9))
    header = bytearray(template[: be32(data=template, offset=8)])
    struct.pack_into(">I", header, 4, len(header) + len(body) + len(names))
    struct.pack_into(">I", header, 12, len(header) + len(body))
    struct.pack_into(">II", header, 32, len(names), len(body))
    result = bytes(header + body + names)
    if fdt_properties(data=result) != nodes:
        raise FatalError(message="FDT serialization changed properties")
    return result
