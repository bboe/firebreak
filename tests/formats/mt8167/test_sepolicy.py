from __future__ import annotations

import struct

import pytest

from firebreak.formats.mt8167 import sepolicy
from firebreak.ui import FatalError

MAGIC = sepolicy.SELINUX_MAGIC
VERSION = 30


class _PolicyParts:
    __slots__ = (
        "avtab",
        "bools",
        "cats",
        "classes",
        "commons",
        "conditionals",
        "genfscon",
        "levels",
        "ocontexts",
        "permissive",
        "roles",
        "transitions",
        "types",
        "users",
    )

    def __init__(self) -> None:
        self.commons = _empty_table()
        self.classes = _process_class_table()
        self.roles = _empty_table()
        self.types = _types_table()
        self.users = _users_table_mls()
        self.bools = _empty_table()
        self.levels = _empty_table()
        self.cats = _empty_table()
        self.permissive: bytes = _ebitmap_with(3)
        self.avtab: bytes = _u32(0)
        self.conditionals: bytes = _u32(0)
        self.transitions: bytes = _u32(0) + _u32(0) + _u32(0)
        self.ocontexts: bytes = _ocon_tables_empty()
        self.genfscon: bytes = _genfscon_rootfs_only()


def _assemble_policy(parts: _PolicyParts) -> bytes:
    out = _u32(MAGIC) + _str_field("SE Linux")
    out += _u32(VERSION) + _u32(sepolicy.POLICYDB_CONFIG_MLS)
    out += _u32(8) + _u32(7) + _empty_ebitmap()
    out += parts.permissive + parts.commons + parts.classes
    out += parts.roles + parts.types + parts.users
    out += parts.bools + parts.levels + parts.cats
    out += parts.avtab + parts.conditionals + parts.transitions
    out += parts.ocontexts + parts.genfscon
    return out


def _bools_table_with_entry() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("audit")
    out += _u32(0) + _u32(1) + klen + kbytes
    return out


def _cats_table_with_entry() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("c0")
    out += klen + _u32(1) + _u32(0) + kbytes
    return out


def _commons_table_with_entry() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("file")
    perm_klen, perm_kbytes = _raw_str("read")
    out += klen + _u32(1) + _u32(1) + _u32(1) + kbytes
    out += perm_klen + _u32(1) + perm_kbytes
    return out


def _conditionals_with_entry() -> bytes:
    out = _u32(1)
    out += _u32(1)
    out += _u32(1) + _u32(0) + _u32(0)
    out += _u32(1)
    out += _u16(1) + _u16(3) + _u16(2) + _u16(sepolicy.AVTAB_ALLOWED)
    out += _u32(0)
    out += _u32(0)
    return out


def _ebitmap_with(*bits: int) -> bytes:
    if not bits:
        return _empty_ebitmap()
    combined = 0
    for b in bits:
        combined |= 1 << b
    max_bit = max(bits)
    startbit = (max_bit // 64) * 64
    highbit = startbit + 64
    return _u32(64) + _u32(highbit) + _u32(1) + _u32(startbit) + _u64(combined)


def _empty_ebitmap() -> bytes:
    return _u32(64) + _u32(0) + _u32(0)


def _empty_table() -> bytes:
    return _u32(0) + _u32(0)


def _genfscon_after_ramfs() -> bytes:
    out = _u32(1)
    out += _str_field("afs")
    out += _u32(1)
    out += _str_field("/") + _u32(0) + _mls_context(1, 1, 5)
    return out


def _genfscon_no_rootfs() -> bytes:
    out = _u32(1)
    out += _str_field("tmpfs")
    out += _u32(1)
    out += _str_field("/") + _u32(0) + _mls_context(1, 1, 5)
    return out


def _genfscon_rootfs_only() -> bytes:
    out = _u32(1)
    out += _str_field("rootfs")
    out += _u32(1)
    out += _str_field("/") + _u32(0) + _mls_context(1, 1, 5)
    return out


def _genfscon_with_ramfs() -> bytes:
    out = _u32(2)
    out += _str_field("ramfs")
    out += _u32(1)
    out += _str_field("/") + _u32(0) + _mls_context(1, 1, 5)
    out += _str_field("rootfs")
    out += _u32(1)
    out += _str_field("/") + _u32(0) + _mls_context(1, 1, 5)
    return out


def _levels_table_with_entry() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("s0")
    out += klen + _u32(1) + kbytes
    out += _u32(1) + _empty_ebitmap()
    return out


def _mls_context(user: int, role: int, typ: int) -> bytes:
    return _u32(user) + _u32(role) + _u32(typ) + _u32(1) + _u32(1) + _empty_ebitmap()


def _mls_range_two_items() -> bytes:
    return _u32(2) + _u32(1) + _u32(1) + _empty_ebitmap() + _empty_ebitmap()


def _ocon_tables_empty(count: int = 7) -> bytes:
    return _u32(0) * count


def _ocon_tables_populated() -> bytes:
    out = b""
    out += _u32(1) + _u32(1) + _mls_context(1, 1, 1)
    fs_name = b"ext4"
    out += _u32(1) + _u32(len(fs_name)) + fs_name
    out += _mls_context(1, 1, 1) + _mls_context(1, 1, 1)
    out += _u32(1) + _u32(0) + _u32(0) + _u32(0) + _mls_context(1, 1, 1)
    nif_name = b"eth0"
    out += _u32(1) + _u32(len(nif_name)) + nif_name
    out += _mls_context(1, 1, 1) + _mls_context(1, 1, 1)
    out += _u32(1) + _u32(0) + _u32(0) + _mls_context(1, 1, 1)
    fsuse_name = b"devpts"
    out += _u32(1) + _u32(0) + _u32(len(fsuse_name)) + fsuse_name
    out += _mls_context(1, 1, 1)
    out += _u32(1) + b"\x00" * 32 + _mls_context(1, 1, 1)
    return out


def _process_class_table() -> bytes:
    out = _u32(2) + _u32(1)
    name = b"process"
    out += _u32(len(name)) + _u32(0) + _u32(2)
    out += _u32(1) + _u32(1) + _u32(0)
    out += name
    perm_name = b"transition"
    out += _u32(len(perm_name)) + _u32(1) + perm_name
    out += _u32(0)
    out += _u32(0) + _u32(0) + _u32(0)
    out += _u32(0)
    return out


def _process_class_with_constraint() -> bytes:
    out = _u32(2) + _u32(1)
    name = b"process"
    out += _u32(len(name)) + _u32(0) + _u32(2)
    out += _u32(1) + _u32(1) + _u32(1)
    out += name
    perm_name = b"transition"
    out += _u32(len(perm_name)) + _u32(1) + perm_name
    out += _u32(0)
    out += _u32(1)
    out += _u32(1) + _u32(0) + _u32(0)
    out += _u32(0)
    out += _u32(0) + _u32(0) + _u32(0)
    out += _u32(0)
    return out


def _process_class_with_names_constraint() -> bytes:
    out = _u32(2) + _u32(1)
    name = b"process"
    out += _u32(len(name)) + _u32(0) + _u32(2)
    out += _u32(1) + _u32(1) + _u32(1)
    out += name
    perm_name = b"transition"
    out += _u32(len(perm_name)) + _u32(1) + perm_name
    out += _u32(0)
    out += _u32(1)
    out += _u32(sepolicy.CEXPR_NAMES) + _u32(0) + _u32(0)
    out += _empty_ebitmap()
    out += _empty_ebitmap()
    out += _empty_ebitmap()
    out += _u32(0)
    out += _u32(0)
    out += _u32(0) + _u32(0) + _u32(0)
    out += _u32(0)
    return out


def _raw_str(text: str) -> tuple[bytes, bytes]:
    encoded = text.encode("ascii")
    return _u32(len(encoded)), encoded


def _roles_table_with_entry() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("r")
    out += klen + _u32(1) + _u32(0) + kbytes
    out += _empty_ebitmap() + _empty_ebitmap()
    return out


def _str_field(text: str) -> bytes:
    encoded = text.encode("ascii")
    return _u32(len(encoded)) + encoded


def _transitions_with_entries() -> bytes:
    out = _u32(1) + _u32(1) + _u32(1) + _u32(1) + _u32(1)
    out += _u32(1) + _u32(1) + _u32(1)
    fname = b"test"
    out += _u32(1) + _u32(len(fname)) + fname
    out += _u32(1) + _u32(1) + _u32(1) + _u32(1)
    return out


def _types_table(
    entries: tuple[tuple[str, int], ...] = (
        ("init", 1),
        ("su", 3),
        ("rootfs", 5),
    ),
) -> bytes:
    out = _u32(max(v for _, v in entries)) + _u32(len(entries))
    for name, val in entries:
        encoded = name.encode("ascii")
        out += _u32(len(encoded)) + _u32(val) + _u32(0) + _u32(0) + encoded
    return out


def _u16(val: int) -> bytes:
    return struct.pack("<H", val)


def _u32(val: int) -> bytes:
    return struct.pack("<I", val)


def _u64(val: int) -> bytes:
    return struct.pack("<Q", val)


def _users_table_mls() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("u")
    out += klen + _u32(1) + _u32(0) + kbytes
    out += _empty_ebitmap()
    out += _u32(1) + _u32(1) + _empty_ebitmap()
    out += _u32(1) + _empty_ebitmap()
    return out


def _users_table_mls_range2() -> bytes:
    out = _u32(1) + _u32(1)
    klen, kbytes = _raw_str("u")
    out += klen + _u32(1) + _u32(0) + kbytes
    out += _empty_ebitmap()
    out += _mls_range_two_items()
    out += _u32(1) + _empty_ebitmap()
    return out


def build_policy(**overrides: object) -> bytes:
    parts = _PolicyParts()
    for key, val in overrides.items():
        setattr(parts, key, val)
    return _assemble_policy(parts)


def test_avtab_xperms_entry_skipped() -> None:
    entry = _u16(1) + _u16(3) + _u16(2) + _u16(sepolicy.AVTAB_XPERMS) + b"\x00" * 34
    avtab = _u32(1) + entry
    raw = build_policy(avtab=avtab)
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    assert b"ramfs" in result


def test_bad_ebitmap_mapsize_raises() -> None:
    raw = build_policy()
    patched = bytearray(raw)
    polcap_off = 4 + 4 + 8 + 4 + 4 + 4 + 4
    struct.pack_into("<I", patched, polcap_off, 32)
    with pytest.raises(FatalError, match="unsupported ebitmap mapsize"):
        sepolicy.patch_sepolicy(bytes(patched))


def test_bad_policy_string_raises() -> None:
    raw = _u32(MAGIC) + _str_field("NotLinux") + b"\x00" * 200
    with pytest.raises(FatalError, match="unexpected sepolicy string"):
        sepolicy.patch_sepolicy(raw)


def test_bad_symtab_count_raises() -> None:
    raw = build_policy()
    patched = bytearray(raw)
    off = 4 + 4 + 8 + 4 + 4
    struct.pack_into("<I", patched, off, 99)
    with pytest.raises(FatalError, match="unexpected table counts"):
        sepolicy.patch_sepolicy(bytes(patched))


def test_class_with_constraint() -> None:
    raw = build_policy(classes=_process_class_with_constraint())
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=True)
    assert b"ramfs" in result


def test_class_with_names_constraint() -> None:
    raw = build_policy(classes=_process_class_with_names_constraint())
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=True)
    assert b"ramfs" in result


def test_conditionals_with_entries() -> None:
    raw = build_policy(conditionals=_conditionals_with_entry())
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    assert b"ramfs" in result


def test_ebitmap_invalid_startbit_raises() -> None:
    bad_ebitmap = _u32(64) + _u32(64) + _u32(1) + _u32(64) + _u64(1)
    r = sepolicy._Reader(bad_ebitmap)  # ruff: ignore[private-member-access]
    with pytest.raises(FatalError, match="invalid ebitmap startbit"):
        r.read_ebitmap()


def test_existing_ramfs_genfscon_raises() -> None:
    raw = build_policy(genfscon=_genfscon_with_ramfs())
    with pytest.raises(FatalError, match="already defines genfscon ramfs"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=False)


def test_genfscon_insert_at_end_when_all_before() -> None:
    raw = build_policy(genfscon=_genfscon_after_ramfs())
    with pytest.raises(FatalError, match="missing genfscon rootfs"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=False)


def test_genfscon_insert_sorted_before_rootfs() -> None:
    raw = build_policy()
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    genfs_region = result[result.rindex(b"ramfs") :]
    ramfs_pos = genfs_region.index(b"ramfs")
    rootfs_pos = genfs_region.index(b"rootfs")
    assert ramfs_pos < rootfs_pos


def test_invalid_magic_raises() -> None:
    raw = _u32(0xDEADBEEF) + b"\x00" * 200
    with pytest.raises(FatalError, match="invalid sepolicy magic"):
        sepolicy.patch_sepolicy(raw)


def test_missing_init_type_raises() -> None:
    raw = build_policy(types=_types_table(entries=(("su", 3), ("rootfs", 5))))
    with pytest.raises(FatalError, match="missing init/su/process"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=True)


def test_missing_process_class_raises() -> None:
    raw = build_policy(classes=_empty_table())
    with pytest.raises(FatalError, match="missing init/su/process"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=True)


def test_missing_rootfs_genfscon_raises() -> None:
    raw = build_policy(genfscon=_genfscon_no_rootfs())
    with pytest.raises(FatalError, match="missing genfscon rootfs"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=False)


def test_missing_su_type_raises() -> None:
    raw = build_policy(types=_types_table(entries=(("init", 1), ("rootfs", 5))))
    with pytest.raises(FatalError, match="missing init/su/process"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=True)


def test_mls_range_invalid_items_raises() -> None:
    bad_range = _u32(3)
    r = sepolicy._Reader(bad_range)  # ruff: ignore[private-member-access]
    with pytest.raises(FatalError, match="invalid MLS range item count"):
        r.skip_mls_range()


def test_patch_adds_genfscon_ramfs() -> None:
    raw = build_policy()
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=True)
    assert b"ramfs" in result
    assert len(result) > len(raw)


def test_patch_adds_new_avtab_entry() -> None:
    raw = build_policy()
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=True)
    assert len(result) > len(raw)


def test_patch_merges_existing_avtab_entry() -> None:
    avtab = (
        _u32(1) + _u16(1) + _u16(3) + _u16(2) + _u16(sepolicy.AVTAB_ALLOWED) + _u32(0)
    )
    raw = build_policy(avtab=avtab)
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=True)
    assert b"ramfs" in result


def test_patch_without_su_transition() -> None:
    raw = build_policy()
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    assert b"ramfs" in result


def test_populated_ocontexts() -> None:
    raw = build_policy(ocontexts=_ocon_tables_populated())
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    assert b"ramfs" in result


def test_reader_eof_raises() -> None:
    with pytest.raises(FatalError, match="unexpected EOF"):
        sepolicy._Reader(b"\x00").read(10)  # ruff: ignore[private-member-access]


def test_rich_tables_parse_correctly() -> None:
    raw = build_policy(
        bools=_bools_table_with_entry(),
        cats=_cats_table_with_entry(),
        commons=_commons_table_with_entry(),
        levels=_levels_table_with_entry(),
        roles=_roles_table_with_entry(),
    )
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=True)
    assert b"ramfs" in result


def test_su_not_permissive_raises() -> None:
    raw = build_policy(permissive=_empty_ebitmap())
    with pytest.raises(FatalError, match="su domain is not permissive"):
        sepolicy.patch_sepolicy(raw, allow_su_transition=True)


def test_transitions_with_entries() -> None:
    raw = build_policy(transitions=_transitions_with_entries())
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    assert b"ramfs" in result


def test_unsupported_version_raises() -> None:
    raw = build_policy()
    patched = bytearray(raw)
    off = 4 + 4 + 8
    struct.pack_into("<I", patched, off, 99)
    with pytest.raises(FatalError, match="unsupported sepolicy version"):
        sepolicy.patch_sepolicy(bytes(patched))


def test_users_with_mls_range_two_items() -> None:
    raw = build_policy(users=_users_table_mls_range2())
    result = sepolicy.patch_sepolicy(raw, allow_su_transition=False)
    assert b"ramfs" in result
