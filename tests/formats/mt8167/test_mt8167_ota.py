from __future__ import annotations

import bz2
import lzma
import struct
import tempfile

import pytest

from firebreak.formats.mt8167 import ota
from firebreak.ui import FatalError


def _crau_header(manifest: bytes, sig_len: int = 0) -> bytes:
    return (
        ota.CRAU_MAGIC
        + struct.pack(">Q", ota.CRAU_VERSION)
        + struct.pack(">Q", len(manifest))
        + struct.pack(">I", sig_len)
    )


def _extent(start_block: int, num_blocks: int) -> bytes:
    return _proto_field(1, ota.WIRE_VARINT, start_block) + _proto_field(
        2, ota.WIRE_VARINT, num_blocks
    )


def _make_ota(
    block_size: int,
    partitions: list[bytes],
    blob: bytes,
) -> bytes:
    manifest = _manifest(block_size, partitions)
    crau = _crau_header(manifest) + manifest + blob
    return _zip_local_header("payload.bin", crau)


def _manifest(block_size: int, partitions: list[bytes]) -> bytes:
    out = _proto_field(ota.MANIFEST_FIELD_BLOCK_SIZE, ota.WIRE_VARINT, block_size)
    for p in partitions:
        out += _proto_field(ota.MANIFEST_FIELD_PARTITION, ota.WIRE_LENGTH, p)
    return out


def _op(
    op_type: int,
    data_offset: int,
    data_length: int,
    dst_extents: list[tuple[int, int]],
) -> bytes:
    out = _proto_field(ota.OP_FIELD_TYPE, ota.WIRE_VARINT, op_type)
    out += _proto_field(ota.OP_FIELD_DATA_OFFSET, ota.WIRE_VARINT, data_offset)
    out += _proto_field(ota.OP_FIELD_DATA_LENGTH, ota.WIRE_VARINT, data_length)
    for start, num in dst_extents:
        out += _proto_field(
            ota.OP_FIELD_DST_EXTENTS, ota.WIRE_LENGTH, _extent(start, num)
        )
    return out


def _partition(
    name: str,
    new_size: int,
    ops: list[bytes],
) -> bytes:
    out = _proto_field(ota.PART_FIELD_NAME, ota.WIRE_LENGTH, name.encode())
    new_info = _proto_field(ota.PART_FIELD_NAME, ota.WIRE_VARINT, new_size)
    out += _proto_field(ota.PART_FIELD_NEW_INFO, ota.WIRE_LENGTH, new_info)
    for op in ops:
        out += _proto_field(ota.PART_FIELD_OPS, ota.WIRE_LENGTH, op)
    return out


def _proto_field(field_no: int, wire: int, value: object) -> bytes:
    tag = _varint((field_no << 3) | wire)
    if wire == ota.WIRE_VARINT:
        return tag + _varint(int(value))
    if wire == ota.WIRE_LENGTH:
        data = value if isinstance(value, bytes) else bytes(value)
        return tag + _varint(len(data)) + data
    if wire == ota.WIRE_FIXED32:
        return tag + (value if isinstance(value, bytes) else struct.pack("<I", value))
    if wire == ota.WIRE_FIXED64:
        return tag + (value if isinstance(value, bytes) else struct.pack("<Q", value))
    raise ValueError(wire)


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _zip_local_header(name: str, data: bytes, *, method: int = 0) -> bytes:
    encoded = name.encode()
    header = struct.pack(
        "<IHHHHHIIIHH",
        0x04034B50,
        20,
        0,
        method,
        0,
        0,
        0,
        len(data),
        len(data),
        len(encoded),
        0,
    )
    return header + encoded + data


def test_bad_magic_raises() -> None:
    crau = b"BAD!" + struct.pack(">QQI", 2, 4, 0) + b"\0" * 4
    data = _zip_local_header("payload.bin", crau)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        with pytest.raises(FatalError, match="not a CrAU archive"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_bad_version_raises() -> None:
    manifest = _manifest(4096, [])
    crau = ota.CRAU_MAGIC + struct.pack(">QQI", 99, len(manifest), 0) + manifest
    data = _zip_local_header("payload.bin", crau)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        with pytest.raises(FatalError, match="unsupported CrAU version"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_extract_partition_replace() -> None:
    block_size = 16
    content = b"hello world!!!!!"
    assert len(content) == block_size
    op = _op(ota.OP_REPLACE, 0, len(content), [(0, 1)])
    part = _partition("boot", block_size, [op])
    data = _make_ota(block_size, [part], content)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        result = ota.extract_partition(name="boot", ota_path=f.name)
    assert result == content


def test_extract_partition_replace_bz() -> None:
    block_size = 16
    content = b"compressed!bz!!!"
    compressed = bz2.compress(content)
    op = _op(ota.OP_REPLACE_BZ, 0, len(compressed), [(0, 1)])
    part = _partition("boot", block_size, [op])
    data = _make_ota(block_size, [part], compressed)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        result = ota.extract_partition(name="boot", ota_path=f.name)
    assert result == content


def test_extract_partition_replace_xz() -> None:
    block_size = 16
    content = b"xz-content!!!!!!"
    compressed = lzma.compress(content)
    op = _op(ota.OP_REPLACE_XZ, 0, len(compressed), [(0, 1)])
    part = _partition("boot", block_size, [op])
    data = _make_ota(block_size, [part], compressed)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        result = ota.extract_partition(name="boot", ota_path=f.name)
    assert result == content


def test_extract_partition_zero() -> None:
    block_size = 16
    op = _op(ota.OP_ZERO, 0, 0, [(0, 2)])
    part = _partition("system", block_size * 2, [op])
    data = _make_ota(block_size, [part], b"")
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        result = ota.extract_partition(name="system", ota_path=f.name)
    assert result == bytes(block_size * 2)


def test_missing_partition_raises() -> None:
    block_size = 16
    part = _partition("system", block_size, [])
    data = _make_ota(block_size, [part], b"")
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        with pytest.raises(FatalError, match="no 'boot' partition"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_multiple_extents() -> None:
    block_size = 8
    content = b"AAAAAAAAbbbbbbbb"
    op = _op(ota.OP_REPLACE, 0, len(content), [(0, 1), (2, 1)])
    part = _partition("boot", block_size * 3, [op])
    data = _make_ota(block_size, [part], content)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        result = ota.extract_partition(name="boot", ota_path=f.name)
    assert result[:8] == b"AAAAAAAA"
    assert result[8:16] == bytes(8)
    assert result[16:24] == b"bbbbbbbb"


def test_not_zip_raises() -> None:
    with tempfile.NamedTemporaryFile(suffix=".bin") as f:
        f.write(b"\0" * 64)
        f.flush()
        with pytest.raises(FatalError, match="ZIP header"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_unsupported_op_type_raises() -> None:
    block_size = 16
    op = _op(99, 0, 0, [(0, 1)])
    part = _partition("boot", block_size, [op])
    data = _make_ota(block_size, [part], b"")
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        with pytest.raises(FatalError, match="unsupported CrAU operation type"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_unsupported_wire_type_raises() -> None:
    bad_field = _varint((1 << 3) | 3)
    manifest = _manifest(16, [])
    crau = _crau_header(manifest) + manifest
    patched = _zip_local_header("payload.bin", crau[:24] + bad_field + crau[24:])
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(patched)
        f.flush()
        with pytest.raises(FatalError, match="unsupported protobuf wire type"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_varint_overflow_raises() -> None:
    bad_manifest = bytes([0x80] * 20)
    crau = _crau_header(bad_manifest) + bad_manifest
    data = _zip_local_header("payload.bin", crau)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        with pytest.raises(FatalError, match="invalid varint"):
            ota.extract_partition(name="boot", ota_path=f.name)


def test_wrong_first_entry_raises() -> None:
    data = _zip_local_header("other.bin", b"\0" * 32)
    with tempfile.NamedTemporaryFile(suffix=".zip") as f:
        f.write(data)
        f.flush()
        with pytest.raises(FatalError, match=r"not uncompressed payload\.bin"):
            ota.extract_partition(name="boot", ota_path=f.name)
