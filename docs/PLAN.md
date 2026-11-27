# Dossier Agent 项目方案

版本 v0.1，2026-11-25。W0 定稿，后续改动记在文末变更表。

## 1. 一句话

一个中文提问、英文语料、带证据引用和断点恢复的长文档研究 Agent。

## 2. 目标

1. 问题进来，答案里每个事实都能点回原文的具体页码或章节。
2. 语料里没有的，明确拒答，并说明查过哪里、缺什么。
3. 问题有歧义时先反问，不猜。
4. 单题成本可计算、可封顶；超预算降级而不是硬撑。
5. 进程随时被杀，重启后从断点继续，不重复扣费。
6. 30 道固定题可一键重跑，结果可比较。

## 3. 非目标

- 不做面向终端用户的通用问答产品。
- 不支持多租户、权限、计费系统。
- 不做多 Agent 编排、不做自动写代码。
- v1 不做 OCR、不做扫描 PDF。
- 不把语料正文提交到 Git。

## 4. 使用场景与演示脚本

演示分四段，三分钟内跑完：

1. **跨文档比较**：问「LangGraph 的 durability 有哪几种模式，和 Temporal 的 event history 恢复方式相比各有什么取舍」。期望：分点回答，每点带 LangGraph 和 Temporal 的引用，指出两者对「副作用」的处理差异。
2. **无答案**：问「Dossier Agent 支持哪些向量数据库」。期望：拒答，说明语料里没有 Dossier Agent 自身文档，并列出实际检索到的相近内容。
3. **歧义澄清**：问「它的 checkpoint 存在哪」。期望：反问指 LangGraph 还是 Temporal，不直接答。
4. **断点恢复**：发起一个长问题，在第 2 次 LLM 调用后 kill 进程，重启 `dossier resume <run_id>`，展示剩余步骤继续、已完成的调用没有重发、费用没有翻倍。

## 5. 语料

### 5.1 组成

| id | 来源 | pin | 文件 | 字符 | 用途 |
| --- | --- | --- | --- | --- | --- |
| langgraph-docs | github.com/langchain-ai/docs，路径 src/oss/langgraph | 947c9081b77c88f69aa2442dcd38bbefeda2ad95 | 45 | 892,024 | 图编排、checkpoint、durability、interrupt |
| temporal-docs | github.com/temporalio/documentation，路径 docs/encyclopedia、docs/develop/python、docs/best-practices | 04b68fe103a82ac09aae1f93c46e4a3cfcae5f53 | 182 | 1,894,420 | 持久化执行、event history、重试、版本化 |
| llama3-paper | arXiv:2407.21783v3 | v3（2024-11-23） | 1 个 PDF | 356,819（抽取文本） | 长文档、表格、页码引用 |

合计 227 个 mdx + 1 个 PDF，约 314 万字符，按 4 字符/token 估算 75–80 万 token。分块后预计 1600–1900 个 chunk。

### 5.2 为什么是这三份

- 两套文档说的是同一件事的两条路线：LangGraph 保存图状态快照，Temporal 重放事件历史。跨文档比较有真实分歧，不是硬凑。
- 两套都是英文，用户用中文提问，跨语言检索是真实难点，不是假设。
- 论文有 92 页、多级标题、大量表格，能测页码定位和表格抽取。
- 全部公开、版本可固定、可重建。

### 5.3 采集

`dossier corpus fetch` 做四件事：

1. 读 `corpus/manifest.json`，按 repo + commit 下载 GitHub tar.gz。
2. 只解压清单里的路径，其他丢弃。
3. 逐个文件算 sha256，写 `data/corpus/files.jsonl`。
4. 下载 PDF，算 sha256，用 PyMuPDF 校验页数。

任何一步 sha256 或页数对不上，直接失败，不静默继续。语料目录 `data/corpus/` 进 .gitignore。

### 5.4 许可

文档和论文版权归原项目，仓库不转存正文，只存 URL、commit、sha256 和采集脚本。README 注明来源。

## 6. 系统架构

```
CLI / HTTP
   │
   ▼
Run 状态机（agent/state.py）
   │  读写 run、step、budget
   ├──▶ 规划 planner.py ──▶ DeepSeek
   ├──▶ 检索 retriever.py ──▶ FTS5 / 可选向量 / LLM 重排
   ├──▶ 阅读 reader.py
   ├──▶ 核验 verifier.py ──▶ 程序核对 + LLM 判断
   ├──▶ 回答 answerer.py ──▶ DeepSeek
   └──▶ 记忆 memory.py ──▶ SQLite
   │
   ▼
SQLite（runs / steps / llm_calls / memory / chunks / files）
```

依赖方向单向：`api → agent → index/corpus → llm → config`。`llm.py` 不 import agent 里的任何东西，方便单测替身。

### 6.1 模块职责

| 模块 | 职责 | 不做什么 |
| --- | --- | --- |
| config.py | 读 .env、预算默认值、路径 | 不含业务逻辑 |
| llm.py | HTTP 调用、重试、JSON 模式、token 计费、请求缓存 | 不拼 prompt |
| corpus/fetch.py | 下载、校验、解压 | 不解析正文 |
| corpus/parse.py | mdx/PDF 转结构化块 | 不切 chunk |
| corpus/chunk.py | 按标题切块、算 id | 不入库 |
| index/store.py | SQLite schema、迁移、批量写 | 不检索 |
| index/bm25.py | FTS5 查询、两路召回 | 不融合 |
| index/fuse.py | RRF、去重、邻居扩展 | 不调 LLM |
| index/rerank.py | LLM 重排 | 不改分数存储 |
| agent/state.py | 状态机、预算、checkpoint | 不直接调 HTTP |
| agent/planner.py | 子问题、检索词、澄清判断 | 不检索 |
| agent/retriever.py | 编排两轮检索 | 不回答 |
| agent/verifier.py | claim 核对 | 不改写答案 |
| agent/answerer.py | 组答案、拒答文案 | 不核验 |
| agent/memory.py | 读写记忆 | 不参与打分 |
| api/app.py | HTTP、SSE | 不含业务 |
| eval/runner.py | 批量跑题、断点、汇总 | 不改 agent |

## 7. 数据模型

SQLite，WAL 模式，`foreign_keys=ON`。

```sql
CREATE TABLE runs (
  id TEXT PRIMARY KEY,
  question TEXT NOT NULL,
  status TEXT NOT NULL,           -- pending|running|awaiting_input|done|failed|cancelled
  state_json TEXT NOT NULL,       -- 状态机快照
  budget_usd REAL NOT NULL,
  spent_usd REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  answer_json TEXT
);

CREATE TABLE steps (
  run_id TEXT NOT NULL REFERENCES runs(id),
  step_key TEXT NOT NULL,         -- sha256(run_id|name|input_hash)[:16]
  name TEXT NOT NULL,
  status TEXT NOT NULL,           -- running|done|failed
  input_json TEXT NOT NULL,
  output_json TEXT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  PRIMARY KEY (run_id, step_key)
);

CREATE TABLE llm_calls (
  id TEXT PRIMARY KEY,
  run_id TEXT REFERENCES runs(id),
  step_key TEXT,
  model TEXT NOT NULL,
  request_hash TEXT NOT NULL,     -- sha256(model|messages|params)
  prompt_tokens INTEGER NOT NULL,
  cached_tokens INTEGER NOT NULL,
  completion_tokens INTEGER NOT NULL,
  cost_usd REAL NOT NULL,
  latency_ms INTEGER NOT NULL,
  response_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_llm_request ON llm_calls(run_id, request_hash);

CREATE TABLE memory (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,             -- preference|glossary|correction|lesson|session_summary
  key TEXT,
  value TEXT NOT NULL,
  source_run TEXT,
  confidence REAL NOT NULL DEFAULT 0.5,
  created_at TEXT NOT NULL,
  last_used_at TEXT,
  uses INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE chunks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  page INTEGER,
  heading_path TEXT NOT NULL,
  text TEXT NOT NULL,
  token_estimate INTEGER NOT NULL,
  start_char INTEGER NOT NULL,
  end_char INTEGER NOT NULL
);

CREATE VIRTUAL TABLE chunks_fts USING fts5(
  text, heading_path, doc_id UNINDEXED, chunk_id UNINDEXED,
  tokenize='unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE headings_fts USING fts5(
  heading_path, doc_id UNINDEXED, chunk_id UNINDEXED,
  tokenize='unicode61 remove_diacritics 2'
);
```

FTS5 用 unicode61 对英文分词；查询词是英文，不需要 jieba。中文只出现在问题和答案里，不进索引。

## 8. 解析与分块

### 8.1 mdx 清洗

按顺序处理：

1. 去掉 frontmatter（`---` 之间的 YAML），保留 title 和 description 写进元数据。
2. 删掉 `import ...` 和 `export ...` 行。
3. 把 JSX 组件替换成其子内容，自闭合组件删除；处理不了的行记 warning，不中断。
4. 代码块保留，标记语言；表格保留 Markdown 原文。
5. 折叠连续空行。

清洗后的文本写 `data/parsed/<doc_id>/<n>.md`，方便排查。

### 8.2 PDF

PyMuPDF 逐页抽文本，保留页码。表格用 `page.find_tables()` 抽成 Markdown，附在页文本后面；抽不出就只用文本，记 warning。页眉页脚用重复行检测去掉。

### 8.3 分块

- 按标题层级切：维护 H1–H4 栈，H4 以下的标题并入父节。
- 单节超过 2,400 字符按句界再切，重叠 240 字符；小于 360 字符且父节存在时并入父节。
- 不足 40 字符的文档在索引阶段过滤（重定向页、空页）。
- chunk_id = `{stem}-{sha1(doc_id)[:6]}-{ordinal:03d}`，同一份语料重跑稳定。
- 元数据：doc_id、source_id、path、page（PDF）、heading、ordinal、chars、tokens_est。

### 8.4 语料统计（W0 回填）

W0 实际（2026-11-25，`dossier corpus stats --write`）：228 个文件 / 12,619,617 字节；解析出 228 篇文档 / 2,679,389 字符；切成 2,726 个 chunk / 2,687,669 字符 / 平均 985.9 字符 / 670,883 token（估算）；PDF chunk 188 个；按来源 LangGraph 808、Temporal 1,730、论文 188。结果写入 `eval/corpus_stats.json`。

chunk 数比原估的 1,600–1,900 高 43%，原因是按 section 切块且小节点也单独成块，详见 [W0.md](W0.md)。

## 9. 检索

### 9.1 查询改写

规划步骤让 DeepSeek 输出 JSON：

```json
{
  "clarification_needed": false,
  "clarification_question": null,
  "sub_questions": ["..."],
  "search_queries": ["langgraph durability modes", "temporal event history replay"],
  "answer_language": "zh"
}
```

规则：search_queries 必须是英文，2–4 条，覆盖不同子问题；保留专有名词原形。中文问题不翻译专有名词会漏召回。

### 9.2 三路召回

| 通道 | 索引 | 查询 | top-k |
| --- | --- | --- | --- |
| A 正文 | chunks_fts.text | search_queries | 40 |
| B 标题 | headings_fts.heading_path | search_queries | W0 实测只做加分，不占候选位 |
| C 向量（可选） | chunks.embedding | 英文 query embedding | 40 |

通道 C 默认关闭。开启条件：`DOSSIER_EMBED_BACKEND=ollama` 且探活成功。embedding 用 `nomic-embed-text`（768 维），存 float32 blob，numpy 算余弦。探活失败记 warning 并降级到 A+B，不阻塞。

### 9.3 融合

RRF，k=60，按 chunk_id 去重，取前 30。同分按通道 A 排名靠前者优先。

W0 实测（见 [W0.md](W0.md)）：把 `headings_fts` 当独立通道做 RRF，top-8 命中从 0.905 掉到 0.667，标题权重降到 0.1 仍然只有 0.857。W1 改为正文召回后按标题命中加分，或只把标题命中当重排特征，不单独占候选位。

### 9.4 重排

把 30 个候选压成 `id + heading + 300 字符摘要`，一次请求让模型输出前 8 的 id 和理由。解析失败就按 RRF 顺序取前 8，记 warning。

### 9.5 邻居扩展

对选中的 8 个 chunk，各取前后各 1 个同 doc 相邻 chunk，去重后上限 12 个。扩展块只用于阅读，不参与引用编号，除非模型明确引用。

### 9.6 第二轮

如果核验后 supported claim 覆盖率 < 0.5，用缺失点生成新查询再跑一轮。最多两轮，第二轮不重排，直接取 RRF 前 6。

## 10. Agent 状态机

### 10.1 状态

```
PLAN → RETRIEVE → READ → VERIFY → ANSWER
                      ↑         │
                      └─ RETRY ─┘（最多 2 轮）
VERIFY → CLARIFY（歧义）
VERIFY → REFUSE（证据不足）
任意状态 → BUDGET_STOP → ANSWER_PARTIAL
```

### 10.2 转移条件

| 从 | 到 | 条件 |
| --- | --- | --- |
| PLAN | CLARIFY | clarification_needed=true |
| PLAN | RETRIEVE | 有子问题 |
| RETRIEVE | READ | 候选 ≥ 1 |
| RETRIEVE | REFUSE | 两轮后候选为 0 |
| READ | VERIFY | 证据池非空 |
| VERIFY | ANSWER | supported ratio ≥ 0.7 且覆盖 ≥ 0.6 |
| VERIFY | RETRY | 未达标且轮次 < 2 |
| VERIFY | REFUSE | 轮次用尽且 supported = 0 |
| 任意 | BUDGET_STOP | 费用/调用数/时长超限 |

### 10.3 预算

默认值，可按 run 覆盖：

| 项 | 默认 | 超限动作 |
| --- | --- | --- |
| LLM 调用数 | 14 | 停止检索，用现有证据答 |
| 输入 token | 150,000 | 同上 |
| 费用 | $0.03 | 同上 |
| 墙钟 | 150 s | 取消进行中的请求，答现有 |

降级回答带 `budget_exhausted: true` 和已花费金额，前端显示黄色提示。

### 10.4 幂等

每个 step 的 `step_key = sha256(run_id | name | canonical(input))[:16]`。执行前查 steps 表：done 就直接读 output；running 视为上次进程已死，resume 时重跑。LLM 调用前查 `llm_calls(run_id, request_hash)`，命中直接返回缓存响应，不记账。W2 没有实现 10 分钟僵死判断，也没有 run 级锁；单用户 CLI 够用，并发 resume 留到 W3。

### 10.5 断点续跑测试

`tests/test_resume.py`：

1. 用假 LLM（固定延迟、可计数）跑一个 6 步的 run。
2. 第 3 步开始时向子进程发 SIGKILL（Windows 用 `taskkill /F`）。
3. 重启 `dossier resume`。
4. 断言：最终答案一致；llm_calls 总数等于不中断时的数量；steps 无重复执行。

这个测试进 CI，没有 GPU 和 API key 也能跑。

## 11. 证据与引用

### 11.1 claim 结构

```json
{
  "text": "LangGraph 的 durability 有 exit、async、sync 三种模式",
  "citations": [
    {
      "chunk_id": "a1b2c3d4e5f6a7b8",
      "quote": "The durability mode can be 'exit', 'async', or 'sync'."
    }
  ]
}
```

### 11.2 核验三步

1. **存在性**：chunk_id 在本次证据池里。
2. **字面性**：quote 归一化（小写、压空白、去标点）后是 chunk 文本的子串。
3. **蕴含**：模型判断 quote 是否支持 claim，输出 `yes|partial|no` 和一句理由。W2 已实现第三步；没有 API key 时跳过，claim 只标 `weak`，并在 warning 里写明「未判断语义蕴含」。

三步全过标 `supported`；第 3 步 partial 标 `weak`；其他标 `unsupported`。最终答案只输出 supported 和 weak，weak 加「存疑」标记。unsupported 进 trace，不展示。

### 11.3 引用格式

正文用 `[1][2]`，文末列来源：

```
[1] LangGraph Docs · checkpointers > Durability modes · 第 3 段
    "The durability mode can be 'exit', 'async', or 'sync'."
```

PDF 来源带页码：`Llama 3 Herd · §3.3 Scaling laws · p.14`。

### 11.4 拒答

触发条件（满足任一）：

- supported claim 数为 0。
- 子问题覆盖率 < 0.4。
- 证据互相矛盾且无法用版本差异解释。

拒答文案包含：结论（无法确认）、查过的范围（文档数与 chunk 数）、缺什么（具体子问题）、相近但不足的证据（最多 2 条，标明为什么不够）。

### 11.5 澄清

规划阶段判断问题指代不明（代词无先行词、范围过宽、多个候选对象）时，输出一个具体问题，例如「你问的是 LangGraph 的 checkpointer 还是 Temporal 的 event history？」。澄清后把答案拼回原问题，继续同一 run，不新建。

## 12. 记忆

### 12.1 类型

| kind | 例子 | 写入时机 |
| --- | --- | --- |
| preference | 回答用中文、引用要带页码 | 用户显式说，或反馈里提取 |
| glossary | durability=持久化模式；event history=事件历史 | 首次遇到并解释后 |
| correction | 用户纠正「async 不是异步落盘，是异步写 checkpoint」 | 反馈接口 |
| lesson | 「跨文档比较先分别检索再合并，别用一条 query」 | run 结束后自评 |
| session_summary | 本次 run 的结论摘要 | run 结束 |

### 12.2 读写

- 读：规划前按关键词 + 最近使用取 5 条，注入 system prompt 的 `<memory>` 段。命中的记忆 `uses+1`、更新 `last_used_at`。
- 写：run 结束后一次提取调用，最多写 3 条，重复的合并（同 kind + 相似度 > 0.9）。
- 删：`dossier memory rm <id>`、`DELETE /api/memory/{id}`。删了立刻生效，不缓存。

### 12.3 记忆不做什么

不存原始问答全文（存摘要），不跨用户共享（单用户项目），不自动改语料。

## 13. API 与前端

### 13.1 端点

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | /api/runs | {question} → {run_id} |
| GET | /api/runs/{id} | 状态、答案、费用 |
| GET | /api/runs/{id}/events | SSE：step、llm、retrieved、claim、answer；支持 Last-Event-ID 重放 |
| POST | /api/runs/{id}/resume | 续跑 |
| POST | /api/runs/{id}/cancel | 取消 |
| POST | /api/runs/{id}/feedback | {claim_id, verdict, note} |
| GET | /api/runs | 最近 20 条 |
| GET/DELETE | /api/memory | 列表 / 删除 |
| GET | /api/costs?days=7 | 按天汇总 |
| GET | /health | 探活、DeepSeek 连通性 |

### 13.2 SSE 事件

```json
{"type":"step","name":"retrieve","status":"done","ms":812}
{"type":"llm","step":"rerank","tokens_in":15000,"tokens_out":320,"cost_usd":0.0024}
{"type":"answer","text":"...","citations":[...]}
```

每条事件带递增 `seq`，SSE 输出为 `id: {seq}`。重连带 `Last-Event-ID` 时只补 `id > last_seq` 的缓冲事件；缓冲被截断时改发 `snapshot` 并带 `reset=True`，前端清空时间线。取消时关闭正在使用的 HTTP 客户端，让阻塞中的模型调用立即失败，run 落成 `cancelled`。

### 13.3 前端

单页 HTML + 原生 fetch/EventSource，不引框架。三栏：左问题与历史，中时间线，右引用与费用。引用可点，点了高亮对应 chunk 原文。底部有取消/续跑按钮和预算进度条。

## 14. 评测

### 14.1 题目分布（30 题）

| 类型 | 数量 | 说明 |
| --- | --- | --- |
| 单文档事实 | 10 | LangGraph 4、Temporal 4、论文 2，答案有明确页码/章节 |
| 跨文档比较 | 8 | 两套文档对同一概念的处理差异 |
| 无答案 | 5 | 语料里确实没有；原计划的「Dossier Agent 自身」元问题改到 W3 对话测试 |
| 歧义澄清 | 4 | 代词指代不明或范围过宽 |
| 表格/数字 | 3 | 论文里的表格数值，必须带页码 |

每题字段：

```json
{
  "id": "cmp-03",
  "type": "cross_doc",
  "question": "LangGraph 的 async durability 和 Temporal 的 event history 在崩溃恢复上有什么差别",
  "en_query": "LangGraph async durability vs Temporal event history crash recovery",
  "gold_answer": "...",
  "gold_evidence": [{"doc_id": "langgraph-docs", "path": "src/oss/langgraph/checkpointers.mdx", "page": null, "heading": "Durability modes", "quote": "..."}],
  "answerable": true,
  "needs_clarification": false,
  "notes": "评分要点：指出 async 可能丢最近一步；Temporal 靠重放，副作用要幂等"
}
```

### 14.2 配置

| 代号 | 说明 |
| --- | --- |
| B0 | 无检索，模型直接答（测幻觉基线） |
| B1 | BM25 top-8 拼 prompt，一次调用答（测检索+RAG 基线） |
| B2 | 完整 Agent |
| A1 | B2 去掉核验 |
| A2 | B2 去掉重排 |
| A3 | B2 去掉记忆 |
| A4 | B2 打开向量通道（fastembed + bge-small-en-v1.5，可选） |

### 14.3 指标

| 指标 | 口径 |
| --- | --- |
| 正确率 | judge 打 2/1/0（正确/部分/错误），取均值 |
| 引用支撑率 | 输出引用中 supported 的比例 |
| 拒答准确率 | 无答案题中正确拒答 / 5 |
| 澄清准确率 | 歧义题中先反问 / 4 |
| 单题成本 | 该 run 的 cost_usd |
| p50/p95 延迟 | 端到端墙钟 |
| 续跑成功率 | 5 次 kill 测试成功次数 / 5 |

### 14.4 判定

- judge 用 `deepseek-flash`，temperature 0，prompt 固定，输出 JSON（score、reason、missing）。
- 抽 10 条人工复核 judge，一致率低于 80% 就改 rubric 重跑。
- 所有 judge 调用也记账，报告里单列。

### 14.5 报表

`dossier eval` 生成 `eval/report.md`：总表、分类表、失败案例（最多 10 条，带 trace 链接）、成本明细、与 B0/B1 的差值。

## 15. 里程碑

### W0（2 天）

- [x] 建仓库、README、本方案、pyproject、.gitignore、.env.example
- [x] 语料源调研与规模核算
- [x] corpus fetch + manifest 落 sha256
- [x] mdx/PDF 解析与分块，输出统计
- [x] 30 题初稿（gold 可先粗）
- [x] BM25 baseline 跑通，记录 recall@8

验收：`dossier corpus build` 一条命令重建语料；统计与题目进仓库；baseline 有数。

### W1（5 天）

- [x] SQLite schema 与迁移（v2：`idx_chunks_doc_ordinal`）
- [x] FTS5 索引与两路召回（正文召回 + 标题加分）
- [x] RRF 融合、邻居扩展
- [x] LLM 重排（无 key 时降级为 RRF 顺序）
- [x] 引用绑定三步核验（先做程序两步）
- [x] CLI：corpus build / index build / ask / cite check
- [x] 单测：解析、分块、RRF、引用核对

验收：随便问 5 个问题，答案引用能回查原文；坏引用被拦下。2026-11-25 完成，5 题 × 12 条引用全部是原文子串，坏引用返回 exit 1，记录见 [W1.md](W1.md)。偏差：标题只加分、不占候选位；数字和版本号做 FTS 变体扩展；没有 `DEEPSEEK_API_KEY`，重排真机未验，已用 fake client 覆盖协议与降级路径。

### W2（5 天）

- [x] 状态机与 step 落盘
- [x] LLM 缓存与幂等
- [x] 预算与降级
- [x] 核验第三步（模型判断）
- [x] 拒答与澄清
- [x] resume 命令与 kill 测试
- [x] B0/B1 baseline 跑通

验收：kill 测试通过；无答案题拒答；单题成本可查。2026-11-25 完成，记录见 [W2.md](W2.md)。kill 测试通过；30 题冒烟中 5/5 无答案题拒答、21/21 有答案题不误拒；成本明细可查。偏差：没有 `DEEPSEEK_API_KEY`，核验第三步与 B0/B1 只有 fake client 测试；4 道歧义题在无 key 冒烟中没有澄清（3 道拒答、1 道走摘录）。

### W3（5 天）

- [x] 记忆读写与反馈接口
- [x] FastAPI + SSE
- [x] 单页前端
- [x] 30 题全量评测与消融（W4 真机跑完，见 [W4.md](W4.md)）
- [x] report.md 与成本表（W4 生成真实报告）

验收：30 题一键重跑；B2 在正确率和引用支撑率上优于 B1；报告可复现。

W3 离线部分 2026-11-26 完成，记录见 [W3.md](W3.md)。记忆、API、SSE、前端、评测调度、judge 协议、报告聚合与当时的 82 个测试已完成；`dossier eval report` 无 key 时退出 1，拒绝写假报告。W4 已补 30 题真机、B2 优于 B1 和报告出数（见 [W4.md](W4.md)），当时「三项不能标记通过」已解除；W4 后全量测试 95 passed。W7 已补 SSE 的 Last-Event-ID 重放与可中断取消（见 [W7.md](W7.md)）。W9 已实现并评测 A4 向量通道（fastembed + bge-small-en-v1.5，检索 top-8 低于 BM25，A4 默认关闭，见 [W9.md](W9.md)）。W10 复核 union30 无增量，并用干净库复测 B2/A4：两者均 98.3%，W9 单轮 -5.0 pp 未复现；A4 默认关闭的依据改为检索层（见 [W10.md](W10.md)）。全量测试 123 passed；仓库已于 2026-11-27 公开（SSH remote，tag v0.1.0–v0.1.6 已推送）。3 分钟演示视频已补（真实操作 + 静态卡，见 [W4.md](W4.md)）。

### W4（3 天）

- [x] README 补结果与截图（2026-11-26；7 张真实浏览器截图，主评测与消融新表）
- [x] 3 分钟录屏（2:59.57，真实操作约 82 秒 + 标题/架构/结果/结尾卡，无旁白；见 [W4.md](W4.md)）
- [x] 便携验证：换目录、无 Ollama、仅 DeepSeek key 能跑（`D:\dossier-portable-check` 通过；在线语料下载只用缓存，未完整验证）
- [x] 打 tag v0.1.0（已推送）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：换目录、非可编辑安装、无 Ollama 的便携链路已通过；3 分钟演示视频已补，但真实操作约 82 秒，其余为静态卡，不是全程旁白演示；仓库已于 2026-11-27 公开；「新机器按 README 三步能跑起来」仍只验证到本机换目录安装，不含全新机器、在线语料下载和 GitHub clone。

### W5（1 天）

- [x] cx-07：回答截断被误当空结果（`max_tokens` 1600→3200，`finish_reason=length` 报错，空 normalize 回退）
- [x] cx-02 / cx-06：planner 对「两边」放行，不再只反问
- [x] cx-05：比较题补 `headings_fts` 的 `Signal handlers` / `Update handlers` 候选，并收紧比较题回答 prompt
- [x] 30 题 B2 真机复测：100.0%（60/60），四道目标题 0/1→2
- [x] 报告与文档：`eval/report_w5.md`、`eval/results/rows_w5.jsonl`、[W5.md](W5.md)、README、本文
- [x] 打 tag v0.1.1（已推送）
- [x] 引用支撑率恢复：W6 修表格列对齐，表格引用 52.9%→100.0%，整体 79.0%→84.7%（仍低于 W4 的 90.3%，见 [W6.md](W6.md)）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：四道目标题在 30 题真机复测里都到 2 分，B2 从 91.7% 到 100.0%；但引用支撑率从 90.3% 降到 79.0%，说明“正确率更高”不等于“证据质量更好”。100.0% 是 30 题、单 judge 的一次结果，不外推；W5 没有重跑 B0/B1/消融。全量测试 101 passed。

### W6（1 天）

- [x] 表格引用列对齐：`_parse_table`/`_table_mapping` 从同一 chunk 还原 `8B/70B/405B` 表头与行，映射只用于列对齐，不替代 quote
- [x] 30 题 B2 真机复测：100.0%（60/60），引用 84.7%（172/203），表格 100.0%（14/14）
- [x] 报告与文档：`eval/report_w6.md`、`eval/results/rows_w6.jsonl`、[W6.md](W6.md)、README、本文
- [x] 打 tag v0.1.2（已推送）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：表格三题保持 2 分，表格引用从 9/17 到 14/14，整体引用从 79.0% 到 84.7%；仍低于 W4 的 90.3%，31 条 weak 分布在非表格题。一次 30 题、单 judge 的运行，没有重跑 B0/B1/消融；全量测试 103 passed。

### W7（1 天）

- [x] SSE 事件编号与重放：`RunSession.publish` 锁内分配 `seq`，`subscribe(last_seq)` 原子返回重放列表与实时队列，缓冲截断时发 `snapshot + reset`
- [x] `Last-Event-ID` 接入：合法 id 且未截断时不发 snapshot，只补后续事件；非法 id、未知 run、截断或空重放退回 snapshot
- [x] 取消中断 HTTP：`RunManager.cancel` 调用 `AgentRunner.cancel()` → `LLMClient.close()` 关闭 `httpx.Client`；阻塞读失败后落成 `cancelled`，不是 `failed`
- [x] 测试：6 个新测试（重放、并发序号、截断、Last-Event-ID、非法 id、阻塞取消），全量 109 passed
- [x] 真实验证：run `run-20261126-163512-05e878` 重连补 `id 4..29`；慢 HTTP run `run-20261126-163540-ff5383` 取消 0.062 秒落成 `cancelled`
- [x] 文档与版本：`docs/W7.md`、README、本文；0.1.2→0.1.3
- [x] 打 tag v0.1.3（已推送）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：SSE 重连能从 `Last-Event-ID` 续上保留缓冲，截断时回到 snapshot；取消能在真实阻塞的 HTTP 读上立即生效；全量测试 109 passed。限制是事件缓冲只在进程内存、snapshot 不含逐条事件、没有真实浏览器断网测试、没有真实 DeepSeek 连接上的取消复测。

### W8（1 天）

- [x] `expand_quote`：把 quote 扩到所在段落，并在 900 字符上限内补前后各一个非代码段落；返回原文精确子串
- [x] `answerer._normalize` 接入 chunk 正文扩展；`ANSWER_SYSTEM` 禁止引用外限定词、元陈述与不完整数字总量
- [x] 30 题 B2 真机复测：100.0%（60/60），引用 97.9%（139/142），3 条 weak
- [x] 报告与文档：`eval/report_w8.md`、`eval/results/rows_w8.jsonl`、[W8.md](W8.md)、README、本文
- [x] 全量测试 115 passed
- [x] 打 tag v0.1.4（已推送）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：B2 正确率保持 100.0%，引用支撑率从 84.7% 到 97.9%；引用总数从 203 降到 142，不能按同粒度比较。3 条 weak 仍在（lg-01 的 900 字符上限、tp-01 的“只传标识符”、na-01 的 exactly-once 标签），没有放宽 verifier。只跑 B2，没有重跑 B0/B1/消融；单 judge、一次运行，不外推。1200 字符试验能补 lg-01，但 cx-08 掉分，已回退。

### W9（1 天）

- [x] schema v5：`chunk_embeddings`（chunk_id、model、dim、归一化 vector、norm），`put_embeddings`/`vector_search`/加权 RRF
- [x] `fastembed` + `BAAI/bge-small-en-v1.5` 本地 ONNX 后端；`index embed`、`run/resume --vector`、API/前端开关、a4 评测配置
- [x] 2,726 个 chunk 全量向量；21 道 answerable 的检索对比：BM25 body hit 0.905 / recall 0.786，纯向量 0.524/0.452，混合 0.810/0.714；候选池 @30 的 BM25 top30 为 0.905/0.881/0.684，union30 相同，向量未补任何 gold
- [x] 30 题 B2 vs A4：B2 100.0%、引用 99.3%；A4 95.0%、引用 97.2%；A4 失分集中在 cx-04/cx-07/cx-08
- [x] 澄清恢复保留 `use_vector`，不再静默退回 BM25
- [x] 报告与文档：`eval/report_w9.md`、`eval/results/rows_w9.jsonl`、[W9.md](W9.md)、README、本文
- [x] 全量测试 123 passed
- [x] 打 tag v0.1.5（已推送）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：A4 真实建索引并在 30 题上跑通，但没有正确率收益（95.0% vs B2 100.0%），引用支撑率也低 2.1 pp；检索 top-8 同样低于 BM25。A4 因此保持可选、默认关闭，不替换默认检索。union30 复核后与 BM25 top30 指标相同，未补任何 gold，不能算信号；扩候选池方向不成立。单次 30 题、单 judge，不外推；W10 复测后 A4 与 B2 同为 98.3%，单轮 -5.0 pp 未复现，检索层负结果保留。

### W10（1 天）

- [x] union30 评分改到 @30：`bm25_body_30` 与 `union30` 均为 0.905/0.881/0.684，向量新增 gold 为 0
- [x] 干净库 `data/w10_eval`：从 W9 库复制，保留 2,726 chunk/向量，清空 runs/steps/llm_calls/feedback，重置记忆 uses
- [x] B2/A4 各 30 题第二轮：B2 98.3%、引用 98.6%（137/139）；A4 98.3%、引用 97.9%（138/141）；两套都只错 cx-08
- [x] 逐题一致性：B2 29/30，cx-08 2→1；A4 28/30，cx-04/cx-07 1→2
- [x] 报告与文档：`eval/report_w10.md`、`eval/results/rows_w10.jsonl`、[W10.md](W10.md)、README、本文
- [x] 全量测试 123 passed
- [x] 打 tag v0.1.6（已推送）
- [x] 仓库公开（2026-11-27 已推送 GitHub；SSH remote）

验收：W9 的 A4 -5.0 pp 未复现，W10 的 A4 - B2 为 0.0 pp；同一配置两轮极差 B2 1.7 pp、A4 3.3 pp。A4 默认关闭的依据改为检索层——纯向量/混合 top-8 低于 BM25，union30 未补任何 gold——不再用单轮正确率。只两轮、单 judge、30 题，不外推。

## 16. 风险

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 跨语言检索召回差 | 答案缺证据 | 查询改写强制英文；评测加改写鲁棒性题；W9 已评测 A4，稠密 top-8 不如 BM25，扩候选池亦无增量，A4 保持关闭 |
| MDX 组件清洗不干净 | chunk 混入 JSX | 清洗规则 + 抽样检查 + warning 计数 |
| PDF 表格抽取错位 | 数字题答错 | find_tables + 人工核对 3 条 gold |
| judge 偏差 | 指标不可信 | 固定 rubric、抽 10 条人工复核、记录 judge 成本 |
| 单轮 30 题差异被误读 | 结论外推 | W10 两轮复测；同配置波动 1.7–3.3 pp，配置差 ≤5 pp 不单独下结论 |
| DeepSeek 限流/超时 | 评测中断 | 重试退避、并发 1、run 级断点 |
| 1M 上下文全量直塞太贵 | B0 不可比 | B0 只在 10 题子集跑，报告注明 |
| 时间不够 | 功能砍半 | 先砍记忆和前端，不砍核验与评测 |

## 17. 成本模型

单题（B2）预算：规划 1 次、重排 1 次、核验 1 次、回答 1 次、记忆 1 次，共 5 次；输入合计约 5 万 token，输出约 3 千。

按低峰价：输入 50,000 × $0.15/1M = $0.0075；输出 3,000 × $0.6/1M = $0.0018；合计约 $0.0093。

30 题 × 3 配置 ≈ $0.84；消融 4 组 × 30 题 ≈ $1.1；开发期反复调试按 5 倍算，总预算 $10，充值 ¥50 足够。

## 18. 面试讲法（5 个难点）

1. **跨语言检索**：中文问题、英文语料，直接 embedding 不稳；用查询改写 + 双路 BM25 + 重排，并给出消融数据。W9 的 A4 负结果（稠密 top-8 低于 BM25）正好解释为什么默认不用向量。
2. **claim 级引用核验**：引用不是编号，是原文摘句；程序做子串核对，模型做蕴含判断，两道关。
3. **预算感知降级**：不是超时一刀切，而是按调用数/ token/费用/墙钟四个维度，超了用现有证据答并标注。
4. **崩溃安全的幂等步骤**：step_key + LLM 请求缓存，kill 后重启不重复扣费；有自动化测试。
5. **可判定的评测**：30 题含无答案和歧义题，指标口径写死，judge 抽检，baseline 可比。

## 19. 开放问题

- A4 已在 W9 评测：纯向量 top-8 0.524、混合 0.810，均低于 BM25 body 0.905；W9 单轮 30 题 95.0% 低于 B2 100.0%，W10 复测两者同为 98.3%，正确率差未复现。默认关闭的依据改为检索层；union30 复核无增量（新增 gold 为 0），不再作为方向。
- 是否支持英文提问，v1 只保证中文。
- memory 的 lesson 自动提取容易写废话，先只存 correction 和 glossary，lesson 人工确认后再开。
- PDF 表格是否单独建索引，等数字题的错误分析。

## 20. 变更记录

| 日期 | 版本 | 改动 |
| --- | --- | --- |
| 2026-11-25 | v0.1 | 初稿，W0 定稿 |
| 2026-11-25 | v0.2 | W2 完成：状态机、预算、核验第三步、拒答/resume；回填实际实现与无 key 偏差 |
| 2026-11-26 | v0.3 | W3 离线部分：记忆、API/SSE、前端、评测调度/judge/报告；30 题真机与报告出数待 key |
| 2026-11-26 | v0.4 | W5：修 cx-07 截断、cx-02/cx-06「两边」、cx-05 比较题检索；B2 复测 100.0%，引用 79.0%，测试 101 |
| 2026-11-27 | v0.5 | W6：表格引用列对齐映射；B2 复测 100.0%，引用 84.7%，表格 100.0%，测试 103 |
| 2026-11-27 | v0.6 | W7：SSE Last-Event-ID 重放、取消关闭 HTTP 客户端；测试 109 |
| 2026-11-27 | v0.7 | W8：quote 上下文扩展与引用外限定词收紧；B2 复测 100.0%，引用 97.9%（139/142），测试 115 |
| 2026-11-27 | v0.8 | W9：A4 向量通道（schema v5、fastembed、加权 RRF）；A4 30 题 95.0% vs B2 100.0%，检索 top-8 低于 BM25，默认关闭；测试 123 |
| 2026-11-27 | v0.9 | W10：union30 复核无增量；干净库复测 B2/A4 均 98.3%，W9 单轮 -5.0 pp 未复现；测试 123 |
