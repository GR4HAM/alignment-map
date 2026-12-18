"""Private source archive, section index and resumable maintenance state."""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
import subprocess
import html as html_lib
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from .config import STAGING_DIR
from .models import CandidateSource

LIBRARY = STAGING_DIR / "library"
TOPICS = {"scalable-oversight", "mechanistic-interpretability"}


def digest(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


def key(source: CandidateSource) -> str:
    return "arxiv:" + source.arxiv_id if source.arxiv_id else source.source_url.rstrip("/")


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Section:
    label: str
    heading: str
    text: str


@dataclass
class Document:
    source: CandidateSource
    url: str
    sha: str
    fetched: str
    method: str
    sections: list[Section]
    warnings: list[str]
    visual: bool

    @property
    def status(self):
        if self.method == "abstract":
            return "abstract_only"
        return "partial" if self.warnings else "full_text"


class Article(HTMLParser):
    """Keep heading boundaries, caption text, table cells and reference destinations."""
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = []
        self.ids = set()
        self.references = {}
        self.visual = False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if attr.get("id"):
            self.ids.add(attr["id"])
        if tag in {"head", "nav", "script", "style", "annotation", "noscript"}:
            self.skip.append(tag)
        if self.skip:
            return
        if tag == "a":
            ref = attr.get("href") or ""
            if ref.startswith("#") and re.match(r"#(?:A\d|S\d|app|sec|fig|tab)", ref, re.I):
                self.references[ref[1:]] = attr.get("title") or ref
        if tag in {"img", "object", "svg", "canvas"}:
            self.visual = True
        if re.fullmatch("h[1-6]", tag):
            self.parts.append("\n" + "#" * int(tag[1]) + " ")
        elif tag in {"p", "li", "tr", "br", "section", "div", "figcaption", "caption", "figure"}:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")
        elif tag == "math" and attr.get("alttext"):
            self.parts.append(" " + attr["alttext"] + " ")
            self.skip.append("math")

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip[-1] == tag:
                self.skip.pop()
        elif re.fullmatch("h[1-6]|p|tr|caption|figcaption", tag):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def sections(text: str, numbered=True) -> list[Section]:
    result = []
    levels = {}
    heading = "Front matter"
    lines = []

    def flush():
        body = "\n".join(lines).strip()
        if body:
            result.append(Section(f"S{len(result)+1:04}", heading, body))
        lines.clear()

    for line in text.splitlines():
        line = line.strip()
        match = re.match(r"^(#{1,6})\s+(.+)", line)
        # Numbered headings in pdftotext -layout output.
        if numbered and not match and re.match(r"^(?:Appendix [A-Z]|[A-Z]|\d+)(?:\.\d+)*\.?\s+[A-Z][^.!?]{2,130}$", line):
            match = re.match(r"()(.+)", line)
        if match:
            flush()
            depth = len(match[1]) or 1
            levels = {i: h for i, h in levels.items() if i < depth}
            levels[depth] = match[2][:200]
            heading = " / ".join(levels.values())
        if line:
            lines.append(line)
    flush()
    return result


def parse(source: CandidateSource, url: str, raw: bytes, method: str) -> Document:
    warnings = []
    visual = False
    if method == "pdf":
        text = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw,
                              capture_output=True, check=True, timeout=60).stdout.decode(errors="replace")
        visual = True
        if any(len(page.strip()) < 50 for page in text.split("\f")[:-1]):
            warnings.append("Sparse or empty PDF page. Inspect visually.")
    elif method == "html":
        html = raw.decode(errors="replace")
        if source.arxiv_id:
            title = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
            if title:
                source.title = " ".join(html_lib.unescape(title[1]).split())
            # Exclude browser controls and the report form from scientific evidence.
            match = re.search(r'<article[^>]*class="ltx_document[^"]*"[^>]*>(.*?)</article>', html, re.S)
            if match:
                html = match[1]
        article = Article()
        article.feed(html)
        article.close()
        text = "".join(article.parts)
        visual = article.visual
        missing = sorted(article.references.keys() - article.ids)
        if missing:
            warnings.append("Missing internal targets: " + ", ".join(missing[:12]))
        if article.skip or ("<html" in html.lower() and "</html>" not in html.lower()):
            warnings.append("HTML appears incomplete")
    else:
        text = raw.decode(errors="replace")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if source.arxiv_id:
        m = re.search(r"arXiv:\s*" + re.escape(source.arxiv_id) + r"(v\d+)\b", text[:4000], re.I)
        if m:
            if source.version and m[1] != source.version:
                raise ValueError(f"Expected {source.version}, received {m[1]}")
            source.version = m[1]
    if not text:
        raise ValueError("No readable document text")
    if len(text) < (1500 if source.arxiv_id else 200):
        warnings.append("Very short document")
    if re.search(r"\b(?:supplementary (?:material|file|data)|online supplement)\b", text, re.I):
        warnings.append("External supplement mentioned. Check availability.")
    for appendix in sorted(set(re.findall(r"\bAppendix ([A-Z])\b", text))):
        marker = r"#+ " if method == "html" else ""
        if not re.search(rf"(?m)^{marker}(?:Appendix )?{appendix}(?:[. ]|$)", text):
            warnings.append("Referenced appendix missing: " + appendix)
    parts = sections(text, numbered=method != "html")
    if not source.title:
        source.title = next((s.heading.split(" / ")[0] for s in parts if s.heading != "Front matter"), "")
        if method == "pdf" or not source.title:
            source.title = text.splitlines()[0][:200]
        source.authors = ["Unknown"]
        if source.arxiv_id:
            source.year = 2000 + int(source.arxiv_id[:2])
        else:
            year = re.search(r"20\d{2}", url)
            source.year = int(year[0]) if year else datetime.now().year
    if source.arxiv_id and len(parts) < 2:
        warnings.append("No section structure detected")
    if not source.abstract or source.origin == "reading_list":
        source.abstract = next((s.text for s in parts if s.heading.endswith("Abstract")), text)[:1500]
    source.full_text = text
    return Document(source, url, digest(raw), timestamp(), method, parts, warnings, visual)


def download(url):
    if urllib.parse.urlsplit(url).scheme not in {"https", "http"}:
        raise ValueError("Expected HTTP(S) article URL")
    request = urllib.request.Request(url, headers={"User-Agent": "AlignmentHypothesisMap/0.2 (research intake)"})
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
        return gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw


class Library:
    def __init__(self, path: Path = LIBRARY):
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path / "library.sqlite", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS jobs (source TEXT PRIMARY KEY, metadata TEXT, priority INTEGER,
            status TEXT, attempts INTEGER DEFAULT 0, error TEXT DEFAULT '', stamp TEXT);
        CREATE TABLE IF NOT EXISTS anchors (source TEXT, record TEXT, PRIMARY KEY(source,record));
        CREATE TABLE IF NOT EXISTS documents (source TEXT, sha TEXT, metadata TEXT, raw BLOB,
            PRIMARY KEY(source,sha));
        CREATE VIRTUAL TABLE IF NOT EXISTS papers USING fts5(
            source UNINDEXED, title, abstract, body, tokenize='porter unicode61');
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(source UNINDEXED, label UNINDEXED, heading, body);
        """)

        if "rank" not in {r[1] for r in self.db.execute("PRAGMA table_info(jobs)")}:
            self.db.execute("ALTER TABLE jobs ADD COLUMN rank INTEGER DEFAULT 0")

        # Bring existing archives forward without re-downloading sources.
        if not self.get("paper_index_v1"):
            self.db.execute("BEGIN")
            with self.db:
                for row in self.db.execute("SELECT DISTINCT source FROM documents"):
                    self.index_paper(self.load(row[0]))
                self.put("paper_index_v1", True)

    def index_paper(self, doc):
        identity = key(doc.source)
        self.db.execute("DELETE FROM papers WHERE source=?", (identity,))
        self.db.execute("INSERT INTO papers VALUES(?,?,?,?)", (identity, doc.source.title,
                        doc.source.abstract, doc.source.full_text))

    def search_papers(self, words, limit=40):
        terms = sorted(set(re.findall(r"[a-z0-9]{3,}", " ".join(words).lower())))
        if not terms:
            return []
        expression = " OR ".join(f'"{term}"' for term in terms[:48])
        return [r[0] for r in self.db.execute("""
            SELECT source FROM papers WHERE papers MATCH ?
            ORDER BY bm25(papers,0,8,4,1), source LIMIT ?""", (expression, limit))]

    def get(self, name, default=None):
        row = self.db.execute("SELECT value FROM state WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, name, value):
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (name, json.dumps(value, default=str)))

    def index(self, doc):
        self.index_paper(doc)
        identity = key(doc.source)
        self.db.execute("DELETE FROM chunks WHERE source=?", (identity,))
        self.db.executemany("INSERT INTO chunks VALUES (?,?,?,?)",
                            [(identity, s.label, s.heading, s.text) for s in doc.sections])

    def save(self, doc, raw):
        if digest(raw) != doc.sha:
            raise ValueError("Document checksum mismatch")
        identity = key(doc.source)
        self.db.execute("BEGIN")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO documents VALUES (?,?,?,?)",
                            (identity, doc.sha, json.dumps(asdict(doc)), raw))
            self.put("current:" + identity, doc.sha)
            self.index(doc)

    def load(self, identity, sha=None):
        sha = sha or self.get("current:" + identity)
        row = self.db.execute("SELECT metadata FROM documents WHERE source=? AND sha=?", (identity, sha)).fetchone()
        if not row:
            return None
        data = json.loads(row[0])
        data["source"] = CandidateSource(**data["source"])
        data["sections"] = [Section(**s) for s in data["sections"]]
        return Document(**data)

    def reparse(self):
        """Reapply parser improvements to raw archival copies without network access."""
        for row in self.db.execute("SELECT DISTINCT source FROM documents").fetchall():
            doc = self.load(row[0])
            raw = self.db.execute("SELECT raw FROM documents WHERE source=? AND sha=?",
                                  (row[0], doc.sha)).fetchone()[0]
            updated = parse(doc.source, doc.url, raw, doc.method)
            updated.fetched = doc.fetched
            self.save(updated, raw)

    def rebuild(self):
        self.db.execute("BEGIN")
        with self.db:
            self.db.execute("DELETE FROM chunks")
            self.db.execute("DELETE FROM papers")
            for row in self.db.execute("SELECT DISTINCT source FROM documents"):
                self.index(self.load(row[0]))

    def search(self, query, limit=8):
        terms = list(dict.fromkeys(re.findall(r"[a-z0-9]{3,}", query.lower())))
        if not terms:
            return []
        expression = " OR ".join(f'"{t}"' for t in terms[:40])
        return [dict(row) for row in self.db.execute("""
          SELECT source,label,heading,snippet(chunks,3,'','',' … ',64) AS excerpt
          FROM chunks WHERE chunks MATCH ? ORDER BY rank LIMIT ?""", (expression, limit))]

    def retrieve(self, source, force=False):
        cached = self.load(key(source))
        if cached and not force and (not source.version or source.version == cached.source.version):
            return cached
        if source.arxiv_id:
            aid = source.arxiv_id + source.version
            if not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", aid):
                raise ValueError("Invalid arXiv identifier")
            urls = [f"https://arxiv.org/html/{aid}", f"https://arxiv.org/pdf/{aid}"]
        else:
            urls = [source.source_url]
        errors = []
        fallback = None
        for url in urls:
            try:
                raw = download(url)
                method = "pdf" if raw.startswith(b"%PDF") else "html"
                if "/pdf/" in url and source.arxiv_id and method != "pdf":
                    raise ValueError("Expected PDF")
                doc = parse(source, url, raw, method)
                if source.arxiv_id and len(doc.source.full_text) < 1500:
                    raise ValueError("Short arXiv response")
                if method == "html" and source.arxiv_id and any(
                    w.startswith(("Missing internal", "No section", "Referenced appendix", "HTML appears"))
                    for w in doc.warnings
                ):
                    fallback = doc, raw
                    continue
                self.save(doc, raw)
                return doc
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                errors.append(f"{url} ({exc})")
        if fallback:
            doc, raw = fallback
            doc.source.full_text = "\n".join(s.text for s in doc.sections)
            doc.warnings.extend(errors)
            self.save(doc, raw)
            return doc
        raise ValueError("Document retrieval failed: " + ", ".join(errors))
