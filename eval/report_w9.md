# Dossier Agent 30 题评测报告

- 生成时间：2026-11-27T18:35:49+08:00
- 题目数：30
- 配置：b2, a4
- 数据集 SHA256：9decccf73b47b95338530045ab32b1d4dccc01c3377675e6845984faded23dc4
- 原始结果：eval\results\rows_w9.jsonl
- 复现命令：dossier eval report --configs b2,a4 --limit 30

## 总表

| 配置 | 题数 | 正确率 | 引用支撑率 | 无答案拒答 | 歧义澄清 | 单题成本 | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| b2 | 30 | 2.00/2（100.0%） | 99.3%（147/148） | 100.0%（5/5） | 100.0%（4/4） | $0.0024 | 6.9s | 10.8s |
| a4 | 30 | 1.90/2（95.0%） | 97.2%（140/144） | 100.0%（5/5） | 100.0%（4/4） | $0.0024 | 7.2s | 11.6s |

## 结论

- A4 相对 B2 正确率差值 -5.0 个百分点。

## 与 B1 / B2 的差值

| 对比 | 正确率差值 | 引用支撑率差值 | 单题成本差值 |
| --- | ---: | ---: | ---: |
| A4 - B2 | -5.0 pp | -2.1 pp | $0.0000 |

注：B1 的引用只做字面核验，B2 做字面加语义核验；引用支撑率差值不可直接比较。

## 分类

| 配置 | 类型 | 题数 | 正确率 | 引用支撑率 |
| --- | --- | ---: | ---: | ---: |
| b2 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| b2 | cross_doc | 8 | 2.00/2（100.0%） | 100.0% |
| b2 | no_answer | 5 | 2.00/2（100.0%） | 100.0% |
| b2 | single_doc | 10 | 2.00/2（100.0%） | 100.0% |
| b2 | table | 3 | 2.00/2（100.0%） | 88.9% |
| a4 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| a4 | cross_doc | 8 | 1.62/2（81.2%） | 98.4% |
| a4 | no_answer | 5 | 2.00/2（100.0%） | 89.5% |
| a4 | single_doc | 10 | 2.00/2（100.0%） | 98.0% |
| a4 | table | 3 | 2.00/2（100.0%） | 100.0% |

## 失败案例（最多 10 条）

### cx-04 / a4 / score=1

- 问题：长时间运行的工作流，LangGraph 和 Temporal 各自用什么机制避免无限增长？
- 判定：LangGraph 部分正确，但 Temporal 部分未给出 51,200 事件/50 MB 的具体上限，且错误声称证据未提供该数值。
- 回答：LangGraph 侧的证据主要讲的是“单次运行的步数上限”，而不是检查点历史的压缩：递归限制（recursion limit）限制一次运行可以执行多少个 super-step，超过就抛出 `GraphRecursionError`；Python 默认 10,007 个 super-step（1.1.4 起），TypeScript 默认 25 个 super-step。Python 还可以用 `RemainingSteps` 在触限前主动路由到结束路径，或在图外捕获 `Gra…
- trace：dossier show run-20261127-103349-a7141c

### cx-07 / a4 / score=1

- 问题：进程或 Worker 崩溃后，两边靠什么继续跑，哪些步骤会重跑？
- 判定：LangGraph部分正确，但Temporal部分错误声称Activity只运行一次，遗漏了at-least-once语义和幂等要求。
- 回答：LangGraph 依靠 checkpointer 持久化的 checkpoint 恢复执行：checkpoint 是每个 super-step 保存的图状态快照，恢复时执行会回到某个 checkpoint 边界并向前重放，而不是从崩溃的那一行继续。重跑范围上，重试会从节点函数开头整体重跑该节点，因此节点执行是 at-least-once 语义；在 Functional API 中，已完成的 task 和 subgraph 结果会从 checkpointer 恢复而不重算，但…
- trace：dossier show run-20261127-103416-7ec62a

### cx-08 / a4 / score=1

- 问题：LangGraph 的 subgraph 和 Temporal 的 Child Workflow 在职责上有什么相似和不同？
- 判定：相似点基本正确，但未点出关键差异：Child Workflow 是独立执行、有独立 Event History、可跑在另一组 Worker 上、父子靠异步 Signal 通信。
- 回答：LangGraph 的 subgraph 本质上是“被当作另一个图中的一个节点来使用的图”，其职责偏向于图内组合与复用：构建多智能体系统、在多个图中复用一组节点，以及让不同团队按输入/输出 schema 接口独立开发各自的部分。当父子图共享 state key 时，编译好的 subgraph 可以直接传给 add_node，无需包装函数，子图会自动读写父图的状态通道；如果状态键不同，则需要通过函数在父状态通道与子状态通道之间做转换。 Temporal 的 Child Work…
- trace：dossier show run-20261127-103427-78c7d8


## 成本

| 配置 | 答题成本 | judge 成本 | 合计 | 单题合计 |
| --- | ---: | ---: | ---: | ---: |
| b2 | $0.0683 | $0.0044 | $0.0726 | $0.0024 |
| a4 | $0.0690 | $0.0044 | $0.0735 | $0.0024 |

## 口径与限制

- 正确率是固定 rubric judge 的 0/1/2 分均值；不是人工事实核查。
- 引用支撑率只统计 status=supported 的引用；weak 是仅通过字面核验、未通过语义核验的引用。
- 引用状态来自 claim 级判定，再复制给该 claim 的每条引用；一条 claim 附多条 quote 时，不能据此判断每条 quote 都独立支持。
- 表格类引用常是表格行片段；verifier 会用同一 chunk 重建的列映射辅助列对齐，但映射不替代 quote 本身，表格引用仍要结合原文看。
- 无答案拒答率的分母是 5 道 no_answer 题；歧义澄清率的分母是 4 道 ambiguous 题。
- p50/p95 是 Agent/基线的答题墙钟，不含 judge 调用；judge 成本单列。
- 30 题样本小，配置间差值只描述这批题，不构成统计显著性结论。
- 评测固定 write_memory=False，避免一次评测把 30 条会话摘要写进长期记忆并改变后续题目的输入。
- A4 在 B2 上增加 bge-small-en-v1.5 稠密通道（每道题用 en_query 编码），与 BM25 按 0.5 权重做加权 RRF；模型与索引版本见运行记录。
