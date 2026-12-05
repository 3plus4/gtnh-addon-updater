from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from .config import now_iso


def build_opener(cfg: dict[str, Any]) -> urllib.request.OpenerDirector:
    proxy_url = (cfg.get("proxy_url") or "").strip()
    if proxy_url:
        handler = urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        return urllib.request.build_opener(handler)
    if cfg.get("use_system_proxy", True):
        return urllib.request.build_opener()
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def github_get_json(url: str, cfg: dict[str, Any], timeout: int = 20) -> tuple[Any, dict[str, str]]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "GTNH-Mod-Updater/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = (cfg.get("github_token") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    opener = build_opener(cfg)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        return json.loads(raw), resp_headers


def filter_assets(
    assets: list[dict[str, Any]],
    cfg: dict[str, Any],
    project: dict[str, Any],
) -> list[dict[str, Any]]:
    """Filter release assets to candidate downloadable mod/pack files."""
    subdir = project.get("target_subdir") or "mods"
    allowed_exts = (".jar",) if subdir == "mods" else (".zip", ".jar", ".7z")
    exclude_kws = [kw.lower() for kw in (cfg.get("exclude_asset_keywords") or [])]
    asset_regex = (project.get("asset_regex") or "").strip()

    filtered: list[dict[str, Any]] = []
    for a in assets:
        name = a.get("name") or ""
        low = name.lower()
        if not any(low.endswith(ext) for ext in allowed_exts):
            continue
        if any(kw in low for kw in exclude_kws):
            continue
        if asset_regex:
            try:
                if not re.search(asset_regex, name, re.IGNORECASE):
                    continue
            except re.error:
                pass
        filtered.append(
            {
                "id": a.get("id"),
                "name": name,
                "size": a.get("size", 0),
                "download_url": a.get("browser_download_url", ""),
                "download_count": a.get("download_count", 0),
                "updated_at": a.get("updated_at", ""),
            }
        )

    # Fallback: if regex filtered everything out, return non-excluded assets so user can pick
    if not filtered and asset_regex:
        for a in assets:
            name = a.get("name") or ""
            low = name.lower()
            if any(low.endswith(ext) for ext in allowed_exts) and not any(kw in low for kw in exclude_kws):
                filtered.append(
                    {
                        "id": a.get("id"),
                        "name": name,
                        "size": a.get("size", 0),
                        "download_url": a.get("browser_download_url", ""),
                        "download_count": a.get("download_count", 0),
                        "updated_at": a.get("updated_at", ""),
                    }
                )
    return filtered


def evaluate_keyword_compat(
    release: dict[str, Any],
    target_gtnh_version: str,
) -> dict[str, Any]:
    """Fast heuristic check for GTNH version compatibility signals in release metadata."""
    target = (target_gtnh_version or "2.9.0").strip()
    major_minor = ".".join(target.split(".")[:2])  # e.g. "2.9"

    haystack = "\n".join(
        [
            release.get("tag_name") or "",
            release.get("name") or "",
            release.get("body") or "",
            " ".join(a.get("name") or "" for a in (release.get("assets") or [])),
        ]
    )
    low = haystack.lower()

    signals: list[str] = []
    status = "unknown"

    if target.lower() in low or re.search(rf"\b(?:gtnh[\s_-]*)?{re.escape(major_minor)}(?:\.\d+|x)?\b", low):
        status = "compatible"
        signals.append(f"提及 GTNH {major_minor}/{target}")

    # Detect mentions of older GTNH versions (2.7 / 2.8) without mentioning target
    if status == "unknown":
        older = re.findall(r"\b(?:gtnh[\s_-]*)?(2\.[5678](?:\.\d+)?)\b", low)
        if older:
            status = "older_version"
            signals.append(f"仅提及旧版 GTNH {', '.join(sorted(set(older)))}")

    # Detect Java version mentions
    java_hits = re.findall(r"\b(?:java|jdk)\s*(?:17|21|25)\b", low)
    if java_hits:
        signals.append("提及 " + "/".join(sorted(set(j.upper() for j in java_hits))))

    # Detect breaking change warnings
    if re.search(r"\b(breaking|incompatible|reset config|migrate|破坏性|不兼容|重置配置)\b", low):
        signals.append("含注意事项/破坏性变更")

    return {
        "status": status,  # compatible | older_version | unknown
        "signals": signals,
    }


def check_github_project(project: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Fetch latest releases for a single GitHub project."""
    owner = (project.get("owner") or "").strip()
    repo = (project.get("repo") or "").strip()
    if not owner or not repo:
        return {
            "ok": False,
            "error": "未配置 GitHub 仓库 (owner/repo)",
            "checked_at": now_iso(),
        }

    url = f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=10"
    try:
        releases, headers = github_get_json(url, cfg)
    except urllib.error.HTTPError as e:
        msg = f"HTTP {e.code}"
        if e.code == 403:
            msg = "GitHub API 限流 (403)，请在设置中填写 GitHub Token"
        elif e.code == 404:
            msg = "仓库不存在或无访问权限 (404)"
        return {"ok": False, "error": msg, "checked_at": now_iso()}
    except Exception as e:
        return {"ok": False, "error": f"网络错误: {e}", "checked_at": now_iso()}

    rate_remaining = headers.get("x-ratelimit-remaining", "")
    rate_limit = headers.get("x-ratelimit-limit", "")

    if not isinstance(releases, list) or not releases:
        return {
            "ok": True,
            "has_release": False,
            "latest": None,
            "recent_releases": [],
            "rate_remaining": rate_remaining,
            "rate_limit": rate_limit,
            "checked_at": now_iso(),
        }

    include_pre = bool(project.get("include_prerelease", False))
    non_draft = [r for r in releases if not r.get("draft")]
    eligible = non_draft if include_pre else [r for r in non_draft if not r.get("prerelease")]
    if not eligible:
        eligible = non_draft  # fallback to prerelease if repo only publishes prereleases

    if not eligible:
        return {
            "ok": True,
            "has_release": False,
            "latest": None,
            "recent_releases": [],
            "rate_remaining": rate_remaining,
            "rate_limit": rate_limit,
            "checked_at": now_iso(),
        }

    target_gtnh = cfg.get("target_gtnh_version", "2.9.0")

    def pack_release(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": r.get("id"),
            "tag_name": r.get("tag_name") or "",
            "name": r.get("name") or r.get("tag_name") or "",
            "prerelease": bool(r.get("prerelease")),
            "published_at": (r.get("published_at") or "").replace("T", " ").replace("Z", ""),
            "html_url": r.get("html_url") or "",
            "body": r.get("body") or "",
            "assets": filter_assets(r.get("assets") or [], cfg, project),
            "keyword_compat": evaluate_keyword_compat(r, target_gtnh),
        }

    packed_list = [pack_release(r) for r in eligible[:6]]
    return {
        "ok": True,
        "has_release": True,
        "latest": packed_list[0],
        "recent_releases": packed_list,
        "rate_remaining": rate_remaining,
        "rate_limit": rate_limit,
        "checked_at": now_iso(),
    }


def fetch_repo_context_for_ai(project: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Gather repo info, recent releases, and recent commits for AI compatibility analysis."""
    owner = (project.get("owner") or "").strip()
    repo = (project.get("repo") or "").strip()
    ctx: dict[str, Any] = {
        "repo": f"{owner}/{repo}",
        "description": "",
        "pushed_at": "",
        "releases": [],
        "recent_commits": [],
    }
    if not owner or not repo:
        return ctx

    # 1. Repo info
    try:
        info, _ = github_get_json(f"https://api.github.com/repos/{owner}/{repo}", cfg, timeout=15)
        if isinstance(info, dict):
            ctx["description"] = info.get("description") or ""
            ctx["pushed_at"] = info.get("pushed_at") or ""
            ctx["topics"] = info.get("topics") or []
    except Exception:
        pass

    # 2. Recent releases (up to 5)
    try:
        rels, _ = github_get_json(f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=5", cfg, timeout=15)
        if isinstance(rels, list):
            for r in rels:
                if r.get("draft"):
                    continue
                ctx["releases"].append(
                    {
                        "tag": r.get("tag_name") or "",
                        "name": r.get("name") or "",
                        "prerelease": bool(r.get("prerelease")),
                        "published_at": r.get("published_at") or "",
                        "assets": [a.get("name") for a in (r.get("assets") or [])[:8]],
                        "body": (r.get("body") or "")[:1500],
                    }
                )
    except Exception:
        pass

    # 3. Recent commits (up to 10) — critical for mods in "等适配" without a new release yet
    try:
        commits, _ = github_get_json(f"https://api.github.com/repos/{owner}/{repo}/commits?per_page=10", cfg, timeout=15)
        if isinstance(commits, list):
            for c in commits:
                commit_obj = c.get("commit") or {}
                msg = (commit_obj.get("message") or "").splitlines()[0][:160]
                date = ((commit_obj.get("author") or {}).get("date") or "")[:10]
                ctx["recent_commits"].append(f"[{date}] {msg}")
    except Exception:
        pass

    return ctx
