from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .config import now_iso
from .github_client import build_opener, check_github_project, evaluate_keyword_compat, fetch_repo_context_for_ai


_MODRINTH_URL_RE = re.compile(
    r"https?://(?:www\.)?modrinth\.com/(?:mod|plugin|datapack|shader|resourcepack|modpack|project)/([A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)
_CURSEFORGE_URL_RE = re.compile(
    r"https?://(?:www\.)?curseforge\.com/minecraft/([^/]+)/([A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)

_CF_CLASS_IDS = {
    "mc-mods": 6,
    "texture-packs": 12,
    "shaders": 6552,
    "customization": 4546,
    "modpacks": 4471,
}


def parse_source_url(url: str) -> dict[str, str]:
    """Detect source_type and identifiers from a GitHub, Modrinth, or CurseForge URL."""
    u = (url or "").strip()
    m_gh = re.search(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", u, re.IGNORECASE)
    if m_gh:
        return {
            "source_type": "github",
            "owner": m_gh.group(1),
            "repo": m_gh.group(2).rstrip("/").removesuffix(".git"),
        }
    m_mr = _MODRINTH_URL_RE.search(u)
    if m_mr:
        return {
            "source_type": "modrinth",
            "external_id": m_mr.group(1),
        }
    m_cf = _CURSEFORGE_URL_RE.search(u)
    if m_cf:
        return {
            "source_type": "curseforge",
            "external_id": m_cf.group(2),
            "cf_section": m_cf.group(1).lower(),
        }
    return {"source_type": "manual"}


def _http_get_json(url: str, cfg: dict[str, Any], headers: dict[str, str] | None = None, timeout: int = 20) -> Any:
    hdrs = {"User-Agent": "GTNH-Mod-Updater/1.1", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    opener = build_opener(cfg)
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def check_modrinth_project(project: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Fetch latest versions for a Modrinth project via public Modrinth API v2."""
    slug = (project.get("external_id") or "").strip()
    if not slug:
        parsed = parse_source_url(project.get("source_url") or "")
        slug = parsed.get("external_id", "")
    if not slug:
        return {"ok": False, "error": "未配置 Modrinth 项目 Slug / URL", "checked_at": now_iso()}

    url = f"https://api.modrinth.com/v2/project/{urllib.parse.quote(slug)}/version"
    try:
        versions = _http_get_json(url, cfg)
    except urllib.error.HTTPError as e:
        msg = "Modrinth 项目不存在 (404)" if e.code == 404 else f"Modrinth HTTP {e.code}"
        return {"ok": False, "error": msg, "checked_at": now_iso()}
    except Exception as e:
        return {"ok": False, "error": f"Modrinth 网络错误: {e}", "checked_at": now_iso()}

    if not isinstance(versions, list) or not versions:
        return {
            "ok": True,
            "has_release": False,
            "latest": None,
            "recent_releases": [],
            "checked_at": now_iso(),
        }

    include_pre = bool(project.get("include_prerelease", False))
    subdir = project.get("target_subdir") or "mods"

    # For mods, prefer 1.7.10 versions if any exist; otherwise keep all
    if subdir == "mods":
        v1710 = [v for v in versions if "1.7.10" in (v.get("game_versions") or [])]
        if v1710:
            versions = v1710

    eligible = versions if include_pre else [v for v in versions if v.get("version_type") == "release"]
    if not eligible:
        eligible = versions

    target_gtnh = cfg.get("target_gtnh_version", "2.9.0")
    asset_regex = (project.get("asset_regex") or "").strip()
    packed: list[dict[str, Any]] = []

    for v in eligible[:8]:
        files = v.get("files") or []
        assets = []
        for f in files:
            fname = f.get("filename") or ""
            if asset_regex:
                try:
                    if not re.search(asset_regex, fname, re.IGNORECASE):
                        continue
                except re.error:
                    pass
            assets.append(
                {
                    "id": f.get("hashes", {}).get("sha1") or fname,
                    "name": fname,
                    "size": f.get("size", 0),
                    "download_url": f.get("url") or "",
                    "primary": bool(f.get("primary")),
                }
            )
        # Put primary file first
        assets.sort(key=lambda a: (not a.get("primary", False), a["name"]))
        if not assets and files:
            f0 = files[0]
            assets = [
                {
                    "id": f0.get("filename"),
                    "name": f0.get("filename") or "",
                    "size": f0.get("size", 0),
                    "download_url": f0.get("url") or "",
                }
            ]

        gv = ", ".join(v.get("game_versions") or [])
        loaders = ", ".join(v.get("loaders") or [])
        meta_prefix = f"[MC: {gv} | Loader: {loaders}]\n\n" if (gv or loaders) else ""
        rel_obj = {
            "id": v.get("id"),
            "tag_name": v.get("version_number") or v.get("name") or "",
            "name": v.get("name") or v.get("version_number") or "",
            "prerelease": v.get("version_type") != "release",
            "published_at": (v.get("date_published") or "").replace("T", " ").replace("Z", "")[:19],
            "html_url": f"https://modrinth.com/project/{slug}/version/{v.get('id')}",
            "body": meta_prefix + (v.get("changelog") or ""),
            "assets": assets,
        }
        rel_obj["keyword_compat"] = evaluate_keyword_compat(rel_obj, target_gtnh)
        packed.append(rel_obj)

    return {
        "ok": True,
        "has_release": bool(packed),
        "latest": packed[0] if packed else None,
        "recent_releases": packed,
        "checked_at": now_iso(),
    }


def _resolve_curseforge_mod_id(project: dict[str, Any], cfg: dict[str, Any], headers: dict[str, str]) -> tuple[int | None, str]:
    ext = (project.get("external_id") or "").strip()
    if ext.isdigit():
        return int(ext), ""

    parsed = parse_source_url(project.get("source_url") or "")
    slug = ext or parsed.get("external_id", "")
    cf_section = parsed.get("cf_section", "")
    if not slug:
        return None, "未配置 CurseForge 项目 ID 或 URL"

    params = {"gameId": "432", "slug": slug}
    if cf_section in _CF_CLASS_IDS:
        params["classId"] = str(_CF_CLASS_IDS[cf_section])
    search_url = "https://api.curseforge.com/v1/mods/search?" + urllib.parse.urlencode(params)
    data = _http_get_json(search_url, cfg, headers=headers)
    items = data.get("data") or []
    if not items and "classId" in params:
        # Retry without classId filter
        params.pop("classId", None)
        search_url = "https://api.curseforge.com/v1/mods/search?" + urllib.parse.urlencode(params)
        data = _http_get_json(search_url, cfg, headers=headers)
        items = data.get("data") or []
    if not items:
        return None, f"CurseForge 未找到项目: {slug}"
    return int(items[0]["id"]), ""


def check_curseforge_project(project: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Fetch latest files for a CurseForge project via CurseForge API v1."""
    api_key = (cfg.get("curseforge_api_key") or "").strip()
    if not api_key:
        return {
            "ok": False,
            "error": "CurseForge 官方 API 需要 API Key，请在「设置」中填写 CurseForge API Key",
            "checked_at": now_iso(),
        }

    headers = {"x-api-key": api_key}
    try:
        mod_id, err = _resolve_curseforge_mod_id(project, cfg, headers)
        if err or not mod_id:
            return {"ok": False, "error": err or "无法解析 CurseForge Mod ID", "checked_at": now_iso()}

        files_url = f"https://api.curseforge.com/v1/mods/{mod_id}/files?pageSize=15"
        resp = _http_get_json(files_url, cfg, headers=headers)
        files = resp.get("data") or []
    except urllib.error.HTTPError as e:
        msg = "CurseForge API Key 无效或被拒 (403)" if e.code == 403 else f"CurseForge HTTP {e.code}"
        return {"ok": False, "error": msg, "checked_at": now_iso()}
    except Exception as e:
        return {"ok": False, "error": f"CurseForge 网络错误: {e}", "checked_at": now_iso()}

    if not files:
        return {
            "ok": True,
            "has_release": False,
            "latest": None,
            "recent_releases": [],
            "checked_at": now_iso(),
        }

    include_pre = bool(project.get("include_prerelease", False))
    subdir = project.get("target_subdir") or "mods"

    # For mods, prefer 1.7.10 files if present
    if subdir == "mods":
        f1710 = [f for f in files if "1.7.10" in (f.get("gameVersions") or [])]
        if f1710:
            files = f1710

    # releaseType: 1=Release, 2=Beta, 3=Alpha
    eligible = files if include_pre else [f for f in files if f.get("releaseType") == 1]
    if not eligible:
        eligible = files

    target_gtnh = cfg.get("target_gtnh_version", "2.9.0")
    source_url = (project.get("source_url") or "").rstrip("/")
    packed: list[dict[str, Any]] = []

    for f in eligible[:8]:
        fid = f.get("id")
        fname = f.get("fileName") or ""
        dl_url = f.get("downloadUrl") or ""
        if not dl_url and fid and fname:
            # Standard CurseForge CDN fallback when API omits downloadUrl
            fid_str = str(fid)
            if len(fid_str) >= 5:
                dl_url = f"https://edge.forgecdn.net/files/{fid_str[:4]}/{int(fid_str[4:])}/{urllib.parse.quote(fname)}"

        gv = ", ".join(f.get("gameVersions") or [])
        body = f"MC 版本标签: {gv}\n文件名: {fname}"
        # Fetch changelog for top 1 file only (best effort)
        if len(packed) == 0 and fid:
            try:
                cl = _http_get_json(f"https://api.curseforge.com/v1/mods/{mod_id}/files/{fid}/changelog", cfg, headers=headers, timeout=10)
                cl_html = (cl.get("data") or "").strip()
                if cl_html:
                    cl_text = re.sub(r"<[^>]+>", "", cl_html).strip()
                    if cl_text:
                        body += "\n\n" + cl_text
            except Exception:
                pass

        rel_obj = {
            "id": fid,
            "tag_name": f.get("displayName") or fname,
            "name": f.get("displayName") or fname,
            "prerelease": f.get("releaseType", 1) != 1,
            "published_at": (f.get("fileDate") or "").replace("T", " ").replace("Z", "")[:19],
            "html_url": f"{source_url}/files/{fid}" if source_url else f"https://www.curseforge.com/minecraft/mc-mods",
            "body": body,
            "assets": [
                {
                    "id": fid,
                    "name": fname,
                    "size": f.get("fileLength", 0),
                    "download_url": dl_url,
                }
            ]
            if fname
            else [],
        }
        rel_obj["keyword_compat"] = evaluate_keyword_compat(rel_obj, target_gtnh)
        packed.append(rel_obj)

    return {
        "ok": True,
        "has_release": bool(packed),
        "latest": packed[0] if packed else None,
        "recent_releases": packed,
        "cf_mod_id": mod_id,
        "checked_at": now_iso(),
    }


def check_any_project(project: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Unified release checker dispatching to GitHub, Modrinth, or CurseForge."""
    st = (project.get("source_type") or "manual").lower()
    if st == "github":
        return check_github_project(project, cfg)
    if st == "modrinth":
        return check_modrinth_project(project, cfg)
    if st == "curseforge":
        return check_curseforge_project(project, cfg)
    return {"ok": False, "error": "手动维护项目不支持自动检查", "checked_at": now_iso()}


def fetch_any_context_for_ai(project: dict[str, Any], cfg: dict[str, Any], cached_release: dict[str, Any] | None = None) -> dict[str, Any]:
    """Gather project release/commit context for AI compatibility analysis across providers."""
    st = (project.get("source_type") or "manual").lower()
    if st == "github":
        return fetch_repo_context_for_ai(project, cfg)

    # For Modrinth / CurseForge, use cached releases (or fetch fresh)
    rel_data = cached_release if (cached_release and cached_release.get("ok")) else check_any_project(project, cfg)
    releases = []
    for r in (rel_data.get("recent_releases") or [])[:4]:
        releases.append(
            {
                "tag": r.get("tag_name") or "",
                "name": r.get("name") or "",
                "prerelease": bool(r.get("prerelease")),
                "published_at": r.get("published_at") or "",
                "assets": [a.get("name") for a in (r.get("assets") or [])[:5]],
                "body": (r.get("body") or "")[:1200],
            }
        )
    return {
        "source_type": st,
        "source_url": project.get("source_url") or "",
        "releases": releases,
        "recent_commits": [],
    }
