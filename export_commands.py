#!/usr/bin/env python3
"""Infer official Chinese/English move names and input commands for all 32 SF6 characters."""

import json
import os
import re
import struct
import sys
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import EXTRACTED_DIR, FCHAR_BTX_PATH, FCHAR_DIR, OUTPUT_DIR, RSZ_JSON_PATH, VIEWER_DIR
from export_frame_data import CHAR_NAMES, build_parser, load_btx_enums
from msg_parser import parse_msg_21
from rsz_parser import RszParser

TID_TRIGGER_INPUT = 0xFC716B3F

DIR_BITS = {
    0: "",
    1: "8",
    2: "2",
    4: "4",
    8: "6",
    5: "7",
    9: "9",
    6: "1",
    10: "3",
}

BTN_MAP = {
    0x0010: ("LP", "P", "轻"),
    0x0020: ("MP", "P", "中"),
    0x0040: ("HP", "P", "重"),
    0x0070: ("PP", "P", "OD"),
    0x0080: ("LK", "K", "轻"),
    0x0100: ("MK", "K", "中"),
    0x0200: ("HK", "K", "重"),
    0x0380: ("KK", "K", "OD"),
    0x0090: ("LP+LK", "Throw", ""),
    0x0120: ("MP+MK", "Parry", ""),
    0x0240: ("HP+HK", "DI", ""),
    0x0030: ("LP+MP", "P", "OD"),
    0x0050: ("LP+HP", "P", "OD"),
    0x0060: ("MP+HP", "P", "OD"),
    0x0180: ("LK+MK", "K", "OD"),
    0x0280: ("LK+HK", "K", "OD"),
    0x0300: ("MK+HK", "K", "OD"),
}

NORMAL_ZH_NAMES = {
    "5LP": "立轻拳", "5MP": "立中拳", "5HP": "立重拳",
    "5LK": "立轻脚", "5MK": "立中脚", "5HK": "立重脚",
    "2LP": "蹲轻拳", "2MP": "蹲中拳", "2HP": "蹲重拳",
    "2LK": "蹲轻脚", "2MK": "蹲中脚", "2HK": "蹲重脚",
    "j.LP": "跳轻拳", "j.MP": "跳中拳", "j.HP": "跳重拳",
    "j.LK": "跳轻脚", "j.MK": "跳中脚", "j.HK": "跳重脚",
}

# Canonicalize raw CommandParamSub motion strings to standard fighting-game notation
MOTION_CANON = {
    "236": "236",
    "214": "214",
    "626": "623",
    "623": "623",
    "421": "421",
    "424": "421",
    "632": "632",
    "412": "412",
    "66": "66",
    "44": "44",
    "22": "22",
    "88": "88",
    "46": "[4]6",
    "28": "[2]8",
    "436": "41236",
    "4236": "41236",
    "6314": "63214",
    "63214": "63214",
    "23626": "236236",
    "236236": "236236",
    "21424": "214214",
    "214214": "214214",
    "621624": "[4]646",
    "4646": "[4]646",
}

COMMON_CMD_FALLBACK = {
    1: "236",
    2: "214",
    3: "623",
    4: "421",
    7: "66",
    8: "44",
    9: "22",
    11: "[4]6",
    12: "[2]8",
    13: "41236",
    14: "63214",
    17: "360",
    18: "360",
    19: "720",
    20: "720",
    21: "41236",
    23: "236236",
    24: "214214",
    25: "[4]646",
    26: "236236",
    27: "214214",
}


def build_command_parser() -> RszParser:
    parser = build_parser(str(RSZ_JSON_PATH))
    ti = parser.db.get(TID_TRIGGER_INPUT)
    if ti and not any(fl["name"] == "UnknownNewU8" for fl in ti["fields"]):
        ti["fields"].append(
            {"name": "UnknownNewU8", "type": "U8", "size": 1, "align": 1, "array": False, "native": True}
        )
    return parser


def load_motion_table(fchar_path: str, parser: RszParser) -> Dict[int, str]:
    """Decode DataList[2] (CommandParamSub) into {cmd_id: notation}."""
    with open(fchar_path, "rb") as f:
        data = f.read()
    hdr = struct.unpack_from("<I4sQ9Q4I", data, 0)
    DataIdTblOffs, DataListTblOffsOffs, dataCount = hdr[6], hdr[7], hdr[14]
    out: Dict[int, str] = {}
    for i in range(dataCount):
        did = struct.unpack_from("<I", data, DataIdTblOffs + i * 4)[0]
        if did != 2:
            continue
        doff = struct.unpack_from("<Q", data, DataListTblOffsOffs + i * 8)[0]
        dStart, dRSZ, dEnd, dCnt = struct.unpack_from("<QQQI", data, doff)
        if dCnt == 0:
            continue
        ids = struct.unpack_from(f"<{dCnt}I", data, dStart)
        res = parser.parse(data, dRSZ)
        for cid, obj in zip(ids, res["objects"]):
            cmds = obj.get("Commands", [])
            subs = cmds[0].get("CommandSub", []) if cmds else []
            seq = []
            has_charge = False
            for s in subs:
                p = s.get("Parameters") or {}
                d = p.get("OKKey", 0) & 0xF
                ds = DIR_BITS.get(d, "")
                if s.get("ChargeID", -1) >= 0:
                    has_charge = True
                if ds:
                    seq.append(ds)
            raw = "".join(seq)
            canon = MOTION_CANON.get(raw, raw)
            if has_charge and canon and not canon.startswith("["):
                canon = f"[{canon[0]}]{canon[1:]}"
            if not canon and cid in COMMON_CMD_FALLBACK:
                canon = COMMON_CMD_FALLBACK[cid]
            out[cid] = canon
    return out


def parse_official_cmd_markup(cmd_str: str) -> Tuple[str, str, str]:
    """Extract (motion, dir, btn) from SF6 FGAthleteCommandMessage markup."""
    # Motion tags like <CMD _236>, <CMD _623>, <CMD _236236>, <CMD _46>, <CMD _360>
    m_motion = re.search(r"<CMD\s+_([0-9A-Za-z_]+)>", cmd_str)
    motion = ""
    if m_motion:
        raw_m = m_motion.group(1).replace("_", "")
        if raw_m == "46":
            motion = "[4]6"
        elif raw_m == "28":
            motion = "[2]8"
        elif raw_m in ("4646", "6464"):
            motion = "[4]646"
        else:
            motion = MOTION_CANON.get(raw_m, raw_m)

    # Direction icon before button, e.g. <ICON 6><ICON +><CMDBTN MidP>
    dir_str = ""
    if not motion:
        m_dir = re.search(r"<ICON\s+([1-9])>(?:\s*<ICON\s+\+>)?\s*<CMDBTN", cmd_str)
        if m_dir:
            dir_str = m_dir.group(1)

    # Button token
    btn_map = {
        "CmnP": "P",
        "CmnK": "K",
        "CmnPP": "PP",
        "CmnKK": "KK",
        "LowP": "LP",
        "MidP": "MP",
        "HighP": "HP",
        "LowK": "LK",
        "MidK": "MK",
        "HighK": "HK",
        "Throw": "Throw",
        "DriveI": "DI",
        "DriveP": "Parry",
    }
    m_btn = re.search(r"<CMDBTN\s+(\w+)>", cmd_str)
    btn = btn_map.get(m_btn.group(1), m_btn.group(1)) if m_btn else ""
    return motion, dir_str, btn


def load_official_command_lists(parser: RszParser) -> Tuple[Dict[int, Dict[str, str]], Dict[int, List[dict]]]:
    """Load official fighter names and per-fighter command list records from extracted/commandlist."""
    cmd_dir = EXTRACTED_DIR / "commandlist"
    fighter_msgs = parse_msg_21(str(cmd_dir / "fighternamemessage.msg.21"))
    fighter_names: Dict[int, Dict[str, str]] = {}
    for entry in fighter_msgs.values():
        m = re.match(r"FighterNameMessage(\d+)$", entry["key"])
        if m:
            fid = int(m.group(1))
            fighter_names[fid] = {"en": entry["en"], "zh": entry["zh"], "ja": entry["ja"]}

    skill_names = parse_msg_21(str(cmd_dir / "commonskillnamemessage.msg.21"))
    ath_cmds = parse_msg_21(str(cmd_dir / "fgathletecommandmessage.msg.21"))

    with open(cmd_dir / "commonskilldatauserdata.user.2", "rb") as f:
        udata = f.read()
    rsz_off = struct.unpack_from("<Q", udata, 32)[0]
    records = parser.parse(udata, rsz_off)["objects"][0]["DataArray"]

    by_fighter: Dict[int, List[dict]] = {}
    for r in records:
        mid = r.get("ManageId", 0)
        ng = r["SkillName"]["GUID"]
        cg = r["FGAthleteCommand"]["GUID"]
        if ng not in skill_names or cg not in ath_cmds:
            continue
        nm = skill_names[ng]
        cm = ath_cmds[cg]
        m_key = re.match(r"CmnSkillNameMessage(\d{2})(\d{2})", nm["key"])
        if not m_key:
            continue
        fid = int(m_key.group(1))
        cat = int(m_key.group(2))  # 1=Special/SA, 2=Unique, 3=Throw, 4=Drive/Common
        motion, dir_str, btn = parse_official_cmd_markup(cm["en"])
        is_air = any(k in nm["zh"] for k in ("空中", "跳")) or any(
            k in nm["en"].lower() for k in ("air ", "aerial", "jumping")
        )
        by_fighter.setdefault(fid, []).append(
            {
                "manage_id": mid,
                "category": cat,
                "zh": nm["zh"],
                "en": nm["en"],
                "raw_cmd": cm["en"],
                "motion": motion,
                "dir": dir_str,
                "btn": btn,
                "is_air": is_air,
            }
        )
    return fighter_names, by_fighter


def decode_button(key_bits: int) -> Tuple[str, str, str]:
    if key_bits in BTN_MAP:
        return BTN_MAP[key_bits]
    parts = []
    if key_bits & 0x0010: parts.append("LP")
    if key_bits & 0x0020: parts.append("MP")
    if key_bits & 0x0040: parts.append("HP")
    if key_bits & 0x0080: parts.append("LK")
    if key_bits & 0x0100: parts.append("MK")
    if key_bits & 0x0200: parts.append("HK")
    if not parts:
        return "", "", ""
    s = "+".join(parts)
    grp = "P" if all(p.endswith("P") for p in parts) else ("K" if all(p.endswith("K") for p in parts) else s)
    return s, grp, ""


def export_character_commands(
    fchar_path: str,
    fid: int,
    parser: RszParser,
    common_motions: Dict[int, str],
    official_skills: List[dict],
    btx_names: Dict[int, str],
) -> Dict[int, Dict[str, Any]]:
    char_motions = dict(common_motions)
    char_motions.update(load_motion_table(fchar_path, parser))

    with open(fchar_path, "rb") as f:
        data = f.read()
    hdr = struct.unpack_from("<I4sQ9Q4I", data, 0)
    DataIdTblOffs, DataListTblOffsOffs, dataCount = hdr[6], hdr[7], hdr[14]

    triggers = []
    for i in range(dataCount):
        did = struct.unpack_from("<I", data, DataIdTblOffs + i * 4)[0]
        if did == 17:
            doff = struct.unpack_from("<Q", data, DataListTblOffsOffs + i * 8)[0]
            dStart, dRSZ, dEnd, dCnt = struct.unpack_from("<QQQI", data, doff)
            if dCnt > 0:
                triggers = parser.parse(data, dRSZ)["objects"]
            break

    # Build lookup index for official skills
    def match_official(is_air: bool, motion: str, dir_str: str, btn: str, btn_grp: str, strength: str, aid: int) -> Optional[dict]:
        # 1. Exact (is_air, motion, dir, btn)
        for sk in official_skills:
            if sk["is_air"] == is_air and sk["motion"] == motion and sk["dir"] == dir_str and sk["btn"] == btn and (motion or dir_str or btn in ("Throw", "DI", "Parry")):
                return sk
        # 2. Match by button group (P / K / Throw / DI / Parry)
        if motion or btn_grp in ("Throw", "DI", "Parry"):
            for sk in official_skills:
                if sk["is_air"] == is_air and sk["motion"] == motion and sk["dir"] == dir_str and sk["btn"] == btn_grp:
                    return sk
            # Relax air flag if unique match
            cands = [sk for sk in official_skills if sk["motion"] == motion and sk["dir"] == dir_str and sk["btn"] == btn_grp]
            if len(cands) == 1:
                return cands[0]
        # 3. Forward/Neutral throw special case ("<ICON 5> or <ICON 6> + Throw")
        if btn_grp == "Throw":
            if dir_str == "4":
                cands = [sk for sk in official_skills if sk["category"] == 3 and "<ICON 4>" in sk["raw_cmd"]]
                if cands:
                    return cands[0]
            else:
                cands = [sk for sk in official_skills if sk["category"] == 3 and "<ICON 4>" not in sk["raw_cmd"]]
                if cands:
                    return cands[0]
        # 4. Super Arts with PP/KK or P/K matching 236236 / 214214
        if motion in ("236236", "214214", "[4]646"):
            for sk in official_skills:
                if sk["motion"] == motion and sk["btn"] in (btn, btn_grp):
                    return sk
        return None

    result: Dict[int, Dict[str, Any]] = {}
    for t in triggers:
        aid = t.get("Action")
        if aid is None or aid < 0:
            continue
        nm = t.get("Normal") or {}
        if not nm.get("Valid"):
            continue

        tags = t.get("Tags") or {}
        flags = tags.get("Flags", 0)
        is_air = bool(flags & 0x40000000)

        key_bits = nm.get("Key", 0)
        keyd_bits = nm.get("KeyD", 0) & 0xF
        cmd_no = nm.get("CommandNo", -1)

        motion = char_motions.get(cmd_no, "") if cmd_no >= 0 else ""
        dir_str = DIR_BITS.get(keyd_bits, "")
        btn, btn_grp, strength = decode_button(key_bits)
        if not btn and not motion:
            continue

        # Format human-readable input notation
        prefix = "j." if is_air else ""
        if motion:
            inp = f"{prefix}{motion}+{btn}" if btn else f"{prefix}{motion}"
        elif btn_grp in ("Throw", "DI", "Parry"):
            inp = f"{prefix}{dir_str}+{btn}" if dir_str else f"{prefix}{btn}"
        elif is_air:
            inp = f"j.{dir_str}{btn}" if dir_str else f"j.{btn}"
        else:
            d = dir_str if dir_str else "5"
            inp = f"{d}+{btn}" if d in ("4", "6", "1", "3") else f"{d}{btn}"

        # Match official name
        zh_name = ""
        en_name = ""
        sk = match_official(is_air, motion, dir_str, btn, btn_grp, strength, aid)
        if sk:
            zh_name = sk["zh"]
            en_name = sk["en"]
            # Append strength for specials (236+LP -> 波动拳 (轻), 236+PP -> 波动拳 (OD))
            # Avoid appending (OD) to Super Arts (236236+PP) which just require any P/K
            is_sa = motion in ("236236", "214214", "[4]646")
            if motion and strength and not is_sa:
                zh_name = f"{zh_name} ({strength})"
                en_map = {"轻": "L", "中": "M", "重": "H", "OD": "OD"}
                en_name = f"{en_name} ({en_map.get(strength, strength)})"
        elif inp in NORMAL_ZH_NAMES:
            zh_name = NORMAL_ZH_NAMES[inp]
            en_name = inp

        # Keep first (highest-priority) trigger for each ActionID, or enrich if better
        if aid not in result or (not result[aid]["zh_name"] and zh_name):
            result[aid] = {
                "action_id": aid,
                "input": inp,
                "zh_name": zh_name,
                "en_name": en_name,
                "btx_name": btx_names.get(aid, ""),
                "is_air": is_air,
                "motion": motion,
                "button": btn,
            }

    return result


def main() -> None:
    parser = build_command_parser()
    btx_enums = load_btx_enums(str(FCHAR_BTX_PATH))
    common_motions = load_motion_table(str(FCHAR_DIR / "esf000.fchar.18"), parser)
    fighter_names, official_by_fighter = load_official_command_lists(parser)

    out_dir = OUTPUT_DIR / "commands" / "per_character"
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = []
    for fname in sorted(os.listdir(FCHAR_DIR)):
        if not fname.endswith(".fchar.18") or fname == "esf000.fchar.18":
            continue
        esf_id = fname.replace(".fchar.18", "")
        fid = int(esf_id.replace("esf", ""))
        cname = CHAR_NAMES.get(esf_id, esf_id)
        finfo = fighter_names.get(fid, {})
        en_char = finfo.get("en") or cname
        zh_char = finfo.get("zh") or cname

        btx_names = btx_enums.get(cname, {})
        official_skills = official_by_fighter.get(fid, [])
        cmd_map = export_character_commands(
            str(FCHAR_DIR / fname), fid, parser, common_motions, official_skills, btx_names
        )

        out_path = out_dir / f"{esf_id}_{cname}_commands.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "id": esf_id,
                    "name": cname,
                    "en_name": en_char,
                    "zh_name": zh_char,
                    "trigger_count": len(cmd_map),
                    "actions": [cmd_map[k] for k in sorted(cmd_map.keys())],
                },
                f,
                indent=2,
                ensure_ascii=False,
            )

        named_cnt = sum(1 for v in cmd_map.values() if v["zh_name"])
        manifest.append(
            {
                "id": esf_id,
                "name": cname,
                "en_name": en_char,
                "zh_name": zh_char,
                "hitbox_url": f"../output/hitboxes/per_character/{esf_id}_{cname}_hitboxes.json",
                "framedata_url": f"../output/frame_data/per_character/{esf_id}_{cname}.json",
                "displacement_url": f"../output/displacement/per_character/{esf_id}_{cname}_displacement.json",
                "commands_url": f"../output/commands/per_character/{esf_id}_{cname}_commands.json",
            }
        )
        print(f"{esf_id} ({zh_char:<8} / {en_char:<12}): {len(cmd_map):2d} triggers, {named_cnt:2d} matched official/normal names")

    with open(VIEWER_DIR / "manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
    print(f"\nUpdated viewer/manifest.json ({len(manifest)} characters)")


if __name__ == "__main__":
    main()
