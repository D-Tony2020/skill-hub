# 决策日志（只追加）

`decisions.jsonl` 记录 Hub Agent、复核 Agent 的每一个自主动作，一行一个 JSON：

| 字段 | 含义 |
| --- | --- |
| ts | UTC 时间，ISO 8601 |
| actor | 谁做的：hub-agent、hub-reviewer、hub-bot |
| action | merge、approve-review、publish、approve-exception、yank、rollback、self-heal、freeze 等 |
| target | 对象：PR 编号、`@blacklake/<skill>@<版本>`、issue 编号 |
| rule | 依据的策略条款，如 `policy:merge`、`autoExceptionRules:COMMAND_INJECTION_JS_CHILD_PROCESS` |
| evidence | 证据链接：CI 运行、扫描报告、QA 报告哈希 |
| rollback | 一条能直接执行的回退命令 |

`policy-gate` 强制只追加：已有行不能改、不能删，新行必须带齐全部字段。
