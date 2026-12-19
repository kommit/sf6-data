#!/usr/bin/env python3
"""Minimal RE Engine GMSG v21 (.msg.21) localization parser."""

import struct
from typing import Dict, Tuple

MSG_XOR_KEY = bytes(
    [0xCF, 0xCE, 0xFB, 0xF8, 0xEC, 0x0A, 0x33, 0x66, 0x93, 0xA9, 0x1D, 0x93, 0x50, 0x39, 0x5F, 0x09]
)

LANG_JA = 0
LANG_EN = 1
LANG_ZH_CN = 13


def parse_msg_21(path: str) -> Dict[str, Dict[str, str]]:
    """Parse a .msg.21 file and return {guid_hex: {'key': ..., 'en': ..., 'zh': ..., 'ja': ...}}."""
    with open(path, "rb") as f:
        data = f.read()

    ver, magic, _hdr_off, entry_cnt, _attr_cnt, lang_cnt = struct.unpack_from("<I4sQIII", data, 0)
    if magic != b"GMSG":
        raise ValueError(f"Not a GMSG file: {magic!r}")
    data_off = struct.unpack_from("<Q", data, 32)[0]

    enc = data[data_off:]
    dec = bytearray(len(enc))
    prev = 0
    for i, b in enumerate(enc):
        dec[i] = b ^ prev ^ MSG_XOR_KEY[i & 15]
        prev = b

    def read_wstr(abs_off: int) -> str:
        rel = abs_off - data_off
        if rel < 0 or rel >= len(dec):
            return ""
        end = rel
        while end + 1 < len(dec) and (dec[end] != 0 or dec[end + 1] != 0):
            end += 2
        return dec[rel:end].decode("utf-16-le", errors="replace")

    entry_offs = struct.unpack_from(f"<{entry_cnt}Q", data, 72)
    out: Dict[str, Dict[str, str]] = {}
    for eo in entry_offs:
        guid = data[eo : eo + 16].hex()
        _unk1, _h, name_off, _attr_off = struct.unpack_from("<IIQQ", data, eo + 16)
        str_offs = struct.unpack_from(f"<{lang_cnt}Q", data, eo + 40)
        out[guid] = {
            "key": read_wstr(name_off),
            "ja": read_wstr(str_offs[LANG_JA]) if lang_cnt > LANG_JA else "",
            "en": read_wstr(str_offs[LANG_EN]) if lang_cnt > LANG_EN else "",
            "zh": read_wstr(str_offs[LANG_ZH_CN]) if lang_cnt > LANG_ZH_CN else "",
        }
    return out
