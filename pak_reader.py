#!/usr/bin/env python3
"""Minimal RE Engine PAK v4.0 reader & extractor for Street Fighter 6."""

import os
import struct
import zlib
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

import zstandard as zstd


def murmur3_32(data: bytes, seed: int = 0xFFFFFFFF) -> int:
    """MurmurHash3 x86 32-bit."""
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    length = len(data)
    h1 = seed & 0xFFFFFFFF
    rounded_end = length & ~3

    for i in range(0, rounded_end, 4):
        k1 = struct.unpack_from("<I", data, i)[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF

        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & 0xFFFFFFFF
        h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF

    k1 = 0
    tail = length & 3
    if tail == 3:
        k1 ^= data[rounded_end + 2] << 16
    if tail >= 2:
        k1 ^= data[rounded_end + 1] << 8
    if tail >= 1:
        k1 ^= data[rounded_end]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1

    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85EBCA6B) & 0xFFFFFFFF
    h1 ^= h1 >> 13
    h1 = (h1 * 0xC2B2AE35) & 0xFFFFFFFF
    h1 ^= h1 >> 16
    return h1


def hash_path(path: str) -> Tuple[int, int]:
    """Return (hash_lower, hash_upper) for a RE Engine virtual path."""
    norm = path.replace("\\", "/")
    h_lo = murmur3_32(norm.lower().encode("utf-16-le"))
    h_hi = murmur3_32(norm.upper().encode("utf-16-le"))
    return h_lo, h_hi


@dataclass
class PakEntry:
    pak_path: str
    hash_lower: int
    hash_upper: int
    offset: int
    compressed_size: int
    uncompressed_size: int
    flag: int
    checksum: int

    @property
    def compression(self) -> int:
        return self.flag & 0xF


class PakArchive:
    def __init__(self, pak_paths: List[str]):
        """Load PAK files in priority order (later PAKs override earlier ones)."""
        self.entries: Dict[Tuple[int, int], PakEntry] = {}
        self._zstd = zstd.ZstdDecompressor()
        for p in pak_paths:
            self._load_pak(p)

    def _load_pak(self, pak_path: str) -> None:
        with open(pak_path, "rb") as f:
            hdr = f.read(16)
            magic, maj, minv, feat, total, _ = struct.unpack("<4sBBHII", hdr)
            if magic != b"KPKA" or maj != 4:
                raise ValueError(f"Unsupported PAK header in {pak_path}: {magic} v{maj}.{minv}")
            if feat != 0:
                raise ValueError(f"Encrypted PAK TOC not supported (feat=0x{feat:x}) in {pak_path}")
            toc_bytes = f.read(total * 48)

        for i in range(total):
            h_lo, h_hi, off, csize, usize, flag, cksum = struct.unpack_from("<IIQQQQQ", toc_bytes, i * 48)
            self.entries[(h_lo, h_hi)] = PakEntry(
                pak_path=pak_path,
                hash_lower=h_lo,
                hash_upper=h_hi,
                offset=off,
                compressed_size=csize,
                uncompressed_size=usize,
                flag=flag,
                checksum=cksum,
            )

    def lookup(self, virtual_path: str) -> Optional[PakEntry]:
        return self.entries.get(hash_path(virtual_path))

    def read_entry(self, entry: PakEntry) -> bytes:
        with open(entry.pak_path, "rb") as f:
            f.seek(entry.offset)
            raw = f.read(entry.compressed_size)
        comp = entry.compression
        if comp == 0:
            return raw
        elif comp == 1:
            return zlib.decompress(raw, -15)
        elif comp == 2:
            return self._zstd.decompress(raw, max_output_size=entry.uncompressed_size)
        else:
            raise ValueError(f"Unknown compression type {comp} (flag=0x{entry.flag:x})")

    def read_file(self, virtual_path: str) -> bytes:
        entry = self.lookup(virtual_path)
        if entry is None:
            raise FileNotFoundError(virtual_path)
        return self.read_entry(entry)
