# Changelog

## 0.1.0 - 2026-12-03

- 第二大脑 P1 的 Claude 部分：
  - `sessions.py`：Claude Code / Cowork 转录增量收割进本机原始湖 agent-sessions（条目格式与 feishu-kb 一致），claude.ai 导出包解析，search / get / list / status。
  - `session_card.py`：SessionEnd hook 后台写会话卡到知识仓库 `inbox/agents/`，闲置会话兜底补卡；规则抽取 + 可选 `claude -p` 补写；写入前脱敏和真名换代号。
  - `brain.py`：init、install-hook、prepare、compile（`claude -p` 或机械汇总兜底）、validate、commit、daily、status。
  - `scripts/windows/`：计划任务 SecondBrainDaily（北京时间 22:00，在 Claude 容器内运行）。
