import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

import fitz
try:
    import trafilatura
except ImportError:
    trafilatura = None

from bs4 import BeautifulSoup

from app.config import settings
from app.urls import normalize_url


@dataclass
class ExtractedPage:
    title: str = ""
    description: str = ""
    text: str = ""
    links: list[str] = field(default_factory=list)
    canonical_url: str | None = None
    content_type: str = ""
    language: str | None = None


def _clean_text(value: str) -> str:
    value = value.replace("\x00", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r"\n\s*\n\s*\n+", "\n\n", value)
    return value.strip()[:settings.max_text_chars]


def _html_extract(body: bytes, source_url: str) -> ExtractedPage:
    html = body.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    for element in soup(["script", "style", "noscript", "svg", "canvas", "template"]):
        element.decompose()

    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    description_tag = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    description = str(description_tag.get("content", "")) if description_tag else ""
    canonical_tag = soup.find("link", rel=lambda rel: rel and "canonical" in rel)
    canonical = None
    if canonical_tag and canonical_tag.get("href"):
        try:
            canonical = normalize_url(urljoin(source_url, str(canonical_tag["href"])))
        except ValueError:
            pass

    links = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href", "")).strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "data:")):
            continue
        try:
            absolute = normalize_url(urljoin(source_url, href))
        except ValueError:
            continue
        if absolute not in links:
            links.append(absolute)
        if len(links) >= settings.max_links_per_page:
            break

    extracted = None
    if trafilatura is not None:
        extracted = trafilatura.extract(
            html, url=source_url, include_comments=False, include_tables=True,
            favor_precision=True, output_format="txt"
        )
    lang = soup.html.get("lang") if soup.html else None
    return ExtractedPage(
        title=_clean_text(title)[:1000],
        description=_clean_text(description)[:3000],
        text=_clean_text(extracted or soup.get_text(" ", strip=True)),
        links=links,
        canonical_url=canonical,
        content_type="text/html",
        language=str(lang)[:30] if lang else None,
    )


def extract_content(body: bytes, content_type: str, source_url: str) -> ExtractedPage:
    """Extract searchable text from common publicly accessible web document types."""
    mime = content_type.split(";", 1)[0].strip().lower()
    if body.startswith(b"%PDF-") or mime == "application/pdf":
        with fitz.open(stream=body, filetype="pdf") as document:
            text = _clean_text("\n\n".join(page.get_text("text") for page in document))
        return ExtractedPage(title=source_url.rsplit("/", 1)[-1] or source_url,
                             text=text, content_type="application/pdf")

    if mime in {"text/html", "application/xhtml+xml", ""} or b"<html" in body[:500].lower():
        return _html_extract(body, source_url)

    decoded = body.decode("utf-8", errors="replace")
    if mime in {"application/json", "text/json"} or mime.endswith("+json"):
        try:
            decoded = json.dumps(json.loads(decoded), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            pass
        return ExtractedPage(title=source_url, text=_clean_text(decoded),
                             content_type=mime or "application/json")

    if mime in {"application/xml", "text/xml", "application/rss+xml", "application/atom+xml"} or mime.endswith("+xml"):
        soup = BeautifulSoup(decoded, "xml")
        title_node = soup.find("title")
        links = []
        for node in soup.find_all(["loc", "link"]):
            raw = node.get("href") or node.get_text(" ", strip=True)
            if not raw:
                continue
            try:
                link = normalize_url(urljoin(source_url, str(raw)))
            except ValueError:
                continue
            if link not in links:
                links.append(link)
            if len(links) >= settings.max_links_per_page:
                break
        return ExtractedPage(
            title=_clean_text(title_node.get_text(" ", strip=True) if title_node else source_url)[:1000],
            text=_clean_text(soup.get_text(" ", strip=True)), links=links,
            content_type=mime or "application/xml"
        )

    if mime.startswith("text/") or mime in {"application/csv", "application/x-ndjson"}:
        return ExtractedPage(title=source_url, text=_clean_text(decoded),
                             content_type=mime or "text/plain")
    raise ValueError(f"Unsupported content type: {mime or 'unknown'}")
