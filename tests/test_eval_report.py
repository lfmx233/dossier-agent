from dossier_agent.eval.report import aggregate, render_markdown

QUESTIONS = [
    {"id": "q1", "type": "single_doc"},
    {"id": "q2", "type": "no_answer"},
    {"id": "q3", "type": "ambiguous"},
]


def _row(config, qid, score, *, refused=False, clarified=False, cite="supported", cost=0.01, latency=100):
    return {
        "config": config,
        "question_id": qid,
        "type": next(item["type"] for item in QUESTIONS if item["id"] == qid),
        "answer": "answer",
        "mode": "agent",
        "run_id": "run-1" if config == "b2" else None,
        "claims": 1,
        "citations": [{"chunk_id": "c-1", "status": cite}],
        "system_refused": refused,
        "system_clarified": clarified,
        "refused": refused,
        "clarified": clarified,
        "score": score,
        "score_reason": "reason",
        "judge": {"model": "judge"},
        "judge_error": None,
        "error": None,
        "cost": {"calls": 1, "cost_usd": cost},
        "judge_cost": {"calls": 1, "cost_usd": 0.002},
        "latency_ms": latency,
        "warnings": [],
    }


def test_aggregate_reports_rates_and_deltas():
    rows = [
        _row("b0", "q1", 0),
        _row("b1", "q1", 1, cost=0.02, latency=200),
        _row("b1", "q2", 2, refused=True, cost=0.01),
        _row("b2", "q1", 2, cost=0.01),
        _row("b2", "q2", 2, refused=True, cost=0.01),
        _row("b2", "q3", 0, clarified=True, cite="weak", cost=0.01),
    ]
    report = aggregate(rows, QUESTIONS, ["b1", "b2"])
    assert report["configs"]["b1"]["score_mean"] == 1.5
    assert report["configs"]["b1"]["score_pct"] == 75.0
    assert report["configs"]["b2"]["refusal"]["correct"] == 1
    assert report["configs"]["b2"]["refusal"]["rate"] == 1.0
    assert report["configs"]["b2"]["clarification"]["correct"] == 1
    assert report["configs"]["b2"]["citations"]["supported"] == 2
    assert report["configs"]["b2"]["citations"]["weak"] == 1
    assert report["configs"]["b2"]["citations"]["rate"] == 2 / 3
    assert report["configs"]["b2"]["latency_ms"]["p50"] == 100
    assert any("B2 正确率" in line for line in report["conclusion"])

    markdown = render_markdown(report, rows, dataset_sha256="abc", command="dossier eval report")
    assert "# Dossier Agent 30 题评测报告" in markdown
    assert "75.0%" in markdown
    assert "100.0%（1/1）" in markdown
    assert "B1 - B2" in markdown
    assert "+33.3 pp" in markdown
    assert "+0.3 pp" not in markdown
    assert markdown.index("q3 / b2") < markdown.index("q1 / b0")
    assert "abc" in markdown


def test_single_config_conclusion_reports_observed_scores():
    rows = [_row("b2", "q1", 2), _row("b2", "q2", 2, refused=True)]
    report = aggregate(rows, QUESTIONS, ["b2"])

    assert any("只有 B2 一套配置" in line for line in report["conclusion"])
    assert any("100.0%" in line for line in report["conclusion"])
    markdown = render_markdown(report, rows)
    assert "没有同批对照" in markdown
    assert "表格类引用" in markdown


def test_a1_citation_rate_is_marked_not_applicable():
    rows = [
        _row("b2", "q1", 2),
        _row("a1", "q1", 2, cite="weak"),
    ]
    report = aggregate(rows, QUESTIONS, ["b2", "a1"])
    markdown = render_markdown(report, rows)
    assert "A1 - B2" in markdown
    assert "A1 关闭了语义核验" in markdown
    assert "这项指标对 A1 不适用" in markdown


def test_a4_is_compared_to_b2_without_calling_it_unimplemented():
    rows = [
        _row("b2", "q1", 2),
        _row("a4", "q1", 2),
        _row("b2", "q2", 2, refused=True),
        _row("a4", "q2", 1),
    ]
    report = aggregate(rows, QUESTIONS, ["b2", "a4"])
    markdown = render_markdown(report, rows)

    assert any("A4 相对 B2" in line for line in report["conclusion"])
    assert "A4 - B2" in markdown
    assert "A4 在 B2 上增加 bge-small-en-v1.5" in markdown
    assert "未实现" not in markdown
