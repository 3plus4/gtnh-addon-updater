from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import new_project_id, now_iso
from .scanner import parse_filename_info, scan_local_files

_GITHUB_REPO_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
_GITHUB_ORG_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/?(?:\s|\)|$)")
_CURSEFORGE_RE = re.compile(r"https?://(?:www\.)?curseforge\.com/[^\s\)]+")
_MODRINTH_RE = re.compile(r"https?://(?:www\.)?modrinth\.com/[^\s\)]+")

_SECTION_MAP = {
    "辅助": ("utility", "installed", "mods"),
    "额外流程": ("content", "installed", "mods"),
    "等适配": ("utility", "waiting", "mods"),
    "考虑中": ("content", "considering", "mods"),
    "资源包": ("resourcepack", "installed", "resourcepacks"),
    "光影": ("shaderpack", "installed", "shaderpacks"),
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def parse_mods_doc(doc_path: Path, gtnh_root: Path) -> dict[str, Any]:
    """Parse mods说明.md into structured project dicts + target version + disabled mods."""
    if not doc_path.exists():
        return {"error": f"找不到文件: {doc_path}", "projects": []}

    text = doc_path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()

    scanned = scan_local_files(gtnh_root)
    scanned_files = scanned["files"]

    target_version = ""
    disabled_mods: list[str] = []
    projects: list[dict[str, Any]] = []

    current_category = "utility"
    current_status = "installed"
    current_subdir = "mods"
    in_modifications = False

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith(">") or line.startswith("-D"):
            continue

        # Target GTNH version: 版本：2.9.0
        m_ver = re.match(r"^版本[：:]\s*([0-9.a-zA-Z_-]+)", line)
        if m_ver:
            target_version = m_ver.group(1).strip()
            continue

        # Section headers
        header_key = line.rstrip("：:").strip()
        if header_key == "修改内容":
            in_modifications = True
            continue
        if header_key in _SECTION_MAP:
            in_modifications = False
            current_category, current_status, current_subdir = _SECTION_MAP[header_key]
            continue

        if in_modifications:
            m_dis = re.search(r"禁用\s*([^\s]+\.jar)", line, re.IGNORECASE)
            if m_dis:
                disabled_mods.append(m_dis.group(1).strip())
            continue

        # Parse project line
        gh_match = _GITHUB_REPO_RE.search(line)
        cf_match = _CURSEFORGE_RE.search(line)
        mr_match = _MODRINTH_RE.search(line)
        org_match = None if gh_match else _GITHUB_ORG_RE.search(line)

        # Extract leading filename/token before '[' or whitespace
        before_bracket = line.split("[", 1)[0].strip()
        leading_token = before_bracket.split()[0] if before_bracket else ""

        # Extract bracket label as display name if present
        label_match = re.search(r"\[([^\[\]]+)\]", line)
        label = label_match.group(1).strip().strip("*") if label_match else ""

        # Extract trailing note after last ')'
        note = ""
        if ")" in line:
            after_paren = line.rsplit(")", 1)[-1].strip()
            if after_paren:
                note = after_paren
        elif before_bracket and " " in before_bracket:
            note = before_bracket.split(" ", 1)[1].strip()

        source_type = "manual"
        owner = ""
        repo = ""
        external_id = ""
        source_url = ""

        if gh_match:
            source_type = "github"
            owner = gh_match.group(1)
            repo = gh_match.group(2).rstrip("/").removesuffix(".git")
            source_url = f"https://github.com/{owner}/{repo}"
        elif cf_match:
            source_type = "curseforge"
            source_url = cf_match.group(0)
            m_cf_slug = re.search(r"curseforge\.com/minecraft/[^/]+/([A-Za-z0-9_.-]+)", source_url, re.IGNORECASE)
            if m_cf_slug:
                external_id = m_cf_slug.group(1)
        elif mr_match:
            source_type = "modrinth"
            source_url = mr_match.group(0)
            m_mr_slug = re.search(
                r"modrinth\.com/(?:mod|plugin|datapack|shader|resourcepack|modpack|project)/([A-Za-z0-9_.-]+)",
                source_url,
                re.IGNORECASE,
            )
            if m_mr_slug:
                external_id = m_mr_slug.group(1)
        elif org_match:
            source_type = "manual"
            source_url = f"https://github.com/{org_match.group(1)}"
            note = (note + " (GitHub组织主页，请补充具体仓库名)").strip()

        # Skip lines that have neither URL nor recognizable versioned filename
        if source_type == "manual" and not leading_token:
            continue

        fn_info = parse_filename_info(leading_token) if leading_token else {"base_name": "", "norm_key": "", "version": ""}
        if label and len(label) > 32 and (":" in label or "：" in label):
            head, tail = re.split(r"[:：]", label, maxsplit=1)
            label = head.split("/")[-1].strip()
            note = (tail.strip() + (" " + note if note else "")).strip()
        display_name = label or repo or fn_info["base_name"] or leading_token

        # Determine local_prefix & multi_asset carefully
        local_prefix = fn_info["base_name"]
        local_patterns: list[str] = []
        multi_asset = False

        # Special check: if repo name matches a local file better than leading_token
        # (e.g., `nech-v0.1.5 中文搜索nei[Qz-UI库](.../Qz-UILib)` where Qz-UILib -> qz_uilib-4.11.1.jar)
        if repo:
            repo_norm = _norm(repo)
            token_norm = fn_info["norm_key"]
            repo_has_local = any(
                f["subdir"] == current_subdir and (repo_norm in f["norm_key"] or f["norm_key"] in repo_norm)
                for f in scanned_files
                if len(f["norm_key"]) >= 3
            )
            token_matches_repo = bool(token_norm and (token_norm in repo_norm or repo_norm in token_norm))
            if repo_has_local and not token_matches_repo:
                local_prefix = repo

        # Check notes like "包含gtnrlib" for multi-asset repos
        m_inc = re.search(r"包含\s*([A-Za-z0-9_.-]+)", note)
        if m_inc:
            extra_lib = m_inc.group(1).strip()
            multi_asset = True
            if local_prefix:
                local_patterns.append(f"^{re.escape(local_prefix)}")
            local_patterns.append(f"^{re.escape(extra_lib)}")

        # Auto-enable prerelease if current version looks like rc / preview / alpha / beta
        include_prerelease = bool(
            re.search(r"(rc|preview|alpha|beta|pre|nightly)", leading_token, re.IGNORECASE)
        )

        # Auto-infer asset_regex for version-specific builds like gtnh2.9.0
        asset_regex = ""
        if re.search(r"gtnh2\.9", leading_token, re.IGNORECASE):
            asset_regex = r"gtnh2\.9"

        projects.append(
            {
                "id": new_project_id(),
                "name": display_name,
                "source_type": source_type,
                "owner": owner,
                "repo": repo,
                "external_id": external_id,
                "source_url": source_url,
                "category": current_category,
                "status": current_status,
                "target_subdir": current_subdir,
                "local_prefix": local_prefix,
                "local_patterns": local_patterns,
                "local_files": [],
                "asset_regex": asset_regex,
                "multi_asset": multi_asset,
                "include_prerelease": include_prerelease,
                "doc_version_hint": fn_info["version"],
                "note": note,
            }
        )

    return {
        "target_gtnh_version": target_version,
        "disabled_mods": disabled_mods,
        "projects": projects,
    }


def merge_imported_projects(
    existing: list[dict[str, Any]], imported: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Merge imported projects into existing list without creating duplicates."""
    by_gh: dict[str, int] = {}
    by_url: dict[str, int] = {}
    by_name: dict[str, int] = {}

    merged = [dict(p) for p in existing]
    for idx, p in enumerate(merged):
        if p.get("owner") and p.get("repo"):
            by_gh[f"{p['owner'].lower()}/{p['repo'].lower()}"] = idx
        if p.get("source_url"):
            by_url[p["source_url"].lower()] = idx
        by_name[_norm(p.get("name", ""))] = idx

    added = 0
    updated = 0
    for imp in imported:
        match_idx = None
        if imp.get("owner") and imp.get("repo"):
            match_idx = by_gh.get(f"{imp['owner'].lower()}/{imp['repo'].lower()}")
        if match_idx is None and imp.get("source_url"):
            match_idx = by_url.get(imp["source_url"].lower())
        if match_idx is None:
            match_idx = by_name.get(_norm(imp.get("name", "")))

        if match_idx is not None:
            cur = merged[match_idx]
            # Preserve user customizations (id, asset_regex, local_files) while updating metadata if empty
            if not cur.get("note") and imp.get("note"):
                cur["note"] = imp["note"]
            if not cur.get("local_patterns") and imp.get("local_patterns"):
                cur["local_patterns"] = imp["local_patterns"]
                cur["multi_asset"] = imp.get("multi_asset", cur.get("multi_asset", False))
            if imp.get("doc_version_hint"):
                cur["doc_version_hint"] = imp["doc_version_hint"]
            updated += 1
        else:
            merged.append(imp)
            idx = len(merged) - 1
            if imp.get("owner") and imp.get("repo"):
                by_gh[f"{imp['owner'].lower()}/{imp['repo'].lower()}"] = idx
            if imp.get("source_url"):
                by_url[imp["source_url"].lower()] = idx
            by_name[_norm(imp.get("name", ""))] = idx
            added += 1

    return merged, {"added": added, "updated": updated, "total": len(merged)}


def writeback_mods_doc(
    doc_path: Path,
    projects: list[dict[str, Any]],
    scanned_files: list[dict[str, Any]],
    match_fn,
) -> dict[str, Any]:
    """Update version strings and date stamp in mods说明.md (creates a .bak backup first)."""
    if not doc_path.exists():
        return {"ok": False, "error": f"找不到文件: {doc_path}"}

    original = doc_path.read_text(encoding="utf-8", errors="ignore")
    bak_path = doc_path.with_suffix(".md.bak")
    bak_path.write_text(original, encoding="utf-8")

    # Build lookup: github owner/repo -> latest local filename stem
    repo_to_stem: dict[str, str] = {}
    for p in projects:
        if p.get("owner") and p.get("repo"):
            matched = match_fn(p, scanned_files)
            if matched:
                # Pick primary file (prefer non-lib if multiple)
                primary = matched[0]
                for m in matched:
                    if "lib" not in m["filename"].lower():
                        primary = m
                        break
                repo_to_stem[f"{p['owner'].lower()}/{p['repo'].lower()}"] = Path(primary["filename"]).stem

    new_lines: list[str] = []
    updated_count = 0
    today_short = now_iso()[2:10].replace("-", "/")  # e.g. 26/11/26

    for line in original.splitlines():
        if re.match(r"^>\s*\d{2}/\d{1,2}/\d{1,2}\s*$", line.strip()):
            new_lines.append(f"> {today_short}")
            continue

        gh_match = _GITHUB_REPO_RE.search(line)
        if gh_match:
            key = f"{gh_match.group(1).lower()}/{gh_match.group(2).rstrip('/').removesuffix('.git').lower()}"
            new_stem = repo_to_stem.get(key)
            if new_stem and "[" in line:
                prefix, rest = line.split("[", 1)
                prefix_stripped = prefix.strip()
                # Only replace if prefix is a single filename token (avoid clobbering multi-word notes like nech + Qz-UI)
                if prefix_stripped and " " not in prefix_stripped:
                    if prefix_stripped != new_stem:
                        trailing_space = " " if prefix.endswith(" ") else ""
                        line = f"{new_stem}{trailing_space}[{rest}"
                        updated_count += 1
        new_lines.append(line)

    doc_path.write_text("\n".join(new_lines), encoding="utf-8")
    return {"ok": True, "updated_lines": updated_count, "backup": str(bak_path)}
