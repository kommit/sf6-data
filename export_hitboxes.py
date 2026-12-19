#!/usr/bin/env python3
"""Export Street Fighter 6 hitbox, hurtbox, pushbox, and proximity/other collision box data."""

import csv
import json
import os
import struct
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import FCHAR_BTX_PATH, FCHAR_DIR, OUTPUT_DIR, RSZ_JSON_PATH
from export_frame_data import CHAR_NAMES, GUARD_MAP, build_parser, load_btx_enums
from rsz_parser import RszParser

TID_ATTACK = 0x7401C6B2
TID_DAMAGE = 0x4F416C04
TID_PUSH = 0xF720BDD8
TID_OTHER = 0x7BF0C18F

ATTACK_CT_NAMES = {
    0: "Strike",
    1: "Projectile",
    2: "Throw",
    3: "ProxGuard",
}

# AttackCollisionKey.CollisionType -> DataList ID
ATTACK_CT_TO_DL = {
    0: 20,
    1: 21,
    2: 22,
    3: 23,
}


def load_rect_tables(fchar_path: str, parser: RszParser) -> Dict[int, Dict[int, Tuple[int, int, int, int]]]:
    """Load HitRect16 DataLists (id 20..35) -> {dl_id: {box_id: (ox, oy, sx, sy)}}."""
    with open(fchar_path, "rb") as f:
        data = f.read()
    hdr = struct.unpack_from("<I4sQ9Q4I", data, 0)
    DataIdTblOffs, DataListTblOffsOffs, dataCount = hdr[6], hdr[7], hdr[14]

    tables: Dict[int, Dict[int, Tuple[int, int, int, int]]] = {}
    for i in range(dataCount):
        did = struct.unpack_from("<I", data, DataIdTblOffs + i * 4)[0]
        if 20 <= did <= 35:
            doff = struct.unpack_from("<Q", data, DataListTblOffsOffs + i * 8)[0]
            dStart, dRSZ, dEnd, dCnt = struct.unpack_from("<QQQI", data, doff)
            if dCnt == 0:
                continue
            ids = struct.unpack_from(f"<{dCnt}I", data, dStart)
            res = parser.parse(data, dRSZ)
            tbl: Dict[int, Tuple[int, int, int, int]] = {}
            for bid, obj in zip(ids, res["objects"]):
                tbl[bid] = (obj["OffsetX"], obj["OffsetY"], obj["SizeX"], obj["SizeY"])
            tables[did] = tbl
    return tables


def resolve_box(
    dl_id: int,
    box_id: int,
    root_x: int,
    root_y: int,
    char_tables: Dict[int, Dict[int, Tuple[int, int, int, int]]],
    common_tables: Dict[int, Dict[int, Tuple[int, int, int, int]]],
) -> Optional[Dict[str, Any]]:
    if box_id < 0:
        return None
    rect = char_tables.get(dl_id, {}).get(box_id)
    if rect is None:
        rect = common_tables.get(dl_id, {}).get(box_id)
    if rect is None:
        return {"box_id": box_id, "unresolved": True, "dl_id": dl_id}
    ox, oy, sx, sy = rect
    cx = ox + root_x
    cy = oy + root_y
    return {
        "box_id": box_id,
        "cx": cx,
        "cy": cy,
        "hw": sx,
        "hh": sy,
        "x1": cx - sx,
        "y1": cy - sy,
        "x2": cx + sx,
        "y2": cy + sy,
    }


def extract_key_ranges(data: bytes, oStart: int, oRSZ: int, key_cnt: int, first_s: int, first_e: int, n_objs: int) -> List[Tuple[int, int]]:
    if key_cnt > 1 and oStart < oRSZ and (oRSZ - oStart) >= key_cnt * 8:
        return [struct.unpack_from("<ii", data, oStart + k * 8) for k in range(key_cnt)]
    return [(first_s, first_e)] * n_objs


def export_character_hitboxes(
    fchar_path: str,
    parser: RszParser,
    common_tables: Dict[int, Dict[int, Tuple[int, int, int, int]]],
    action_names: Dict[int, str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    with open(fchar_path, "rb") as f:
        data = f.read()

    char_tables = load_rect_tables(fchar_path, parser)

    hdr = struct.unpack_from("<I4sQ9Q4I", data, 0)
    actionListTblOffs, _ = struct.unpack_from("<QQ", data, hdr[5])
    actionListOffset, _actionRSZ, _dataIdTblOffset, actionListCount, _objCnt = struct.unpack_from(
        "<QQQII", data, actionListTblOffs
    )

    actions_out: List[Dict[str, Any]] = []
    csv_rows: List[Dict[str, Any]] = []

    for o in range(actionListCount):
        act_off = struct.unpack_from("<Q", data, actionListOffset + o * 8)[0]
        dataStartOffs, RSZOffs, RSZEnd, actCnt, objCnt, aid, raw_frames, _u2, _u3 = struct.unpack_from(
            "<QQQIIiiii", data, act_off
        )
        ares = parser.parse(data, RSZOffs)
        main_act = ares["objects"][0] if ares["objects"] else {}
        af = main_act.get("ActionFrame") or {}
        mgf = af.get("MarginFrame", -1)
        total_frames = mgf if mgf > 0 else raw_frames
        aname = action_names.get(aid, f"ACT_{aid}")

        hitboxes: List[Dict[str, Any]] = []
        hurtboxes: List[Dict[str, Any]] = []
        pushboxes: List[Dict[str, Any]] = []
        other_boxes: List[Dict[str, Any]] = []

        for j in range(objCnt):
            obj_off = struct.unpack_from("<Q", data, dataStartOffs + j * 8)[0]
            oStart, oRSZ, oEnd, key_cnt, _ou1, first_s, first_e = struct.unpack_from("<QQQiiii", data, obj_off)
            rmagic, rver, obj_c, inst_c, ud_c, res, inst_off, data_off, ud_off = struct.unpack_from(
                "<4sIIIIIQQQ", data, oRSZ
            )
            tid = struct.unpack_from("<I", data, oRSZ + inst_off + 8)[0] if inst_c > 1 else 0
            if tid not in (TID_ATTACK, TID_DAMAGE, TID_PUSH, TID_OTHER):
                continue

            ores = parser.parse(data, oRSZ)
            objs = ores["objects"]
            ranges = extract_key_ranges(data, oStart, oRSZ, key_cnt, first_s, first_e, len(objs))

            for k, ob in enumerate(objs):
                if not isinstance(ob, dict):
                    continue
                sf, ef = ranges[k] if k < len(ranges) else (first_s, first_e)
                rx = ob.get("STRUCT_RootOffset_X", 0)
                ry = ob.get("STRUCT_RootOffset_Y", 0)

                if tid == TID_ATTACK:
                    ct = ob.get("CollisionType", 0)
                    dl_id = ATTACK_CT_TO_DL.get(ct, 20)
                    ct_name = ATTACK_CT_NAMES.get(ct, f"Type{ct}")
                    boxes = [
                        b
                        for bid in ob.get("BoxList", [])
                        if (b := resolve_box(dl_id, bid, rx, ry, char_tables, common_tables)) is not None
                    ]
                    if not boxes:
                        continue
                    guard = GUARD_MAP.get(ob.get("GuardBit", 7), str(ob.get("GuardBit")))
                    entry = {
                        "start_frame": sf + 1,
                        "end_frame": ef,
                        "type": ct_name,
                        "hit_id": ob.get("HitID", 0),
                        "attack_data_id": ob.get("AttackDataListIndex", -1),
                        "guard": guard,
                        "boxes": boxes,
                    }
                    hitboxes.append(entry)
                    for b in boxes:
                        if not b.get("unresolved"):
                            csv_rows.append(
                                {
                                    "action_id": aid,
                                    "name": aname,
                                    "category": "Hitbox" if ct != 3 else "ProxGuard",
                                    "sub_type": ct_name,
                                    "start_frame": sf + 1,
                                    "end_frame": ef,
                                    "box_id": b["box_id"],
                                    "cx": b["cx"],
                                    "cy": b["cy"],
                                    "hw": b["hw"],
                                    "hh": b["hh"],
                                    "x1": b["x1"],
                                    "y1": b["y1"],
                                    "x2": b["x2"],
                                    "y2": b["y2"],
                                    "extra": f"hit_id={ob.get('HitID', 0)};ad={ob.get('AttackDataListIndex', -1)};guard={guard}",
                                }
                            )

                elif tid == TID_DAMAGE:
                    head = [
                        b
                        for bid in ob.get("HeadList", [])
                        if (b := resolve_box(31, bid, rx, ry, char_tables, common_tables)) is not None
                    ]
                    body = [
                        b
                        for bid in ob.get("BodyList", [])
                        if (b := resolve_box(31, bid, rx, ry, char_tables, common_tables)) is not None
                    ]
                    leg = [
                        b
                        for bid in ob.get("LegList", [])
                        if (b := resolve_box(31, bid, rx, ry, char_tables, common_tables)) is not None
                    ]
                    throw = [
                        b
                        for bid in ob.get("ThrowList", [])
                        if (b := resolve_box(30, bid, rx, ry, char_tables, common_tables)) is not None
                    ]
                    entry = {
                        "start_frame": sf + 1,
                        "end_frame": ef,
                        "collision_type": ob.get("CollisionType", 0),
                        "immune": ob.get("Immune", 0),
                        "extend": ob.get("Extend", 0),
                        "level": ob.get("Level", 0),
                        "type_flag": ob.get("TypeFlag", 0),
                        "head": head,
                        "body": body,
                        "leg": leg,
                        "throw": throw,
                    }
                    hurtboxes.append(entry)
                    extra = f"immune={ob.get('Immune', 0)};type_flag={ob.get('TypeFlag', 0)}"
                    for sub, blist in (("Head", head), ("Body", body), ("Leg", leg), ("Throw", throw)):
                        for b in blist:
                            if not b.get("unresolved"):
                                csv_rows.append(
                                    {
                                        "action_id": aid,
                                        "name": aname,
                                        "category": "Hurtbox",
                                        "sub_type": sub,
                                        "start_frame": sf + 1,
                                        "end_frame": ef,
                                        "box_id": b["box_id"],
                                        "cx": b["cx"],
                                        "cy": b["cy"],
                                        "hw": b["hw"],
                                        "hh": b["hh"],
                                        "x1": b["x1"],
                                        "y1": b["y1"],
                                        "x2": b["x2"],
                                        "y2": b["y2"],
                                        "extra": extra,
                                    }
                                )

                elif tid == TID_PUSH:
                    b = resolve_box(25, ob.get("BoxNo", -1), rx, ry, char_tables, common_tables)
                    if b is None:
                        continue
                    entry = {
                        "start_frame": sf + 1,
                        "end_frame": ef,
                        "attribute": ob.get("Attribute", 0),
                        "box": b,
                    }
                    pushboxes.append(entry)
                    if not b.get("unresolved"):
                        csv_rows.append(
                            {
                                "action_id": aid,
                                "name": aname,
                                "category": "Pushbox",
                                "sub_type": "Push",
                                "start_frame": sf + 1,
                                "end_frame": ef,
                                "box_id": b["box_id"],
                                "cx": b["cx"],
                                "cy": b["cy"],
                                "hw": b["hw"],
                                "hh": b["hh"],
                                "x1": b["x1"],
                                "y1": b["y1"],
                                "x2": b["x2"],
                                "y2": b["y2"],
                                "extra": f"attr={ob.get('Attribute', 0)}",
                            }
                        )

                elif tid == TID_OTHER:
                    ct = ob.get("CollisionType", 0)
                    boxes = [
                        b
                        for bid in ob.get("BoxList", [])
                        if (b := resolve_box(32, bid, rx, ry, char_tables, common_tables)) is not None
                    ]
                    if not boxes:
                        continue
                    other_boxes.append(
                        {
                            "start_frame": sf + 1,
                            "end_frame": ef,
                            "collision_type": ct,
                            "type_flag": ob.get("TypeFlag", 0),
                            "boxes": boxes,
                        }
                    )
                    for b in boxes:
                        if not b.get("unresolved"):
                            csv_rows.append(
                                {
                                    "action_id": aid,
                                    "name": aname,
                                    "category": "OtherBox",
                                    "sub_type": f"Type{ct}",
                                    "start_frame": sf + 1,
                                    "end_frame": ef,
                                    "box_id": b["box_id"],
                                    "cx": b["cx"],
                                    "cy": b["cy"],
                                    "hw": b["hw"],
                                    "hh": b["hh"],
                                    "x1": b["x1"],
                                    "y1": b["y1"],
                                    "x2": b["x2"],
                                    "y2": b["y2"],
                                    "extra": f"type_flag={ob.get('TypeFlag', 0)}",
                                }
                            )

        if hitboxes or hurtboxes or pushboxes or other_boxes:
            actions_out.append(
                {
                    "action_id": aid,
                    "name": aname,
                    "total_frames": total_frames if total_frames > 0 else None,
                    "hitboxes": hitboxes,
                    "hurtboxes": hurtboxes,
                    "pushboxes": pushboxes,
                    "other_boxes": other_boxes,
                }
            )

    actions_out.sort(key=lambda a: a["action_id"])
    return actions_out, csv_rows


def main() -> None:
    fchar_dir = str(FCHAR_DIR)
    out_dir = str(OUTPUT_DIR / "hitboxes")
    per_char_dir = os.path.join(out_dir, "per_character")
    os.makedirs(per_char_dir, exist_ok=True)

    parser = build_parser(str(RSZ_JSON_PATH))
    btx_enums = load_btx_enums(str(FCHAR_BTX_PATH))
    common_tables = load_rect_tables(os.path.join(fchar_dir, "esf000.fchar.18"), parser)

    csv_cols = [
        "action_id",
        "name",
        "category",
        "sub_type",
        "start_frame",
        "end_frame",
        "box_id",
        "cx",
        "cy",
        "hw",
        "hh",
        "x1",
        "y1",
        "x2",
        "y2",
        "extra",
    ]

    summary_rows = []
    for fname in sorted(os.listdir(fchar_dir)):
        if not fname.endswith(".fchar.18") or fname == "esf000.fchar.18":
            continue
        esf_id = fname.replace(".fchar.18", "")
        cname = CHAR_NAMES.get(esf_id, esf_id)
        action_names = btx_enums.get(cname, {})

        actions, csv_rows = export_character_hitboxes(
            os.path.join(fchar_dir, fname), parser, common_tables, action_names
        )

        json_path = os.path.join(per_char_dir, f"{esf_id}_{cname}_hitboxes.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "id": esf_id,
                    "name": cname,
                    "action_count": len(actions),
                    "actions": actions,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )

        csv_path = os.path.join(per_char_dir, f"{esf_id}_{cname}_hitboxes.csv")
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=csv_cols)
            w.writeheader()
            w.writerows(csv_rows)

        n_hb = sum(len(a["hitboxes"]) for a in actions)
        n_hurt = sum(len(a["hurtboxes"]) for a in actions)
        n_push = sum(len(a["pushboxes"]) for a in actions)
        summary_rows.append((esf_id, cname, len(actions), n_hb, n_hurt, n_push, len(csv_rows)))
        print(f"Exported {esf_id} ({cname:<10}): {len(actions):3d} actions | {len(csv_rows):5d} box rows")

    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Street Fighter 6 判定框数据导出汇总\n\n")
        f.write(f"共导出 **{len(summary_rows)}** 名角色的完整判定框数据（包含攻击框 `Hitbox`、受击框 `Hurtbox` [头/身/脚/投受击]、推挤框 `Pushbox`、近身防触发框 `ProxGuard` 及特殊框 `OtherBox`）。\n\n")
        f.write("## 坐标系说明\n\n")
        f.write("- 原点 `(0, 0)` 位于角色脚底地面，角色面朝 **+X（向右）**，**+Y 向上**（100 单位 ≈ 1 米）。\n")
        f.write("- 每个矩形框由中心点 `(cx, cy)` 与半宽/半高 `(hw, hh)` 定义（已叠加 `STRUCT_RootOffset_X/Y` 偏移），并已预计算边界坐标：\n")
        f.write("  - `x1 = cx - hw`, `x2 = cx + hw`\n")
        f.write("  - `y1 = cy - hh`, `y2 = cy + hh`\n")
        f.write("- `start_frame` / `end_frame` 为 1-indexed 闭区间帧号（与帧数表一致）。\n\n")
        f.write("## 角色列表\n\n")
        f.write("| 内部编号 | 角色名 | 动作数 | 攻击框轨道 | 受击框轨道 | 推挤框轨道 | CSV 总行数 | 文件 |\n")
        f.write("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |\n")
        for esf_id, cname, na, nhb, nhurt, npush, ncsv in summary_rows:
            f.write(
                f"| `{esf_id}` | {cname} | {na} | {nhb} | {nhurt} | {npush} | {ncsv} | "
                f"[CSV](per_character/{esf_id}_{cname}_hitboxes.csv) / [JSON](per_character/{esf_id}_{cname}_hitboxes.json) |\n"
            )

    print(f"\nDone! Exported {len(summary_rows)} characters to {out_dir}")


if __name__ == "__main__":
    main()
