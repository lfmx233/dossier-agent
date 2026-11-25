"""Download pinned sources and record per-file checksums.

Sources are pinned twice: the manifest names a commit, and every fetched
file is hashed into data/corpus/files.jsonl. File lists come from the
GitHub tree API and content from raw.githubusercontent.com, which is much
smaller than cloning a docs repo full of images.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from ..config import Settings, get_settings

USER_AGENT = "dossier-agent/0.1 (+corpus fetcher)"
GITHUB_API = "https://api.github.com"
CHUNK = 1 << 20
WORKERS = 8
# raw.githubusercontent.com is unreachable from some networks (including the
# one this corpus was first built on); the mirror is tried first and the
# checksum recorded per file makes the provenance independent of the mirror.
RAW_MIRRORS = [
    os.getenv("DOSSIER_RAW_MIRROR", "https://ghproxy.net/https://raw.githubusercontent.com"),
    "https://raw.githubusercontent.com",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _client() -> httpx.Client:
    return httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(60.0, connect=20.0),
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
    )


def _get(client: httpx.Client, url: str, attempts: int = 4) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url)
            response.raise_for_status()
            return response
        except Exception as exc:  # noqa: BLE001 - network flakiness is expected
            last = exc
            if attempt < attempts:
                time.sleep(1.5 * attempt)
    raise RuntimeError(f"GET failed after {attempts} attempts: {url}: {last}")


def _download(url: str, dest: Path, retries: int = 4, timeout: float = 180.0) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with httpx.stream(
                "GET", url, follow_redirects=True, timeout=timeout, headers={"User-Agent": USER_AGENT}
            ) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as fh:
                    for block in resp.iter_bytes(CHUNK):
                        fh.write(block)
            tmp.replace(dest)
            return
        except Exception as exc:  # noqa: BLE001 - retried below
            last = exc
            tmp.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(2 * attempt)
    raise RuntimeError(f"download failed after {retries} attempts: {url}: {last}")


def _matches(relpath: str, prefixes: list[str], patterns: list[str]) -> bool:
    if not any(relpath == p or relpath.startswith(p.rstrip("/") + "/") for p in prefixes):
        return False
    return any(fnmatch.fnmatch(relpath, pat) for pat in patterns)


def list_repo_files(
    client: httpx.Client, source: dict[str, Any], settings: Settings, force: bool = False
) -> list[dict[str, Any]]:
    cache = settings.downloads_dir / f"tree-{source['id']}.json"
    if cache.exists() and not force:
        return json.loads(cache.read_text(encoding="utf-8"))

    url = f"{GITHUB_API}/repos/{source['repo']}/git/trees/{source['commit']}?recursive=1"
    payload = _get(client, url).json()
    if payload.get("truncated"):
        raise RuntimeError(f"{source['id']}: tree listing truncated; fetch the repo with git instead")
    files = [
        {"path": item["path"], "size": item.get("size", 0)}
        for item in payload.get("tree", [])
        if item.get("type") == "blob"
    ]
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(files, ensure_ascii=False), encoding="utf-8")
    return files


def _fetch_one(
    client: httpx.Client, source: dict[str, Any], item: dict[str, Any], settings: Settings
) -> dict[str, Any]:
    relpath = item["path"]
    dest = settings.raw_dir / source["id"] / relpath
    if not (dest.exists() and dest.stat().st_size == item["size"]):
        last: Exception | None = None
        for attempt in range(1, 4):
            url = RAW_MIRRORS[(attempt - 1) % len(RAW_MIRRORS)] + (
                f"/{source['repo']}/{source['commit']}/{quote(relpath)}"
            )
            try:
                response = _get(client, url, attempts=1)
                if len(response.content) != item["size"]:
                    raise RuntimeError(
                        f"size mismatch for {relpath}: got {len(response.content)}, want {item['size']}"
                    )
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(response.content)
                break
            except Exception as exc:  # noqa: BLE001 - retried below
                last = exc
                if attempt < 3:
                    time.sleep(1.0 * attempt)
        else:
            raise RuntimeError(f"raw download failed: {relpath}: {last}")
    return {
        "source_id": source["id"],
        "path": relpath,
        "bytes": dest.stat().st_size,
        "sha256": sha256_file(dest),
        "title": source.get("title", source["id"]),
    }


def fetch_github(source: dict[str, Any], settings: Settings, force: bool = False) -> list[dict[str, Any]]:
    prefixes = source.get("paths", [])
    patterns = source.get("include", ["**/*.mdx"])
    with _client() as client:
        listing = list_repo_files(client, source, settings, force=force)
        selected = [item for item in listing if _matches(item["path"], prefixes, patterns)]
        if not selected:
            raise RuntimeError(f"{source['id']}: no files matched {prefixes} {patterns}")
        rows: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = {pool.submit(_fetch_one, client, source, item, settings): item for item in selected}
            for future in as_completed(futures):
                rows.append(future.result())
    rows.sort(key=lambda row: row["path"])
    expected = source.get("expected_files")
    if expected is not None and len(rows) != expected:
        raise RuntimeError(f"{source['id']}: expected {expected} files, fetched {len(rows)}")
    expected_bytes = source.get("expected_bytes")
    total = sum(row["bytes"] for row in rows)
    if expected_bytes is not None and total != expected_bytes:
        raise RuntimeError(f"{source['id']}: expected {expected_bytes} bytes, fetched {total}")
    return rows


def fetch_pdf(source: dict[str, Any], settings: Settings, force: bool = False) -> list[dict[str, Any]]:
    import fitz

    source_id = source["id"]
    dest = settings.pdf_dir / f"{source_id}.pdf"
    if force:
        dest.unlink(missing_ok=True)
    _download(source["url"], dest)
    with fitz.open(dest) as doc:
        pages = doc.page_count
        chars = sum(len(page.get_text("text")) for page in doc)
    expected_pages = source.get("expected_pages")
    if expected_pages is not None and pages != expected_pages:
        raise RuntimeError(f"{source_id}: expected {expected_pages} pages, got {pages}")
    return [
        {
            "source_id": source_id,
            "path": f"pdf/{dest.name}",
            "bytes": dest.stat().st_size,
            "sha256": sha256_file(dest),
            "pages": pages,
            "chars": chars,
            "title": source.get("title", source_id),
        }
    ]


def fetch_all(force: bool = False) -> list[dict[str, Any]]:
    settings = get_settings()
    manifest = json.loads(settings.manifest_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for source in manifest["sources"]:
        if source["kind"] == "github":
            fetched = fetch_github(source, settings, force=force)
        elif source["kind"] == "pdf":
            fetched = fetch_pdf(source, settings, force=force)
        else:
            raise ValueError(f"unknown source kind: {source['kind']}")
        print(f"[fetch] {source['id']}: {len(fetched)} file(s), {sum(r['bytes'] for r in fetched):,} bytes")
        rows.extend(fetched)

    settings.files_path.parent.mkdir(parents=True, exist_ok=True)
    with settings.files_path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")

    for source in manifest["sources"]:
        mine = [r for r in rows if r["source_id"] == source["id"]]
        source["fetched_files"] = len(mine)
        source["fetched_bytes"] = sum(r["bytes"] for r in mine)
    manifest["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    settings.manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[fetch] total {len(rows)} files, {sum(r['bytes'] for r in rows):,} bytes")
    return rows
