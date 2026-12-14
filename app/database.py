from functools import lru_cache

from pymongo import ASCENDING, DESCENDING, TEXT, MongoClient
from pymongo.database import Database

from app.config import settings


@lru_cache(maxsize=1)
def get_client() -> MongoClient:
    return MongoClient(
        settings.mongodb_uri,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
        tz_aware=True,
        appname="web-crawl-search",
    )


def get_db() -> Database:
    return get_client()[settings.mongodb_db]


def ensure_indexes() -> None:
    db = get_db()
    db.pages.create_index([("url_hash", ASCENDING)], unique=True, name="url_hash_unique")
    db.pages.create_index(
        [("title", TEXT), ("description", TEXT), ("text", TEXT)],
        weights={"title": 8, "description": 4, "text": 1},
        name="page_text_search",
    )
    db.pages.create_index([("domain", ASCENDING), ("fetched_at", DESCENDING)])
    db.pages.create_index([("fetched_at", DESCENDING)])
    db.crawl_jobs.create_index([("created_at", DESCENDING)])
    db.crawl_tasks.create_index(
        [("job_id", ASCENDING), ("url_hash", ASCENDING)], unique=True, name="job_url_unique"
    )
    db.crawl_tasks.create_index([("status", ASCENDING), ("next_attempt_at", ASCENDING)])
    db.crawl_tasks.create_index([("job_id", ASCENDING), ("status", ASCENDING)])
    db.domains.create_index([("domain", ASCENDING)], unique=True)


def close_client() -> None:
    if get_client.cache_info().currsize:
        get_client().close()
        get_client.cache_clear()
