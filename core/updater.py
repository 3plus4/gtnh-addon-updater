from __future__ import annotations

import os
import re
import shutil
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import get_backup_root, get_gtnh_root, now_iso
from .github_client import build_opener
from .scanner import match_project_local_files, scan_local_files


def _safe_filename(name: str) -> str:
    return Path(name).name.replace("/", "_").replace("\\", "_")


def _download_file(url: str, dest_path: Path, cfg: dict[str, Any]) -> int:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest_path.with_suffix(dest_path.suffix + ".part")
    headers = {"User-Agent": "GTNH-Mod-Updater/1.0"}
    token = (cfg.get("github_token") or "").strip()
    if token and "github.com" in url:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    opener = build_opener(cfg)
    total = 0
    try:
        with opener.open(req, timeout=120) as resp, open(part_path, "wb") as fp:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fp.write(chunk)
                total += len(chunk)
        if total == 0:
            raise RuntimeError("下载的文件为空 (0 bytes)")
        os.replace(part_path, dest_path)
        return total
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except Exception:
                pass
        raise


def update_project_files(
    project: dict[str, Any],
    release: dict[str, Any],
    cfg: dict[str, Any],
    selected_asset_names: list[str] | None = None,
) -> dict[str, Any]:
    """Download selected asset(s) from a release and safely replace old local file(s)."""
    assets = release.get("assets") or []
    if not assets:
        return {"ok": False, "error": "该 Release 没有可下载的候选文件"}

    if selected_asset_names:
        wanted = set(selected_asset_names)
        chosen = [a for a in assets if a.get("name") in wanted]
    elif project.get("multi_asset"):
        chosen = assets
    else:
        chosen = [assets[0]]

    if not chosen:
        return {"ok": False, "error": "未选中有效的下载文件"}

    gtnh_root = get_gtnh_root(cfg)
    subdir = project.get("target_subdir") or "mods"
    target_dir = gtnh_root / subdir
    target_dir.mkdir(parents=True, exist_ok=True)

    # Scan existing files matched to this project before downloading
    scanned = scan_local_files(gtnh_root)
    old_files = match_project_local_files(project, scanned["files"])

    # Download all chosen assets to staging first
    staged: list[tuple[Path, Path, str, int]] = []
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    stage_dir = get_backup_root(cfg) / "_staging" / f"{project['id']}_{stamp}"
    stage_dir.mkdir(parents=True, exist_ok=True)

    try:
        for asset in chosen:
            fname = _safe_filename(asset["name"])
            stage_file = stage_dir / fname
            size = _download_file(asset["download_url"], stage_file, cfg)
            staged.append((stage_file, target_dir / fname, fname, size))
    except Exception as e:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return {"ok": False, "error": f"下载失败: {e}"}

    # Backup old files
    backup_dir = get_backup_root(cfg) / stamp / subdir
    backed_up: list[str] = []
    new_names_lower = {fname.lower() for _, _, fname, _ in staged}

    for old in old_files:
        old_path = Path(old["abs_path"])
        if old_path.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            dst_bak = backup_dir / old_path.name
            if dst_bak.exists():
                dst_bak = backup_dir / f"{old_path.stem}_{stamp}{old_path.suffix}"
            shutil.move(str(old_path), str(dst_bak))
            backed_up.append(old["rel_path"])

    # Also backup if target filename already existed even if not previously matched
    for _, target_path, fname, _ in staged:
        if target_path.exists():
            backup_dir.mkdir(parents=True, exist_ok=True)
            dst_bak = backup_dir / target_path.name
            if dst_bak.exists():
                dst_bak = backup_dir / f"{target_path.stem}_{stamp}{target_path.suffix}"
            shutil.move(str(target_path), str(dst_bak))
            backed_up.append(f"{subdir}/{fname}")

    # Move staged files into target_dir
    installed_files: list[str] = []
    for stage_file, target_path, fname, _ in staged:
        shutil.move(str(stage_file), str(target_path))
        installed_files.append(fname)

    shutil.rmtree(stage_dir, ignore_errors=True)

    return {
        "ok": True,
        "installed_files": installed_files,
        "backed_up": backed_up,
        "backup_dir": str(backup_dir) if backed_up else "",
        "tag_name": release.get("tag_name") or "",
        "release_id": release.get("id"),
        "updated_at": now_iso(),
    }


def move_files_to_backup(rel_paths: list[str], cfg: dict[str, Any], reason: str = "cleanup") -> dict[str, Any]:
    """Move specified relative paths (e.g. mods/miaokatzecore-v0.2.0.jar) into _backup/."""
    gtnh_root = get_gtnh_root(cfg).resolve()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_base = get_backup_root(cfg) / f"{stamp}_{reason}"

    moved: list[str] = []
    errors: list[str] = []
    for rel in rel_paths:
        src = (gtnh_root / rel).resolve()
        # Security guard: must stay inside gtnh_root
        try:
            src.relative_to(gtnh_root)
        except ValueError:
            errors.append(f"非法路径: {rel}")
            continue
        if not src.exists() or not src.is_file():
            errors.append(f"文件不存在: {rel}")
            continue
        dst = backup_base / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        moved.append(rel)

    return {
        "ok": len(errors) == 0,
        "moved": moved,
        "errors": errors,
        "backup_dir": str(backup_base) if moved else "",
    }


def uninstall_projects(
    project_ids: list[str],
    cfg: dict[str, Any],
    state: dict[str, Any],
    remove_local_files: bool = True,
    remove_from_game_instance: bool = False,
    remove_from_list: bool = False,
) -> dict[str, Any]:
    """Safely uninstall selected private mod(s): backup & remove local files, optionally game instance files and list entries."""
    gtnh_root = get_gtnh_root(cfg).resolve()
    scanned = scan_local_files(gtnh_root)
    proj_map = {p["id"]: p for p in (cfg.get("projects") or [])}

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    local_bak_root = get_backup_root(cfg) / f"{stamp}_uninstall"

    game_dir_str = ((cfg.get("sync") or {}).get("game_instance_dir") or "").strip()
    game_root = Path(game_dir_str).resolve() if (remove_from_game_instance and game_dir_str) else None
    game_bak_root = (game_root / "_private_sync_backup" / f"{stamp}_uninstall") if game_root else None
    game_scanned = scan_local_files(game_root) if (game_root and game_root.exists()) else None

    removed_local: list[str] = []
    removed_game: list[str] = []
    uninstalled_ids: list[str] = []
    errors: list[str] = []

    for pid in project_ids:
        proj = proj_map.get(pid)
        if not proj:
            errors.append(f"项目不存在: {pid}")
            continue

        matched_local = match_project_local_files(proj, scanned["files"])

        if remove_local_files:
            for lf in matched_local:
                src = Path(lf["abs_path"])
                if src.exists():
                    try:
                        dst = local_bak_root / lf["rel_path"]
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src), str(dst))
                        removed_local.append(lf["rel_path"])
                    except Exception as e:
                        errors.append(f"本地移除失败 {lf['rel_path']}: {e}")

        if remove_from_game_instance and game_root and game_root.exists() and game_scanned and game_bak_root:
            matched_game = match_project_local_files(proj, game_scanned["files"])
            # Also match exact filenames that were in local
            local_names = {lf["filename"].lower() for lf in matched_local}
            seen_game = {gf["rel_path"] for gf in matched_game}
            subdir = proj.get("target_subdir") or "mods"
            for gf in game_scanned["files"]:
                if gf["subdir"] == subdir and gf["filename"].lower() in local_names and gf["rel_path"] not in seen_game:
                    matched_game.append(gf)
                    seen_game.add(gf["rel_path"])

            for gf in matched_game:
                src = Path(gf["abs_path"])
                if src.exists():
                    try:
                        dst = game_bak_root / gf["rel_path"]
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(src), str(dst))
                        removed_game.append(gf["rel_path"])
                    except Exception as e:
                        errors.append(f"游戏目录移除失败 {gf['rel_path']}: {e}")

        # Update project list / installed record
        if pid in (state.get("installed") or {}):
            state["installed"].pop(pid, None)
        if not remove_from_list:
            proj["status"] = "considering"
        uninstalled_ids.append(pid)

    if remove_from_list and uninstalled_ids:
        remove_set = set(uninstalled_ids)
        cfg["projects"] = [p for p in (cfg.get("projects") or []) if p["id"] not in remove_set]
        for pid in uninstalled_ids:
            (state.get("releases") or {}).pop(pid, None)
            (state.get("ai_analyses") or {}).pop(pid, None)

    return {
        "ok": len(errors) == 0,
        "uninstalled_count": len(uninstalled_ids),
        "removed_local": removed_local,
        "removed_game": removed_game,
        "local_backup_dir": str(local_bak_root) if removed_local else "",
        "game_backup_dir": str(game_bak_root) if (removed_game and game_bak_root) else "",
        "errors": errors,
    }


def list_backups(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    backup_root = get_backup_root(cfg)
    if not backup_root.exists():
        return []
    entries: list[dict[str, Any]] = []
    for batch_dir in sorted(backup_root.iterdir(), key=lambda p: p.name, reverse=True):
        if not batch_dir.is_dir() or batch_dir.name == "_staging":
            continue
        files = []
        for f in batch_dir.rglob("*"):
            if f.is_file():
                rel = f.relative_to(batch_dir).as_posix()
                files.append({"rel_path": rel, "size": f.stat().st_size})
        if files:
            entries.append({"batch": batch_dir.name, "files": files})
    return entries[:30]


def restore_backup_file(batch: str, rel_path: str, cfg: dict[str, Any]) -> dict[str, Any]:
    gtnh_root = get_gtnh_root(cfg).resolve()
    backup_root = get_backup_root(cfg).resolve()
    src = (backup_root / batch / rel_path).resolve()
    dst = (gtnh_root / rel_path).resolve()

    try:
        src.relative_to(backup_root)
        dst.relative_to(gtnh_root)
    except ValueError:
        return {"ok": False, "error": "非法路径"}

    if not src.exists():
        return {"ok": False, "error": "备份文件不存在"}

    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(src), str(dst))
    return {"ok": True, "restored": rel_path}


def versions_look_same(local_files: list[dict[str, Any]], release: dict[str, Any], installed_rec: dict[str, Any] | None) -> bool:
    """Heuristic comparison: is the latest release already installed locally?"""
    if not release:
        return True
    rel_id = release.get("id")
    if installed_rec and rel_id and installed_rec.get("release_id") == rel_id:
        # Make sure at least one recorded file still exists locally
        local_names = {f["filename"].lower() for f in local_files}
        rec_files = [x.lower() for x in (installed_rec.get("files") or [])]
        if rec_files and any(rf in local_names for rf in rec_files):
            return True

    if not local_files:
        return False

    # Exact asset filename match
    asset_names = {(a.get("name") or "").lower() for a in (release.get("assets") or [])}
    local_names = {f["filename"].lower() for f in local_files}
    if asset_names and (asset_names & local_names):
        return True

    # Normalized version string match against release tag_name
    tag = (release.get("tag_name") or "").strip()
    tag_clean = re.sub(r"^[vV]", "", tag).lower()
    if tag_clean:
        for f in local_files:
            det = (f.get("detected_version") or "").lower()
            jar_v = (f.get("jar_version") or "").lower()
            if det and (det == tag_clean or tag_clean in det or det in tag_clean):
                # Avoid false positives like "2.1" matching "2.1.28"
                if det == tag_clean or re.sub(r"[^0-9a-z]", "", det) == re.sub(r"[^0-9a-z]", "", tag_clean):
                    return True
            if jar_v and re.sub(r"[^0-9a-z]", "", jar_v) == re.sub(r"[^0-9a-z]", "", tag_clean):
                return True
    return False
