# Dossier Agent · 卷宗

中文问题进，带证据的中文答案出。证据不够就说不知道。

Dossier Agent 是一个长文档研究 Agent。语料是两套英文技术文档共 227 篇，加一篇 92 页论文，采集 228 个文件，解析后合计约 268 万字符。你用中文提问，它拆解问题、检索、逐条核对证据，给出带页码和章节的引用。进程被杀掉可以续跑，预算花完会停。

> 状态：W3 完成。语料、30 题、BM25 baseline、检索与引用链路、Agent 状态机、预算、拒答、断点续跑、记忆、FastAPI + SSE、单页前端与评测框架已进仓库，30 题真机主评测与 a1/a2/a3 消融已出数（B0 40.0%、B1 78.3%、B2 86.7%，主报告 [eval/report.md](eval/report.md)，消融 [eval/report_ablation.md](eval/report_ablation.md)）。记录见 [docs/W0.md](docs/W0.md)、[docs/W1.md](docs/W1.md)、[docs/W2.md](docs/W2.md) 与 [docs/W3.md](docs/W3.md)。接口、阈值、验收口径以 [docs/PLAN.md](docs/PLAN.md) 为准。

## 它要解决的三个问题

**检索回来的内容凭什么信。** 常见 RAG demo 把 top-k 拼进 prompt 就完事，答错了也看不出来。这里每条结论都要绑定一段原文，引用里带文档名、页码、章节路径和原句；程序先做字符串核对，再让模型判断蕴含关系，对不上的结论不输出。

**不知道的时候怎么办。** 语料里没有的问题，要拒答，并说清查过哪里、缺什么。问题本身有歧义（比如「它的 checkpoint 存哪」不知道指哪个工具），先反问，不猜。

**跑一半挂了怎么办。** 每个步骤写 SQLite，LLM 调用按请求哈希缓存。进程被 kill 后重启，从断点继续，不重复扣费。

## 一次运行

| 步骤 | 做什么 | 落盘 |
| --- | --- | --- |
| 规划 | 中文问题拆成 2–4 个子问题，生成英文检索词 | sub_questions、search_queries |
| 检索 | 正文 BM25 召回，标题命中加分，RRF 融合，LLM 重排，邻居扩展 | 候选 chunk、分数、通道 |
| 阅读 | 抽取与子问题相关的段落 | 证据池 |
| 核验 | 每条 claim 绑定原文 span，程序核对 + 模型判断；无 key 时只做程序两步 | claim、quote、verdict |
| 回答 | 组织答案；证据不足则拒答或列出缺口 | answer、citations |
| 记账 | 记录 token、费用、耗时、缓存命中 | llm_calls、cost |

每一步都进 run 的 trace，前端按时间线展示，结束后可以回放。

## 语料

| 集合 | 来源 | 固定版本 | 规模 |
| --- | --- | --- | --- |
| LangGraph 文档 | [langchain-ai/docs](https://github.com/langchain-ai/docs) | `947c908` | 45 个 mdx，892 KB |
| Temporal 文档 | [temporalio/documentation](https://github.com/temporalio/documentation) | `04b68fe` | 182 个 mdx，1.89 MB |
| Llama 3 技术报告 | [arXiv:2407.21783v3](https://arxiv.org/abs/2407.21783) | v3，2024-11-23 | 92 页，35.7 万字符 |

两套文档讲的是同一件事的两条路线：LangGraph 用 checkpoint 保存图状态，Temporal 用 event history 重放工作流。跨文档比较是评测里最难的一类题。论文用来测长文档、表格和页码引用。

正文不进 Git。`corpus/manifest.json` 记录仓库、commit、文件数、sha256；`dossier corpus build` 按清单重建。文档和论文版权归原项目，仓库只放采集脚本、清单和评测题。

## 快速开始

W3 已经能跑通「中文问题 → 规划 → 检索 → 核验 → 回答/拒答」，kill 后 resume，以及 serve 起来的单页界面。前端只做了语法检查，没有在真实浏览器点过。30 题真机主评测与 a1/a2/a3 消融已完成，全量测试 86 passed；没有 `DEEPSEEK_API_KEY` 时，规划走确定性路径，重排降级为 RRF 顺序，核验只做字面检查，链路仍然可跑；`eval report` 会拒绝生成假报告。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -e ".[dev]"
copy .env.example .env
# 填 DEEPSEEK_API_KEY 才能用 LLM 重排

dossier corpus build
dossier index build
dossier ask "LangGraph 的 durability 三种模式和 Temporal 的恢复机制有什么区别" `
  --en-query "langgraph durability modes temporal event history replay"
dossier run "LangGraph 如何保存和恢复状态？" `
  --en-query "LangGraph checkpoint persistence" --no-rerank
dossier runs
dossier show RUN_ID
dossier resume RUN_ID
dossier cite check --chunk-id graph-api-5cf6d2-045 `
  --quote "Starting in version 1.1.4, the default is 10,007 super-steps."

# Web UI、记忆与反馈
dossier serve --host 127.0.0.1 --port 8000
dossier memory list --limit 20
dossier memory add preference "回答先给结论，引用必须可回查" --tags style
dossier feedback RUN_ID --verdict incorrect --note "这里把 checkpoint 和 event history 搞混了"

# 30 题评测；没有 key 会退出 1，不写假报告
dossier eval report --configs b0,b1,b2 --limit 30 `
  --out eval/report.md --rows eval/results/rows_main.jsonl
```

没有 key 时，`run` 的英文检索词要手动给。给了 `--en-query`，规划步骤完全不调模型；不给会报错，提示配 key 或补英文检索词。有 key 时 planner 会拆子问题、生成检索词，并判断是否需要澄清。

`dossier serve` 起的是单进程 FastAPI，浏览器打开 `http://127.0.0.1:8000` 就是单页界面。左栏发任务和看历史，中栏看答案、引用与逐步时间线，右栏看预算、记忆与花费。事件走 SSE；刷新页面会先拉一次 run 快照，再接着收实时事件。接口列表见 [docs/W3.md](docs/W3.md)。

## 架构

```mermaid
flowchart LR
    U[浏览器 / CLI] --> API[FastAPI]
    API --> RUN[Run 状态机]
    RUN --> PLAN[规划]
    PLAN --> RET[检索]
    RET --> READ[阅读]
    READ --> VER[核验]
    VER --> ANS[回答 / 拒答]
    ANS --> API
    RUN <--> DB[(SQLite: runs / steps / llm_calls / memory)]
    RET <--> FTS[(FTS5 索引)]
    RET -.可选.-> VEC[(向量索引)]
    RUN <--> DS[DeepSeek API]
```

模块职责和依赖方向见 [docs/PLAN.md](docs/PLAN.md) 第 5 节。

## 评测

30 道题，覆盖单文档事实、跨文档比较、无答案、歧义澄清、表格数字五类。评测配置：

- B0 不检索，直接让模型答，测基线和幻觉率。
- B1 单次检索 top-8 直接答，不带核验。
- B2 完整 Agent。
- A1 去掉语义核验，只留字面核验。
- A2 去掉 LLM 重排。
- A3 去掉记忆召回。

指标：答案正确率、引用支撑率、拒答准确率、澄清准确率、单题成本、p50/p95 延迟。判定用固定 rubric 的 LLM judge，2/1/0 三档；人工复核 10 条放在 W4。

调度按 `(config, question_id)` 断点续跑，单题失败不终止整套。报告由 `dossier eval report` 生成，包含总表、分类表、最多 10 个失败案例、成本表与数据集 sha256。

30 题真机结果（2026-11-26，`deepseek-chat`，逐题记录 [eval/results/rows_main.jsonl](eval/results/rows_main.jsonl)，完整报告 [eval/report.md](eval/report.md)）：

| 配置 | 正确率 | 引用支撑率 | 拒答 | 澄清 | 单题成本 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B0 不检索 | 40.0% | n/a | 80.0%（4/5） | 75.0%（3/4） | $0.0003 | 1.6s / 2.9s |
| B1 BM25 top-8 | 78.3% | 98.8%（79/80） | 100%（5/5） | 25.0%（1/4） | $0.0008 | 1.7s / 4.2s |
| B2 完整 Agent | 86.7% | 68.3%（99/145） | 100%（5/5） | 100%（4/4） | $0.0024 | 9.0s / 17.8s |

B2 比 B1 高 8.3 个百分点，单题成本约 3 倍（$0.0024 vs $0.0008）、p50 约 5.3 倍。引用支撑率不能直接横向比：B1 只做字面核验，98.8% 是“quote 能在原文找到”的比例；B2 的 68.3% 还要求模型判断 quote 单独支持 claim，是更严格的口径。B2 的 claim 级支撑率为 73.3%（85/116），主要增益在跨文档（56.2% vs 37.5%）和歧义澄清（4/4 vs 1/4）；单文档从 100% 降到 95.0%，tp-01 漏了 50 MB 上限。cx-04、cx-08 是 B2 的两个 0 分：前者声称证据不足，后者只列检索片段；cx-02、cx-06 对“两边”反问，各拿 1 分。失败案例在报告中优先列 B2。

消融（a1/a2/a3 各 30 题，B2 基线，完整报告 [eval/report_ablation.md](eval/report_ablation.md)）：A1 关语义核验 88.3%，但 148 条引用全停在 weak，0.0% 对 A1 不适用；A2 关 LLM 重排 90.0%（+3.3 pp，p50 8.2s），重排在这批题上没有正收益；A3 关记忆 78.3%（-8.3 pp），8 道跨文档题有 5 道直接拒答，cross_doc 只剩 18.8%。A3 的损失与两条 fixture 记忆的内容强相关，不能当通用记忆收益；B2 的跨文档优势也有一部分来自记忆，而不是纯检索。

## 设计取舍

### 不用 LangGraph 起手

这个项目的核心是状态机、预算和断点恢复。用框架写，这些逻辑藏在框架里，面试时讲不清哪部分是自己做的。v1 用 300 行左右的显式状态机，状态转移和落盘都看得见。等主循环稳定，再考虑把执行层换成 LangGraph 做对照。

### 默认 BM25，不默认向量库

语料是英文，问题是中文，直接做 embedding 的跨语言召回并不稳。v1 的做法是让规划步骤把中文问题翻成英文检索词，再用 FTS5 的 BM25 召回；标题命中只在正文召回结果上加分，不单独占候选位；融合后由 LLM 重排。向量通道留了接口，装了 Ollama 可以开 `nomic-embed-text` 做消融，不装也能跑。

这个选择有代价：同义改写的召回不如稠密向量。所以评测里有一组「改写鲁棒性」的题，如果 BM25 明显吃亏，W3 再把向量通道转正。

### 引用必须绑定 span

模型编造引用是 RAG 最常见的失败。这里引用不是让模型写个编号，而是要求它返回原文摘句。程序做三件事：检查 chunk_id 存在、检查 quote 是 chunk 的子串（归一化空白后）、让模型判断 quote 是否支持 claim。三步有一步不过，claim 降级为「未证实」，不进最终答案。

### 状态存 SQLite

单机、单用户、几百个 run，SQLite 足够。WAL 模式支持一边写 trace 一边读状态。不上 Postgres 和 Redis 的原因很直接：便携硬盘上的项目，装得越少越容易在第二台机器跑起来。

## 成本

DeepSeek 按 token 计价，单价随官方调价和时段变化，这里按每百万输入 $0.15、输出 $0.6 的保守档估算，实际以账单为准。

一次问答 4–6 次调用，约 5 万输入 token、3 千输出 token，按上述单价约 $0.009。30 题 × 3 套配置加消融，$5 以内。预算上限按单题 $0.03 写死，超了就降级回答。

## 目录

```
dossier-agent/
├─ README.md
├─ pyproject.toml
├─ .env.example
├─ corpus/
│  └─ manifest.json          # 语料清单，固定 commit 与 sha256
├─ docs/
│  ├─ PLAN.md                # 完整方案
│  ├─ W0.md                  # 语料与 baseline 记录
│  ├─ W1.md                  # 检索与引用验收记录
│  ├─ W2.md                  # 状态机、预算与断点续跑记录
│  └─ W3.md                  # 记忆、API、前端与评测框架记录
├─ eval/
│  ├─ questions.jsonl        # 30 题，W0 产出
│  ├─ corpus_stats.json      # 语料统计
│  ├─ w1_acceptance.json     # W1 五题验收结果
│  └─ results/               # 评测 JSONL 与 report.md，运行时生成
├─ src/dossier_agent/
│  ├─ __main__.py            # python -m dossier_agent
│  ├─ config.py              # 运行时路径与配置
│  ├─ ask.py                 # 检索 → 重排 → 摘句的单链路
│  ├─ citations.py           # 引用核验、摘句、答案组装
│  ├─ cli.py
│  ├─ api/                   # FastAPI、SSE、单页前端
│  ├─ corpus/                # 采集、解析、分块
│  ├─ index/                 # SQLite schema、FTS5、RRF、邻居扩展
│  ├─ retrieval/             # LLM 重排
│  ├─ agent/                 # 状态机、预算、核验、拒答、记忆
│  ├─ llm/                   # DeepSeek 客户端
│  └─ eval/                  # BM25 baseline、B0/B1、judge、评测调度、报告
├─ tests/
└─ data/                     # 运行时数据，不进 Git
```

## 路线

| 阶段 | 时间 | 内容 | 验收 |
| --- | --- | --- | --- |
| W0 | 2 天 | 脚手架、语料采集、解析分块、30 题初稿、BM25 baseline | ✅ 2026-11-25，见 [docs/W0.md](docs/W0.md) |
| W1 | 5 天 | 索引、检索、重排、引用绑定、CLI | ✅ 2026-11-25，见 [docs/W1.md](docs/W1.md) |
| W2 | 5 天 | Agent 主循环、核验、拒答、预算、断点 | ✅ 2026-11-25，见 [docs/W2.md](docs/W2.md)；真机语义核验已跑 |
| W3 | 5 天 | 记忆、API、前端、评测与消融 | ✅ 2026-11-26，主评测与消融出数，见 [docs/W3.md](docs/W3.md) |
| W4 | 3 天 | 打磨、录屏、文档、便携验证 | 换机器能装；3 分钟 demo |

## 不做

- 不做通用聊天，不做多轮自由对话（只保留追问和澄清）。
- 不做多 Agent 协作，v1 只有一个执行器。
- 不做 OCR，扫描件不进语料。
- 不写用户的 Obsidian 库。记忆只存在项目自己的 SQLite 里。
- 不追求 SOTA 检索指标，先把「有证据、能拒答、能续跑」做扎实。

## License

MIT。语料版权归原项目，不随本仓库分发。
