from __future__ import annotations

import bz2
import lzma
import pathlib
import struct
from typing import TYPE_CHECKING

from firebreak.ui import FatalError

if TYPE_CHECKING:
    from collections.abc import Callable

CRAU_MAGIC = b"CrAU"
CRAU_VERSION = 2
MANIFEST_FIELD_BLOCK_SIZE = 3
MANIFEST_FIELD_PARTITION = 13
MAX_MANIFEST = 16 * 1024 * 1024
OP_FIELD_DATA_LENGTH = 3
OP_FIELD_DATA_OFFSET = 2
OP_FIELD_DST_EXTENTS = 6
OP_FIELD_TYPE = 1
OP_REPLACE = 0
OP_REPLACE_BZ = 1
OP_REPLACE_XZ = 8
OP_ZERO = 6
PART_FIELD_NAME = 1
PART_FIELD_NEW_INFO = 7
PART_FIELD_OPS = 8
WIRE_FIXED32 = 5
WIRE_FIXED64 = 1
WIRE_LENGTH = 2
WIRE_VARINT = 0


def _apply_operation(
    read_range: Callable[[int, int], bytes],
    block_size: int,
    blob_base: int,
    out: bytearray,
    op_bytes: bytes,
) -> None:
    op_fields = _parse_proto(op_bytes)
    op_type = next(
        (int(v) for f, _w, v in op_fields if f == OP_FIELD_TYPE),
        0,
    )
    data_offset = next(
        (int(v) for f, _w, v in op_fields if f == OP_FIELD_DATA_OFFSET),
        0,
    )
    data_length = next(
        (int(v) for f, _w, v in op_fields if f == OP_FIELD_DATA_LENGTH),
        0,
    )
    dst_extents = _dst_extents(op_fields)
    if not dst_extents:
        return
    raw = read_range(blob_base + data_offset, data_length) if data_length else b""
    if len(raw) != data_length:
        raise FatalError(message="truncated CrAU operation payload")
    decoded = _decode_operation(op_type, raw, block_size, dst_extents)
    _scatter(out, decoded, dst_extents, block_size)


def _collect_partition(
    partitions: dict[str, tuple[int, list[bytes]]],
    val: object,
) -> None:
    pfields = _parse_proto(val)
    name = next(
        (v.decode("utf-8") for f, _w, v in pfields if f == PART_FIELD_NAME),
        None,
    )
    if not name:
        return
    ops = [v for f, _w, v in pfields if f == PART_FIELD_OPS]
    size = 0
    for f, _w, v in pfields:
        if f == PART_FIELD_NEW_INFO:
            for nf, _nw, nv in _parse_proto(v):
                if nf == PART_FIELD_NAME:
                    size = int(nv)
    partitions[name] = (size, ops)


def _decode_operation(
    op_type: int,
    raw: bytes,
    block_size: int,
    dst_extents: list[tuple[int, int]],
) -> bytes:
    if op_type == OP_REPLACE:
        return raw
    if op_type == OP_REPLACE_BZ:
        return bz2.decompress(raw)
    if op_type == OP_ZERO:
        return bytes(sum(nb for _, nb in dst_extents) * block_size)
    if op_type == OP_REPLACE_XZ:
        return lzma.decompress(raw)
    raise FatalError(message=f"unsupported CrAU operation type {op_type}")


def _dst_extents(
    op_fields: list[tuple[int, int, object]],
) -> list[tuple[int, int]]:
    extents: list[tuple[int, int]] = []
    for f, _w, v in op_fields:
        if f == OP_FIELD_DST_EXTENTS:
            ef = {efno: int(ev) for efno, _ew, ev in _parse_proto(v)}
            extents.append((ef.get(1, 0), ef.get(2, 0)))
    return extents


def _extract_partition(
    read_range: Callable[[int, int], bytes],
    block_size: int,
    blob_base: int,
    part_info: tuple[int, list[bytes]],
) -> bytes:
    new_size, ops = part_info
    out = bytearray(new_size)
    for op_bytes in ops:
        _apply_operation(read_range, block_size, blob_base, out, op_bytes)
    return bytes(out)


def _find_payload_offset(read_range: Callable[[int, int], bytes]) -> int:
    head = read_range(0, 64)
    zip_header_size = 30
    if len(head) < zip_header_size or head[:4] != b"PK\x03\x04":
        raise FatalError(
            message="OTA archive does not start with a ZIP header",
        )
    fn_len, ex_len = struct.unpack_from("<HH", head, 26)
    if len(head) < zip_header_size + fn_len + ex_len:
        head = read_range(0, zip_header_size + fn_len + ex_len)
    name = head[zip_header_size : zip_header_size + fn_len].decode(
        "utf-8",
        errors="replace",
    )
    method = struct.unpack_from("<H", head, 8)[0]
    if name != "payload.bin" or method != 0:
        raise FatalError(
            message="first ZIP entry is not uncompressed payload.bin",
        )
    return zip_header_size + fn_len + ex_len


def _parse_manifest(
    read_range: Callable[[int, int], bytes],
    payload_offset: int,
) -> tuple[int, int, dict[str, tuple[int, list[bytes]]]]:
    header_size = 24
    header = read_range(payload_offset, header_size)
    if len(header) != header_size or header[:4] != CRAU_MAGIC:
        raise FatalError(message="OTA payload is not a CrAU archive")
    version, manifest_len, sig_len = struct.unpack_from(
        ">QQI",
        header,
        4,
    )
    if version != CRAU_VERSION or not (0 < manifest_len <= MAX_MANIFEST):
        raise FatalError(
            message=f"unsupported CrAU version {version}",
        )
    manifest = read_range(payload_offset + header_size, manifest_len)
    if len(manifest) != manifest_len:
        raise FatalError(message="truncated CrAU manifest")
    blob_base = payload_offset + header_size + manifest_len + sig_len
    block_size = 4096
    partitions: dict[str, tuple[int, list[bytes]]] = {}
    for field_no, _wire, val in _parse_proto(manifest):
        if field_no == MANIFEST_FIELD_BLOCK_SIZE:
            block_size = int(val)
        elif field_no == MANIFEST_FIELD_PARTITION:
            _collect_partition(partitions, val)
    return block_size, blob_base, partitions


def _parse_proto(buf: bytes) -> list[tuple[int, int, object]]:
    fields: list[tuple[int, int, object]] = []
    index = 0
    end = len(buf)
    while index < end:
        tag, index = _read_varint(buf, index)
        field_no, wire = tag >> 3, tag & 7
        if wire == WIRE_VARINT:
            val, index = _read_varint(buf, index)
        elif wire == WIRE_FIXED64:
            val = buf[index : index + 8]
            index += 8
        elif wire == WIRE_LENGTH:
            length, index = _read_varint(buf, index)
            val = buf[index : index + length]
            index += length
        elif wire == WIRE_FIXED32:
            val = buf[index : index + 4]
            index += 4
        else:
            raise FatalError(message=f"unsupported protobuf wire type {wire}")
        fields.append((field_no, wire, val))
    return fields


def _read_varint(buf: bytes, index: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = buf[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, index
        shift += 7
        varint_max_shift = 63
        if shift > varint_max_shift:
            raise FatalError(message="invalid varint in OTA payload")


def _scatter(
    out: bytearray,
    decoded: bytes,
    dst_extents: list[tuple[int, int]],
    block_size: int,
) -> None:
    target_size = len(out)
    cursor = 0
    for start_block, num_blocks in dst_extents:
        byte_start = start_block * block_size
        byte_len = num_blocks * block_size
        chunk = decoded[cursor : cursor + byte_len]
        cursor += byte_len
        if byte_start < target_size:
            copy_end = min(target_size, byte_start + len(chunk))
            out[byte_start:copy_end] = chunk[: copy_end - byte_start]


def extract_partition(
    *,
    name: str,
    ota_path: str,
) -> bytes:
    with pathlib.Path(ota_path).open("rb") as fh:

        def read_range(start: int, length: int) -> bytes:
            fh.seek(start)
            return fh.read(length)

        offset = _find_payload_offset(read_range)
        block_size, blob_base, partitions = _parse_manifest(
            read_range,
            offset,
        )
        if name not in partitions:
            raise FatalError(
                message=f"OTA payload has no {name!r} partition",
            )
        return _extract_partition(
            read_range,
            block_size,
            blob_base,
            partitions[name],
        )
