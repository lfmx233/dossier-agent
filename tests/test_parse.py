from dossier_agent.corpus.parse import _clean_text, split_sections

FENCE = chr(96) * 3


def test_clean_removes_imports_and_jsx():
    raw = "\n".join([
        "---",
        "title: Persistence",
        "---",
        "import { Callout } from nextra/components;",
        "",
        "# Persistence",
        "",
        "<Callout type=info>Checkpoints save state.</Callout>",
        "",
        "See [the guide](/docs/guide) for details.",
    ])
    cleaned = _clean_text(raw)
    assert "import" not in cleaned
    assert "Callout" not in cleaned
    assert "Checkpoints save state." in cleaned
    assert "the guide" in cleaned
    assert "/docs/guide" not in cleaned


def test_code_fence_is_preserved():
    raw = "\n".join([
        "# Title",
        "",
        "Text before.",
        "",
        FENCE + "python",
        "import os",
        "print(os.getcwd())",
        FENCE,
        "",
        "Text after.",
    ])
    cleaned = _clean_text(raw)
    assert "import os" in cleaned
    assert "print(os.getcwd())" in cleaned


def test_headings_stack():
    text = "# A\nalpha\n## B\nbeta\n### C\ngamma\n## D\ndelta\n"
    sections = split_sections(text)
    headings = [s["heading"] for s in sections]
    assert headings == ["A", "A > B", "A > B > C", "A > D"]
    assert sections[2]["text"] == "gamma"
