from fastapi import FastAPI, APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import StreamingResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from pathlib import Path
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
import uuid
from datetime import datetime, timedelta
import asyncio
import httpx
import re
import csv
from io import StringIO

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# MongoDB connection
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Create the main app without a prefix
app = FastAPI()

# Create a router with the /api prefix
api_router = APIRouter(prefix="/api")

# logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("backend")

ARXIV_SEARCH = "https://arxiv.org/search/advanced"
ARXIV_ENDORSERS = "https://arxiv.org/auth/show-endorsers/{}"  # format with paper id
USER_AGENT = "quant-ph-endorser-scraper/0.3 (contact: none)"

# -------------------- Models --------------------
class ScrapeRequest(BaseModel):
    # If auto_window is True, from_date/to_date are ignored and computed server-side
    auto_window: bool = True
    from_date: Optional[str] = None
    to_date: Optional[str] = None
    run_all: bool = True
    size: int = 200
    max_pages: Optional[int] = None
    batch_size: int = 1000
    endorser_only: bool = True
    category: str = "quant-ph"  # arXiv subject id to both search and check for endorsement

class Job(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: str = "queued"  # queued | running | done | error
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    params: Dict[str, Any] = {}

    total_results: Optional[int] = None
    pages_total: Optional[int] = None
    pages_fetched: int = 0

    processed_papers: int = 0
    authors_found: int = 0

    batch_size: int = 1000
    batches_ready: int = 0

    percent_complete: float = 0.0
    error: Optional[str] = None

class Person(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    job_id: str
    name: str
    paper_id: str
    paper_title: str
    paper_abs_url: str
    possible_email: Optional[str] = None
    source: str = "arxiv"
    
    email_draft: Optional[str] = None

email_regex = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# -------------------- Helpers --------------------
async def fetch_page(session: httpx.AsyncClient, url: str, params: Optional[Dict[str, Any]] = None) -> str:
    r = await session.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    return r.text

# Parse search results for papers

def parse_results_html(html: str) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    # split into result list items
    for li in re.split(r"<li class=\"arxiv-result\">", html)[1:]:
        # paper id & title
        m_id = re.search(r'href=\"https://arxiv.org/abs/([0-9.]+)\"', li)
        paper_id = m_id.group(1) if m_id else ""
        m_title = re.search(r'<p class=\"title[\s\S]*?\>([\s\S]*?)</p>', li)
        title = re.sub(r"\s+", " ", re.sub(r"<.*?>", "", m_title.group(1)).strip()) if m_title else ""
        abs_url = f"https://arxiv.org/abs/{paper_id}" if paper_id else ""
        # authors: from <p class="authors"> ... <a>Author</a>, <a>...</a>
        authors_block = re.search(r'<p class=\"authors\">([\s\S]*?)</p>', li)
        authors: List[str] = []
        if authors_block:
            authors = [re.sub(r"\s+", " ", re.sub(r"<.*?>", "", a)).strip()
                       for a in re.findall(r'<a[^>]*>([^<]+)</a>', authors_block.group(1))]
        items.append({"paper_id": paper_id, "title": title, "abs_url": abs_url, "authors": authors})
    return items


# Extract abstract short quote
def extract_abstract_quote(abs_html: str, max_words: int = 24) -> str:
    m = re.search(r"<blockquote class=\"abstract[\s\S]*?</blockquote>", abs_html)
    if not m:
        return ""
    text = re.sub(r"<.*?>", " ", m.group(0))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^Abstract:?\s*", "", text, flags=re.IGNORECASE)
    words = text.split()
    snippet = " ".join(words[:max_words])
    return snippet



# Heuristic match of an author's name to the best email from a list
def match_email_to_name(author_name: str, emails: List[str]) -> Optional[str]:
    if not emails:
        return None
    name = author_name.strip().lower()
    # strip accents
    try:
        import unicodedata
        name = ''.join(c for c in unicodedata.normalize('NFKD', name) if not unicodedata.combining(c))
    except Exception:
        pass
    # tokens
    tokens = [t for t in re.split(r"[^a-z]+", name) if t]
    if not tokens:
        return None
    first = tokens[0]
    last = tokens[-1]
    initials = ''.join(t[0] for t in tokens if t)

    def score(email: str) -> int:
        local = email.split('@',1)[0].lower()
        # basic normalization
        local_norm = re.sub(r'[^a-z]', '', local)
        s = 0
        # exact patterns
        if local == first or local == last: s += 4
        if local == first+last or local == f"{first}.{last}" or local == f"{first}_{last}": s += 6
        if local == last+first or local == f"{last}.{first}" or local == f"{last}_{first}": s += 5
        if local_norm == first+last: s += 4
        if local_norm == last+first: s += 3
        # contains tokens
        if first in local: s += 2
        if last in local: s += 3
        # initials
        if initials and initials in local.replace('.',''): s += 2
        # penalty for numbers-only or no letters
        if not re.search(r"[a-z]", local): s -= 5
        return s

    best = max(emails, key=score)
    # require at least minimal alignment: last name present or first+last form
    local = best.split('@',1)[0].lower()
    if last not in local and (first not in local and not re.search(fr"{first}[^a-z]*{last}", local)):
        # low confidence; return None
        return None
    return best

async def try_extract_email_from_abs(session: httpx.AsyncClient, abs_url: str) -> (Optional[str], Optional[str]):
    try:
        html = await fetch_page(session, abs_url)
        emails = email_regex.findall(html)
        # Unique & order preserved
        seen = set()
        uniq = []
        for e in emails:
            if e not in seen:
                seen.add(e)
                uniq.append(e)
        quote = extract_abstract_quote(html)
        return (uniq, quote)
    except Exception:
        return ([], None)

# Parse endorsers page; return list of (author_name, can_category: bool)
def parse_endorsers_page(html: str, category: str) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    rows = re.findall(r"<tr>[\s\S]*?</tr>", html)
    for row in rows:
        name_m = re.search(r"<td[^>]*>\s*<b>([^<:]+):</b>\s*</td>", row)
        if not name_m:
            continue
        name = name_m.group(1).strip()
        can_block_m = re.search(r"Can endorse for\s*<b>([^<]+)</b>", row)
        if not can_block_m:
            results.append({"name": name, "ok": False})
            continue
        cats_str = can_block_m.group(1)
        ok = any(cat.strip() == category for cat in cats_str.split(','))
        results.append({"name": name, "ok": ok})
    return results

def build_email_draft(name: str, title: str, quote: str, category: str) -> str:
    base = f"Hi {name}, I truly enjoyed your paper on {title}, it sparked several ideas, and I’ve been following your work for some time. "
    if quote:
        base += f"\"{quote}\" "
    base += f"Would you consider endorsing my upcoming {category} submission? Happy to share a short abstract and context if helpful."
    return base

# Compute eligibility window dates (5 years ago to 3 months ago)
def compute_auto_window() -> (str, str):
    today = datetime.utcnow().date()
    to_date = today - timedelta(days=90)  # ~3 months
    from_date = today - timedelta(days=1825)  # ~5 years
    return from_date.isoformat(), to_date.isoformat()

# -------------------- Scrape Job --------------------
async def scrape_job(job_id: str, params: ScrapeRequest):
    try:
        await db.jobs.update_one({"id": job_id}, {"$set": {"status": "running", "updated_at": datetime.utcnow(), "batch_size": params.batch_size}})
        async with httpx.AsyncClient(follow_redirects=True) as session:
            # dates
            if params.auto_window:
                from_date, to_date = compute_auto_window()
            else:
                from_date = params.from_date or compute_auto_window()[0]
                to_date = params.to_date or compute_auto_window()[1]

            # First page to get counts
            q = {
                "advanced": "",
                "terms-0-operator": "AND",
                "terms-0-term": "",
                "terms-0-field": "title",
                "classification-physics": "y",
                "classification-physics_archives": params.category,
                "classification-include_cross_list": "exclude",
                "date-filter_by": "date_range",
                "date-from_date": from_date,
                "date-to_date": to_date,
                "date-date_type": "submitted_date",
                "abstracts": "show",
                "size": str(params.size),
                "order": "-announced_date_first",
                "start": "0",
            }
            first_html = await fetch_page(session, ARXIV_SEARCH, q)
            m_count = re.search(r"Showing .*? of ([0-9,]+) results", first_html)
            total_results = int(m_count.group(1).replace(",", "")) if m_count else 0
            pages_total = (total_results + params.size - 1) // params.size
            await db.jobs.update_one({"id": job_id}, {"$set": {"total_results": total_results, "pages_total": pages_total}})

            # Determine page indices
            if params.run_all:
                page_indices = list(range(pages_total))
            else:
                max_pages = params.max_pages or 1
                page_indices = list(range(min(max_pages, pages_total)))

            endorsers_accum: List[Dict[str, Any]] = []
            processed_papers = 0
            pages_fetched = 0

            for pidx in page_indices:
                q["start"] = str(pidx * params.size)
                html = first_html if pidx == 0 else await fetch_page(session, ARXIV_SEARCH, q)
                rows = parse_results_html(html)

                for row in rows:
                    paper_id = row.get("paper_id")
                    if not paper_id:
                        continue
                    # NOTE: Modified to use ALL authors from search results (not endorsers-only)
                    author_flags = [{'name': a, 'ok': True} for a in row.get('authors', [])]

                    # fetch abs for quote/email once per paper
                    emails_on_abs, quote = await try_extract_email_from_abs(session, row.get("abs_url", ""))

                    # Select endorsers only
                    selected = [a for a in author_flags if a.get("ok")]
                    for a in selected:
                        matched = match_email_to_name(a["name"], emails_on_abs)
                        draft = build_email_draft(a["name"], row.get("title", ""), quote or "", params.category)
                        endorsers_accum.append({
                            "id": str(uuid.uuid4()),
                            "job_id": job_id,
                            "name": a["name"],
                            "paper_id": paper_id,
                            "paper_title": row.get("title", ""),
                            "paper_abs_url": row.get("abs_url", ""),
                            "possible_email": matched,
                            "source": "arxiv",
                            
                            "email_draft": draft,
                        })

                    processed_papers += 1
                    if processed_papers % 20 == 0:
                        if endorsers_accum:
                            await db.people.insert_many(endorsers_accum)
                            endorsers_accum.clear()
                        authors_found = await db.people.count_documents({"job_id": job_id})
                        percent = (processed_papers / total_results) * 100 if total_results else 0.0
                        batches_ready = authors_found // params.batch_size
                        await db.jobs.update_one({"id": job_id}, {"$set": {
                            "pages_fetched": pages_fetched,
                            "processed_papers": processed_papers,
                            "authors_found": authors_found,
                            "percent_complete": round(percent, 2),
                            "batches_ready": int(batches_ready),
                            "updated_at": datetime.utcnow(),
                        }})
                        await asyncio.sleep(0.1)

                pages_fetched += 1
                if endorsers_accum:
                    await db.people.insert_many(endorsers_accum)
                    endorsers_accum.clear()
                authors_found = await db.people.count_documents({"job_id": job_id})
                percent = (processed_papers / total_results) * 100 if total_results else 0.0
                batches_ready = authors_found // params.batch_size
                await db.jobs.update_one({"id": job_id}, {"$set": {
                    "pages_fetched": pages_fetched,
                    "processed_papers": processed_papers,
                    "authors_found": authors_found,
                    "percent_complete": round(percent, 2),
                    "batches_ready": int(batches_ready),
                    "updated_at": datetime.utcnow(),
                }})
                await asyncio.sleep(0.2)

        await db.jobs.update_one({"id": job_id}, {"$set": {"status": "done", "updated_at": datetime.utcnow()}})
    except Exception as e:
        logger.exception("scrape_job failed")
        await db.jobs.update_one({"id": job_id}, {"$set": {"status": "error", "error": str(e), "updated_at": datetime.utcnow()}})

# -------------------- API --------------------
@api_router.post("/scrape/start", response_model=Job)
async def start_scrape(req: ScrapeRequest, background_tasks: BackgroundTasks):
    job = Job(params=req.dict(), batch_size=req.batch_size)
    await db.jobs.insert_one(job.dict())
    background_tasks.add_task(scrape_job, job.id, req)
    return job

@api_router.get("/scrape/jobs", response_model=List[Job])
async def list_jobs():
    docs = await db.jobs.find().sort("created_at", -1).limit(20).to_list(20)
    return [Job(**d) for d in docs]

@api_router.get("/scrape/job/{job_id}", response_model=Job)
async def get_job(job_id: str):
    d = await db.jobs.find_one({"id": job_id})
    if not d:
        raise HTTPException(status_code=404, detail="Job not found")
    return Job(**d)

@api_router.get("/scrape/people/{job_id}")
async def people_for_job(job_id: str, offset: int = 0, limit: int = 100):
    cursor = db.people.find({"job_id": job_id}).skip(offset).limit(limit)
    out = []
    async for p in cursor:
        p["_id"] = None
        out.append(p)
    return out

@api_router.get("/scrape/batches/{job_id}")
async def batches_for_job(job_id: str):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    count = await db.people.count_documents({"job_id": job_id})
    batch_size = job.get("batch_size", 1000)
    total_batches = (count + batch_size - 1) // batch_size
    return {"count": count, "batch_size": batch_size, "total_batches": total_batches}

@api_router.get("/scrape/export/{job_id}")
async def export_csv(job_id: str, offset: int = 0, limit: int = 1000):
    cursor = db.people.find({"job_id": job_id}).skip(offset).limit(limit)
    rows = []
    async for p in cursor:
        rows.append(p)
    if not rows:
        raise HTTPException(status_code=404, detail="No data to export for that slice")

    def stream():
        buffer = StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["name", "email", "paper_title", "paper_id", "paper_abs_url", "email_draft"]) 
        for r in rows:
            writer.writerow([
                r.get("name", ""),
                r.get("possible_email", ""),
                r.get("paper_title", ""),
                r.get("paper_id", ""),
                r.get("paper_abs_url", ""),
                r.get("email_draft", ""),
            ])
        buffer.seek(0)
        yield buffer.read()

    batch_idx = offset // limit
    return StreamingResponse(stream(), media_type="text/csv", headers={"Content-Disposition": f"attachment; filename=authors-{job_id}-batch{batch_idx+1}.csv"})

@api_router.post("/enrich/start")
async def start_enrich(job_id: str):
    job = await db.jobs.find_one({"id": job_id})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"message": "Enrichment queued (placeholder)", "job_id": job_id}

@api_router.get("/")
async def root():
    return {"message": "Backend OK"}

# Include the router in the main app
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()