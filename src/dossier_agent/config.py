"""Runtime paths and settings.

Every derived artifact lives under data/, every fetched source under
corpus/downloads/, so a fresh clone can rebuild with two commands.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent


def _resolve_project_root() -> Path:
    """Locate the project root for both source and installed layouts.

    In a source checkout the package sits at ``<root>/src/dossier_agent`` and
    ``parents[1]`` is the project root.  A regular (non-editable) wheel puts the
    package under ``<venv>/Lib/site-packages`` instead, so fall back to the
    current directory when it looks like the project root.  The explicit
    ``DOSSIER_PROJECT_ROOT`` override is useful for launchers that run from a
    different directory.
    """
    override = os.getenv("DOSSIER_PROJECT_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    candidate = PACKAGE_DIR.parents[1]
    if (candidate / "pyproject.toml").exists():
        return candidate
    cwd = Path.cwd()
    if (cwd / "pyproject.toml").exists():
        return cwd
    return candidate


PROJECT_ROOT = _resolve_project_root()
MANIFEST_PATH = PROJECT_ROOT / "corpus" / "manifest.json"

load_dotenv(PROJECT_ROOT / ".env")


def _env_path(name: str, default: Path) -> Path:
    raw = os.getenv(name)
    return Path(raw).expanduser().resolve() if raw else default


@dataclass(frozen=True)
class Settings:
    root: Path
    data_dir: Path
    corpus_dir: Path
    raw_dir: Path
    downloads_dir: Path
    pdf_dir: Path
    db_path: Path
    files_path: Path
    docs_path: Path
    chunks_path: Path

    @property
    def manifest_path(self) -> Path:
        return MANIFEST_PATH


def get_settings() -> Settings:
    data_dir = _env_path("DOSSIER_DATA_DIR", PROJECT_ROOT / "data")
    corpus_dir = data_dir / "corpus"
    return Settings(
        root=PROJECT_ROOT,
        data_dir=data_dir,
        corpus_dir=corpus_dir,
        raw_dir=corpus_dir / "raw",
        downloads_dir=corpus_dir / "downloads",
        pdf_dir=corpus_dir / "pdf",
        db_path=data_dir / "dossier.sqlite",
        files_path=corpus_dir / "files.jsonl",
        docs_path=corpus_dir / "docs.jsonl",
        chunks_path=corpus_dir / "chunks.jsonl",
    )
