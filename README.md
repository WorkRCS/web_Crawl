# Web Crawl Search

A local-first, self-hosted web crawler and MongoDB-backed search service for AI applications. It does not use a paid web-search API. It discovers pages from seed URLs, sitemaps and page links, stores extracted content in MongoDB, and searches the pages it has indexed.

> **Scope:** This is a local MVP, not a complete index of the global web. No crawler can guarantee access to every site or page. It cannot access private/login-only pages, bypass paywalls or ignore site restrictions. Search operates over your own index. Submit relevant URLs or crawl domains regularly for fresh content. Respect robots.txt, site terms, rate limits, copyright and privacy requirements.

## Features

- MongoDB is the primary database.
- FastAPI endpoints and a browser UI.
- Mongo-backed durable crawl jobs and per-URL tasks; no Redis required for the MVP.
- URL discovery from robots-declared/conventional XML sitemaps and HTML links.
- HTML extraction with Trafilatura and BeautifulSoup fallback.
- PDF, JSON, XML, plain-text and CSV extraction.
- Optional Playwright rendering for JavaScript-heavy pages.
- URL normalization, deduplication, bounded retries, response-size limits and per-domain delays.
- MongoDB text index for keyword search.
- Docker Compose for repeatable local startup.

## Start locally

Requirements: Docker Desktop or Docker Engine + Docker Compose v2, and internet access for public-site crawling.

```bash
git clone https://github.com/WorkRCS/web_Crawl.git
cd web_Crawl
cp .env.example .env
docker compose up --build -d
curl http://localhost:8000/health
```

Open the UI at http://localhost:8000 and API docs at http://localhost:8000/docs.

The API and MongoDB ports bind to 127.0.0.1 by default. MongoDB data persists in the `mongodb_data` Docker volume.

Stop services with `docker compose down`. To delete all local database data (destructive), use `docker compose down -v`.

## Crawl and search

```bash
curl -X POST http://localhost:8000/api/crawl \
  -H 'Content-Type: application/json' \
  -d '{"seed_url":"https://example.com","max_pages":25,"max_depth":2,"same_domain":true}'
```

Use the returned job ID to check progress:

```bash
curl http://localhost:8000/api/jobs/JOB_ID
curl --get 'http://localhost:8000/api/search' --data-urlencode 'q=example domain' --data-urlencode 'limit=10'
```

Endpoints:
- `GET /health` — API and MongoDB health.
- `GET /api/stats` — page, job and queue counts.
- `POST /api/crawl` — enqueue a crawl.
- `GET /api/jobs/{job_id}` — crawl progress.
- `GET /api/search?q=...` — keyword search over indexed pages.

Set `API_KEY` in `.env` to protect `/api/*`; send it in the `X-API-Key` header. Do not expose this development service publicly without authentication, HTTPS, rate limits and production hardening.

## Use your own MongoDB

Set `MONGODB_URI` and `MONGODB_DB` in `.env`. Use a dedicated database and least-privilege database user. For Docker containers connecting to MongoDB on the host, `localhost` inside the container is not the host: use `host.docker.internal` on Docker Desktop or the host gateway on Linux. Do not commit `.env` or credentials.

## Optional JavaScript rendering

The default crawler fetches server-rendered HTML. To enable browser rendering, install the browser extra and Chromium, then set `ENABLE_PLAYWRIGHT=true`:

```bash
pip install -e '.[browser]'
playwright install chromium
```

Browser rendering uses more memory and CPU; enable it selectively.

## Run without Docker

Python 3.11+ and a reachable MongoDB are required.

```bash
python -m venv .venv
# macOS/Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e '.[dev]'
cp .env.example .env
# Set MONGODB_URI=mongodb://localhost:27017 in .env
uvicorn app.main:app --reload
```

In a second terminal run `python -m app.worker`.

## Tests

```bash
pip install -e '.[dev]'
pytest -q
```

Unit tests cover URL normalization, private-network blocking and content extraction. A live crawl smoke test requires a reachable public site and MongoDB.

## Data model

- `pages`: normalized URL, extracted text and crawl metadata. Text is capped to stay below MongoDB's 16 MB document limit.
- `crawl_jobs`: crawl request settings and aggregate progress.
- `crawl_tasks`: durable per-URL queue, attempts and task state.
- `domains`: domain observations and robots-policy timestamps.

The MVP uses MongoDB text search. Semantic/vector search and a complete global web index are not claimed features of this release.

## Production checklist

Before production: secure MongoDB with TLS and least-privilege credentials; set a strong API key or integrate application authentication; put the API behind HTTPS/reverse proxy; configure allow/deny lists, concurrency and domain policies; add monitoring, backups and log rotation; and review every target site's terms and robots rules. Never expose MongoDB publicly.
