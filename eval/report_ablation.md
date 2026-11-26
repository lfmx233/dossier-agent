# Dossier Agent 30 题评测报告

- 生成时间：2026-11-26T20:06:06+08:00
- 题目数：30
- 配置：b2, a1, a2, a3
- 数据集 SHA256：9decccf73b47b95338530045ab32b1d4dccc01c3377675e6845984faded23dc4
- 原始结果：eval\results\rows_ablation.jsonl
- 复现命令：dossier eval report --configs b2,a1,a2,a3 --limit 30

## 总表

| 配置 | 题数 | 正确率 | 引用支撑率 | 无答案拒答 | 歧义澄清 | 单题成本 | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| b2 | 30 | 1.73/2（86.7%） | 68.3%（99/145） | 100.0%（5/5） | 100.0%（4/4） | $0.0024 | 9.0s | 17.8s |
| a1 | 30 | 1.77/2（88.3%） | 0.0%（0/148） | 100.0%（5/5） | 100.0%（4/4） | $0.0014 | 5.3s | 7.8s |
| a2 | 30 | 1.80/2（90.0%） | 67.7%（86/127） | 100.0%（5/5） | 100.0%（4/4） | $0.0022 | 8.2s | 15.9s |
| a3 | 30 | 1.57/2（78.3%） | 72.6%（82/113） | 100.0%（5/5） | 100.0%（4/4） | $0.0027 | 11.8s | 19.2s |

## 结论

- A1 相对 B2 正确率差值 +1.7 个百分点。
- A2 相对 B2 正确率差值 +3.3 个百分点。
- A3 相对 B2 正确率差值 -8.3 个百分点。

## 与 B1 / B2 的差值

| 对比 | 正确率差值 | 引用支撑率差值 | 单题成本差值 |
| --- | ---: | ---: | ---: |
| A1 - B2 | +1.7 pp | -68.3 pp | $-0.0010 |
| A2 - B2 | +3.3 pp | -0.6 pp | $-0.0002 |
| A3 - B2 | -8.3 pp | +4.3 pp | $0.0003 |

注：B1 的引用只做字面核验，B2 做字面加语义核验；引用支撑率差值不可直接比较。

## 分类

| 配置 | 类型 | 题数 | 正确率 | 引用支撑率 |
| --- | --- | ---: | ---: | ---: |
| b2 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| b2 | cross_doc | 8 | 1.12/2（56.2%） | 66.2% |
| b2 | no_answer | 5 | 2.00/2（100.0%） | 33.3% |
| b2 | single_doc | 10 | 1.90/2（95.0%） | 77.0% |
| b2 | table | 3 | 2.00/2（100.0%） | 50.0% |
| a1 | ambiguous | 4 | 1.75/2（87.5%） | n/a |
| a1 | cross_doc | 8 | 1.38/2（68.8%） | 0.0% |
| a1 | no_answer | 5 | 2.00/2（100.0%） | 0.0% |
| a1 | single_doc | 10 | 1.90/2（95.0%） | 0.0% |
| a1 | table | 3 | 2.00/2（100.0%） | 0.0% |
| a2 | ambiguous | 4 | 1.75/2（87.5%） | n/a |
| a2 | cross_doc | 8 | 1.38/2（68.8%） | 63.1% |
| a2 | no_answer | 5 | 2.00/2（100.0%） | 33.3% |
| a2 | single_doc | 10 | 2.00/2（100.0%） | 76.0% |
| a2 | table | 3 | 2.00/2（100.0%） | 66.7% |
| a3 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| a3 | cross_doc | 8 | 0.38/2（18.8%） | 96.7% |
| a3 | no_answer | 5 | 2.00/2（100.0%） | 50.0% |
| a3 | single_doc | 10 | 2.00/2（100.0%） | 66.7% |
| a3 | table | 3 | 2.00/2（100.0%） | 53.8% |

## 失败案例（最多 10 条）

### cx-04 / b2 / score=0

- 问题：长时间运行的工作流，LangGraph 和 Temporal 各自用什么机制避免无限增长？
- 判定：回答声称证据不足无法确认，但语料实际包含 LangGraph recursion limit 与 Temporal Event History/Continue-As-New 的关键答案，属于漏答。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 7 篇文档、24 个 chunk。 缺少的证据：LangGraph 检查点（checkpoint）与状态在长时间运行下如何管理、如何避免无限增长，证据中未涉及。；LangGraph 是否存在类似 Continue-As-New 的状态/检查点重置或截断机制，证据不足。；两者在避免无限增长上的完整机制差异无法确认，因为 LangGraph 侧仅有 recursion_limit 相关证据。；LangGraph 的检查点与状态保存在长…
- trace：dossier show run-20261125-172739-e17411

### cx-08 / b2 / score=0

- 问题：LangGraph 的 subgraph 和 Temporal 的 Child Workflow 在职责上有什么相似和不同？
- 判定：仅罗列检索片段，未回答相似与不同的对比问题。
- 回答：以下为检索到的原文片段，未做归纳： [1] This guide explains the mechanics of using subgraphs. — Subgraphs（src/oss/langgraph/use-subgraphs.mdx） [2] pip install -U langgraph — Subgraphs > Setup（src/oss/langgraph/use-subgraphs.mdx） [3] When adding subgraphs, yo…
- trace：dossier show run-20261125-172839-001ad0

### cx-02 / b2 / score=1

- 问题：两边对一个节点或 Activity 失败后的默认重试次数差多少？
- 判定：回答仅要求澄清而未给出任何重试次数对比，未回答问题。
- 回答：你说的“两边”具体指哪两个系统？是指 LangGraph（Python SDK 还是 JS SDK？）与 Temporal Python 的对比，还是 LangGraph Python 与 LangGraph JS 两个 SDK 的对比？
- trace：dossier show run-20261125-172726-32c1ef

### cx-05 / b2 / score=1

- 问题：需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？
- 判定：LangGraph部分正确，但Temporal侧只讲了集成插件而非原生Signal/Update机制，未说明工作流本身不退出及Signal异步与Update同步的差别。
- 回答：LangGraph 侧：在节点中调用 `interrupt()` 即可暂停图执行，LangGraph 会用持久化层保存图状态并无限期等待；恢复时用同一个 thread ID 再次调用 `invoke`/`stream`，并传入 `Command(resume=...)`，该值会成为 `interrupt()` 的返回值。Temporal 侧：证据只覆盖了 LangGraph 插件与 Deep Agents 插件在 Temporal 工作流中的做法——节点调用 `interru…
- trace：dossier show run-20261125-172758-3bbc86

### cx-06 / b2 / score=1

- 问题：为什么重放要求代码是确定性的？两边各怎么约束？
- 判定：回答只要求澄清而未给出任何实质内容，未回答重放确定性的原因及两边约束。
- 回答：你说的“两边”指哪两个系统？在语料中可能指 Temporal 与 LangGraph（Python SDK 还是 JS SDK？），也可能指 LangGraph 的 Python SDK 与 JS SDK 在重放确定性上的不同约束，请明确。
- trace：dossier show run-20261125-172816-834ace

### tp-01 / b2 / score=1

- 问题：Temporal 的 Event History 事件数上限是多少，超过会怎样？
- 判定：答对了51,200事件上限、终止和10,240告警，但漏掉50 MB/10 MB阈值，且混入未经证实的Updates/Signals上限说法。
- 回答：Temporal 对每个 Workflow Execution 的 Event History 设有事件数量上限：当 Event History 超过 51,200 个 Events 时，该 Workflow Execution 会被终止。此外，Event History 中若包含超过 2000 个 Updates 或超过 10000 个 Signals，也会触发终止。在达到上限之前，Temporal Service 会在记录到 10,240 个 Events 后发出警告，并…
- trace：dossier show run-20261125-172614-77d1b4

### cx-01 / a3 / score=0

- 问题：LangGraph 的 checkpointer 和 Temporal 的 Event History 分别把运行进度记成什么？
- 判定：预测声称证据不足无法确认，但语料实际包含可回答的快照与事件日志对比，属于漏答。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 8 篇文档、24 个 chunk。 缺少的证据：证据未具体列出 Temporal Event History 由哪些具体事件类型组成（如 WorkflowExecutionStarted 等），也未说明其持久化机制细节。；证据未直接对比两者在记录粒度上的差异（如快照 vs 事件日志），仅能分别描述各自特性。；两者在记录运行进度的粒度和用途上有何不同？；LangGraph 的 checkpointer 把运行进度保存成什么数据结构？…
- trace：dossier show run-20261125-174113-c88d59

### cx-04 / a3 / score=0

- 问题：长时间运行的工作流，LangGraph 和 Temporal 各自用什么机制避免无限增长？
- 判定：回答声称证据不足并拒绝作答，但语料实际包含 LangGraph recursion limit 与 Temporal Event History/Continue-As-New 的关键答案。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 6 篇文档、24 个 chunk。 缺少的证据：LangGraph 如何持久化工作流状态（checkpoint 的存储与恢复机制）在证据中未说明。；LangGraph checkpoint 如何避免状态无限增长、以及 checkpoint 的清理/保留策略在证据中未说明。；LangGraph 与 Temporal 在避免无限增长上的完整机制对比缺乏 LangGraph 侧证据，无法给出完整结论。；LangGraph 如何持久化工作…
- trace：dossier show run-20261125-174159-2206be

### cx-06 / a3 / score=0

- 问题：为什么重放要求代码是确定性的？两边各怎么约束？
- 判定：回答声称证据不足无法确认，但语料实际包含LangGraph @task缓存与Temporal sandbox抛异常的关键事实，属于漏答。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 6 篇文档、23 个 chunk。 缺少的证据：证据中没有 LangGraph 如何约束节点、状态更新和副作用确定性的内容，无法回答子问题 1。；证据中没有 LangGraph 与 Temporal 在确定性约束上做法的对比内容，无法回答子问题 3。；LangGraph 如何约束代码的确定性（例如节点、状态更新、副作用）？；Temporal Python 如何约束工作流代码的确定性（例如 workflow API、版本控制、sid…
- trace：dossier show run-20261126-115834-393e33

### cx-07 / a3 / score=0

- 问题：进程或 Worker 崩溃后，两边靠什么继续跑，哪些步骤会重跑？
- 判定：回答声称证据不足无法确认，但语料实际包含 checkpoint 续跑、event history 重放、at-least-once 与幂等等关键事实，属于漏答。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 12 篇文档、22 个 chunk。 缺少的证据：未找到专门针对 Temporal Python SDK 的 Worker 崩溃恢复细节，证据为通用 Temporal 文档。；LangGraph 崩溃恢复时具体哪些节点会重跑，仅有重放/重试的通用描述，未给出崩溃场景下逐节点的精确清单。；LangGraph 与 Temporal 在崩溃恢复和重跑语义上的区别是什么？；LangGraph 中进程崩溃后如何恢复执行，依赖什么持久化机制？…
- trace：dossier show run-20261126-115854-27e369


## 成本

| 配置 | 答题成本 | judge 成本 | 合计 | 单题合计 |
| --- | ---: | ---: | ---: | ---: |
| b2 | $0.0686 | $0.0045 | $0.0731 | $0.0024 |
| a1 | $0.0391 | $0.0043 | $0.0435 | $0.0014 |
| a2 | $0.0626 | $0.0044 | $0.0670 | $0.0022 |
| a3 | $0.0762 | $0.0045 | $0.0807 | $0.0027 |

## 口径与限制

- 正确率是固定 rubric judge 的 0/1/2 分均值；不是人工事实核查。
- 引用支撑率只统计 status=supported 的引用；weak 是仅通过字面核验、未通过语义核验的引用。
- 引用状态来自 claim 级判定，再复制给该 claim 的每条引用；一条 claim 附多条 quote 时，不能据此判断每条 quote 都独立支持。
- A1 关闭了语义核验，所有引用都停在 weak，表中引用支撑率 0.0% 不代表引用都错；这项指标对 A1 不适用，判断 A1 只看正确率。
- 无答案拒答率的分母是 5 道 no_answer 题；歧义澄清率的分母是 4 道 ambiguous 题。
- p50/p95 是 Agent/基线的答题墙钟，不含 judge 调用；judge 成本单列。
- 30 题样本小，配置间差值只描述这批题，不构成统计显著性结论。
- 评测固定 write_memory=False，避免一次评测把 30 条会话摘要写进长期记忆并改变后续题目的输入。
- A4 需要 Ollama 向量索引，当前未实现，不在本报告内。
