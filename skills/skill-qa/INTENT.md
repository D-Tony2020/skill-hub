---
skill: skill-qa
scope: team
bound_to: skill-hub
verdict: aligned
producer: 负责人
date: 2026-11-30
---

# skill-qa 目标卡

## 一句话目标

当一个已对齐意图的 Skill 准备进 Skill Hub 时，它会在完整源码上做静态质检（结构门禁、可分发化门禁、与 SkillHub 同款的安全扫描、评分表），评测可选，并产出带内容哈希的 QA_REPORT.md 和"可分发 / 需修改 / 暂缓 / 不收录"的结论。（负责人 2026-11-26：入库必须达到可分发级别；2026-11-27：剥离评测，用纯静态分析）

## 给谁用

- 角色：作者（上 Hub 前自检）、负责人和管理员（复核别人的 Skill）
- 使用频率：每个 Skill 每次发版前一次

## 触发说法

1. 检查这个 skill 能不能上 Hub
2. 上传前帮我审一下 arch-diagram
3. 给这个 skill 做质检 / 验收
4. 这个 skill 可以分发吗

## 不做什么

1. "帮我理一下这个 skill 该做什么" → 交给 skill-intent
2. "从零写一个新 skill" → 交给 skill-creator
3. "把它导入仓库、发布到 SkillHub" → 交给 skill-hub-ops
4. "这个 skill 有 bug，反馈给作者" → 交给 skill-feedback

## 成功标准

1. 没有已对齐的 INTENT.md 时不往下质检，退回 skill-intent（G0）
2. 结论由脚本算，Agent 只填评分表和需要判断的确认项；不编评测数字
3. 不自批例外；密钥、评分表、配置清单不可豁免
4. 报告带内容哈希，改了任何文件（hub.yaml 和报告本身除外）报告即失效
5. 单独安装也能跑：Node 18+，无依赖，Windows / macOS / Linux

## 输入与输出

- 输入：Skill 的完整源码目录、可选的安全扫描器、Agent 填的 review.json
- 输出：QA_REPORT.md（写进 Skill 目录）、门禁表、结论

## 环境前提

- Node 18+；推荐装 cisco-ai-skill-scanner；在 skill-hub 仓库流程里使用

## 与已有 Skill 的关系

- Hub 查重：SkillHub 服务端扫描只管安全，本 Skill 管可分发性，上传前先跑
- 仓库查重：无

## 未决问题

- 负责人确认本目标卡；门禁阈值（评分 8/10 等）仍是规范建议值
