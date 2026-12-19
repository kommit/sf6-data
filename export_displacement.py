#!/usr/bin/env python3
"""Export Street Fighter 6 per-frame displacement curves (PlaceKey) for all 32 characters."""

import csv
import glob
import json
import os
import struct
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import FCHAR_BTX_PATH, FCHAR_DIR, OUTPUT_DIR, RSZ_JSON_PATH, VIEWER_DIR
from export_frame_data import CHAR_NAMES, build_parser, load_btx_enums
from export_hitboxes import extract_key_ranges
from rsz_parser import RszParser

TID_PLACE = 0x90FABD74
FIX_SCALE = 65536.0


def export_character_displacement(
    fchar_path: str,
    parser: RszParser,
    action_names: Dict[int, str],
) -> Tuple[Dict[int, Dict[str, Any]], List[Dict[str, Any]]]:
    with open(fchar_path, "rb") as f:
        data = f.read()

    hdr = struct.unpack_from("<I4sQ9Q4I", data, 0)
    actionListTblOffs, _ = struct.unpack_from("<QQ", data, hdr[5])
    actionListOffset, _actionRSZ, _dataIdTblOffset, actionListCount, _objCnt = struct.unpack_from(
        "<QQQII", data, actionListTblOffs
    )

    actions_map: Dict[int, Dict[str, Any]] = {}
    csv_rows: List[Dict[str, Any]] = []

    for o in range(actionListCount):
        act_off = struct.unpack_from("<Q", data, actionListOffset + o * 8)[0]
        dataStartOffs, RSZOffs, RSZEnd, actCnt, objCnt, aid, raw_frames, _u2, _u3 = struct.unpack_from(
            "<QQQIIiiii", data, act_off
        )
        aname = action_names.get(aid, f"ACT_{aid}")

        # Map 1-indexed frame -> cumulative x / y displacement
        fx: Dict[int, float] = {}
        fy: Dict[int, float] = {}

        for j in range(objCnt):
            obj_off = struct.unpack_from("<Q", data, dataStartOffs + j * 8)[0]
            oStart, oRSZ, oEnd, key_cnt, _ou1, first_s, first_e = struct.unpack_from("<QQQiiii", data, obj_off)
            rmagic, rver, obj_c, inst_c, ud_c, res, inst_off, data_off, ud_off = struct.unpack_from(
                "<4sIIIIIQQQ", data, oRSZ
            )
            tid = struct.unpack_from("<I", data, oRSZ + inst_off + 8)[0] if inst_c > 1 else 0
            if tid != TID_PLACE:
                continue

            ores = parser.parse(data, oRSZ)
            objs = ores["objects"]
            ranges = extract_key_ranges(data, oStart, oRSZ, key_cnt, first_s, first_e, len(objs))

            for k, ob in enumerate(objs):
                if not isinstance(ob, dict):
                    continue
                axis = ob.get("Axis", 0)
                ratio = ob.get("Ratio", 65536) / FIX_SCALE
                pos_list = ob.get("PosList", [])
                if not pos_list:
                    continue
                sf, _ef = ranges[k] if k < len(ranges) else (first_s, first_e)
                target = fx if axis == 0 else (fy if axis == 1 else None)
                if target is None:
                    continue
                for idx, val in enumerate(pos_list):
                    frame_num = sf + 1 + idx
                    if frame_num >= 1:
                        target[frame_num] = round((val / FIX_SCALE) * ratio, 2)

        if not fx and not fy:
            continue

        max_f = max(max(fx.keys(), default=0), max(fy.keys(), default=0))
        dx_arr: List[float] = []
        dy_arr: List[float] = []
        last_x = 0.0
        last_y = 0.0
        for fnum in range(1, max_f + 1):
            if fnum in fx:
                last_x = fx[fnum]
            if fnum in fy:
                last_y = fy[fnum]
            dx_arr.append(last_x)
            dy_arr.append(last_y)

        has_move = any(v != 0.0 for v in dx_arr) or any(v != 0.0 for v in dy_arr)
        if not has_move:
            continue

        actions_map[aid] = {
            "action_id": aid,
            "name": aname,
            "frames": max_f,
            "min_dx": min(dx_arr),
            "max_dx": max(dx_arr),
            "final_dx": dx_arr[-1],
            "max_dy": max(dy_arr),
            "dx": dx_arr,
            "dy": dy_arr,
        }

        prev_x = 0.0
        prev_y = 0.0
        for fnum in range(1, max_f + 1):
            cx = dx_arr[fnum - 1]
            cy = dy_arr[fnum - 1]
            csv_rows.append(
                {
                    "action_id": aid,
                    "name": aname,
                    "frame": fnum,
                    "dx": cx,
                    "dy": cy,
                    "vx": round(cx - prev_x, 2),
                    "vy": round(cy - prev_y, 2),
                }
            )
            prev_x, prev_y = cx, cy

    return actions_map, csv_rows


def main() -> None:
    fchar_dir = str(FCHAR_DIR)
    out_dir = str(OUTPUT_DIR / "displacement")
    per_char_dir = os.path.join(out_dir, "per_character")
    os.makedirs(per_char_dir, exist_ok=True)

    parser = build_parser(str(RSZ_JSON_PATH))
    btx_enums = load_btx_enums(str(FCHAR_BTX_PATH))

    summary_rows = []
    manifest_entries = []

    for fname in sorted(os.listdir(fchar_dir)):
        if not fname.endswith(".fchar.18") or fname == "esf000.fchar.18":
            continue
        esf_id = fname.replace(".fchar.18", "")
        cname = CHAR_NAMES.get(esf_id, esf_id)
        action_names = btx_enums.get(cname, {})

        actions_map, csv_rows = export_character_displacement(
            os.path.join(fchar_dir, fname), parser, action_names
        )

        json_out = os.path.join(per_char_dir, f"{esf_id}_{cname}_displacement.json")
        with open(json_out, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "id": esf_id,
                    "name": cname,
                    "moving_action_count": len(actions_map),
                    "actions": [actions_map[k] for k in sorted(actions_map.keys())],
                },
                f,
                indent=2,
                ensure_ascii=False,
            )

        csv_out = os.path.join(per_char_dir, f"{esf_id}_{cname}_displacement.csv")
        with open(csv_out, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["action_id", "name", "frame", "dx", "dy", "vx", "vy"])
            w.writeheader()
            w.writerows(csv_rows)

        summary_rows.append((esf_id, cname, len(actions_map), len(csv_rows)))
        manifest_entries.append(
            {
                "id": esf_id,
                "name": cname,
                "hitbox_url": f"../output/hitboxes/per_character/{esf_id}_{cname}_hitboxes.json",
                "framedata_url": f"../output/frame_data/per_character/{esf_id}_{cname}.json",
                "displacement_url": f"../output/displacement/per_character/{esf_id}_{cname}_displacement.json",
            }
        )
        print(f"Exported {esf_id} ({cname:<10}): {len(actions_map):3d} moving actions | {len(csv_rows):5d} frame rows")

    # Update viewer/manifest.json
    with open(VIEWER_DIR / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest_entries, f, indent=2, ensure_ascii=False)

    # Write README.md
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8") as f:
        f.write("# Street Fighter 6 招式位移曲线（PlaceKey）导出汇总\n\n")
        f.write(f"共导出 **{len(summary_rows)}** 名角色的 `CharacterAsset.PlaceKey` 逐帧位移曲线（已从 Q16.16 定点数换算为与判定框一致的世界单位，100 单位 ≈ 1 米）。\n\n")
        f.write("- `dx` / `dy`：相对动作起始原点的累计位移（+X 向前，+Y 向上）。\n")
        f.write("- `vx` / `vy`：单帧瞬时位移速度（`当前帧 - 上一帧`）。\n\n")
        f.write("| 内部编号 | 角色名 | 含位移的动作数 | CSV 总行数 | 文件 |\n")
        f.write("| :--- | :--- | ---: | ---: | :--- |\n")
        for esf_id, cname, na, ncsv in summary_rows:
            f.write(
                f"| `{esf_id}` | {cname} | {na} | {ncsv} | "
                f"[CSV](per_character/{esf_id}_{cname}_displacement.csv) / [JSON](per_character/{esf_id}_{cname}_displacement.json) |\n"
            )

    print(f"\nDone! Exported {len(summary_rows)} characters to {out_dir}")


if __name__ == "__main__":
    main()
