"""Aggregate evaluation rows and render a reproducible Markdown report."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

NEWLINE = chr(10)


def aggregate(
    rows: Sequence[dict[str, Any]],
    questions: Sequence[dict[str, Any]] | None = None,
    configs: Sequence[str] | None = None,
) -> dict[str, Any]:
    question_by_id = {item["id"]: item for item in (questions or [])}
    configs = list(configs or _unique(row.get("config") for row in rows))
    report: dict[str, Any] = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "questions": len(questions or []),
        "configs": {},
        "conclusion": [],
    }
    for config in configs:
        selected = [row for row in rows if row.get("config") == config]
        judged = [row for row in selected if isinstance(row.get("score"), int)]
        scores = [row["score"] for row in judged]
        citations = [item for row in selected for item in (row.get("citations") or [])]
        supported = sum(1 for item in citations if item.get("status") == "supported")
        weak = sum(1 for item in citations if item.get("status") == "weak")
        unsupported = len(citations) - supported - weak
        refusal_rows = [
            row
            for row in selected
            if (question_by_id.get(row["question_id"]) or {}).get("type") == "no_answer"
            and row.get("refused") is not None
        ]
        clarify_rows = [
            row
            for row in selected
            if (question_by_id.get(row["question_id"]) or {}).get("type") == "ambiguous"
            and row.get("clarified") is not None
        ]
        answer_cost = sum(float((row.get("cost") or {}).get("cost_usd") or 0) for row in selected)
        judge_cost = sum(float((row.get("judge_cost") or {}).get("cost_usd") or 0) for row in selected)
        latencies = [int(row.get("latency_ms") or 0) for row in selected]
        by_type: dict[str, Any] = {}
        for row in selected:
            kind = (question_by_id.get(row["question_id"]) or {}).get("type") or row.get("type") or "unknown"
            bucket = by_type.setdefault(
                kind,
                {"n": 0, "scores": [], "citations": [], "supported": 0},
            )
            bucket["n"] += 1
            if isinstance(row.get("score"), int):
                bucket["scores"].append(row["score"])
            for item in row.get("citations") or []:
                bucket["citations"].append(item)
                if item.get("status") == "supported":
                    bucket["supported"] += 1
        for bucket in by_type.values():
            bucket["score_mean"] = _mean(bucket.pop("scores"))
            total = len(bucket.pop("citations"))
            bucket["citation_rate"] = _rate(bucket.pop("supported"), total)

        report["configs"][config] = {
            "rows": len(selected),
            "judged": len(judged),
            "errors": sum(1 for row in selected if row.get("error")),
            "judge_errors": sum(1 for row in selected if row.get("judge_error")),
            "score_mean": _mean(scores),
            "score_pct": _ratio_pct(_mean(scores), 2),
            "citations": {
                "total": len(citations),
                "supported": supported,
                "weak": weak,
                "unsupported": unsupported,
                "rate": _rate(supported, len(citations)),
                "literal_rate": _rate(supported + weak, len(citations)),
            },
            "refusal": {
                "correct": sum(1 for row in refusal_rows if row.get("refused")),
                "total": len(refusal_rows),
                "rate": _rate(sum(1 for row in refusal_rows if row.get("refused")), len(refusal_rows)),
            },
            "clarification": {
                "correct": sum(1 for row in clarify_rows if row.get("clarified")),
                "total": len(clarify_rows),
                "rate": _rate(sum(1 for row in clarify_rows if row.get("clarified")), len(clarify_rows)),
            },
            "cost": {
                "answer_usd": answer_cost,
                "judge_usd": judge_cost,
                "total_usd": answer_cost + judge_cost,
                "per_question_usd": (answer_cost + judge_cost) / len(selected) if selected else None,
            },
            "latency_ms": {
                "p50": _percentile(latencies, 50),
                "p95": _percentile(latencies, 95),
            },
            "by_type": by_type,
            "judge_models": sorted(
                {str((row.get("judge") or {}).get("model")) for row in judged if (row.get("judge") or {}).get("model")}
            ),
        }
    report["conclusion"] = _conclusions(report["configs"])
    return report


def render_markdown(
    report: dict[str, Any],
    rows: Sequence[dict[str, Any]],
    *,
    title: str = "Dossier Agent 30 题评测报告",
    command: str = "",
    rows_path: str = "",
    dataset_sha256: str = "",
    max_failures: int = 10,
) -> str:
    configs = report["configs"]
    lines = [
        f"# {title}",
        "",
        f"- 生成时间：{report.get('generated_at', '')}",
        f"- 题目数：{report.get('questions', 0)}",
        f"- 配置：{', '.join(configs)}",
        f"- 数据集 SHA256：{dataset_sha256 or 'n/a'}",
        f"- 原始结果：{rows_path or 'n/a'}",
    ]
    if command:
        lines.append(f"- 复现命令：{command}")
    lines += [
        "",
        "## 总表",
        "",
        "| 配置 | 题数 | 正确率 | 引用支撑率 | 无答案拒答 | 歧义澄清 | 单题成本 | p50 | p95 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for config in configs:
        item = configs[config]
        lines.append(
            "| {config} | {rows} | {score} | {cite} | {refuse} | {clarify} | {cost} | {p50} | {p95} |".format(
                config=config,
                rows=item["rows"],
                score=_fmt_score(item),
                cite=_fmt_rate(item["citations"]["rate"], item["citations"]["supported"], item["citations"]["total"]),
                refuse=_fmt_rate(item["refusal"]["rate"], item["refusal"]["correct"], item["refusal"]["total"]),
                clarify=_fmt_rate(
                    item["clarification"]["rate"],
                    item["clarification"]["correct"],
                    item["clarification"]["total"],
                ),
                cost=_fmt_usd(item["cost"]["per_question_usd"]),
                p50=_fmt_ms(item["latency_ms"]["p50"]),
                p95=_fmt_ms(item["latency_ms"]["p95"]),
            )
        )
    lines += ["", "## 结论", ""]
    lines += [f"- {item}" for item in report.get("conclusion") or ["没有足够的分数计算结论。"]]

    lines += ["", "## 与 B1 / B2 的差值", ""]
    lines += _delta_table(configs)
    lines += [
        "",
        "注：B1 的引用只做字面核验，B2 做字面加语义核验；引用支撑率差值不可直接比较。",
    ]
    lines += ["", "## 分类", ""]
    lines += _type_table(configs)
    lines += ["", f"## 失败案例（最多 {max_failures} 条）", ""]
    lines += _failures(rows, max_failures)
    lines += ["", "## 成本", ""]
    lines += _cost_table(configs)
    lines += [
        "",
        "## 口径与限制",
        "",
        "- 正确率是固定 rubric judge 的 0/1/2 分均值；不是人工事实核查。",
        "- 引用支撑率只统计 status=supported 的引用；weak 是仅通过字面核验、未通过语义核验的引用。",
        "- 引用状态来自 claim 级判定，再复制给该 claim 的每条引用；一条 claim 附多条 quote 时，不能据此判断每条 quote 都独立支持。",
        "- 表格类引用常是表格行片段；verifier 会用同一 chunk 重建的列映射辅助列对齐，但映射不替代 quote 本身，表格引用仍要结合原文看。",
    ]
    if "a1" in configs:
        lines.append(
            "- A1 关闭了语义核验，所有引用都停在 weak，表中引用支撑率 0.0% 不代表引用都错；"
            "这项指标对 A1 不适用，判断 A1 只看正确率。"
        )
    lines += [
        "- 无答案拒答率的分母是 5 道 no_answer 题；歧义澄清率的分母是 4 道 ambiguous 题。",
        "- p50/p95 是 Agent/基线的答题墙钟，不含 judge 调用；judge 成本单列。",
        "- 30 题样本小，配置间差值只描述这批题，不构成统计显著性结论。",
        "- 评测固定 write_memory=False，避免一次评测把 30 条会话摘要写进长期记忆并改变后续题目的输入。",
    ]
    if "a4" in configs:
        lines.append(
            "- A4 在 B2 上增加 bge-small-en-v1.5 稠密通道（每道题用 en_query 编码），"
            "与 BM25 按 0.5 权重做加权 RRF；模型与索引版本见运行记录。"
        )
    return NEWLINE.join(lines) + NEWLINE


def _conclusions(configs: dict[str, Any]) -> list[str]:
    out = []
    b1 = configs.get("b1")
    b2 = configs.get("b2")
    if b1 and b2 and b1.get("score_pct") is not None and b2.get("score_pct") is not None:
        delta = b2["score_pct"] - b1["score_pct"]
        out.append(
            f"B2 正确率 {b2['score_pct']:.1f}%，B1 {b1['score_pct']:.1f}%，差值 {delta:+.1f} 个百分点。"
        )
        c1 = b1["citations"]["rate"]
        c2 = b2["citations"]["rate"]
        if c1 is not None and c2 is not None:
            out.append(
                f"B2 引用支撑率 {c2:.1%}，B1 {c1:.1%}，差值 {(c2 - c1) * 100:+.1f} 个百分点；"
                "B1 只做字面核验，B2 做字面加语义核验，两者口径不同，不能直接比较。"
            )
    for name in ("a1", "a2", "a3", "a4"):
        item = configs.get(name)
        if b2 and item and item.get("score_pct") is not None and b2.get("score_pct") is not None:
            delta = item["score_pct"] - b2["score_pct"]
            out.append(f"{name.upper()} 相对 B2 正确率差值 {delta:+.1f} 个百分点。")
    if not out and configs:
        name, item = next(iter(configs.items()))
        if item.get("judged"):
            cite = item["citations"]["rate"]
            cite_text = f"{cite:.1%}" if cite is not None else "n/a"
            out.append(
                f"本次只有 {name.upper()} 一套配置：正确率 {item['score_pct']:.1f}%，"
                f"引用支撑率 {cite_text}；没有同批对照，无法计算配置差值。"
            )
    if not out:
        out.append("没有 judge 分数，无法比较配置。")
    return out


def _delta_table(configs: dict[str, Any]) -> list[str]:
    lines = [
        "| 对比 | 正确率差值 | 引用支撑率差值 | 单题成本差值 |",
        "| --- | ---: | ---: | ---: |",
    ]
    base = configs.get("b2")
    if base is None:
        return lines + ["| n/a | n/a | n/a | n/a |"]
    for name in ("b1", "a1", "a2", "a3", "a4"):
        item = configs.get(name)
        if item is None:
            continue
        score_delta = _diff(item.get("score_pct"), base.get("score_pct"))
        cite_delta = _diff(item["citations"]["rate"], base["citations"]["rate"])
        # rates are fractions; the table reports percentage points.
        if cite_delta is not None:
            cite_delta *= 100
        cost_delta = _diff(item["cost"]["per_question_usd"], base["cost"]["per_question_usd"])
        lines.append(
            f"| {name.upper()} - B2 | {_fmt_pp(score_delta)} | {_fmt_pp(cite_delta)} | {_fmt_usd(cost_delta)} |"
        )
    return lines


def _type_table(configs: dict[str, Any]) -> list[str]:
    lines = [
        "| 配置 | 类型 | 题数 | 正确率 | 引用支撑率 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for config, item in configs.items():
        for kind, bucket in sorted(item.get("by_type", {}).items()):
            lines.append(
                f"| {config} | {kind} | {bucket['n']} | {_fmt_score(bucket)} | {_fmt_rate(bucket.get('citation_rate'), None, None)} |"
            )
    return lines


def _failures(rows: Sequence[dict[str, Any]], limit: int) -> list[str]:
    bad = [
        row
        for row in rows
        if row.get("error") or row.get("judge_error") or (isinstance(row.get("score"), int) and row["score"] < 2)
    ]
    # B2 first; among ablations show the memory-off run before the narrower
    # verification/rerank switches, because its failures explain the largest gap.
    priority = {"b2": 0, "a4": 1, "a3": 2, "a2": 3, "a1": 4, "b1": 5, "b0": 6}
    bad.sort(
        key=lambda row: (
            priority.get(str(row.get("config") or ""), 9),
            row.get("score") if isinstance(row.get("score"), int) else -1,
            str(row.get("question_id") or ""),
        )
    )
    if not bad:
        return ["没有低于 2 分的样本。"]
    lines = []
    for row in bad[:limit]:
        score = row.get("score") if isinstance(row.get("score"), int) else "n/a"
        reason = row.get("score_reason") or row.get("judge_error") or row.get("error") or ""
        answer = " ".join(str(row.get("answer") or "").split())
        if len(answer) > 240:
            answer = answer[:240] + "…"
        lines += [
            f"### {row.get('question_id')} / {row.get('config')} / score={score}",
            "",
            f"- 问题：{_one_line(row.get('question'))}",
            f"- 判定：{_one_line(reason)}",
            f"- 回答：{answer or '（空）'}",
        ]
        if row.get("run_id"):
            lines.append(f"- trace：dossier show {row['run_id']}")
        lines.append("")
    return lines


def _cost_table(configs: dict[str, Any]) -> list[str]:
    lines = [
        "| 配置 | 答题成本 | judge 成本 | 合计 | 单题合计 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for config, item in configs.items():
        cost = item["cost"]
        lines.append(
            f"| {config} | {_fmt_usd(cost['answer_usd'])} | {_fmt_usd(cost['judge_usd'])} |"
            f" {_fmt_usd(cost['total_usd'])} | {_fmt_usd(cost['per_question_usd'])} |"
        )
    return lines


def _unique(values: Iterable[Any]) -> list[Any]:
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _ratio_pct(value: float | None, denominator: float) -> float | None:
    return value / denominator * 100 if value is not None and denominator else None


def _percentile(values: Sequence[int], pct: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * pct / 100
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    return round(ordered[low] + (ordered[high] - ordered[low]) * (rank - low))


def _diff(left: float | None, right: float | None) -> float | None:
    return left - right if left is not None and right is not None else None


def _fmt_score(item: dict[str, Any]) -> str:
    mean = item.get("score_mean")
    pct = item.get("score_pct")
    if mean is None:
        return "n/a"
    if pct is None:
        pct = mean / 2 * 100
    return f"{mean:.2f}/2（{pct:.1f}%）"


def _fmt_rate(rate: float | None, numerator: int | None, denominator: int | None) -> str:
    if rate is None:
        return "n/a"
    if numerator is not None and denominator is not None:
        return f"{rate:.1%}（{numerator}/{denominator}）"
    return f"{rate:.1%}"


def _fmt_usd(value: float | None) -> str:
    return "n/a" if value is None else "$" + f"{value:.4f}"


def _fmt_ms(value: float | None) -> str:
    return "n/a" if value is None else f"{value / 1000:.1f}s"


def _fmt_pp(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.1f} pp"


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split()).replace("|", "/")
