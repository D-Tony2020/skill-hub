---
name: second-brain
description: 第二大脑的采集与每日编译（云端模式）：本机会话 hook 把 Claude Code / Cowork 会话和会话卡推到私有仓库 brain-lake，Claude 云端定时任务白天每小时读 brain-lake 里的当天增量（飞书、Claude 会话、会话卡）和 Granola，增量编译日回顾、更新 now.md 和项目卡，22:20 定稿（复核 + 探针自测），校验（含日志、改动幅度、硬锚点）后提交推送知识仓库。用户说"编译一下今天的第二大脑""补跑某天的日回顾""给这个会话写张会话卡""把会话补推到 brain-lake""解析一下 Claude 导出包""查我在 Claude 里聊过的某件事""第二大脑每日编译怎么没跑""我想在 Obsidian 里看第二大脑 / 本机镜像没更新""把我的日常录音接进第二大脑""今天的个人上下文""哪些承诺快到期 / 第二大脑里哪些内容过期了"时使用。不用于查飞书历史（用 feishu-kb），也不用于发布给同事的派生仓库（P2 的 brain-publish）。
license: Proprietary
---

# second-brain：采集与每日编译

第二大脑是一个私有知识仓库（下称"知识仓库"），只放编译后的工作记忆和 `ev:` 证据定位；原件放在另一个私有仓库 **brain-lake**。知识仓库自己的读写规则在它根目录的 `AGENTS.md` 和 `.brain/schema.md`，写之前先读。

下文 `$S` 指本 Skill 的 `scripts/` 目录（相对 SKILL.md 所在目录）。

## 运行在哪

| 在哪 | 做什么 | 入口 |
| --- | --- | --- |
| GitHub Actions（不在本 Skill） | 飞书增量同步进 brain-lake 的 `feishu/` | brain-lake 仓库里的工作流 |
| 本机 Claude Code / 桌面版 | 会话结束写会话卡，把卡和过滤后的会话推到 brain-lake；会话开始补推漏掉的、拉取知识仓库 | SessionEnd / SessionStart hook |
| 本机计划任务（可选） | 整理随身录音的转写，把每日卡推到 brain-lake | `voice.py run`（见「随身录音」） |
| 本机计划任务（可选） | 知识仓库的只读镜像，给人用 Obsidian 看；inbox/manual 里写的笔记推回去 | `mirror.py sync`（见「本机只读镜像」） |
| Claude 云端定时任务（北京时间 09:20–22:20 每小时） | 克隆知识仓库、brain-lake、skill-hub，会话本身就是编译器；白天有新原料就增量编当天，22:20 那次定稿 | `brain.py cloud-daily --intraday` → 照提示词编译 → `brain.py cloud-finish --intraday` |

## brain-lake 目录约定

```
feishu/items/<source>/<YYYY-MM>.jsonl   飞书湖 items 表的全部字段，按 id upsert
feishu/state.json                       飞书各来源的同步状态
feishu/md/                              飞书文档的 Markdown（编译时可 Grep）
claude/sessions/<YYYY-MM>/<sid>.md      过滤后的 Claude 会话（人读）
claude/sessions/<YYYY-MM>/<sid>.json    同一会话的结构化数据，用来重建会话湖
claude/cards/<日期>-<sid8>.md           还没编译的会话卡
voice/days/<日期>.json                  随身录音的每日卡（本机过滤后的，编译后不删）
exports/claude-ai/                      claude.ai 导出包（zip 或解压目录）
config/aliases.yml                      客户真名 → 代号
state/second-brain.json                 编译状态：编过哪些日期、上次结果、owner、since
state/probes/<日期>.json                定稿时的探针自测结果
```

云端运行时，`--lake <brain-lake>` 让脚本从这里重建临时的飞书湖 `kb.sqlite`（表结构同 feishu-kb）和会话湖 `lake.sqlite`，缓存在 `~/.second-brain/lake-cache/`，内容没变就复用；运行状态读写 `state/second-brain.json`；代号对照读 `config/aliases.yml`。没有 `--lake`（也没设环境变量 `BRAIN_LAKE`）时，一切照本机路径。

## 云端每日编译

云端定时任务（北京时间 09:20–22:20 每小时一次）里依次运行：

1. `python <skill-hub>/skills/second-brain/scripts/brain.py cloud-daily --lake <brain-lake> --brain <知识仓库> --owner <名字> --intraday --sync`（Bash 超时设 10 分钟）
   - `--sync`：先推一次 brain-lake 的 `triggers/feishu-sync.txt`，触发 feishu-sync workflow，等它同步完（最多 `--sync-wait` 秒，默认 300；10 分钟内同步过就跳过）再往下走。GitHub 的定时触发在 brain-lake 上不生效，飞书同步靠这一步驱动。
   - 先把两个检出快进到远端最新；选日期：先补前两天漏编的；当天在 21:45 以后必编（定稿），之前只在上次编译后有新原料时编（brain-lake 的 `feishu/items`、`claude/`、`exports/`、`config/`，或知识仓库 `inbox/` 有新提交，靠 `state/second-brain.json` 里记下的两个 HEAD 判断）。不加 `--intraday` 时仍是老规则：21:45 以后编今天，之前编昨天。没有要编的就只打印一句"不需要做任何事"。
   - 定模式：白天是**增量**（只处理上次编译之后的新原料，没有值得写的就一个文件都不改），21:45 以后、补编往日是**定稿**（再收拢日回顾、复核今天写的结论、做探针自测）。`--mode incremental|final` 可以强制。
   - 生成编译输入 `~/.second-brain/runs/<日期>/digest.md`：同一天编过的，只展开上次编译之后新进湖的飞书消息和有更新的会话（按 `state/second-brain.json` 记下的 brain-lake HEAD 做 git diff），更早的只列条数。打印填好变量的编译提示词（`references/compile-prompt.md` 按 cloud/local、incremental/final 取段落）。
2. 会话照提示词写日回顾 `journal/YYYY/MM/<日期>.md`、只把影响后续行动的变化写进 `now.md` 和项目卡、登记 `evidence/refs.jsonl`、在 `log/<YYYY-MM>.md` 追加本轮日志；用 Granola 连接器查当天的会；不自己运行 git。定稿时先 `brain.py probe-sample` 按规则从当天原料抽题，子 Agent 只读知识仓库作答，判对 / 漏 / 错 / 不必收，漏和错当场补，再 `brain.py probe-record --file <结果>` 记下。
3. `brain.py validate --lake … --brain …` 直到通过，然后 `brain.py cloud-finish --lake … --brain … --date <日期>`：
   - 再校验一次，不通过不提交、不推（改好再跑）；
   - 删掉知识仓库 `inbox/` 里已并入的卡，一天一个 commit，远端有新提交先 rebase，推到 `main`（不管检出的是哪个分支；配置 `brain_branch` 可改）；
   - 知识仓库推上去以后，删掉 brain-lake 里已并入、且之后没被本机改过的会话卡，写 `state/second-brain.json`（和探针结果 `state/probes/<日期>.json`），推回 brain-lake。定稿没记探针时输出里 `probe` 会提示。
   - 输出里有 `next` 时还有漏编的日期，照着再编一天。白天模式要给 `cloud-finish` 也加 `--intraday`。
4. 查原文：`brain.py kb --lake … search "词" --since D` / `kb --lake … get <id> --context 5`（飞书），`sessions.py --lake … get <sid> --whole`（Claude 会话），也可以直接 Grep brain-lake。

前提：云端环境有 Python 3.10+ 和 git，能推送知识仓库和 brain-lake 的 `main`（Claude 云端默认只允许推 `claude/` 前缀分支时，要给这两个仓库打开不限分支推送）；挂上 Granola 连接器。`--owner` 也可以用环境变量 `SECOND_BRAIN_OWNER`，或写在 `state/second-brain.json` 的 `owner`。

## 本机安装（Agent 代跑，用户只需确认）

1. 克隆 brain-lake 到本机（例如 `~/brain-lake`），然后 `python $S/brain.py init --brain <知识仓库> --lake <brain-lake 克隆>`：写 `~/.second-brain/config.json`（`brain_lake` 也可以用环境变量 `BRAIN_LAKE`，但那样本机的 `prepare` / `validate` 也会切到 brain-lake 模式）。
2. `python $S/sessions.py harvest`：第一次全量收割进本机原始湖 `~/agent-sessions/`。
3. `python $S/sessions.py push-backfill`：一次性把原始湖里的全部会话按 brain-lake 目录推上去；远端还没有 `state/second-brain.json` 时，用本机 `~/.second-brain/status.json` 的编译记录、`cards_since`、`owner` 初始化（云端就不会把本机编过的日子重编）。只想写到目录、自己提交时用 `--out <目录>`。
4. `python $S/brain.py install-hook`：在 `~/.claude/settings.json` 注册 SessionEnd（`session_card.py hook`）和 SessionStart（`session_card.py session-start`），会先备份 settings.json；`--remove` 卸载。两个入口都在 15 秒内返回，重活在后台进程里做。

## 会话卡

- 格式见知识仓库 `.brain/schema.md`「会话卡」：frontmatter（id、type: session-card、visibility、as_of、agent、session、time、project、turns）+ 7 项（意图、决策、产出、外部动作、输入材料、未完成、纠错）。
- 位置：配置了 brain-lake 克隆时写进 `~/.second-brain/outbox/claude/cards/<日期>-<会话前 8 位>.md`，推到 brain-lake 后从队列删除；没配置时照旧写进知识仓库 `inbox/agents/`。
- 触发：SessionEnd hook 后台写卡并推送；SessionStart 的后台部分给闲置超过 `card_idle_hours` 的会话补卡（桌面端会话不一定触发 SessionEnd）。手动：`python $S/session_card.py card --session <id> [--push]`。
- 规则抽取：产出、外部动作、输入材料按规则从转录抽；决策、纠错只列【候选·待核】。hook 默认不调用 `claude -p`；配置 `card_llm: always` 才在 hook 里补写，`auto`（默认）只在手动 `card` / `sweep` 时、claude CLI 已登录才补写，`off` 一律不补。
- 写入前脱敏：删密钥、手机号、证件号，真名换代号。定时任务和编译自己起的会话不写卡。同一会话的卡未被编译前原地更新（推了的卡以 brain-lake 远端为准）；编译删掉以后从下一轮开新卡。

## 推到 brain-lake

- 每个会话导出两份：`claude/sessions/<开始月份>/<sid>.md`（版式同本机原始湖的 Markdown）和 `.json`（sessions 行 + 各轮 items，云端据此重建会话湖）。和远端一样的不推。编译自己起的会话不导出。
- 推送方式：在 `origin/main` 的树上叠加队列里的文件生成一个提交直接推送，不动克隆的工作区和暂存区；被拒（别人先推了）就重拉再叠，不会卡在冲突里。推完克隆能快进就快进。
- 离线、没配置克隆、被另一个进程占着：文件留在 `~/.second-brain/outbox/`，下一次 hook 或 `session_card.py push` 再推。日志 `~/.second-brain/logs/lake-push.log`。

## 随身录音

录音 App「饭耳」（全天录音的手表 App）把每天的转写写进 iCloud 云盘的 `记录/年/月/日/`，Windows 上装 iCloud 后同步到本机，`voice.py` 从那里读。App 自己的 `记录/README.md` 写了格式。

- 先看目录：`python $S/voice.py scan [--dir <记录文件夹>]`，只数每天有几场对话、多少字，不发给模型。`--dir` 默认是 iCloud 云盘里饭耳的「记录」。
- 安装：`python $S/voice.py install [--dir <记录文件夹>] [--since 日期] [--interval 60]`，注册计划任务 `SecondBrainVoice`。`--since` 默认今天，往前补要用户点头（会花额度）。先 `run --dry-run` 看一次整理结果再装。
- 只打开「M月D日 饭耳记录.json」里的对话。音频、健康、足迹、微信消息文件一律不打开。
- 数据边界：完整转写不出 iCloud 文件夹，不另存副本；转写文字会发给 Anthropic 做过滤；推上去的只有「安排、承诺、决定、工作」短句，已去密钥、换代号。
- 一场对话结束 10 分钟后才处理；同一天的小对话拼在一起问一次模型；某一份失败不影响别的，下次再试；连续 3 次失败弹通知。App 里删掉或重新切分的对话，卡里跟着去掉。App 升级了格式（`schema_version` 变了）会在结果的 `unreadable` 里报出来。
- 编译怎么用：编译输入「录音」一节列出条目；收尾时脚本生成知识仓库的 `me/today.md`。
- 排错：`voice.py status`，日志 `~/.second-brain/logs/voice.log`（没有转写内容）。

### 录音编号、认领与脱敏（0.8.13）

- 同一分钟同一人连续说的话合行。每条用原文 6 到 16 字片段和时刻在本机定位，片段不进每日卡或归档。`~` 表示仅供理解的上下文。改字或插入时带前后各两句，受影响的承诺先撤销原归属再判断。单改说话人或纯拆并复用结果。承担人称呼去除空格和推测标记后与主句说话人比对。原始 who、actor 仅在本机保存。新编号为 `v2-` 加 24 个 a 至 p 的字母，旧编号继续可查。推测称呼保留「（推测）」以便认领，不能确认归属。退卡归档在 `voice/archive/<日期>.json`。
- 到期日为空时，按录音日换算今天、明天、后天和当天时段，保留原说法。旧卡只在读取时换算。`cloud-finish` 在护栏范围内为纯录音依据、所有引用都有相同日期的台账行补空到期日，数量见 `voice.due_filled`。设置 `voice_fill_due: false` 可独立关闭补写。待认领按引用去重，只有台账线索时附脱敏事项。
- 到期提醒核对安排、承诺的归属。提醒、承诺人和收件人纠正、到期日补写共用录音证据。原条目退卡后，默认按原编号在归档或历史中的退卡记录核对。退卡归属为空、带推测或不明时不提醒，缺证不改台账。只靠录音且归属核不清时看 `me/today.md` 的「待认领的承诺」。首次编译将起始日写入 `voice_guard_since`。只有编号日期或 `updated` 不早于起始日的行才会自动重核。状态读写失败时只核本轮新增或改动行。未标记脱敏的历史条目保留定位、类别、时刻和到期日，归属只显示本人或不明，摘要遮挡。遮挡时以 `summary_masked` 标记，保留引用定位，跳过该行日期、金额和数字的硬锚点核验。现卡及有脱敏原文的归档照常核验。
- 本机配置 `voice_names` 可选 `rules`（仅条目正文和接收人的客户语境）、`model`（默认，使用每条的 `names`）、`both`（并集）。仅显式选择 `rules` 或 `both` 时启用语境规则。含「（待登记代号）」的字段不再用于发现机构。逐字段匹配全称和简称，去掉地名、两端的身份词和行业词、公司后缀后，从两头找最长简称。纯泛称不登记。紧邻的同一机构只保留一次，同行业不同机构分别保留。命中简称时连同全称登记，替换时忽略大小写。原转写不参与名单提取。已识别的名单跨轮复用。两字简称默认遮挡，仅对少量普通词后缀例外。模型在本条点名的机构仍遮挡。规则排除客户筛选、统计等业务用语。横测要分别设置独立的 `SECOND_BRAIN_HOME`，避免沿用上一组名单和缓存。
- `python $S/voice.py names` 仅在本机列出待登记和已排除的名称。按原方式登记代号，误拦用 `python $S/voice.py names --not-customer 星芦`，下次运行重算。默认目录 `~/.second-brain/voice/` 的 `unregistered.json` 和 `state.json` 含敏感名单或短句，不得共享。每条本机缓存保存命中名称和行业，状态也备份排除记录。名单丢失或为空时自动恢复后再生成每日卡和归档，不重跑已缓存的录音。若提示名单损坏，本轮不推送，修复文件后重试。
- `python $S/voice.py simulate --dir <记录目录>` 按对话结束小时逐批到达，用空结果离线统计每天基线调用、新调用、等待量及两边完整提示字数（baseline_chars、prompt_chars）。回填仅在本机运行 `python $S/voice.py archive-backfill --lake <完整克隆> --out <归档目录>`，不改 Git 历史。

- 自动写入今日页、台账和引用表前，按编译校验规则逐行检查。命中时遮挡正文并保留引用，台账跳过写入，转待认领。收尾时固定页头或遮挡后的引用仍命中规则则保留原页。拦截次数见 `voice.output_blocked`。模型写入的内容仍须通过校验。

### 录音兼容开关

在运行对应脚本的环境中编辑 `SECOND_BRAIN_HOME/config.json`，默认目录为 `~/.second-brain`。下表标明默认关闭的三项需要显式设为 `true` 才启用，其他项默认开启，包括 `voice_restore_owner`。已有配置优先，升级前若已保存 `true`，要采用新默认值请删除对应键或改为 `false`。关闭不会撤销已写入的内容。

默认保留混版条目，可能看到两份摘要。正常补收从编译日开始，次日才认成本人的旧卡可能漏收。当天换号和改述仍可能重复补收，请核对原引用和新引用。

| 配置项 | 开启时的行为 |
| --- | --- |
| `voice_output_names` | 今日页、录音写账和引用登记按当前代号表及本端待登记名单替换。 |
| `voice_match_replacement` | 默认关闭，按原编号核对归属，因为开启后即使限制同日同类、相差两分钟以内且文字相似，仍可能把不同事项连在一起，漏掉本人的新承诺。 |
| `voice_restore_owner` | 纯录音自动行仅在原编号都仍在现卡且明确归本人时恢复主人和收件人。`voice_auto` 只记录上次自动写入的 owner、to，任一被改就停止纠正，改日期不影响。 |
| `voice_current_speaker` | App 改人后，actor 为说话人的缓存不受原称呼否决。 |
| `voice_numbered_unknown` | 编号说话人不能成为已核实的承担人，收件人编号写不明。 |
| `voice_rescan` | 默认关闭，正常只补编译日及以后的卡，因为开启后从护栏起始日回扫可能把人工指定给他人的旧事项换号后再补给本人。 |
| `voice_merge_legacy` | 默认关闭，保留旧号和新号，因为开启后同刻同类同摘要的两件事可能误合并，导致不同收件人的提醒丢失。 |
| `voice_local_colleague` | 同事称谓只排除紧挨着的那处，其他同名机构仍替换。 |
| `voice_shallow_history` | 浅克隆使用本地已有的历史，不拉取远端。 |
| `voice_resegment` | 同一场原文未改而切句变化时在本机重新定位，只有片段唯一落在一句内才复用归属，否则保留事项，承担人记不明。 |
| `voice_hold_legacy` | 旧版未核过机构的本人承诺暂不补收，未登记到台账的列入待认领。旧卡不论谁说的，迁移、待认领和今昨录音都保护正文里的未核收件人。 |
| `voice_legacy_anchor` | 旧缓存按同分钟文字重合度选择主句，明确归他人时才撤销本人归属。 |

人工指定归属可在台账行标记 `owner_manual: true`。没有自动写入指纹的他人行不自动改回主人。关闭旧卡保护或输出替换前，请先核对本端代号表和旧卡内容。待登记名单只在本机保存，云端无法取得另一台设备的本地名单。

## 台账与过期

- `me/commitments.jsonl`（承诺）和 `state.jsonl`（现状）由编译 Agent 写，格式见编译提示词；到期、逾期、过期全部由 `ledger.py` 按日期算。
- `python $S/brain.py stale --brain <知识仓库> [--on 日期]`：列出还当现状写、日期却已经过去的地方。行末写「（复核 MM-DD：……）」的 7 天内不再列。
- now.md 里 `auto:due` 标记之间、`me/today.md` 整个文件由 `cloud-finish` 重算，不要手改。

## 本机只读镜像（给人用 Obsidian 看）

让 Dean 自己也成为一个消费者：在本机放一份知识仓库的只读镜像，用 Obsidian（或任何 Markdown 编辑器）当库打开，随时看到最新的编译结果。

- 安装（Windows 要在 Claude 桌面版容器外运行，例如 PowerShell 工具或普通终端，否则 Obsidian 库列表和计划任务写进的是容器私有的那份）：
  `python $S/mirror.py install --dir <镜像目录> [--name 第二大脑] [--interval 10]`。远端默认取配置里 `brain_repo` 的 origin。它会：
  - 单独克隆一份，不和 Agent 的工作副本混用；`.obsidian/`、`.trash/` 和根目录的「镜像状态.md」写进本地 `.git/info/exclude`；
  - 写 `.obsidian/app.json`，新笔记默认放进 `inbox/manual/`；Obsidian 没开着时把这个目录登记进 Obsidian 的库列表（开着就提示在 Obsidian 里「打开文件夹作为仓库」）；
  - 注册计划任务 `SecondBrainMirror`（登录时和每 N 分钟，用 pythonw 跑 `mirror.py sync`，不弹窗）；非 Windows 打印一行 crontab。
- 同步（`mirror.py sync`）：fetch → 记下 `inbox/manual/` 里新建或改过的笔记 → 其他改过的已跟踪文件备份到 `~/.second-brain/mirror-overwritten/` → `reset --hard origin/main` → 笔记写回，停笔 5 分钟以上的提交并推送（推送失败就撤掉本地提交、保留文件，下次再推），下一轮编译把它并进正文。网络失败时改走安装时记下的代理再试一次。
- 状态：镜像根目录的「镜像状态.md」（Obsidian 里直接能看）、`mirror.py status`、日志 `~/.second-brain/mirror.log`；连续失败约 1 小时、6 小时各弹一次 Windows 通知。
- 只要纯只读（例如再镜像一份 brain-lake 查原文）：`install --name 原始湖 --remote <URL> --no-inbox`。卸载：`mirror.py uninstall --name <名字> [--delete]`。
- 镜像只在本机，不要开 Obsidian Sync / Publish：知识仓库是私有的。

## 原始湖 agent-sessions（本机）

- 位置 `~/agent-sessions/`（配置 `lake_home`）。`lake.sqlite` 的 `items` 表字段与 feishu-kb 一致；`sessions` 表一个会话一行；`sessions/<YYYY-MM>/` 下是可 Grep 的 Markdown。
- source：`claude-code`、`cowork`、`claude-chat`、`claude-project`。一轮一条，id `claude:<session_id>#<轮次>`。
- 只保留：用户消息、每轮最终回复、写操作、链接、收尾小结。只读工具的输出不收；疑似密钥入库前遮掉；永不读取 `.credentials.json`、`session-env`、`shell-snapshots`；子代理转录不收。
- 查询：`python $S/sessions.py search "关键词" --text [--since 日期]`；`get <id> [--whole]`；`list --date YYYY-MM-DD`；`status`。加全局参数 `--lake <brain-lake>` 改查 brain-lake 重建出来的会话湖。

## Claude Chat / Projects 导出包

claude.ai「设置 → 隐私 → 导出数据」下载的 zip：放进 brain-lake 的 `exports/claude-ai/`，云端编译时自动并入会话湖；或在本机 `python $S/sessions.py import-export <zip>` / 丢进 `~/.second-brain/claude-exports/`（SessionStart 后台解析），解析出的会话随后推到 brain-lake。同一会话 `updated_at` 没变就跳过。

## 校验（validate）

frontmatter（id 全库唯一、type、visibility、as_of；会话卡另查 agent/session/time/project）、`ev:` 格式和登记、新登记的引用能在飞书湖 / 会话湖里解析（云端核验不了的 `ev:local/`、`ev:granola/` 只报警告）、密钥与手机号证件号（含 `.brain/redact.yml` 的 deny_patterns）、客户和人员真名、private 标记成对。报告不重复命中的敏感内容。

0.5.0 起的护栏（`scripts/guards.py`，只查这一轮新增或改动的行，`--all` 查全部，旧内容不拦提交）：

- **日志**：改了正文（inbox、log、`.brain/`、入口契约以外的文件）就要在 `log/<YYYY-MM>.md` 追加一条 `## [YYYY-MM-DD HH:MM] 增量 | …`；删文件要有「删除：路径（理由）」。
- **改动幅度闸**：一轮删改某个文件超过三成的行（至少 8 行），要在日志里写「大改：路径（理由）」。防止整篇重写把内容越写越短。
- **标记白名单**：【事实】【陈述·谁】【判断】【建议·Agent】【未知】【未知·冲突】；【判断·Agent】【陈述】（没写谁）【推断】之类不通过。
- **进展分级**：「已验证到哪一级」表格第一列只能是 已产出 / 测试环境验证 / 客户在用 / 已验收 / 客户反馈（不计级）。
- **体积**：now.md 正文超过 5000 字不通过（3500 起警告）；日回顾超过 12000 字警告。
- **台账**：承诺不能删行、关掉要写依据；同一个状态键只有一条现行值，旧值不能改写。
- **不抬高可信度**：没有新依据，不能把【陈述】【建议】【未知】改成【事实】；依据只有录音的不能标【事实】。
- **引用不凭空消失**：项目卡删掉的引用要能在同项目其他文件里找到，或在日志写「更正：路径 ……」。
- **硬锚点**：带【事实】【陈述】的行，日期、金额、百分比要能在它引用的原文里找到（飞书消息看同一天前后 5 条；原文里的"下周一""明天"按原文日期换算，中文数字、百分之、万统一后比对）；版本号和其他数字对不上给警告；引用里有离线核验不了的来源整行不查。

## 手动编译（桌面端会话）

`brain.py cloud-daily --lake <brain-lake 克隆> --brain <知识仓库> --date D [--mode incremental|final]` 照打印的提示词做 → `brain.py cloud-finish --lake … --brain … --date D`。只想看提示词：`brain.py prepare --date D --lake … --brain …` → `brain.py prompt --date D --lake … --brain …`。不加 `--lake` 就读本机的飞书湖和原始湖，收尾改用 `brain.py validate` + `brain.py commit --date D`。

## 排错

- `python $S/brain.py status --lake <brain-lake>`：云端上次运行（`last_cloud`）每一步的结果、编过哪些日期。云端运行的完整输出在定时任务的运行记录里。
- 本机：hook 日志 `~/.second-brain/logs/cards.log`（`worker-end` / `worker-start` 行）、推送日志 `lake-push.log`、队列 `~/.second-brain/outbox/`；收割日志 `~/agent-sessions/logs/harvest.log`。
- 卡没出现在 brain-lake：看 `cards.log`；会话只有定时任务消息、或没有新的用户消息时不写卡是正常的；队列里有文件说明还没推出去，`python $S/session_card.py push` 手动推一次看报错。
- 云端说"最近几天都已编译过"但其实没编：看 `state/second-brain.json` 的 `compiled`（只有北京时间 21:45 以后编的才算编完）；补编用 `--date`。

## 发布给团队（brain-team）

`python $S/publish.py --brain <知识仓库> --out <派生仓库检出> --audience fde [--aliases <brain-lake>/config/aliases.yml] [--source-commit <sha>] [--check]`

- 受众和选文件规则在知识仓库的 `.brain/audiences.yml`：visibility 命中 include 规则（例如 `team`，或 `project:*` 且 tags 含 `fde`）才收；写 `share: false` 的不收；私有文件、日回顾、inbox、证据总表、`.brain/` 一律不收。
- 改写：删 `<!-- private -->` 段落；飞书 / GitLab / GitHub 的 `ev:` 换成可点的链接（取自 `evidence/refs.jsonl`），Granola / Claude 会话 / 本机文件换成"〔内部依据〕"；frontmatter 去掉内部引用和 `reviewed`，加 `published`。
- 生成读者版 `AGENTS.md`、`README.md`、`MANIFEST.json`，给了 `--aliases` 再生成 `entities/代号对照.md`（只含客户）。派生仓库里的 `.git/`、`.github/` 不动。
- 输出里有密钥、手机号、证件号、残留私有标记或对照表里的人名，整次发布取消、不写文件（退出码 1）。内容和现有的一样（不算生成时间）就不写，`changed: false`。
- 审核关卡是派生仓库的 PR：发布内容推到派生仓库的固定分支，那边的 workflow 开 PR，Dean 合并才算发布。知识仓库里的 `publish-team` workflow 在 main 有改动时自动跑这一套。

## 旧流程（已废弃）

本机无人值守编译 `brain.py compile --runner claude` / `brain.py daily` 仍然保留，给没有 brain-lake 的环境用；Windows 计划任务脚本已删除。

## 源码、更新与反馈

- 源码仓库：<https://github.com/D-Tony2020/skill-hub>，目录 `skills/second-brain/`，分支 `main`。改动经 PR 合并，不改已安装的副本。
- 更新：在仓库里 `git pull` 后 `node tools/hub/cli.mjs install second-brain --force`；hook 指向安装后的副本，更新后不用重新注册。云端定时任务每次克隆最新的 skill-hub。
- 反馈：用 skill-feedback，或在仓库提 issue，标题以 `[second-brain]` 开头。
