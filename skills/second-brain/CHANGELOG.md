# Changelog

## 0.4.0 - 2026-12-03

- 新增 publish.py：按 audiences.yml 从知识仓库生成团队派生仓库（brain-team）的内容；删私有段落、改写引用（飞书链接 / 内部依据）、生成读者版 AGENTS.md 和代号对照、泄漏检查不过整次取消、内容没变不写

## 0.3.0 - 2026-12-03

- 云端白天每小时增量编译：cloud-daily / cloud-prepare / cloud-finish 新增 --intraday；当天 21:45 以后定稿，之前只在 brain-lake 或 inbox 有新原料时编（按 state/second-brain.json 记下的 HEAD 判断），没有就直接结束

## 0.2.0 - 2026-12-03

- 云端模式（第二大脑整体上云第 2 步）：采集和编译从本机计划任务改为 GitHub + Claude 云端定时任务。
  - 新增 `scripts/lake.py`：从私有仓库 brain-lake 重建临时的飞书湖 `kb.sqlite`（表结构同 feishu-kb，chats 表由 im 条目的 kind 推出）和会话湖 `lake.sqlite`（含 `exports/claude-ai/` 里的导出包），内容没变就复用；`overlay_push` 在远端分支上叠加改动直接推送，不碰克隆的工作区，推送被拒自动重拉重试，删卡前核对内容没被改过。
  - `brain.py`：`prepare`、`validate`、`prompt`、`commit`、`status` 支持 `--lake`（或环境变量 `BRAIN_LAKE`）和 `--brain`；运行状态改存 brain-lake 的 `state/second-brain.json`，客户代号对照读 `config/aliases.yml`，云端核验不了的 `ev:local/` 只报警告。
  - 新增 `brain.py cloud-daily` / `cloud-prepare` / `cloud-finish`：云端会话本身就是编译器，不调用 `claude -p`；`cloud-finish` 校验 → 提交推送知识仓库 → 删掉 brain-lake 里已并入的会话卡、推回编译状态，有漏编的日期就给出下一条命令。新增 `brain.py kb search|get`（云端没有 feishu-kb 的 kb.py）。
  - `references/compile-prompt.md`：分本机 / 云端两段；云端允许读 Granola 连接器，git 由收尾脚本做。
  - 会话卡 hook 默认只按规则写卡（`card_llm: always` 才在 hook 里调用 `claude -p`），配置了 brain-lake 克隆时，卡和过滤后的会话（`.md` + 用于重建的 `.json`）在后台推到 brain-lake，推不出去就留在 `~/.second-brain/outbox/` 下次再推。新增 SessionStart 入口 `session_card.py session-start`：后台补推漏掉的会话、给闲置会话补卡，前台对本机知识仓库 `git pull --ff-only`（最多 8 秒）。`brain.py install-hook` 同时注册两个 hook。
  - 新增 `sessions.py push-backfill`：把现有原始湖整体按 brain-lake 目录导出（推到克隆，或 `--out` 写到目录），远端没有编译状态时用本机记录初始化；`sessions.py --lake` 可查重建出来的会话湖。
  - 删除 `scripts/windows/`（计划任务 SecondBrainDaily 不再使用）；本机的 `compile` / `daily` 保留但标为废弃。

## 0.1.0 - 2026-12-03

- 第二大脑 P1 的 Claude 部分：
  - `sessions.py`：Claude Code / Cowork 转录增量收割进本机原始湖 agent-sessions（条目格式与 feishu-kb 一致），claude.ai 导出包解析，search / get / list / status。
  - `session_card.py`：SessionEnd hook 后台写会话卡到知识仓库 `inbox/agents/`，闲置会话兜底补卡；规则抽取 + 可选 `claude -p` 补写；写入前脱敏和真名换代号。
  - `brain.py`：init、install-hook、prepare、compile（`claude -p` 或机械汇总兜底）、validate、commit、daily、status。
  - `scripts/windows/`：计划任务 SecondBrainDaily（北京时间 22:00，在 Claude 容器内运行）。
