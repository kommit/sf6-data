#!/usr/bin/env python3
"""Extract character .fchar.18 battle data files from local SF6 PAK archives."""

import os
import sys
from pathlib import Path
from typing import List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import EXTRACTED_DIR, FCHAR_DIR, get_sf6_game_dir
from pak_reader import PakArchive

COMMANDLIST_FILES = [
    "natives/stm/product/message/cmn/001/wordlist/commonskilldatauserdata.user.2",
    "natives/stm/product/message/cmn/001/wordlist/commonskillnamemessage.msg.21",
    "natives/stm/product/message/cmn/001/wordlist/fgathletecommandmessage.msg.21",
    "natives/stm/product/message/cmn/001/wordlist/fighternamemessage.msg.21",
]


def discover_paks(game_dir: Path) -> List[str]:
    """Return PAK files in override priority order: base -> dlc -> pdlc."""
    paks: List[Path] = []
    base_pak = game_dir / "re_chunk_000.pak"
    if base_pak.exists():
        paks.append(base_pak)
    for sub in ("dlc", "pdlc"):
        sub_dir = game_dir / sub
        if sub_dir.is_dir():
            paks.extend(sorted(sub_dir.glob("*.pak")))
    if not paks:
        raise FileNotFoundError(f"No .pak files found under {game_dir}")
    return [str(p) for p in paks]


def main() -> None:
    game_dir = get_sf6_game_dir()
    paks = discover_paks(game_dir)
    pak = PakArchive(paks)

    FCHAR_DIR.mkdir(parents=True, exist_ok=True)
    count = 0
    for i in range(100):
        cid = f"{i:03d}"
        vpath = f"natives/stm/product/charparam/esf/esf{cid}/action/{cid}.fchar.18"
        entry = pak.lookup(vpath)
        if entry is None:
            continue
        data = pak.read_entry(entry)
        out_path = FCHAR_DIR / f"esf{cid}.fchar.18"
        out_path.write_bytes(data)
        src = Path(entry.pak_path).name
        print(f"esf{cid}: {len(data):>10,} bytes  ({src})")
        count += 1

    print(f"Total extracted: {count} .fchar.18 files -> {FCHAR_DIR}")

    cmd_dir = EXTRACTED_DIR / "commandlist"
    cmd_dir.mkdir(parents=True, exist_ok=True)
    for vpath in COMMANDLIST_FILES:
        entry = pak.lookup(vpath)
        if entry is None:
            print(f"WARNING: missing {vpath}")
            continue
        out_path = cmd_dir / Path(vpath).name
        out_path.write_bytes(pak.read_entry(entry))
        print(f"commandlist/{out_path.name}: {out_path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
