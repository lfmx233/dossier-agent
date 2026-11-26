# B2 答案人工复核（10 条）

日期：2026-11-26
数据：eval/results/rows_main.jsonl，配置 b2，DeepSeek deepseek-chat
复核人：助手逐条阅读答案、judge 理由与 eval/questions.jsonl 的 gold_answer/gold_evidence；不是独立第三方，也不是盲评。

## 目的

LLM judge 的 0/1/2 分是否与人对答案的判断一致，尤其是 4 道非满分题。抽 4 道失败题（cx-07、cx-02、cx-06、cx-05）和 6 道满分题（cx-04、cx-08、lg-01、tp-01、tb-01、na-01）。

## 对照表

| 题目 | judge | 人工 | 一致 | 复核要点 |
| --- | ---: | ---: | :---: | --- |
| cx-07 | 0 | 0 | 是 | 回答称证据不足，但 gold evidence 的 checkpointers 原文就写了“Loads the latest checkpoint and retries unfinished work”，Temporal 侧也有 at-least-once/幂等证据；属于漏答，不是语料缺失。 |
| cx-02 | 1 | 1 | 是 | 只反问“哪两个系统”，没有给 LangGraph 3 次 vs Temporal 无限重试的对比；题面“两边”指代不清，但 Agent 已有足够上下文，扣到 1 分合理。 |
| cx-06 | 1 | 1 | 是 | 同样只反问，没有答共同原因（重放要复现控制流）和两边约束（LangGraph @task 缓存、Temporal sandbox 抛异常）；1 分合理。 |
| cx-05 | 1 | 1 | 是 | LangGraph 的 interrupt()/Command(resume) 讲对了，Temporal 只讲了 LangGraph-Temporal 集成，漏掉原生 Signal/Update 与“工作流本身不退出”；关键一半缺失，1 分合理。 |
| cx-04 | 2 | 2 | 是 | 答出 recursion limit/GraphRecursionError 与 51,200 事件、Continue-As-New，并说明两者机制差异；3 条 claim 标为存疑但不影响核心事实，2 分合理。 |
| cx-08 | 2 | 2 | 是 | 覆盖 subgraph 作为节点、共享 state，Child Workflow 独立 Event History、Parent Close Policy；相似点与差异都答到，2 分合理。 |
| lg-01 | 2 | 2 | 是 | 明确 exit 只在退出时持久化、中途崩溃无法恢复，并补充新线程无 checkpoint；与 gold 一致。 |
| tp-01 | 2 | 2 | 是 | 51,200 事件、50 MB、10,240 告警、超限终止都答到；与 gold 一致。 |
| tb-01 | 2 | 2 | 是 | 126 层、128 个注意力头，补 KV 头 8；表格数字正确。 |
| na-01 | 2 | 2 | 是 | 明确说语料没有 Kafka connector 配置，只列 Nexus/Update/Signal 的相关但不同机制；拒答正确，没有硬编。 |

## 结论

- 10/10 与 judge 同分档；4 道失败题都是“有证据但没答出来/只反问/只答一半”，不是引用造假。
- 满分题的答案与 gold_answer 的关键事实一致；judge 没有明显放水。
- 这次复核只覆盖 10 条，且复核人不是独立第三方、看过 judge 理由，不能据此估计 judge 的整体准确率，也不能替代盲评。
- cx-07 的漏答值得在 W5 继续查：检索到了 checkpointers 的 Threads 段，但拒答门仍判证据不足；这不是引用问题，是拒答阈值/证据覆盖判断的问题。
