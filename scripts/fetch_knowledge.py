"""Download a few public UC documents, chunk them, and record provenance.

Raw downloads and the full chunk file go to data/knowledge/raw/ (git-ignored). Committed outputs:
- data/knowledge/manifest.json: source URL, title, retrieval date, SHA-256, page/chunk counts
- data/knowledge/fixtures/chunks.jsonl: a small keyword-selected subset of real chunks for tests

Every chunk keeps doc_id, doc_title, source_url, page (PDF) or section (HTML), and retrieved_on.
Nothing here is invented: if a download fails the source is recorded as failed and skipped.

Usage: python scripts/fetch_knowledge.py [--max-afr-pages 40]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx
import pymupdf

ROOT = Path(__file__).resolve().parent.parent
KNOWLEDGE = ROOT / "data" / "knowledge"
RAW = KNOWLEDGE / "raw"
USER_AGENT = "UniFinOps-academic-prototype/0.1 (public document fetch for research)"

AFR_INDEX = "https://www.ucop.edu/uc-controller/financial-reports/annual-financial-reports.html"
SOURCES: list[dict[str, Any]] = [
    {
        "doc_id": "bfb-bus-43",
        "title": "BFB-BUS-43 Purchases of Goods and Services; Supply Chain Management",
        "url": "https://policy.ucop.edu/doc/3220485/BFB-BUS-43",
        "kind": "pdf",
    },
    {
        "doc_id": "ucop-bus-43-news",
        "title": "UCOP Procurement news: BUS-43 is live, here's what changed",
        "url": "https://procurement.ucop.edu/news/bus-43-live-heres-what-changed",
        "kind": "html",
    },
    {
        "doc_id": "ucop-procurement-home",
        "title": "UCOP Procurement Services home page",
        "url": "https://procurement.ucop.edu",
        "kind": "html",
    },
    {
        "doc_id": "uc-afr-2024-25",
        "title": "University of California Annual Financial Report 2024-25",
        "url": AFR_INDEX.rsplit("/", 1)[0]
        + "/systemwide-reports/annual-financial-reports/24-25/annual-financial-report-2025.pdf",
        "kind": "pdf",
    },
]

# Regex patterns that pick policy-relevant passages for the committed test fixtures.
FIXTURE_PATTERNS: list[tuple[str, str, int]] = [
    ("bfb-bus-43", r"\$\s?\d[\d,]{3,}", 10),
    ("bfb-bus-43", r"sole.source", 4),
    ("bfb-bus-43", r"competitive(ly)? (bid|solicit|quot|sourc)", 8),
    ("bfb-bus-43", r"split", 3),
    ("bfb-bus-43", r"low.value", 3),
    ("bfb-bus-43", r"small business", 3),
    ("bfb-bus-43", r"restrict", 3),
    ("bfb-bus-43", r"payment", 3),
    ("bfb-bus-43", r"take precedence over the requirements in BUS-43", 2),  # Part 1 A.3
    ("ucop-bus-43-news", r"threshold|competitive|bid|federal", 6),
    ("uc-afr-2024-25", r"restricted", 3),
    ("uc-afr-2024-25", r"contracts? and grants", 3),
    ("uc-afr-2024-25", r"auxiliary", 2),
]
CHUNK_CHARS = 900
OVERLAP_CHARS = 120


def clean(text: str) -> str:
    text = text.replace("�", "-").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def split_text(text: str) -> list[str]:
    """Paragraph-aware chunks of about CHUNK_CHARS with a small overlap."""
    paragraphs = [
        p.strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z0-9][^\n]{0,80}\n)", text) if p.strip()
    ]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        if len(current) + len(para) + 1 <= CHUNK_CHARS:
            current = f"{current}\n{para}".strip()
            continue
        if current:
            chunks.append(current)
        while len(para) > CHUNK_CHARS:
            chunks.append(para[:CHUNK_CHARS])
            para = para[CHUNK_CHARS - OVERLAP_CHARS :]
        current = (chunks[-1][-OVERLAP_CHARS:] + "\n" + para) if chunks else para
    if current:
        chunks.append(current)
    return [c for c in chunks if len(c) >= 80]


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "nav", "header", "footer", "noscript", "svg", "form"}

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[tuple[str, list[str]]] = [("Introduction", [])]
        self._skip = 0
        self._heading: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        elif tag in {"h1", "h2", "h3"} and not self._skip:
            self._heading = ""

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in {"h1", "h2", "h3"} and self._heading is not None:
            title = self._heading.strip()
            if title:
                self.sections.append((title, []))
            self._heading = None
        elif tag in {"p", "li", "div", "br", "tr"} and not self._skip:
            self.sections[-1][1].append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._heading is not None:
            self._heading += data
        else:
            self.sections[-1][1].append(data)


def chunk_pdf(
    data: bytes, source: dict[str, Any], retrieved_on: str, max_pages: int | None
) -> tuple[list[dict[str, Any]], int]:
    doc = pymupdf.open(stream=data, filetype="pdf")
    pages = doc.page_count if max_pages is None else min(doc.page_count, max_pages)
    chunks: list[dict[str, Any]] = []
    for page_index in range(pages):
        text = clean(doc[page_index].get_text())
        for n, part in enumerate(split_text(text), start=1):
            chunks.append(_chunk(source, retrieved_on, part, page=page_index + 1, n=n))
    return chunks, doc.page_count


def chunk_html(html: str, source: dict[str, Any], retrieved_on: str) -> list[dict[str, Any]]:
    parser = _TextExtractor()
    parser.feed(html)
    chunks: list[dict[str, Any]] = []
    for s_index, (heading, parts) in enumerate(parser.sections, start=1):
        text = clean("".join(parts))
        for n, part in enumerate(split_text(text), start=1):
            chunks.append(_chunk(source, retrieved_on, part, section=heading, n=n, s_index=s_index))
    return chunks


def _chunk(
    source: dict[str, Any],
    retrieved_on: str,
    text: str,
    n: int,
    page: int | None = None,
    section: str | None = None,
    s_index: int | None = None,
) -> dict[str, Any]:
    locator = f"p{page}" if page is not None else f"s{s_index}"
    return {
        "chunk_id": f"{source['doc_id']}:{locator}:c{n}",
        "doc_id": source["doc_id"],
        "doc_title": source["title"],
        "source_url": source["url"],
        "page": page,
        "section": section,
        "retrieved_on": retrieved_on,
        "text": text,
        "synthetic": False,
    }


def select_fixtures(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chosen: dict[str, dict[str, Any]] = {}
    for doc_id, pattern, cap in FIXTURE_PATTERNS:
        regex = re.compile(pattern, re.IGNORECASE)
        hits = [
            c
            for c in chunks
            if c["doc_id"] == doc_id and regex.search(c["text"]) and c["chunk_id"] not in chosen
        ]
        for c in hits[:cap]:
            chosen[c["chunk_id"]] = c
    return sorted(chosen.values(), key=lambda c: c["chunk_id"])


def write_fixtures(fixtures: list[dict[str, Any]]) -> None:
    path = KNOWLEDGE / "fixtures" / "chunks.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in fixtures:
            handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    print(f"fixtures written: {len(fixtures)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-afr-pages", type=int, default=40)
    parser.add_argument(
        "--offline", action="store_true", help="re-select fixtures from raw/chunks.jsonl only"
    )
    args = parser.parse_args()
    if args.offline:
        chunks = [json.loads(line) for line in (RAW / "chunks.jsonl").open(encoding="utf-8")]
        fixtures = select_fixtures(chunks)
        write_fixtures(fixtures)
        manifest_path = KNOWLEDGE / "manifest.json"
        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        saved["fixture_chunks"] = len(fixtures)
        manifest_path.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
        return 0
    RAW.mkdir(parents=True, exist_ok=True)
    (KNOWLEDGE / "fixtures").mkdir(parents=True, exist_ok=True)
    retrieved_on = dt.date.today().isoformat()
    manifest: dict[str, Any] = {
        "notice": "Public UC documents used as a reference/knowledge layer only. UniFinOps is not "
        "affiliated with or endorsed by the University of California.",
        "sources": [],
    }
    all_chunks: list[dict[str, Any]] = []
    with httpx.Client(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=90
    ) as client:
        for source in SOURCES:
            entry: dict[str, Any] = {k: source[k] for k in ("doc_id", "title", "url", "kind")}
            entry["retrieved_on"] = retrieved_on
            try:
                response = client.get(source["url"])
                response.raise_for_status()
            except httpx.HTTPError as exc:
                entry.update({"status": "failed", "error": type(exc).__name__})
                manifest["sources"].append(entry)
                print(f"FAILED {source['url']}: {exc}", file=sys.stderr)
                continue
            data = response.content
            suffix = ".pdf" if source["kind"] == "pdf" else ".html"
            (RAW / f"{source['doc_id']}{suffix}").write_bytes(data)
            if source["kind"] == "pdf":
                max_pages = args.max_afr_pages if source["doc_id"].startswith("uc-afr") else None
                chunks, page_count = chunk_pdf(data, source, retrieved_on, max_pages)
                entry["page_count"] = page_count
                entry["pages_chunked"] = (
                    page_count if max_pages is None else min(page_count, max_pages)
                )
            else:
                chunks = chunk_html(response.text, source, retrieved_on)
            entry.update({"status": "ok", "sha256": hashlib.sha256(data).hexdigest(),
                          "bytes": len(data), "chunk_count": len(chunks)})  # fmt: skip
            manifest["sources"].append(entry)
            all_chunks += chunks
            print(f"ok {source['doc_id']}: {len(chunks)} chunks")

    with (RAW / "chunks.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in all_chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    fixtures = select_fixtures(all_chunks)
    write_fixtures(fixtures)
    manifest["total_chunks"] = len(all_chunks)
    manifest["fixture_chunks"] = len(fixtures)
    (KNOWLEDGE / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"total chunks {len(all_chunks)}, fixtures {len(fixtures)}")
    return 0 if all(s["status"] == "ok" for s in manifest["sources"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
