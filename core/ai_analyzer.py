from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any

from .config import now_iso
from .github_client import build_opener
from .providers import fetch_any_context_for_ai


SINGLE_SYSTEM_PROMPT = """你是一位资深的 Minecraft GTNH (GregTech: New Horizons) 整合包模组维护专家。
用户正在维护一份 GTNH 私货模组清单，需要你根据某个仓库的 Release 说明、文件名、仓库介绍和最近提交记录，完成两件事：
1. 判断该模组对目标 GTNH 版本的适配情况；
2. 对比用户本地已安装版本，用简洁中文介绍到最新版为止的主要更新内容（新功能、新机器、重要修复、前置依赖变动等）。

请严格只输出一个合法 JSON 对象（不要使用 markdown 代码块包裹），字段如下：
{
  "status": "compatible | likely_compatible | caution | incompatible | unknown",
  "confidence": "high | medium | low",
  "summary": "1-2句简洁中文结论，直接说明是否适配目标 GTNH 版本及核心依据",
  "changelog_summary": "1句话中文概括从本地版本到最新版的核心更新内容（若无新版本则概括最新版特点）",
  "highlights": ["主要更新点1（新功能/新多方块/体验优化）", "主要更新点2（重要Bug修复/依赖或配置变化）"],
  "recommended_tag": "推荐使用的 release tag（若无可用版本则为空字符串）",
  "recommended_asset": "若同一 release 有多个文件，建议选择哪个文件名（无则空字符串）",
  "notes": ["关键注意点1（如 Java 版本要求、前置依赖更新、是否要求 GTNH nightly / 更高 gtnhlib、破坏性变更等）"]
}

判断标准：
- compatible：明确声明支持目标 GTNH 版本（例如 2.9 / 2.9.0），或近期已针对该版本发布构建。
- likely_compatible：虽未明写目标版本号，但属于底层通用/轻量模组、或近期持续活跃更新且无版本破坏迹象。
- caution：可用但存在破坏性变更、需要同步更新前置库、需特定 Java 版本、仅提供 RC/Preview 测试版，或有依赖更高版本 gtnhlib / nightly 的风险。
- incompatible：明确仅支持旧版 GTNH（如 2.7/2.8），或明确要求目标版本之后的 nightly 核心库，或已知崩溃/尚未适配。
- unknown：信息太少无法判断。"""

BATCH_SYSTEM_PROMPT = """你是一位资深的 Minecraft GTNH (GregTech: New Horizons) 整合包模组维护专家。
用户会提供一组 GTNH 私货模组的仓库上下文（本地版本、Release 说明、文件名、最近提交记录等），请你逐个评估它们对目标 GTNH 版本的适配情况，并简明介绍主要更新内容。

请严格只输出一个合法 JSON 对象（不要使用 markdown 代码块包裹），键为每个项目的 project_id，值为评估对象：
{
  "<project_id>": {
    "status": "compatible | likely_compatible | caution | incompatible | unknown",
    "confidence": "high | medium | low",
    "summary": "1-2句简洁中文适配结论",
    "changelog_summary": "1句话中文概括从本地版本到最新版的主要更新内容",
    "highlights": ["主要更新亮点1", "主要更新亮点2"],
    "recommended_tag": "推荐的 release tag（无则空字符串）",
    "recommended_asset": "推荐的文件名（无则空字符串）",
    "notes": ["关键注意点1（前置库/gtnhlib要求/破坏性变更等）"]
  }
}

判断标准：
- compatible：明确声明支持目标 GTNH 版本，或近期已针对该版本发布构建。
- likely_compatible：虽未明写目标版本号，但通用性强/持续活跃更新且无破坏迹象。
- caution：可用但存在破坏性变更、需同步更新前置库、特定 Java/gtnhlib 要求或仅测试版。
- incompatible：明确仅支持旧版 GTNH、要求更高版 nightly 核心库或尚未适配。
- unknown：信息太少无法判断。"""


def _build_ai_opener(cfg: dict[str, Any]) -> urllib.request.OpenerDirector:
    ai_cfg = cfg.get("ai") or {}
    if ai_cfg.get("use_proxy", True) is False:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return build_opener(cfg)


def _post_chat_completion(
    cfg: dict[str, Any],
    messages: list[dict[str, str]],
    max_tokens: int | None = None,
    retries: int = 2,
) -> tuple[bool, str]:
    ai_cfg = cfg.get("ai") or {}
    api_base = (ai_cfg.get("api_base") or "").strip().rstrip("/")
    api_key = (ai_cfg.get("api_key") or "").strip()
    model = (ai_cfg.get("model") or "").strip()

    if not api_base or not model:
        return False, "请先在「设置 -> AI 适配分析」中配置 API Base URL 和模型名称"

    endpoint = f"{api_base}/chat/completions" if not api_base.endswith("/chat/completions") else api_base
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "openai-python/1.55.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    opener = _build_ai_opener(cfg)

    last_err = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=90) as resp:
                resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
            content = resp_data["choices"][0]["message"]["content"].strip()
            return True, content
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:260]
            except Exception:
                pass
            if e.code == 429:
                hint = ""
                if "<html" in err_body.lower() or "request blocked" in err_body.lower():
                    hint = "（被网关/WAF 拦截：请尝试在设置中关闭「AI 请求走代理」、降低并发或切换代理节点）"
                last_err = f"AI 接口返回 HTTP 429 限流/拦截{hint}: {err_body}"
                if attempt < retries:
                    time.sleep(2.5 * (attempt + 1))
                    continue
            elif e.code in (502, 503, 504) and attempt < retries:
                last_err = f"AI 接口暂时不可用 HTTP {e.code}"
                time.sleep(2.0 * (attempt + 1))
                continue
            else:
                last_err = f"AI 接口返回 HTTP {e.code}: {err_body}"
                break
        except Exception as e:
            last_err = f"AI 接口调用失败: {e}"
            if attempt < retries:
                time.sleep(1.5)
                continue
            break

    return False, last_err


def test_ai_connection(cfg: dict[str, Any]) -> dict[str, Any]:
    """Quick single-request connectivity check for AI API settings."""
    ok, content = _post_chat_completion(
        cfg,
        [{"role": "user", "content": "请只回复 OK"}],
        max_tokens=16,
        retries=0,
    )
    if ok:
        return {"ok": True, "reply": content[:80]}
    return {"ok": False, "error": content}


def _pack_project_item(
    project: dict[str, Any],
    cfg: dict[str, Any],
    local_files: list[dict[str, Any]],
    compact: bool = False,
) -> dict[str, Any]:
    gh_ctx = fetch_any_context_for_ai(project, cfg)
    if compact:
        # Keep batch payload concise so 5 projects easily fit in context
        for r in gh_ctx.get("releases") or []:
            r["body"] = (r.get("body") or "")[:500]
        gh_ctx["releases"] = (gh_ctx.get("releases") or [])[:3]
        gh_ctx["recent_commits"] = (gh_ctx.get("recent_commits") or [])[:6]
    return {
        "project_id": project["id"],
        "project_name": project.get("name"),
        "project_status": project.get("status"),
        "project_note": project.get("note"),
        "local_installed_files": [
            {"filename": f["filename"], "detected_version": f.get("detected_version")}
            for f in local_files
        ],
        "github_context": gh_ctx,
    }


def analyze_project_with_ai(
    project: dict[str, Any],
    cfg: dict[str, Any],
    local_files: list[dict[str, Any]],
) -> dict[str, Any]:
    ai_cfg = cfg.get("ai") or {}
    model = (ai_cfg.get("model") or "").strip()
    target_gtnh = cfg.get("target_gtnh_version", "2.9.0")
    custom_prompt = (ai_cfg.get("custom_prompt") or "").strip()

    user_payload = {
        "target_gtnh_version": target_gtnh,
        **_pack_project_item(project, cfg, local_files, compact=False),
    }

    messages = [
        {"role": "system", "content": SINGLE_SYSTEM_PROMPT + (f"\n\n用户补充要求：{custom_prompt}" if custom_prompt else "")},
        {
            "role": "user",
            "content": "请分析以下模组对目标 GTNH 版本的适配情况并输出 JSON：\n"
            + json.dumps(user_payload, ensure_ascii=False, indent=2),
        },
    ]

    ok, content = _post_chat_completion(cfg, messages)
    if not ok:
        return {"ok": False, "error": content}

    parsed = _extract_json(content)
    return _format_result(parsed, content, model, target_gtnh)


def analyze_projects_batch_with_ai(
    projects_with_files: list[tuple[dict[str, Any], list[dict[str, Any]]]],
    cfg: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Analyze multiple projects sequentially in small batches with rate-limit delay."""
    if not projects_with_files:
        return {}
    if len(projects_with_files) == 1:
        p, lf = projects_with_files[0]
        return {p["id"]: analyze_project_with_ai(p, cfg, lf)}

    ai_cfg = cfg.get("ai") or {}
    model = (ai_cfg.get("model") or "").strip()
    target_gtnh = cfg.get("target_gtnh_version", "2.9.0")
    custom_prompt = (ai_cfg.get("custom_prompt") or "").strip()
    batch_size = max(1, min(8, int(ai_cfg.get("batch_size") or 5)))
    delay_sec = max(0.0, float(ai_cfg.get("delay_seconds") if ai_cfg.get("delay_seconds") is not None else 1.2))

    results: dict[str, dict[str, Any]] = {}

    for start in range(0, len(projects_with_files), batch_size):
        chunk = projects_with_files[start : start + batch_size]
        if start > 0 and delay_sec > 0:
            time.sleep(delay_sec)

        if len(chunk) == 1:
            p, lf = chunk[0]
            results[p["id"]] = analyze_project_with_ai(p, cfg, lf)
            continue

        items_payload = [
            _pack_project_item(p, cfg, lf, compact=True)
            for p, lf in chunk
        ]
        user_payload = {
            "target_gtnh_version": target_gtnh,
            "projects": items_payload,
        }
        messages = [
            {"role": "system", "content": BATCH_SYSTEM_PROMPT + (f"\n\n用户补充要求：{custom_prompt}" if custom_prompt else "")},
            {
                "role": "user",
                "content": "请批量分析以下模组对目标 GTNH 版本的适配情况并输出以 project_id 为键的 JSON：\n"
                + json.dumps(user_payload, ensure_ascii=False, indent=2),
            },
        ]

        ok, content = _post_chat_completion(cfg, messages)
        if not ok:
            for p, _ in chunk:
                results[p["id"]] = {"ok": False, "error": content}
            # If blocked by 429/WAF on first batch, abort remaining batches immediately instead of spamming
            if "429" in content or "HTTP 401" in content or "HTTP 403" in content:
                for p, _ in projects_with_files[start + batch_size :]:
                    results[p["id"]] = {"ok": False, "error": content}
                break
            continue

        parsed = _extract_json(content)
        if isinstance(parsed, dict):
            for p, _ in chunk:
                sub = parsed.get(p["id"])
                if isinstance(sub, dict):
                    results[p["id"]] = _format_result(sub, "", model, target_gtnh)
                else:
                    results[p["id"]] = {
                        "ok": False,
                        "error": "AI 批量返回中缺少该项目的分析结果",
                    }
        else:
            for p, _ in chunk:
                results[p["id"]] = {"ok": False, "error": "AI 返回的批量 JSON 无法解析"}

    return results


def _format_result(
    parsed: dict[str, Any] | None,
    raw_fallback: str,
    model: str,
    target_gtnh: str,
) -> dict[str, Any]:
    if not parsed:
        return {
            "ok": True,
            "status": "unknown",
            "confidence": "low",
            "summary": raw_fallback[:300],
            "changelog_summary": "",
            "highlights": [],
            "recommended_tag": "",
            "recommended_asset": "",
            "notes": [],
            "model": model,
            "target_gtnh_version": target_gtnh,
            "analyzed_at": now_iso(),
        }
    return {
        "ok": True,
        "status": parsed.get("status", "unknown"),
        "confidence": parsed.get("confidence", "medium"),
        "summary": parsed.get("summary", ""),
        "changelog_summary": parsed.get("changelog_summary", ""),
        "highlights": parsed.get("highlights") if isinstance(parsed.get("highlights"), list) else [],
        "recommended_tag": parsed.get("recommended_tag", ""),
        "recommended_asset": parsed.get("recommended_asset", ""),
        "notes": parsed.get("notes") if isinstance(parsed.get("notes"), list) else [],
        "model": model,
        "target_gtnh_version": target_gtnh,
        "analyzed_at": now_iso(),
    }


def _extract_json(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", cleaned)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None
