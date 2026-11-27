# Dossier Agent · 卷宗

中文问题进，带证据的中文答案出。证据不够就说不知道。

Dossier Agent 是一个长文档研究 Agent。语料是两套英文技术文档共 227 篇，加一篇 92 页论文，采集 228 个文件，解析后合计约 268 万字符。你用中文提问，它拆解问题、检索、逐条核对证据，给出带页码和章节的引用。进程被杀掉可以续跑，预算花完会停。

> 状态：W10 完成。W4 的 30 题真机主评测 B0 43.3%、B1 78.3%、B2 91.7%；W5 修掉四道失败题后，B2 30 题到 100.0%（60/60），但引用支撑率从 90.3% 降到 79.0%；W6 补表格列对齐后 B2 仍 100.0%，引用回到 84.7%；W8 把 answerer 的 quote 扩到完整段落并收紧引用外限定词，B2 仍 100.0%，引用支撑率到 97.9%（139/142）。W9 实现 A4 向量通道（fastembed + bge-small-en-v1.5，2,726 个 chunk 向量），同批 30 题 A4 95.0% vs B2 100.0%，引用 97.2% vs 99.3%，检索 top-8 也低于 BM25；A4 保持可选、默认关闭。W10 用干净库重跑 B2/A4 各 30 题，两套都是 98.3%，W9 的 A4 -5.0 pp 未复现；union30 复核确认没有补进 gold chunk，扩候选池不成立。界面在真实 Chrome 里点过提交、SSE、刷新、记忆、反馈与取消；换目录、非可编辑安装、无 Ollama 的便携链路跑通。主报告 [eval/report.md](eval/report.md)，W5 复测 [eval/report_w5.md](eval/report_w5.md)，W6 复测 [eval/report_w6.md](eval/report_w6.md)，W8 复测 [eval/report_w8.md](eval/report_w8.md)，W9 的 A4 报告 [eval/report_w9.md](eval/report_w9.md)，W10 稳定性复测 [eval/report_w10.md](eval/report_w10.md)，消融 [eval/report_ablation.md](eval/report_ablation.md)，记录见 [docs/W10.md](docs/W10.md)、[docs/W9.md](docs/W9.md)、[docs/W8.md](docs/W8.md)、[docs/W7.md](docs/W7.md)、[docs/W6.md](docs/W6.md)、[docs/W5.md](docs/W5.md)、[docs/W4.md](docs/W4.md) 与 W0–W3 文档。接口、阈值、验收口径以 [docs/PLAN.md](docs/PLAN.md) 为准。

仓库：[github.com/lfmx233/dossier-agent](https://github.com/lfmx233/dossier-agent)（公开，SSH remote；tag v0.1.0–v0.1.6 已推送）。W4–W9 文档中的“仅在本地/未推送”记录的是当时状态。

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

W10 完成后能跑通「中文问题 → 规划 → 检索 → 核验 → 回答/拒答」，kill 后 resume，以及 serve 起来的单页界面；前端已在真实 Chrome 里点过提交、SSE、刷新快照、记忆、反馈和取消。30 题真机主评测、W5 四题修复复测、W6 表格核验复测、W8 引用复测、W9 A4 向量对比、W10 稳定性复测与 a1/a2/a3 消融已完成，全量测试 123 passed。默认链路不依赖 Ollama；A4 是可选的本地 ONNX 向量通道，默认关闭，步骤见 [docs/W9.md](docs/W9.md)。没有 `DEEPSEEK_API_KEY` 时，规划走确定性路径，重排降级为 RRF 顺序，核验只做字面检查，链路仍然可跑；`eval report` 会拒绝生成假报告。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install ".[dev]"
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

> 日常开发可把 `pip install ".[dev]"` 换成 `pip install -e ".[dev]"`。Windows 上项目路径含中文时，Python 3.11 读取可编辑安装生成的 `.pth` 可能报 `UnicodeDecodeError`；此时请用上面的非可编辑安装，或把项目放到纯英文路径。

没有 key 时，`run` 的英文检索词要手动给。给了 `--en-query`，规划步骤完全不调模型；不给会报错，提示配 key 或补英文检索词。有 key 时 planner 会拆子问题、生成检索词，并判断是否需要澄清。

`dossier serve` 起的是单进程 FastAPI，浏览器打开 `http://127.0.0.1:8000` 就是单页界面。左栏发任务和看历史，中栏看答案、引用与逐步时间线，右栏看预算、记忆与花费。事件走 SSE，带递增 id；断线重连带 `Last-Event-ID` 可以重放保留缓冲，缓冲被截断时退回 snapshot 并重置时间线。取消会关闭正在使用的 HTTP 客户端，正在等待的模型调用会立即失败并落成 `cancelled`。接口列表见 [docs/W3.md](docs/W3.md)。

## 界面

真实 Chrome 截图（1418×902，2026-11-26），不是设计稿：

| 初始页 | 运行中 |
| --- | --- |
| ![初始页](docs/assets/w4-initial.png) | ![运行中](docs/assets/w4-running.png) |

| 答案与时间线 | 记忆 |
| --- | --- |
| ![答案](docs/assets/w4-answer.png) | ![记忆](docs/assets/w4-memory.png) |

| 花费 | 取消 |
| --- | --- |
| ![花费](docs/assets/w4-costs.png) | ![取消](docs/assets/w4-cancel.png) |

## 演示录屏

[![演示录屏封面](docs/assets/w4-demo-title.png)](docs/assets/w4-demo.mp4)

[演示录屏（2:59，MP4，3.4 MB）](docs/assets/w4-demo.mp4)，无旁白。真实 Chrome 操作约 82 秒，覆盖提交、SSE 时间线、答案与引用、记忆、花费、刷新快照、取消；前后接标题、架构与评测结果卡。画面 1418×802。

| 标题卡 | 架构卡 |
| --- | --- |
| ![标题卡](docs/assets/w4-demo-title.png) | ![架构卡](docs/assets/w4-demo-architecture.png) |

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
- A4 在 B2 上打开向量通道（可选，需要本地 embedding 模型和向量索引）。

指标：答案正确率、引用支撑率、拒答准确率、澄清准确率、单题成本、p50/p95 延迟。判定用固定 rubric 的 LLM judge，2/1/0 三档；人工复核 10 条见 [eval/human_review.md](eval/human_review.md)。

调度按 `(config, question_id)` 断点续跑，单题失败不终止整套。报告由 `dossier eval report` 生成，包含总表、分类表、最多 10 个失败案例、成本表与数据集 sha256。

30 题真机结果（2026-11-26，`deepseek-chat`，逐题记录 [eval/results/rows_main.jsonl](eval/results/rows_main.jsonl)，完整报告 [eval/report.md](eval/report.md)）：

| 配置 | 正确率 | 引用支撑率 | 拒答 | 澄清 | 单题成本 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B0 不检索 | 43.3% | n/a | 100%（5/5） | 75.0%（3/4） | $0.0002 | 1.4s / 2.1s |
| B1 BM25 top-8 | 78.3% | 98.8%（82/83） | 100%（5/5） | 0.0%（0/4） | $0.0008 | 1.4s / 3.8s |
| B2 完整 Agent | 91.7% | 90.3%（121/134） | 100%（5/5） | 100%（4/4） | $0.0024 | 6.8s / 16.6s |

B2 比 B1 高 13.3 个百分点，单题成本约 3 倍（$0.0024 vs $0.0008）、p50 约 4.9 倍；三套配置合计约 $0.102。引用支撑率不能直接横向比：B1 只做字面核验，98.8% 是“quote 能在原文找到”的比例；B2 的 90.3% 还要求模型判断 quote 单独支持 claim，是更严格的口径。B2 的主要增益在跨文档（68.8% vs 43.8%）和歧义澄清（4/4 vs 0/4）；单文档与表格都是 100%。B2 失败集中在四道题：cx-07 拿 0 分，声称证据不足，但语料里有 checkpoint 续跑、event history 重放、at-least-once 与幂等，属于漏答；cx-02、cx-06 对“两边”只反问不回答，各 1 分；cx-05 漏了 Temporal 原生 Signal/Update，1 分。B1 的跨文档只有 cx-03、cx-04 等少数题满分，cx-01/05/06 是 0 分。失败案例在报告中优先列 B2。这四题在 W5 都修到 2 分，下面单列复测，不覆盖 W4 的历史结果。

消融（a1/a2/a3 各 30 题，与同批 B2 独立运行，完整报告 [eval/report_ablation.md](eval/report_ablation.md)）：

| 配置 | 正确率 | 引用支撑率 | 相对同批 B2 |
| --- | ---: | ---: | ---: |
| B2 同批基线 | 95.0%（57/60） | 86.1%（136/158） | — |
| A1 关语义核验 | 86.7%（52/60） | 0.0%（0/146） | -8.3 pp |
| A2 关 LLM 重排 | 93.3%（56/60） | 87.5%（140/160） | -1.7 pp |
| A3 关记忆 | 91.7%（55/60） | 82.0%（137/167） | -3.3 pp |

A1 的 146 条引用全部停在 weak，0.0% 对 A1 不适用；它的损失主要在跨文档（50.0% vs 81.2%），说明语义核验对多文档结论不是装饰。A2 只差 1.7 pp，小于两次 B2 独立运行的 3.3 pp 差异，不能据此说重排有稳定收益。A3 差 3.3 pp，跨文档 75.0%、单文档 95.0%（pa-01 漏了 continued pre-training），但 W3 记录的 78.3% 没有复现；这项差异与两条 fixture 记忆强相关，不能外推成通用记忆收益。主评测 B2 91.7% 与同批 B2 95.0% 也是两次独立运行；小于 3.3 pp 的差值不应当作稳定效应。

### W5 四题修复复测

W5 只改四道失败题的根因，不重跑 B0/B1/消融。30 题 B2 复测（[报告](eval/report_w5.md)，逐题 [rows_w5.jsonl](eval/results/rows_w5.jsonl)）：

| 配置 | 正确率 | 引用支撑率 | 拒答 | 澄清 | 单题成本 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| W4 B2 | 91.7% | 90.3%（121/134） | 100%（5/5） | 100%（4/4） | $0.0024 | 6.8s / 16.6s |
| W5 B2 | **100.0%** | **79.0%（166/210）** | 100%（5/5） | 100%（4/4） | $0.0027 | 8.7s / 15.7s |

四题是这次唯一的分数变化：cx-07（0→2）、cx-02（1→2）、cx-06（1→2）、cx-05（1→2），合计 +5 分，正好是 91.7%→100.0% 的 +8.3 pp；其余 26 题两次都是 2 分。

引用支撑率反而降了 11.3 pp：W5 的答案更完整、claim 更细，引用总数 134→210；表格题的行引用（如 `405B / Layers / 32 / 80 / 126`）是扁平化表格片段，quote 里没有列头与列对齐，verifier 只看 quote 时无法确认 126 属于 405B，容易判 weak；表格类引用支撑率 52.9%（9/17），no_answer 68.4%（13/19）。所以不能只引用 100%：**正确率提升，引用支撑率下降**，这是本轮明确的代价。W6 已针对表格列对齐修复，见下节；W5 的这段仍是当时记录。细节与限制见 [docs/W5.md](docs/W5.md)。

### W6 表格列对齐复测

W6 只改 verifier 读取表格的方式，不重跑 B0/B1/消融。30 题 B2 复测（[报告](eval/report_w6.md)，逐题 [rows_w6.jsonl](eval/results/rows_w6.jsonl)）：

| 配置 | 正确率 | 引用支撑率 | 表格引用 | 单题成本 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| W5 B2 | 100.0% | 79.0%（166/210） | 52.9%（9/17） | $0.0027 | 8.7s / 15.7s |
| W6 B2 | **100.0%** | **84.7%（172/203）** | **100.0%（14/14）** | $0.0029 | 9.2s / 16.7s |

修改在 `src/dossier_agent/agent/verifier.py:21-28` 与 `:190-258`：从同一个 chunk 找回 `8B | 70B | 405B` 表头和行，给 verifier 一行只用于列对齐的 `table mapping`，例如 `Layers: 32 (8B), 80 (70B), 126 (405B)`；prompt 明确它不能当第二条 quote，字面检查也没有放宽。表格三题都保持 2 分，表格引用从 9/17 到 14/14；整体仍是 84.7%，31 条 weak 分布在 single_doc 14、cross_doc 13、no_answer 4，表格 0。引用总数 203 与 W5 的 210 不同，比例不能逐条相加。这是一次 30 题、单 judge 的运行，不能外推；细节与限制见 [docs/W6.md](docs/W6.md)。

### W7 运行时可靠性：SSE 重放与取消中断

W7 不改检索和评测，只补运行时的两个缺口；因此没有新的 B2 分数，测试从 103 增加到 109。

- SSE 事件现在带递增 `seq`，并以 `id:` 行输出。重连带 `Last-Event-ID` 时，服务端在同一把锁里计算重放列表并注册实时队列；缓冲未截断就不发 snapshot，只补 `id > last_seq` 的事件。缓冲超过 2000 条后会截断，旧 id 只能拿 `snapshot + reset=True`，前端清空旧时间线重画。
- 取消时 `RunManager` 调用 `AgentRunner.cancel()`，后者关闭 `httpx.Client`；阻塞中的读立即失败，runner 在通用异常分支里识别 `should_cancel()`，把 run 落成 `cancelled` 而不是 `failed`。这解决“点了取消还要等模型超时”的问题。

真实验证：run `run-20261126-163512-05e878` 首连读到 `id 1–3` 后断开，带 `Last-Event-ID: 3` 重连拿到 `4..29` 共 26 条，无 snapshot、有 final，最终 `done`、10 steps、15 citations。取消用本地慢 HTTP 假模型验证，`run-20261126-163540-ff5383` 在请求已发出后取消，**0.062 秒**变成 `cancelled`。

限制：事件缓冲只在进程内存，进程重启后已结束的 run 只能拿 snapshot；snapshot 不含逐条 `llm`/`retrieved` 事件；没有用真实浏览器做断网重连，也没有在真实 DeepSeek 连接上复测取消。细节与限制见 [docs/W7.md](docs/W7.md)。

### W8 引用上下文扩展复测

W8 不改检索、状态机和核验阈值，只改 answerer 返回的 quote：`expand_quote` 把半句扩到所在段落，并在 900 字符预算内补前后各一个非代码段落；`_normalize` 用 chunk 正文做扩展；`ANSWER_SYSTEM` 禁止在 claim 里添加 quote 没有的限定词，数字必须写全。这样 verifier 看到的还是原文精确子串，字面检查没有放宽。

30 题 B2 复测（[报告](eval/report_w8.md)，逐题 [rows_w8.jsonl](eval/results/rows_w8.jsonl)）：

| 配置 | 正确率 | 引用支撑率 | 引用数 | 单题成本 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| W6 B2 | 100.0% | 84.7%（172/203） | 203 | $0.0029 | 9.2s / 16.7s |
| W8 B2 | **100.0%** | **97.9%（139/142）** | 142 | $0.0024 | 7.9s / 12.6s |

引用从 203 降到 142：扩展后的长 quote 常被多条 claim 共用，最终按 `(chunk_id, quote)` 去重合并；97.9% 与 84.7% 的分母不同，不能按“修好 58 条”讲。142 里仍有 3 条 weak：lg-01 的第三模式被 900 字符上限截掉、tp-01 的“只传标识符”和 na-01 的 exactly-once 标签原文没有。把上限试到 1200 能补 lg-01，但 30 题复测中 cx-08 从 2 掉到 1，已停止并回退，交付仍是 900 的完整运行。只跑了 B2，没有重跑 B0/B1/消融；单 judge、一次运行，不外推。全量测试 115 passed。

### W9 A4 向量通道与检索负结果

W9 把 PLAN 里一直没实现的 A4 补上了。后端不是 Ollama，而是 `fastembed` + 本地 ONNX 模型 `BAAI/bge-small-en-v1.5`：384 维、66 MB，CPU 可跑，模型文件不进 Git。索引 schema 升到 v5，新增 `chunk_embeddings`；检索用加权 RRF，BM25 权重 1.0、向量权重 0.5，没有直接替换 BM25。2,726 个 chunk 的真实索引建在独立库 `data/w9_eval`。

检索对比（21 道 answerable，k=8）：

| 配置 | hit@8 | recall@8 | mrr@8 |
| --- | ---: | ---: | ---: |
| BM25 body | **0.905** | 0.786 | **0.684** |
| BM25 + heading | 0.857 | 0.738 | 0.536 |
| 纯向量 | 0.524 | 0.452 | 0.335 |
| 混合（0.5 加权 RRF） | 0.810 | 0.714 | 0.387 |

候选池另测（@30）：BM25 body top30 的 hit/recall/mrr 为 0.905/0.881/0.684；BM25 top30 + 向量 top30 去重后仍是 0.905/0.881/0.684。逐题比对，向量没有补进任何 gold chunk（新增 gold 为 0）。0.881 是 recall@30，不是 @8；W9 初稿曾把它写成 union30 的 @8 增益，复核后更正。

30 题同批结果（[报告](eval/report_w9.md)，逐题 [rows_w9.jsonl](eval/results/rows_w9.jsonl)）：

| 配置 | 正确率 | 引用支撑率 | 无答案拒答 | 歧义澄清 | 单题成本 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| B2 | **100.0%（60/60）** | 99.3%（147/148） | 100%（5/5） | 100%（4/4） | $0.0024 | 6.9s / 10.8s |
| A4 | 95.0%（57/60） | 97.2%（140/144） | 100%（5/5） | 100%（4/4） | $0.0024 | 7.2s / 11.6s |

A4 的三分失在 cx-04、cx-07、cx-08 三道跨文档题；cross_doc 从 B2 的 100.0% 降到 81.2%。这不是“向量提升了正确率”的结果，而是负结果：稠密通道在 top-8 上不如精确词项，混合 RRF 也会把证据挤出 top-8。候选池复核也没有找到正向信号：BM25 top30 本身 recall 0.881，union30 没有补进任何 gold chunk。因此 A4 没有可宣称的收益。

因此 A4 保持可选、默认关闭：`dossier run --vector`、前端复选框、`dossier eval report --configs a4` 都能复现；默认路径仍是 BM25，W8 的交付结果不受影响。W9 单轮 A4 的 -5.0 pp 只描述这批题；W10 复测两套同为 98.3%，单轮差距没有复现，见下节。全量测试 123 passed。模型下载、建索引和评测命令见 [docs/W9.md](docs/W9.md)。

### W10 稳定性复测：单轮差距没有复现

W9 的 A4 结论有一半来自单轮分数。W10 从 W9 库复制出干净库（保留 2,726 个 chunk 和向量，清空 runs/steps/llm_calls/feedback，重置记忆 uses），把 B2 与 A4 各重跑 30 题；同时把 union30 的评分改到 @30，复核“扩候选池”的信号。

| 配置 | W9 正确率 | W10 正确率 | 两轮极差 | W9 引用支撑 | W10 引用支撑 | W9 成本 | W10 成本 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B2 | 100.0%（60/60） | 98.3%（59/60） | 1.7 pp | 99.3%（147/148） | 98.6%（137/139） | $0.0726 | $0.0764 |
| A4 | 95.0%（57/60） | 98.3%（59/60） | 3.3 pp | 97.2%（140/144） | 97.9%（138/141） | $0.0735 | $0.0761 |

W9 的 A4 - B2 是 -5.0 pp，W10 是 +0.0 pp。W10 两套配置都只错 cx-08；A4 在 W9 失分的 cx-04、cx-07 都回到 2 分，B2 的 cx-08 从 2 掉到 1。逐题引用 chunk 集合的 Jaccard：B2 0.804，A4 0.731；分数相同不代表证据路径相同。

这不是“A4 变好了”，而是 30 题单轮正确率的分辨率不够：同一配置自己就会波动 1.7–3.3 pp，5.0 pp 的配置差换一轮就消失。A4 默认关闭的依据改为检索层——纯向量 top-8 0.524、混合 0.810，都低于 BM25 body 的 0.905，且 union30 没有补进任何 gold chunk；这些指标是确定性的，不随 LLM 采样变化。报告见 [eval/report_w10.md](eval/report_w10.md)，逐题 [rows_w10.jsonl](eval/results/rows_w10.jsonl)，记录见 [docs/W10.md](docs/W10.md)。

## 设计取舍

### 不用 LangGraph 起手

这个项目的核心是状态机、预算和断点恢复。用框架写，这些逻辑藏在框架里，面试时讲不清哪部分是自己做的。v1 用 300 行左右的显式状态机，状态转移和落盘都看得见。等主循环稳定，再考虑把执行层换成 LangGraph 做对照。

### 默认 BM25，不默认向量库

语料是英文，问题是中文，直接做 embedding 的跨语言召回并不稳。v1 的做法是让规划步骤把中文问题翻成英文检索词，再用 FTS5 的 BM25 召回；标题命中只在正文召回结果上加分，不单独占候选位；融合后由 LLM 重排。

W9 把 A4 向量通道真正实现并评测了：本地 ONNX 模型、schema v5、加权 RRF，不再依赖 Ollama。结果是负的——纯向量 top-8 0.524、混合 0.810，都低于 BM25 body 的 0.905；W9 单轮 A4 95.0% 低于 B2 100.0%，W10 复测两者同为 98.3%，正确率差距未复现。候选池复核也没有增量：BM25 top30 的 recall 已是 0.881，union30 没补进任何 gold chunk。所以它保持可选、默认关闭，默认检索仍是 BM25。

### 引用必须绑定 span

模型编造引用是 RAG 最常见的失败。这里引用不是让模型写个编号，而是要求它返回原文摘句。程序做三件事：检查 chunk_id 存在、检查 quote 是 chunk 的子串（归一化空白后）、让模型判断 quote 是否支持 claim。三步有一步不过，claim 降级为「未证实」，不进最终答案。

### 状态存 SQLite

单机、单用户、几百个 run，SQLite 足够。WAL 模式支持一边写 trace 一边读状态。不上 Postgres 和 Redis 的原因很直接：便携硬盘上的项目，装得越少越容易在第二台机器跑起来。

## 成本

DeepSeek 按 token 计价，单价随官方调价和时段变化，这里按每百万输入 $0.15、输出 $0.6 的保守档估算，实际以账单为准。

一次问答通常 3–7 次调用；W4 的 30 题主评测 B2 单题 $0.0024，三套配置合计约 $0.102，四套消融约 $0.264；W5 的 B2 复测单题 $0.0027、30 题合计 $0.0807；W6 的 B2 复测单题 $0.0029、30 题合计 $0.0875；W8 的 B2 复测单题 $0.0024、30 题合计 $0.0724；W9 的 B2+A4 两套 60 题合计 $0.1461；W10 的 B2+A4 两套 60 题合计 $0.1525。累计约 $0.905。预算上限按单题 $0.03 写死，超了就降级回答。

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
│  ├─ W3.md                  # 记忆、API、前端与评测框架记录
│  ├─ W4.md                  # 修复、主评测、消融、浏览器与便携验证
│  ├─ W5.md                  # 四道失败题的根因修复与复测
│  ├─ W6.md                  # 表格引用的列对齐修复与复测
│  ├─ W7.md                  # SSE 断线重放与可中断取消
│  ├─ W8.md                  # 引用上下文扩展与 B2 复测
│  ├─ W9.md                  # A4 向量通道、检索负结果与恢复语义
│  ├─ W10.md                 # 评测稳定性复测与 union30 结论更正
│  └─ assets/                # 真实浏览器截图
├─ eval/
│  ├─ questions.jsonl        # 30 题，W0 产出
│  ├─ corpus_stats.json      # 语料统计
│  ├─ w1_acceptance.json     # W1 五题验收结果
│  ├─ human_review.md        # 10 条 B2 的人工复核
│  ├─ report.md              # W4 主评测报告
│  ├─ report_w5.md           # W5 四题修复后的 B2 复测
│  ├─ report_w6.md           # W6 表格核验后的 B2 复测
│  ├─ report_w8.md           # W8 引用扩展后的 B2 复测
│  ├─ report_w9.md           # W9 A4 与同批 B2 对比
│  ├─ report_w10.md          # W10 B2/A4 第二轮复测
│  ├─ report_ablation.md     # 消融报告
│  └─ results/               # 评测 JSONL，运行时生成
├─ src/dossier_agent/
│  ├─ __main__.py            # python -m dossier_agent
│  ├─ config.py              # 运行时路径与配置
│  ├─ ask.py                 # 检索 → 重排 → 摘句的单链路
│  ├─ citations.py           # 引用核验、摘句、答案组装
│  ├─ cli.py
│  ├─ api/                   # FastAPI、SSE、单页前端
│  ├─ corpus/                # 采集、解析、分块
│  ├─ index/                 # SQLite schema、FTS5、RRF、邻居扩展
│  ├─ retrieval/             # LLM 重排、可选的 fastembed 向量后端
│  ├─ agent/                 # 状态机、预算、核验、拒答、记忆
│  ├─ llm/                   # DeepSeek 客户端
│  └─ eval/                  # BM25 baseline、B0/B1、judge、评测调度、报告
├─ tests/
└─ data/                     # 运行时数据与本地词向量模型，不进 Git
```

## 路线

| 阶段 | 时间 | 内容 | 验收 |
| --- | --- | --- | --- |
| W0 | 2 天 | 脚手架、语料采集、解析分块、30 题初稿、BM25 baseline | ✅ 2026-11-25，见 [docs/W0.md](docs/W0.md) |
| W1 | 5 天 | 索引、检索、重排、引用绑定、CLI | ✅ 2026-11-25，见 [docs/W1.md](docs/W1.md) |
| W2 | 5 天 | Agent 主循环、核验、拒答、预算、断点 | ✅ 2026-11-25，见 [docs/W2.md](docs/W2.md)；真机语义核验已跑 |
| W3 | 5 天 | 记忆、API、前端、评测与消融 | ✅ 2026-11-26，主评测与消融出数，见 [docs/W3.md](docs/W3.md) |
| W4 | 3 天 | 打磨、文档、便携验证 | ✅ 2026-11-26，换目录装通，见 [docs/W4.md](docs/W4.md)；演示录屏已补（真实操作 + 静态卡） |
| W5 | 1 天 | 修 cx-07/cx-02/cx-06/cx-05，B2 复测 | ✅ 2026-11-26，B2 100.0%，引用 79.0%，见 [docs/W5.md](docs/W5.md)；tag v0.1.1 已推送 |
| W6 | 1 天 | 修表格引用的列对齐，B2 复测 | ✅ 2026-11-27，B2 100.0%，引用 84.7%，表格 100%，见 [docs/W6.md](docs/W6.md)；tag v0.1.2 已推送 |
| W7 | 1 天 | SSE 断线重放与取消中断 | ✅ 2026-11-27，109 tests，真实 SSE 重放与慢 HTTP 取消验证，见 [docs/W7.md](docs/W7.md)；tag v0.1.3 已推送 |
| W8 | 1 天 | quote 上下文扩展与引用复测 | ✅ 2026-11-27，B2 100.0%，引用 97.9%，115 tests，见 [docs/W8.md](docs/W8.md)；tag v0.1.4 已推送 |
| W9 | 1 天 | A4 向量通道、检索对比、恢复语义 | ✅ 2026-11-27，A4 95.0% vs B2 100.0%，检索 top-8 低于 BM25，123 tests，见 [docs/W9.md](docs/W9.md)；tag v0.1.5 已推送 |
| W10 | 1 天 | 评测稳定性复测、union30 结论更正 | ✅ 2026-11-27，B2/A4 均 98.3%，单轮 -5.0 pp 未复现；union30 无增量；123 tests，见 [docs/W10.md](docs/W10.md)；tag v0.1.6 已推送 |

## 不做

- 不做通用聊天，不做多轮自由对话（只保留追问和澄清）。
- 不做多 Agent 协作，v1 只有一个执行器。
- 不做 OCR，扫描件不进语料。
- 不写用户的 Obsidian 库。记忆只存在项目自己的 SQLite 里。
- 不追求 SOTA 检索指标，先把「有证据、能拒答、能续跑」做扎实。

## License

MIT。语料版权归原项目，不随本仓库分发。
