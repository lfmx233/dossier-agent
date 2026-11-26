# Dossier Agent 30 题评测报告

- 生成时间：2026-11-26T20:40:18+08:00
- 题目数：30
- 配置：b2, a1, a2, a3
- 数据集 SHA256：9decccf73b47b95338530045ab32b1d4dccc01c3377675e6845984faded23dc4
- 原始结果：eval\results\rows_ablation.jsonl
- 复现命令：dossier eval report --configs b2,a1,a2,a3 --limit 30

## 总表

| 配置 | 题数 | 正确率 | 引用支撑率 | 无答案拒答 | 歧义澄清 | 单题成本 | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| b2 | 30 | 1.90/2（95.0%） | 86.1%（136/158） | 100.0%（5/5） | 100.0%（4/4） | $0.0024 | 7.7s | 13.5s |
| a1 | 30 | 1.73/2（86.7%） | 0.0%（0/146） | 100.0%（5/5） | 100.0%（4/4） | $0.0020 | 5.8s | 12.4s |
| a2 | 30 | 1.87/2（93.3%） | 87.5%（140/160） | 100.0%（5/5） | 100.0%（4/4） | $0.0018 | 5.7s | 12.7s |
| a3 | 30 | 1.83/2（91.7%） | 82.0%（137/167） | 100.0%（5/5） | 100.0%（4/4） | $0.0026 | 7.9s | 15.8s |

## 结论

- A1 相对 B2 正确率差值 -8.3 个百分点。
- A2 相对 B2 正确率差值 -1.7 个百分点。
- A3 相对 B2 正确率差值 -3.3 个百分点。

## 与 B1 / B2 的差值

| 对比 | 正确率差值 | 引用支撑率差值 | 单题成本差值 |
| --- | ---: | ---: | ---: |
| A1 - B2 | -8.3 pp | -86.1 pp | $-0.0004 |
| A2 - B2 | -1.7 pp | +1.4 pp | $-0.0005 |
| A3 - B2 | -3.3 pp | -4.0 pp | $0.0002 |

注：B1 的引用只做字面核验，B2 做字面加语义核验；引用支撑率差值不可直接比较。

## 分类

| 配置 | 类型 | 题数 | 正确率 | 引用支撑率 |
| --- | --- | ---: | ---: | ---: |
| b2 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| b2 | cross_doc | 8 | 1.62/2（81.2%） | 84.9% |
| b2 | no_answer | 5 | 2.00/2（100.0%） | 84.6% |
| b2 | single_doc | 10 | 2.00/2（100.0%） | 91.5% |
| b2 | table | 3 | 2.00/2（100.0%） | 69.2% |
| a1 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| a1 | cross_doc | 8 | 1.00/2（50.0%） | 0.0% |
| a1 | no_answer | 5 | 2.00/2（100.0%） | 0.0% |
| a1 | single_doc | 10 | 2.00/2（100.0%） | 0.0% |
| a1 | table | 3 | 2.00/2（100.0%） | 0.0% |
| a2 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| a2 | cross_doc | 8 | 1.50/2（75.0%） | 89.4% |
| a2 | no_answer | 5 | 2.00/2（100.0%） | 73.7% |
| a2 | single_doc | 10 | 2.00/2（100.0%） | 90.5% |
| a2 | table | 3 | 2.00/2（100.0%） | 83.3% |
| a3 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| a3 | cross_doc | 8 | 1.50/2（75.0%） | 71.4% |
| a3 | no_answer | 5 | 2.00/2（100.0%） | 88.9% |
| a3 | single_doc | 10 | 1.90/2（95.0%） | 93.0% |
| a3 | table | 3 | 2.00/2（100.0%） | 66.7% |

## 失败案例（最多 10 条）

### cx-02 / b2 / score=1

- 问题：两边对一个节点或 Activity 失败后的默认重试次数差多少？
- 判定：回答要求澄清而未给出重试次数对比，属于对歧义问题的澄清但未作答。
- 回答：你说的“两边”具体指哪两个系统？在 LangGraph 中，节点重试默认值在 Python SDK 和 JS SDK 的文档里可能不同；请指明是 LangGraph Python SDK、LangGraph JS SDK，还是 Temporal Python 与 LangGraph 对比？
- trace：dossier show run-20261126-122617-541d61

### cx-05 / b2 / score=1

- 问题：需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？
- 判定：LangGraph部分正确，但Temporal原生Signal/Update机制未答，仅说证据不足。
- 回答：LangGraph 的暂停依赖 `interrupt()` 函数与 checkpointer：在节点中调用 `interrupt()` 会挂起图执行，LangGraph 用持久化层保存当前状态并无限期等待恢复；使用前需要 checkpointer 和配置中的 thread ID，payload 必须是 JSON 可序列化的。恢复时用 `Command(resume=...)` 再次调用图，该值成为 `interrupt()` 的返回值，节点从调用 `interrupt()` …
- trace：dossier show run-20261126-122652-7c4759

### cx-07 / b2 / score=1

- 问题：进程或 Worker 崩溃后，两边靠什么继续跑，哪些步骤会重跑？
- 判定：LangGraph 部分正确，但 Temporal 部分错误地称 Activity 只执行一次，与 at-least-once 语义及幂等要求相矛盾。
- 回答：结论：LangGraph 依靠 checkpointer 持久化的 checkpoint（按 thread_id 组织）恢复执行；Temporal 依靠 Event History 重放 Workflow 代码来重建状态。两者都不是从崩溃的那一行继续，而是回到某个边界重放，因此重跑语义不同。 LangGraph 侧：checkpoint 是每个 super-step 保存的图状态快照，checkpointer 以 thread_id 为主键存取。出错后调用 graph.inv…
- trace：dossier show run-20261126-122713-bb86b8

### cx-05 / a3 / score=0

- 问题：需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？
- 判定：回答仅称无法确认，未给出任何LangGraph或Temporal的暂停恢复机制，属拒答且未答问题。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 7 篇文档、20 个 chunk。 缺少的证据：LangGraph 中如何实现需要人工审批时的暂停（interrupt）？；LangGraph 中暂停后如何恢复执行并传入审批结果？；Temporal Python 中如何暂停工作流等待人工审批信号？；Temporal Python 中如何通过信号恢复工作流并继续执行？；两者在暂停与恢复机制上的关键差异是什么？ 相近但不足的证据： - Checkpointers > Why use …
- trace：dossier show run-20261126-123815-a695ab

### cx-06 / a3 / score=1

- 问题：为什么重放要求代码是确定性的？两边各怎么约束？
- 判定：回答只要求澄清而未给出任何实质答案，未覆盖共同原因及两边约束。
- 回答：你说的“重放”是指哪个系统的重放：LangGraph（Python SDK 还是 JS SDK）的 checkpoint 重放，还是 Temporal Python 的 workflow replay？
- trace：dossier show run-20261126-123830-a6e7eb

### cx-08 / a3 / score=1

- 问题：LangGraph 的 subgraph 和 Temporal 的 Child Workflow 在职责上有什么相似和不同？
- 判定：相似点基本正确，但不同点遗漏了Worker隔离与异步Signal通信，且混入大量无关细节和存疑声明。
- 回答：LangGraph 的 subgraph 本质上是“被当作另一个图中节点使用的图”，主要用途包括构建多智能体系统、在多个图中复用一组节点，以及让不同团队独立开发图的不同部分——只要遵守子图的输入输出 schema 接口，父图无需了解子图细节。当父图与子图共享状态键时，编译后的子图可以直接传给 add_node，子图会自动读写父图的状态通道，无需包装函数。 Temporal 的 Child Workflow 是从另一个 Workflow 内部派生的 Workflow Execu…
- trace：dossier show run-20261126-123843-50fa3c

### pa-01 / a3 / score=1

- 问题：Llama 3 405B 预训练用了多少 token，上下文窗口是怎么从 8K 扩到 128K 的？
- 判定：给出了15.6T和128K，但把扩展机制说成预训练最后阶段逐步增量，未点明continued pre-training，且混入未核实的工程细节。
- 回答：Llama 3 405B 的预训练规模：论文指出旗舰模型使用 405B 可训练参数在 15.6T 文本 token 上预训练，同时提到 Llama 3 整体预训练语料约为 15T 多语言 token。 上下文窗口的扩展发生在预训练的最终阶段：论文说明在预训练最后阶段用长序列训练，以支持最长 128K token 的上下文窗口，并且是逐步（increments）增加支持的上下文长度，每适应一个长度后再继续增加。之所以不在早期就训练长序列，是因为自注意力层的计算量随序列长度呈二次…
- trace：dossier show run-20261126-123704-8aac1a

### cx-02 / a2 / score=1

- 问题：两边对一个节点或 Activity 失败后的默认重试次数差多少？
- 判定：回答仅要求澄清而未给出任何对比事实，未回答问题。
- 回答：你说的“两边”具体指哪两个系统？是指 LangGraph（Python SDK 还是 JS SDK）与 Temporal Python 的对比，还是 LangGraph Python 与 LangGraph JS 两个 SDK 的对比？
- trace：dossier show run-20261126-123353-5ce518

### cx-04 / a2 / score=1

- 问题：长时间运行的工作流，LangGraph 和 Temporal 各自用什么机制避免无限增长？
- 判定：Temporal 部分基本正确，但 LangGraph 侧只提到步数上限报错，未给出 recursion limit 的具体机制与 GraphRecursionError，且未提 51,200/50 MB 等关键数字。
- 回答：结论：LangGraph 侧的证据只说明它用递归步数上限（GRAPH_RECURSION_LIMIT）来阻止图无限循环，并没有给出检查点/状态持久化增长控制的机制；Temporal 侧则明确用 Continue-As-New 开启新执行、获得全新 Event History，从而避免历史无限增长。 LangGraph 的报错文档说明，StateGraph 在达到最大步数仍未命中停止条件时会报错，这通常由 a→b→b→a 这类无限循环导致，复杂图也可能自然触达默认上限。但该文档…
- trace：dossier show run-20261126-123403-a8e966

### cx-05 / a2 / score=1

- 问题：需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？
- 判定：LangGraph部分正确，但Temporal只讲了插件集成，未说明原生Signal异步改状态与Update同步返回值的区别及工作流不退出。
- 回答：结论：LangGraph 通过 `interrupt()` 暂停、再用携带 `Command(resume=...)` 的再次调用恢复；Temporal Python 侧则通过信号/更新（signal/update）把审批结果送入工作流来恢复。现有证据对 Temporal 原生（非 LangGraph 插件）的暂停/恢复细节覆盖不足，只能确认插件场景下的映射方式。 LangGraph 中，节点调用 `interrupt()` 即可暂停执行并等待外部输入，典型用途包括在执行关键…
- trace：dossier show run-20261126-123412-1644d7


## 成本

| 配置 | 答题成本 | judge 成本 | 合计 | 单题合计 |
| --- | ---: | ---: | ---: | ---: |
| b2 | $0.0675 | $0.0043 | $0.0717 | $0.0024 |
| a1 | $0.0557 | $0.0044 | $0.0601 | $0.0020 |
| a2 | $0.0510 | $0.0043 | $0.0553 | $0.0018 |
| a3 | $0.0727 | $0.0043 | $0.0770 | $0.0026 |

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
