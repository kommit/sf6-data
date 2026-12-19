#!/usr/bin/env python3
"""RE Engine RSZ v16 binary deserializer using rszsf6.json."""

import json
import struct
from typing import Any, Dict, List, Optional, Tuple


class RszTypeDB:
    def __init__(self, json_path: str):
        with open(json_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        self.types: Dict[int, dict] = {}
        for k, v in raw.items():
            try:
                tid = int(k, 16)
            except ValueError:
                continue
            self.types[tid] = v

    def get(self, type_id: int) -> Optional[dict]:
        return self.types.get(type_id)


def _align(pos: int, align: int) -> int:
    if align <= 1:
        return pos
    rem = pos % align
    return pos if rem == 0 else pos + (align - rem)


class RszParser:
    def __init__(self, db: RszTypeDB):
        self.db = db

    def parse(self, buf: bytes, base_offset: int = 0) -> Dict[str, Any]:
        magic, ver, obj_cnt, inst_cnt, ud_cnt, _res, inst_off, data_off, ud_off = struct.unpack_from(
            "<4sIIIIIQQQ", buf, base_offset
        )
        if magic != b"RSZ\x00":
            raise ValueError(f"Bad RSZ magic at 0x{base_offset:x}: {magic!r}")

        obj_indices = list(struct.unpack_from(f"<{obj_cnt}I", buf, base_offset + 48))

        inst_infos: List[Tuple[int, int]] = []
        pos = base_offset + inst_off
        for _ in range(inst_cnt):
            tid, crc = struct.unpack_from("<II", buf, pos)
            inst_infos.append((tid, crc))
            pos += 8

        ud_instances = set()
        if ud_cnt > 0:
            upos = base_offset + ud_off
            for _ in range(ud_cnt):
                uid, uhash, upath_off = struct.unpack_from("<IIQ", buf, upos)
                ud_instances.add(uid)
                upos += 16

        instances: List[Any] = [None] * inst_cnt
        cursor = base_offset + data_off

        for idx in range(1, inst_cnt):
            tid, crc = inst_infos[idx]
            if idx in ud_instances:
                tdef = self.db.get(tid)
                instances[idx] = {"$userdata": True, "$type": tdef["name"] if tdef else hex(tid)}
                continue

            tdef = self.db.get(tid)
            if tdef is None:
                raise KeyError(f"Unknown RSZ type_id 0x{tid:08x} (crc=0x{crc:08x}) at inst {idx}, cursor 0x{cursor:x}")

            obj: Dict[str, Any] = {"$type": tdef["name"]}
            for field in tdef.get("fields", []):
                fname = field["name"]
                ftype = field["type"]
                fsize = field["size"]
                falign = field["align"]
                is_array = field.get("array", False)

                if is_array:
                    cursor = _align(cursor, 4)
                    count = struct.unpack_from("<I", buf, cursor)[0]
                    cursor += 4
                    arr = []
                    for _ in range(count):
                        val, cursor = self._read_value(buf, cursor, ftype, fsize, falign, instances)
                        arr.append(val)
                    obj[fname] = arr
                else:
                    val, cursor = self._read_value(buf, cursor, ftype, fsize, falign, instances)
                    obj[fname] = val

            instances[idx] = obj

        # Resolve object references
        root_objects = [instances[i] if 0 <= i < inst_cnt else None for i in obj_indices]
        return {
            "version": ver,
            "object_indices": obj_indices,
            "instances": instances,
            "objects": root_objects,
            "end_offset": cursor,
        }

    def _read_value(
        self, buf: bytes, cursor: int, ftype: str, fsize: int, falign: int, instances: List[Any]
    ) -> Tuple[Any, int]:
        if ftype in ("String", "Resource", "RuntimeType"):
            cursor = _align(cursor, 4)
            nchars = struct.unpack_from("<I", buf, cursor)[0]
            cursor += 4
            if ftype == "RuntimeType":
                raw = buf[cursor : cursor + nchars]
                cursor += nchars
                return raw.rstrip(b"\x00").decode("utf-8", errors="replace"), cursor
            raw = buf[cursor : cursor + nchars * 2]
            cursor += nchars * 2
            return raw.decode("utf-16-le", errors="replace").rstrip("\x00"), cursor

        if ftype == "Object" or ftype == "UserData":
            cursor = _align(cursor, 4)
            ref = struct.unpack_from("<i", buf, cursor)[0]
            cursor += 4
            if 0 < ref < len(instances) and instances[ref] is not None:
                return instances[ref], cursor
            return {"$ref": ref} if ref > 0 else None, cursor

        cursor = _align(cursor, falign)
        if ftype == "Bool":
            return bool(buf[cursor]), cursor + 1
        if ftype == "S8":
            return struct.unpack_from("<b", buf, cursor)[0], cursor + 1
        if ftype == "U8":
            return buf[cursor], cursor + 1
        if ftype == "S16":
            return struct.unpack_from("<h", buf, cursor)[0], cursor + 2
        if ftype == "U16":
            return struct.unpack_from("<H", buf, cursor)[0], cursor + 2
        if ftype == "S32":
            return struct.unpack_from("<i", buf, cursor)[0], cursor + 4
        if ftype == "U32":
            return struct.unpack_from("<I", buf, cursor)[0], cursor + 4
        if ftype == "S64":
            return struct.unpack_from("<q", buf, cursor)[0], cursor + 8
        if ftype == "U64":
            return struct.unpack_from("<Q", buf, cursor)[0], cursor + 8
        if ftype == "F32":
            return struct.unpack_from("<f", buf, cursor)[0], cursor + 4
        if ftype == "F64":
            return struct.unpack_from("<d", buf, cursor)[0], cursor + 8
        if ftype in ("Vec2", "Float2", "Point", "Range"):
            return list(struct.unpack_from("<2f", buf, cursor)), cursor + fsize
        if ftype in ("Vec3", "Float3"):
            return list(struct.unpack_from("<3f", buf, cursor)), cursor + fsize
        if ftype in ("Vec4", "Float4", "Quaternion", "Rect"):
            return list(struct.unpack_from("<4f", buf, cursor)), cursor + fsize
        if ftype in ("Int2", "RangeI"):
            return list(struct.unpack_from("<2i", buf, cursor)), cursor + fsize
        if ftype == "Int3":
            return list(struct.unpack_from("<3i", buf, cursor)), cursor + fsize
        if ftype == "Int4":
            return list(struct.unpack_from("<4i", buf, cursor)), cursor + fsize
        if ftype == "Color":
            return list(struct.unpack_from("<4B", buf, cursor)), cursor + 4
        if ftype == "Guid" or ftype == "GameObjectRef":
            raw = buf[cursor : cursor + 16]
            return raw.hex(), cursor + fsize
        if ftype == "Data" or fsize > 0:
            raw = buf[cursor : cursor + fsize]
            if fsize == 4:
                return struct.unpack("<i", raw)[0], cursor + 4
            if fsize == 2:
                return struct.unpack("<h", raw)[0], cursor + 2
            if fsize == 1:
                return raw[0], cursor + 1
            return raw.hex(), cursor + fsize
        raise ValueError(f"Unhandled RSZ type {ftype} size={fsize} align={falign}")
