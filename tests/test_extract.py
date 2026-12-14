import json

import fitz
import pytest

from app.extract import extract_content


def test_extract_html_title_text_and_links():
    html = b"""<!doctype html><html lang='en'><head><title>Test Page</title>
    <meta name='description' content='A test description'></head>
    <body><nav>Navigation</nav><main><h1>Hello crawler</h1>
    <p>Useful searchable content.</p><a href='/next'>Next page</a>
    <script>secretNoise()</script></main></body></html>"""
    page = extract_content(html, "text/html; charset=utf-8", "https://example.com/start")
    assert page.title == "Test Page"
    assert "Useful searchable content" in page.text
    assert "secretNoise" not in page.text
    assert "https://example.com/next" in page.links
    assert page.description == "A test description"


def test_extract_json():
    body = json.dumps({"name": "Crawler", "features": ["search", "index"]}).encode()
    page = extract_content(body, "application/json", "https://example.com/data.json")
    assert '"Crawler"' in page.text
    assert "search" in page.text


def test_extract_pdf():
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "PDF searchable content")
    raw = document.tobytes()
    document.close()
    extracted = extract_content(raw, "application/pdf", "https://example.com/file.pdf")
    assert "PDF searchable content" in extracted.text


def test_extract_plain_text():
    page = extract_content(b"plain text data", "text/plain", "https://example.com/a.txt")
    assert page.text == "plain text data"


def test_reject_unknown_binary_content():
    with pytest.raises(ValueError, match="Unsupported content type"):
        extract_content(b"\x00\x01\x02", "application/octet-stream", "https://example.com/file.bin")
