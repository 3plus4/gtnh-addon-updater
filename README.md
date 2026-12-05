# GTNH 私货模组自动更新工具

纯 Python 标准库编写（无需安装第三方依赖），直接双击 `启动.bat` 即可打开本地 Web 界面（默认 `http://127.0.0.1:8765`）。

## 主要功能
1. **自动导入 `mods说明.md`**：首次启动自动解析上级目录的 `mods说明.md`，提取所有 GitHub / CurseForge 项目、分类、目标 GTNH 版本与禁用模组列表；更新后支持一键回写版本号与日期。
2. **本地扫描与重复检测**：自动读取 `.jar` 中的 `mcmod.info` / `MANIFEST.MF` 与文件名版本，实时检测同模组多版本残留（如重复 jar）并支持一键移入 `_backup/`。
3. **GitHub Releases 并发检查与安全覆盖**：
   - 自动过滤 `-sources` / `-dev` / `-api` 等无关文件，支持单项目正则筛选与多文件下载（如 `GT-Never-Reset` + `gtnrlib`）。
   - 下载替换前自动将旧版本移入 `_backup/`，可在 Web 界面随时恢复。
4. **GTNH 适配检测（关键词快检 + AI 深度分析）**：
   - 每次检查更新时自动扫描 Release 说明与文件名中的目标 GTNH 版本、Java 版本与破坏性变更提示。
   - 在「设置」中填入任意 OpenAI 兼容接口（OpenAI / DeepSeek / Gemini 兼容端点 / 本地 Ollama 等），即可让 AI 结合最近 Releases、文件名和最近 10 条 Commit 判断对目标 GTNH 版本的适配情况。
5. **一键同步到游戏实例**：支持预览差异（新增 / 覆盖 / 禁用官方模组 / 跳过相同文件），自动替换目标 `mods/` 中的旧版私货而不影响官方模组。


## 配置

1. 复制 `data/config.example.json` 为 `data/config.json`。
2. 按本机路径填写 `gtnh_root`、`mods_doc_path` 和同步目录。
3. 如需检查 GitHub 更新或使用 AI 分析，在配置里填入相应密钥。不要把 `data/config.json` 和 `data/state.json` 提交到 Git。

双击 `启动.bat` 后访问 http://127.0.0.1:8765 。
