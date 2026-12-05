from __future__ import annotations

import argparse
import concurrent.futures
import json
import mimetypes
import sys
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.ai_analyzer import analyze_projects_batch_with_ai, test_ai_connection
from core.config import (
    UPDATER_DIR,
    get_gtnh_root,
    load_config,
    load_state,
    new_project_id,
    now_iso,
    save_config,
    save_state,
)
from core.config_patcher import apply_config_patches, preview_config_patches
from core.importer import merge_imported_projects, parse_mods_doc, writeback_mods_doc
from core.providers import check_any_project, parse_source_url
from core.scanner import match_project_local_files, scan_local_files
from core.syncer import execute_sync, plan_sync
from core.updater import (
    list_backups,
    move_files_to_backup,
    restore_backup_file,
    uninstall_projects,
    update_project_files,
    versions_look_same,
)

TRACKABLE_SOURCES = ("github", "modrinth", "curseforge")

WEB_DIR = UPDATER_DIR / "web"


def build_dashboard() -> dict[str, Any]:
    cfg = load_config()
    state = load_state()
    gtnh_root = get_gtnh_root(cfg)
    scanned = scan_local_files(gtnh_root)
    scanned_files = scanned["files"]

    matched_rel_paths: set[str] = set()
    enriched_projects: list[dict[str, Any]] = []

    for proj in cfg.get("projects") or []:
        pid = proj["id"]
        local_files = match_project_local_files(proj, scanned_files)
        for lf in local_files:
            matched_rel_paths.add(lf["rel_path"])

        rel_cache = (state.get("releases") or {}).get(pid)
        ai_cache = (state.get("ai_analyses") or {}).get(pid)
        inst_rec = (state.get("installed") or {}).get(pid)

        latest = rel_cache.get("latest") if (rel_cache and rel_cache.get("ok")) else None
        update_state = "unchecked"
        if proj.get("source_type") not in TRACKABLE_SOURCES:
            update_state = "manual"
        elif rel_cache:
            if not rel_cache.get("ok"):
                update_state = "error"
            elif not rel_cache.get("has_release") or not latest:
                update_state = "no_release"
            elif proj.get("status") in ("waiting", "considering"):
                update_state = "watching"
            elif versions_look_same(local_files, latest, inst_rec):
                update_state = "up_to_date"
            else:
                update_state = "update_available"

        enriched_projects.append(
            {
                **proj,
                "local_matched": local_files,
                "release_info": rel_cache,
                "ai_analysis": ai_cache,
                "installed_record": inst_rec,
                "update_state": update_state,
            }
        )

    unmatched_files = [f for f in scanned_files if f["rel_path"] not in matched_rel_paths]

    stats = {
        "total_projects": len(enriched_projects),
        "trackable_projects": sum(1 for p in enriched_projects if p.get("source_type") in TRACKABLE_SOURCES),
        "updates_available": sum(1 for p in enriched_projects if p["update_state"] == "update_available"),
        "waiting_count": sum(1 for p in enriched_projects if p.get("status") == "waiting"),
        "duplicate_groups": len(scanned["duplicates"]),
        "unmatched_files": len(unmatched_files),
        "config_patches_enabled": sum(1 for p in (cfg.get("config_patches") or []) if p.get("enabled", True)),
        "local_counts": scanned["counts"],
    }

    return {
        "gtnh_root": str(gtnh_root),
        "mods_doc_path": cfg.get("mods_doc_path", ""),
        "target_gtnh_version": cfg.get("target_gtnh_version", "2.9.0"),
        "last_checked": state.get("last_checked"),
        "ai_configured": bool((cfg.get("ai") or {}).get("api_base") and (cfg.get("ai") or {}).get("model")),
        "has_github_token": bool((cfg.get("github_token") or "").strip()),
        "has_curseforge_key": bool((cfg.get("curseforge_api_key") or "").strip()),
        "game_instance_dir": (cfg.get("sync") or {}).get("game_instance_dir", ""),
        "stats": stats,
        "projects": enriched_projects,
        "config_patches": cfg.get("config_patches") or [],
        "duplicates": scanned["duplicates"],
        "unmatched_files": unmatched_files,
    }


def _sanitize_config_for_client(cfg: dict[str, Any]) -> dict[str, Any]:
    # Return full config (local-only tool on 127.0.0.1) without projects array to keep settings payload small
    out = dict(cfg)
    out.pop("projects", None)
    return out


class UpdaterHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        # Compact console logging
        sys.stdout.write(f"[HTTP] {self.address_string()} - {format % args}\n")

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            rel_path = "index.html"
        rel_path = rel_path.lstrip("/")
        file_path = (WEB_DIR / rel_path).resolve()
        try:
            file_path.relative_to(WEB_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not file_path.exists() or not file_path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(str(file_path))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/dashboard":
                self._send_json(build_dashboard())
            elif path == "/api/config":
                self._send_json(_sanitize_config_for_client(load_config()))
            elif path == "/api/backups":
                self._send_json({"backups": list_backups(load_config())})
            elif path == "/api/config-patches":
                self._send_json({"patches": load_config().get("config_patches") or []})
            elif path.startswith("/api/"):
                self._send_json({"ok": False, "error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
            else:
                self._serve_static(path)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            if path == "/api/config":
                cfg = load_config()
                for key in (
                    "gtnh_root",
                    "mods_doc_path",
                    "target_gtnh_version",
                    "github_token",
                    "curseforge_api_key",
                    "proxy_url",
                    "use_system_proxy",
                    "exclude_asset_keywords",
                ):
                    if key in body:
                        cfg[key] = body[key]
                if "ai" in body and isinstance(body["ai"], dict):
                    cfg["ai"].update(body["ai"])
                if "sync" in body and isinstance(body["sync"], dict):
                    cfg["sync"].update(body["sync"])
                save_config(cfg)
                self._send_json({"ok": True, "config": _sanitize_config_for_client(cfg)})

            elif path == "/api/import-doc":
                cfg = load_config()
                doc_path = Path(body.get("doc_path") or cfg.get("mods_doc_path") or "")
                gtnh_root = get_gtnh_root(cfg)
                parsed_doc = parse_mods_doc(doc_path, gtnh_root)
                if "error" in parsed_doc:
                    self._send_json({"ok": False, "error": parsed_doc["error"]}, HTTPStatus.BAD_REQUEST)
                    return

                replace_all = bool(body.get("replace_all", False))
                if replace_all:
                    cfg["projects"] = parsed_doc["projects"]
                    stats = {"added": len(parsed_doc["projects"]), "updated": 0, "total": len(parsed_doc["projects"])}
                else:
                    merged, stats = merge_imported_projects(cfg.get("projects") or [], parsed_doc["projects"])
                    cfg["projects"] = merged

                if parsed_doc.get("target_gtnh_version"):
                    cfg["target_gtnh_version"] = parsed_doc["target_gtnh_version"]
                if parsed_doc.get("disabled_mods"):
                    existing_dis = set((cfg.get("sync") or {}).get("disabled_mods") or [])
                    existing_dis.update(parsed_doc["disabled_mods"])
                    cfg["sync"]["disabled_mods"] = sorted(existing_dis)

                save_config(cfg)
                self._send_json({"ok": True, "import_stats": stats, "target_gtnh_version": cfg["target_gtnh_version"]})

            elif path == "/api/writeback-doc":
                cfg = load_config()
                doc_path = Path(cfg.get("mods_doc_path") or "")
                scanned = scan_local_files(get_gtnh_root(cfg))
                res = writeback_mods_doc(doc_path, cfg.get("projects") or [], scanned["files"], match_project_local_files)
                self._send_json(res)

            elif path == "/api/projects":
                cfg = load_config()
                url_str = (body.get("source_url") or "").strip()
                parsed_url = parse_source_url(url_str) if url_str else {}
                st = body.get("source_type") or parsed_url.get("source_type") or "github"
                proj = {
                    "id": new_project_id(),
                    "name": (body.get("name") or "").strip()
                    or (body.get("repo") or parsed_url.get("repo") or parsed_url.get("external_id") or "未命名项目"),
                    "source_type": st,
                    "owner": (body.get("owner") or parsed_url.get("owner") or "").strip(),
                    "repo": (body.get("repo") or parsed_url.get("repo") or "").strip(),
                    "external_id": (body.get("external_id") or parsed_url.get("external_id") or "").strip(),
                    "source_url": url_str,
                    "category": body.get("category") or "utility",
                    "status": body.get("status") or "installed",
                    "target_subdir": body.get("target_subdir") or "mods",
                    "local_prefix": (body.get("local_prefix") or "").strip(),
                    "local_patterns": body.get("local_patterns") or [],
                    "local_files": body.get("local_files") or [],
                    "asset_regex": (body.get("asset_regex") or "").strip(),
                    "multi_asset": bool(body.get("multi_asset", False)),
                    "include_prerelease": bool(body.get("include_prerelease", False)),
                    "note": (body.get("note") or "").strip(),
                }
                if proj["source_type"] == "github" and proj["owner"] and proj["repo"] and not proj["source_url"]:
                    proj["source_url"] = f"https://github.com/{proj['owner']}/{proj['repo']}"
                cfg.setdefault("projects", []).append(proj)
                save_config(cfg)
                self._send_json({"ok": True, "project": proj})

            elif path == "/api/check":
                cfg = load_config()
                state = load_state()
                ids = body.get("project_ids")
                projects = cfg.get("projects") or []
                targets = [
                    p
                    for p in projects
                    if p.get("source_type") in TRACKABLE_SOURCES and (not ids or p["id"] in ids)
                ]

                results: dict[str, Any] = {}
                max_workers = min(8, max(1, len(targets)))
                with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                    fut_map = {pool.submit(check_any_project, p, cfg): p["id"] for p in targets}
                    for fut in concurrent.futures.as_completed(fut_map):
                        pid = fut_map[fut]
                        try:
                            res = fut.result()
                        except Exception as e:
                            res = {"ok": False, "error": str(e), "checked_at": now_iso()}
                        results[pid] = res
                        state.setdefault("releases", {})[pid] = res

                state["last_checked"] = now_iso()
                save_state(state)
                ok_count = sum(1 for r in results.values() if r.get("ok"))
                err_count = len(results) - ok_count
                self._send_json(
                    {
                        "ok": True,
                        "checked": len(results),
                        "succeeded": ok_count,
                        "failed": err_count,
                        "results": results,
                    }
                )

            elif path == "/api/update":
                cfg = load_config()
                state = load_state()
                items = body.get("items") or []
                # items: [{project_id, release_id?, asset_names?}]
                proj_map = {p["id"]: p for p in (cfg.get("projects") or [])}
                outcomes: list[dict[str, Any]] = []

                for item in items:
                    pid = item.get("project_id")
                    proj = proj_map.get(pid)
                    if not proj:
                        outcomes.append({"project_id": pid, "ok": False, "error": "项目不存在"})
                        continue
                    rel_cache = (state.get("releases") or {}).get(pid) or {}
                    target_rel = rel_cache.get("latest")
                    req_rel_id = item.get("release_id")
                    if req_rel_id:
                        for r in rel_cache.get("recent_releases") or []:
                            if r.get("id") == req_rel_id:
                                target_rel = r
                                break
                    if not target_rel:
                        outcomes.append({"project_id": pid, "name": proj["name"], "ok": False, "error": "请先检查更新"})
                        continue

                    res = update_project_files(proj, target_rel, cfg, item.get("asset_names"))
                    res["project_id"] = pid
                    res["name"] = proj["name"]
                    if res.get("ok"):
                        state.setdefault("installed", {})[pid] = {
                            "tag": res["tag_name"],
                            "release_id": res["release_id"],
                            "files": res["installed_files"],
                            "updated_at": res["updated_at"],
                        }
                        # If project was waiting/considering, mark as installed
                        if proj.get("status") in ("waiting", "considering"):
                            proj["status"] = "installed"
                    outcomes.append(res)

                save_state(state)
                save_config(cfg)
                self._send_json({"ok": all(o.get("ok") for o in outcomes), "outcomes": outcomes})

            elif path == "/api/duplicates/clean":
                cfg = load_config()
                rel_paths = body.get("rel_paths") or []
                res = move_files_to_backup(rel_paths, cfg, reason="dedup")
                self._send_json(res)

            elif path == "/api/backups/restore":
                cfg = load_config()
                res = restore_backup_file(body.get("batch", ""), body.get("rel_path", ""), cfg)
                self._send_json(res)

            elif path == "/api/uninstall":
                cfg = load_config()
                state = load_state()
                res = uninstall_projects(
                    project_ids=body.get("project_ids") or [],
                    cfg=cfg,
                    state=state,
                    remove_local_files=bool(body.get("remove_local_files", True)),
                    remove_from_game_instance=bool(body.get("remove_from_game_instance", False)),
                    remove_from_list=bool(body.get("remove_from_list", False)),
                )
                save_config(cfg)
                save_state(state)
                self._send_json(res)

            elif path == "/api/config-patches":
                cfg = load_config()
                patch = {
                    "id": new_project_id(),
                    "enabled": bool(body.get("enabled", True)),
                    "name": (body.get("name") or "").strip() or (body.get("key") or "未命名补丁"),
                    "file_path": (body.get("file_path") or "").strip().replace("\\", "/"),
                    "section": (body.get("section") or "").strip(),
                    "key": (body.get("key") or "").strip(),
                    "value": str(body.get("value") if body.get("value") is not None else "").strip(),
                    "note": (body.get("note") or "").strip(),
                }
                if not patch["file_path"] or not patch["key"]:
                    self._send_json({"ok": False, "error": "文件路径和键名不能为空"}, HTTPStatus.BAD_REQUEST)
                    return
                cfg.setdefault("config_patches", []).append(patch)
                save_config(cfg)
                self._send_json({"ok": True, "patch": patch})

            elif path == "/api/config-patches/preview":
                cfg = load_config()
                if "game_instance_dir" in body and body["game_instance_dir"]:
                    cfg["sync"]["game_instance_dir"] = body["game_instance_dir"]
                    save_config(cfg)
                self._send_json(preview_config_patches(cfg))

            elif path == "/api/config-patches/apply":
                cfg = load_config()
                self._send_json(apply_config_patches(cfg))

            elif path == "/api/ai/test":
                cfg = load_config()
                # Allow testing unsaved form values from Settings modal
                if isinstance(body.get("ai"), dict):
                    cfg["ai"].update(body["ai"])
                self._send_json(test_ai_connection(cfg))

            elif path == "/api/ai/analyze":
                cfg = load_config()
                state = load_state()
                ids = body.get("project_ids") or []
                proj_map = {p["id"]: p for p in (cfg.get("projects") or [])}
                scanned = scan_local_files(get_gtnh_root(cfg))

                targets = [
                    (proj_map[pid], match_project_local_files(proj_map[pid], scanned["files"]))
                    for pid in ids
                    if pid in proj_map and proj_map[pid].get("source_type") in TRACKABLE_SOURCES
                ]
                results = analyze_projects_batch_with_ai(targets, cfg)
                for pid, res in results.items():
                    if res.get("ok"):
                        state.setdefault("ai_analyses", {})[pid] = res

                save_state(state)
                self._send_json({"ok": True, "results": results})

            elif path == "/api/sync/preview":
                cfg = load_config()
                if "game_instance_dir" in body:
                    cfg["sync"]["game_instance_dir"] = body["game_instance_dir"]
                    save_config(cfg)
                plan = plan_sync(cfg)
                if plan.get("ok") and (cfg.get("sync") or {}).get("apply_config_patches", True):
                    plan["config_patches_preview"] = preview_config_patches(cfg)
                self._send_json(plan)

            elif path == "/api/sync/execute":
                cfg = load_config()
                res = execute_sync(cfg)
                if (cfg.get("sync") or {}).get("apply_config_patches", True):
                    patch_res = apply_config_patches(cfg)
                    res["config_patches_result"] = patch_res
                    if patch_res.get("applied_changes"):
                        res.setdefault("done", []).append(
                            f"配置补丁: 修改 {len(patch_res['applied_files'])} 个文件，共 {patch_res['applied_changes']} 处"
                        )
                    if patch_res.get("errors"):
                        res.setdefault("errors", []).extend(patch_res["errors"])
                        res["ok"] = False
                self._send_json(res)

            else:
                self._send_json({"ok": False, "error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/projects/"):
                pid = path.split("/api/projects/", 1)[1].strip("/")
                body = self._read_json_body()
                cfg = load_config()
                for proj in cfg.get("projects") or []:
                    if proj["id"] == pid:
                        for k in (
                            "name",
                            "source_type",
                            "owner",
                            "repo",
                            "external_id",
                            "source_url",
                            "category",
                            "status",
                            "target_subdir",
                            "local_prefix",
                            "local_patterns",
                            "local_files",
                            "asset_regex",
                            "multi_asset",
                            "include_prerelease",
                            "note",
                        ):
                            if k in body:
                                proj[k] = body[k]
                        save_config(cfg)
                        self._send_json({"ok": True, "project": proj})
                        return
                self._send_json({"ok": False, "error": "项目不存在"}, HTTPStatus.NOT_FOUND)
            elif path.startswith("/api/config-patches/"):
                pid = path.split("/api/config-patches/", 1)[1].strip("/")
                body = self._read_json_body()
                cfg = load_config()
                for patch in cfg.get("config_patches") or []:
                    if patch["id"] == pid:
                        for k in ("enabled", "name", "file_path", "section", "key", "value", "note"):
                            if k in body:
                                patch[k] = body[k]
                        if "file_path" in patch:
                            patch["file_path"] = str(patch["file_path"]).strip().replace("\\", "/")
                        save_config(cfg)
                        self._send_json({"ok": True, "patch": patch})
                        return
                self._send_json({"ok": False, "error": "补丁不存在"}, HTTPStatus.NOT_FOUND)
            else:
                self._send_json({"ok": False, "error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/projects/"):
                pid = path.split("/api/projects/", 1)[1].strip("/")
                cfg = load_config()
                before = len(cfg.get("projects") or [])
                cfg["projects"] = [p for p in (cfg.get("projects") or []) if p["id"] != pid]
                if len(cfg["projects"]) == before:
                    self._send_json({"ok": False, "error": "项目不存在"}, HTTPStatus.NOT_FOUND)
                    return
                save_config(cfg)
                self._send_json({"ok": True})
            elif path.startswith("/api/config-patches/"):
                pid = path.split("/api/config-patches/", 1)[1].strip("/")
                cfg = load_config()
                before = len(cfg.get("config_patches") or [])
                cfg["config_patches"] = [p for p in (cfg.get("config_patches") or []) if p["id"] != pid]
                if len(cfg["config_patches"]) == before:
                    self._send_json({"ok": False, "error": "补丁不存在"}, HTTPStatus.NOT_FOUND)
                    return
                save_config(cfg)
                self._send_json({"ok": True})
            else:
                self._send_json({"ok": False, "error": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main() -> None:
    parser = argparse.ArgumentParser(description="GTNH 私货模组自动更新工具")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    # Auto-import mods说明.md on very first run if config has 0 projects
    cfg = load_config()
    if not cfg.get("projects"):
        doc_path = Path(cfg.get("mods_doc_path") or "")
        if doc_path.exists():
            parsed = parse_mods_doc(doc_path, get_gtnh_root(cfg))
            if parsed.get("projects"):
                cfg["projects"] = parsed["projects"]
                if parsed.get("target_gtnh_version"):
                    cfg["target_gtnh_version"] = parsed["target_gtnh_version"]
                if parsed.get("disabled_mods"):
                    cfg["sync"]["disabled_mods"] = sorted(set(parsed["disabled_mods"]))
                save_config(cfg)
                print(f"[Init] 已自动从 {doc_path.name} 导入 {len(cfg['projects'])} 个项目")

    server = ThreadingHTTPServer((args.host, args.port), UpdaterHandler)
    url = f"http://{args.host}:{args.port}"
    print(f"========================================")
    print(f" GTNH 私货模组自动更新工具已启动")
    print(f" 访问地址: {url}")
    print(f" 私货目录: {get_gtnh_root(cfg)}")
    print(f" 按 Ctrl+C 停止服务")
    print(f"========================================")

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭服务...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
