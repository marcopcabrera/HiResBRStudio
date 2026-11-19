# SPDX-License-Identifier: GPL-3.0-or-later
"""Generador de imágenes de solo lectura OSTA UDF 1.02 (DVD) y UDF 2.50 (Blu-ray)."""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import struct

SECTOR_SIZE = 2048
MAX_EXTENT_LEN = 0x3FFF0000  # ~1 GiB - 64 KiB


def _udf_crc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def _make_tag(
    tag_id: int,
    tag_serial: int,
    body: bytes,
    location: int,
    desc_ver: int = 3,
    crc_len: int | None = None,
) -> bytes:
    clen = len(body) if crc_len is None else crc_len
    crc = _udf_crc(body[:clen])
    hdr = bytearray(struct.pack("<HHBBHHHI", tag_id, desc_ver, 0, 0, tag_serial, crc, clen, location))
    hdr[4] = (sum(hdr[0:4]) + sum(hdr[5:16])) & 0xFF
    return bytes(hdr) + body


def _pad_sector(data: bytes) -> bytes:
    rem = len(data) % SECTOR_SIZE
    return data if rem == 0 else data + (b"\x00" * (SECTOR_SIZE - rem))


def _dstring(text: str, length: int) -> bytes:
    if not text:
        return b"\x00" * length
    try:
        enc = text.encode("latin-1")
        cmp_id = 8
    except UnicodeEncodeError:
        enc = text.encode("utf-16-be")
        cmp_id = 16
    max_pay = length - 2
    if cmp_id == 16 and (max_pay % 2):
        max_pay -= 1
    enc = enc[:max_pay]
    out = bytearray(length)
    out[0] = cmp_id
    out[1:1 + len(enc)] = enc
    out[length - 1] = 1 + len(enc)
    return bytes(out)


def _charspec() -> bytes:
    return b"\x00" + b"OSTA Compressed Unicode".ljust(63, b"\x00")


def _regid(ident: str, suffix: bytes = b"", flags: int = 0) -> bytes:
    return (
        bytes([flags])
        + ident.encode("ascii").ljust(23, b"\x00")[:23]
        + suffix.ljust(8, b"\x00")[:8]
    )


def _timestamp(dt: datetime) -> bytes:
    utc = dt.astimezone(timezone.utc)
    return struct.pack(
        "<HhBBBBBBBB",
        0x1000, utc.year, utc.month, utc.day,
        utc.hour, utc.minute, utc.second,
        utc.microsecond // 10000, (utc.microsecond // 100) % 100, utc.microsecond % 100,
    )


def _long_ad(length: int, block: int, part: int) -> bytes:
    return struct.pack("<IIHH", length, block, part, 0) + b"\x00" * 4


def _short_ads_for_file(size: int, start_block: int) -> bytes:
    if size == 0:
        return b""
    ads = bytearray()
    rem = size
    blk = start_block
    while rem > 0:
        ext = min(rem, MAX_EXTENT_LEN)
        ads += struct.pack("<II", ext, blk)
        blk += (ext + SECTOR_SIZE - 1) // SECTOR_SIZE
        rem -= ext
    return bytes(ads)


@dataclass
class _Node:
    name: str
    is_dir: bool
    src_path: Path | None = None
    size: int = 0
    unique_id: int = 0
    parent: "_Node | None" = None
    children: list["_Node"] | None = None
    meta_block: int = 0
    fid_block: int = 0
    fid_bytes: bytes = b""
    data_block: int = 0


def _collect_tree(root_dir: Path) -> tuple[_Node, list[_Node], list[_Node]]:
    uid_counter = [16]

    def walk(path: Path, parent: _Node | None) -> _Node:
        is_dir = path.is_dir()
        if parent is None:
            uid = 0
        else:
            uid = uid_counter[0]
            uid_counter[0] += 1

        node = _Node(
            name="" if parent is None else path.name,
            is_dir=is_dir,
            src_path=None if is_dir else path,
            size=0 if is_dir else path.stat().st_size,
            unique_id=uid,
            parent=parent,
            children=[] if is_dir else None,
        )
        if is_dir:
            for entry in sorted(path.iterdir(), key=lambda p: p.name):
                node.children.append(walk(entry, node))
        return node

    root = walk(root_dir, None)
    dirs: list[_Node] = []
    files: list[_Node] = []

    def flatten(n: _Node) -> None:
        if n.is_dir:
            dirs.append(n)
            for c in n.children:
                flatten(c)
        else:
            files.append(n)

    flatten(root)
    return root, dirs, files


def _build_fid(
    name: str,
    is_dir: bool,
    is_parent: bool,
    icb_block: int,
    part_num: int,
    location: int,
    tag_serial: int,
    desc_ver: int,
) -> bytes:
    if is_parent:
        enc_name = b""
        chars = 0x0A
    else:
        try:
            enc_name = b"\x08" + name.encode("latin-1")
        except UnicodeEncodeError:
            enc_name = b"\x10" + name.encode("utf-16-be")
        chars = 0x02 if is_dir else 0x00

    icb = _long_ad(SECTOR_SIZE, icb_block, part_num)
    body = struct.pack("<HBB", 1, chars, len(enc_name)) + icb + struct.pack("<H", 0) + enc_name
    unpadded_len = 16 + len(body)
    pad_len = (4 - (unpadded_len % 4)) % 4
    body_padded = body + (b"\x00" * pad_len)
    return _make_tag(257, tag_serial, body_padded, location, desc_ver=desc_ver)


def _build_fe(
    is_dir: bool,
    file_type: int,
    link_count: int,
    info_len: int,
    ads: bytes,
    unique_id: int,
    ts_bytes: bytes,
    impl_id: bytes,
    location: int,
    tag_serial: int,
) -> bytes:
    # File Entry (Tag 261) para UDF 1.02 (176 bytes cabecera + ads)
    icb_tag = struct.pack("<IHHHBB", 0, 4, 0, 1, 0, file_type) + (b"\x00" * 6) + struct.pack("<H", 0)
    perms = 0x14A5 if is_dir else 0x1084
    blocks = (info_len + SECTOR_SIZE - 1) // SECTOR_SIZE

    body = (
        icb_tag
        + struct.pack("<IIIHBB I QQ", 0xFFFFFFFF, 0xFFFFFFFF, perms, link_count, 0, 0, 0, info_len, blocks)
        + ts_bytes * 3
        + struct.pack("<I", 1)
        + (b"\x00" * 16)  # ExtendedAttributeICB
        + impl_id
        + struct.pack("<QII", unique_id, 0, len(ads))
        + ads
    )
    return _pad_sector(_make_tag(261, tag_serial, body, location, desc_ver=2))


def _build_efe(
    is_dir: bool,
    file_type: int,
    link_count: int,
    info_len: int,
    ads: bytes,
    unique_id: int,
    ts_bytes: bytes,
    impl_id: bytes,
    location: int,
    tag_serial: int,
) -> bytes:
    # Extended File Entry (Tag 266) para UDF 2.50 (216 bytes cabecera + ads)
    icb_tag = struct.pack("<IHHHBB", 0, 4, 0, 1, 0, file_type) + (b"\x00" * 6) + struct.pack("<H", 0)
    perms = 0x14A5 if is_dir else 0x1084
    blocks = (info_len + SECTOR_SIZE - 1) // SECTOR_SIZE

    body = (
        icb_tag
        + struct.pack("<IIIHBB I QQQ", 0xFFFFFFFF, 0xFFFFFFFF, perms, link_count, 0, 0, 0, info_len, info_len, blocks)
        + ts_bytes * 4
        + struct.pack("<II", 1, 0)
        + (b"\x00" * 32)
        + impl_id
        + struct.pack("<QII", unique_id, 0, len(ads))
        + ads
    )
    return _pad_sector(_make_tag(266, tag_serial, body, location, desc_ver=3))


def build_udf102_iso(source_dir: Path, iso_out: Path, volume_label: str = "HIRES_DVD_AUDIO") -> int:
    """Genera una imagen UDF 1.02 (NSR02) oficial para DVD-Video."""
    if not source_dir.is_dir():
        raise FileNotFoundError(f"No existe el directorio origen: {source_dir}")

    now = datetime.now(timezone.utc)
    ts = _timestamp(now)
    vol_id = volume_label.upper()[:30] or "HIRES_DVD_AUDIO"
    tag_serial = 1
    desc_ver = 2

    impl_id = _regid("*Hi-Res BR Studio", b"\x00" * 8)
    app_id = _regid("*Hi-Res BR Studio", b"\x00" * 8)
    udf_rev_suffix = struct.pack("<HBB", 0x0102, 0x04, 0x00)
    domain_id = _regid("*OSTA UDF Compliant", struct.pack("<HB", 0x0102, 0x00))
    lv_info_id = _regid("*UDF LV Info", udf_rev_suffix)
    nsr_id = _regid("+NSR02", b"", flags=2)

    root, dirs, files = _collect_tree(source_dir)

    cursor = 1  # Bloque 0 en Partición 0 = FSD
    for d in dirs:
        d.meta_block = cursor
        cursor += 1
    for f in files:
        f.meta_block = cursor
        cursor += 1

    for d in dirs:
        d.fid_block = cursor
        fids = bytearray()
        parent_node = d.parent if d.parent is not None else d
        fids += _build_fid("", True, True, parent_node.meta_block, 0, d.fid_block, tag_serial, desc_ver)
        for child in d.children:
            cur_blk = d.fid_block + (len(fids) // SECTOR_SIZE)
            fids += _build_fid(child.name, child.is_dir, False, child.meta_block, 0, cur_blk, tag_serial, desc_ver)
        d.fid_bytes = bytes(fids)
        cursor += max(1, (len(d.fid_bytes) + SECTOR_SIZE - 1) // SECTOR_SIZE)

    meta_sectors_count = cursor
    for f in files:
        f.data_block = cursor
        cursor += (f.size + SECTOR_SIZE - 1) // SECTOR_SIZE

    part_start = 288
    part_len = cursor
    meta_stream = bytearray(meta_sectors_count * SECTOR_SIZE)

    fsd_body = (
        ts
        + struct.pack("<HHIIII", 3, 3, 1, 1, 0, 0)
        + _charspec()
        + _dstring(vol_id, 128)
        + _charspec()
        + _dstring(vol_id, 32)
        + (b"\x00" * 64)
        + _long_ad(SECTOR_SIZE, root.meta_block, 0)
        + domain_id
        + (b"\x00" * 32)
        + (b"\x00" * 32)
    )
    meta_stream[0:SECTOR_SIZE] = _pad_sector(_make_tag(256, tag_serial, fsd_body, 0, desc_ver=desc_ver))

    for d in dirs:
        subdirs_count = sum(1 for c in d.children if c.is_dir)
        ads = _short_ads_for_file(len(d.fid_bytes), d.fid_block)
        fe = _build_fe(True, 4, 1 + subdirs_count, len(d.fid_bytes), ads, d.unique_id, ts, impl_id, d.meta_block, tag_serial)
        off = d.meta_block * SECTOR_SIZE
        meta_stream[off:off + SECTOR_SIZE] = fe

        fid_off = d.fid_block * SECTOR_SIZE
        padded_fids = _pad_sector(d.fid_bytes) if d.fid_bytes else (b"\x00" * SECTOR_SIZE)
        meta_stream[fid_off:fid_off + len(padded_fids)] = padded_fids

    for f in files:
        ads = _short_ads_for_file(f.size, f.data_block)
        fe = _build_fe(False, 5, 1, f.size, ads, f.unique_id, ts, impl_id, f.meta_block, tag_serial)
        off = f.meta_block * SECTOR_SIZE
        meta_stream[off:off + SECTOR_SIZE] = fe

    def make_vds(base_sector: int) -> list[bytes]:
        pvd_body = (
            struct.pack("<II", 0, 0)
            + _dstring(vol_id, 32)
            + struct.pack("<HHHHII", 1, 1, 2, 3, 1, 1)
            + _dstring(f"{now.strftime('%Y%m%d%H%M%S')} {vol_id}", 128)
            + _charspec()
            + _charspec()
            + (b"\x00" * 16)
            + app_id
            + ts
            + impl_id
            + (b"\x00" * 64)
            + struct.pack("<IH", 0, 0)
            + (b"\x00" * 22)
        )
        iuvd_impl = (
            _charspec()
            + _dstring(vol_id, 128)
            + _dstring("Hi-Res 24-bit DVD Audio", 36)
            + _dstring("", 36)
            + _dstring("", 36)
            + impl_id
            + (b"\x00" * 128)
        )
        iuvd_body = struct.pack("<I", 1) + lv_info_id + iuvd_impl
        pd_body = (
            struct.pack("<IHH", 2, 1, 0)
            + nsr_id
            + (b"\x00" * 128)
            + struct.pack("<III", 1, part_start, part_len)
            + impl_id
            + (b"\x00" * 284)
        )
        maps = struct.pack("<BBHH", 1, 6, 1, 0)
        lvd_body = (
            struct.pack("<I", 3)
            + _charspec()
            + _dstring(vol_id, 128)
            + struct.pack("<I", SECTOR_SIZE)
            + domain_id
            + _long_ad(SECTOR_SIZE, 0, 0)
            + struct.pack("<II", len(maps), 1)
            + impl_id
            + (b"\x00" * 128)
            + struct.pack("<II", 2 * SECTOR_SIZE, 80)
            + maps
        )
        usd_body = struct.pack("<II", 4, 0)
        td_body = b"\x00" * 496

        return [
            _pad_sector(_make_tag(1, tag_serial, pvd_body, base_sector + 0, desc_ver=desc_ver)),
            _pad_sector(_make_tag(4, tag_serial, iuvd_body, base_sector + 1, desc_ver=desc_ver)),
            _pad_sector(_make_tag(5, tag_serial, pd_body, base_sector + 2, desc_ver=desc_ver)),
            _pad_sector(_make_tag(6, tag_serial, lvd_body, base_sector + 3, desc_ver=desc_ver)),
            _pad_sector(_make_tag(7, tag_serial, usd_body, base_sector + 4, desc_ver=desc_ver)),
            _pad_sector(_make_tag(8, tag_serial, td_body, base_sector + 5, desc_ver=desc_ver)),
        ]

    next_uid = 16 + len(dirs) + len(files)
    lvid_impl = impl_id + struct.pack("<IIHHH", len(files), len(dirs), 0x0102, 0x0102, 0x0102)
    lvid_body = (
        ts
        + struct.pack("<I", 1)
        + (b"\x00" * 8)
        + struct.pack("<Q", next_uid) + (b"\x00" * 24)
        + struct.pack("<II", 1, len(lvid_impl))
        + struct.pack("<II", 0, part_len)
        + lvid_impl
    )
    lvid_sec = _pad_sector(_make_tag(9, tag_serial, lvid_body, 80, desc_ver=desc_ver))
    lvid_td = _pad_sector(_make_tag(8, tag_serial, b"\x00" * 496, 81, desc_ver=desc_ver))

    min_total = part_start + part_len + 258
    total_sectors = ((min_total + 15) // 16) * 16
    last_sector = total_sectors - 1

    def make_avdp(loc: int) -> bytes:
        avdp_body = struct.pack("<IIII", 16 * SECTOR_SIZE, 32, 16 * SECTOR_SIZE, 64) + (b"\x00" * 480)
        return _pad_sector(_make_tag(2, tag_serial, avdp_body, loc, desc_ver=desc_ver))

    with iso_out.open("wb") as fout:
        fout.write(b"\x00" * (16 * SECTOR_SIZE))
        fout.write((b"\x00BEA01\x01").ljust(SECTOR_SIZE, b"\x00"))
        fout.write((b"\x00NSR02\x01").ljust(SECTOR_SIZE, b"\x00"))
        fout.write((b"\x00TEA01\x01").ljust(SECTOR_SIZE, b"\x00"))

        fout.seek(32 * SECTOR_SIZE)
        for sec in make_vds(32):
            fout.write(sec)

        fout.seek(64 * SECTOR_SIZE)
        for sec in make_vds(64):
            fout.write(sec)

        fout.seek(80 * SECTOR_SIZE)
        fout.write(lvid_sec)
        fout.write(lvid_td)

        fout.seek(256 * SECTOR_SIZE)
        fout.write(make_avdp(256))

        fout.seek(part_start * SECTOR_SIZE)
        fout.write(meta_stream)

        buf_size = 4 * 1024 * 1024
        for f in files:
            with f.src_path.open("rb") as fsrc:
                while True:
                    chunk = fsrc.read(buf_size)
                    if not chunk:
                        break
                    fout.write(chunk)
            rem = f.size % SECTOR_SIZE
            if rem:
                fout.write(b"\x00" * (SECTOR_SIZE - rem))

        fout.seek((last_sector - 256) * SECTOR_SIZE)
        fout.write(make_avdp(last_sector - 256))
        fout.seek(last_sector * SECTOR_SIZE)
        fout.write(make_avdp(last_sector))

    return total_sectors * SECTOR_SIZE


def build_udf250_iso(source_dir: Path, iso_out: Path, volume_label: str = "HIRES_BR_AUDIO") -> int:
    """Genera una imagen UDF 2.50 (NSR03 + Metadata Partition) oficial para Blu-ray BDMV."""
    if not source_dir.is_dir():
        raise FileNotFoundError(f"No existe el directorio origen: {source_dir}")

    now = datetime.now(timezone.utc)
    ts = _timestamp(now)
    vol_id = volume_label.upper()[:30] or "HIRES_BR_AUDIO"
    tag_serial = 1
    desc_ver = 3

    impl_id = _regid("*Hi-Res BR Studio", b"\x00" * 8)
    app_id = _regid("*Hi-Res BR Studio", b"\x00" * 8)
    udf_rev_suffix = struct.pack("<HBB", 0x0250, 0x04, 0x00)
    domain_id = _regid("*OSTA UDF Compliant", struct.pack("<HB", 0x0250, 0x00))
    lv_info_id = _regid("*UDF LV Info", udf_rev_suffix)
    meta_part_id = _regid("*UDF Metadata Partition", udf_rev_suffix)
    nsr_id = _regid("+NSR03", b"", flags=2)

    root, dirs, files = _collect_tree(source_dir)

    meta_cursor = 1
    for d in dirs:
        d.meta_block = meta_cursor
        meta_cursor += 1
    for f in files:
        f.meta_block = meta_cursor
        meta_cursor += 1

    for d in dirs:
        d.fid_block = meta_cursor
        fids = bytearray()
        parent_node = d.parent if d.parent is not None else d
        fids += _build_fid("", True, True, parent_node.meta_block, 1, d.fid_block, tag_serial, desc_ver)
        for child in d.children:
            cur_blk = d.fid_block + (len(fids) // SECTOR_SIZE)
            fids += _build_fid(child.name, child.is_dir, False, child.meta_block, 1, cur_blk, tag_serial, desc_ver)
        d.fid_bytes = bytes(fids)
        meta_cursor += max(1, (len(d.fid_bytes) + SECTOR_SIZE - 1) // SECTOR_SIZE)

    meta_sectors_count = meta_cursor

    part_start = 288
    meta_data_rel = 2
    cursor_phys = meta_data_rel + meta_sectors_count

    for f in files:
        f.data_block = cursor_phys
        cursor_phys += (f.size + SECTOR_SIZE - 1) // SECTOR_SIZE

    mirror_data_rel = cursor_phys
    cursor_phys += meta_sectors_count
    part_len = cursor_phys

    meta_stream = bytearray(meta_sectors_count * SECTOR_SIZE)

    fsd_body = (
        ts
        + struct.pack("<HHIIII", 3, 3, 1, 1, 0, 0)
        + _charspec()
        + _dstring(vol_id, 128)
        + _charspec()
        + _dstring(vol_id, 32)
        + (b"\x00" * 64)
        + _long_ad(SECTOR_SIZE, root.meta_block, 1)
        + domain_id
        + (b"\x00" * 32)
        + (b"\x00" * 32)
    )
    meta_stream[0:SECTOR_SIZE] = _pad_sector(_make_tag(256, tag_serial, fsd_body, 0, desc_ver=desc_ver))

    for d in dirs:
        subdirs_count = sum(1 for c in d.children if c.is_dir)
        ads = _short_ads_for_file(len(d.fid_bytes), d.fid_block)
        efe = _build_efe(
            True, 4, 1 + subdirs_count, len(d.fid_bytes), ads,
            d.unique_id, ts, impl_id, d.meta_block, tag_serial,
        )
        off = d.meta_block * SECTOR_SIZE
        meta_stream[off:off + SECTOR_SIZE] = efe

        fid_off = d.fid_block * SECTOR_SIZE
        padded_fids = _pad_sector(d.fid_bytes) if d.fid_bytes else (b"\x00" * SECTOR_SIZE)
        meta_stream[fid_off:fid_off + len(padded_fids)] = padded_fids

    for f in files:
        ads = _short_ads_for_file(f.size, f.data_block)
        efe = _build_efe(
            False, 5, 1, f.size, ads,
            f.unique_id, ts, impl_id, f.meta_block, tag_serial,
        )
        off = f.meta_block * SECTOR_SIZE
        meta_stream[off:off + SECTOR_SIZE] = efe

    meta_ads = _short_ads_for_file(len(meta_stream), meta_data_rel)
    meta_efe = _build_efe(False, 250, 1, len(meta_stream), meta_ads, 0, ts, impl_id, 0, tag_serial)
    mirror_ads = _short_ads_for_file(len(meta_stream), mirror_data_rel)
    mirror_efe = _build_efe(False, 251, 1, len(meta_stream), mirror_ads, 0, ts, impl_id, 1, tag_serial)

    def make_vds(base_sector: int) -> list[bytes]:
        pvd_body = (
            struct.pack("<II", 0, 0)
            + _dstring(vol_id, 32)
            + struct.pack("<HHHHII", 1, 1, 2, 3, 1, 1)
            + _dstring(f"{now.strftime('%Y%m%d%H%M%S')} {vol_id}", 128)
            + _charspec()
            + _charspec()
            + (b"\x00" * 16)
            + app_id
            + ts
            + impl_id
            + (b"\x00" * 64)
            + struct.pack("<IH", 0, 0)
            + (b"\x00" * 22)
        )
        iuvd_impl = (
            _charspec()
            + _dstring(vol_id, 128)
            + _dstring("Hi-Res 24-bit Audio", 36)
            + _dstring("", 36)
            + _dstring("", 36)
            + impl_id
            + (b"\x00" * 128)
        )
        iuvd_body = struct.pack("<I", 1) + lv_info_id + iuvd_impl
        pd_body = (
            struct.pack("<IHH", 2, 1, 0)
            + nsr_id
            + (b"\x00" * 128)
            + struct.pack("<III", 1, part_start, part_len)
            + impl_id
            + (b"\x00" * 284)
        )
        map0 = struct.pack("<BBHH", 1, 6, 1, 0)
        map1 = (
            struct.pack("<BBH", 2, 64, 0)
            + meta_part_id
            + struct.pack("<HHIIIIHB", 1, 0, 0, 1, 0xFFFFFFFF, 32, 1, 1)
            + (b"\x00" * 5)
        )
        maps = map0 + map1
        lvd_body = (
            struct.pack("<I", 3)
            + _charspec()
            + _dstring(vol_id, 128)
            + struct.pack("<I", SECTOR_SIZE)
            + domain_id
            + _long_ad(SECTOR_SIZE, 0, 1)
            + struct.pack("<II", len(maps), 2)
            + impl_id
            + (b"\x00" * 128)
            + struct.pack("<II", 2 * SECTOR_SIZE, 80)
            + maps
        )
        usd_body = struct.pack("<II", 4, 0)
        td_body = b"\x00" * 496

        return [
            _pad_sector(_make_tag(1, tag_serial, pvd_body, base_sector + 0, desc_ver=desc_ver)),
            _pad_sector(_make_tag(4, tag_serial, iuvd_body, base_sector + 1, desc_ver=desc_ver)),
            _pad_sector(_make_tag(5, tag_serial, pd_body, base_sector + 2, desc_ver=desc_ver)),
            _pad_sector(_make_tag(6, tag_serial, lvd_body, base_sector + 3, desc_ver=desc_ver)),
            _pad_sector(_make_tag(7, tag_serial, usd_body, base_sector + 4, desc_ver=desc_ver)),
            _pad_sector(_make_tag(8, tag_serial, td_body, base_sector + 5, desc_ver=desc_ver)),
        ]

    next_uid = 16 + len(dirs) + len(files)
    lvid_impl = impl_id + struct.pack("<IIHHH", len(files), len(dirs), 0x0250, 0x0250, 0x0250)
    lvid_body = (
        ts
        + struct.pack("<I", 1)
        + (b"\x00" * 8)
        + struct.pack("<Q", next_uid) + (b"\x00" * 24)
        + struct.pack("<II", 2, len(lvid_impl))
        + struct.pack("<IIII", 0, 0, part_len, meta_sectors_count)
        + lvid_impl
    )
    lvid_sec = _pad_sector(_make_tag(9, tag_serial, lvid_body, 80, desc_ver=desc_ver))
    lvid_td = _pad_sector(_make_tag(8, tag_serial, b"\x00" * 496, 81, desc_ver=desc_ver))

    min_total = part_start + part_len + 258
    total_sectors = ((min_total + 31) // 32) * 32
    last_sector = total_sectors - 1

    def make_avdp(loc: int) -> bytes:
        avdp_body = struct.pack("<IIII", 16 * SECTOR_SIZE, 32, 16 * SECTOR_SIZE, 64) + (b"\x00" * 480)
        return _pad_sector(_make_tag(2, tag_serial, avdp_body, loc, desc_ver=desc_ver))

    with iso_out.open("wb") as fout:
        fout.write(b"\x00" * (16 * SECTOR_SIZE))
        fout.write((b"\x00BEA01\x01").ljust(SECTOR_SIZE, b"\x00"))
        fout.write((b"\x00NSR03\x01").ljust(SECTOR_SIZE, b"\x00"))
        fout.write((b"\x00TEA01\x01").ljust(SECTOR_SIZE, b"\x00"))

        fout.seek(32 * SECTOR_SIZE)
        for sec in make_vds(32):
            fout.write(sec)

        fout.seek(64 * SECTOR_SIZE)
        for sec in make_vds(64):
            fout.write(sec)

        fout.seek(80 * SECTOR_SIZE)
        fout.write(lvid_sec)
        fout.write(lvid_td)

        fout.seek(256 * SECTOR_SIZE)
        fout.write(make_avdp(256))

        fout.seek(part_start * SECTOR_SIZE)
        fout.write(meta_efe)
        fout.write(mirror_efe)
        fout.write(meta_stream)

        buf_size = 4 * 1024 * 1024
        for f in files:
            with f.src_path.open("rb") as fsrc:
                while True:
                    chunk = fsrc.read(buf_size)
                    if not chunk:
                        break
                    fout.write(chunk)
            rem = f.size % SECTOR_SIZE
            if rem:
                fout.write(b"\x00" * (SECTOR_SIZE - rem))

        fout.write(meta_stream)

        fout.seek((last_sector - 256) * SECTOR_SIZE)
        fout.write(make_avdp(last_sector - 256))
        fout.seek(last_sector * SECTOR_SIZE)
        fout.write(make_avdp(last_sector))

    return total_sectors * SECTOR_SIZE
