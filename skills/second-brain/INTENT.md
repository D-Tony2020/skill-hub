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

当用户想让自己的工作第二大脑每天自动更新时，它会把本机 Claude 会话收进原始湖、会话结束时写会话卡、每晚编译当天增量，并产出日回顾、更新后的 now.md 和项目卡、登记好的证据引用，校验后推送到私有仓库。（第二大脑设计方案 v0.3 · P1）

## 给谁用

- 角色：搭了第二大脑仓库的 FDE 成员；P1 只有作者本人。（生产者确认）
- 使用频率：每天自动运行一次；手动补跑、查会话按需。（设计方案"怎么运行"）

## 触发说法

1. "编译一下今天的第二大脑" / "补跑 12-02 的日回顾"
2. "给这个会话写张会话卡"
3. "解析一下我刚导出的 Claude 数据包"
4. "我在 Claude 里聊过 X 吗" / "第二大脑每日任务怎么没跑"

## 不做什么

1. "群里谁说过 X" → 交给 feishu-kb
2. "把第二大脑发布给同事" → 交给 brain-publish（P2）
3. "读同事的第二大脑" → 交给 brain-read（P2）

## 成功标准

1. 收割器能增量跑：第二次运行只处理变化的转录文件。
2. 结束一个 Claude Code 会话后，仓库 `inbox/agents/` 出现会话卡，且不含真名和密钥。
3. 每晚自动产出当天日回顾并推送；校验不通过时不提交并通知。（P1 验收：连续 5 个工作日）

## 输入与输出

- 输入：`~/.claude/projects/**/*.jsonl`、claude.ai 导出 zip、飞书湖 `~/feishu-kb`、Granola（桌面端会话里）。
- 输出：本机原始湖 `~/agent-sessions`；知识仓库的 `inbox/agents/`、`journal/`、`now.md`、`projects/`、`evidence/refs.jsonl`。

## 环境前提

- Windows + Claude 桌面版、Python 3.10+、git；无人值守 LLM 编译需要 claude CLI 登录。

## 与已有 Skill 的关系

- Hub 查重：没有同类 Skill。
- 仓库查重：与 fde-feishu-skills/feishu-kb 互补（条目格式一致，飞书湖由它维护）。

## 未决问题

- 是否以及何时给团队用（scope 从 personal 改 team），等 P2 发布器和 brain-team 定下来再对齐。
