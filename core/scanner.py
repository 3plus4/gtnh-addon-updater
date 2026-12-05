from __future__ import annotations

import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

TARGET_SUBDIRS = {
    "mods": (".jar", ".zip"),
    "resourcepacks": (".zip",),
    "shaderpacks": (".zip",),
}

# Match common version suffixes on Minecraft / GTNH mod filenames
_VERSION_SPLIT_RE = re.compile(
    r"(?:[-_.]v?(?:\d+(?:\.\d+)+(?:[-_.a-zA-Z0-9+]*)|upstream[-_.a-zA-Z0-9]*|mc\d+\.\d+(?:\.\d+)?[-_.a-zA-Z0-9]*|29x[-_.a-zA-Z0-9]*))$",
    re.IGNORECASE,
)
_EXPLICIT_VERSION_RE = re.compile(
    r"(?:[-_.])(v?\d+(?:\.\d+)+(?:[-_.](?:rc|beta|alpha|pre|p|gtnh|mc|r|forge)[\w.-]*|p\d+)?|(?:upstream|29x)[-_][\w.-]+)$",
    re.IGNORECASE,
)


def parse_filename_info(filename: str) -> dict[str, str]:
    """Extract normalized base key and version string from a mod/pack filename."""
    stem = Path(filename).stem
    version = ""
    base = stem

    m = _EXPLICIT_VERSION_RE.search(stem)
    if m:
        version = m.group(1).lstrip("vV")
        base = stem[: m.start()]
    else:
        m2 = _VERSION_SPLIT_RE.search(stem)
        if m2:
            version = m2.group(0).lstrip("-_.vV")
            base = stem[: m2.start()]

    # Handle cases like FpsReducer-mc1.7.10-1.10.3 or SmoothFont-1.7.10-1.15.3
    mc_ver = re.match(r"^(.+?)[-_](?:mc)?1\.7\.10[-_](.+)$", stem, re.IGNORECASE)
    if mc_ver:
        base = mc_ver.group(1)
        version = mc_ver.group(2).lstrip("vV")

    norm_key = re.sub(r"[^a-z0-9]+", "", base.lower())
    return {
        "stem": stem,
        "base_name": base,
        "norm_key": norm_key,
        "version": version,
    }


def read_jar_metadata(jar_path: Path) -> dict[str, str]:
    """Read mcmod.info or MANIFEST.MF from a .jar file (best-effort, fast)."""
    meta: dict[str, str] = {"modid": "", "name": "", "version": ""}
    if jar_path.suffix.lower() != ".jar":
        return meta
    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            names = set(zf.namelist())
            if "mcmod.info" in names:
                raw = zf.read("mcmod.info").decode("utf-8", errors="ignore").strip()
                # Strip control characters that break strict JSON in old 1.7.10 mods
                raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
                try:
                    parsed = json.loads(raw)
                    mod_list = parsed.get("modList") if isinstance(parsed, dict) else parsed
                    if isinstance(mod_list, list) and mod_list:
                        first = mod_list[0]
                        if isinstance(first, dict):
                            meta["modid"] = str(first.get("modid") or "").strip()
                            meta["name"] = str(first.get("name") or "").strip()
                            ver = str(first.get("version") or "").strip()
                            if ver and not ver.startswith("${") and not ver.startswith("@"):
                                meta["version"] = ver.lstrip("vV")
                except Exception:
                    # Regex fallback for malformed 1.7.10 mcmod.info
                    m_id = re.search(r'"modid"\s*:\s*"([^"]+)"', raw)
                    m_name = re.search(r'"name"\s*:\s*"([^"]+)"', raw)
                    m_ver = re.search(r'"version"\s*:\s*"([^"]+)"', raw)
                    if m_id:
                        meta["modid"] = m_id.group(1).strip()
                    if m_name:
                        meta["name"] = m_name.group(1).strip()
                    if m_ver and not m_ver.group(1).startswith(("${", "@")):
                        meta["version"] = m_ver.group(1).strip().lstrip("vV")

            if not meta["version"] and "META-INF/MANIFEST.MF" in names:
                mf = zf.read("META-INF/MANIFEST.MF").decode("utf-8", errors="ignore")
                for line in mf.splitlines():
                    if line.lower().startswith("implementation-version:"):
                        ver = line.split(":", 1)[1].strip()
                        if ver and not ver.startswith("${"):
                            meta["version"] = ver.lstrip("vV")
                            break
    except Exception:
        pass
    return meta


def scan_local_files(gtnh_root: Path) -> dict[str, Any]:
    """Scan mods/, resourcepacks/, shaderpacks/ and detect duplicate mods."""
    files: list[dict[str, Any]] = []
    for subdir, exts in TARGET_SUBDIRS.items():
        folder = gtnh_root / subdir
        if not folder.exists() or not folder.is_dir():
            continue
        for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in exts:
                continue
            stat = entry.stat()
            fn_info = parse_filename_info(entry.name)
            jar_meta = read_jar_metadata(entry) if subdir == "mods" else {"modid": "", "name": "", "version": ""}
            files.append(
                {
                    "subdir": subdir,
                    "filename": entry.name,
                    "rel_path": f"{subdir}/{entry.name}",
                    "abs_path": str(entry),
                    "size": stat.st_size,
                    "mtime": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "mtime_ts": stat.st_mtime,
                    "base_name": fn_info["base_name"],
                    "norm_key": fn_info["norm_key"],
                    "filename_version": fn_info["version"],
                    "jar_modid": jar_meta["modid"],
                    "jar_name": jar_meta["name"],
                    "jar_version": jar_meta["version"],
                    "detected_version": fn_info["version"] or jar_meta["version"],
                }
            )

    duplicates = detect_duplicates(files)
    return {
        "files": files,
        "duplicates": duplicates,
        "counts": {
            subdir: sum(1 for f in files if f["subdir"] == subdir)
            for subdir in TARGET_SUBDIRS
        },
    }


def detect_duplicates(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect multiple versions of the same mod in mods/ (by norm_key or jar_modid)."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in files:
        if f["subdir"] != "mods":
            continue
        # Prefer jar_modid when present and meaningful, else norm_key
        modid = (f.get("jar_modid") or "").lower().strip()
        if modid and modid not in ("examplemod", "mod", "unknown"):
            key = f"modid:{modid}"
        else:
            key = f"name:{f['norm_key']}"
        groups.setdefault(key, []).append(f)

    duplicates: list[dict[str, Any]] = []
    for key, items in groups.items():
        if len(items) > 1:
            # Sort oldest -> newest by version heuristic then mtime
            items_sorted = sorted(
                items,
                key=lambda x: (version_sort_key(x.get("detected_version") or ""), x["mtime_ts"]),
            )
            duplicates.append(
                {
                    "group_key": key,
                    "display_name": items_sorted[-1].get("jar_name") or items_sorted[-1]["base_name"],
                    "files": items_sorted,
                    "recommended_keep": items_sorted[-1]["rel_path"],
                    "recommended_remove": [x["rel_path"] for x in items_sorted[:-1]],
                }
            )
    return duplicates


def version_sort_key(ver: str) -> tuple:
    """Best-effort comparable key for semver/date/custom mod versions."""
    if not ver:
        return (0,)
    parts = re.findall(r"\d+|[a-zA-Z]+", ver.lower())
    out = []
    for p in parts:
        if p.isdigit():
            out.append((1, int(p), ""))
        else:
            # pre-release tags rank slightly lower than release if compared, keep simple
            rank = 0 if p in ("alpha", "beta", "rc", "pre", "preview") else 1
            out.append((rank, 0, p))
    return tuple(out)


def match_project_local_files(project: dict[str, Any], scanned_files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Match a configured project against scanned local files."""
    subdir = project.get("target_subdir") or "mods"
    candidates = [f for f in scanned_files if f["subdir"] == subdir]

    # 1. Explicit pinned filenames / glob-like prefixes
    explicit_files = project.get("local_files") or []
    matched: list[dict[str, Any]] = []
    if explicit_files:
        explicit_set = {x.lower() for x in explicit_files}
        for f in candidates:
            if f["filename"].lower() in explicit_set or f["rel_path"].lower() in explicit_set:
                matched.append(f)
        if matched:
            return matched

    # 2. Match by file_patterns (regexes)
    patterns = project.get("local_patterns") or []
    if patterns:
        for f in candidates:
            for pat in patterns:
                try:
                    if re.search(pat, f["filename"], re.IGNORECASE):
                        matched.append(f)
                        break
                except re.error:
                    pass
        if matched:
            return matched

    # 3. Match by local_prefix / norm_key / repo name / modid
    keys_to_try: list[str] = []
    for raw_k in (
        project.get("local_prefix"),
        project.get("repo"),
        project.get("name"),
    ):
        if raw_k:
            norm = re.sub(r"[^a-z0-9]+", "", raw_k.lower())
            if norm and len(norm) >= 3:
                keys_to_try.append(norm)

    for f in candidates:
        f_key = f["norm_key"]
        f_modid = re.sub(r"[^a-z0-9]+", "", (f.get("jar_modid") or "").lower())
        for k in keys_to_try:
            if k == f_key or (f_modid and k == f_modid):
                matched.append(f)
                break

    if matched:
        return matched

    # 4. Loose substring match on norm_key
    for f in candidates:
        f_key = f["norm_key"]
        if len(f_key) < 4:
            continue
        for k in keys_to_try:
            if len(k) >= 4 and (k in f_key or f_key in k):
                matched.append(f)
                break

    return matched
