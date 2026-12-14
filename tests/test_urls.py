import pytest

from app.urls import (
    UnsafeURLError, domain_of, is_crawlable_url, normalize_url, url_hash,
    validate_public_url,
)


def test_normalize_url_removes_fragment_and_tracking_params():
    assert normalize_url("HTTPS://Example.COM:443/a?utm_source=x&b=2&fbclid=abc#part") == "https://example.com/a?b=2"


def test_normalize_url_resolves_relative_link():
    assert normalize_url("../about", "https://example.com/docs/start") == "https://example.com/about"


def test_url_hash_is_stable_for_equivalent_urls():
    assert url_hash("https://example.com/?utm_campaign=x") == url_hash("https://EXAMPLE.com/")


def test_domain_of():
    assert domain_of("https://www.example.com/path") == "www.example.com"


def test_blocks_non_http_schemes():
    with pytest.raises(UnsafeURLError):
        normalize_url("file:///etc/passwd")


@pytest.mark.parametrize("url", [
    "http://localhost:8000", "http://127.0.0.1",
    "http://192.168.1.1", "http://[::1]/",
])
def test_blocks_private_destinations_by_default(url):
    with pytest.raises(UnsafeURLError):
        validate_public_url(url)


def test_allow_private_is_explicit_opt_in():
    assert validate_public_url("http://127.0.0.1:9000", allow_private=True) == "http://127.0.0.1:9000/"


def test_ignores_common_binary_extensions():
    assert not is_crawlable_url("https://example.com/image.webp")
    assert is_crawlable_url("https://example.com/article")
