# skill-qa 报告：skill-qa 0.3.0

**结论：需修改**（SkillHub 分级：adapt）。修掉下面“未通过”的阻断项后重跑 skill-qa；不要导入。

- 日期：2026-11-30；skill-qa 0.3.0；评审：agent
- 内容哈希：`c5912f37819f1279924ebc71ae74ea2bb334472412d85d71c45f18b0120743d5`（改动任何文件后报告即失效，需重跑）
- 阈值为规范建议值（评测 80%、触发 90%、误触发 10%、评分 8/10），待负责人确认

## 门禁

| # | 检查项 | 级别 | 结果 | 说明 |
| --- | --- | --- | --- | --- |
| G0 | 意图已对齐（INTENT.md 结论 aligned，分发范围是 team 或 org） | 阻断 | 通过 | scope=team，bound_to=skill-hub（平台绑定的基建 Skill），2026-11-30 |
| G1 | 结构与 frontmatter 合规（agentskills 规范 + Claude 限制） | 阻断 | 通过 |  |
| G2 | SKILL.md 提到的文件都在，或属于已声明的依赖 Skill | 阻断 | 通过 |  |
| G3 | 不写死自己的安装路径 | 阻断 | 通过 |  |
| G4 | 依赖（Skill、命令、环境变量）全部写进 requires | 阻断 | 通过 | 已声明：{"commands":["node"]}；脚本里用到但未声明的命令候选：npm, pip, skillhub；npm、pip、skillhub 只出现在给用户的说明文字里（装扫描器、仓库流程、Hub 更新），qa.mjs 运行时只调用 git 和可选的 skill-scanner；git 缺失时 G15 回退到其他身份来源 |
| G5 | （可选）evals 至少 3 条任务用例 + 3 条不该触发用例 | 提示 | 通过 | 任务用例 5 条（要求 ≥ 3），不该触发用例 6 条（要求 ≥ 3），该触发用例 6 条 |
| G6 | （可选）任务评测通过率 ≥ 80%，且不低于不装 Skill 的基线 | 提示 | 可选未跑 | 默认不跑；需要时用 skill-creator 跑并写进 review.json |
| G7 | （可选）触发评测：该触发的 ≥ 90%，误触发 ≤ 10% | 提示 | 可选未跑 | 默认不跑；需要时用 skill-creator 跑并写进 review.json |
| G8 | 评分表总分 ≥ 8/10，且“安全”不为 0 | 阻断 | 通过 | 10/10（触发 2，可执行 2，确定性 2，安全 2，可移植 2） |
| G9 | 打包副本自包含（SKILL.md 引用的文件都在打包里） | 阻断 | 通过 | 打包 9 个文件，引用完整 |
| G10 | 本版本的 CHANGELOG 条目写了实际内容 | 阻断 | 通过 |  |
| G11 | 不含密钥、内网地址、客户名 | 阻断 | 通过 | 未配置客户名脱敏词（~/.skill-qa/redact.txt） |
| G12 | 脚本有单元测试 | 警告 | 通过 | 1 个脚本，1 个测试文件 |
| G13 | SKILL.md 不超过 500 行 | 警告 | 通过 | 71 行 |
| G14 | 没有未知 frontmatter 字段和无扩展名文件 | 警告 | 通过 |  |
| G15 | 没有个人化耦合（作者姓名、个人路径、个人分支前缀、邮箱） | 阻断 | 通过 | 按 1 个作者身份词检查 |
| G16 | 状态位写进 config.schema.json（固定/预设/实例/角色四层 + 首次引导） | 阻断 | 通过 | 6 个状态位，1 个需要问用户 |
| S1 | 没有“下载即执行”、高危删除等危险操作 | 阻断 | 通过 | 提权操作 2 处（scripts/qa.mjs:275、scripts/qa.mjs:278），评分“安全”项需说明理由；SkillHub 扫描可能判为 CRITICAL，必要的写进 qa-exceptions.json |
| S2 | 包体积与目录限制（单文件 ≤ 10 MB，总计 ≤ 100 MB，无顶层 bin/） | 阻断 | 通过 | 9 个文件，90 KB |
| S4 | 安全扫描器（与 SkillHub 同款）的每条告警都已处置：修复，或登记为例外 | 阻断 | 未通过 | cisco skill-scanner (default policy)：NOT SAFE, max CRITICAL 共 7 条，MEDIUM 及以上 3 条；未处置：CRITICAL COMMAND_INJECTION_JS_CHILD_PROCESS scripts/qa.mjs:18（标为 exception，但没有登记在 qa-exceptions.json）；CRITICAL COMMAND_INJECTION_JS_CHILD_PROCESS scripts/qa.mjs:312（标为 exception，但没有登记在 qa-exceptions.json）；CRITICAL COMMAND_INJECTION_JS_CHILD_PROCESS scripts/qa.mjs:798（标为 exception，但没有登记在 qa-exceptions.json） |
| R1 | SKILL.md 写明源码仓库，以及更新和反馈问题的方式 | 阻断 | 通过 |  |
| S3 | 写明 license（SkillHub 扫描会提示） | 提示 | 通过 |  |

## 评分表

| 项 | 分数（0–2） | 依据 |
| --- | --- | --- |
| 触发 | 2 | description 列出 5 种真实说法（检查这个 skill 能不能上 Hub、上传前审一下、做质检/验收、可以分发吗、导入前先过一遍规范），并写明不用于从零写（skill-creator）和导入发布（skill-hub-ops）；触发用例 6 条、不该触发 6 条 |
| 可执行 | 2 | 「流程」0–8 步有顺序，每步给出命令（QA check/scan/review-template/report）和停止条件；修法集中在 references/fixes.md；SKILL.md 71 行 |
| 确定性 | 2 | 门禁判定、结论、内容哈希全部在 scripts/qa.mjs 里计算，tests/qa.test.mjs 16 条覆盖 G0/G15/G16/S1/例外/结论；Agent 只填评分表和确认项 |
| 安全 | 2 | 铁律 3：密钥、评分表、配置清单不可豁免，例外须负责人确认；流程第 5 步 Agent 不能自批例外；默认只读，改用户文件先问；子进程只以参数数组调用 git config 和 skill-scanner |
| 可移植 | 2 | QA 从 SKILL.md 所在目录算；Node 18+ 无依赖，Windows/macOS/Linux（内容哈希统一 LF）；G0 读取器内置，单独安装也能跑；工作文件放 ~/.skill-qa/work/ |

## 备注

- qa-exceptions.json 第 1 条缺少 gate / reason / approved_by，未生效
- 按负责人 2026-11-26 决定，评测（G6/G7）可选，本次只做静态质检
- S4 的 3 条 CRITICAL 同一规则：spawnSync 以参数数组调用固定命令，已起草例外，等负责人确认后补 approved_by 重跑

<!-- skill-qa {"qa_version":"0.3.0","name":"skill-qa","version":"0.3.0","verdict":"adapt","hash":"c5912f37819f1279924ebc71ae74ea2bb334472412d85d71c45f18b0120743d5","date":"2026-11-30"} -->
