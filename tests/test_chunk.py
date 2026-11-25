from dossier_agent.corpus.chunk import chunk_doc


def _doc(text, heading="H"):
    return {
        "doc_id": "src:doc.mdx",
        "source_id": "src",
        "path": "doc.mdx",
        "title": "Doc",
        "sections": [{"heading": heading, "level": 1, "text": text}],
    }


def test_chunks_respect_max_size():
    para = "word " * 400
    chunks = list(chunk_doc(_doc("\n\n".join([para] * 6))))
    assert chunks
    assert all(c["chars"] <= 2400 for c in chunks)


def test_chunk_ids_stable_and_ordered():
    doc = _doc("\n\n".join(["paragraph " * 40] * 10))
    first = [c["chunk_id"] for c in chunk_doc(doc)]
    second = [c["chunk_id"] for c in chunk_doc(doc)]
    assert first == second
    assert first[0].endswith("-000")
    assert first == sorted(first)


def test_sections_do_not_mix():
    doc = {
        "doc_id": "src:doc.mdx",
        "source_id": "src",
        "path": "doc.mdx",
        "title": "Doc",
        "sections": [
            {"heading": "A", "level": 1, "text": "alpha " * 100},
            {"heading": "B", "level": 1, "text": "beta " * 100},
        ],
    }
    chunks = list(chunk_doc(doc))
    assert {c["heading"] for c in chunks} == {"A", "B"}
