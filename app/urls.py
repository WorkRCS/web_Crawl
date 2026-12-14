import hashlib
import ipaddress
import socket
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit


TRACKING_PARAMS = {"fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "ref_src", "igshid"}
SKIP_EXTENSIONS = {
    ".7z", ".avi", ".bin", ".bmp", ".css", ".dmg", ".exe", ".gif", ".ico", ".iso",
    ".jpeg", ".jpg", ".mp3", ".mp4", ".mpeg", ".png", ".rar", ".svg", ".tar", ".tgz",
    ".ttf", ".webm", ".webp", ".woff", ".woff2", ".zip"
}


class UnsafeURLError(ValueError):
    """Raised when a URL is not safe to fetch."""


def normalize_url(url: str, base_url: str | None = None) -> str:
    candidate = urljoin(base_url, url) if base_url else url
    parsed = urlsplit(candidate.strip())
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise UnsafeURLError("Only HTTP and HTTPS URLs are supported")
    if not parsed.hostname:
        raise UnsafeURLError("URL is missing a hostname")
    if parsed.username or parsed.password:
        raise UnsafeURLError("URLs containing credentials are not allowed")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeURLError("Invalid URL port") from exc
    hostname = parsed.hostname.lower().rstrip(".")
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    netloc = host_display
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host_display}:{port}"
    path = parsed.path or "/"
    query_items = [
        (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS and not key.lower().startswith("utm_")
    ]
    return urlunsplit((scheme, netloc, path, urlencode(query_items, doseq=True), ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


def domain_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def is_crawlable_url(url: str) -> bool:
    return not any(urlsplit(url).path.lower().endswith(ext) for ext in SKIP_EXTENSIONS)


def validate_public_url(url: str, allow_private: bool = False) -> str:
    """Reject local/private destinations by default; enforce egress rules at OS level too."""
    normalized = normalize_url(url)
    host = domain_of(normalized)
    if allow_private:
        return normalized
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".localhost", ".local")):
        raise UnsafeURLError("Local hostnames are blocked unless ALLOW_PRIVATE_NETWORKS is enabled")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            addresses = {ipaddress.ip_address(info[4][0]) for info in infos}
        except socket.gaierror as exc:
            raise UnsafeURLError(f"Could not resolve hostname: {host}") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise UnsafeURLError("Private, loopback, link-local and reserved IP destinations are blocked")
    return normalized
