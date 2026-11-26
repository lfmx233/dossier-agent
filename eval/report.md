# Dossier Agent 30 题评测报告

- 生成时间：2026-11-26T20:23:54+08:00
- 题目数：30
- 配置：b0, b1, b2
- 数据集 SHA256：9decccf73b47b95338530045ab32b1d4dccc01c3377675e6845984faded23dc4
- 原始结果：eval\results\rows_main.jsonl
- 复现命令：dossier eval report --configs b0,b1,b2 --limit 30

## 总表

| 配置 | 题数 | 正确率 | 引用支撑率 | 无答案拒答 | 歧义澄清 | 单题成本 | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| b0 | 30 | 0.87/2（43.3%） | n/a | 100.0%（5/5） | 75.0%（3/4） | $0.0002 | 1.4s | 2.1s |
| b1 | 30 | 1.57/2（78.3%） | 98.8%（82/83） | 100.0%（5/5） | 0.0%（0/4） | $0.0008 | 1.4s | 3.8s |
| b2 | 30 | 1.83/2（91.7%） | 90.3%（121/134） | 100.0%（5/5） | 100.0%（4/4） | $0.0024 | 6.8s | 16.6s |

## 结论

- B2 正确率 91.7%，B1 78.3%，差值 +13.3 个百分点。
- B2 引用支撑率 90.3%，B1 98.8%，差值 -8.5 个百分点；B1 只做字面核验，B2 做字面加语义核验，两者口径不同，不能直接比较。

## 与 B1 / B2 的差值

| 对比 | 正确率差值 | 引用支撑率差值 | 单题成本差值 |
| --- | ---: | ---: | ---: |
| B1 - B2 | -13.3 pp | +8.5 pp | $-0.0016 |

注：B1 的引用只做字面核验，B2 做字面加语义核验；引用支撑率差值不可直接比较。

## 分类

| 配置 | 类型 | 题数 | 正确率 | 引用支撑率 |
| --- | --- | ---: | ---: | ---: |
| b0 | ambiguous | 4 | 1.50/2（75.0%） | n/a |
| b0 | cross_doc | 8 | 0.75/2（37.5%） | n/a |
| b0 | no_answer | 5 | 2.00/2（100.0%） | n/a |
| b0 | single_doc | 10 | 0.40/2（20.0%） | n/a |
| b0 | table | 3 | 0.00/2（0.0%） | n/a |
| b1 | ambiguous | 4 | 1.00/2（50.0%） | 100.0% |
| b1 | cross_doc | 8 | 0.88/2（43.8%） | 100.0% |
| b1 | no_answer | 5 | 2.00/2（100.0%） | n/a |
| b1 | single_doc | 10 | 2.00/2（100.0%） | 100.0% |
| b1 | table | 3 | 2.00/2（100.0%） | 88.9% |
| b2 | ambiguous | 4 | 2.00/2（100.0%） | n/a |
| b2 | cross_doc | 8 | 1.38/2（68.8%） | 84.6% |
| b2 | no_answer | 5 | 2.00/2（100.0%） | 100.0% |
| b2 | single_doc | 10 | 2.00/2（100.0%） | 94.3% |
| b2 | table | 3 | 2.00/2（100.0%） | 87.5% |

## 失败案例（最多 10 条）

### cx-07 / b2 / score=0

- 问题：进程或 Worker 崩溃后，两边靠什么继续跑，哪些步骤会重跑？
- 判定：回答声称证据不足无法确认，但语料实际包含checkpoint续跑、event history重放、at-least-once与幂等等关键事实，属于漏答。
- 回答：无法确认。 证据不足，无法确认答案。 已检查 12 篇文档、24 个 chunk。 缺少的证据：LangGraph 中进程崩溃后靠什么机制恢复执行？；LangGraph 恢复后哪些节点或步骤会重跑？；Temporal Python 中 Worker 崩溃后靠什么继续执行工作流？；Temporal 恢复后哪些 Activity 或步骤会重跑？；两者在崩溃恢复与重跑范围上的关键差异是什么？ 相近但不足的证据： - Checkpointers > Core concepts > T…
- trace：dossier show run-20261126-122203-5491bb

### cx-02 / b2 / score=1

- 问题：两边对一个节点或 Activity 失败后的默认重试次数差多少？
- 判定：回答只要求澄清而未给出任何重试次数对比，未回答问题。
- 回答：你说的“两边”具体指哪两个系统？本语料中可能是 LangGraph（Python SDK 或 JS SDK）与 Temporal Python 的对比，请指明 LangGraph 用的是 Python SDK 还是 JS SDK。
- trace：dossier show run-20261126-122110-72ddd7

### cx-05 / b2 / score=1

- 问题：需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？
- 判定：LangGraph部分正确，但Temporal原生Signal/Update机制未答出，仅称证据不足。
- 回答：结论：LangGraph 通过节点内调用 `interrupt()` 暂停，并用携带 `Command(resume=...)` 的再次调用来恢复；Temporal Python 的通用“等待信号”写法在给定证据中没有直接说明，只能确认 LangGraph 与 Temporal 集成时，`interrupt()` 会借助 Temporal 信号和查询完成人工审批。 LangGraph 的暂停依赖持久化：`interrupt()` 在节点中被调用时，LangGraph 保存当前…
- trace：dossier show run-20261126-122150-c21948

### cx-06 / b2 / score=1

- 问题：为什么重放要求代码是确定性的？两边各怎么约束？
- 判定：回答只要求澄清系统而未给出任何实质原因或约束，未回答问题。
- 回答：你说的“重放”是指哪个系统的重放：LangGraph（Python SDK 还是 JS SDK）还是 Temporal Python 的 workflow replay？
- trace：dossier show run-20261126-122201-b0204e

### cx-01 / b1 / score=0

- 问题：LangGraph 的 checkpointer 和 Temporal 的 Event History 分别把运行进度记成什么？
- 判定：回答声称资料不足而拒答，但语料实际包含答案要点，未给出快照与事件日志的对比。
- 回答：提供的上下文只包含 LangGraph checkpointer 的使用示例（如 Redis、Postgres、MongoDB、Oracle 等 saver 的配置与 thread_id 用法），没有说明 checkpointer 把运行进度记成什么，也完全没有提到 Temporal 或其 Event History。因此无法根据这些资料回答该问题。

### cx-05 / b1 / score=0

- 问题：需要人工审批时，LangGraph 和 Temporal 各自怎么暂停和恢复？
- 判定：预测为空，未回答任何内容。
- 回答：（空）

### cx-06 / b1 / score=0

- 问题：为什么重放要求代码是确定性的？两边各怎么约束？
- 判定：预测为空，未回答任何内容。
- 回答：（空）

### am-01 / b1 / score=1

- 问题：checkpoint 存在哪里？
- 判定：回答列举了多种后端但未先澄清是哪个系统及哪种部署，属于未识别歧义直接作答。
- 回答：根据提供的上下文，checkpoint 的存储位置取决于所使用的 checkpointer 实现。文档示例中展示了内存存储（InMemorySaver / MemorySaver）、Postgres（PostgresSaver）和 Redis（RedisSaver）等后端。自定义 checkpointer 的 put/aput 方法会把 checkpoint 作为一行写入数据库（示例中为 INSERT INTO checkpoints）。此外，使用 Agent Server …

### am-02 / b1 / score=1

- 问题：128K 指的是什么？
- 判定：指出词表歧义但未提上下文窗口，且未主动向用户澄清。
- 回答：根据提供的上下文，无法确定“128K”具体指什么。上下文中有两处出现“128K”：一处是 Llama 3 的词汇表使用 128K 个 token；另一处是内存管理示例中 max_tokens=128（并非 128K）。问题中的“128K”没有明确对应的定义，因此无法给出确切答案。

### am-03 / b1 / score=1

- 问题：它默认重试几次？
- 判定：回答给出了Temporal Activity无限重试的默认值，但未澄清“它”的指代，也未指出不同框架默认值不同。
- 回答：根据提供的上下文，Activity 的默认 Retry Policy 是无限次尝试（unlimited attempts），并采用指数退避（exponential backoff）。因此它默认并没有固定的重试次数上限。


## 成本

| 配置 | 答题成本 | judge 成本 | 合计 | 单题合计 |
| --- | ---: | ---: | ---: | ---: |
| b0 | $0.0038 | $0.0036 | $0.0075 | $0.0002 |
| b1 | $0.0194 | $0.0035 | $0.0229 | $0.0008 |
| b2 | $0.0674 | $0.0041 | $0.0715 | $0.0024 |

## 口径与限制

- 正确率是固定 rubric judge 的 0/1/2 分均值；不是人工事实核查。
- 引用支撑率只统计 status=supported 的引用；weak 是仅通过字面核验、未通过语义核验的引用。
- 引用状态来自 claim 级判定，再复制给该 claim 的每条引用；一条 claim 附多条 quote 时，不能据此判断每条 quote 都独立支持。
- 无答案拒答率的分母是 5 道 no_answer 题；歧义澄清率的分母是 4 道 ambiguous 题。
- p50/p95 是 Agent/基线的答题墙钟，不含 judge 调用；judge 成本单列。
- 30 题样本小，配置间差值只描述这批题，不构成统计显著性结论。
- 评测固定 write_memory=False，避免一次评测把 30 条会话摘要写进长期记忆并改变后续题目的输入。
- A4 需要 Ollama 向量索引，当前未实现，不在本报告内。
