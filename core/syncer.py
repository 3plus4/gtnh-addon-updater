from __future__ import annotations

import hashlib
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import get_gtnh_root
from .scanner import parse_filename_info, read_jar_metadata


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def _same_file(src: Path, dst: Path) -> bool:
    if not dst.exists() or not dst.is_file():
        return False
    if src.stat().st_size != dst.stat().st_size:
        return False
    return _file_sha256(src) == _file_sha256(dst)


def plan_sync(cfg: dict[str, Any]) -> dict[str, Any]:
    """Compute a dry-run sync plan from gtnh_root to game_instance_dir."""
    sync_cfg = cfg.get("sync") or {}
    target_str = (sync_cfg.get("game_instance_dir") or "").strip()
    if not target_str:
        return {"ok": False, "error": "请先在设置中填写目标 GTNH 游戏实例目录（如 .minecraft 路径）"}

    src_root = get_gtnh_root(cfg)
    dst_root = Path(target_str)
    if not dst_root.exists() or not dst_root.is_dir():
        return {"ok": False, "error": f"目标目录不存在: {dst_root}"}
    # Auto-guardrail for Prism/MultiMC instance root: redirect to .minecraft subfolder if present
    if (dst_root / ".minecraft").is_dir() and not (dst_root / "mods").is_dir():
        dst_root = dst_root / ".minecraft"

    actions: list[dict[str, Any]] = []
    skipped = 0

    # 1. Mods sync (smart: detects old versions of same private mod in target/mods/)
    if sync_cfg.get("sync_mods", True):
        src_mods = src_root / "mods"
        dst_mods = dst_root / "mods"
        if src_mods.exists():
            dst_index_by_key: dict[str, list[Path]] = {}
            if dst_mods.exists():
                for df in dst_mods.iterdir():
                    if df.is_file() and df.suffix.lower() == ".jar":
                        info = parse_filename_info(df.name)
                        if info["norm_key"]:
                            dst_index_by_key.setdefault(info["norm_key"], []).append(df)

            for sf in sorted(src_mods.iterdir(), key=lambda p: p.name.lower()):
                if not sf.is_file() or sf.suffix.lower() not in (".jar", ".zip"):
                    continue
                dst_file = dst_mods / sf.name
                if _same_file(sf, dst_file):
                    skipped += 1
                    continue

                info = parse_filename_info(sf.name)
                old_matches = [
                    p.name
                    for p in dst_index_by_key.get(info["norm_key"], [])
                    if p.name.lower() != sf.name.lower()
                ]
                # Secondary check via jar_modid if no filename key match
                if not old_matches and dst_mods.exists() and sf.suffix.lower() == ".jar":
                    src_meta = read_jar_metadata(sf)
                    src_modid = (src_meta.get("modid") or "").lower()
                    if src_modid and src_modid not in ("examplemod", "mod"):
                        for df in dst_mods.iterdir():
                            if df.is_file() and df.suffix.lower() == ".jar" and df.name.lower() != sf.name.lower():
                                # Only check jars starting with similar first letter to keep scan fast
                                if df.name[0].lower() == sf.name[0].lower():
                                    dm = read_jar_metadata(df)
                                    if (dm.get("modid") or "").lower() == src_modid:
                                        old_matches.append(df.name)

                action_type = "replace" if (dst_file.exists() or old_matches) else "add"
                actions.append(
                    {
                        "category": "mods",
                        "action": action_type,
                        "src": str(sf),
                        "dst": str(dst_file),
                        "rel_path": f"mods/{sf.name}",
                        "old_to_remove": [f"mods/{m}" for m in old_matches],
                        "size": sf.stat().st_size,
                    }
                )

    # 2. Resourcepacks & Shaderpacks
    for key, subdir in (("sync_resourcepacks", "resourcepacks"), ("sync_shaderpacks", "shaderpacks")):
        if not sync_cfg.get(key, True):
            continue
        src_dir = src_root / subdir
        dst_dir = dst_root / subdir
        if not src_dir.exists():
            continue
        for sf in sorted(src_dir.iterdir(), key=lambda p: p.name.lower()):
            if not sf.is_file():
                continue
            dst_file = dst_dir / sf.name
            if _same_file(sf, dst_file):
                skipped += 1
                continue
            actions.append(
                {
                    "category": subdir,
                    "action": "replace" if dst_file.exists() else "add",
                    "src": str(sf),
                    "dst": str(dst_file),
                    "rel_path": f"{subdir}/{sf.name}",
                    "old_to_remove": [],
                    "size": sf.stat().st_size,
                }
            )

    # 3. serverutilities/ config files
    if sync_cfg.get("sync_serverutilities", True):
        src_su = src_root / "serverutilities"
        dst_su = dst_root / "serverutilities"
        if src_su.exists():
            for sf in sorted(src_su.rglob("*")):
                if not sf.is_file():
                    continue
                rel = sf.relative_to(src_su)
                dst_file = dst_su / rel
                if _same_file(sf, dst_file):
                    skipped += 1
                    continue
                actions.append(
                    {
                        "category": "serverutilities",
                        "action": "replace" if dst_file.exists() else "add",
                        "src": str(sf),
                        "dst": str(dst_file),
                        "rel_path": f"serverutilities/{rel.as_posix()}",
                        "old_to_remove": [],
                        "size": sf.stat().st_size,
                    }
                )

    # 4. Disabled mods in target/mods/
    disabled_list = sync_cfg.get("disabled_mods") or []
    dst_mods = dst_root / "mods"
    if dst_mods.exists():
        for mod_name in disabled_list:
            mod_name = mod_name.strip()
            if not mod_name:
                continue
            target_jar = dst_mods / mod_name
            if target_jar.exists() and target_jar.is_file():
                actions.append(
                    {
                        "category": "disable",
                        "action": "disable",
                        "src": str(target_jar),
                        "dst": str(dst_mods / (mod_name + ".disabled")),
                        "rel_path": f"mods/{mod_name}",
                        "old_to_remove": [],
                        "size": target_jar.stat().st_size,
                    }
                )

    return {
        "ok": True,
        "src_root": str(src_root),
        "dst_root": str(dst_root),
        "actions": actions,
        "skipped": skipped,
        "summary": {
            "add": sum(1 for a in actions if a["action"] == "add"),
            "replace": sum(1 for a in actions if a["action"] == "replace"),
            "disable": sum(1 for a in actions if a["action"] == "disable"),
            "skipped": skipped,
        },
    }


def execute_sync(cfg: dict[str, Any]) -> dict[str, Any]:
    plan = plan_sync(cfg)
    if not plan.get("ok"):
        return plan

    sync_cfg = cfg.get("sync") or {}
    backup_enabled = bool(sync_cfg.get("backup_before_overwrite", True))
    dst_root = Path(plan["dst_root"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_root = dst_root / "_private_sync_backup" / stamp

    done: list[str] = []
    errors: list[str] = []

    for act in plan["actions"]:
        try:
            if act["action"] == "disable":
                src = Path(act["src"])
                dst = Path(act["dst"])
                if dst.exists():
                    dst.unlink()
                shutil.move(str(src), str(dst))
                done.append(f"禁用: {act['rel_path']}")
                continue

            src = Path(act["src"])
            dst = Path(act["dst"])
            dst.parent.mkdir(parents=True, exist_ok=True)

            # Backup overwritten destination file
            if dst.exists() and backup_enabled:
                bak_dst = bak_root / act["rel_path"]
                bak_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(dst), str(bak_dst))

            # Move old versions of same private mod out of target/mods/
            for old_rel in act.get("old_to_remove") or []:
                old_p = dst_root / old_rel
                if old_p.exists():
                    if backup_enabled:
                        bak_old = bak_root / old_rel
                        bak_old.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(old_p), str(bak_old))
                    else:
                        old_p.unlink()

            shutil.copy2(str(src), str(dst))
            done.append(f"{'覆盖' if act['action'] == 'replace' else '新增'}: {act['rel_path']}")
        except Exception as e:
            errors.append(f"{act['rel_path']}: {e}")

    return {
        "ok": len(errors) == 0,
        "done": done,
        "errors": errors,
        "backup_dir": str(bak_root) if (backup_enabled and bak_root.exists()) else "",
    }
