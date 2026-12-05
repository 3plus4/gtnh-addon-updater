from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

UPDATER_DIR = Path(__file__).resolve().parent.parent
GTNH_ROOT_DEFAULT = UPDATER_DIR.parent
DATA_DIR = UPDATER_DIR / "data"
CONFIG_FILE = DATA_DIR / "config.json"
STATE_FILE = DATA_DIR / "state.json"

_LOCK = threading.RLock()


def default_config() -> dict[str, Any]:
    from .config_patcher import default_config_patches

    return {
        "gtnh_root": str(GTNH_ROOT_DEFAULT),
        "mods_doc_path": str(GTNH_ROOT_DEFAULT / "mods说明.md"),
        "target_gtnh_version": "2.9.0",
        "github_token": "",
        "curseforge_api_key": "",
        "proxy_url": "",
        "use_system_proxy": True,
        "exclude_asset_keywords": [
            "-sources",
            "-dev",
            "-api",
            "-javadoc",
            "-deobf",
            "-slim",
            "-predowngrade",
            "sources.jar",
            "dev.jar",
        ],
        "ai": {
            "enabled": False,
            "api_base": "https://api.openai.com/v1",
            "api_key": "",
            "model": "gpt-4o-mini",
            "custom_prompt": "",
            "batch_size": 5,
            "delay_seconds": 1.2,
            "use_proxy": True,
        },
        "sync": {
            "game_instance_dir": "",
            "sync_mods": True,
            "sync_resourcepacks": True,
            "sync_shaderpacks": True,
            "sync_serverutilities": True,
            "apply_config_patches": True,
            "backup_before_overwrite": True,
            "disabled_mods": ["darkerer-1.1.0.jar"],
        },
        "config_patches": default_config_patches(),
        "projects": [],
    }


def default_state() -> dict[str, Any]:
    return {
        "last_checked": None,
        "releases": {},      # project_id -> latest release check cache
        "ai_analyses": {},   # project_id -> AI compatibility analysis cache
        "installed": {},     # project_id -> {tag, release_id, files, updated_at}
    }


def _ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


def load_config() -> dict[str, Any]:
    with _LOCK:
        _ensure_data_dir()
        if not CONFIG_FILE.exists():
            cfg = default_config()
            save_config(cfg)
            return cfg
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        return _deep_merge(default_config(), raw)


def save_config(cfg: dict[str, Any]) -> None:
    with _LOCK:
        _ensure_data_dir()
        tmp = CONFIG_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_FILE)


def load_state() -> dict[str, Any]:
    with _LOCK:
        _ensure_data_dir()
        if not STATE_FILE.exists():
            st = default_state()
            save_state(st)
            return st
        try:
            raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        return _deep_merge(default_state(), raw)


def save_state(state: dict[str, Any]) -> None:
    with _LOCK:
        _ensure_data_dir()
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_FILE)


def new_project_id() -> str:
    return uuid.uuid4().hex[:10]


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_gtnh_root(cfg: dict[str, Any]) -> Path:
    return Path(cfg.get("gtnh_root") or GTNH_ROOT_DEFAULT)


def get_backup_root(cfg: dict[str, Any]) -> Path:
    return get_gtnh_root(cfg) / "_backup"
