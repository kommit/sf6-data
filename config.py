#!/usr/bin/env python3
"""Project path configuration and .env loader (no external dependencies)."""

import os
from pathlib import Path
from typing import Dict

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIR = PROJECT_ROOT / "data"
EXTRACTED_DIR = PROJECT_ROOT / "extracted"
FCHAR_DIR = EXTRACTED_DIR / "fchar"
OUTPUT_DIR = PROJECT_ROOT / "output"
VIEWER_DIR = PROJECT_ROOT / "viewer"

RSZ_JSON_PATH = DATA_DIR / "rsz_sf6_fchar.json"
FCHAR_BTX_PATH = DATA_DIR / "SF6_fchar.btx"


def load_dotenv(env_path: Path = PROJECT_ROOT / ".env") -> Dict[str, str]:
    """Load key=value pairs from .env into os.environ (without overwriting existing env vars)."""
    loaded: Dict[str, str] = {}
    if not env_path.exists():
        return loaded
    with open(env_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            loaded[key] = val
            os.environ.setdefault(key, val)
    return loaded


def get_sf6_game_dir() -> Path:
    """Return SF6_GAME_DIR from environment or .env."""
    load_dotenv()
    val = os.environ.get("SF6_GAME_DIR", "").strip()
    if not val:
        raise RuntimeError(
            "SF6_GAME_DIR is not set. Copy .env.example to .env and set SF6_GAME_DIR to your Street Fighter 6 folder."
        )
    return Path(val)
