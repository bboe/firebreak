from __future__ import annotations

import struct
from typing import NamedTuple

from firebreak.ui import FatalError

AVTAB_ALLOWED = 0x0001
AVTAB_XPERMS = 0x0700
CEXPR_NAMES = 5
MAX_VERSION = 33
MIN_OCON_TABLES = 7
MIN_VERSION = 26
OCON_FS = 1
OCON_FSUSE = 5
OCON_ISID = 0
OCON_NETIF = 3
OCON_NODE = 4
OCON_NODE6 = 6
OCON_PORT = 2
POLICYDB_CONFIG_MLS = 0x01
SELINUX_MAGIC = 0xF97CFF8C
SYMTAB_COUNT = 8


class _AvtabScan(NamedTuple):
    count_off: int
    end_off: int
    hit_off: int | None
    count: int


class _GenfsconScan(NamedTuple):
    count_off: int
    insert_off: int
    root_context: bytes
    count: int


class _Header(NamedTuple):
    version: int
    mls: bool
    ocon_count: int


class _Reader:
    __slots__ = ("data", "pos")

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def read(self, n: int) -> bytes:
        end = self.pos + n
        if end > len(self.data):
            raise FatalError(message="unexpected EOF in sepolicy")
        out = self.data[self.pos : end]
        self.pos = end
        return out

    def read_context_bytes(self, *, mls: bool) -> bytes:
        start = self.pos
        self.u32()
        self.u32()
        self.u32()
        if mls:
            self.skip_mls_range()
        return self.data[start : self.pos]

    def read_ebitmap(self) -> set[int]:
        mapsize = self.u32()
        highbit = self.u32()
        count = self.u32()
        if mapsize != 64:  # ruff: ignore[magic-value-comparison]
            raise FatalError(
                message=f"unsupported ebitmap mapsize {mapsize}",
            )
        bits: set[int] = set()
        for _ in range(count):
            startbit = self.u32()
            word = self.u64()
            if startbit >= highbit:
                raise FatalError(message="invalid ebitmap startbit")
            for bit in range(64):
                if word & (1 << bit):
                    bits.add(startbit + bit)
        return bits

    def read_str(self, n: int) -> str:
        return self.read(n).decode("ascii")

    def skip_avtab_entry(self, *, version: int) -> tuple[int, int, int, int, int]:
        src = self.u16()
        tgt = self.u16()
        cls = self.u16()
        spec = self.u16()
        data_offset = self.pos
        if version >= 30 and (spec & AVTAB_XPERMS):  # ruff: ignore[magic-value-comparison]
            self.read(34)
        else:
            self.u32()
        return src, tgt, cls, spec, data_offset

    def skip_constraint_exprs(self, *, version: int) -> None:
        nexpr = self.u32()
        for _ in range(nexpr):
            expr_type = self.u32()
            self.u32()
            self.u32()
            if expr_type == CEXPR_NAMES:
                self.read_ebitmap()
                if version >= 25:  # ruff: ignore[magic-value-comparison]
                    self.read_ebitmap()
                    self.read_ebitmap()
                    self.u32()

    def skip_mls_range(self) -> None:
        items = self.u32()
        if items not in {1, 2}:
            raise FatalError(
                message=f"invalid MLS range item count {items}",
            )
        self.u32()
        if items > 1:
            self.u32()
        self.read_ebitmap()
        if items > 1:
            self.read_ebitmap()

    def u16(self) -> int:
        (val,) = struct.unpack_from("<H", self.data, self.pos)
        self.pos += 2
        return val

    def u32(self) -> int:
        (val,) = struct.unpack_from("<I", self.data, self.pos)
        self.pos += 4
        return val

    def u64(self) -> int:
        (val,) = struct.unpack_from("<Q", self.data, self.pos)
        self.pos += 8
        return val

    def u8(self) -> int:
        val = self.data[self.pos]
        self.pos += 1
        return val


class _Symbols(NamedTuple):
    types: dict[str, int]
    permissive: set[int]
    process_val: int | None
    process_perms: dict[str, int]


class _Transition(NamedTuple):
    init_val: int
    su_val: int
    process_val: int
    trans_bit: int


def _apply_patches(
    raw: bytes,
    *,
    avtab: _AvtabScan,
    genfs: _GenfsconScan,
    transition: _Transition | None,
) -> bytes:
    out = bytearray(raw)
    ramfs_record = (
        struct.pack("<I", 5)
        + b"ramfs"
        + struct.pack("<I", 1)
        + struct.pack("<I", 1)
        + b"/"
        + struct.pack("<I", 0)
        + genfs.root_context
    )
    out[genfs.insert_off : genfs.insert_off] = ramfs_record
    struct.pack_into("<I", out, genfs.count_off, genfs.count + 1)
    if transition is not None:
        if avtab.hit_off is not None:
            (existing,) = struct.unpack_from("<I", out, avtab.hit_off)
            struct.pack_into(
                "<I",
                out,
                avtab.hit_off,
                existing | transition.trans_bit,
            )
        else:
            entry = struct.pack(
                "<HHHHI",
                transition.init_val,
                transition.su_val,
                transition.process_val,
                AVTAB_ALLOWED,
                transition.trans_bit,
            )
            out[avtab.end_off : avtab.end_off] = entry
            struct.pack_into("<I", out, avtab.count_off, avtab.count + 1)
    return bytes(out)


def _read_classes(
    r: _Reader,
    *,
    commons: dict[str, dict[str, int]],
    version: int,
) -> dict[str, tuple[int, dict[str, int]]]:
    classes: dict[str, tuple[int, dict[str, int]]] = {}
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen, cklen, val = r.u32(), r.u32(), r.u32()
        _p_nprim, p_nel, ncons = r.u32(), r.u32(), r.u32()
        cname = r.read_str(klen)
        comkey = r.read_str(cklen) if cklen else ""
        perms = dict(commons.get(comkey, {}))
        for _ in range(p_nel):
            plen, pval = r.u32(), r.u32()
            perms[r.read_str(plen)] = pval
        for _ in range(ncons):
            r.u32()
            r.skip_constraint_exprs(version=version)
        nvalid = r.u32()
        for _ in range(nvalid):
            r.skip_constraint_exprs(version=version)
        if version >= 27:  # ruff: ignore[magic-value-comparison]
            r.u32()
            r.u32()
            r.u32()
        if version >= 28:  # ruff: ignore[magic-value-comparison]
            r.u32()
        classes[cname] = (val, perms)
    return classes


def _read_commons(r: _Reader) -> dict[str, dict[str, int]]:
    commons: dict[str, dict[str, int]] = {}
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen, _val, _p_nprim, p_nel = r.u32(), r.u32(), r.u32(), r.u32()
        cname = r.read_str(klen)
        perms: dict[str, int] = {}
        for _ in range(p_nel):
            plen, pval = r.u32(), r.u32()
            perms[r.read_str(plen)] = pval
        commons[cname] = perms
    return commons


def _read_header(r: _Reader) -> _Header:
    magic = r.u32()
    if magic != SELINUX_MAGIC:
        raise FatalError(message=f"invalid sepolicy magic: {magic:#010x}")
    str_len = r.u32()
    pstr = r.read_str(str_len)
    if pstr != "SE Linux":
        raise FatalError(message=f"unexpected sepolicy string: {pstr!r}")
    version = r.u32()
    if not (MIN_VERSION <= version <= MAX_VERSION):
        raise FatalError(message=f"unsupported sepolicy version: {version}")
    config = r.u32()
    mls = bool(config & POLICYDB_CONFIG_MLS)
    symtab_n = r.u32()
    ocon_n = r.u32()
    if symtab_n != SYMTAB_COUNT or ocon_n < MIN_OCON_TABLES:
        raise FatalError(
            message=f"unexpected table counts: symtab={symtab_n} ocon={ocon_n}",
        )
    r.read_ebitmap()
    return _Header(mls=mls, ocon_count=ocon_n, version=version)


def _read_symbols(
    r: _Reader,
    *,
    mls: bool,
    version: int,
) -> _Symbols:
    permissive = r.read_ebitmap()
    commons = _read_commons(r)
    classes = _read_classes(r, commons=commons, version=version)
    _skip_roles(r)
    types = _read_types(r)
    _skip_users(r, mls=mls)
    _skip_bools(r)
    _skip_levels(r)
    _skip_cats(r)
    process_entry = classes.get("process")
    return _Symbols(
        permissive=permissive,
        process_perms=process_entry[1] if process_entry else {},
        process_val=process_entry[0] if process_entry else None,
        types=types,
    )


def _read_types(r: _Reader) -> dict[str, int]:
    types: dict[str, int] = {}
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen, val = r.u32(), r.u32()
        r.u32()
        r.u32()
        types[r.read_str(klen)] = val
    return types


def _scan_avtab(
    r: _Reader,
    *,
    init_val: int | None,
    process_val: int | None,
    su_val: int | None,
    version: int,
) -> _AvtabScan:
    count_off = r.pos
    nel = r.u32()
    hit_off: int | None = None
    for _ in range(nel):
        src, tgt, cls, spec, data_off = r.skip_avtab_entry(version=version)
        if (
            init_val is not None
            and src == init_val
            and tgt == su_val
            and cls == process_val
            and spec == AVTAB_ALLOWED
        ):
            hit_off = data_off
    return _AvtabScan(
        count=nel,
        count_off=count_off,
        end_off=r.pos,
        hit_off=hit_off,
    )


def _scan_genfscon(r: _Reader, *, mls: bool) -> _GenfsconScan:
    count_off = r.pos
    nel = r.u32()
    root_context: bytes | None = None
    insert_off: int | None = None
    ramfs_exists = False
    for _ in range(nel):
        entry_start = r.pos
        flen = r.u32()
        fstype = r.read_str(flen)
        if fstype == "ramfs":
            ramfs_exists = True
        if insert_off is None and fstype > "ramfs":
            insert_off = entry_start
        oc_nel = r.u32()
        for _ in range(oc_nel):
            plen = r.u32()
            path = r.read_str(plen)
            sclass = r.u32()
            ctx = r.read_context_bytes(mls=mls)
            if fstype == "rootfs" and path == "/" and sclass == 0:
                root_context = ctx
    if insert_off is None:
        insert_off = r.pos
    if root_context is None:
        raise FatalError(message="sepolicy is missing genfscon rootfs /")
    if ramfs_exists:
        raise FatalError(message="sepolicy already defines genfscon ramfs")
    return _GenfsconScan(
        count=nel,
        count_off=count_off,
        insert_off=insert_off,
        root_context=root_context,
    )


def _skip_bools(r: _Reader) -> None:
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        r.u32()
        r.u32()
        klen = r.u32()
        r.read(klen)


def _skip_cats(r: _Reader) -> None:
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen = r.u32()
        r.u32()
        r.u32()
        r.read(klen)


def _skip_conditionals(r: _Reader, *, version: int) -> None:
    nel = r.u32()
    for _ in range(nel):
        r.u32()
        expr_len = r.u32()
        for _ in range(expr_len):
            r.u32()
            r.u32()
        for _ in range(2):
            list_len = r.u32()
            for _ in range(list_len):
                r.skip_avtab_entry(version=version)


def _skip_levels(r: _Reader) -> None:
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen = r.u32()
        r.u32()
        r.read(klen)
        r.u32()
        r.read_ebitmap()


def _skip_ocontext_entry(
    r: _Reader,
    *,
    mls: bool,
    table_idx: int,
) -> None:
    if table_idx == OCON_ISID:
        r.u32()
        r.read_context_bytes(mls=mls)
    elif table_idx == OCON_FS:
        r.read(r.u32())
        r.read_context_bytes(mls=mls)
        r.read_context_bytes(mls=mls)
    elif table_idx == OCON_PORT:
        r.u32()
        r.u32()
        r.u32()
        r.read_context_bytes(mls=mls)
    elif table_idx == OCON_NETIF:
        r.read(r.u32())
        r.read_context_bytes(mls=mls)
        r.read_context_bytes(mls=mls)
    elif table_idx == OCON_NODE:
        r.u32()
        r.u32()
        r.read_context_bytes(mls=mls)
    elif table_idx == OCON_FSUSE:
        r.u32()
        r.read(r.u32())
        r.read_context_bytes(mls=mls)
    elif table_idx == OCON_NODE6:
        r.read(32)
        r.read_context_bytes(mls=mls)
    else:
        raise FatalError(message=f"unsupported ocontext table {table_idx}")


def _skip_ocontexts(r: _Reader, *, count: int, mls: bool) -> None:
    for table_idx in range(count):
        nel = r.u32()
        for _ in range(nel):
            _skip_ocontext_entry(r, mls=mls, table_idx=table_idx)


def _skip_roles(r: _Reader) -> None:
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen = r.u32()
        r.u32()
        r.u32()
        r.read(klen)
        r.read_ebitmap()
        r.read_ebitmap()


def _skip_transitions(r: _Reader, *, version: int) -> None:
    rt_nel = r.u32()
    for _ in range(rt_nel):
        r.u32()
        r.u32()
        r.u32()
        if version >= MIN_VERSION:
            r.u32()
    ra_nel = r.u32()
    for _ in range(ra_nel):
        r.u32()
        r.u32()
    ft_nel = r.u32()
    for _ in range(ft_nel):
        nlen = r.u32()
        r.read(nlen)
        r.u32()
        r.u32()
        r.u32()
        r.u32()


def _skip_users(r: _Reader, *, mls: bool) -> None:
    _nprim, nel = r.u32(), r.u32()
    for _ in range(nel):
        klen = r.u32()
        r.u32()
        r.u32()
        r.read(klen)
        r.read_ebitmap()
        if mls:
            r.skip_mls_range()
            r.u32()
            r.read_ebitmap()


def patch_sepolicy(raw: bytes, *, allow_su_transition: bool = True) -> bytes:
    r = _Reader(raw)
    header = _read_header(r)
    symbols = _read_symbols(r, mls=header.mls, version=header.version)
    init_val = symbols.types.get("init")
    su_val = symbols.types.get("su")
    trans_bit = 0
    if allow_su_transition:
        if init_val is None or su_val is None or symbols.process_val is None:
            raise FatalError(
                message="sepolicy missing init/su/process definitions",
            )
        if "transition" not in symbols.process_perms:
            raise FatalError(
                message="process class missing transition permission",
            )
        trans_val = symbols.process_perms["transition"]
        if not (1 <= trans_val <= 32):  # ruff: ignore[magic-value-comparison]
            raise FatalError(
                message=f"unexpected transition value: {trans_val}",
            )
        if su_val not in symbols.permissive:
            raise FatalError(message="su domain is not permissive")
        trans_bit = 1 << (trans_val - 1)
    avtab = _scan_avtab(
        r,
        init_val=init_val,
        process_val=symbols.process_val,
        su_val=su_val,
        version=header.version,
    )
    _skip_conditionals(r, version=header.version)
    _skip_transitions(r, version=header.version)
    _skip_ocontexts(r, count=header.ocon_count, mls=header.mls)
    genfs = _scan_genfscon(r, mls=header.mls)
    transition: _Transition | None = None
    if allow_su_transition:
        transition = _Transition(
            init_val=init_val or 0,
            process_val=symbols.process_val or 0,
            su_val=su_val or 0,
            trans_bit=trans_bit,
        )
    return _apply_patches(raw, avtab=avtab, genfs=genfs, transition=transition)
