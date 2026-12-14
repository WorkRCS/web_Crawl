from pydantic import BaseModel, Field, HttpUrl


class CrawlRequest(BaseModel):
    seed_url: HttpUrl
    max_pages: int = Field(default=20, ge=1, le=500)
    max_depth: int = Field(default=2, ge=0, le=8)
    same_domain: bool = True


class CrawlAccepted(BaseModel):
    job_id: str
    status: str
    message: str
