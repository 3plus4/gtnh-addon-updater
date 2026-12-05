from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any


def default_config_patches() -> list[dict[str, Any]]:
    """Pre-populated Forge .cfg & ranks.txt patches based on the user's setup."""
    return [
        {
            "id": "patch_pollution",
            "enabled": True,
            "name": "关闭 GregTech 污染",
            "file_path": "config/GregTech/Pollution.cfg",
            "section": "pollution",
            "key": 'B:"Activate Pollution"',
            "value": "false",
            "note": "对应 mods说明.md：关闭污染",
        },
        {
            "id": "patch_lwjgl3ify_borderless",
            "enabled": True,
            "name": "lwjgl3ify 无边框窗口",
            "file_path": "config/lwjgl3ify.cfg",
            "section": "window",
            "key": "B:borderless",
            "value": "true",
            "note": "对应 mods说明.md：window borderless=true",
        },
        {
            "id": "patch_su_home",
            "enabled": True,
            "name": "ServerUtilities 启用 home 指令",
            "file_path": "serverutilities/serverutilities.cfg",
            "section": "commands",
            "key": "B:home",
            "value": "true",
            "note": "FTB/ServerUtilities 快捷传送指令",
        },
        {
            "id": "patch_su_warp",
            "enabled": True,
            "name": "ServerUtilities 启用 warp 指令",
            "file_path": "serverutilities/serverutilities.cfg",
            "section": "commands",
            "key": "B:warp",
            "value": "true",
            "note": "FTB/ServerUtilities 地标指令",
        },
        {
            "id": "patch_su_rtp",
            "enabled": True,
            "name": "ServerUtilities 启用 rtp 指令",
            "file_path": "serverutilities/serverutilities.cfg",
            "section": "commands",
            "key": "B:rtp",
            "value": "true",
            "note": "FTB/ServerUtilities 随机传送",
        },
        {
            "id": "patch_su_spawn",
            "enabled": True,
            "name": "ServerUtilities 启用 spawn 指令",
            "file_path": "serverutilities/serverutilities.cfg",
            "section": "commands",
            "key": "B:spawn",
            "value": "true",
            "note": "FTB/ServerUtilities 回到出生点",
        },
        {
            "id": "patch_ysm_pos_x",
            "enabled": True,
            "name": "YSM 角色渲染 X 坐标",
            "file_path": "config/ysmu.cfg",
            "section": "extra_player_render",
            "key": "I:PlayerPosX",
            "value": "40",
            "note": "左下角角色渲染位置 X",
        },
        {
            "id": "patch_ysm_pos_y",
            "enabled": True,
            "name": "YSM 角色渲染 Y 坐标",
            "file_path": "config/ysmu.cfg",
            "section": "extra_player_render",
            "key": "I:PlayerPosY",
            "value": "350",
            "note": "左下角角色渲染位置 Y",
        },
        {
            "id": "patch_ysm_scale",
            "enabled": True,
            "name": "YSM 角色渲染大小",
            "file_path": "config/ysmu.cfg",
            "section": "extra_player_render",
            "key": "D:PlayerScale",
            "value": "120.0",
            "note": "左下角角色渲染缩放比例",
        },
        {
            "id": "patch_ysm_yaw",
            "enabled": True,
            "name": "YSM 角色朝向偏移",
            "file_path": "config/ysmu.cfg",
            "section": "extra_player_render",
            "key": "D:PlayerYawOffset",
            "value": "5.0",
            "note": "左下角角色朝向角度",
        },
        {
            "id": "patch_rank_claims",
            "enabled": True,
            "name": "玩家认领区块上限",
            "file_path": "serverutilities/server/ranks.txt",
            "section": "player",
            "key": "serverutilities.claims.max_chunks",
            "value": "1000",
            "note": "ranks.txt [player] 区块认领上限",
        },
        {
            "id": "patch_rank_chunkload",
            "enabled": True,
            "name": "玩家强加载区块上限",
            "file_path": "serverutilities/server/ranks.txt",
            "section": "player",
            "key": "serverutilities.chunkloader.max_chunks",
            "value": "500",
            "note": "ranks.txt [player] 强加载区块上限",
        },
        {
            "id": "patch_rank_homes_max",
            "enabled": True,
            "name": "玩家可用 home 数量上限",
            "file_path": "serverutilities/server/ranks.txt",
            "section": "player",
            "key": "serverutilities.homes.max",
            "value": "100",
            "note": "ranks.txt [player] 最多可设置 100 个 home",
        },
        {
            "id": "patch_rank_homes_warmup",
            "enabled": True,
            "name": "玩家 home 传送前摇",
            "file_path": "serverutilities/server/ranks.txt",
            "section": "player",
            "key": "serverutilities.homes.warmup",
            "value": "0s",
            "note": "ranks.txt [player] 无前摇",
        },
        {
            "id": "patch_rank_homes_cooldown",
            "enabled": True,
            "name": "玩家 home 传送冷却",
            "file_path": "serverutilities/server/ranks.txt",
            "section": "player",
            "key": "serverutilities.homes.cooldown",
            "value": "0s",
            "note": "ranks.txt [player] 无冷却",
        },
        {
            "id": "patch_rank_homes_crossdim",
            "enabled": True,
            "name": "玩家 home 允许跨维度",
            "file_path": "serverutilities/server/ranks.txt",
            "section": "player",
            "key": "serverutilities.homes.cross_dim",
            "value": "true",
            "note": "ranks.txt [player] 允许跨维度回家",
        },
    ]


def _normalize_section_name(raw: str) -> str:
    return raw.strip().strip('"').strip("'").lower()


def _parse_forge_cfg_key_line(line: str) -> tuple[str, str, str, str] | None:
    """Parse Forge .cfg (`B:"Activate Pollution"=false`, `I:PlayerPosX=40`) or ranks.txt (`key: value`)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or stripped.startswith("//") or stripped.startswith("["):
        return None
    # 1. Forge .cfg `=` assignment (supports quoted keys with spaces like B:"Activate Pollution")
    m = re.match(r'^(\s*)((?:[A-Za-z0-9_.\-]+:)?(?:"[^"]+"|[A-Za-z0-9_.\-\']+))(\s*=\s*)(.*)$', line)
    if m:
        return m.group(1), m.group(2).strip(), m.group(3), m.group(4).strip()
    # 2. ranks.txt `key: value` assignment
    m2 = re.match(r"^(\s*)([A-Za-z0-9_.\-]+)(:\s+)(.*)$", line)
    if m2:
        return m2.group(1), m2.group(2).strip(), m2.group(3), m2.group(4).strip()
    return None


def compute_file_patches(
    file_path: Path,
    patches: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply Forge .cfg key-value patches in memory and return structured Diff preview."""
    rel_display = patches[0]["file_path"] if patches else file_path.name
    if not file_path.exists() or not file_path.is_file():
        return {
            "file_path": rel_display,
            "abs_path": str(file_path),
            "status": "missing",
            "error": "目标游戏实例中不存在该配置文件",
            "changes": [],
            "warnings": [],
            "new_content": None,
        }

    original_text = file_path.read_text(encoding="utf-8", errors="replace")
    newline = "\r\n" if "\r\n" in original_text else "\n"
    lines = original_text.splitlines()

    # Track section stack in Forge .cfg (`section_name {` ... `}`) AND INI/ranks.txt (`[section]`)
    section_stack: list[str] = []
    line_sections: list[list[str]] = []
    for line in lines:
        s = line.strip()
        m_ini = re.match(r"^\[([^\]]+)\]$", s)
        if m_ini:
            section_stack = [_normalize_section_name(m_ini.group(1))]
            line_sections.append(list(section_stack))
            continue
        line_sections.append(list(section_stack))
        if s.endswith("{") and not s.startswith("#"):
            sec_name = _normalize_section_name(s[:-1])
            section_stack.append(sec_name)
        elif s == "}" and section_stack:
            section_stack.pop()

    updated_lines = list(lines)
    changes: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    already_ok: list[dict[str, Any]] = []

    for patch in patches:
        mode = (patch.get("mode") or "kv").strip().lower()
        if mode == "line_replace":
            wanted_key = (patch.get("key") or "").strip()
            wanted_val = str(patch.get("value") if patch.get("value") is not None else "").strip()
            if not wanted_key:
                continue
            already_idx = next((i for i, ln in enumerate(updated_lines) if wanted_val in ln), None)
            if already_idx is not None:
                already_ok.append(
                    {
                        "patch_id": patch.get("id"),
                        "name": patch.get("name") or wanted_key,
                        "line_no": already_idx + 1,
                        "key": wanted_key,
                        "value": wanted_val,
                    }
                )
                continue
            hit_idx = next((i for i, ln in enumerate(updated_lines) if wanted_key in ln), None)
            if hit_idx is None:
                warnings.append(
                    {
                        "patch_id": patch.get("id"),
                        "name": patch.get("name") or wanted_key,
                        "section": patch.get("section") or "",
                        "key": wanted_key,
                        "message": f"未在文件中找到匹配文本: {wanted_key}",
                    }
                )
                continue
            before_line = updated_lines[hit_idx]
            after_line = before_line.replace(wanted_key, wanted_val, 1)
            updated_lines[hit_idx] = after_line
            changes.append(
                {
                    "patch_id": patch.get("id"),
                    "name": patch.get("name") or wanted_key,
                    "line_no": hit_idx + 1,
                    "section": patch.get("section") or "",
                    "key": wanted_key,
                    "old_value": wanted_key,
                    "new_value": wanted_val,
                    "before_line": before_line,
                    "after_line": after_line,
                }
            )
            continue

        wanted_sec = _normalize_section_name(patch.get("section") or "")
        wanted_key = (patch.get("key") or "").strip()
        wanted_val = str(patch.get("value") if patch.get("value") is not None else "").strip()
        if not wanted_key:
            continue

        # Allow matching either exact `B:"Activate Pollution"` or bare `Activate Pollution` (ignoring quotes/type prefix)
        wanted_key_low = wanted_key.replace('"', "").lower()
        wanted_bare = wanted_key_low.split(":", 1)[-1]

        matched_idx: int | None = None
        fallback_idx: int | None = None

        for idx, line in enumerate(updated_lines):
            parsed = _parse_forge_cfg_key_line(line)
            if not parsed:
                continue
            _, key_str, _, _ = parsed
            key_low = key_str.replace('"', "").lower()
            key_bare = key_low.split(":", 1)[-1]

            key_matches = key_low == wanted_key_low or (":" not in wanted_key_low and key_bare == wanted_bare)
            if not key_matches:
                continue

            sec_path = line_sections[idx]
            if not wanted_sec:
                matched_idx = idx
                break
            if sec_path and (sec_path[-1] == wanted_sec or ".".join(sec_path) == wanted_sec):
                matched_idx = idx
                break
            if fallback_idx is None:
                fallback_idx = idx

        use_idx = matched_idx if matched_idx is not None else (fallback_idx if not wanted_sec else None)
        if use_idx is None:
            warnings.append(
                {
                    "patch_id": patch.get("id"),
                    "name": patch.get("name") or wanted_key,
                    "section": patch.get("section") or "",
                    "key": wanted_key,
                    "message": f"未在文件中找到匹配项（段: {patch.get('section') or '任意'}, 键: {wanted_key}）",
                }
            )
            continue

        indent, key_str, sep, cur_val = _parse_forge_cfg_key_line(updated_lines[use_idx])  # type: ignore[misc]
        if cur_val == wanted_val:
            already_ok.append(
                {
                    "patch_id": patch.get("id"),
                    "name": patch.get("name") or wanted_key,
                    "line_no": use_idx + 1,
                    "key": key_str,
                    "value": cur_val,
                }
            )
            continue

        before_line = updated_lines[use_idx]
        after_line = f"{indent}{key_str}{sep}{wanted_val}"
        updated_lines[use_idx] = after_line
        changes.append(
            {
                "patch_id": patch.get("id"),
                "name": patch.get("name") or wanted_key,
                "line_no": use_idx + 1,
                "section": ".".join(line_sections[use_idx]),
                "key": key_str,
                "before_value": cur_val,
                "after_value": wanted_val,
                "before_line": before_line,
                "after_line": after_line,
            }
        )

    new_content = newline.join(updated_lines) + (newline if original_text.endswith(("\n", "\r")) else "")
    status = "changed" if changes else ("warning" if warnings else "unchanged")

    return {
        "file_path": rel_display,
        "abs_path": str(file_path),
        "status": status,
        "changes": changes,
        "already_ok": already_ok,
        "warnings": warnings,
        "new_content": new_content if changes else None,
    }


def preview_config_patches(cfg: dict[str, Any]) -> dict[str, Any]:
    """Compute a dry-run Diff preview for all enabled config patches against game_instance_dir."""
    sync_cfg = cfg.get("sync") or {}
    target_str = (sync_cfg.get("game_instance_dir") or "").strip()
    if not target_str:
        return {"ok": False, "error": "请先填写目标 GTNH 游戏实例目录（如 .minecraft 路径）"}

    dst_root = Path(target_str)
    if not dst_root.exists() or not dst_root.is_dir():
        return {"ok": False, "error": f"目标目录不存在: {dst_root}"}

    enabled_patches = [p for p in (cfg.get("config_patches") or []) if p.get("enabled", True)]
    by_file: dict[str, list[dict[str, Any]]] = {}
    for p in enabled_patches:
        fp = (p.get("file_path") or "").strip().replace("\\", "/")
        if fp:
            by_file.setdefault(fp, []).append(p)

    file_results: list[dict[str, Any]] = []
    total_changes = 0
    total_unchanged = 0
    total_warnings = 0

    for rel_fp, plist in by_file.items():
        abs_fp = (dst_root / rel_fp).resolve()
        # Security guard: stay inside dst_root
        try:
            abs_fp.relative_to(dst_root.resolve())
        except ValueError:
            file_results.append(
                {
                    "file_path": rel_fp,
                    "status": "error",
                    "error": "非法路径（越出游戏实例目录）",
                    "changes": [],
                    "warnings": [],
                }
            )
            continue

        res = compute_file_patches(abs_fp, plist)
        total_changes += len(res.get("changes") or [])
        total_unchanged += len(res.get("already_ok") or [])
        total_warnings += len(res.get("warnings") or [])
        # Strip full new_content from API preview response
        preview_item = {k: v for k, v in res.items() if k != "new_content"}
        file_results.append(preview_item)

    return {
        "ok": True,
        "dst_root": str(dst_root),
        "files": file_results,
        "summary": {
            "files_total": len(file_results),
            "changes": total_changes,
            "unchanged": total_unchanged,
            "warnings": total_warnings,
        },
    }


def apply_config_patches(cfg: dict[str, Any]) -> dict[str, Any]:
    """Backup target .cfg files and apply all enabled config patches."""
    sync_cfg = cfg.get("sync") or {}
    target_str = (sync_cfg.get("game_instance_dir") or "").strip()
    if not target_str:
        return {"ok": False, "error": "请先填写目标 GTNH 游戏实例目录"}

    dst_root = Path(target_str)
    if not dst_root.exists() or not dst_root.is_dir():
        return {"ok": False, "error": f"目标目录不存在: {dst_root}"}

    backup_enabled = bool(sync_cfg.get("backup_before_overwrite", True))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_root = dst_root / "_private_sync_backup" / f"{stamp}_cfg"

    enabled_patches = [p for p in (cfg.get("config_patches") or []) if p.get("enabled", True)]
    by_file: dict[str, list[dict[str, Any]]] = {}
    for p in enabled_patches:
        fp = (p.get("file_path") or "").strip().replace("\\", "/")
        if fp:
            by_file.setdefault(fp, []).append(p)

    applied_files: list[str] = []
    applied_changes = 0
    errors: list[str] = []

    for rel_fp, plist in by_file.items():
        abs_fp = (dst_root / rel_fp).resolve()
        try:
            abs_fp.relative_to(dst_root.resolve())
        except ValueError:
            errors.append(f"非法路径: {rel_fp}")
            continue

        res = compute_file_patches(abs_fp, plist)
        if res.get("new_content") is None:
            continue

        try:
            if backup_enabled:
                bak_dst = bak_root / rel_fp
                bak_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(abs_fp), str(bak_dst))
            abs_fp.write_text(res["new_content"], encoding="utf-8")
            applied_files.append(rel_fp)
            applied_changes += len(res.get("changes") or [])
        except Exception as e:
            errors.append(f"{rel_fp}: {e}")

    return {
        "ok": len(errors) == 0,
        "applied_files": applied_files,
        "applied_changes": applied_changes,
        "errors": errors,
        "backup_dir": str(bak_root) if (backup_enabled and bak_root.exists()) else "",
    }
