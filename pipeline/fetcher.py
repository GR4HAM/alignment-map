"""Deterministic paper/post fetcher (arXiv API, AF/LW RSS, and local inbox.txt)."""

from __future__ import annotations

import gzip
import hashlib
import html as html_lib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import yaml

from .config import (
    EVIDENCE_DIR,
    FRAMING_INBOX_FILE,
    HYPOTHESES_DIR,
    INBOX_FILE,
    INTAKE_CACHE_DIR,
    REJECTED_FILE,
    PipelineConfig,
)
from .models import CandidateSource, load_existing_evidence, load_existing_hypotheses

ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
ARXIV_ID_RE = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$")
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def load_rejected_keys(rejected_file: Path = REJECTED_FILE) -> set[str]:
    """Load previously dismissed arXiv IDs / URLs so we never re-propose them."""
    if not rejected_file.exists():
        return set()
    raw = yaml.safe_load(rejected_file.read_text(encoding="utf-8")) or {}
    keys: set[str] = set()
    for item in raw.get("rejected", []):
        if isinstance(item, dict):
            if item.get("arxiv_id"):
                keys.add(f"arxiv:{item['arxiv_id']}")
            if item.get("source_url"):
                keys.add(str(item["source_url"]).strip().rstrip("/"))
        elif isinstance(item, str):
            keys.add(item.strip().rstrip("/"))
    return keys


def load_published_keys(evidence_dir: Path = EVIDENCE_DIR) -> set[str]:
    """Collect already-published arXiv IDs and source URLs from content/evidence/."""
    keys: set[str] = set()
    for ev in load_existing_evidence(evidence_dir).values():
        if ev.get("arxiv_id"):
            keys.add(f"arxiv:{ev['arxiv_id']}")
        if ev.get("source_url"):
            keys.add(str(ev["source_url"]).strip().rstrip("/"))
    return keys


def extract_arxiv_id(raw: str) -> str | None:
    raw = raw.strip()
    m = ARXIV_ID_RE.match(raw)
    if m:
        return m.group(1)
    m = ARXIV_URL_RE.search(raw)
    if m:
        return m.group(1)
    return None


def _http_get(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "AlignmentHypothesisMap/0.1 (research-intake-bot)",
            "Accept-Encoding": "gzip, identity",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if encoding == "gzip" or raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def fetch_arxiv_html_text(arxiv_id: str, timeout: int = 25, max_chars: int | None = None) -> str | None:
    """Try fetching arXiv's native HTML full text (available for most 2023+ papers)."""
    url = f"https://arxiv.org/html/{arxiv_id}"
    try:
        raw_html = _http_get(url, timeout=timeout)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None
    # Strip scripts, styles, mathml tags, and references/bibliography noise if huge
    cleaned = re.sub(r"<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", raw_html, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<(h[1-6]|p|li|tr|section|div)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) < 1500:
        return None
    return cleaned[:max_chars]


def _parse_arxiv_atom(xml_text: str, origin: str, fetch_full_html: bool = False, timeout: int = 25) -> list[CandidateSource]:
    root = ET.fromstring(xml_text)
    items: list[CandidateSource] = []
    for entry in root.findall("atom:entry", ATOM_NS):
        raw_id = (entry.findtext("atom:id", default="", namespaces=ATOM_NS) or "").strip()
        arxiv_id = extract_arxiv_id(raw_id)
        title = " ".join((entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "").split())
        abstract = " ".join((entry.findtext("atom:summary", default="", namespaces=ATOM_NS) or "").split())
        published = (entry.findtext("atom:published", default="", namespaces=ATOM_NS) or "")[:4]
        year = int(published) if published.isdigit() else datetime.now().year
        authors = [
            (a.findtext("atom:name", default="", namespaces=ATOM_NS) or "").strip()
            for a in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [a for a in authors if a] or ["Unknown"]
        source_url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else raw_id
        source_id = f"arxiv:{arxiv_id}" if arxiv_id else hashlib.sha1(source_url.encode()).hexdigest()[:12]
        full_text = f"Title: {title}\n\nAbstract:\n{abstract}"
        if fetch_full_html and arxiv_id:
            html_text = fetch_arxiv_html_text(arxiv_id, timeout=timeout)
            if html_text:
                full_text = f"Title: {title}\n\nAbstract:\n{abstract}\n\nFull Paper Text (arXiv HTML):\n{html_text}"
        items.append(
            CandidateSource(
                source_id=source_id,
                title=title,
                authors=authors,
                year=year,
                source_url=source_url,
                abstract=abstract,
                full_text=full_text,
                arxiv_id=arxiv_id,
                version=raw_id.split(arxiv_id)[-1] if arxiv_id else "",
                published=entry.findtext("atom:published", default="", namespaces=ATOM_NS) or "",
                updated=entry.findtext("atom:updated", default="", namespaces=ATOM_NS) or "",
                origin=origin,
            )
        )
    return items


def fetch_pdf_url_text(pdf_url: str, timeout: int = 30, max_chars: int | None = None) -> str | None:
    """Download any direct PDF URL and extract plain text via system `pdftotext`."""
    pdftotext_bin = shutil.which("pdftotext")
    if not pdftotext_bin:
        return None
    req = urllib.request.Request(
        pdf_url,
        headers={"User-Agent": "AlignmentHypothesisMap/0.1 (research-intake-bot)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            pdf_bytes = resp.read()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None
    if len(pdf_bytes) < 1024:
        return None
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp_pdf:
        tmp_pdf.write(pdf_bytes)
        tmp_pdf.flush()
        try:
            proc = subprocess.run(
                [pdftotext_bin, "-layout", tmp_pdf.name, "-"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
    if proc.returncode != 0:
        return None
    cleaned = re.sub(r"-\n\s*", "", proc.stdout)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if len(cleaned) < 500:
        return None
    return cleaned[:max_chars]


def fetch_arxiv_pdf_text(arxiv_id: str, timeout: int = 30, max_chars: int | None = None) -> str | None:
    """Fallback: download arXiv PDF and extract plain text via system `pdftotext` (for pre-2023 papers)."""
    text = fetch_pdf_url_text(f"https://arxiv.org/pdf/{arxiv_id}.pdf", timeout=timeout, max_chars=max_chars)
    return text if (text and len(text) >= 1500) else None


def fetch_arxiv_full_text(arxiv_id: str, timeout: int = 25, max_chars: int | None = None) -> tuple[str, str] | None:
    """Fetch full paper text: try arXiv native HTML first, then fall back to arXiv PDF via pdftotext."""
    html_text = fetch_arxiv_html_text(arxiv_id, timeout=timeout, max_chars=max_chars)
    if html_text:
        return "arXiv HTML", html_text
    pdf_text = fetch_arxiv_pdf_text(arxiv_id, timeout=max(timeout, 30), max_chars=max_chars)
    if pdf_text:
        return "arXiv PDF", pdf_text
    return None


def fetch_webpage_full_text(url: str, timeout: int = 25, max_chars: int | None = None) -> str | None:
    """Upgrade short RSS teasers by fetching and stripping the linked article HTML."""
    try:
        raw_html = _http_get(url, timeout=timeout)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None
    text = _strip_page_html(raw_html, max_chars=max_chars)
    return text if len(text) >= 1500 else None


def _extract_arxiv_id_from_openalex_work(work: dict[str, Any]) -> str | None:
    """Extract a normalized arXiv ID from an OpenAlex work object if present."""
    ids = work.get("ids") or {}
    for val in (ids.get("doi"), work.get("doi")):
        if isinstance(val, str):
            m = re.search(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})", val, re.IGNORECASE)
            if m:
                return m.group(1)
    for loc in (work.get("locations") or []) + ([work.get("primary_location")] if work.get("primary_location") else []):
        if not isinstance(loc, dict):
            continue
        for key in ("landing_page_url", "pdf_url"):
            u = loc.get(key)
            if isinstance(u, str):
                aid = extract_arxiv_id(u)
                if aid:
                    return aid
    return None


def _reconstruct_openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    pos_map: dict[int, str] = {}
    for word, positions in inverted_index.items():
        for pos in positions:
            pos_map[int(pos)] = str(word)
    return " ".join(pos_map[i] for i in sorted(pos_map))


SNOWBALL_RELEVANCE_TERMS = frozenset(
    {
        "oversight", "debate", "debater", "debating", "weak-to-strong", "weak to strong",
        "supervision", "scalable", "critique", "critiquing", "rebuttal", "consultancy",
        "verifier", "prover", "judge", "judging", "decomposition", "factored",
        "control", "untrusted", "sabotage", "monitor", "monitoring", "monitorability",
        "faithful", "faithfulness", "deception", "deceptive", "sleeper", "sandbagging",
        "alignment", "misalignment", "sycophancy", "reward hacking", "scheming",
        "interpretability", "mechanistic", "autoencoder", "autoencoders", "sparse",
        "superposition", "polysemantic", "polysemanticity", "monosemantic",
        "steering", "probe", "probes", "probing", "unlearning", "representation",
        "honesty", "truthful", "truthfulness", "red-teaming", "red teaming",
        "process reward", "prm", "sandwiching", "amplification",
    }
)


def _score_snowball_work(work: dict[str, Any]) -> tuple[int, float]:
    """Return (keyword_hits, combined_rank_score) so generic ML mega-papers (ImageNet, GPT-3, etc.) are filtered out."""
    title = str(work.get("display_name") or work.get("title") or "").lower()
    abstract = _reconstruct_openalex_abstract(work.get("abstract_inverted_index")).lower()
    haystack = f"{title} {abstract}"
    title_hits = sum(1 for term in SNOWBALL_RELEVANCE_TERMS if term in title)
    body_hits = sum(1 for term in SNOWBALL_RELEVANCE_TERMS if term in haystack)
    total_hits = title_hits * 2 + body_hits
    if total_hits == 0:
        return 0, 0.0
    cites = max(0, int(work.get("cited_by_count", 0)))
    year = int(work.get("publication_year") or 2020)
    recency_bonus = max(0.0, (year - 2020) * 0.6)
    rank_score = total_hits * 3.0 + math.log1p(min(cites, 2000)) + recency_bonus
    return total_hits, rank_score


def _select_round_robin_seed_arxiv_ids(
    evidence_dir: Path,
    hypotheses_dir: Path = HYPOTHESES_DIR,
    max_seeds: int = 12,
) -> list[str]:
    """Select seed arXiv IDs round-robin across hypothesis clusters so newer clusters aren't starved."""
    hypotheses = load_existing_hypotheses(hypotheses_dir) if hypotheses_dir.exists() else {}
    buckets: dict[str, list[str]] = {}
    for ev_id, ev in sorted(load_existing_evidence(evidence_dir).items()):
        aid = ev.get("arxiv_id")
        if not aid:
            continue
        cluster = "general"
        links = ev.get("links") or []
        if links and isinstance(links[0], dict):
            tgt = str(links[0].get("target", ""))
            if tgt in hypotheses:
                cluster = str(hypotheses[tgt].get("cluster", "general"))
        buckets.setdefault(cluster, []).append(str(aid).strip())

    if not buckets:
        return []
    ordered_clusters = sorted(buckets.keys())
    selected: list[str] = []
    seen: set[str] = set()
    max_len = max(len(v) for v in buckets.values())
    for idx in range(max_len):
        for cl in ordered_clusters:
            items = buckets[cl]
            if idx < len(items):
                aid = items[idx]
                if aid not in seen:
                    seen.add(aid)
                    selected.append(aid)
                    if len(selected) >= max_seeds:
                        return selected
    return selected


def fetch_snowball_candidates(
    evidence_dir: Path = EVIDENCE_DIR,
    published_keys: set[str] | None = None,
    rejected_keys: set[str] | None = None,
    max_results: int = 6,
    timeout: int = 25,
) -> list[CandidateSource]:
    """Deterministic forward + backward citation snowballer via the free OpenAlex API (0 LLM calls).

    Pre-filters results by alignment/safety relevance and ranks by relevance + recency + log(citations)
    so generic ML mega-papers (ImageNet, Scikit-learn, GPT-3) never crowd out alignment papers.
    """
    if max_results <= 0:
        return []
    published_keys = published_keys if published_keys is not None else load_published_keys(evidence_dir)
    rejected_keys = rejected_keys if rejected_keys is not None else load_rejected_keys()

    seed_arxiv_ids = _select_round_robin_seed_arxiv_ids(evidence_dir, max_seeds=12)
    if not seed_arxiv_ids:
        return []

    scored_works: dict[str, tuple[float, dict[str, Any]]] = {}

    def _consider(w: dict[str, Any]) -> None:
        aid = _extract_arxiv_id_from_openalex_work(w)
        if not aid or f"arxiv:{aid}" in published_keys or f"arxiv:{aid}" in rejected_keys:
            return
        hits, score = _score_snowball_work(w)
        if hits < 2:  # Require at least 1 title hit or 2 abstract hits to drop off-topic ML papers
            return
        if aid not in scored_works or score > scored_works[aid][0]:
            scored_works[aid] = (score, w)

    for seed_id in seed_arxiv_ids:
        doi_url = f"https://api.openalex.org/works/https://doi.org/10.48550/arXiv.{urllib.parse.quote(seed_id)}"
        try:
            seed_work = json.loads(_http_get(doi_url, timeout=timeout))
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError):
            continue

        oa_id = str(seed_work.get("id", "")).rsplit("/", 1)[-1]
        if not oa_id:
            continue

        # 1. Forward citations: newer replications, critiques, and follow-ups citing our anchor paper.
        fwd_url = (
            f"https://api.openalex.org/works?"
            f"filter=cites:{urllib.parse.quote(oa_id)},publication_year:>2021"
            f"&sort=cited_by_count:desc&per-page=25"
        )
        try:
            fwd_data = json.loads(_http_get(fwd_url, timeout=timeout))
            for w in fwd_data.get("results", []):
                _consider(w)
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError):
            pass

        # 2. Backward citations: foundational prior alignment works referenced by our anchor paper.
        ref_ids = [str(r).rsplit("/", 1)[-1] for r in (seed_work.get("referenced_works") or [])[:25]]
        if ref_ids:
            ref_filter = "|".join(ref_ids[:20])
            bwd_url = (
                f"https://api.openalex.org/works?"
                f"filter=openalex:{urllib.parse.quote(ref_filter)}&per-page=25"
            )
            try:
                bwd_data = json.loads(_http_get(bwd_url, timeout=timeout))
                for w in bwd_data.get("results", []):
                    _consider(w)
            except (urllib.error.URLError, json.JSONDecodeError, TimeoutError):
                pass

    ranked = sorted(scored_works.items(), key=lambda kv: (-kv[1][0], kv[0]))[:max_results]
    candidates: list[CandidateSource] = []
    for aid, (_, work) in ranked:
        title = str(work.get("display_name") or work.get("title") or "").strip()
        if not title:
            continue
        abstract = _reconstruct_openalex_abstract(work.get("abstract_inverted_index"))
        if not abstract:
            # Fall back to arXiv API metadata (abstract-only; full text fetched only after triage passes)
            try:
                fetched = fetch_arxiv_by_id(aid, timeout=timeout, origin="snowball", fetch_full_html=False)
                if fetched:
                    candidates.append(fetched)
                continue
            except (urllib.error.URLError, ET.ParseError, TimeoutError):
                continue
        authors = [
            str((a.get("author") or {}).get("display_name", "")).strip()
            for a in (work.get("authorships") or [])
        ]
        authors = [a for a in authors if a] or ["Unknown"]
        year = int(work.get("publication_year") or datetime.now().year)
        source_url = f"https://arxiv.org/abs/{aid}"
        candidates.append(
            CandidateSource(
                source_id=f"arxiv:{aid}",
                title=title,
                authors=authors,
                year=year,
                source_url=source_url,
                abstract=abstract,
                full_text=f"Title: {title}\n\nAbstract:\n{abstract}",
                arxiv_id=aid,
                origin="snowball",
            )
        )
    return candidates


def fetch_arxiv_by_id(
    arxiv_id: str,
    timeout: int = 25,
    origin: str = "inbox",
    fetch_full_html: bool = True,
) -> CandidateSource | None:
    url = f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(arxiv_id)}"
    xml_text = _http_get(url, timeout=timeout)
    parsed = _parse_arxiv_atom(xml_text, origin=origin, fetch_full_html=fetch_full_html, timeout=timeout)
    return parsed[0] if parsed else None


ALLOWED_ARXIV_SORT_BY = {"submittedDate", "lastUpdatedDate", "relevance"}


def fetch_arxiv_query(
    query: str,
    max_results: int = 10,
    timeout: int = 25,
    sort_by: str = "submittedDate",
    start: int = 0,
) -> list[CandidateSource]:
    resolved_sort = sort_by if sort_by in ALLOWED_ARXIV_SORT_BY else "submittedDate"
    params = urllib.parse.urlencode(
        {
            "search_query": query,
            "start": start,
            "sortBy": resolved_sort,
            "sortOrder": "descending",
            "max_results": max_results,
        }
    )
    url = f"https://export.arxiv.org/api/query?{params}"
    xml_text = _http_get(url, timeout=timeout)
    return _parse_arxiv_atom(xml_text, origin="arxiv")


def _clean_html_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html_lib.unescape(text)
    return " ".join(text.split())


def _extract_year(date_str: str) -> int:
    m = re.search(r"\b(20\d{2}|19\d{2})\b", date_str or "")
    return int(m.group(1)) if m else datetime.now().year


def fetch_rss_feed(feed_url: str, max_results: int = 10, timeout: int = 25) -> list[CandidateSource]:
    """Fetch and parse an RSS 2.0 or Atom feed into CandidateSource items."""
    xml_text = _http_get(feed_url, timeout=timeout)
    root = ET.fromstring(xml_text)
    items: list[CandidateSource] = []

    rss_items = root.findall(".//item")
    if rss_items:
        for item in rss_items[:max_results]:
            title = _clean_html_text(item.findtext("title") or "")
            link = (item.findtext("link") or "").strip()
            raw_body = (
                item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                or item.findtext("description")
                or ""
            )
            desc = _clean_html_text(raw_body)
            author = (
                item.findtext("author")
                or item.findtext("{http://purl.org/dc/elements/1.1/}creator")
                or "Unknown"
            ).strip()
            year = _extract_year(item.findtext("pubDate") or "")
            if not link or not title:
                continue
            source_id = hashlib.sha1(link.encode()).hexdigest()[:12]
            items.append(
                CandidateSource(
                    source_id=source_id,
                    title=title,
                    authors=[author],
                    year=year,
                    source_url=link,
                    abstract=desc[:1500],
                    full_text=f"Title: {title}\n\nSource: {feed_url}\n\n{desc}",
                    arxiv_id=extract_arxiv_id(link),
                    origin="rss",
                )
            )
        return items

    # Atom feed fallback (<entry>)
    for entry in root.findall("atom:entry", ATOM_NS)[:max_results]:
        title = _clean_html_text(entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "")
        link = ""
        for link_el in entry.findall("atom:link", ATOM_NS):
            rel = link_el.attrib.get("rel", "alternate")
            href = (link_el.attrib.get("href") or "").strip()
            if href and (rel == "alternate" or not link):
                link = href
        raw_body = (
            entry.findtext("atom:content", default="", namespaces=ATOM_NS)
            or entry.findtext("atom:summary", default="", namespaces=ATOM_NS)
            or ""
        )
        desc = _clean_html_text(raw_body)
        authors = [
            (a.findtext("atom:name", default="", namespaces=ATOM_NS) or "").strip()
            for a in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [a for a in authors if a] or ["Unknown"]
        published = (
            entry.findtext("atom:published", default="", namespaces=ATOM_NS)
            or entry.findtext("atom:updated", default="", namespaces=ATOM_NS)
            or ""
        )
        year = _extract_year(published)
        if not link or not title:
            continue
        source_id = hashlib.sha1(link.encode()).hexdigest()[:12]
        items.append(
            CandidateSource(
                source_id=source_id,
                title=title,
                authors=authors,
                year=year,
                source_url=link,
                abstract=desc[:1500],
                full_text=f"Title: {title}\n\nSource: {feed_url}\n\n{desc}",
                arxiv_id=extract_arxiv_id(link),
                origin="rss",
            )
        )
    return items


def _extract_html_title(raw_html: str) -> str | None:
    m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.DOTALL | re.IGNORECASE)
    if not m:
        return None
    title = _clean_html_text(m.group(1)).strip()
    return title or None


def _extract_meta_contents(raw_html: str, names: tuple[str, ...]) -> list[str]:
    """Extract `content` values from HTML <meta name=... / property=...> tags."""
    results: list[str] = []
    target_names = {n.lower() for n in names}
    for tag in re.findall(r"<meta\b[^>]*>", raw_html, flags=re.IGNORECASE):
        name_m = re.search(r'(?:name|property)\s*=\s*["\']([^"\']+)["\']', tag, flags=re.IGNORECASE)
        if not name_m or name_m.group(1).strip().lower() not in target_names:
            continue
        content_m = re.search(r'content\s*=\s*["\']([^"\']+)["\']', tag, flags=re.IGNORECASE)
        if content_m:
            val = html_lib.unescape(content_m.group(1)).strip()
            if val and val not in results:
                results.append(val)
    return results


def _extract_html_metadata(raw_html: str, fallback_url: str) -> tuple[str, list[str], int, str]:
    """Extract (title, authors, year, description) from academic/Distill/blog HTML pages."""
    titles = _extract_meta_contents(raw_html, ("citation_title", "og:title", "twitter:title"))
    title = titles[0] if titles else (_extract_html_title(raw_html) or fallback_url)

    authors = _extract_meta_contents(raw_html, ("citation_author", "author", "article:author"))
    if not authors:
        authors = ["Unknown"]

    year = datetime.now().year
    dates = _extract_meta_contents(
        raw_html,
        ("citation_publication_date", "citation_date", "article:published_time", "dc.date", "date"),
    )
    found_year = False
    for d in dates:
        ym = re.search(r"\b(20\d{2}|19\d{2})\b", d)
        if ym:
            year = int(ym.group(1))
            found_year = True
            break
    if not found_year:
        url_ym = re.search(r"/(20\d{2})/", fallback_url)
        if url_ym:
            year = int(url_ym.group(1))

    descs = _extract_meta_contents(raw_html, ("citation_abstract", "description", "og:description"))
    description = descs[0] if descs else ""
    return title, authors, year, description


def _is_direct_pdf_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.path.lower().endswith(".pdf")


def fetch_generic_url_candidate(
    url: str,
    origin: str = "inbox",
    timeout: int = 25,
    max_chars: int | None = None,
) -> CandidateSource | None:
    """Fetch a non-arXiv URL (direct .pdf via pdftotext, or HTML with metadata + clean text)."""
    source_id = hashlib.sha1(url.encode()).hexdigest()[:12]
    if _is_direct_pdf_url(url):
        pdf_text = fetch_pdf_url_text(url, timeout=max(timeout, 30), max_chars=max_chars)
        if not pdf_text:
            return None
        first_lines = [ln.strip() for ln in pdf_text.splitlines() if len(ln.strip()) >= 8]
        title = first_lines[0][:180] if first_lines else urllib.parse.unquote(Path(urllib.parse.urlparse(url).path).stem)
        ym = re.search(r"\b(20\d{2})\b", url) or re.search(r"\b(20\d{2})\b", pdf_text[:2000])
        year = int(ym.group(1)) if ym else datetime.now().year
        return CandidateSource(
            source_id=source_id,
            title=title,
            authors=["Unknown"],
            year=year,
            source_url=url,
            abstract=pdf_text[:1500],
            full_text=f"Title: {title}\nURL: {url}\n\nFull Paper Text (Direct PDF):\n{pdf_text}",
            origin=origin,
        )

    try:
        raw_html = _http_get(url, timeout=timeout)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
        return None
    title, authors, year, description = _extract_html_metadata(raw_html, fallback_url=url)
    clean_text = _strip_page_html(raw_html, max_chars=max_chars)
    if len(clean_text) < 200:
        return None
    if authors == ["Unknown"]:
        m_auth = re.search(
            r"\bAuthors\s*\n+(.+?)\n+\s*(?:Affiliations|Published)\b",
            clean_text[:3000],
            flags=re.DOTALL,
        )
        if m_auth:
            raw_block = re.sub(r"[*†‡§\d]+", "", m_auth.group(1))
            parsed_authors = [
                " ".join(part.split())
                for part in re.split(r",|\n+", raw_block)
                if 2 <= len(" ".join(part.split()).split()) <= 4
            ]
            if parsed_authors:
                authors = parsed_authors
    abstract = description[:1500] if len(description) >= 60 else clean_text[:1500]
    return CandidateSource(
        source_id=source_id,
        title=title,
        authors=authors,
        year=year,
        source_url=url,
        abstract=abstract,
        full_text=f"Title: {title}\nURL: {url}\n\n{clean_text}",
        origin=origin,
    )


def _strip_page_html(raw_html: str, max_chars: int | None = None) -> str:
    cleaned = re.sub(
        r"<(script|style|nav|header|footer|aside)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.DOTALL | re.IGNORECASE,
    )
    cleaned = re.sub(r"<(h[1-6]|p|li|tr|section|div|br)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned[:max_chars]


def fetch_framing_sources(
    framing_inbox_file: Path = FRAMING_INBOX_FILE,
    timeout: int = 25,
    max_chars: int | None = None,
) -> list[CandidateSource]:
    """Load podcast transcripts, interviews, or research agendas from staging/intake/framing_inbox.txt.

    Supports both HTTP(S) URLs (e.g., https://www.dwarkesh.com/p/...) and local .txt/.md files.
    Framing sources are routed ONLY into Open Questions (Q-xxx) & Proposed New Hypotheses,
    never into empirical Evidence (E-xxx) records.
    """
    sources: list[CandidateSource] = []
    for entry in read_inbox_entries(framing_inbox_file):
        if entry.startswith("http://") or entry.startswith("https://"):
            try:
                raw_html = _http_get(entry, timeout=timeout)
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"[warn] Framing URL failed ({entry}: {exc}); skipping.", file=sys.stderr)
                continue
            title = _extract_html_title(raw_html) or entry
            text = _strip_page_html(raw_html, max_chars=max_chars)
            source_id = "framing:" + hashlib.sha1(entry.encode()).hexdigest()[:12]
            sources.append(
                CandidateSource(
                    source_id=source_id,
                    title=title,
                    authors=["Interview / Framing Source"],
                    year=datetime.now().year,
                    source_url=entry,
                    abstract=text[:1500],
                    full_text=f"Title: {title}\nURL: {entry}\n\n{text}",
                    origin="framing",
                )
            )
        else:
            p = Path(entry).expanduser()
            if not p.is_absolute():
                p = framing_inbox_file.parent.parent.parent / p
            if not p.exists():
                print(f"[warn] Framing file not found ({entry}); skipping.", file=sys.stderr)
                continue
            text = p.read_text(encoding="utf-8", errors="replace").strip()[:max_chars]
            title = p.stem.replace("-", " ").replace("_", " ").strip()
            source_id = "framing:" + hashlib.sha1(str(p).encode()).hexdigest()[:12]
            sources.append(
                CandidateSource(
                    source_id=source_id,
                    title=title,
                    authors=["Interview / Framing Source"],
                    year=datetime.now().year,
                    source_url=f"file://{p.resolve()}",
                    abstract=text[:1500],
                    full_text=f"Title: {title}\n\n{text}",
                    origin="framing",
                )
            )
    return sources


def read_inbox_entries(inbox_file: Path = INBOX_FILE) -> list[str]:
    """Read non-empty, non-comment lines from staging/intake/inbox.txt."""
    if not inbox_file.exists():
        return []
    entries: list[str] = []
    for line in inbox_file.read_text(encoding="utf-8").splitlines():
        cleaned = line.strip()
        if cleaned and not cleaned.startswith("#"):
            entries.append(cleaned)
    return entries


def deduplicate_candidates(
    candidates: Iterable[CandidateSource],
    published_keys: set[str],
    rejected_keys: set[str],
) -> list[CandidateSource]:
    """Filter out already-published, previously rejected, or duplicate candidates."""
    seen: set[str] = set()
    unique: list[CandidateSource] = []
    for c in candidates:
        url_key = c.source_url.strip().rstrip("/")
        keys = {c.source_id, url_key}
        if c.arxiv_id:
            keys.add(f"arxiv:{c.arxiv_id}")
        if keys & published_keys or keys & rejected_keys or keys & seen:
            continue
        seen |= keys
        unique.append(c)
    return unique


def cache_candidate(candidate: CandidateSource, cache_dir: Path = INTAKE_CACHE_DIR) -> Path:
    """Persist fetched source text locally so guardrail quote checks run deterministically."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", candidate.source_id)
    out_path = cache_dir / f"{safe_name}.json"
    out_path.write_text(
        json.dumps(
            {
                "source_id": candidate.source_id,
                "version": candidate.version,
                "published": candidate.published,
                "updated": candidate.updated,
                "title": candidate.title,
                "authors": candidate.authors,
                "year": candidate.year,
                "source_url": candidate.source_url,
                "arxiv_id": candidate.arxiv_id,
                "abstract": candidate.abstract,
                "full_text": candidate.full_text,
                "origin": candidate.origin,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return out_path


TRANSFORMER_CIRCUITS_INDEX_URL = "https://transformer-circuits.pub/"
TRANSFORMER_CIRCUITS_LINK_RE = re.compile(
    r'href=["\']((?:https?://transformer-circuits\.pub)?/?(20\d{2})/[^"\'#?]+?/(?:index\.html)?)["\']',
    re.IGNORECASE,
)


def parse_transformer_circuits_index(
    raw_html: str,
    base_url: str = TRANSFORMER_CIRCUITS_INDEX_URL,
) -> list[tuple[str, int]]:
    """Extract deduplicated (absolute_url, year) pairs from the transformer-circuits.pub homepage."""
    found: list[tuple[str, int]] = []
    seen: set[str] = set()
    for href, year_str in TRANSFORMER_CIRCUITS_LINK_RE.findall(raw_html):
        if any(href.lower().endswith(ext) for ext in (".png", ".jpg", ".svg", ".css", ".js", ".ico", ".bib")):
            continue
        abs_url = urllib.parse.urljoin(base_url, href).rstrip("/")
        if abs_url.endswith("/index.html"):
            abs_url = abs_url[: -len("/index.html")]
        if abs_url in seen:
            continue
        seen.add(abs_url)
        found.append((abs_url, int(year_str)))
    # Preserve newest years first while keeping homepage order within each year.
    found.sort(key=lambda pair: pair[1], reverse=True)
    return found


def fetch_transformer_circuits_candidates(
    published_keys: set[str] | None = None,
    rejected_keys: set[str] | None = None,
    max_results: int = 4,
    timeout: int = 25,
) -> list[CandidateSource]:
    """Auto-discover papers from transformer-circuits.pub (Anthropic Interpretability)."""
    published_keys = published_keys or set()
    rejected_keys = rejected_keys or set()
    index_html = _http_get(TRANSFORMER_CIRCUITS_INDEX_URL, timeout=timeout)
    entries = parse_transformer_circuits_index(index_html)

    candidates: list[CandidateSource] = []
    for url, year_hint in entries:
        norm_url = url.strip().rstrip("/")
        if norm_url in published_keys or norm_url in rejected_keys or f"{norm_url}/index.html" in published_keys:
            continue
        cand = fetch_generic_url_candidate(url, origin="transformer_circuits", timeout=timeout)
        if cand is None:
            continue
        if cand.year == datetime.now().year and year_hint != cand.year:
            cand.year = year_hint
        if cand.authors == ["Unknown"]:
            cand.authors = ["Anthropic Interpretability Team"]
        candidates.append(cand)
        if len(candidates) >= max_results:
            break
    return candidates


ANTHROPIC_ALIGNMENT_INDEX_URL = "https://alignment.anthropic.com/"
ANTHROPIC_ALIGNMENT_LINK_RE = re.compile(
    r'href=["\']((?:https?://alignment\.anthropic\.com)?/?(20\d{2})/[^"\'#?]+?/?)["\']',
    re.IGNORECASE,
)

GOODFIRE_RESEARCH_INDEX_URL = "https://www.goodfire.com/research"
GOODFIRE_RESEARCH_LINK_RE = re.compile(
    r'href=["\']((?:https?://(?:www\.)?goodfire\.com)?/research/([a-z0-9][a-z0-9_-]{2,})/?)["\']',
    re.IGNORECASE,
)


def parse_anthropic_alignment_index(
    raw_html: str,
    base_url: str = ANTHROPIC_ALIGNMENT_INDEX_URL,
) -> list[tuple[str, int]]:
    """Extract deduplicated (absolute_url, year) pairs from alignment.anthropic.com."""
    found: list[tuple[str, int]] = []
    seen: set[str] = set()
    for href, year_str in ANTHROPIC_ALIGNMENT_LINK_RE.findall(raw_html):
        if any(href.lower().endswith(ext) for ext in (".png", ".jpg", ".svg", ".css", ".js", ".ico", ".xml", ".pdf")):
            continue
        abs_url = urllib.parse.urljoin(base_url, href).rstrip("/")
        if abs_url in seen:
            continue
        seen.add(abs_url)
        found.append((abs_url, int(year_str)))
    found.sort(key=lambda pair: pair[1], reverse=True)
    return found


def fetch_anthropic_alignment_candidates(
    published_keys: set[str] | None = None,
    rejected_keys: set[str] | None = None,
    max_results: int = 4,
    timeout: int = 25,
) -> list[CandidateSource]:
    """Auto-discover posts from alignment.anthropic.com (Anthropic Alignment Science)."""
    published_keys = published_keys or set()
    rejected_keys = rejected_keys or set()
    index_html = _http_get(ANTHROPIC_ALIGNMENT_INDEX_URL, timeout=timeout)
    entries = parse_anthropic_alignment_index(index_html)

    candidates: list[CandidateSource] = []
    for url, year_hint in entries:
        norm_url = url.strip().rstrip("/")
        if norm_url in published_keys or norm_url in rejected_keys:
            continue
        cand = fetch_generic_url_candidate(url, origin="anthropic_alignment", timeout=timeout)
        if cand is None:
            continue
        if cand.year == datetime.now().year and year_hint != cand.year:
            cand.year = year_hint
        if cand.authors == ["Unknown"]:
            cand.authors = ["Anthropic Alignment Science"]
        candidates.append(cand)
        if len(candidates) >= max_results:
            break
    return candidates


def parse_goodfire_research_index(
    raw_html: str,
    base_url: str = GOODFIRE_RESEARCH_INDEX_URL,
) -> list[str]:
    """Extract deduplicated research post URLs from goodfire.com/research."""
    found: list[str] = []
    seen: set[str] = set()
    skip_slugs = {"public_neuron_atlas", "careers", "about", "blog"}
    for href, slug in GOODFIRE_RESEARCH_LINK_RE.findall(raw_html):
        if slug.lower() in skip_slugs:
            continue
        if any(href.lower().endswith(ext) for ext in (".png", ".jpg", ".svg", ".css", ".js", ".ico")):
            continue
        abs_url = urllib.parse.urljoin(base_url, href).rstrip("/")
        if abs_url in seen:
            continue
        seen.add(abs_url)
        found.append(abs_url)
    return found


def fetch_goodfire_research_candidates(
    published_keys: set[str] | None = None,
    rejected_keys: set[str] | None = None,
    max_results: int = 4,
    timeout: int = 25,
) -> list[CandidateSource]:
    """Auto-discover papers/posts from goodfire.com/research (upgrading to paper.pdf when linked)."""
    published_keys = published_keys or set()
    rejected_keys = rejected_keys or set()
    index_html = _http_get(GOODFIRE_RESEARCH_INDEX_URL, timeout=timeout)
    urls = parse_goodfire_research_index(index_html)

    candidates: list[CandidateSource] = []
    for url in urls:
        norm_url = url.strip().rstrip("/")
        if norm_url in published_keys or norm_url in rejected_keys:
            continue
        cand = fetch_generic_url_candidate(url, origin="goodfire", timeout=timeout)
        if cand is None:
            continue
        if cand.authors == ["Unknown"]:
            cand.authors = ["Goodfire Research"]
        # Upgrade with companion paper.pdf if available at <url>/paper.pdf
        pdf_text = fetch_pdf_url_text(f"{norm_url}/paper.pdf", timeout=max(timeout, 30))
        if pdf_text and len(pdf_text) > len(cand.full_text):
            cand.full_text = f"Title: {cand.title}\nURL: {norm_url}\n\nFull Paper Text (Companion PDF):\n{pdf_text}"
        candidates.append(cand)
        if len(candidates) >= max_results:
            break
    return candidates


def fetch_candidates(
    config: PipelineConfig,
    inbox_only: bool = False,
    rss_only: bool = False,
    snowball_only: bool = False,
    evidence_dir: Path = EVIDENCE_DIR,
    inbox_file: Path = INBOX_FILE,
    rejected_file: Path = REJECTED_FILE,
) -> list[CandidateSource]:
    """Fetch and deduplicate candidates with per-source budgets (inbox is never truncated)."""
    published_keys = load_published_keys(evidence_dir)
    rejected_keys = load_rejected_keys(rejected_file)

    inbox_raw: list[CandidateSource] = []
    snowball_raw: list[CandidateSource] = []
    arxiv_raw: list[CandidateSource] = []
    rss_raw: list[CandidateSource] = []
    tc_raw: list[CandidateSource] = []
    aa_raw: list[CandidateSource] = []
    gf_raw: list[CandidateSource] = []

    if not rss_only and not snowball_only:
        for line in read_inbox_entries(inbox_file):
            arxiv_id = extract_arxiv_id(line)
            if arxiv_id:
                item = fetch_arxiv_by_id(arxiv_id, timeout=config.http_timeout_seconds, origin="inbox")
                if item:
                    inbox_raw.append(item)
            elif line.startswith("http://") or line.startswith("https://"):
                item = fetch_generic_url_candidate(line, origin="inbox", timeout=config.http_timeout_seconds)
                if item:
                    inbox_raw.append(item)
                else:
                    print(f"[warn] Inbox URL failed or returned empty text ({line}); skipping.", file=sys.stderr)

    if not inbox_only:
        if config.enable_snowball and not rss_only:
            try:
                snowball_raw.extend(
                    fetch_snowball_candidates(
                        evidence_dir=evidence_dir,
                        published_keys=published_keys,
                        rejected_keys=rejected_keys,
                        max_results=config.max_snowball_candidates,
                        timeout=config.http_timeout_seconds,
                    )
                )
            except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
                print(f"[warn] Citation snowballer failed ({exc}); continuing.", file=sys.stderr)

        if not rss_only and not snowball_only:
            per_query = max(2, config.max_arxiv_candidates)
            arxiv_buckets: list[list[CandidateSource]] = []
            for query in config.arxiv_queries:
                try:
                    arxiv_buckets.append(
                        fetch_arxiv_query(
                            query,
                            max_results=per_query,
                            timeout=config.http_timeout_seconds,
                            sort_by=config.arxiv_sort_by,
                        )
                    )
                except (urllib.error.URLError, ET.ParseError, TimeoutError) as exc:
                    print(f"[warn] arXiv query failed ({exc}); continuing.", file=sys.stderr)
            if arxiv_buckets:
                max_len = max(len(b) for b in arxiv_buckets)
                for idx in range(max_len):
                    for bucket in arxiv_buckets:
                        if idx < len(bucket):
                            arxiv_raw.append(bucket[idx])

        if not snowball_only:
            rss_buckets: list[list[CandidateSource]] = []
            for feed in config.rss_feeds:
                try:
                    rss_buckets.append(
                        fetch_rss_feed(
                            feed,
                            max_results=config.max_rss_candidates,
                            timeout=config.http_timeout_seconds,
                        )
                    )
                except (urllib.error.URLError, ET.ParseError, TimeoutError) as exc:
                    print(f"[warn] RSS feed failed ({feed}: {exc}); skipping.", file=sys.stderr)

            # Round-robin interleave across RSS feeds so one active feed does not crowd out others.
            if rss_buckets:
                max_len = max(len(b) for b in rss_buckets)
                for idx in range(max_len):
                    for bucket in rss_buckets:
                        if idx < len(bucket):
                            rss_raw.append(bucket[idx])

        if config.enable_transformer_circuits and not rss_only and not snowball_only:
            try:
                tc_raw.extend(
                    fetch_transformer_circuits_candidates(
                        published_keys=published_keys,
                        rejected_keys=rejected_keys,
                        max_results=config.max_transformer_circuits_candidates,
                        timeout=config.http_timeout_seconds,
                    )
                )
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"[warn] transformer-circuits.pub index failed ({exc}); skipping.", file=sys.stderr)

        if config.enable_anthropic_alignment and not rss_only and not snowball_only:
            try:
                aa_raw.extend(
                    fetch_anthropic_alignment_candidates(
                        published_keys=published_keys,
                        rejected_keys=rejected_keys,
                        max_results=config.max_anthropic_alignment_candidates,
                        timeout=config.http_timeout_seconds,
                    )
                )
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"[warn] alignment.anthropic.com index failed ({exc}); skipping.", file=sys.stderr)

        if config.enable_goodfire and not rss_only and not snowball_only:
            try:
                gf_raw.extend(
                    fetch_goodfire_research_candidates(
                        published_keys=published_keys,
                        rejected_keys=rejected_keys,
                        max_results=config.max_goodfire_candidates,
                        timeout=config.http_timeout_seconds,
                    )
                )
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"[warn] goodfire.com/research index failed ({exc}); skipping.", file=sys.stderr)

    # Deduplicate each bucket sequentially while tracking already-selected keys so budgets stay fair.
    inbox_unique = deduplicate_candidates(inbox_raw, published_keys, rejected_keys)
    used_keys = set(published_keys) | set(rejected_keys)
    for c in inbox_unique:
        used_keys.add(c.source_id)
        used_keys.add(c.source_url.strip().rstrip("/"))
        if c.arxiv_id:
            used_keys.add(f"arxiv:{c.arxiv_id}")

    per_source_unique: list[list[CandidateSource]] = []
    for bucket, limit in (
        (snowball_raw, config.max_snowball_candidates),
        (arxiv_raw, config.max_arxiv_candidates),
        (rss_raw, config.max_rss_candidates),
        (tc_raw, config.max_transformer_circuits_candidates),
        (aa_raw, config.max_anthropic_alignment_candidates),
        (gf_raw, config.max_goodfire_candidates),
    ):
        unique_bucket = deduplicate_candidates(bucket, used_keys, set())[:limit]
        for c in unique_bucket:
            used_keys.add(c.source_id)
            used_keys.add(c.source_url.strip().rstrip("/"))
            if c.arxiv_id:
                used_keys.add(f"arxiv:{c.arxiv_id}")
        if unique_bucket:
            per_source_unique.append(unique_bucket)

    # Round-robin interleave across all enabled sources so later sources
    # (e.g., alignment.anthropic.com, goodfire.com/research) are never starved by max_candidates_per_run.
    auto_selected: list[CandidateSource] = []
    if per_source_unique:
        max_len = max(len(b) for b in per_source_unique)
        for idx in range(max_len):
            for bucket in per_source_unique:
                if idx < len(bucket):
                    auto_selected.append(bucket[idx])

    return inbox_unique + auto_selected[: config.max_candidates_per_run]
