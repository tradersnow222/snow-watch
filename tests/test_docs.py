from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_docs_avoid_em_dashes():
    for name in ("README.md", "AGENTS.md"):
        text = (ROOT / name).read_text()
        assert "\u2014" not in text
        assert "\u2013" not in text
