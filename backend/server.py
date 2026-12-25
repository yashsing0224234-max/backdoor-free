"""Stateless FastAPI backend for BackdoorFree (hosted on Cloud Run with Firestore + Firebase Auth on client)."""
from __future__ import annotations

import hashlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    from pypdf import PdfReader  # type: ignore
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False

from backend import automation, discovery, drafter

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
FIREBASE_CONFIG_PATH = BASE_DIR / "firebase-applet-config.json"
SUPPORT_CONFIG_PATH = BASE_DIR / "support-config.json"

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<rect width="32" height="32" rx="8" fill="#d93025"/>'
    '<path d="M9 23L22 10M22 10H12M22 10V20" stroke="#fff" stroke-width="2.8" '
    'stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>'
)

DEFAULT_PROFILE: dict[str, Any] = {
    "first_name": "",
    "full_name": "",
    "email": "",
    "linkedin_url": "",
    "portfolio_url": "",
    "github_url": "",
    "headline": "CS student learning Python and C, building web apps, APIs, and DSA projects",
    "role_target": "Software Engineer Intern",
    "skills": "Python, C, Web Development, APIs, DSA, Networking, SQL, Git",
    "experience_level": "intern",
    "location_pref": "Remote India / Remote Anywhere",
    "visa_status": "No sponsorship needed (remote India)",
    "proof": "I build hands-on backend and web projects while sharpening Python, C, and data structures.",
    "education": "B.Tech / Undergraduate in Computer Science",
    "sources": "Sample preview",
}

SAMPLE_LEADS: list[dict[str, Any]] = [
    {
        "id": "sample_eoxs",
        "company": "EOXS",
        "domain": "eoxs.com",
        "summary": "ERP software for steel and metals businesses",
        "founder": "Rajat Jain",
        "founder_role": "Founder and CEO",
        "founder_email": "",
        "email_verified_mx": "",
        "role": "Software Engineer Intern (Python & Odoo)",
        "location": "Fully remote · India",
        "source": "Sample match",
        "source_url": "https://eoxs.com",
        "match_score": 92,
        "badge": "Only 4 wrote this month",
        "reason": "Remote-India software engineering internship involving Python and Odoo.",
        "details": "Strong overlap with Python fundamentals and entry-level engineering focus. Reaching out directly to the founder beats sitting in a portal queue.",
        "what_they_build": "Cloud ERP platform tailored for steel distributors, service centers, and metal processing teams.",
        "hook_hint": "your Software Engineer Intern role for Python and Odoo, fully remote from India",
        "status": "draft",
        "claimed": True,
    },
    {
        "id": "sample_centralapp",
        "company": "CentralApp (Stride)",
        "domain": "centralapp.com",
        "summary": "Websites and business tools for local companies",
        "founder": "Jean-Charles Vanderlinden",
        "founder_role": "Founder",
        "founder_email": "",
        "email_verified_mx": "",
        "role": "Entry-level Product Engineer",
        "location": "Remote · India",
        "source": "Sample match",
        "source_url": "https://centralapp.com",
        "match_score": 86,
        "badge": "Low competition",
        "reason": "Python and web development focus aligns with CentralApp's website and business-tools products.",
        "details": "Great fit for shipping practical product features quickly on a lean remote team.",
        "what_they_build": "All-in-one website builder and digital presence tools for local businesses.",
        "hook_hint": "your remote-India entry-level Product Engineer role at CentralApp",
        "status": "draft",
        "claimed": True,
    },
    {
        "id": "sample_purplecodeai",
        "company": "PurpleCodeAI",
        "domain": "",
        "summary": "Automation software for technical workflows",
        "founder": "Vaibhav Jain",
        "founder_role": "Founder",
        "founder_email": "",
        "email_verified_mx": "",
        "role": "Engineering Intern (Python APIs & UI)",
        "location": "Remote · India",
        "source": "Sample match",
        "source_url": "",
        "match_score": 89,
        "badge": "Strong fit",
        "reason": "Remote-India engineering internship combining Python APIs and lightweight UI work.",
        "details": "Ideal overlap for practicing backend APIs alongside web development fundamentals.",
        "what_they_build": "Automation software that streamlines repetitive technical workflows.",
        "hook_hint": "PurpleCodeAI's remote-India engineering internship across Python APIs and UI work",
        "status": "draft",
        "claimed": True,
    },
    {
        "id": "sample_vats",
        "company": "Vats Mobility",
        "domain": "",
        "summary": "Mobility startup hiring web developers",
        "founder": "Shivam Vats",
        "founder_role": "Founder",
        "founder_email": "",
        "email_verified_mx": "",
        "role": "Web Development Intern",
        "location": "Remote-everywhere",
        "source": "Sample match",
        "source_url": "",
        "match_score": 84,
        "badge": "Nobody wrote yet",
        "reason": "Remote-everywhere web development internship with zero outreach competition recorded yet.",
        "details": "A concise 50-word founder email stands out strongly when inbox volume is low.",
        "what_they_build": "Mobility startup offering a remote web-development internship.",
        "hook_hint": "the remote web-development internship at Vats Mobility",
        "status": "draft",
        "claimed": False,
    },
]

app = FastAPI(title="BackdoorFree API", version="2.2.0")
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_cache_headers(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "public, max-age=300")
    elif p == "/api/config":
        response.headers.setdefault("Cache-Control", "public, max-age=3600")
    elif p == "/favicon.ico":
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    return response


class SearchRequest(BaseModel):
    profile: dict[str, Any] = {}
    sources: list[str] | None = None
    limit: int = 16
    offset: int = 0


class GitHubResearchRequest(BaseModel):
    github: str


class ScrapeUrlRequest(BaseModel):
    url: str
    role: str = ""
    profile: dict[str, Any] = {}


class DraftRequest(BaseModel):
    lead: dict[str, Any]
    profile: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    step: str = "initial"
    tone: str = "short"
    variant: int = 0
    use_llm: bool = False


class ChatEditRequest(BaseModel):
    lead: dict[str, Any]
    profile: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    draft: dict[str, Any]
    step: str = "initial"
    instruction: str


class MxRequest(BaseModel):
    target: str


class ExportCsvRequest(BaseModel):
    leads: list[dict[str, Any]] = []
    profile: dict[str, Any] = {}


def _attach_drafts(lead: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    out = dict(lead)
    drafts: dict[str, Any] = dict(out.get("drafts") or {})
    for step in ("initial", "f1", "f2"):
        if step not in drafts:
            gen = drafter.generate_template_draft(out, profile, step=step, tone="short", variant=0)
            drafts[step] = {
                "subject": gen["subject"],
                "body": gen["body"],
                "tone": "short",
                "is_custom": False,
            }
    out["drafts"] = drafts
    return out


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(content=FAVICON_SVG, media_type="image/svg+xml")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "has_pypdf": HAS_PYPDF, "has_dns": discovery.HAS_DNS}


@app.get("/api/warm")
def warm_caches() -> dict[str, Any]:
    import threading

    def _bg():
        try:
            discovery._load_yc_hiring()
        except Exception:
            pass

    threading.Thread(target=_bg, daemon=True).start()
    return {"ok": True}


def _load_support_config() -> dict[str, str]:
    file_cfg: dict[str, Any] = {}
    if SUPPORT_CONFIG_PATH.exists():
        try:
            loaded = json.loads(SUPPORT_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                file_cfg = loaded
        except Exception:
            file_cfg = {}
    raw_url = (os.environ.get("BMC_URL") or str(file_cfg.get("bmc_url") or "")).strip()
    if raw_url and not raw_url.lower().startswith("https://"):
        import re
        handle = raw_url.lstrip("@")
        if raw_url.lower().startswith("buymeacoffee.com/"):
            raw_url = f"https://{raw_url}"
        elif re.fullmatch(r"[A-Za-z0-9_-]{2,40}", handle):
            raw_url = f"https://buymeacoffee.com/{handle}"
        else:
            raw_url = ""
    creator = (os.environ.get("CREATOR_NAME") or str(file_cfg.get("creator_name") or "BackdoorFree")).strip()[:80]
    return {"bmc_url": raw_url[:300], "creator_name": creator}


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    if not FIREBASE_CONFIG_PATH.exists():
        raise HTTPException(status_code=500, detail="App configuration missing.")
    cfg = json.loads(FIREBASE_CONFIG_PATH.read_text(encoding="utf-8"))
    cfg["support"] = _load_support_config()
    return cfg


@app.get("/api/samples")
def get_samples() -> dict[str, Any]:
    leads = [_attach_drafts(l, DEFAULT_PROFILE) for l in SAMPLE_LEADS]
    return {"profile": DEFAULT_PROFILE, "leads": leads}


@app.post("/api/research-github")
def research_github(req: GitHubResearchRequest) -> dict[str, Any]:
    try:
        info = discovery.research_github_profile(req.github)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not fetch GitHub profile: {exc}")
    return {"profile": info}


class ProfileResearchRequest(BaseModel):
    input: str


@app.post("/api/research-profile")
def research_profile(req: ProfileResearchRequest) -> dict[str, Any]:
    try:
        info = discovery.research_profile_input(req.input)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not process profile input: {exc}")
    return {"profile": info}


@app.post("/api/parse-resume")
async def parse_resume(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await file.read()
    filename = (file.filename or "resume").lower()
    if filename.endswith(".pdf"):
        if not HAS_PYPDF:
            raise HTTPException(status_code=400, detail="PDF parser unavailable.")
        reader = PdfReader(io.BytesIO(raw_bytes))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:8])
    else:
        text = raw_bytes.decode("utf-8", errors="ignore")

    if len(text.strip()) < 20:
        raise HTTPException(status_code=400, detail="Could not extract readable text from this file.")

    parsed = discovery.parse_resume_text(text)
    parsed["filename"] = file.filename or "resume.pdf"
    return {"parsed": parsed}


@app.post("/api/search-startups")
def search_startups(req: SearchRequest) -> dict[str, Any]:
    profile = {**DEFAULT_PROFILE, **(req.profile or {})}
    found = discovery.discover_startups(
        profile,
        sources=req.sources,
        limit=min(60, max(1, req.limit)),
        offset=max(0, req.offset),
    )
    leads_with_email = [item for item in found["leads"] if item.get("founder_email")]
    if leads_with_email:
        with ThreadPoolExecutor(max_workers=min(8, len(leads_with_email))) as pool:
            mx_futs = [(item, pool.submit(discovery.check_mx, item["founder_email"])) for item in leads_with_email]
            for item, fut in mx_futs:
                try:
                    mx = fut.result(timeout=2.5)
                    item["email_verified_mx"] = f"{'valid' if mx.get('valid') else 'invalid'} ({mx.get('provider')})"
                except Exception:
                    item["email_verified_mx"] = ""
    enriched: list[dict[str, Any]] = []
    for item in found["leads"]:
        item["claimed"] = False
        enriched.append(_attach_drafts(item, profile))
    return {
        "stats": found["stats"],
        "totals": found.get("totals", {}),
        "next_offset": found.get("next_offset", req.offset + req.limit),
        "has_more": found.get("has_more", False),
        "leads": enriched,
    }


@app.post("/api/scrape-url")
def scrape_url(req: ScrapeUrlRequest) -> dict[str, Any]:
    if not req.url.strip():
        raise HTTPException(status_code=400, detail="URL is required.")
    try:
        info = discovery.scrape_startup_url(req.url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not fetch URL: {exc}")

    profile = {**DEFAULT_PROFILE, **(req.profile or {})}
    lead_id = "url_" + hashlib.sha1(info["domain"].encode("utf-8")).hexdigest()[:10]
    mx = info["mx"]
    email = info["emails"][0] if info["emails"] else ""
    lead_data = {
        "id": lead_id,
        "company": info["company"],
        "domain": info["domain"],
        "summary": info["summary"][:160],
        "founder": "",
        "founder_role": "Hiring team (verify founder)",
        "founder_email": email,
        "email_verified_mx": f"{'valid' if mx.get('valid') else 'invalid'} ({mx.get('provider')})",
        "role": req.role.strip() or profile.get("role_target") or "Software Engineer",
        "location": profile.get("location_pref") or "Remote",
        "source": "URL Lookup",
        "source_url": info["source_url"],
        "match_score": 80,
        "badge": discovery.classify_email(email) if email else "MX checked",
        "reason": f"Fetched live from {info['domain']}. Found {len(info['emails'])} public email(s).",
        "details": info["summary"],
        "what_they_build": info["summary"],
        "hook_hint": f"what you're building at {info['company']}",
        "status": "draft",
        "claimed": True,
    }
    return {"scraped": info, "lead": _attach_drafts(lead_data, profile)}


@app.post("/api/check-mx")
def check_mx_endpoint(req: MxRequest) -> dict[str, Any]:
    return discovery.check_mx(req.target)


@app.post("/api/draft")
def generate_draft_endpoint(req: DraftRequest) -> dict[str, Any]:
    profile = {**DEFAULT_PROFILE, **(req.profile or {})}
    gen = drafter.generate_draft(
        req.lead, profile, req.settings or {}, step=req.step, tone=req.tone, use_llm=req.use_llm, variant=req.variant
    )
    return {
        "draft": {
            "subject": gen["subject"],
            "body": gen["body"],
            "tone": req.tone,
            "is_custom": False,
        }
    }


@app.post("/api/chat-edit")
def chat_edit_endpoint(req: ChatEditRequest) -> dict[str, Any]:
    profile = {**DEFAULT_PROFILE, **(req.profile or {})}
    result = drafter.apply_chat_instruction(
        req.instruction, req.draft, req.lead, profile, req.settings or {}
    )
    return {
        "reply": result["reply"],
        "action": result["action"],
        "draft": {
            "subject": result["subject"],
            "body": result["body"],
            "tone": "custom",
            "is_custom": True,
        },
    }


@app.post("/api/export/csv")
def export_csv(req: ExportCsvRequest) -> Response:
    profile = {**DEFAULT_PROFILE, **(req.profile or {})}
    leads = [_attach_drafts(l, profile) for l in req.leads]
    csv_text = automation.build_sheet_csv(
        leads,
        lambda lead, step: drafter.generate_template_draft(lead, profile, step=step),
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="backdoor-free-outreach.csv"'},
    )


@app.get("/api/export/apps-script")
def export_apps_script(daily_limit: int = 10, f1_days: int = 4, f2_days: int = 8) -> PlainTextResponse:
    script = automation.generate_apps_script(
        daily_limit=max(1, min(30, daily_limit)),
        f1_days=max(1, min(14, f1_days)),
        f2_days=max(2, min(30, f2_days)),
    )
    return PlainTextResponse(content=script, media_type="text/plain; charset=utf-8")


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))
