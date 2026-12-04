---
skill: second-brain
scope: personal
verdict: needs-clarification
producer: 作者本人
date: 2026-12-03
---

# second-brain 目标卡

<!-- 每一项后面用括号注明依据：（描述第 1 句）（evals 第 2 条）（生产者确认）（推断）。 -->

## 一句话目标

当用户想让自己的工作第二大脑每天自动更新时，它会在会话结束时写会话卡、把卡和过滤后的会话推到私有仓库 brain-lake，由 Claude 云端定时任务白天每小时读 brain-lake 里的当天增量编译，并产出日回顾、更新后的 now.md 和项目卡、登记好的证据引用和编译日志，校验后推送到私有知识仓库。（第二大脑设计方案 v0.3 · P1；2026-12-03 生产者决定整体上云、改为每小时）

## 给谁用

- 角色：搭了第二大脑仓库的 FDE 成员；P1 只有作者本人。（生产者确认）
- 使用频率：云端定时任务北京时间 09:20–22:20 每小时一次，白天有新原料才增量编，22:20 定稿；会话 hook 每次会话结束 / 开始时运行；手动补跑、查会话按需。（生产者确认）

## 触发说法

1. "编译一下今天的第二大脑" / "补跑 12-02 的日回顾"
2. "给这个会话写张会话卡"
3. "解析一下我刚导出的 Claude 数据包"
4. "我在 Claude 里聊过 X 吗" / "第二大脑每日编译怎么没跑"
5. "把我的会话补推到 brain-lake"
6. "我想在 Obsidian 里实时看第二大脑" / "本机镜像怎么没更新"（2026-12-04 生产者提出：消费者多一个"我"）

## 不做什么

1. "群里谁说过 X" → 交给 feishu-kb
2. "把第二大脑发布给同事" → 交给 brain-publish（P2）
3. "读同事的第二大脑" → 交给 brain-read（P2）

## 成功标准

1. 收割器能增量跑：第二次运行只处理变化的转录文件。
2. 结束一个 Claude Code 会话后，brain-lake 的 `claude/cards/` 出现会话卡、`claude/sessions/` 出现过滤后的会话，且不含真名和密钥；离线时排队，下次补推。
3. 云端定时任务每晚产出当天日回顾并推送知识仓库，已并入的会话卡从 brain-lake 删除；校验不通过时不提交。（P1 验收：连续 5 个工作日）
4. 定稿的探针自测里"漏"和"错"占比逐周下降，且当场补上；白天增量编译不整篇重写文件（改动幅度闸不常触发）。（2026-12-04 生产者确认做探针和护栏）

## 输入与输出

- 输入：本机 `~/.claude/projects/**/*.jsonl`、claude.ai 导出 zip；brain-lake 里的飞书增量（GitHub Actions 同步）、会话和会话卡；Granola（云端定时任务挂的连接器）。
- 输出：本机原始湖 `~/agent-sessions`；brain-lake 的 `claude/`、`state/second-brain.json`；知识仓库的 `journal/`、`now.md`、`projects/`、`evidence/refs.jsonl`。

## 环境前提

- 编译：GitHub（私有仓库 brain-lake 和知识仓库）+ Claude 云端定时任务，云端会话本身就是编译器，不需要 claude CLI 登录；能推送两个仓库的 main。
- 本机：Claude Code / 桌面版的会话 hook、Python 3.10+、git、一份 brain-lake 克隆。

## 与已有 Skill 的关系

- Hub 查重：没有同类 Skill。
- 仓库查重：与 fde-feishu-skills/feishu-kb 互补（条目格式一致，飞书湖由它维护）。

## 未决问题

- 是否以及何时给团队用（scope 从 personal 改 team），等 P2 发布器和 brain-team 定下来再对齐。
