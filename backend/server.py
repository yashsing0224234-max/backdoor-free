"""Stateless FastAPI backend for BackdoorFree (hosted on Cloud Run with Firestore + Firebase Auth on client)."""
from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import io
import json
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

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

MAX_RESUME_BYTES = 5 * 1024 * 1024  # 5 MB hard cap against memory DoS
ALLOWED_RESUME_EXTS = (".pdf", ".txt", ".md")

ALLOWED_ORIGINS = [
    "https://reachfounders.cloud.run",
    "https://backdoorfree.cloud.run",
    "https://backdoor-free-573573129390.asia-east1.run.app",
    "https://backdoor-free-fhv2lalwra-de.a.run.app",
    "http://localhost:8787",
    "http://localhost:8080",
    "http://localhost:8000",
    "http://127.0.0.1:8787",
]

# Zero 'unsafe-inline' in script-src: protects against XSS while keeping Firebase Auth & Google Fonts working
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' https://www.gstatic.com https://apis.google.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: https:; "
    "connect-src 'self' https://*.googleapis.com https://*.firebaseio.com https://*.firebaseapp.com "
    "https://identitytoolkit.googleapis.com https://securetoken.googleapis.com https://firestore.googleapis.com; "
    "frame-src https://*.firebaseapp.com https://accounts.google.com https://apis.google.com; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)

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
        "badge": "Sample · Python",
        "reason": "Remote-India software engineering internship involving Python and Odoo.",
        "details": "Strong overlap with Python fundamentals and entry-level engineering focus. Reaching out directly to the founder beats sitting in a portal queue.",
        "what_they_build": "Cloud ERP platform tailored for steel distributors, service centers, and metal processing teams.",
        "hook_hint": "your Software Engineer Intern role for Python and Odoo, fully remote from India",
        "freshness_label": "Sample",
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
        "badge": "Sample · Product",
        "reason": "Python and web development focus aligns with CentralApp's website and business-tools products.",
        "details": "Great fit for shipping practical product features quickly on a lean remote team.",
        "what_they_build": "All-in-one website builder and digital presence tools for local businesses.",
        "hook_hint": "your remote-India entry-level Product Engineer role at CentralApp",
        "freshness_label": "Sample",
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
        "badge": "Sample · APIs",
        "reason": "Remote-India engineering internship combining Python APIs and lightweight UI work.",
        "details": "Ideal overlap for practicing backend APIs alongside web development fundamentals.",
        "what_they_build": "Automation software that streamlines repetitive technical workflows.",
        "hook_hint": "PurpleCodeAI's remote-India engineering internship across Python APIs and UI work",
        "freshness_label": "Sample",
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
        "badge": "Sample · Web",
        "reason": "Remote-everywhere web development internship ideal for a short founder note.",
        "details": "A concise 50-word founder email stands out strongly when inbox volume is low.",
        "what_they_build": "Mobility startup offering a remote web-development internship.",
        "hook_hint": "the remote web-development internship at Vats Mobility",
        "freshness_label": "Sample",
        "status": "draft",
        "claimed": False,
    },
]


class _SlidingWindowRateLimiter:
    """Thread-safe bounded-memory per-IP rate limiter for DDoS/abuse protection."""

    def __init__(self, max_keys: int = 4096) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def allow(self, key: str, limit: int, window_s: float) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_s
        with self._lock:
            if len(self._buckets) > self._max_keys:
                stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] < cutoff]
                for k in stale[: self._max_keys // 2]:
                    self._buckets.pop(k, None)
                if len(self._buckets) > self._max_keys:
                    self._buckets.clear()
            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(window_s - (now - dq[0])) + 1)
                return False, retry_after
            dq.append(now)
            return True, 0


_RATE_LIMITER = _SlidingWindowRateLimiter()
_ROUTE_LIMITS: dict[str, tuple[str, int, float]] = {
    "/api/scrape-url": ("strict", 12, 60.0),
    "/api/research-profile": ("strict", 12, 60.0),
    "/api/research-github": ("strict", 12, 60.0),
    "/api/parse-resume": ("strict", 10, 60.0),
    "/api/check-mx": ("mx", 24, 60.0),
    "/api/search-startups": ("search", 30, 60.0),
    "/api/draft": ("draft", 60, 60.0),
    "/api/chat-edit": ("draft", 60, 60.0),
    "/api/export/csv": ("export", 20, 60.0),
    "/api/export/apps-script": ("export", 20, 60.0),
    "/api/warm": ("warm", 10, 60.0),
}


def _client_ip(request: Request) -> str:
    # Behind Cloud Run GFE, the real client IP is appended as the final hop in X-Forwarded-For
    xff = request.headers.get("x-forwarded-for") or ""
    if xff:
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if parts:
            return parts[-1][:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


_REFRESH_STOP = threading.Event()


def _bg_refresh_loop() -> None:
    """Keep shared public startup caches fresh continuously while the instance is active."""
    # Small initial delay so startup health checks succeed instantly
    if _REFRESH_STOP.wait(2.0):
        return
    while not _REFRESH_STOP.is_set():
        try:
            discovery.refresh_default_feeds()
        except Exception:
            pass
        if _REFRESH_STOP.wait(720.0):  # every 12 minutes
            break


@asynccontextmanager
async def _lifespan(_: FastAPI):
    _REFRESH_STOP.clear()
    if os.environ.get("DISABLE_BG_REFRESH") != "1":
        t = threading.Thread(target=_bg_refresh_loop, daemon=True, name="feed-refresher")
        t.start()
    try:
        yield
    finally:
        _REFRESH_STOP.set()


_DEBUG = os.environ.get("DEBUG") == "1"
app = FastAPI(
    title="ReachFounders API",
    version="2.9.0",
    lifespan=_lifespan,
    docs_url="/docs" if _DEBUG else None,
    redoc_url="/redoc" if _DEBUG else None,
    openapi_url="/openapi.json" if _DEBUG else None,
)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
    allow_credentials=False,
)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    # Hard request body size cap against memory/JSON-bomb DoS
    cl_hdr = request.headers.get("content-length")
    if cl_hdr and cl_hdr.isdigit():
        cl_val = int(cl_hdr)
        max_body = (MAX_RESUME_BYTES + 262_144) if path == "/api/parse-resume" else 262_144
        if cl_val > max_body:
            return JSONResponse(
                status_code=413,
                content={"detail": "Request payload is too large."},
            )

    if path.startswith("/api/") and path != "/api/health":
        ip = _client_ip(request)
        ok_global, retry_g = _RATE_LIMITER.allow(f"global:{ip}", 120, 60.0)
        if not ok_global:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please slow down and retry shortly."},
                headers={"Retry-After": str(retry_g)},
            )
        rule = _ROUTE_LIMITS.get(path)
        if rule:
            bucket, lim, win = rule
            ok, retry_after = _RATE_LIMITER.allow(f"{bucket}:{ip}", lim, win)
            if not ok:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit reached for this action. Please wait a few seconds."},
                    headers={"Retry-After": str(retry_after)},
                )

    response = await call_next(request)

    # Hardened security headers on every response
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    response.headers.setdefault("Content-Security-Policy", CSP_HEADER)

    if path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "public, max-age=300")
    elif path == "/api/config":
        response.headers.setdefault("Cache-Control", "public, max-age=3600")
    elif path == "/favicon.ico":
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    elif path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(Exception)
async def safe_global_exception_handler(_: Request, __: Exception):
    # Never expose internal stack traces, paths, or library versions to callers
    return JSONResponse(
        status_code=500,
        content={"detail": "Something went wrong on our end. Please try again in a moment."},
    )


class SearchRequest(BaseModel):
    profile: dict[str, Any] = {}
    sources: list[str] | None = Field(default=None, max_length=10)
    limit: int = Field(default=16, ge=1, le=60)
    offset: int = Field(default=0, ge=0, le=5000)
    force_refresh: bool = False


class GitHubResearchRequest(BaseModel):
    github: str = Field(min_length=1, max_length=240)


class ProfileResearchRequest(BaseModel):
    input: str = Field(min_length=1, max_length=500)


class ScrapeUrlRequest(BaseModel):
    url: str = Field(min_length=1, max_length=1000)
    role: str = Field(default="", max_length=160)
    profile: dict[str, Any] = {}


class DraftRequest(BaseModel):
    lead: dict[str, Any]
    profile: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    step: str = Field(default="initial", max_length=20)
    tone: str = Field(default="short", max_length=20)
    variant: int = Field(default=0, ge=0, le=20)
    use_llm: bool = False


class ChatEditRequest(BaseModel):
    lead: dict[str, Any]
    profile: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    draft: dict[str, Any]
    step: str = Field(default="initial", max_length=20)
    instruction: str = Field(min_length=1, max_length=800)


class MxRequest(BaseModel):
    target: str = Field(min_length=1, max_length=254)


class ExportCsvRequest(BaseModel):
    leads: list[dict[str, Any]] = Field(default=[], max_length=150)
    profile: dict[str, Any] = {}


def _clean_step(step: str) -> str:
    return step if step in ("initial", "f1", "f2") else "initial"


def _clean_tone(tone: str) -> str:
    return tone if tone in ("short", "casual", "intern", "proof") else "short"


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
    return {
        "ok": True,
        "has_pypdf": HAS_PYPDF,
        "has_dns": discovery.HAS_DNS,
        "feeds": discovery.get_pool_freshness(),
    }


@app.get("/api/warm")
def warm_caches() -> dict[str, Any]:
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
    creator = (os.environ.get("CREATOR_NAME") or str(file_cfg.get("creator_name") or "ReachFounders")).strip()[:80]
    return {"bmc_url": raw_url[:300], "creator_name": creator}


@app.get("/api/config")
def get_config() -> dict[str, Any]:
    if not FIREBASE_CONFIG_PATH.exists():
        raise HTTPException(status_code=500, detail="App configuration missing.")
    # Note: firebase-applet-config.json contains ONLY standard public client identifiers
    # (NOT a service account or admin private key). Data access is enforced by Firestore rules.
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
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=400, detail="Could not fetch that GitHub profile right now.")
    return {"profile": info}


@app.post("/api/research-profile")
def research_profile(req: ProfileResearchRequest) -> dict[str, Any]:
    try:
        info = discovery.research_profile_input(req.input)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=400, detail="Could not process that profile link right now.")
    return {"profile": info}


@app.post("/api/parse-resume")
async def parse_resume(file: UploadFile = File(...)) -> dict[str, Any]:
    filename = (file.filename or "resume").lower().strip()
    if not filename.endswith(ALLOWED_RESUME_EXTS):
        raise HTTPException(status_code=400, detail="Only .pdf, .txt, or .md resumes are supported.")
    raw_bytes = await file.read(MAX_RESUME_BYTES + 1)
    if len(raw_bytes) > MAX_RESUME_BYTES:
        raise HTTPException(status_code=413, detail="Resume file is too large (max 5 MB).")

    try:
        if filename.endswith(".pdf"):
            if not HAS_PYPDF:
                raise HTTPException(status_code=400, detail="PDF parser unavailable.")
            reader = PdfReader(io.BytesIO(raw_bytes))
            text = "\n".join((p.extract_text() or "") for p in reader.pages[:8])
        else:
            text = raw_bytes.decode("utf-8", errors="ignore")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Could not read this resume file. Try re-exporting as PDF.")

    if len(text.strip()) < 20:
        raise HTTPException(status_code=400, detail="Could not extract readable text from this file.")

    parsed = discovery.parse_resume_text(text)
    parsed["filename"] = Path(file.filename or "resume.pdf").name[:120]
    return {"parsed": parsed}


@app.post("/api/search-startups")
def search_startups(req: SearchRequest) -> dict[str, Any]:
    profile = {**DEFAULT_PROFILE, **(req.profile or {})}
    found = discovery.discover_startups(
        profile,
        sources=req.sources,
        limit=min(60, max(1, req.limit)),
        offset=max(0, req.offset),
        force_refresh=req.force_refresh,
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
        "freshness": found.get("freshness", {}),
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
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=400, detail="Could not fetch that public URL right now.")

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
        "freshness_label": "Fetched now",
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
    tone = _clean_tone(req.tone)
    gen = drafter.generate_draft(
        req.lead, profile, req.settings or {}, step=_clean_step(req.step), tone=tone, use_llm=req.use_llm, variant=req.variant
    )
    return {
        "draft": {
            "subject": gen["subject"],
            "body": gen["body"],
            "tone": tone,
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
    leads = [_attach_drafts(l, profile) for l in req.leads[:150]]
    csv_text = automation.build_sheet_csv(
        leads,
        lambda lead, step: drafter.generate_template_draft(lead, profile, step=step),
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="reachfounders-outreach.csv"'},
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
