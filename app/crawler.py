import asyncio
import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.database import get_db
from app.extract import extract_content
from app.urls import domain_of, is_crawlable_url, normalize_url, url_hash, validate_public_url

logger = logging.getLogger("webcrawl.worker")
REDIRECTS = {301, 302, 303, 307, 308}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def enqueue_task(job_id: ObjectId, url: str, depth: int) -> None:
    db = get_db()
    normalized = normalize_url(url)
    digest = url_hash(normalized)
    try:
        db.crawl_tasks.update_one(
            {"job_id": job_id, "url_hash": digest},
            {"$setOnInsert": {
                "job_id": job_id, "url": normalized, "url_hash": digest, "depth": depth,
                "status": "queued", "attempts": 0, "next_attempt_at": utcnow(),
                "created_at": utcnow(), "updated_at": utcnow()
            }},
            upsert=True,
        )
    except DuplicateKeyError:
        logger.debug("Duplicate task ignored: %s", normalized)


def create_crawl_job(seed_url: str, max_pages: int, max_depth: int, same_domain: bool) -> str:
    normalized = validate_public_url(seed_url, allow_private=settings.allow_private_networks)
    if not is_crawlable_url(normalized):
        raise ValueError("The seed URL points to an excluded binary file type")
    now = utcnow()
    result = get_db().crawl_jobs.insert_one({
        "seed_url": normalized, "seed_domain": domain_of(normalized), "status": "queued",
        "max_pages": max_pages, "max_depth": max_depth, "same_domain": same_domain,
        "pages_crawled": 0, "pages_failed": 0, "created_at": now, "updated_at": now
    })
    enqueue_task(result.inserted_id, normalized, 0)
    return str(result.inserted_id)


class FetchError(RuntimeError):
    pass


class CrawlerWorker:
    def __init__(self) -> None:
        self.worker_id = f"worker-{ObjectId()}"
        self.robots_cache: dict[str, tuple[RobotFileParser, float, float, bool]] = {}
        self.last_request: dict[str, float] = {}
        self.client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(
            headers={"User-Agent": settings.user_agent,
                     "Accept": "text/html,application/pdf,application/json,text/plain,application/xml,*/*;q=0.4"},
            timeout=httpx.Timeout(settings.request_timeout_seconds),
            follow_redirects=False,
            trust_env=False,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.client:
            await self.client.aclose()

    async def _delay(self, domain: str, policy_delay: float = 0.0) -> None:
        minimum = max(settings.domain_delay_seconds, policy_delay)
        previous = self.last_request.get(domain)
        if previous is not None:
            wait = minimum - (time.monotonic() - previous)
            if wait > 0:
                await asyncio.sleep(wait)
        self.last_request[domain] = time.monotonic()

    async def _robots(self, url: str) -> tuple[RobotFileParser, float, bool]:
        parsed = urlsplit(url)
        domain = domain_of(url)
        cached = self.robots_cache.get(domain)
        if cached and time.monotonic() - cached[2] < 1800:
            return cached[0], cached[1], cached[3]

        robots_url = urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
        parser = RobotFileParser()
        parser.set_url(robots_url)
        lines: list[str] = []
        allowed = True
        delay = settings.domain_delay_seconds
        try:
            safe_robots_url = validate_public_url(
                robots_url, allow_private=settings.allow_private_networks
            )
            await self._delay(domain)
            assert self.client is not None
            response = await self.client.get(safe_robots_url)
            if response.status_code in {401, 403}:
                allowed = False
            elif response.status_code == 404:
                lines = []
            elif response.status_code >= 500 or response.status_code in REDIRECTS:
                allowed = False
            elif response.status_code < 400:
                lines = response.text.splitlines()
            else:
                allowed = False
        except Exception as exc:
            # Fail closed if robots policy cannot be verified.
            logger.info("Could not verify robots.txt for %s: %s", domain, type(exc).__name__)
            allowed = False
        parser.parse(lines)
        crawl_delay = parser.crawl_delay(settings.user_agent) or parser.crawl_delay("*")
        if crawl_delay is not None:
            delay = max(delay, float(crawl_delay))
        self.robots_cache[domain] = (parser, delay, time.monotonic(), allowed)
        get_db().domains.update_one(
            {"domain": domain},
            {"$set": {"robots_checked_at": utcnow(), "updated_at": utcnow()}},
            upsert=True,
        )
        return parser, delay, allowed

    async def _fetch(self, url: str, delay: float = 0.0,
                     conditional: dict[str, str] | None = None):
        assert self.client is not None
        current = url
        for hop in range(settings.max_redirects + 1):
            current = validate_public_url(current, settings.allow_private_networks)
            await self._delay(domain_of(current), delay)
            try:
                async with self.client.stream("GET", current,
                                              headers=conditional if hop == 0 else None) as response:
                    if response.status_code in REDIRECTS:
                        location = response.headers.get("location")
                        if not location or hop >= settings.max_redirects:
                            raise FetchError("Redirect limit reached or Location missing")
                        current = normalize_url(location, current)
                        continue
                    headers = {k.lower(): v for k, v in response.headers.items()}
                    if response.status_code == 304:
                        return b"", headers.get("content-type", ""), current, 304, headers
                    if response.status_code == 429 or response.status_code >= 500:
                        raise FetchError(f"Temporary HTTP status {response.status_code}")
                    if response.status_code >= 400:
                        raise FetchError(f"HTTP status {response.status_code}")
                    length = response.headers.get("content-length")
                    if length and int(length) > settings.max_response_bytes:
                        raise FetchError("Response exceeds MAX_RESPONSE_BYTES")
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > settings.max_response_bytes:
                            raise FetchError("Response exceeds MAX_RESPONSE_BYTES")
                        chunks.append(chunk)
                    return b"".join(chunks), headers.get("content-type", ""), current, response.status_code, headers
            except httpx.TimeoutException as exc:
                raise FetchError("Request timed out") from exc
            except httpx.HTTPError as exc:
                raise FetchError(f"Network error: {type(exc).__name__}") from exc
        raise FetchError("Could not fetch URL")

    async def _render_javascript(self, url: str) -> bytes | None:
        if not settings.enable_playwright:
            return None
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.warning("ENABLE_PLAYWRIGHT=true but Playwright is not installed")
            return None
        browser = None
        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                context = await browser.new_context(user_agent=settings.user_agent)
                page = await context.new_page()

                async def guard_route(route) -> None:
                    try:
                        await asyncio.to_thread(
                            validate_public_url,
                            route.request.url,
                            settings.allow_private_networks,
                        )
                    except Exception:
                        await route.abort()
                    else:
                        await route.continue_()

                await page.route("**/*", guard_route)
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=int(settings.request_timeout_seconds * 1000),
                )
                try:
                    await page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                html = await page.content()
                await context.close()
                await browser.close()
                browser = None
                return html.encode("utf-8")
        except Exception as exc:
            logger.info("JavaScript rendering failed for %s: %s", url, type(exc).__name__)
            return None
        finally:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass

    async def _sitemap_urls(self, url: str, job: dict, parser: RobotFileParser,
                            delay: float) -> list[str]:
        parsed = urlsplit(url)
        origin = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        candidates = (parser.site_maps() or [origin + "/sitemap.xml"])[:10]
        discovered: list[str] = []
        visited: set[str] = set()
        max_discovered = min(2000, max(100, int(job["max_pages"]) * 10))
        while candidates and len(discovered) < max_discovered:
            sitemap = candidates.pop(0)
            try:
                sitemap = validate_public_url(sitemap, settings.allow_private_networks)
                if sitemap in visited:
                    continue
                visited.add(sitemap)
                if job.get("same_domain", True) and domain_of(sitemap) != job["seed_domain"]:
                    continue
                body, _mime, _final, _status, _headers = await self._fetch(sitemap, delay)
                root = ET.fromstring(body)
                root_type = root.tag.rsplit("}", 1)[-1].lower()
                locs = [(n.text or "").strip() for n in root.iter()
                        if n.tag.rsplit("}", 1)[-1].lower() == "loc" and (n.text or "").strip()]
                if root_type == "sitemapindex":
                    candidates.extend(locs[:10])
                    continue
                for target in locs:
                    try:
                        target = validate_public_url(target, settings.allow_private_networks)
                    except (ValueError, OSError):
                        continue
                    if job.get("same_domain", True) and domain_of(target) != job["seed_domain"]:
                        continue
                    if is_crawlable_url(target):
                        discovered.append(target)
            except Exception as exc:
                logger.debug("Skipping sitemap %s: %s", sitemap, type(exc).__name__)
        return discovered[:max_discovered]

    async def process(self, task: dict) -> None:
        db = get_db()
        job_id = task["job_id"]
        job = db.crawl_jobs.find_one({"_id": job_id})
        if not job or job.get("status") in {"cancelled", "completed", "failed"}:
            db.crawl_tasks.update_one({"_id": task["_id"]},
                                      {"$set": {"status": "skipped", "updated_at": utcnow()}})
            return
        if int(job["pages_crawled"]) >= int(job["max_pages"]):
            db.crawl_tasks.update_one({"_id": task["_id"]},
                                      {"$set": {"status": "skipped", "updated_at": utcnow()}})
            self._finalize(job_id)
            return

        url = task["url"]
        now = utcnow()
        try:
            parser, delay, robots_ok = await self._robots(url)
            if not robots_ok or not parser.can_fetch(settings.user_agent, url):
                db.crawl_tasks.update_one(
                    {"_id": task["_id"]},
                    {"$set": {"status": "blocked_robots", "error": "Disallowed by robots.txt",
                              "updated_at": now}},
                )
                self._finalize(job_id)
                return

            old = db.pages.find_one({"url_hash": url_hash(url)},
                                    {"etag": 1, "last_modified": 1})
            conditional = {}
            if old and old.get("etag"):
                conditional["If-None-Match"] = old["etag"]
            if old and old.get("last_modified"):
                conditional["If-Modified-Since"] = old["last_modified"]

            body, mime, final_url, status_code, headers = await self._fetch(
                url, delay, conditional or None
            )
            now = utcnow()
            if status_code == 304:
                db.pages.update_one({"url_hash": url_hash(url)},
                                    {"$set": {"fetched_at": now, "http_status": 304}})
                page_links: list[str] = []
                page_title = ""
                canonical = final_url
            else:
                page = extract_content(body, mime, final_url)
                if (
                    settings.enable_playwright
                    and mime.lower().startswith(("text/html", "application/xhtml+xml"))
                    and len(page.text) < settings.playwright_min_text_chars
                ):
                    rendered = await self._render_javascript(final_url)
                    if rendered:
                        rendered_page = extract_content(rendered, "text/html", final_url)
                        if len(rendered_page.text) > len(page.text):
                            page = rendered_page
                canonical = page.canonical_url or final_url
                page_links = page.links
                page_title = page.title
                digest = url_hash(canonical)
                db.pages.update_one(
                    {"url_hash": digest},
                    {"$set": {
                        "url_hash": digest, "url": canonical, "fetched_url": final_url,
                        "domain": domain_of(canonical), "title": page.title[:1000],
                        "description": page.description[:3000],
                        "text": page.text[:settings.max_text_chars],
                        "content_type": page.content_type or mime, "language": page.language,
                        "http_status": status_code, "etag": headers.get("etag"),
                        "last_modified": headers.get("last-modified"),
                        "links_count": len(page.links), "fetched_at": now,
                    }, "$setOnInsert": {"first_seen_at": now}},
                    upsert=True,
                )

            db.crawl_tasks.update_one(
                {"_id": task["_id"]},
                {"$set": {"status": "completed", "final_url": final_url,
                          "title": page_title, "updated_at": now}},
            )
            db.crawl_jobs.update_one(
                {"_id": job_id},
                {"$inc": {"pages_crawled": 1},
                 "$set": {"status": "running", "updated_at": now}},
            )

            depth = int(task.get("depth", 0))
            if depth == 0:
                for target in await self._sitemap_urls(final_url, job, parser, delay):
                    enqueue_task(job_id, target, 1)
            if depth < int(job["max_depth"]):
                for target in page_links:
                    if not is_crawlable_url(target):
                        continue
                    if job.get("same_domain", True) and domain_of(target) != job["seed_domain"]:
                        continue
                    try:
                        target = validate_public_url(target, settings.allow_private_networks)
                        enqueue_task(job_id, target, depth + 1)
                    except (ValueError, OSError):
                        continue
            self._finalize(job_id)
        except Exception as exc:
            attempts = int(task.get("attempts", 0)) + 1
            retry = attempts < settings.worker_max_retries
            update = {
                "attempts": attempts, "updated_at": utcnow(),
                "error": f"{type(exc).__name__}: {str(exc)[:400]}",
                "status": "queued" if retry else "failed",
            }
            if retry:
                update["next_attempt_at"] = utcnow() + timedelta(seconds=min(300, 2 ** attempts * 5))
            db.crawl_tasks.update_one({"_id": task["_id"]}, {"$set": update})
            if not retry:
                db.crawl_jobs.update_one({"_id": job_id},
                                         {"$inc": {"pages_failed": 1},
                                          "$set": {"updated_at": utcnow()}})
                self._finalize(job_id)
            logger.exception("Crawl task failed for %s", url)

    def _finalize(self, job_id: ObjectId) -> None:
        db = get_db()
        job = db.crawl_jobs.find_one({"_id": job_id})
        if not job or job.get("status") in {"cancelled", "completed", "failed"}:
            return
        if int(job["pages_crawled"]) >= int(job["max_pages"]):
            db.crawl_tasks.update_many(
                {"job_id": job_id, "status": "queued"},
                {"$set": {"status": "skipped", "updated_at": utcnow()}},
            )
        remaining = db.crawl_tasks.count_documents(
            {"job_id": job_id, "status": {"$in": ["queued", "running"]}}
        )
        if remaining == 0:
            crawled = int(job.get("pages_crawled", 0))
            failed = int(job.get("pages_failed", 0))
            state = "completed" if crawled > 0 or failed == 0 else "failed"
            db.crawl_jobs.update_one(
                {"_id": job_id},
                {"$set": {"status": state, "finished_at": utcnow(), "updated_at": utcnow()}},
            )

    async def run_forever(self) -> None:
        logger.info("Crawler worker %s started", self.worker_id)
        while True:
            now = utcnow()
            task = get_db().crawl_tasks.find_one_and_update(
                {"status": "queued", "next_attempt_at": {"$lte": now}},
                {"$set": {"status": "running", "worker_id": self.worker_id,
                          "started_at": now, "updated_at": now}},
                sort=[("next_attempt_at", 1), ("created_at", 1)],
                return_document=ReturnDocument.AFTER,
            )
            if task is None:
                await asyncio.sleep(settings.worker_poll_seconds)
                continue
            await self.process(task)
