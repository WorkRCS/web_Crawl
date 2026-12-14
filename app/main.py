import hmac
from datetime import datetime, timezone
from pathlib import Path

from bson import ObjectId
from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import FileResponse
from pymongo.errors import PyMongoError

from app.config import settings
from app.crawler import create_crawl_job
from app.database import close_client, ensure_indexes, get_db
from app.schemas import CrawlAccepted, CrawlRequest

app = FastAPI(
    title="Web Crawl Search",
    description="Self-hosted crawler and MongoDB-backed search API. Results come from pages you have crawled.",
    version="0.1.0",
)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def check_api_key(x_api_key: str | None = Header(default=None)) -> None:
    if settings.api_key and not hmac.compare_digest(x_api_key or "", settings.api_key):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid or missing API key")


def json_safe_datetime(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return value


@app.on_event("startup")
def startup() -> None:
    ensure_indexes()


@app.on_event("shutdown")
def shutdown() -> None:
    close_client()


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    try:
        get_db().command("ping")
        return {"status": "ok", "database": "connected", "database_name": settings.mongodb_db}
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="MongoDB is unavailable") from exc


@app.post("/api/crawl", response_model=CrawlAccepted, dependencies=[Depends(check_api_key)])
def start_crawl(request: CrawlRequest):
    try:
        job_id = create_crawl_job(str(request.seed_url), request.max_pages,
                                  request.max_depth, request.same_domain)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail="Could not create crawl job") from exc
    return CrawlAccepted(job_id=job_id, status="queued",
                         message="Crawl job queued. The worker will process it.")


@app.get("/api/jobs/{job_id}", dependencies=[Depends(check_api_key)])
def get_job(job_id: str):
    if not ObjectId.is_valid(job_id):
        raise HTTPException(status_code=400, detail="Invalid job ID")
    db = get_db()
    job = db.crawl_jobs.find_one({"_id": ObjectId(job_id)}, {"_id": 0})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    task_counts = {
        row["_id"]: row["count"]
        for row in db.crawl_tasks.aggregate([
            {"$match": {"job_id": ObjectId(job_id)}},
            {"$group": {"_id": "$status", "count": {"$sum": 1}}},
        ])
    }
    job["task_counts"] = task_counts
    return {key: json_safe_datetime(value) for key, value in job.items()}


@app.get("/api/search", dependencies=[Depends(check_api_key)])
def search(q: str = Query(min_length=1, max_length=300),
           limit: int = Query(default=10, ge=1, le=50)):
    db = get_db()
    try:
        cursor = db.pages.find(
            {"$text": {"$search": q}},
            {"url": 1, "title": 1, "description": 1, "text": 1, "domain": 1,
             "fetched_at": 1, "score": {"$meta": "textScore"}},
        ).sort([("score", {"$meta": "textScore"})]).limit(limit)
        results = []
        for item in cursor:
            results.append({
                "url": item.get("url", ""),
                "title": item.get("title") or item.get("url", "Untitled page"),
                "description": item.get("description", ""),
                "snippet": item.get("text", "")[:360].strip(),
                "domain": item.get("domain", ""),
                "fetched_at": json_safe_datetime(item.get("fetched_at")),
                "score": item.get("score"),
            })
        return {"query": q, "count": len(results), "results": results}
    except PyMongoError as exc:
        raise HTTPException(status_code=503,
                            detail="Search failed. Check MongoDB and its text index.") from exc


@app.get("/api/stats", dependencies=[Depends(check_api_key)])
def stats():
    db = get_db()
    return {
        "pages": db.pages.count_documents({}),
        "jobs": db.crawl_jobs.count_documents({}),
        "queued_tasks": db.crawl_tasks.count_documents({"status": "queued"}),
        "failed_tasks": db.crawl_tasks.count_documents({"status": "failed"}),
        "blocked_by_robots": db.crawl_tasks.count_documents({"status": "blocked_robots"}),
    }
