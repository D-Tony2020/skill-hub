# Changelog

## 0.7.3 - 2026-12-28

第一次线上并入录音后发现的两处：

- 引用表里录音的 `ts` 写成了编号，校验现在要求写成日期加时刻。
- 录音里冒出还没登记代号的客户，真名进了引用表的 note。编译提示词写明：换成"行业 + 待登记代号"，并在日志里提醒登记。

## 0.7.2 - 2026-12-28

- 修：云端检出 brain-lake 时不在 main 分支上，飞书同步完以后检出没有快进，编译每次都晚一小时，22:20 定稿也编不到最后一小时的飞书和录音。现在 `claude/` 分支和游离提交也快进；没跟上时在同步结果里写明。
- 修：计划任务用 pythonw 跑 `voice.py`，没有标准输出，活干完了却以退出码 1 结束。

## 0.7.1 - 2026-12-28

修：编译只读当天的录音卡，往前补录的、当天定稿以后才整理出来的、电脑关机后补上的录音，推到了 brain-lake 却从不进编译。

- 编译输入「录音」一节加「往日晚到的录音」：列出还没编译过的往日条目，一次最多 60 条，从最早的开始。
- 哪些条目编译过，记在 `state/second-brain.json` 的 `voice_seen`；只有知识仓库推送成功才记。

## 0.7.0 - 2026-12-28

两件事：把随身录音接进来，每天产出个人上下文；让"时间"由代码管，不再靠编译 Agent 记得。

录音（`scripts/voice.py`，新）：
- 本机读录音 App「饭耳」写进 iCloud 云盘的转写（只打开「饭耳记录.json」，健康、足迹、微信消息文件不碰），用 `claude -p`（默认 Sonnet，不给工具）整理成「安排、承诺、决定、工作」四类短句，推到 brain-lake 的 `voice/days/<日期>.json`。音频不读，完整转写不另存副本。小对话拼在一起问，省额度；App 里删掉或重新切分的对话，卡里跟着去掉。
- 模型之后代码再把一道关：遮密钥、真名换代号、连续照抄转写的不收、日期必须能从转写里真有的说法换算出来、个人事项碰到健康和钱等话题只留有这么件事。没有代号对照表就拒绝运行。
- 收尾时脚本生成 `me/today.md`（每日个人上下文）：到期的承诺、往后的安排、今天和昨天录音里的事。只在私有仓库，不发布。
- 新证据前缀 `ev:voice/<日期>/<编号>`；依据只有录音的不能标【事实】；录音有更新也算新原料，会触发白天的增量编译。

时间（`scripts/ledger.py`，新）。起因：12-28 实测 now.md 还写着"12-09 前签合同"，两张项目卡 20 多天没更新，而探针只抽当天原料，查不出来。
- 承诺台账 `me/commitments.jsonl`：谁答应谁什么、哪天到期。到期和逾期由代码算，写进 now.md 的「到期提醒」。
- 现状台账 `state.jsonl`：易变的状态按键取值，校验同一个键只有一个现行值，旧值不能改写或删除。
- 过期扫描 `brain.py stale`：找出还当现状写、日期却已经过去的地方，定稿每次至少处理 8 处。日回顾写了新进展、项目卡没跟上的也报出来（12-25 日回顾记了一个项目暂停，项目卡和 now.md 三天没改）。
- 新护栏：没有新依据不能把【陈述】【建议】【未知】改成【事实】；项目卡里删掉的引用要能在 timeline 找到。
- 探针加两类题：到期的承诺问不问得到，过期的说法会不会被当成现状。
- 修：「（复核 MM-DD：…）」「（MM-DD 被取代：…）」里的日期是编译自己记的账，不再当成事实去原文里核。
- 修：飞书只有一个来源没跟上时，警告写明是哪个来源，不再说成整个飞书没同步。
- 修：引用后面紧跟全角左括号时（schema 里 timeline 的标准写法），括号里的字会被算进引用。

## 0.6.3 - 2026-12-05

修 Windows 上会话 hook 狂弹终端窗口：连着恢复或结束几个会话，十几分钟里堆出 168 个抢焦点的空白 Windows Terminal 窗口。

- session_card.py `_spawn()`：后台 worker 原来用 `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW` 启动。`CREATE_NO_WINDOW` 和 `DETACHED_PROCESS` 一起用时会被系统忽略，worker 没有控制台，它跑的每一条 git（`lake.py`、`brain.py`）都会新开一个控制台；Win11 默认交给 Windows Terminal，每条命令弹一个窗口。改成只用 `CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`（仍尝试脱离作业对象）：worker 有一个看不见的控制台，子进程都继承它。hook 返回后 worker 照样在后台跑完。
- 实测：本机触发一次 session-start，worker 完成收割、提交和推送，新开的终端窗口数为 0。

## 0.6.2 - 2026-12-04

分身的闭环评测发现两处团队版问题：团队版 index 列了 `now.md`、`journal/`（没发布），分身照着说；index 的项目状态停在 12-03 21:00，比项目卡旧（HG 驻场已定在 12-07 那周，index 还写"待定"）。

- publish.py：生成团队版时检查引用。指向私库有、团队版没发布的文件或目录的表格行、只剩这类引用的列表项整行删掉；其他行把反引号路径标"（只在私库）"、链接改成纯文字。带占位符的写法不动。结果里多一个 `pruned`。
- validate 新护栏：这一轮改了项目卡的「一句话」「现在在哪一步」「已验证到哪一级」，index.md 却没动，就不让提交（状态不用改也要更新 index 的 as_of，表示核对过）。编译提示词同步加了这条规则。

## 0.6.1 - 2026-12-04

- 修 mirror.py：镜像配置存不进 `~/.second-brain/config.json`（`save_config` 只保留已知键，`mirrors` 不在里面），计划任务里的 `sync` 报"还没有镜像"。

## 0.6.0 - 2026-12-04

- 新增 `scripts/mirror.py`：知识仓库的本机只读镜像，让人用 Obsidian 随时看编译结果（Dean 在设计方案上提的需求：消费者多一个"我"）。
  - `install` 单独克隆、排除 `.obsidian/`、新笔记默认进 `inbox/manual/`、登记 Obsidian 库、注册计划任务 `SecondBrainMirror`（每 10 分钟 + 登录时）。
  - `sync` 对齐远端；`inbox/manual/` 里停笔 5 分钟的笔记先推回去，下一轮编译并入；其他被改过的已跟踪文件先备份再覆盖；推送失败不丢笔记。
  - 镜像根目录写「镜像状态.md」（不进仓库），连续失败弹 Windows 通知；`status` / `uninstall`；`--no-inbox` 做纯只读镜像（例如 brain-lake）。
  - 镜像要提交笔记而机器上没有全局 git 身份时，照抄 Agent 工作副本里的 `user.name` / `user.email`。

## 0.5.4 - 2026-12-04

- 编译提示词：同事在团队群里分享的文档、方法、经验也算"会改变下一步"的东西；日回顾「做了什么」单列「团队与方法」一组，值得沉淀的标"→ playbook 候选"（12-04 的编译把 FDE 群里一份 FDE 全流程文档和一条 PR 划分原则当成闲聊略过了）。

## 0.5.3 - 2026-12-04

- 修飞书断供：brain-lake 的 feishu-sync 定时触发在 GitHub 上从没生效过（12-04 发现，scheduled 运行记录为 0），当天的飞书消息没进湖，编译却写成"飞书无增量"。
  - 新增 `cloud-daily --sync [--sync-wait 秒]`：编译前推一次 brain-lake 的 `triggers/feishu-sync.txt`，feishu-sync workflow 改为在这个文件被推送时运行，脚本等它同步完（10 分钟内同步过就不再触发）再重建飞书湖、选日期。实测 25 秒。
  - 编译输入「0. 本次编译」写明这次同步的结果；飞书白天超过 90 分钟没同步成功（或补编往日时最后一次同步早于那天结束），加一行警告，要求日回顾「缺源」照写，不能写成"没有新消息"。

## 0.5.2 - 2026-12-04

- publish.py：有变化时，内容没变的文件原样保留（`published` 时间戳和读者版 AGENTS.md 的生成时间不刷新），返回 `changed_files` 只列真正改了的文件。之前每次发布都刷新所有文件的时间戳，团队版 PR 里三四个文件的改动会显示成三十多个文件。

## 0.5.1 - 2026-12-04

- 编译提示词：区分「现实变了」和「编译写错了」。前者旧说法挪进 timeline；后者直接改正，日志写「更正：……」，卡里不留"之前写错了"的说明（来自新提示词第一次真实运行的产出核对）。

## 0.5.0 - 2026-12-04

参考开源社区的 Agent 记忆系统（Karpathy 的 LLM 维基、Anthropic 的记忆分层、Letta、Graphiti、ACE、SoMem、Eywa）打磨编译：AI 管内容，代码守边界。

- 编译提示词重写（`references/compile-prompt.md`）：先讲这个仓库给谁用、"会不会改变下一步怎么做"这一条取舍标准，少列死规则；分**增量**（白天每小时，只处理新原料，只改条目不整篇重写，没值得写的就一个文件都不改）和**定稿**（21:45 以后 / 补编往日：收拢日回顾、复核今天写的结论、探针自测）两种模式；现状被推翻时旧说法挪进 timeline；达到门槛可以新建 stub 项目卡；now.md「在跑的自动化」照知识仓库的 `.brain/automations.yml` 写；加示范。
- 编译输入：同一天第二次起只展开上次编译之后新进湖的飞书消息和有更新的会话（按记下的 brain-lake HEAD 做 git diff），更早的只列条数；开头写明模式和范围。
- 新增 `scripts/guards.py`，`validate` 新增护栏（只查本轮新增或改动的行）：编译日志 `log/<YYYY-MM>.md` 必须追加；一轮删改超过三成要声明「大改」，删文件要声明「删除」；标记白名单；进展分级白名单；now.md 正文 5000 字上限；硬锚点核验（日期、金额、百分比要能在引用的原文里找到，相对日期按原文日期换算）。
- 新增 `brain.py probe-sample` / `probe-record`：定稿时按规则从当天原料抽题（不看仓库写了什么），只读知识仓库作答，判对 / 漏 / 错 / 不必收；结果随 `cloud-finish` 推到 brain-lake 的 `state/probes/<日期>.json`。
- `cloud-daily` / `cloud-prepare` 新增 `--mode incremental|final`；提示词里的收尾命令在白天模式下带上 `--intraday`（之前漏了，漏编日期的提示会按非白天规则算）；机械汇总也写日志；`log` 加入 frontmatter type。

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
