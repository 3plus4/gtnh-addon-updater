const state = {
  dashboard: null,
  config: null,
  filter: "all",
  search: "",
  selectedIds: new Set(),
  currentReleaseProject: null,
  currentAIProject: null,
  uninstallIds: [],
};

const TRACKABLE_SOURCES = new Set(["github", "modrinth", "curseforge"]);

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
  if (!res.ok && data.ok !== false) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function toast(msg, type = "info", duration = 3800) {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

function fmtSize(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  let v = bytes;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}
function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

async function loadDashboard() {
  const data = await api("/api/dashboard");
  state.dashboard = data;
  renderDashboard();
}

function renderDashboard() {
  const d = state.dashboard;
  if (!d) return;

  document.getElementById("gtnhRootLabel").textContent = d.gtnh_root;
  document.getElementById("targetVersionBadge").textContent = `GTNH ${d.target_gtnh_version}`;

  const tokenBadge = document.getElementById("tokenBadge");
  tokenBadge.textContent = d.has_github_token ? "Token 已配置" : "未配置 Token (易限流)";
  tokenBadge.className = `pill ${d.has_github_token ? "pill-success" : "pill-warn"}`;

  const aiBadge = document.getElementById("aiBadge");
  aiBadge.textContent = d.ai_configured ? "AI 分析就绪" : "AI 未配置";
  aiBadge.className = `pill ${d.ai_configured ? "pill-ai" : "pill-muted"}`;

  document.getElementById("statTotal").textContent = d.stats.total_projects;
  document.getElementById("statLocalCounts").textContent =
    `mods: ${d.stats.local_counts.mods || 0} / 资源包: ${d.stats.local_counts.resourcepacks || 0} / 光影: ${d.stats.local_counts.shaderpacks || 0}`;
  document.getElementById("statUpdates").textContent = d.stats.updates_available;
  document.getElementById("statLastChecked").textContent = d.last_checked ? `上次检查: ${d.last_checked}` : "尚未检查";
  document.getElementById("statWaiting").textContent = d.stats.waiting_count;
  document.getElementById("statDuplicates").textContent = d.stats.duplicate_groups;

  renderDuplicates(d.duplicates || []);
  renderMainView();
  updateSelectionButtons();
}

function renderDuplicates(dups) {
  const banner = document.getElementById("duplicateBanner");
  const list = document.getElementById("duplicateList");
  if (!dups.length) {
    banner.classList.add("hidden");
    return;
  }
  banner.classList.remove("hidden");
  list.innerHTML = dups
    .map((g) => {
      const fileTags = g.files
        .map((f) => {
          const isKeep = f.rel_path === g.recommended_keep;
          return `<span class="pill ${isKeep ? "pill-success" : "pill-danger"}">${esc(f.filename)} ${isKeep ? "(建议保留)" : "(旧版)"}</span>`;
        })
        .join(" ");
      return `
        <div class="dup-item">
          <div>
            <strong>${esc(g.display_name)}</strong>：${fileTags}
          </div>
          <button class="btn btn-danger btn-sm" onclick='cleanDuplicateFiles(${JSON.stringify(g.recommended_remove)})'>移入备份</button>
        </div>
      `;
    })
    .join("");
}

function getFilteredProjects() {
  const d = state.dashboard;
  if (!d) return [];
  const q = state.search.trim().toLowerCase();
  return d.projects.filter((p) => {
    if (state.filter === "updates" && p.update_state !== "update_available") return false;
    if (state.filter === "installed" && (p.status !== "installed" || p.target_subdir !== "mods")) return false;
    if (state.filter === "waiting" && p.status !== "waiting") return false;
    if (state.filter === "considering" && p.status !== "considering") return false;
    if (state.filter === "packs" && p.target_subdir === "mods") return false;

    if (q) {
      const hay = [
        p.name,
        p.owner,
        p.repo,
        p.note,
        ...(p.local_matched || []).map((f) => f.filename),
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderMainView() {
  const projSec = document.getElementById("projectsSection");
  const unmSec = document.getElementById("unmatchedSection");
  const patSec = document.getElementById("patchesSection");
  const bakSec = document.getElementById("backupsSection");

  projSec.classList.add("hidden");
  unmSec.classList.add("hidden");
  patSec.classList.add("hidden");
  bakSec.classList.add("hidden");

  if (state.filter === "patches") {
    patSec.classList.remove("hidden");
    renderPatchesTable();
    return;
  }
  if (state.filter === "unmatched") {
    unmSec.classList.remove("hidden");
    renderUnmatchedTable();
    return;
  }
  if (state.filter === "backups") {
    bakSec.classList.remove("hidden");
    loadBackups();
    return;
  }

  projSec.classList.remove("hidden");
  renderProjectsTable();
}

function statusPill(p) {
  const map = {
    update_available: ["pill-warn", "有新版本"],
    up_to_date: ["pill-success", "已最新"],
    watching: ["pill-accent", p.status === "waiting" ? "等适配监控" : "考虑中"],
    unchecked: ["pill-muted", "未检查"],
    no_release: ["pill-muted", "无 Release"],
    manual: ["pill-muted", p.source_type === "curseforge" ? "CurseForge" : "手动"],
    error: ["pill-danger", "检查失败"],
  };
  const [cls, label] = map[p.update_state] || ["pill-muted", p.update_state];
  return `<span class="pill ${cls}">${label}</span>`;
}

function aiStatusPill(ai) {
  if (!ai) return "";
  const map = {
    compatible: ["pill-success", "AI: 已适配"],
    likely_compatible: ["pill-accent", "AI: 大概率兼容"],
    caution: ["pill-warn", "AI: 需注意"],
    incompatible: ["pill-danger", "AI: 暂未适配"],
    unknown: ["pill-muted", "AI: 信息不足"],
  };
  const [cls, label] = map[ai.status] || ["pill-muted", `AI: ${ai.status}`];
  return `<span class="pill ${cls}">${label}</span>`;
}

function renderProjectsTable() {
  const tbody = document.getElementById("projectTableBody");
  const items = getFilteredProjects();
  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">当前筛选条件下没有项目</td></tr>`;
    return;
  }

  tbody.innerHTML = items
    .map((p) => {
      const checked = state.selectedIds.has(p.id) ? "checked" : "";
      const rel = p.release_info;
      const latest = rel && rel.ok ? rel.latest : null;
      const ai = p.ai_analysis;

      // Local files column
      const localHtml =
        p.local_matched && p.local_matched.length
          ? p.local_matched
              .map(
                (f) =>
                  `<div class="file-chip">${esc(f.filename)}</div>
                   <div class="muted">识别版本: ${esc(f.detected_version || "未知")} · ${fmtSize(f.size)}</div>`
              )
              .join("")
          : `<span class="muted">${p.status === "installed" ? "未匹配到本地文件" : "尚未下载"}</span>`;

      // Latest release column
      let relHtml = statusPill(p);
      if (latest) {
        relHtml += `
          <div style="margin-top:4px;font-weight:600;">
            ${esc(latest.tag_name)} ${latest.prerelease ? '<span class="pill pill-warn">Pre</span>' : ""}
          </div>
          <div class="muted">${esc((latest.published_at || "").slice(0, 10))} · ${(latest.assets || []).length} 个文件</div>
        `;
      } else if (rel && !rel.ok) {
        relHtml += `<div class="muted" style="color:#f87171;margin-top:4px;">${esc(rel.error)}</div>`;
      }

      // Compatibility column (Keyword + AI)
      let compatHtml = `<div class="compat-box">`;
      if (latest && latest.keyword_compat) {
        const kc = latest.keyword_compat;
        if (kc.status === "compatible") {
          compatHtml += `<div><span class="pill pill-success">关键词: 含目标版本</span></div>`;
        } else if (kc.status === "older_version") {
          compatHtml += `<div><span class="pill pill-warn">关键词: 仅见旧版</span></div>`;
        }
        if (kc.signals && kc.signals.length) {
          compatHtml += `<div class="muted">${esc(kc.signals.join(" · "))}</div>`;
        }
      }
      if (ai) {
        const clMini = ai.changelog_summary
          ? `<div class="muted" style="margin-top:3px;">更新: ${esc(ai.changelog_summary)}</div>`
          : "";
        compatHtml += `
          <div onclick="openAIModal('${p.id}')" style="cursor:pointer;">
            ${aiStatusPill(ai)}
            <div class="ai-summary-mini" title="点击查看完整 AI 分析与更新内容">${esc(ai.summary || "")}${clMini}</div>
          </div>
        `;
      } else if (!latest) {
        compatHtml += `<span class="muted">-</span>`;
      }
      compatHtml += `</div>`;

      const sourceBadge =
        p.source_type === "modrinth"
          ? '<span class="pill pill-success">Modrinth</span>'
          : p.source_type === "curseforge"
          ? '<span class="pill pill-warn">CurseForge</span>'
          : "";

      const repoLink =
        p.source_url
          ? `<a href="${esc(p.source_url)}" target="_blank">${esc(
              p.owner && p.repo ? `${p.owner}/${p.repo}` : p.external_id || p.source_url
            )}</a>`
          : `<span class="muted">无链接</span>`;

      const isTrackable = TRACKABLE_SOURCES.has(p.source_type) && (
        (p.source_type === "github" && p.owner && p.repo) ||
        (p.source_type !== "github" && (p.external_id || p.source_url))
      );
      const canUpdate = isTrackable && latest && (latest.assets || []).length > 0;
      const canUninstall = (p.local_matched && p.local_matched.length > 0) || p.status === "installed";

      return `
        <tr class="${p.update_state === "update_available" ? "row-updatable" : ""}">
          <td><input type="checkbox" class="row-check" data-id="${p.id}" ${checked} /></td>
          <td>
            <div class="proj-title">
              <span>${esc(p.name)}</span>
              ${sourceBadge}
              ${p.target_subdir !== "mods" ? `<span class="pill pill-muted">${esc(p.target_subdir)}</span>` : ""}
              ${p.include_prerelease ? `<span class="pill pill-muted">含Pre</span>` : ""}
              ${p.multi_asset ? `<span class="pill pill-accent">多文件</span>` : ""}
            </div>
            <div class="proj-meta">${repoLink}</div>
            ${p.note ? `<div class="muted" style="margin-top:3px;">备注: ${esc(p.note)}</div>` : ""}
          </td>
          <td>${localHtml}</td>
          <td>${relHtml}</td>
          <td>${compatHtml}</td>
          <td>
            <div class="row-actions">
              ${isTrackable ? `<button class="btn btn-ghost btn-sm" onclick="checkSingle('${p.id}')">检查</button>` : ""}
              ${canUpdate ? `<button class="btn btn-success btn-sm" onclick="openReleaseModal('${p.id}')">更新/日志</button>` : ""}
              ${isTrackable ? `<button class="btn btn-ai btn-sm" onclick="analyzeSingleAI('${p.id}')">AI适配</button>` : ""}
              <button class="btn btn-secondary btn-sm" onclick="openEditProject('${p.id}')">编辑</button>
              ${canUninstall ? `<button class="btn btn-danger btn-sm" onclick="openUninstallModal(['${p.id}'])">卸载</button>` : ""}
            </div>
          </td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll(".row-check").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = cb.dataset.id;
      if (cb.checked) state.selectedIds.add(id);
      else state.selectedIds.delete(id);
      updateSelectionButtons();
    });
  });
}

function renderUnmatchedTable() {
  const tbody = document.getElementById("unmatchedTableBody");
  const files = (state.dashboard && state.dashboard.unmatched_files) || [];
  if (!files.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">所有本地文件都已成功匹配到追踪项目！</td></tr>`;
    return;
  }
  tbody.innerHTML = files
    .map(
      (f) => `
      <tr>
        <td><span class="pill pill-muted">${esc(f.subdir)}</span></td>
        <td><code>${esc(f.filename)}</code></td>
        <td>${esc(f.detected_version || "-")}</td>
        <td>${esc(f.jar_modid || "-")}</td>
        <td class="muted">${esc(f.mtime)}</td>
        <td style="text-align:right;">
          <button class="btn btn-primary btn-sm" onclick='quickAddFromFile(${JSON.stringify(f)})'>添加追踪</button>
        </td>
      </tr>
    `
    )
    .join("");
}

async function loadBackups() {
  const box = document.getElementById("backupsList");
  box.innerHTML = `<div class="muted">加载中...</div>`;
  const data = await api("/api/backups");
  const batches = data.backups || [];
  if (!batches.length) {
    box.innerHTML = `<div class="muted">暂无备份记录。更新或清理旧版文件时会自动在此保留备份。</div>`;
    return;
  }
  box.innerHTML = batches
    .map(
      (b) => `
      <div class="backup-batch">
        <div class="backup-batch-title">批次: ${esc(b.batch)}</div>
        ${b.files
          .map(
            (f) => `
            <div class="backup-file-row">
              <span><code>${esc(f.rel_path)}</code> <span class="muted">(${fmtSize(f.size)})</span></span>
              <button class="btn btn-secondary btn-sm" onclick="restoreBackup('${esc(b.batch)}', '${esc(f.rel_path)}')">恢复到原目录</button>
            </div>
          `
          )
          .join("")}
      </div>
    `
    )
    .join("");
}

function updateSelectionButtons() {
  const count = state.selectedIds.size;
  document.getElementById("selectedCount").textContent = count;
  document.getElementById("btnBatchUpdate").disabled = count === 0;
  document.getElementById("btnBatchAI").disabled = count === 0;
  document.getElementById("btnBatchUninstall").disabled = count === 0;
}

// Actions
async function checkAll() {
  const btn = document.getElementById("btnCheckAll");
  btn.disabled = true;
  btn.textContent = "正在并发检查 GitHub...";
  try {
    const res = await api("/api/check", { method: "POST", body: JSON.stringify({}) });
    toast(`检查完成：成功 ${res.succeeded} 个，失败 ${res.failed} 个`, res.failed ? "info" : "success");
    await loadDashboard();
  } catch (e) {
    toast(`检查失败: ${e.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "检查全部更新";
  }
}

async function checkSingle(pid) {
  toast("正在检查该项目最新 Release...", "info", 1800);
  try {
    await api("/api/check", { method: "POST", body: JSON.stringify({ project_ids: [pid] }) });
    await loadDashboard();
    toast("检查完成", "success");
  } catch (e) {
    toast(`检查失败: ${e.message}`, "error");
  }
}

async function batchUpdate() {
  const ids = Array.from(state.selectedIds);
  if (!ids.length) return;
  const items = ids.map((id) => ({ project_id: id }));
  const btn = document.getElementById("btnBatchUpdate");
  btn.disabled = true;
  btn.textContent = "正在下载并替换...";
  try {
    const res = await api("/api/update", { method: "POST", body: JSON.stringify({ items }) });
    const okCount = (res.outcomes || []).filter((o) => o.ok).length;
    const failList = (res.outcomes || []).filter((o) => !o.ok);
    toast(`批量更新完成：成功 ${okCount} 个${failList.length ? `，失败 ${failList.length} 个` : ""}`, failList.length ? "error" : "success");
    state.selectedIds.clear();
    await loadDashboard();
  } catch (e) {
    toast(`批量更新失败: ${e.message}`, "error");
  } finally {
    btn.textContent = `批量更新 (${state.selectedIds.size})`;
    updateSelectionButtons();
  }
}

async function analyzeSingleAI(pid) {
  toast("正在拉取仓库上下文并调用 AI 分析适配情况...", "info", 4000);
  try {
    const res = await api("/api/ai/analyze", { method: "POST", body: JSON.stringify({ project_ids: [pid] }) });
    const item = res.results && res.results[pid];
    if (item && !item.ok) {
      toast(item.error || "AI 分析失败", "error", 5000);
      return;
    }
    await loadDashboard();
    openAIModal(pid);
  } catch (e) {
    toast(`AI 分析失败: ${e.message}`, "error");
  }
}

async function batchAnalyzeAI() {
  const ids = Array.from(state.selectedIds);
  if (!ids.length) return;
  const btn = document.getElementById("btnBatchAI");
  btn.disabled = true;
  btn.textContent = `AI 分析中 (${ids.length})...`;
  try {
    const res = await api("/api/ai/analyze", { method: "POST", body: JSON.stringify({ project_ids: ids }) });
    const vals = Object.values(res.results || {});
    const ok = vals.filter((v) => v.ok).length;
    const fail = vals.filter((v) => !v.ok);
    if (fail.length) {
      toast(`AI 分析完成：成功 ${ok}，失败 ${fail.length}（${fail[0].error || ""}）`, "error", 5500);
    } else {
      toast(`AI 分析完成：成功 ${ok} 个`, "success");
    }
    await loadDashboard();
  } catch (e) {
    toast(`AI 分析失败: ${e.message}`, "error");
  } finally {
    btn.textContent = "AI 分析选中";
    updateSelectionButtons();
  }
}

function openReleaseModal(pid) {
  const p = (state.dashboard.projects || []).find((x) => x.id === pid);
  if (!p || !p.release_info || !p.release_info.recent_releases) return;
  state.currentReleaseProject = p;

  document.getElementById("relModalTitle").textContent = `${p.name} — Release 与下载`;
  const srcLabel = p.owner && p.repo ? `${p.owner}/${p.repo}` : `${p.source_type}: ${p.external_id || p.source_url}`;
  document.getElementById("relModalSub").textContent = `${srcLabel} → 目标目录: ${p.target_subdir}/`;

  const sel = document.getElementById("relSelect");
  const releases = p.release_info.recent_releases;
  sel.innerHTML = releases
    .map(
      (r, idx) =>
        `<option value="${idx}">${esc(r.tag_name)} ${r.prerelease ? "[Pre-release]" : ""} (${esc((r.published_at || "").slice(0, 10))})</option>`
    )
    .join("");

  const renderSelectedRelease = () => {
    const r = releases[Number(sel.value) || 0];
    document.getElementById("relExternalLink").href = r.html_url || p.source_url || "#";
    document.getElementById("relChangelog").textContent = r.body || "(作者未填写更新日志)";
    const assetBox = document.getElementById("relAssetList");
    const assets = r.assets || [];
    if (!assets.length) {
      assetBox.innerHTML = `<div class="muted">该 Release 没有符合筛选条件的资产文件</div>`;
    } else {
      assetBox.innerHTML = assets
        .map(
          (a, i) => `
          <label class="asset-item">
            <span>
              <input type="checkbox" class="rel-asset-cb" value="${esc(a.name)}" ${p.multi_asset || i === 0 ? "checked" : ""} />
              <code>${esc(a.name)}</code>
            </span>
            <span class="muted">${fmtSize(a.size)}</span>
          </label>
        `
        )
        .join("");
    }
  };

  sel.onchange = renderSelectedRelease;
  renderSelectedRelease();
  openModal("releaseModal");
}

async function confirmReleaseDownload() {
  const p = state.currentReleaseProject;
  if (!p) return;
  const selIdx = Number(document.getElementById("relSelect").value) || 0;
  const rel = p.release_info.recent_releases[selIdx];
  const assetNames = Array.from(document.querySelectorAll(".rel-asset-cb:checked")).map((cb) => cb.value);
  if (!assetNames.length) {
    toast("请至少勾选一个要下载的文件", "error");
    return;
  }

  const btn = document.getElementById("btnConfirmDownload");
  btn.disabled = true;
  btn.textContent = "正在下载并备份旧版...";
  try {
    const res = await api("/api/update", {
      method: "POST",
      body: JSON.stringify({
        items: [{ project_id: p.id, release_id: rel.id, asset_names: assetNames }],
      }),
    });
    const out = res.outcomes && res.outcomes[0];
    if (out && out.ok) {
      toast(`已更新 ${p.name}（旧文件已自动备份）`, "success");
      closeModal("releaseModal");
      await loadDashboard();
    } else {
      toast(`更新失败: ${(out && out.error) || "未知错误"}`, "error");
    }
  } catch (e) {
    toast(`更新失败: ${e.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "下载并安全替换旧版";
  }
}

function openAIModal(pid) {
  const p = (state.dashboard.projects || []).find((x) => x.id === pid);
  if (!p) return;
  state.currentAIProject = p;
  const ai = p.ai_analysis;
  document.getElementById("aiModalTitle").textContent = `${p.name} — AI 适配分析`;
  document.getElementById("aiModalSub").textContent = ai
    ? `目标: GTNH ${ai.target_gtnh_version || ""} · 模型: ${ai.model || ""} · 分析时间: ${ai.analyzed_at || ""}`
    : "尚未进行 AI 分析";

  const body = document.getElementById("aiModalBody");
  if (!ai) {
    body.innerHTML = `<div class="muted">点击下方按钮立即触发 AI 分析。</div>`;
  } else {
    const highlightsHtml = (ai.highlights || []).length
      ? `<ul style="margin-left:18px;margin-top:6px;">${ai.highlights.map((h) => `<li>${esc(h)}</li>`).join("")}</ul>`
      : "";
    const changelogBlock =
      ai.changelog_summary || highlightsHtml
        ? `<div class="section-block">
             <h4>更新内容介绍（对比当前本地版本）</h4>
             ${ai.changelog_summary ? `<div style="margin-bottom:6px;line-height:1.55;">${esc(ai.changelog_summary)}</div>` : ""}
             ${highlightsHtml}
           </div>`
        : "";
    const notesHtml = (ai.notes || []).length
      ? `<ul style="margin-left:18px;margin-top:6px;">${ai.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`
      : `<div class="muted">无额外注意事项</div>`;
    body.innerHTML = `
      <div style="display:flex;gap:8px;align-items:center;margin-bottom:12px;">
        ${aiStatusPill(ai)}
        <span class="pill pill-muted">置信度: ${esc(ai.confidence || "medium")}</span>
      </div>
      <div style="font-size:14px;margin-bottom:14px;line-height:1.6;">${esc(ai.summary || "")}</div>
      ${ai.recommended_tag ? `<div style="margin-bottom:6px;"><strong>推荐版本 Tag：</strong><code>${esc(ai.recommended_tag)}</code></div>` : ""}
      ${ai.recommended_asset ? `<div style="margin-bottom:10px;"><strong>推荐下载文件：</strong><code>${esc(ai.recommended_asset)}</code></div>` : ""}
      ${changelogBlock}
      <div class="section-block">
        <h4>关键注意点</h4>
        ${notesHtml}
      </div>
    `;
  }
  openModal("aiModal");
}

async function cleanDuplicateFiles(relPaths) {
  if (!relPaths || !relPaths.length) return;
  try {
    const res = await api("/api/duplicates/clean", {
      method: "POST",
      body: JSON.stringify({ rel_paths: relPaths }),
    });
    toast(`已将 ${(res.moved || []).length} 个旧版文件移入 _backup/`, "success");
    await loadDashboard();
  } catch (e) {
    toast(`清理失败: ${e.message}`, "error");
  }
}

async function restoreBackup(batch, relPath) {
  try {
    const res = await api("/api/backups/restore", {
      method: "POST",
      body: JSON.stringify({ batch, rel_path: relPath }),
    });
    if (res.ok) {
      toast(`已恢复: ${relPath}`, "success");
      await loadDashboard();
    } else {
      toast(res.error || "恢复失败", "error");
    }
  } catch (e) {
    toast(`恢复失败: ${e.message}`, "error");
  }
}

// Add / Edit Project Modal
function openAddProject() {
  document.getElementById("projModalTitle").textContent = "添加追踪项目";
  document.getElementById("projId").value = "";
  document.getElementById("projUrl").value = "";
  document.getElementById("projName").value = "";
  document.getElementById("projSourceType").value = "github";
  document.getElementById("projOwner").value = "";
  document.getElementById("projRepo").value = "";
  document.getElementById("projExternalId").value = "";
  document.getElementById("projStatus").value = "installed";
  document.getElementById("projSubdir").value = "mods";
  document.getElementById("projCategory").value = "utility";
  document.getElementById("projLocalPrefix").value = "";
  document.getElementById("projAssetRegex").value = "";
  document.getElementById("projLocalPatterns").value = "";
  document.getElementById("projPre").checked = false;
  document.getElementById("projMultiAsset").checked = false;
  document.getElementById("projNote").value = "";
  document.getElementById("btnDeleteProject").classList.add("hidden");
  openModal("projectModal");
}

function quickAddFromFile(file) {
  openAddProject();
  document.getElementById("projName").value = file.jar_name || file.base_name || file.filename;
  document.getElementById("projSubdir").value = file.subdir || "mods";
  document.getElementById("projLocalPrefix").value = file.base_name || "";
}

function openEditProject(pid) {
  const p = (state.dashboard.projects || []).find((x) => x.id === pid);
  if (!p) return;
  document.getElementById("projModalTitle").textContent = `编辑项目 — ${p.name}`;
  document.getElementById("projId").value = p.id;
  document.getElementById("projUrl").value = p.source_url || "";
  document.getElementById("projName").value = p.name || "";
  document.getElementById("projSourceType").value = p.source_type || "github";
  document.getElementById("projOwner").value = p.owner || "";
  document.getElementById("projRepo").value = p.repo || "";
  document.getElementById("projExternalId").value = p.external_id || "";
  document.getElementById("projStatus").value = p.status || "installed";
  document.getElementById("projSubdir").value = p.target_subdir || "mods";
  document.getElementById("projCategory").value = p.category || "utility";
  document.getElementById("projLocalPrefix").value = p.local_prefix || "";
  document.getElementById("projAssetRegex").value = p.asset_regex || "";
  document.getElementById("projLocalPatterns").value = (p.local_patterns || []).join("\n");
  document.getElementById("projPre").checked = !!p.include_prerelease;
  document.getElementById("projMultiAsset").checked = !!p.multi_asset;
  document.getElementById("projNote").value = p.note || "";
  document.getElementById("btnDeleteProject").classList.remove("hidden");
  openModal("projectModal");
}

async function saveProject() {
  const id = document.getElementById("projId").value;
  const payload = {
    source_url: document.getElementById("projUrl").value.trim(),
    name: document.getElementById("projName").value.trim(),
    source_type: document.getElementById("projSourceType").value,
    owner: document.getElementById("projOwner").value.trim(),
    repo: document.getElementById("projRepo").value.trim(),
    external_id: document.getElementById("projExternalId").value.trim(),
    status: document.getElementById("projStatus").value,
    target_subdir: document.getElementById("projSubdir").value,
    category: document.getElementById("projCategory").value,
    local_prefix: document.getElementById("projLocalPrefix").value.trim(),
    asset_regex: document.getElementById("projAssetRegex").value.trim(),
    local_patterns: document
      .getElementById("projLocalPatterns")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean),
    include_prerelease: document.getElementById("projPre").checked,
    multi_asset: document.getElementById("projMultiAsset").checked,
    note: document.getElementById("projNote").value.trim(),
  };

  try {
    if (id) {
      await api(`/api/projects/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("项目已保存", "success");
    } else {
      await api("/api/projects", { method: "POST", body: JSON.stringify(payload) });
      toast("已添加新项目", "success");
    }
    closeModal("projectModal");
    await loadDashboard();
  } catch (e) {
    toast(`保存失败: ${e.message}`, "error");
  }
}

async function deleteProject() {
  const id = document.getElementById("projId").value;
  if (!id || !confirm("确定从追踪清单中移除该项目？（不会删除本地文件）")) return;
  try {
    await api(`/api/projects/${id}`, { method: "DELETE" });
    toast("已移除项目", "info");
    closeModal("projectModal");
    await loadDashboard();
  } catch (e) {
    toast(`删除失败: ${e.message}`, "error");
  }
}

// Settings & Sync
async function openSettings() {
  const cfg = await api("/api/config");
  state.config = cfg;
  document.getElementById("setGtnhRoot").value = cfg.gtnh_root || "";
  document.getElementById("setTargetVersion").value = cfg.target_gtnh_version || "2.9.0";
  document.getElementById("setDocPath").value = cfg.mods_doc_path || "";
  document.getElementById("setGithubToken").value = cfg.github_token || "";
  document.getElementById("setCurseforgeKey").value = cfg.curseforge_api_key || "";
  document.getElementById("setProxyUrl").value = cfg.proxy_url || "";
  document.getElementById("setUseSystemProxy").checked = cfg.use_system_proxy !== false;

  const ai = cfg.ai || {};
  document.getElementById("setAiBase").value = ai.api_base || "";
  document.getElementById("setAiKey").value = ai.api_key || "";
  document.getElementById("setAiModel").value = ai.model || "";
  document.getElementById("setAiPrompt").value = ai.custom_prompt || "";
  document.getElementById("setAiBatchSize").value = ai.batch_size ?? 5;
  document.getElementById("setAiDelay").value = ai.delay_seconds ?? 1.2;
  document.getElementById("setAiUseProxy").checked = ai.use_proxy !== false;
  openModal("settingsModal");
}

function readAiFormValues() {
  return {
    api_base: document.getElementById("setAiBase").value.trim(),
    api_key: document.getElementById("setAiKey").value.trim(),
    model: document.getElementById("setAiModel").value.trim(),
    custom_prompt: document.getElementById("setAiPrompt").value.trim(),
    batch_size: Math.max(1, Math.min(8, parseInt(document.getElementById("setAiBatchSize").value, 10) || 5)),
    delay_seconds: Math.max(0, parseFloat(document.getElementById("setAiDelay").value) || 0),
    use_proxy: document.getElementById("setAiUseProxy").checked,
  };
}

async function testAI() {
  const btn = document.getElementById("btnTestAI");
  btn.disabled = true;
  btn.textContent = "测试中...";
  try {
    const res = await api("/api/ai/test", {
      method: "POST",
      body: JSON.stringify({ ai: readAiFormValues() }),
    });
    if (res.ok) {
      toast(`AI 接口连通成功！模型回复: ${res.reply}`, "success", 4500);
    } else {
      toast(`测试失败: ${res.error}`, "error", 6500);
    }
  } catch (e) {
    toast(`测试失败: ${e.message}`, "error", 6000);
  } finally {
    btn.disabled = false;
    btn.textContent = "测试 AI 接口连通性";
  }
}

async function saveSettings() {
  const payload = {
    gtnh_root: document.getElementById("setGtnhRoot").value.trim(),
    target_gtnh_version: document.getElementById("setTargetVersion").value.trim() || "2.9.0",
    mods_doc_path: document.getElementById("setDocPath").value.trim(),
    github_token: document.getElementById("setGithubToken").value.trim(),
    curseforge_api_key: document.getElementById("setCurseforgeKey").value.trim(),
    proxy_url: document.getElementById("setProxyUrl").value.trim(),
    use_system_proxy: document.getElementById("setUseSystemProxy").checked,
    ai: readAiFormValues(),
  };
  try {
    await api("/api/config", { method: "POST", body: JSON.stringify(payload) });
    toast("设置已保存", "success");
    closeModal("settingsModal");
    await loadDashboard();
  } catch (e) {
    toast(`保存设置失败: ${e.message}`, "error");
  }
}

async function openSyncModal() {
  const cfg = await api("/api/config");
  const s = cfg.sync || {};
  document.getElementById("syncTargetDir").value = s.game_instance_dir || "";
  document.getElementById("syncMods").checked = s.sync_mods !== false;
  document.getElementById("syncResourcepacks").checked = s.sync_resourcepacks !== false;
  document.getElementById("syncShaderpacks").checked = s.sync_shaderpacks !== false;
  document.getElementById("syncServerutilities").checked = s.sync_serverutilities !== false;
  document.getElementById("syncApplyPatches").checked = s.apply_config_patches !== false;
  document.getElementById("syncBackup").checked = s.backup_before_overwrite !== false;
  document.getElementById("syncDisabledMods").value = (s.disabled_mods || []).join("\n");
  document.getElementById("syncPreviewBox").classList.add("hidden");
  document.getElementById("btnExecuteSync").disabled = true;
  openModal("syncModal");
}

async function previewSync() {
  const syncCfg = {
    game_instance_dir: document.getElementById("syncTargetDir").value.trim(),
    sync_mods: document.getElementById("syncMods").checked,
    sync_resourcepacks: document.getElementById("syncResourcepacks").checked,
    sync_shaderpacks: document.getElementById("syncShaderpacks").checked,
    sync_serverutilities: document.getElementById("syncServerutilities").checked,
    apply_config_patches: document.getElementById("syncApplyPatches").checked,
    backup_before_overwrite: document.getElementById("syncBackup").checked,
    disabled_mods: document
      .getElementById("syncDisabledMods")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean),
  };
  await api("/api/config", { method: "POST", body: JSON.stringify({ sync: syncCfg }) });
  const plan = await api("/api/sync/preview", { method: "POST", body: JSON.stringify({}) });
  const box = document.getElementById("syncPreviewBox");
  box.classList.remove("hidden");
  if (!plan.ok) {
    box.innerHTML = `<div style="color:#f87171;">${esc(plan.error)}</div>`;
    document.getElementById("btnExecuteSync").disabled = true;
    return;
  }

  const sum = plan.summary;
  const rows = (plan.actions || [])
    .map((a) => {
      const badge =
        a.action === "add"
          ? '<span class="pill pill-success">新增</span>'
          : a.action === "replace"
          ? '<span class="pill pill-warn">更新/覆盖</span>'
          : '<span class="pill pill-danger">禁用</span>';
      const oldNote =
        a.old_to_remove && a.old_to_remove.length
          ? `<div class="muted">将移走旧版: ${esc(a.old_to_remove.join(", "))}</div>`
          : "";
      return `
        <div class="sync-item">
          <div>${badge} <code>${esc(a.rel_path)}</code>${oldNote}</div>
          <span class="muted">${fmtSize(a.size)}</span>
        </div>
      `;
    })
    .join("");

  const cfgPreview = plan.config_patches_preview;
  const cfgChanges = cfgPreview && cfgPreview.ok ? (cfgPreview.summary.changes || 0) : 0;
  const cfgHtml = cfgPreview ? `<div style="margin-top:14px;"><strong>Forge .cfg 配置补丁 Diff 预览：</strong>${renderPatchDiffHtml(cfgPreview)}</div>` : "";

  box.innerHTML = `
    <div style="margin-bottom:10px;display:flex;gap:8px;flex-wrap:wrap;">
      <span class="pill pill-success">新增: ${sum.add}</span>
      <span class="pill pill-warn">覆盖: ${sum.replace}</span>
      <span class="pill pill-danger">禁用: ${sum.disable}</span>
      <span class="pill pill-accent">配置补丁改动: ${cfgChanges}</span>
      <span class="pill pill-muted">相同已跳过: ${sum.skipped}</span>
    </div>
    ${rows || '<div class="muted">文件同步部分已是最新。</div>'}
    ${cfgHtml}
  `;
  document.getElementById("btnExecuteSync").disabled = (plan.actions || []).length === 0 && cfgChanges === 0;
}

// Config Patches (.cfg) UI
function renderPatchesTable() {
  const tbody = document.getElementById("patchesTableBody");
  const patches = (state.dashboard && state.dashboard.config_patches) || [];
  if (!patches.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">暂无配置补丁，点击「+ 新增补丁」添加</td></tr>`;
    return;
  }
  tbody.innerHTML = patches
    .map(
      (p) => `
      <tr>
        <td><input type="checkbox" ${p.enabled !== false ? "checked" : ""} onchange="togglePatch('${p.id}', this.checked)" /></td>
        <td>
          <strong>${esc(p.name)}</strong>
          ${p.note ? `<div class="muted">${esc(p.note)}</div>` : ""}
        </td>
        <td><code>${esc(p.file_path)}</code></td>
        <td><code>${esc(p.section || "(任意)")}</code></td>
        <td><code>${esc(p.key)} = ${esc(p.value)}</code></td>
        <td style="text-align:right;">
          <button class="btn btn-secondary btn-sm" onclick="openEditPatch('${p.id}')">编辑</button>
          <button class="btn btn-danger btn-sm" onclick="deletePatch('${p.id}')">删除</button>
        </td>
      </tr>
    `
    )
    .join("");
}

function renderPatchDiffHtml(preview) {
  if (!preview || !preview.ok) {
    return `<div style="color:#f87171;margin-top:8px;">${esc((preview && preview.error) || "无法预览")}</div>`;
  }
  const files = preview.files || [];
  if (!files.length) {
    return `<div class="muted" style="margin-top:8px;">没有已启用的配置补丁。</div>`;
  }
  return files
    .map((f) => {
      const statusBadge =
        f.status === "changed"
          ? `<span class="pill pill-warn">将修改 ${(f.changes || []).length} 处</span>`
          : f.status === "unchanged"
          ? `<span class="pill pill-success">已符合目标值</span>`
          : f.status === "missing"
          ? `<span class="pill pill-danger">目标文件不存在</span>`
          : `<span class="pill pill-warn">有警告</span>`;

      const changesHtml = (f.changes || [])
        .map(
          (c) => `
          <div class="diff-meta">第 ${c.line_no} 行 · ${esc(c.name)} ${c.section ? `[${esc(c.section)}]` : ""}</div>
          <div class="diff-line diff-del">- ${esc(c.before_line)}</div>
          <div class="diff-line diff-add">+ ${esc(c.after_line)}</div>
        `
        )
        .join("");

      const warnsHtml = (f.warnings || [])
        .map((w) => `<div class="diff-warn">⚠️ ${esc(w.name)}: ${esc(w.message)}</div>`)
        .join("");

      const errHtml = f.error ? `<div class="diff-warn">❌ ${esc(f.error)}</div>` : "";
      const okHtml =
        !changesHtml && !warnsHtml && !errHtml
          ? `<div class="diff-meta">全部 ${(f.already_ok || []).length} 项配置已生效，无需修改。</div>`
          : "";

      return `
        <div class="diff-file">
          <div class="diff-file-head">
            <span><code>${esc(f.file_path)}</code></span>
            ${statusBadge}
          </div>
          <div class="diff-lines">${changesHtml}${warnsHtml}${errHtml}${okHtml}</div>
        </div>
      `;
    })
    .join("");
}

async function previewPatches() {
  const box = document.getElementById("patchesDiffBox");
  box.classList.remove("hidden");
  box.innerHTML = `<div class="muted">正在扫描目标游戏目录并计算 Diff...</div>`;
  try {
    const res = await api("/api/config-patches/preview", { method: "POST", body: JSON.stringify({}) });
    const s = res.summary || {};
    box.innerHTML = res.ok
      ? `<div style="margin-bottom:10px;display:flex;gap:8px;flex-wrap:wrap;">
           <span class="pill pill-accent">目标目录: ${esc(res.dst_root)}</span>
           <span class="pill pill-warn">待修改: ${s.changes || 0}</span>
           <span class="pill pill-success">已生效: ${s.unchanged || 0}</span>
           <span class="pill pill-danger">警告: ${s.warnings || 0}</span>
         </div>` + renderPatchDiffHtml(res)
      : `<div style="color:#f87171;">${esc(res.error)}（请先点击右上角「同步到游戏目录」设置目标实例路径）</div>`;
  } catch (e) {
    box.innerHTML = `<div style="color:#f87171;">预览失败: ${esc(e.message)}</div>`;
  }
}

async function applyPatchesOnly() {
  if (!confirm("将对目标游戏实例应用所有已启用的 .cfg 补丁（原文件会自动备份），是否继续？")) return;
  try {
    const res = await api("/api/config-patches/apply", { method: "POST", body: JSON.stringify({}) });
    if (res.ok) {
      toast(`已应用补丁：修改 ${(res.applied_files || []).length} 个文件，共 ${res.applied_changes || 0} 处`, "success", 4500);
      await previewPatches();
    } else {
      toast(`应用失败: ${res.error || (res.errors || []).join("; ")}`, "error", 5500);
    }
  } catch (e) {
    toast(`应用失败: ${e.message}`, "error");
  }
}

function openAddPatch() {
  document.getElementById("patchModalTitle").textContent = "新增配置补丁";
  document.getElementById("patchId").value = "";
  document.getElementById("patchName").value = "";
  document.getElementById("patchFilePath").value = "";
  document.getElementById("patchSection").value = "";
  document.getElementById("patchKey").value = "";
  document.getElementById("patchValue").value = "";
  document.getElementById("patchNote").value = "";
  document.getElementById("patchEnabled").checked = true;
  openModal("patchModal");
}

function openEditPatch(id) {
  const p = ((state.dashboard && state.dashboard.config_patches) || []).find((x) => x.id === id);
  if (!p) return;
  document.getElementById("patchModalTitle").textContent = "编辑配置补丁";
  document.getElementById("patchId").value = p.id;
  document.getElementById("patchName").value = p.name || "";
  document.getElementById("patchFilePath").value = p.file_path || "";
  document.getElementById("patchSection").value = p.section || "";
  document.getElementById("patchKey").value = p.key || "";
  document.getElementById("patchValue").value = p.value ?? "";
  document.getElementById("patchNote").value = p.note || "";
  document.getElementById("patchEnabled").checked = p.enabled !== false;
  openModal("patchModal");
}

async function savePatch() {
  const id = document.getElementById("patchId").value;
  const payload = {
    name: document.getElementById("patchName").value.trim(),
    file_path: document.getElementById("patchFilePath").value.trim(),
    section: document.getElementById("patchSection").value.trim(),
    key: document.getElementById("patchKey").value.trim(),
    value: document.getElementById("patchValue").value.trim(),
    note: document.getElementById("patchNote").value.trim(),
    enabled: document.getElementById("patchEnabled").checked,
  };
  try {
    if (id) {
      await api(`/api/config-patches/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("补丁已更新", "success");
    } else {
      await api("/api/config-patches", { method: "POST", body: JSON.stringify(payload) });
      toast("已添加补丁", "success");
    }
    closeModal("patchModal");
    await loadDashboard();
  } catch (e) {
    toast(`保存失败: ${e.message}`, "error");
  }
}

async function togglePatch(id, enabled) {
  try {
    await api(`/api/config-patches/${id}`, { method: "PUT", body: JSON.stringify({ enabled }) });
    await loadDashboard();
  } catch (e) {
    toast(`切换失败: ${e.message}`, "error");
  }
}

async function deletePatch(id) {
  if (!confirm("确定删除这条配置补丁？")) return;
  try {
    await api(`/api/config-patches/${id}`, { method: "DELETE" });
    toast("已删除补丁", "info");
    await loadDashboard();
  } catch (e) {
    toast(`删除失败: ${e.message}`, "error");
  }
}

// Uninstall Modal
function openUninstallModal(ids) {
  if (!ids || !ids.length) return;
  state.uninstallIds = ids;
  const projs = (state.dashboard.projects || []).filter((p) => ids.includes(p.id));
  const listEl = document.getElementById("uninstallTargetList");
  listEl.innerHTML = projs
    .map((p) => {
      const files = (p.local_matched || []).map((f) => f.filename).join(", ") || "（本地无匹配文件）";
      return `<div class="asset-item"><strong>${esc(p.name)}</strong><span class="muted">${esc(files)}</span></div>`;
    })
    .join("");

  const hasGameDir = !!(state.dashboard && state.dashboard.game_instance_dir);
  const gameCb = document.getElementById("uninstRemoveGame");
  gameCb.checked = hasGameDir;
  gameCb.disabled = !hasGameDir;
  document.getElementById("uninstRemoveLocal").checked = true;
  document.getElementById("uninstRemoveList").checked = false;
  openModal("uninstallModal");
}

async function confirmUninstall() {
  const btn = document.getElementById("btnConfirmUninstall");
  btn.disabled = true;
  btn.textContent = "正在卸载...";
  try {
    const res = await api("/api/uninstall", {
      method: "POST",
      body: JSON.stringify({
        project_ids: state.uninstallIds,
        remove_local_files: document.getElementById("uninstRemoveLocal").checked,
        remove_from_game_instance: document.getElementById("uninstRemoveGame").checked,
        remove_from_list: document.getElementById("uninstRemoveList").checked,
      }),
    });
    if (res.ok) {
      toast(
        `卸载完成：本地移入备份 ${(res.removed_local || []).length} 个，游戏目录移除 ${(res.removed_game || []).length} 个`,
        "success",
        4500
      );
      state.uninstallIds.forEach((id) => state.selectedIds.delete(id));
      closeModal("uninstallModal");
      await loadDashboard();
    } else {
      toast(`卸载部分失败: ${(res.errors || []).join("; ")}`, "error", 5500);
    }
  } catch (e) {
    toast(`卸载失败: ${e.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "确认卸载";
  }
}

async function executeSync() {
  const btn = document.getElementById("btnExecuteSync");
  btn.disabled = true;
  btn.textContent = "正在同步...";
  try {
    const res = await api("/api/sync/execute", { method: "POST", body: JSON.stringify({}) });
    if (res.ok) {
      toast(`同步完成！共执行 ${(res.done || []).length} 项操作`, "success", 4500);
      await previewSync();
    } else {
      toast(`同步部分失败: ${(res.errors || []).join("; ")}`, "error", 6000);
    }
  } catch (e) {
    toast(`同步出错: ${e.message}`, "error");
  } finally {
    btn.textContent = "确认执行同步";
  }
}

// Event bindings
document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("btnCheckAll").addEventListener("click", checkAll);
  document.getElementById("btnBatchUpdate").addEventListener("click", batchUpdate);
  document.getElementById("btnBatchAI").addEventListener("click", batchAnalyzeAI);
  document.getElementById("btnBatchUninstall").addEventListener("click", () => openUninstallModal(Array.from(state.selectedIds)));
  document.getElementById("btnConfirmUninstall").addEventListener("click", confirmUninstall);
  document.getElementById("btnAddPatch").addEventListener("click", openAddPatch);
  document.getElementById("btnSavePatch").addEventListener("click", savePatch);
  document.getElementById("btnPreviewPatches").addEventListener("click", previewPatches);
  document.getElementById("btnApplyPatches").addEventListener("click", applyPatchesOnly);
  document.getElementById("btnSettings").addEventListener("click", openSettings);
  document.getElementById("btnSaveSettings").addEventListener("click", saveSettings);
  document.getElementById("btnTestAI").addEventListener("click", testAI);
  document.getElementById("btnSyncModal").addEventListener("click", openSyncModal);
  document.getElementById("btnPreviewSync").addEventListener("click", previewSync);
  document.getElementById("btnExecuteSync").addEventListener("click", executeSync);
  document.getElementById("btnAddProject").addEventListener("click", openAddProject);
  document.getElementById("btnSaveProject").addEventListener("click", saveProject);
  document.getElementById("btnDeleteProject").addEventListener("click", deleteProject);
  document.getElementById("btnConfirmDownload").addEventListener("click", confirmReleaseDownload);
  document.getElementById("btnRefreshBackups").addEventListener("click", loadBackups);

  document.getElementById("btnReanalyzeAI").addEventListener("click", () => {
    if (state.currentAIProject) analyzeSingleAI(state.currentAIProject.id);
  });

  document.getElementById("btnCleanAllDups").addEventListener("click", () => {
    const allOld = (state.dashboard.duplicates || []).flatMap((g) => g.recommended_remove || []);
    cleanDuplicateFiles(allOld);
  });

  document.getElementById("btnImportDoc").addEventListener("click", async () => {
    try {
      const res = await api("/api/import-doc", { method: "POST", body: JSON.stringify({}) });
      const st = res.import_stats || {};
      toast(`导入完成：新增 ${st.added || 0}，合并 ${st.updated || 0}，共 ${st.total || 0} 个项目`, "success");
      await loadDashboard();
    } catch (e) {
      toast(`导入失败: ${e.message}`, "error");
    }
  });

  document.getElementById("btnWritebackDoc").addEventListener("click", async () => {
    if (!confirm("将根据本地最新文件回写 mods说明.md 中的版本号和日期（自动备份原文件为 .bak），是否继续？")) return;
    try {
      const res = await api("/api/writeback-doc", { method: "POST", body: JSON.stringify({}) });
      if (res.ok) toast(`回写成功：已更新 ${res.updated_lines} 行`, "success");
      else toast(res.error || "回写失败", "error");
    } catch (e) {
      toast(`回写失败: ${e.message}`, "error");
    }
  });

  // Auto-parse GitHub / Modrinth / CurseForge URL when pasted in Add/Edit Project
  document.getElementById("projUrl").addEventListener("input", (e) => {
    const val = e.target.value.trim();
    const mGh = val.match(/github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)/i);
    if (mGh) {
      document.getElementById("projSourceType").value = "github";
      document.getElementById("projOwner").value = mGh[1];
      document.getElementById("projRepo").value = mGh[2].replace(/\.git$/, "");
      if (!document.getElementById("projName").value) {
        document.getElementById("projName").value = mGh[2].replace(/\.git$/, "");
      }
      return;
    }
    const mMr = val.match(/modrinth\.com\/(?:mod|plugin|datapack|shader|resourcepack|modpack|project)\/([A-Za-z0-9_.-]+)/i);
    if (mMr) {
      document.getElementById("projSourceType").value = "modrinth";
      document.getElementById("projExternalId").value = mMr[1];
      if (!document.getElementById("projName").value) {
        document.getElementById("projName").value = mMr[1];
      }
      return;
    }
    const mCf = val.match(/curseforge\.com\/minecraft\/[^/]+\/([A-Za-z0-9_.-]+)/i);
    if (mCf) {
      document.getElementById("projSourceType").value = "curseforge";
      document.getElementById("projExternalId").value = mCf[1];
      if (!document.getElementById("projName").value) {
        document.getElementById("projName").value = mCf[1];
      }
    }
  });

  // Tabs
  document.querySelectorAll("#filterTabs .tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#filterTabs .tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.filter = btn.dataset.filter;
      renderMainView();
    });
  });

  // Search
  document.getElementById("searchInput").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderMainView();
  });

  // Select all in current filtered table
  document.getElementById("checkAllBox").addEventListener("change", (e) => {
    const items = getFilteredProjects();
    if (e.target.checked) items.forEach((p) => state.selectedIds.add(p.id));
    else items.forEach((p) => state.selectedIds.delete(p.id));
    renderProjectsTable();
    updateSelectionButtons();
  });

  // Close modal triggers
  document.querySelectorAll("[data-close]").forEach((el) => {
    el.addEventListener("click", () => closeModal(el.dataset.close));
  });

  loadDashboard();
});
