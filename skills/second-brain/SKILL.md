---
name: second-brain
description: 第二大脑的采集与每日编译：把本机 Claude Code / Cowork 会话和 claude.ai 导出包收进本机原始湖 agent-sessions，会话结束时往知识仓库 inbox 写会话卡，每晚读当天增量（飞书湖、Claude 会话、Granola）编译日回顾、更新 now.md 和项目卡，校验后提交推送。用户说"编译一下今天的第二大脑""补跑某天的日回顾""给这个会话写张会话卡""解析一下 Claude 导出包""查我在 Claude 里聊过的某件事""第二大脑每日任务怎么没跑"时使用。不用于查飞书历史（用 feishu-kb），也不用于发布给同事的派生仓库（P2 的 brain-publish）。
license: Proprietary
---

# second-brain：采集与每日编译

第二大脑是一个私有知识仓库（下称"仓库"），里面只放编译后的工作记忆和 `ev:` 证据定位，原件留在本机原始湖和原系统。这个 Skill 负责本机这一侧：把 Claude 的会话收进原始湖、在会话结束时写会话卡、每晚把当天增量编译进仓库。仓库自己的读写规则在仓库根目录的 `AGENTS.md` 和 `.brain/schema.md`，写仓库前先读它们。

下文 `$S` 指本 Skill 的 `scripts/` 目录（相对 SKILL.md 所在目录）。

## 适用前提

- Windows 上的 Claude 桌面版（Code 标签页）或 Claude Code；Python 3.10+、git。会话收割和会话卡在 macOS / Linux 上也能跑，计划任务脚本只有 Windows 版。
- 仓库已经建好（有 `.brain/`、`AGENTS.md`），并已推到私有远端。
- 飞书湖（`feishu-kb`）可选：没有时编译只读 Claude 会话。
- 无人值守的 LLM 编译要求 `claude` CLI 自己登录过（`claude auth status` 显示 loggedIn）。桌面版会话的登录不共享给命令行；没登录时每日任务只做机械汇总，并弹通知提醒。

## 源码、更新与反馈

- 源码仓库：<https://github.com/D-Tony2020/skill-hub>，目录 `skills/second-brain/`，分支 `main`。改动经 PR 合并，不改已安装的副本。
- 更新：从仓库装的在仓库里 `git pull` 后 `node tools/hub/cli.mjs install second-brain --force`。计划任务和 hook 指向安装后的副本，更新后不用重新注册。
- 反馈：用 skill-feedback，或在仓库提 issue，标题以 `[second-brain]` 开头。

## 首次安装（Agent 代跑，用户只需确认）

1. `python $S/brain.py init --brain <仓库路径>`：写 `~/.second-brain/config.json`。`cards_since` 默认今天，之前的老会话不补卡。
2. `python $S/sessions.py harvest`：第一次全量收割，之后只处理有变化的转录文件。
3. `python $S/brain.py install-hook`：在 `~/.claude/settings.json` 的 `SessionEnd` 加会话卡 hook（会先备份 settings.json）。`--remove` 卸载。
4. Windows：用 PowerShell 运行 `$S/windows/register.ps1` 注册计划任务 `SecondBrainDaily`（北京时间 22:00，登录后补跑）。
5. 可选：让用户在浏览器里完成 `claude auth login`（后台运行命令，把链接发给用户），无人值守编译才会走 LLM。

## 原始湖 agent-sessions

- 位置 `~/agent-sessions/`（配置 `lake_home`）。`lake.sqlite` 的 `items` 表字段与 feishu-kb 一致：id、source、kind、container、container_name、title、author、ts、url、path、body、extra、origin_updated。`sessions` 表一个会话一行。`sessions/<YYYY-MM>/` 下是可 Grep 的 Markdown。
- source：`claude-code`、`cowork`（工作目录在 scratch-workspaces 下的桌面会话）、`claude-chat`、`claude-project`。一轮一条，id `claude:<session_id>#<轮次>`。
- 只保留：用户消息、每轮最终回复、写操作（改文件、commit、推送、发布、发消息、建任务……）、链接、收尾小结。只读工具（读文件、搜索、网页）的输出不收。疑似密钥入库前遮掉。永不读取 `.credentials.json`、`session-env`、`shell-snapshots`；子代理转录不收。
- 查询：`python $S/sessions.py search "关键词" --text [--since 日期] [--source cowork]`；`get <id> [--whole]`；`list --date YYYY-MM-DD`；`status`。

## Claude Chat / Projects 导出包

用户在 claude.ai「设置 → 隐私 → 导出数据」下载 zip（手动，每月一次即可）。两种用法：
- 直接解析：`python $S/sessions.py import-export <zip 或解压目录>`。
- 丢进 `~/.second-brain/claude-exports/`，每日任务自动解析，处理完挪进 `done/`。

同一会话 `updated_at` 没变就跳过；项目说明、项目指令和知识文件名单另存一条（kind `project`）。

## 会话卡

- 格式见仓库 `.brain/schema.md`「会话卡」：frontmatter（id、type: session-card、visibility、as_of、agent、session、time、project、turns）+ 7 项（意图、决策、产出、外部动作、输入材料、未完成、纠错）。写到 `<仓库>/inbox/agents/<日期>-<会话前 8 位>.md`。
- 触发：SessionEnd hook（后台写，不拖住退出）；每日任务里的 `sweep` 给闲置超过 `card_idle_hours` 的会话补写（桌面端会话不一定触发 SessionEnd）。手动：`python $S/session_card.py card --session <id>`。
- 产出、外部动作、输入材料按规则从转录抽；意图、决策、未完成、纠错在 claude CLI 已登录时让 `claude -p` 补写，否则留规则版（决策、纠错只列【候选·待核】）。
- 写入前脱敏：删密钥、手机号、证件号，真名换代号（`<仓库>/.brain/local/aliases.yml`）。定时任务和编译自己起的会话不写卡。同一会话的卡未被编译前原地更新，编译并入后从下一轮开新卡。

## 每日编译

`python $S/brain.py daily`（计划任务调用）依次：收割 → 解析导出包 → 补会话卡 → prepare → compile → validate → commit。

- **prepare**：生成 `~/.second-brain/runs/<日期>/digest.md`（只在本机），含来源状态、待并入的 inbox、当天 Claude 会话、飞书当天消息 / 文档 / 妙记 / 日程。
- **compile**：`claude -p` 按 `references/compile-prompt.md` 写日回顾 `journal/YYYY/MM/<日期>.md`，只把影响后续行动的变化写进 `now.md` 和项目卡，每个 `ev:` 登记进 `evidence/refs.jsonl`。CLI 没登录时退回机械汇总（只列事实、不改 now.md），日回顾里写明原因。
- **validate**：frontmatter（id 全库唯一、type、visibility、as_of；会话卡另查 agent/session/time/project）、`ev:` 格式和登记、新登记的引用能在本机湖里解析、密钥与手机号证件号（含仓库 `.brain/redact.yml` 的 deny_patterns）、客户和人员真名、private 标记成对。不通过就不提交，失败原因写进 `runs/<日期>/validate.json` 并弹通知；报告不重复命中的敏感内容。
- **commit**：删掉已并入的会话卡（机械汇总不算并入，卡留在 inbox 等下次 LLM 编译），`git add -A`，一天一个 commit，远端有新提交先 rebase，再推送。
- 日期：不带 `--date` 时，北京时间 21:45 前编昨天、之后编今天；最近 3 天里漏编的会补上，已编过的不重复。

**在桌面端会话里手动编译**（有 Granola 连接器，效果最好）：`brain.py prepare --date D` → `brain.py prompt --date D` 拿到提示词，照做（读 digest、写日回顾和 now.md、登记引用）→ `brain.py validate` → `brain.py commit --date D`。

## 排错

- `python $S/brain.py status`：上次每日任务每一步的结果、编过哪些日期。日志 `~/.second-brain/logs/`（daily、launcher、cards）和 `~/agent-sessions/logs/harvest.log`。
- 机械汇总而不是 LLM 编译：`claude auth status` 没登录。
- hook 没写卡：看 `~/.second-brain/logs/cards.log`；会话只有定时任务消息、或没有新的用户消息时不写卡是正常的。
- 推送失败：远端有冲突时提交留在本地，下次运行会再推。
