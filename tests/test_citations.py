from dossier_agent.citations import (
    best_quote,
    bind_claims,
    check_citation,
    expand_quote,
    extractive_answer,
    is_literal,
    normalize_text,
)


def _chunk(chunk_id="c1", text=None, heading="Durability modes"):
    return {
        "chunk_id": chunk_id,
        "doc_id": "d1",
        "source_id": "langgraph",
        "path": "checkpointers.mdx",
        "title": "Checkpointers",
        "page": None,
        "heading": heading,
        "text": text
        or (
            "LangGraph supports three durability modes: exit, async, and sync. "
            "Each mode decides when a checkpoint is written."
        ),
        "chars": 130,
        "tokens_est": 33,
        "ordinal": 0,
    }


def test_normalize_ignores_case_punctuation_and_space():
    assert normalize_text("  The **Sync** Mode! ") == "the sync mode"
    assert normalize_text("exit — async") == "exit async"


def test_literal_quote_passes_after_normalisation():
    chunk = _chunk()
    quote = "LangGraph supports three durability modes: exit, async, and sync."
    assert is_literal(quote, chunk["text"])


def test_reworded_quote_fails():
    chunk = _chunk()
    assert not is_literal("LangGraph has three durability modes.", chunk["text"])


def test_short_quote_fails():
    chunk = _chunk()
    assert not is_literal("sync", chunk["text"])


def test_missing_chunk_fails():
    check = check_citation("nope", "a sufficiently long quote from nowhere", {"c1": _chunk()})
    assert check.status == "unsupported"
    assert "证据池" in check.reason


def test_bind_claims_keeps_good_and_drops_bad():
    chunk = _chunk()
    good_quote = "LangGraph supports three durability modes: exit, async, and sync."
    claims = [
        {"text": "three modes", "citations": [{"chunk_id": "c1", "quote": good_quote}]},
        {
            "text": "four modes",
            "citations": [{"chunk_id": "c1", "quote": "LangGraph supports four durability modes."}],
        },
    ]
    kept, dropped = bind_claims(claims, {"c1": chunk})
    assert len(kept) == 1
    assert len(dropped) == 1
    assert "子串" in dropped[0].reason


def test_best_quote_is_exact_substring_and_prefers_query_terms():
    chunk = _chunk()
    quote = best_quote(chunk["text"], "durability modes exit async sync")
    assert quote in chunk["text"]
    assert "durability modes" in quote.lower()


def test_extractive_answer_cites_only_evidence_chunks():
    chunk = _chunk()
    other = _chunk("c2", text="A checkpoint is written before the next step begins.")
    result = extractive_answer("durability modes", [chunk, other])
    assert result["mode"] == "extractive"
    assert len(result["citations"]) == 2
    assert [item["n"] for item in result["citations"]] == [1, 2]
    for citation in result["citations"]:
        source = chunk if citation["chunk_id"] == "c1" else other
        assert citation["quote"] in source["text"]


def test_expand_quote_includes_platform_marker():
    text = (
        "The Python default is 25 super-steps.\n\n"
        ":::js\nThe JavaScript default is 25 super-steps.\n:::"
    )
    quote = "The JavaScript default is 25 super-steps."
    expanded = expand_quote(text, quote)
    assert ":::js" in expanded
    assert quote in expanded
    assert expanded in text


def test_expand_quote_includes_list_lead_in():
    text = (
        "The Workflow Execution is terminated when the Event History:\n\n"
        "- exceeds 51,200 Events.\n- contains more than 2,000 Updates."
    )
    quote = "- exceeds 51,200 Events."
    expanded = expand_quote(text, quote)
    assert "terminated when the Event History" in expanded
    assert quote in expanded


def test_expand_quote_crosses_code_block_to_consequence():
    text = (
        "A retry re-runs the entire node function from the start.\n\n"
        "~~~python\nretry()\n~~~\n\n"
        "Application code must make those effects idempotent."
    )
    quote = "A retry re-runs the entire node function from the start."
    expanded = expand_quote(text, quote)
    assert "idempotent" in expanded
    assert quote in expanded


def test_expand_quote_returns_unknown_quote_unchanged():
    assert expand_quote("Some source text.", "not in the source") == "not in the source"


def test_expand_quote_respects_max_chars():
    text = ("alpha " * 200) + "THE QUOTE" + (" omega" * 200)
    expanded = expand_quote(text, "THE QUOTE", max_chars=80)
    assert "THE QUOTE" in expanded
    assert len(expanded) <= 80


def test_extractive_answer_without_chunks_refuses():
    result = extractive_answer("anything", [])
    assert result["citations"] == []
    assert "没有找到" in result["answer"]
