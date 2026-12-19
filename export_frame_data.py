#!/usr/bin/env python3
"""Export Street Fighter 6 frame data tables from extracted .fchar.18 files."""

import csv
import json
import os
import re
import struct
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import FCHAR_BTX_PATH, FCHAR_DIR, OUTPUT_DIR, RSZ_JSON_PATH
from rsz_parser import RszParser, RszTypeDB

# Official SF6 esf ID -> Character Name mapping
CHAR_NAMES: Dict[str, str] = {
    "esf001": "Ryu",
    "esf002": "Luke",
    "esf003": "Kimberly",
    "esf004": "ChunLi",
    "esf005": "Manon",
    "esf006": "Zangief",
    "esf007": "JP",
    "esf008": "Dhalsim",
    "esf009": "Cammy",
    "esf010": "Ken",
    "esf011": "DeeJay",
    "esf012": "Lily",
    "esf013": "AKI",
    "esf014": "Rashid",
    "esf015": "Blanka",
    "esf016": "Juri",
    "esf017": "Marisa",
    "esf018": "Guile",
    "esf019": "Ed",
    "esf020": "EHonda",
    "esf021": "Jamie",
    "esf022": "Akuma",
    "esf025": "Sagat",
    "esf026": "MBison",
    "esf027": "Terry",
    "esf028": "Mai",
    "esf029": "Elena",
    "esf030": "CViper",
    "esf031": "Alex",
    "esf032": "Ingrid",
    "esf033": "esf033",
    "esf034": "esf034",
}

GUARD_MAP = {
    7: "Mid",
    6: "Low",
    5: "High",
    4: "LowOnly",
    3: "Mid",
    2: "Low",
    1: "High",
    0: "Unblockable",
}

COLLISION_TYPE_MAP = {
    0: "Strike",
    1: "Projectile",
    2: "Throw",
}

ATTACK_COLLISION_KEY_TID = 0x7401C6B2


def load_btx_enums(btx_path: str) -> Dict[str, Dict[int, str]]:
    """Parse action ID -> move name enums from SF6_fchar.btx."""
    if not os.path.exists(btx_path):
        return {}
    with open(btx_path, "r", encoding="utf-8", errors="ignore") as f:
        txt = f.read()
    enums: Dict[str, Dict[int, str]] = {}
    for ename, body in re.findall(r"enum\s+(\w+)\s*\{(.*?)\};", txt, re.S):
        mapping: Dict[int, str] = {}
        prefix = ename + "_"
        for mname, val in re.findall(r"(\w+)\s*=\s*(-?\d+)", body):
            clean = mname[len(prefix):] if mname.startswith(prefix) else mname
            mapping[int(val)] = clean
        enums[ename] = mapping
    return enums


def build_parser(rsz_json_path: str) -> RszParser:
    db = RszTypeDB(rsz_json_path)
    # Patch CharacterAsset.AttackCollisionKey (crc 0x0bd4cf65):
    # Current SF6 builds have one extra 4-byte field immediately after _ValidStyle.
    atk_def = db.get(ATTACK_COLLISION_KEY_TID)
    if atk_def:
        fields = atk_def["fields"]
        if not any(fl["name"] == "UnknownNewU32" for fl in fields):
            for idx, fl in enumerate(fields):
                if fl["name"] == "_ValidStyle":
                    fields.insert(
                        idx + 1,
                        {
                            "name": "UnknownNewU32",
                            "type": "U32",
                            "size": 4,
                            "align": 4,
                            "array": False,
                            "native": True,
                        },
                    )
                    break
    return RszParser(db)


def parse_fchar_frame_data(
    fchar_path: str,
    parser: RszParser,
    action_names: Dict[int, str],
) -> List[Dict[str, Any]]:
    with open(fchar_path, "rb") as f:
        data = f.read()

    hdr = struct.unpack_from("<I4sQ9Q4I", data, 0)
    actionListTblOffsOffs = hdr[5]
    DataIdTblOffs = hdr[6]
    DataListTblOffsOffs = hdr[7]
    dataCount = hdr[14]

    # 1. Load DataList id=0 (CharacterAsset.AttackDataBase)
    ad_map: Dict[int, dict] = {}
    for i in range(dataCount):
        did = struct.unpack_from("<I", data, DataIdTblOffs + i * 4)[0]
        if did == 0:
            doff = struct.unpack_from("<Q", data, DataListTblOffsOffs + i * 8)[0]
            dStart, dRSZ, dEnd, dCnt = struct.unpack_from("<QQQI", data, doff)
            if dCnt > 0:
                ids = struct.unpack_from(f"<{dCnt}I", data, dStart)
                res = parser.parse(data, dRSZ)
                ad_map = dict(zip(ids, res["objects"]))
            break

    # 2. Walk ActionListTable
    actionListTblOffs, _ = struct.unpack_from("<QQ", data, actionListTblOffsOffs)
    actionListOffset, _actionRSZ, _dataIdTblOffset, actionListCount, _objCnt = struct.unpack_from(
        "<QQQII", data, actionListTblOffs
    )

    moves: List[Dict[str, Any]] = []
    for o in range(actionListCount):
        act_off = struct.unpack_from("<Q", data, actionListOffset + o * 8)[0]
        dataStartOffs, RSZOffs, RSZEnd, actCnt, objCnt, aid, raw_frames, _u2, _u3 = struct.unpack_from(
            "<QQQIIiiii", data, act_off
        )
        ares = parser.parse(data, RSZOffs)
        main_act = ares["objects"][0] if ares["objects"] else {}
        af = main_act.get("ActionFrame") or {}
        combo_info = main_act.get("Combo") or {}

        main_frame = af.get("MainFrame", -1)
        follow_frame = af.get("FollowFrame", -1)
        margin_frame = af.get("MarginFrame", -1)
        total_frames = margin_frame if margin_frame > 0 else raw_frames

        # Collect AttackCollisionKey tracks
        hit_entries: List[Dict[str, Any]] = []
        for j in range(objCnt):
            obj_off = struct.unpack_from("<Q", data, dataStartOffs + j * 8)[0]
            oStart, oRSZ, oEnd, key_cnt, _ou1, first_s, first_e = struct.unpack_from("<QQQiiii", data, obj_off)
            rmagic, rver, obj_c, inst_c, ud_c, res, inst_off, data_off, ud_off = struct.unpack_from(
                "<4sIIIIIQQQ", data, oRSZ
            )
            tid = struct.unpack_from("<I", data, oRSZ + inst_off + 8)[0] if inst_c > 1 else 0
            if tid != ATTACK_COLLISION_KEY_TID:
                continue

            ores = parser.parse(data, oRSZ)
            objs = ores["objects"]

            # Frame ranges for each key in this track
            frame_ranges: List[Tuple[int, int]] = []
            if key_cnt > 1 and oStart < oRSZ and (oRSZ - oStart) >= key_cnt * 8:
                for k in range(key_cnt):
                    ks, ke = struct.unpack_from("<ii", data, oStart + k * 8)
                    frame_ranges.append((ks, ke))
            else:
                frame_ranges = [(first_s, first_e)] * len(objs)

            for k, ob in enumerate(objs):
                if not isinstance(ob, dict):
                    continue
                ctype = ob.get("CollisionType", -1)
                if ctype not in COLLISION_TYPE_MAP:
                    continue  # skip proximity guard (3) etc.

                sf, ef = frame_ranges[k] if k < len(frame_ranges) else (first_s, first_e)
                ad_idx = ob.get("AttackDataListIndex", -1)
                ad = ad_map.get(ad_idx)

                dmg = None
                sa_hit = sa_blk = None
                drive_hit = drive_blk_self = None
                drive_blk_opp = drive_pc_opp = None
                hitstun = blockstun = hitstop = None
                is_kd = False
                on_hit_adv = on_blk_adv = None

                if ad and isinstance(ad.get("Root"), dict):
                    root = ad["Root"]
                    g_hit = next((g for g in root.get("_CommonGauges", []) if g.get("IndexID") == 0), None)
                    g_blk = next((g for g in root.get("_CommonGauges", []) if g.get("IndexID") == 4), None)
                    if g_hit:
                        dmg = g_hit.get("DamageValue")
                        sa_hit = g_hit.get("GaugeOwner")
                        drive_hit = g_hit.get("FocusOwner")
                    if g_blk:
                        sa_blk = g_blk.get("GaugeOwner")
                        drive_blk_self = g_blk.get("FocusOwner")

                    gex_pc = next((g for g in root.get("_CommonGaugeExs", []) if g.get("IndexID") == 3), None)
                    gex_blk = next((g for g in root.get("_CommonGaugeExs", []) if g.get("IndexID") == 4), None)
                    if gex_pc:
                        drive_pc_opp = gex_pc.get("FocusTarget0")
                    if gex_blk:
                        drive_blk_opp = gex_blk.get("FocusTarget0")

                    b_hit = next((b for b in root.get("_CommonBehaviors", []) if b.get("IndexID") == 0), None)
                    b_blk = next((b for b in root.get("_CommonBehaviors", []) if b.get("IndexID") == 4), None)
                    if b_hit:
                        hitstun = b_hit.get("Time")
                        is_kd = b_hit.get("Category0") == 2
                    if b_blk:
                        blockstun = b_blk.get("Time")

                    t0 = next((t for t in root.get("_CommonTimers", []) if t.get("IndexID") == 0), None)
                    if t0:
                        hitstop = t0.get("HitStopOwner")

                    if total_frames > 0 and sf >= 0:
                        rem = total_frames - sf
                        if hitstun is not None:
                            on_hit_adv = hitstun - rem
                        if blockstun is not None:
                            on_blk_adv = blockstun - rem

                hit_entries.append(
                    {
                        "hit_id": ob.get("HitID", 0),
                        "type": COLLISION_TYPE_MAP[ctype],
                        "start_frame": sf + 1,
                        "end_frame": ef,
                        "active_frames": max(0, ef - sf),
                        "guard": GUARD_MAP.get(ob.get("GuardBit", 7), str(ob.get("GuardBit"))),
                        "attack_data_id": ad_idx,
                        "damage": dmg,
                        "hitstun": hitstun,
                        "blockstun": blockstun,
                        "hitstop": hitstop,
                        "knockdown": is_kd,
                        "on_hit": on_hit_adv,
                        "on_block": on_blk_adv,
                        "sa_gain_hit": sa_hit,
                        "sa_gain_block": sa_blk,
                        "drive_gain_hit": drive_hit,
                        "drive_drain_block": drive_blk_opp,
                        "drive_drain_pc": drive_pc_opp,
                    }
                )

        if not hit_entries:
            continue

        # Sort hits by start_frame, then hit_id
        hit_entries.sort(key=lambda h: (h["start_frame"], h["end_frame"], h["hit_id"]))

        # Deduplicate identical (hit_id, start_frame, end_frame, attack_data_id)
        dedup_hits = []
        seen_keys = set()
        for h in hit_entries:
            key = (h["hit_id"], h["start_frame"], h["end_frame"], h["attack_data_id"], h["type"])
            if key not in seen_keys:
                seen_keys.add(key)
                dedup_hits.append(h)

        # Merge contiguous frames with same (hit_id, attack_data_id, type)
        merged_hits: List[Dict[str, Any]] = []
        for h in dedup_hits:
            if (
                merged_hits
                and merged_hits[-1]["hit_id"] == h["hit_id"]
                and merged_hits[-1]["attack_data_id"] == h["attack_data_id"]
                and merged_hits[-1]["type"] == h["type"]
                and merged_hits[-1]["end_frame"] >= h["start_frame"] - 1
            ):
                merged_hits[-1]["end_frame"] = max(merged_hits[-1]["end_frame"], h["end_frame"])
                merged_hits[-1]["active_frames"] = (
                    merged_hits[-1]["end_frame"] - merged_hits[-1]["start_frame"] + 1
                )
            else:
                merged_hits.append(dict(h))

        first_hit = merged_hits[0]
        last_hit = merged_hits[-1]
        startup = first_hit["start_frame"]
        active_span = f"{first_hit['start_frame']}-{last_hit['end_frame']}"
        total_active = sum(h["active_frames"] for h in merged_hits)
        recovery = (total_frames - last_hit["end_frame"]) if total_frames > 0 else None

        # Summary on-hit / on-block (from last hit for multi-hit, or first hit)
        ref_hit = last_hit
        on_hit_str = "KD" if ref_hit["knockdown"] else (f"{ref_hit['on_hit']:+d}" if ref_hit["on_hit"] is not None else "")
        on_blk_str = f"{ref_hit['on_block']:+d}" if ref_hit["on_block"] is not None else ""

        # Total damage across distinct hit_ids
        seen_hids = set()
        total_dmg = 0
        has_dmg = False
        for h in merged_hits:
            if h["hit_id"] not in seen_hids and h["damage"] is not None:
                seen_hids.add(h["hit_id"])
                total_dmg += h["damage"]
                has_dmg = True

        moves.append(
            {
                "action_id": aid,
                "name": action_names.get(aid, f"ACT_{aid}"),
                "type": first_hit["type"],
                "startup": startup,
                "active_span": active_span,
                "active_frames": total_active,
                "recovery": recovery,
                "total_frames": total_frames if total_frames > 0 else None,
                "damage": total_dmg if has_dmg else None,
                "on_hit": on_hit_str,
                "on_block": on_blk_str,
                "guard": first_hit["guard"],
                "hitstop": first_hit["hitstop"],
                "start_scaling": combo_info.get("_StartScaling"),
                "combo_scaling": combo_info.get("ComboScaling"),
                "drive_gain_hit": first_hit["drive_gain_hit"],
                "drive_drain_block": first_hit["drive_drain_block"],
                "sa_gain_hit": first_hit["sa_gain_hit"],
                "hits": merged_hits,
            }
        )

    moves.sort(key=lambda m: m["action_id"])
    return moves


def main() -> None:
    fchar_dir = str(FCHAR_DIR)
    out_dir = str(OUTPUT_DIR / "frame_data")
    per_char_dir = os.path.join(out_dir, "per_character")
    os.makedirs(per_char_dir, exist_ok=True)

    parser = build_parser(str(RSZ_JSON_PATH))
    btx_enums = load_btx_enums(str(FCHAR_BTX_PATH))

    all_data: Dict[str, Any] = {}
    summary_rows = []

    for fname in sorted(os.listdir(fchar_dir)):
        if not fname.endswith(".fchar.18") or fname == "esf000.fchar.18":
            continue
        esf_id = fname.replace(".fchar.18", "")
        cname = CHAR_NAMES.get(esf_id, esf_id)
        action_names = btx_enums.get(cname, {})

        fchar_path = os.path.join(fchar_dir, fname)
        moves = parse_fchar_frame_data(fchar_path, parser, action_names)
        all_data[esf_id] = {
            "id": esf_id,
            "name": cname,
            "move_count": len(moves),
            "moves": moves,
        }

        # Write per-character JSON
        json_out = os.path.join(per_char_dir, f"{esf_id}_{cname}.json")
        with open(json_out, "w", encoding="utf-8") as f:
            json.dump(all_data[esf_id], f, indent=2, ensure_ascii=False)

        # Write per-character CSV
        csv_out = os.path.join(per_char_dir, f"{esf_id}_{cname}.csv")
        csv_cols = [
            "action_id",
            "name",
            "type",
            "startup",
            "active_span",
            "active_frames",
            "recovery",
            "total_frames",
            "damage",
            "on_hit",
            "on_block",
            "guard",
            "hitstop",
            "start_scaling",
            "drive_gain_hit",
            "drive_drain_block",
            "sa_gain_hit",
        ]
        with open(csv_out, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=csv_cols, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(moves)

        summary_rows.append((esf_id, cname, len(moves), bool(action_names)))
        print(f"Exported {esf_id} ({cname:<10}): {len(moves):3d} attack actions")

    # Write combined JSON
    with open(os.path.join(out_dir, "all_characters.json"), "w", encoding="utf-8") as f:
        json.dump(all_data, f, indent=2, ensure_ascii=False)

    # Write summary markdown
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Street Fighter 6 帧数表导出汇总\n\n")
        f.write(f"共导出 **{len(summary_rows)}** 名角色的战斗动作帧数数据（数据直接提取自本地 `.pak` 内的 `.fchar.18` 文件，已合并 `pdlc` 补丁包）。\n\n")
        f.write("| 内部编号 | 角色名 | 导出攻击动作数 | 动作名枚举 | 文件 |\n")
        f.write("| :--- | :--- | ---: | :---: | :--- |\n")
        for esf_id, cname, cnt, has_enum in summary_rows:
            enum_tag = "已映射" if has_enum else "ActionID"
            f.write(
                f"| `{esf_id}` | {cname} | {cnt} | {enum_tag} | "
                f"[CSV](per_character/{esf_id}_{cname}.csv) / [JSON](per_character/{esf_id}_{cname}.json) |\n"
            )

    print(f"\nDone! Exported {len(summary_rows)} characters to {out_dir}")


if __name__ == "__main__":
    main()
