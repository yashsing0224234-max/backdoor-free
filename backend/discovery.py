"""Live FREE startup discovery, GitHub profile researcher, email extractor, and MX checker."""
from __future__ import annotations

import datetime as _dt
import gzip
import hashlib
import html
import ipaddress
import json
import re
import socket
import threading
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor as _TPE
from typing import Any

try:
    import dns.resolver  # type: ignore
    HAS_DNS = True
except ImportError:
    HAS_DNS = False

UA = "Mozilla/5.0 (compatible; ReachFounders/2.9; +startup-match-helper)"
EMAIL_RE = re.compile(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,12}\b")
URL_RE = re.compile(r"https?://[^\s<>\")']+")

# Thread-safe in-memory TTL cache + single-flight locks (prevents cache stampedes under high traffic)
_CACHE_LOCK = threading.Lock()
_FEED_CACHE: dict[str, tuple[float, Any]] = {}
_MX_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_INFLIGHT_LOCKS: dict[str, threading.Lock] = {}
_LAST_FORCE_REFRESH = 0.0
_FORCE_REFRESH_COOLDOWN = 60.0
_POOL_UPDATED_AT = 0.0
_MAX_STALE_SECONDS = 3600.0
_MAX_JOB_AGE_DAYS = 45

_BLOCKED_HOSTNAMES = (
    "localhost",
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
)


def _get_inflight_lock(key: str) -> threading.Lock:
    with _CACHE_LOCK:
        if len(_INFLIGHT_LOCKS) > 128:
            # Keep memory bounded while avoiding breaking held locks
            idle = [k for k, lk in _INFLIGHT_LOCKS.items() if not lk.locked()]
            for k in idle[:64]:
                _INFLIGHT_LOCKS.pop(k, None)
        lk = _INFLIGHT_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _INFLIGHT_LOCKS[key] = lk
        return lk


def _cache_get(key: str, ttl_seconds: float) -> Any:
    with _CACHE_LOCK:
        entry = _FEED_CACHE.get(key)
        if entry and (_time.time() - entry[0]) < ttl_seconds:
            return entry[1]
    return None


def _cache_get_stale(key: str, max_stale: float = _MAX_STALE_SECONDS) -> Any:
    with _CACHE_LOCK:
        entry = _FEED_CACHE.get(key)
        if entry and (_time.time() - entry[0]) < max_stale:
            return entry[1]
    return None


def _cache_set(key: str, value: Any) -> Any:
    global _POOL_UPDATED_AT
    now = _time.time()
    with _CACHE_LOCK:
        if len(_FEED_CACHE) > 96:
            # Evict oldest entries instead of wiping the whole hot cache
            oldest = sorted(_FEED_CACHE.items(), key=lambda kv: kv[1][0])[:32]
            for k, _ in oldest:
                _FEED_CACHE.pop(k, None)
        _FEED_CACHE[key] = (now, value)
        _POOL_UPDATED_AT = now
    return value


def _cached_fetch(key: str, ttl_seconds: float, loader: Any, force: bool = False) -> Any:
    """Single-flight TTL cache with stale-while-revalidate fallback."""
    if not force:
        fresh = _cache_get(key, ttl_seconds)
        if fresh is not None:
            return fresh
    lk = _get_inflight_lock(key)
    with lk:
        if not force:
            fresh = _cache_get(key, ttl_seconds)
            if fresh is not None:
                return fresh
        try:
            data = loader()
            return _cache_set(key, data)
        except Exception:
            stale = _cache_get_stale(key)
            if stale is not None:
                return stale
            raise


def get_pool_freshness() -> dict[str, Any]:
    with _CACHE_LOCK:
        ts = _POOL_UPDATED_AT
        yc_ts = _YC_CACHE["ts"]
        yc_count = len(_YC_CACHE["data"])
    ref = max(ts, yc_ts)
    return {
        "updated_at": _dt.datetime.fromtimestamp(ref, tz=_dt.timezone.utc).isoformat() if ref > 0 else "",
        "age_seconds": int(max(0, _time.time() - ref)) if ref > 0 else None,
        "yc_cached": yc_count,
    }


def allow_force_refresh() -> bool:
    """Global cooldown so attackers cannot force upstream refetches in a tight loop."""
    global _LAST_FORCE_REFRESH
    now = _time.time()
    with _CACHE_LOCK:
        if now - _LAST_FORCE_REFRESH < _FORCE_REFRESH_COOLDOWN:
            return False
        _LAST_FORCE_REFRESH = now
        return True


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _validate_public_url(url: str) -> str:
    """Strict SSRF guard: allow only public http(s) URLs with zero private/metadata IPs."""
    raw = (url or "").strip()
    if len(raw) > 1000:
        raise ValueError("URL is too long.")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    if parsed.username or parsed.password:
        raise ValueError("Credentials in URLs are not allowed.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or "." not in host:
        raise ValueError("Enter a valid public domain URL.")
    if host in _BLOCKED_HOSTNAMES or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Private or internal hostnames are blocked.")
    if parsed.port and parsed.port not in (80, 443, 8080, 8443):
        raise ValueError("Non-standard ports are blocked.")
    try:
        ip_literal = ipaddress.ip_address(host)
        if not _is_public_ip(str(ip_literal)):
            raise ValueError("Private, loopback, or cloud-metadata IPs are blocked.")
    except ValueError as exc:
        if "blocked" in str(exc).lower():
            raise
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
        except socket.gaierror as gerr:
            raise ValueError("Could not resolve hostname.") from gerr
        if not infos:
            raise ValueError("Hostname resolved to no addresses.")
        for info in infos:
            ip_str = info[4][0]
            if not _is_public_ip(ip_str):
                raise ValueError("Destination resolves to a private or blocked IP range.")
    return raw


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        _validate_public_url(abs_url)
        return super().redirect_request(req, fp, code, msg, headers, abs_url)


def _parse_freshness(raw_ts: Any) -> tuple[str, int | None, str]:
    """Convert unix seconds or ISO timestamp to (iso_str, age_days, human_label)."""
    if raw_ts is None or raw_ts == "":
        return "", None, ""
    now_dt = _dt.datetime.now(tz=_dt.timezone.utc)
    dt_obj: _dt.datetime | None = None
    try:
        if isinstance(raw_ts, (int, float)) and raw_ts > 1_000_000_000:
            dt_obj = _dt.datetime.fromtimestamp(float(raw_ts), tz=_dt.timezone.utc)
        else:
            s = str(raw_ts).strip()
            if s.isdigit() and int(s) > 1_000_000_000:
                dt_obj = _dt.datetime.fromtimestamp(float(s), tz=_dt.timezone.utc)
            elif s:
                norm = s.replace("Z", "+00:00")
                dt_obj = _dt.datetime.fromisoformat(norm)
                if dt_obj.tzinfo is None:
                    dt_obj = dt_obj.replace(tzinfo=_dt.timezone.utc)
    except Exception:
        return "", None, ""
    if not dt_obj:
        return "", None, ""
    delta_s = (now_dt - dt_obj).total_seconds()
    age_days = max(0, int(delta_s // 86400))
    if age_days == 0:
        hrs = max(0, int(delta_s // 3600))
        label = "Just now" if hrs == 0 else f"{hrs}h ago"
    elif age_days == 1:
        label = "1d ago"
    elif age_days < 14:
        label = f"{age_days}d ago"
    elif age_days < 60:
        label = f"{age_days // 7}w ago"
    else:
        label = f"{age_days // 30}mo ago"
    return dt_obj.isoformat(), age_days, label


# Strictly ignore non-hiring / boilerplate / asset emails
IGNORE_EMAIL_SUBSTR = (
    "example.com", "sentry.io", "wixpress", "noreply", "no-reply", "donotreply",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", "schema.org", "w3.org",
    "support@github", "privacy@", "legal@", "abuse@", "accommodations@",
    "accommodation@", "accessibility@", "disability@", "compliance@",
    "press@", "media@", "investors@", "billing@", "security@", "dmca@",
    "unsubscribe@", "optout@", "feedback@", "support@", "help@", "sales@",
)

GENERIC_DOMAIN_SKIP = (
    "ycombinator.com", "news.ycombinator.com", "linkedin.com", "github.com",
    "twitter.com", "x.com", "notion.so", "lever.co", "greenhouse.io", "ashbyhq.com",
    "workable.com", "wellfound.com", "angellist.com", "docs.google.com", "forms.gle",
    "gmail.com", "yahoo.com", "outlook.com", "icloud.com", "proton.me", "protonmail.com",
)

SKILL_DISPLAY = {
    "python": "Python", "javascript": "JavaScript", "typescript": "TypeScript",
    "react": "React", "next.js": "Next.js", "nextjs": "Next.js", "node.js": "Node.js",
    "nodejs": "Node.js", "fastapi": "FastAPI", "django": "Django", "flask": "Flask",
    "java": "Java", "c++": "C++", "c": "C", "go": "Go", "golang": "Go", "rust": "Rust",
    "sql": "SQL", "postgresql": "PostgreSQL", "postgres": "PostgreSQL",
    "mongodb": "MongoDB", "redis": "Redis", "docker": "Docker", "kubernetes": "Kubernetes",
    "aws": "AWS", "gcp": "GCP", "linux": "Linux", "git": "Git", "html": "HTML",
    "css": "CSS", "tailwind": "Tailwind", "api": "APIs", "apis": "APIs",
    "rest api": "REST APIs", "graphql": "GraphQL", "ai": "AI", "ml": "ML",
    "pytorch": "PyTorch", "llm": "LLMs", "llms": "LLMs", "rag": "RAG",
    "langchain": "LangChain", "dsa": "DSA", "networking": "Networking", "odoo": "Odoo",
    "android": "Android", "flutter": "Flutter", "ios": "iOS", "swift": "Swift",
    "kotlin": "Kotlin", "product": "Product", "design": "Design", "figma": "Figma",
    "web development": "Web Dev", "web dev": "Web Dev",
}

ROLE_WORDS_START = (
    "software engineer", "senior ", "staff ", "principal ", "lead ", "full-stack",
    "fullstack", "backend ", "frontend ", "front-end", "back-end", "founding engineer",
    "ml engineer", "ai engineer", "data engineer", "devops", "sre ", "product manager",
    "design engineer", "engineering manager", "hiring:", "looking for", "we are hiring",
)

SALARY_HINT_RE = re.compile(r"(\$[\d,]+|\d+k\b|lpa|equity|salary|comp(?:ensation)?|cash\b|up to)", re.I)
LOCATION_HINT_RE = re.compile(r"\b(remote|hybrid|onsite|on-site|in-person|india|bengaluru|bangalore|mumbai|delhi|hyderabad|pune|usa|us only|canada|uk|london|europe|nyc|new york|sf|san francisco|bay area|berlin|worldwide|global|anywhere|apac|emea)\b", re.I)


def _http_get_text(url: str, timeout: int = 8, max_bytes: int = 4_000_000, validate_ssrf: bool = True) -> str:
    safe_url = _validate_public_url(url) if validate_ssrf else url
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/json,*/*",
            "Accept-Encoding": "gzip",
        },
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler()) if validate_ssrf else urllib.request.build_opener()
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(max_bytes)
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="ignore")


def strip_html(text: str) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<p[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def trim_words(text: str, max_len: int) -> str:
    s = re.sub(r"\(\s*\)", "", (text or ""))
    s = re.sub(r"\[\s*\]", "", s)
    s = re.sub(r"\s*[\*]+\s*", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" |—–-,;:")
    if len(s) <= max_len:
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].rstrip(",;:|—–-(")
    return (cut or s[:max_len]).strip() + "…"


def nice_skill(raw: str) -> str:
    low = raw.strip().lower()
    return SKILL_DISPLAY.get(low, raw.strip().title() if len(raw.strip()) > 3 else raw.strip().upper())


def extract_emails(text: str) -> list[str]:
    normalized = re.sub(r"\s*[\[\(]\s*at\s*[\]\)]\s*", "@", text, flags=re.I)
    normalized = re.sub(r"\s*[\[\(]\s*dot\s*[\]\)]\s*", ".", normalized, flags=re.I)
    found: list[str] = []
    seen: set[str] = set()
    for match in EMAIL_RE.findall(normalized):
        e = match.strip().strip(".,;:)").lower()
        if any(bad in e for bad in IGNORE_EMAIL_SUBSTR):
            continue
        if len(e) > 80 or e in seen:
            continue
        seen.add(e)
        found.append(e)
    return found


def classify_email(email: str) -> str:
    local = (email or "").split("@", 1)[0].lower()
    if any(k in local for k in ("careers", "jobs", "hiring", "talent", "recruit", "hr", "team", "hello", "contact", "info", "founders", "founder")):
        return "Team inbox"
    return "Direct email"


_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def check_mx(email_or_domain: str) -> dict[str, Any]:
    target = (email_or_domain or "").strip().lower()
    if "@" in target:
        domain = target.split("@", 1)[1].strip()
    else:
        domain = re.sub(r"^https?://", "", target).split("/")[0].split(":")[0].replace("www.", "").strip()
    if not domain or len(domain) > 253 or not _DOMAIN_RE.match(domain):
        return {"domain": domain[:120], "valid": False, "provider": "invalid", "records": []}
    with _CACHE_LOCK:
        cached = _MX_CACHE.get(domain)
        if cached and (_time.time() - cached[0]) < 3600:
            return cached[1]
    if not HAS_DNS:
        return {"domain": domain, "valid": None, "provider": "DNS unavailable", "records": []}
    try:
        answers = dns.resolver.resolve(domain, "MX", lifetime=1.8)
        records = sorted([(r.preference, str(r.exchange).rstrip(".").lower()) for r in answers])
        joined = " ".join(host for _, host in records)
        provider = "custom"
        if "google" in joined or "aspmx" in joined:
            provider = "Google Workspace"
        elif "outlook" in joined or "protection.outlook" in joined:
            provider = "Microsoft 365"
        elif "zoho" in joined:
            provider = "Zoho Mail"
        elif "proton" in joined:
            provider = "Proton Mail"
        elif "improvmx" in joined or "forwardemail" in joined:
            provider = "Email Forwarding"
        elif "fastmail" in joined:
            provider = "Fastmail"
        result = {
            "domain": domain,
            "valid": len(records) > 0,
            "provider": provider,
            "records": [h for _, h in records[:3]],
        }
    except Exception:
        result = {"domain": domain, "valid": False, "provider": "No MX record", "records": []}
    with _CACHE_LOCK:
        if len(_MX_CACHE) > 500:
            _MX_CACHE.clear()
        _MX_CACHE[domain] = (_time.time(), result)
    return result


def extract_skills_from_text(text: str) -> list[str]:
    lower = f" {text.lower()} "
    found: list[str] = []
    seen: set[str] = set()
    for key, label in SKILL_DISPLAY.items():
        if label in seen:
            continue
        pat = re.escape(key)
        if re.search(rf"(?<![a-z0-9]){pat}(?![a-z0-9])", lower):
            seen.add(label)
            found.append(label)
    return found


def parse_resume_text(raw_text: str) -> dict[str, Any]:
    emails = extract_emails(raw_text)
    urls = URL_RE.findall(raw_text)
    linkedin = next((u for u in urls if "linkedin.com" in u.lower()), "")
    github = next((u for u in urls if "github.com" in u.lower()), "")
    portfolio = next((u for u in urls if u not in (linkedin, github) and not any(x in u.lower() for x in ("mailto:", "schema"))), "")
    skills = extract_skills_from_text(raw_text)
    first_lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()][:5]
    guessed_name = ""
    for ln in first_lines:
        if "@" not in ln and "http" not in ln and 2 <= len(ln.split()) <= 4 and len(ln) < 42:
            if not any(w in ln.lower() for w in ("resume", "curriculum", "cv", "profile", "page")):
                guessed_name = ln.title()
                break
    return {
        "full_name": guessed_name,
        "first_name": guessed_name.split()[0] if guessed_name else "",
        "email": emails[0] if emails else "",
        "linkedin_url": linkedin,
        "github_url": github,
        "portfolio_url": portfolio,
        "skills": ", ".join(skills[:12]),
        "extracted_skills": skills,
        "word_count": len(raw_text.split()),
        "preview": raw_text[:1200],
    }


def research_github_profile(handle_or_url: str) -> dict[str, Any]:
    """Fetch public GitHub profile + top repos (100% free, no API key needed)."""
    raw = (handle_or_url or "").strip().rstrip("/")
    m = re.search(r"github\.com/([a-zA-Z0-9-]+)", raw, flags=re.I)
    username = m.group(1) if m else re.sub(r"^@", "", raw).split("/")[0].strip()
    if not username or not re.match(r"^[a-zA-Z0-9-]+$", username):
        raise ValueError("Enter a valid GitHub username or github.com/<username> URL.")

    user = json.loads(_http_get_text(f"https://api.github.com/users/{username}", timeout=10))
    repos = json.loads(_http_get_text(f"https://api.github.com/users/{username}/repos?sort=pushed&per_page=12", timeout=10))
    if not isinstance(repos, list):
        repos = []

    langs: list[str] = []
    projects: list[dict[str, Any]] = []
    for r in repos:
        if r.get("fork"):
            continue
        lang = (r.get("language") or "").strip()
        if lang and lang not in langs:
            langs.append(lang)
        projects.append({
            "name": r.get("name") or "",
            "description": (r.get("description") or "").strip(),
            "language": lang,
            "stars": int(r.get("stargazers_count") or 0),
            "url": r.get("html_url") or "",
        })
    projects.sort(key=lambda x: (x["stars"], len(x["description"])), reverse=True)
    top_proj = projects[0] if projects else None

    full_name = (user.get("name") or username).strip()
    bio = (user.get("bio") or "").strip()
    proof = ""
    if top_proj:
        desc = f": {top_proj['description']}" if top_proj["description"] else ""
        lang_part = f" ({top_proj['language']})" if top_proj["language"] else ""
        proof = f"I built {top_proj['name']}{lang_part}{desc}."

    return {
        "username": username,
        "full_name": full_name,
        "first_name": full_name.split()[0],
        "headline": bio or (f"Developer working with {', '.join(langs[:3])}" if langs else "Software builder"),
        "skills": ", ".join(langs[:8]),
        "github_url": user.get("html_url") or f"https://github.com/{username}",
        "portfolio_url": (user.get("blog") or "").strip() or (user.get("html_url") or f"https://github.com/{username}"),
        "proof": proof,
        "projects": projects[:4],
        "public_repos": int(user.get("public_repos") or 0),
        "source_label": f"GitHub (@{username})",
    }


def _name_from_linkedin_slug(slug: str) -> str:
    clean = re.sub(r"\?.*$", "", slug).strip("/ ")
    parts = [p for p in clean.split("-") if p]
    # Drop trailing random hex/numeric LinkedIn ID suffix (e.g. -9a2b3c104 or -123456)
    while len(parts) > 1 and (re.fullmatch(r"[0-9]+", parts[-1]) or (len(parts[-1]) >= 6 and re.search(r"\d", parts[-1]))):
        parts.pop()
    return " ".join(p.capitalize() for p in parts[:4]).strip()


def research_profile_input(raw_input: str) -> dict[str, Any]:
    """Smart profile intake: GitHub, LinkedIn URL, personal portfolio URL, or plain name."""
    s = (raw_input or "").strip()
    if not s:
        raise ValueError("Paste your LinkedIn URL, GitHub username, portfolio URL, or your name.")

    # 1. LinkedIn URL (do NOT bypass login walls or anti-bot protections)
    m_li = re.search(r"linkedin\.com/in/([^/?#]+)", s, flags=re.I)
    if m_li:
        slug = m_li.group(1)
        guessed = _name_from_linkedin_slug(slug) or "Builder"
        url = s if s.lower().startswith(("http://", "https://")) else f"https://{s.lstrip('/')}"
        return {
            "kind": "linkedin",
            "full_name": guessed,
            "first_name": guessed.split()[0],
            "linkedin_url": url,
            "source_label": f"LinkedIn ({slug[:28]})",
            "note": (
                "Saved your LinkedIn URL & name! LinkedIn blocks direct auto-reading without login — "
                "for 100% accurate skills & projects, open your LinkedIn profile → More → Save to PDF "
                "and drop that PDF here (or add your GitHub / skills in Profile)."
            ),
            "projects": [],
        }

    # 2. GitHub URL
    if "github.com/" in s.lower():
        try:
            gh = research_github_profile(s)
            gh["kind"] = "github"
            gh["note"] = f"Pulled {gh['public_repos']} public repos from @{gh['username']}!"
            return gh
        except Exception:
            m_gh = re.search(r"github\.com/([a-zA-Z0-9-]+)", s, flags=re.I)
            uname = m_gh.group(1) if m_gh else "builder"
            return {
                "kind": "github",
                "full_name": uname,
                "first_name": uname,
                "github_url": f"https://github.com/{uname}",
                "portfolio_url": f"https://github.com/{uname}",
                "source_label": f"GitHub (@{uname})",
                "note": f"Saved github.com/{uname}! GitHub's public rate limit was hit temporarily — you can also upload your Resume PDF for instant skill extraction.",
                "projects": [],
            }

    # 3. Other public portfolio / website URL
    if re.match(r"^https?://", s, flags=re.I) or (re.match(r"^[a-zA-Z0-9-]+\.[a-zA-Z]{2,}", s) and " " not in s):
        target = s if s.lower().startswith(("http://", "https://")) else f"https://{s}"
        raw = _http_get_text(target, timeout=10, max_bytes=300_000)
        plain = strip_html(raw)
        skills = extract_skills_from_text(plain)
        urls = URL_RE.findall(raw)
        github = next((u for u in urls if "github.com/" in u.lower()), "")
        linkedin = next((u for u in urls if "linkedin.com/in/" in u.lower()), "")
        emails = extract_emails(raw)
        title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.I | re.S)
        title = html.unescape(re.sub(r"\s+", " ", title_m.group(1))).strip()[:80] if title_m else ""
        guessed = re.split(r"[\|\-–—:]", title)[0].strip() if title else ""
        if len(guessed.split()) > 4:
            guessed = ""
        return {
            "kind": "portfolio",
            "full_name": guessed,
            "first_name": guessed.split()[0] if guessed else "",
            "email": emails[0] if emails else "",
            "github_url": github,
            "linkedin_url": linkedin,
            "portfolio_url": target,
            "skills": ", ".join(skills[:10]),
            "source_label": f"Portfolio ({urllib.parse.urlparse(target).netloc.replace('www.', '')})",
            "note": f"Scanned {target} — extracted {len(skills)} skill(s)!",
            "projects": [],
        }

    # 4. Plain name (contains space)
    if " " in s:
        name = " ".join(w.capitalize() for w in s.split()[:4])
        return {
            "kind": "name",
            "full_name": name,
            "first_name": name.split()[0],
            "source_label": "Manual name",
            "note": f"Welcome {name.split()[0]}! Finding live startups — upload your Resume PDF or GitHub to personalize drafts further.",
            "projects": [],
        }

    # 5. Single token -> try public GitHub username first, fallback to first name
    try:
        gh = research_github_profile(s)
        gh["kind"] = "github"
        gh["note"] = f"Pulled {gh['public_repos']} public repos from @{gh['username']}!"
        return gh
    except Exception:
        name = s.capitalize()
        return {
            "kind": "name",
            "full_name": name,
            "first_name": name,
            "source_label": "Manual name",
            "note": f"Couldn't find public GitHub '@{s}', so using it as your name. Upload a Resume PDF or paste your GitHub URL for deeper matching!",
            "projects": [],
        }


def _pick_domain(urls: list[str], emails: list[str]) -> str:
    for e in emails:
        dom = e.split("@", 1)[1].lower()
        if dom not in GENERIC_DOMAIN_SKIP:
            return dom
    for u in urls:
        try:
            dom = urllib.parse.urlparse(u).netloc.lower().replace("www.", "")
            if dom and "." in dom and not any(skip in dom for skip in GENERIC_DOMAIN_SKIP):
                return dom
        except Exception:
            continue
    return ""


def _clean_company_name(raw_part: str, domain: str, first_line: str) -> str:
    s = re.sub(r"^\s*[\*•\-_]+\s*", "", raw_part or "").strip()
    s = re.sub(r"\s*\(https?://.*?\)", "", s)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\[\s*\]", "", s)
    s = re.sub(r"\s+is hiring.*$", "", s, flags=re.I)
    s = re.sub(r"[\*\_]+$", "", s).strip(" -–—:,.")
    s = re.sub(r"\s+", " ", s)
    # If the segment looks like a job title or closed notice instead of a company, skip/derive
    low = s.lower()
    if "applications closed" in low or "role filled" in low or "position closed" in low:
        return ""
    if any(low.startswith(pref) for pref in ROLE_WORDS_START) or ("—" in s and "remote" in low):
        if domain:
            base = domain.split(".")[0]
            if len(base) >= 2:
                return base.replace("-", " ").title()
        return ""
    if len(s) > 42:
        s = trim_words(s, 36).rstrip("…")
    return s


def _score_lead(
    text: str,
    location: str,
    title: str,
    company: str,
    profile: dict[str, Any],
    age_days: int | None = None,
) -> tuple[int, list[str], bool]:
    """Honest, calibrated fit score with location/seniority/role checks + freshness boost."""
    score = 48
    hits: list[str] = []
    hay = f"{title} {location} {text}".lower()
    title_low = (title or "").lower()
    loc_low = (location or "").lower()
    want_india = "india" in (profile.get("location_pref") or "").lower()
    want_remote = "remote" in (profile.get("location_pref") or "").lower()
    is_junior_profile = (profile.get("experience_level") or "").lower() in ("intern", "entry", "student", "junior")
    want_eng = any(k in (profile.get("role_target") or "").lower() for k in ("engineer", "developer", "swe", "backend", "frontend", "full", "software", "intern"))

    # Skills overlap (capped nicely so 1 skill doesn't jump to 98%)
    skills = [s.strip() for s in (profile.get("skills") or "").split(",") if len(s.strip()) >= 1]
    skill_pts = 0
    for s in skills[:14]:
        sl = s.lower()
        if re.search(rf"(?<![a-z0-9]){re.escape(sl)}(?![a-z0-9])", hay):
            label = nice_skill(s)
            if label not in hits:
                hits.append(label)
            weight = 9 if len(sl) >= 3 else 5
            skill_pts += weight
    score += min(24, skill_pts)

    # Role alignment vs non-engineering penalty
    if want_eng:
        if any(k in title_low for k in ("engineer", "developer", "intern", "swe", "backend", "frontend", "full-stack", "fullstack", "python")):
            score += 8
        elif any(k in title_low for k in ("specialist", "sales", "marketing", "recruiter", "account exec", "business dev", "operations", "writer", "designer")):
            score -= 22

    # Seniority penalty for interns / entry-level
    if is_junior_profile:
        if any(k in title_low for k in ("intern", "junior", "entry", "new grad", "early career", "graduate")):
            score += 14
        elif any(k in title_low for k in ("staff ", "principal", "director", "vp ", "head of", "founding", "lead ")):
            score -= 18
        elif "senior" in title_low or "sr." in title_low:
            score -= 12

    # Location check (real filtering!)
    is_remote_post = "remote" in loc_low or "remote" in hay[:200]
    is_india_ok = any(k in hay[:260] for k in ("india", "worldwide", "anywhere", "global", "apac", "remote-everywhere"))
    is_us_only = bool(re.search(r"\b(us only|usa only|us remote|100% us|u\.s\.|us work auth|us citizens?|canada only|eu only|uk only|onsite|on-site)\b", f"{loc_low} {hay[:220]}"))

    if want_remote and is_remote_post:
        score += 7
    if want_india:
        if is_india_ok:
            score += 10
        elif is_us_only:
            score -= 22

    # Early-stage startup signal
    if any(k in hay for k in ("yc ", "y combinator", "seed", "series a", "series b")):
        score += 4

    # Live freshness prioritization so stale posts never crowd out brand-new roles
    if age_days is not None:
        if age_days <= 3:
            score += 8
        elif age_days <= 7:
            score += 5
        elif age_days <= 14:
            score += 2
        elif age_days > 30:
            score -= 12

    reject = score < 40
    return min(95, max(35, score)), hits[:4], reject


def _make_id(source: str, key: str) -> str:
    h = hashlib.sha1(f"{source}:{key}".encode("utf-8")).hexdigest()[:12]
    return f"{source.lower().replace(' ', '_')}_{h}"


def fetch_hn_who_is_hiring(profile: dict[str, Any], max_items: int = 16, force: bool = False) -> list[dict[str, Any]]:
    """Fetch and cleanly parse real startup posts from the latest Ask HN: Who is hiring? thread."""
    def _load_story() -> tuple[str, str]:
        search_url = "https://hn.algolia.com/api/v1/search_by_date?query=%22Ask%20HN:%20Who%20is%20hiring%3F%22&tags=story&hitsPerPage=6"
        data = json.loads(_http_get_text(search_url, timeout=6))
        for hit in data.get("hits", []):
            title = hit.get("title") or ""
            if "who is hiring?" in title.lower() and (hit.get("num_comments") or 0) > 20:
                return (str(hit.get("objectID")), title)
        raise RuntimeError("No active Ask HN hiring thread found")

    try:
        story_id, story_title = _cached_fetch("hn_latest_story", 1800, _load_story, force=force)
    except Exception:
        return []

    queries = []
    want_india = "india" in (profile.get("location_pref") or "").lower()
    skill_tokens = [s.strip() for s in (profile.get("skills") or "Python").split(",") if s.strip()]
    if want_india:
        queries.append("India remote")
    if skill_tokens:
        queries.append(f"{skill_tokens[0]} remote")
    queries.append("intern remote")

    def _fetch_hn_q(q: str) -> list[dict[str, Any]]:
        ck = f"hn_q:{story_id}:{q.lower()}"
        def _loader():
            comments_url = (
                f"https://hn.algolia.com/api/v1/search?tags=comment,story_{story_id}"
                f"&query={urllib.parse.quote(q)}&hitsPerPage=30"
            )
            return json.loads(_http_get_text(comments_url, timeout=6)).get("hits", [])
        return _cached_fetch(ck, 600, _loader, force=force)

    hits: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    with _TPE(max_workers=len(queries)) as pool:
        futs = [pool.submit(_fetch_hn_q, q) for q in queries]
        for fut in futs:
            try:
                for c in fut.result(timeout=7):
                    cid = str(c.get("objectID") or "")
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        hits.append(c)
            except Exception:
                continue

    results: list[dict[str, Any]] = []
    for c in hits:
        if str(c.get("parent_id") or "") != str(story_id):
            continue
        cid = str(c.get("objectID") or "")
        plain = strip_html(c.get("comment_text") or "")
        if len(plain) < 70:
            continue
        low_head = plain[:80].lower()
        if low_head.startswith(("location:", "hi ", "hey ", "hello ", "seeking ", "looking for a")):
            continue
        posted_at, age_days, freshness_label = _parse_freshness(c.get("created_at_i") or c.get("created_at"))
        if age_days is not None and age_days > _MAX_JOB_AGE_DAYS:
            continue
        lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
        first_line = re.sub(r"^\s*[\*•\-_]+\s*", "", lines[0]).strip()
        clean_first = re.sub(r"\s*\|?\s*https?://\S+", "", first_line).strip(" |")
        parts = [p.strip() for p in re.split(r"\s*\|\s*", clean_first) if p.strip()]
        emails = extract_emails(plain)
        urls = URL_RE.findall(plain)
        domain = _pick_domain(urls, emails)

        company = _clean_company_name(parts[0] if parts else clean_first, domain, first_line)
        if not company:
            continue

        role = ""
        location = ""
        for p in parts[1:]:
            pl = p.lower()
            if SALARY_HINT_RE.search(p) and not re.search(r"(engineer|developer|intern|designer|manager)", pl):
                continue
            if LOCATION_HINT_RE.search(p) and not location:
                location = trim_words(p, 38)
            elif not role and not SALARY_HINT_RE.search(p) and len(p) <= 58:
                role = trim_words(p, 48)
        if not role:
            m_role = re.search(r"\b((?:Senior |Junior |Founding |Staff |Lead )?(?:Software|Full[- ]?Stack|Backend|Frontend|AI|ML|Product) (?:Engineer|Developer|Intern)[^,\.\n\|]{0,20})\b", plain, re.I)
            role = trim_words(m_role.group(1), 48) if m_role else (profile.get("role_target") or "Software Engineer")
        location = location or ("Remote" if "remote" in plain.lower() else "See post")

        score, matched_skills, reject = _score_lead(plain, location, role, company, profile, age_days=age_days)
        if reject:
            continue

        body_line = next((ln for ln in lines[1:] if len(ln) > 35 and not ln.lower().startswith("http")), "")
        summary = trim_words(re.sub(r"https?://\S+", "", body_line), 95) if body_line else trim_words(f"{role} · {location}", 95)
        email = emails[0] if emails else ""
        badge = classify_email(email) if email else "Live HN post"
        skill_note = f"Matches {', '.join(matched_skills)}" if matched_skills else "Active startup opening"
        if email:
            score = min(95, score + 3)

        results.append({
            "id": _make_id("hn", cid),
            "company": company,
            "domain": domain,
            "summary": summary,
            "founder": "",  # Never leak HN username as founder name
            "founder_role": "Hiring team (verify founder)",
            "founder_email": email,
            "email_verified_mx": "",
            "role": role,
            "location": location,
            "source": "HN Who is Hiring",
            "source_url": f"https://news.ycombinator.com/item?id={cid}",
            "match_score": score,
            "badge": badge,
            "reason": f"{skill_note}. Posted directly on {story_title}.",
            "details": trim_words(plain, 520),
            "what_they_build": summary,
            "hook_hint": f"your {role} post at {company}",
            "posted_at": posted_at,
            "age_days": age_days,
            "freshness_label": freshness_label or "This month",
            "status": "draft",
            "claimed": False,
        })

    results.sort(key=lambda x: (x["match_score"], -(x["age_days"] if x["age_days"] is not None else 99)), reverse=True)
    return results[:max_items]


def fetch_remotive_jobs(profile: dict[str, Any], max_items: int = 8, force: bool = False) -> list[dict[str, Any]]:
    """Fetch live remote engineering jobs from Remotive's free public API."""
    url = "https://remotive.com/api/remote-jobs?category=software-dev&limit=30"
    data = _cached_fetch("remotive_raw", 600, lambda: json.loads(_http_get_text(url, timeout=6)), force=force)
    results: list[dict[str, Any]] = []
    stale_fallback: list[dict[str, Any]] = []
    for job in data.get("jobs", []):
        company = (job.get("company_name") or "").strip()
        title = (job.get("title") or "").strip()
        if not company or not title:
            continue
        desc = strip_html(job.get("description") or "")
        location = (job.get("candidate_required_location") or "Worldwide").strip()
        posted_at, age_days, freshness_label = _parse_freshness(job.get("publication_date"))
        emails = extract_emails(desc)
        score, matched_skills, reject = _score_lead(desc, location, title, company, profile, age_days=age_days)
        if reject:
            continue
        email = emails[0] if emails else ""
        badge = classify_email(email) if email else "Live remote"
        skill_note = f"Matches {', '.join(matched_skills)}" if matched_skills else "Remote engineering role"
        item = {
            "id": _make_id("remotive", str(job.get("id") or title)),
            "company": trim_words(company, 40),
            "domain": _pick_domain(URL_RE.findall(desc), emails),
            "summary": trim_words(f"{title} ({location})", 95),
            "founder": "",
            "founder_role": "Founder / Hiring Lead",
            "founder_email": email,
            "email_verified_mx": "",
            "role": trim_words(title, 52),
            "location": trim_words(location, 40),
            "source": "Remotive",
            "source_url": job.get("url") or "",
            "match_score": score,
            "badge": badge,
            "reason": f"{skill_note}. Open remote role for {location}.",
            "details": trim_words(desc, 480),
            "what_they_build": f"{company} — {job.get('job_type', 'full-time').replace('_', ' ')} remote software role.",
            "hook_hint": f"the {title} role at {company}",
            "posted_at": posted_at,
            "age_days": age_days,
            "freshness_label": freshness_label,
            "status": "draft",
            "claimed": False,
        }
        if age_days is not None and age_days > _MAX_JOB_AGE_DAYS:
            stale_fallback.append(item)
        else:
            results.append(item)
    pool = results if results else stale_fallback
    pool.sort(key=lambda x: (x["match_score"], -(x["age_days"] if x["age_days"] is not None else 99)), reverse=True)
    return pool[:max_items]


def fetch_arbeitnow_jobs(profile: dict[str, Any], max_items: int = 6, force: bool = False) -> list[dict[str, Any]]:
    """Fetch live remote/visa jobs from Arbeitnow's free public API."""
    url = "https://www.arbeitnow.com/api/job-board-api?page=1"
    data = _cached_fetch("arbeitnow_raw", 600, lambda: json.loads(_http_get_text(url, timeout=7)), force=force)
    visa_low = (profile.get("visa_status") or "").lower()
    want_visa = ("visa" in visa_low or "sponsor" in visa_low) and "no sponsor" not in visa_low and "no visa" not in visa_low
    results: list[dict[str, Any]] = []
    for job in data.get("data", [])[:80]:
        if want_visa and not job.get("visa_sponsorship"):
            continue
        if not want_visa and not job.get("remote"):
            continue
        company = (job.get("company_name") or "").strip()
        title = (job.get("title") or "").strip()
        desc = strip_html(job.get("description") or "")
        location = (job.get("location") or "Remote").strip()
        posted_at, age_days, freshness_label = _parse_freshness(job.get("created_at"))
        if age_days is not None and age_days > _MAX_JOB_AGE_DAYS:
            continue
        emails = extract_emails(desc)
        score, matched_skills, reject = _score_lead(desc, location, title, company, profile, age_days=age_days)
        if reject or not matched_skills:
            continue
        email = emails[0] if emails else ""
        badge = classify_email(email) if email else ("Visa sponsorship" if job.get("visa_sponsorship") else "Live remote")
        results.append({
            "id": _make_id("arbeitnow", str(job.get("slug") or title)),
            "company": trim_words(company, 40),
            "domain": _pick_domain(URL_RE.findall(desc), emails),
            "summary": trim_words(f"{title} · {location}", 95),
            "founder": "",
            "founder_role": "Founder / Hiring Lead",
            "founder_email": email,
            "email_verified_mx": "",
            "role": trim_words(title, 52),
            "location": trim_words(location, 40),
            "source": "Arbeitnow",
            "source_url": job.get("url") or "",
            "match_score": score,
            "badge": badge,
            "reason": f"Matches {', '.join(matched_skills)} on Arbeitnow.",
            "details": trim_words(desc, 480),
            "what_they_build": f"{company} ({', '.join((job.get('tags') or [])[:4]) or 'Tech startup'}).",
            "hook_hint": f"your {title} role at {company}",
            "posted_at": posted_at,
            "age_days": age_days,
            "freshness_label": freshness_label,
            "status": "draft",
            "claimed": False,
        })
    results.sort(key=lambda x: (x["match_score"], -(x["age_days"] if x["age_days"] is not None else 99)), reverse=True)
    return results[:max_items]


def fetch_jobicy_jobs(profile: dict[str, Any], max_items: int = 8, force: bool = False) -> list[dict[str, Any]]:
    """Fetch live remote jobs from Jobicy's free public API."""
    skills = [s.strip().lower() for s in (profile.get("skills") or "python").split(",") if s.strip()]
    tag = urllib.parse.quote(skills[0] if skills else "dev")
    ck = f"jobicy_raw:{tag}"
    url = f"https://jobicy.com/api/v2/remote-jobs?count=20&tag={tag}"
    data = _cached_fetch(ck, 600, lambda: json.loads(_http_get_text(url, timeout=6)), force=force)
    results: list[dict[str, Any]] = []
    for job in data.get("jobs", []):
        company = (job.get("companyName") or "").strip()
        title = (job.get("jobTitle") or "").strip()
        if not company or not title:
            continue
        desc = strip_html((job.get("jobDescription") or "") or (job.get("jobExcerpt") or ""))
        location = (job.get("jobGeo") or "Remote").strip()
        posted_at, age_days, freshness_label = _parse_freshness(job.get("pubDate"))
        if age_days is not None and age_days > _MAX_JOB_AGE_DAYS:
            continue
        emails = extract_emails(desc)
        score, matched_skills, reject = _score_lead(desc, location, title, company, profile, age_days=age_days)
        if reject:
            continue
        email = emails[0] if emails else ""
        badge = classify_email(email) if email else "Live remote"
        skill_note = f"Matches {', '.join(matched_skills)}" if matched_skills else "Fresh remote opening"
        results.append({
            "id": _make_id("jobicy", str(job.get("id") or title)),
            "company": trim_words(company, 40),
            "domain": _pick_domain(URL_RE.findall(desc), emails),
            "summary": trim_words(f"{title} ({location})", 95),
            "founder": "",
            "founder_role": "Founder / Hiring Lead",
            "founder_email": email,
            "email_verified_mx": "",
            "role": trim_words(title, 52),
            "location": trim_words(location, 40),
            "source": "Jobicy",
            "source_url": job.get("url") or "",
            "match_score": score,
            "badge": badge,
            "reason": f"{skill_note}. Active remote role ({location}).",
            "details": trim_words(strip_html(job.get("jobExcerpt") or desc), 480),
            "what_they_build": trim_words(f"{company} — {job.get('jobLevel') or 'Remote'} role.", 180),
            "hook_hint": f"the {title} role at {company}",
            "posted_at": posted_at,
            "age_days": age_days,
            "freshness_label": freshness_label,
            "status": "draft",
            "claimed": False,
        })
    results.sort(key=lambda x: (x["match_score"], -(x["age_days"] if x["age_days"] is not None else 99)), reverse=True)
    return results[:max_items]


_YC_CACHE: dict[str, Any] = {"ts": 0.0, "data": []}
_YC_TTL_SECONDS = 1800


def _load_yc_hiring(force: bool = False) -> list[dict[str, Any]]:
    now = _time.time()
    if not force:
        with _CACHE_LOCK:
            if _YC_CACHE["data"] and (now - _YC_CACHE["ts"]) < _YC_TTL_SECONDS:
                return _YC_CACHE["data"]
    lk = _get_inflight_lock("yc_hiring_json")
    with lk:
        now = _time.time()
        if not force:
            with _CACHE_LOCK:
                if _YC_CACHE["data"] and (now - _YC_CACHE["ts"]) < _YC_TTL_SECONDS:
                    return _YC_CACHE["data"]
        try:
            raw = _http_get_text("https://yc-oss.github.io/api/companies/hiring.json", timeout=9, max_bytes=6_000_000)
            data = json.loads(raw)
            if isinstance(data, list) and data:
                with _CACHE_LOCK:
                    _YC_CACHE["data"] = data
                    _YC_CACHE["ts"] = now
                return data
        except Exception:
            with _CACHE_LOCK:
                if _YC_CACHE["data"]:
                    return _YC_CACHE["data"]
            raise
    return []


def _short_batch(batch: str) -> str:
    m = re.match(r"^(Winter|Summer|Spring|Fall)\s+20(\d{2})$", (batch or "").strip(), re.I)
    if m:
        return f"{m.group(1)[0].upper()}{m.group(2)}"
    return (batch or "").strip()[:10]


def fetch_yc_hiring_startups(
    profile: dict[str, Any],
    max_items: int = 16,
    offset: int = 0,
    force: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Search 1,468+ actively hiring YC startups with team size, batch, and Remote/India prioritization."""
    companies = _load_yc_hiring(force=force)
    want_india = "india" in (profile.get("location_pref") or "").lower()
    want_remote = "remote" in (profile.get("location_pref") or "").lower()
    skills = [s.strip().lower() for s in (profile.get("skills") or "python").split(",") if len(s.strip()) >= 2]
    role_target = (profile.get("role_target") or "Software Engineer").strip()

    scored: list[dict[str, Any]] = []
    for c in companies:
        name = (c.get("name") or "").strip()
        one_liner = (c.get("one_liner") or "").strip()
        if not name or not one_liner:
            continue
        regions = c.get("regions") or []
        all_loc = (c.get("all_locations") or "").strip()
        industries = c.get("industries") or []
        hay = f"{name} {one_liner} {' '.join(industries)} {all_loc} {' '.join(regions)}".lower()
        team_size = int(c.get("team_size") or 0)
        batch = _short_batch(c.get("batch") or "")
        is_remote = any("remote" in r.lower() for r in regions) or "remote" in all_loc.lower()
        is_india = "india" in hay or any(k in hay for k in ("bengaluru", "bangalore", "mumbai", "delhi", "gurgaon", "hyderabad", "pune"))

        score = 54
        if want_remote and is_remote:
            score += 12
        if want_india and is_india:
            score += 16
        elif want_india and is_remote:
            score += 6
        if 0 < team_size <= 25:
            score += 8  # Lean team -> founders actually read their own email!
        elif team_size <= 60:
            score += 4
        elif team_size > 200:
            score -= 6

        # Recent YC batch boost
        if re.search(r"(25|26)$", batch):
            score += 8
        elif re.search(r"(24)$", batch):
            score += 6
        elif re.search(r"(22|23)$", batch):
            score += 3

        matched_tags: list[str] = []
        for sk in skills[:8]:
            if sk in hay:
                score += 6
                matched_tags.append(nice_skill(sk))
        if any(k in hay for k in ("ai", "dev", "developer", "saas", "api", "software", "b2b", "fintech", "cloud")):
            score += 4

        score = min(94, max(40, score))
        website = (c.get("website") or "").strip()
        domain = ""
        if website:
            try:
                domain = urllib.parse.urlparse(website if website.startswith("http") else f"https://{website}").netloc.lower().replace("www.", "")
            except Exception:
                domain = ""
        size_txt = f"{team_size} ppl" if team_size > 0 else "Hiring"
        badge = f"YC {batch} · {size_txt}" if batch else f"YC · {size_txt}"
        loc_display = trim_words(all_loc or ("Remote" if is_remote else "Global"), 40)
        if is_remote and "remote" not in loc_display.lower():
            loc_display = f"{loc_display} · Remote"

        fit_bits = []
        if is_india:
            fit_bits.append("India-based/active")
        elif is_remote:
            fit_bits.append("Remote-friendly")
        if 0 < team_size <= 35:
            fit_bits.append(f"lean {team_size}-person team")
        if matched_tags:
            fit_bits.append(f"overlaps {', '.join(matched_tags[:3])}")
        reason = f"Actively hiring YC startup ({', '.join(fit_bits) or 'growing fast'})."

        scored.append({
            "id": _make_id("yc", str(c.get("id") or name)),
            "company": trim_words(name, 40),
            "domain": domain,
            "summary": trim_words(one_liner, 95),
            "founder": "",
            "founder_role": "YC Founder (find on YC page)",
            "founder_email": "",
            "email_verified_mx": "",
            "role": trim_words(role_target, 52),
            "location": loc_display,
            "source": "Y Combinator",
            "source_url": c.get("url") or website or "",
            "match_score": score,
            "badge": badge,
            "reason": reason,
            "details": f"{one_liner} — Industries: {', '.join(industries[:3]) or 'Technology'}. Batch: {c.get('batch') or 'YC'}. Team size: {team_size or 'N/A'}. Check the YC page for open roles & founders.",
            "what_they_build": trim_words(one_liner, 180),
            "hook_hint": f"what you're building at {name} ({one_liner[:60]})",
            "posted_at": "",
            "age_days": None,
            "freshness_label": "Actively hiring",
            "status": "draft",
            "claimed": False,
        })

    scored.sort(key=lambda x: x["match_score"], reverse=True)
    return scored[offset:offset + max_items], len(companies)


def fetch_himalayas_jobs(
    profile: dict[str, Any],
    max_items: int = 10,
    offset: int = 0,
    force: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """Fetch paginated live remote jobs from Himalayas (125,000+ total remote openings)."""
    safe_off = max(0, offset)
    ck = f"himalayas_raw:{safe_off}"
    url = f"https://himalayas.app/jobs/api?limit=24&offset={safe_off}"
    data = _cached_fetch(ck, 480, lambda: json.loads(_http_get_text(url, timeout=7)), force=force)
    total_count = int(data.get("totalCount") or 0)
    now_epoch = _time.time()
    results: list[dict[str, Any]] = []
    for job in data.get("jobs", []):
        company = (job.get("companyName") or "").strip()
        title = (job.get("title") or "").strip()
        if not company or not title:
            continue
        expiry = job.get("expiryDate")
        if isinstance(expiry, (int, float)) and 0 < expiry < now_epoch:
            continue  # Skip already-expired listings
        posted_at, age_days, freshness_label = _parse_freshness(job.get("pubDate"))
        if age_days is not None and age_days > _MAX_JOB_AGE_DAYS:
            continue
        desc = strip_html(job.get("description") or job.get("excerpt") or "")
        loc_list = job.get("locationRestrictions") or []
        location = ", ".join(loc_list[:2]) if loc_list else "Worldwide"
        seniority = job.get("seniority") or []
        sen_label = seniority[0] if seniority else ""
        emails = extract_emails(desc)
        score, matched_skills, reject = _score_lead(f"{desc} {sen_label}", location, title, company, profile, age_days=age_days)
        if reject:
            continue
        email = emails[0] if emails else ""
        badge = classify_email(email) if email else (sen_label[:20] if sen_label else "Himalayas")
        skill_note = f"Matches {', '.join(matched_skills)}" if matched_skills else "Fresh remote opening"
        results.append({
            "id": _make_id("himalayas", str(job.get("guid") or job.get("applicationLink") or title)),
            "company": trim_words(company, 40),
            "domain": _pick_domain(URL_RE.findall(desc), emails),
            "logo_url": (job.get("companyLogo") or "").strip(),
            "summary": trim_words(f"{title} ({location})", 95),
            "founder": "",
            "founder_role": "Hiring Lead",
            "founder_email": email,
            "email_verified_mx": "",
            "role": trim_words(title, 52),
            "location": trim_words(location, 40),
            "source": "Himalayas",
            "source_url": job.get("applicationLink") or "",
            "match_score": score,
            "badge": badge,
            "reason": f"{skill_note}. Live remote role ({location}).",
            "details": trim_words(strip_html(job.get("excerpt") or desc), 480),
            "what_they_build": trim_words(f"{company} — {job.get('employmentType') or 'Remote'} ({sen_label or 'Tech'}).", 180),
            "hook_hint": f"the {title} role at {company}",
            "posted_at": posted_at,
            "age_days": age_days,
            "freshness_label": freshness_label,
            "status": "draft",
            "claimed": False,
        })
    results.sort(key=lambda x: (x["match_score"], -(x["age_days"] if x["age_days"] is not None else 99)), reverse=True)
    return results[:max_items], total_count


def fetch_remoteok_jobs(profile: dict[str, Any], max_items: int = 8, offset: int = 0, force: bool = False) -> list[dict[str, Any]]:
    """Fetch live remote startup roles from RemoteOK's public JSON API."""
    def _load_rok():
        raw = _http_get_text("https://remoteok.com/api", timeout=8, max_bytes=3_000_000)
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []

    data = _cached_fetch("remoteok_raw", 600, _load_rok, force=force)
    if not isinstance(data, list):
        return []
    jobs = [j for j in data[1:] if isinstance(j, dict)]
    results: list[dict[str, Any]] = []
    for job in jobs:
        company = (job.get("company") or "").strip()
        title = (job.get("position") or "").strip()
        if not company or not title:
            continue
        posted_at, age_days, freshness_label = _parse_freshness(job.get("epoch") or job.get("date"))
        if age_days is not None and age_days > _MAX_JOB_AGE_DAYS:
            continue
        tags = job.get("tags") or []
        desc = strip_html(job.get("description") or "")
        location = (job.get("location") or "Worldwide").strip() or "Worldwide"
        emails = extract_emails(desc)
        score, matched_skills, reject = _score_lead(f"{desc} {' '.join(tags)}", location, title, company, profile, age_days=age_days)
        if reject:
            continue
        email = emails[0] if emails else ""
        badge = classify_email(email) if email else "RemoteOK"
        skill_note = f"Matches {', '.join(matched_skills)}" if matched_skills else "Fresh remote startup role"
        results.append({
            "id": _make_id("remoteok", str(job.get("id") or title)),
            "company": trim_words(company, 40),
            "domain": _pick_domain(URL_RE.findall(desc), emails),
            "logo_url": (job.get("company_logo") or "").strip(),
            "summary": trim_words(f"{title} ({location})", 95),
            "founder": "",
            "founder_role": "Hiring Lead",
            "founder_email": email,
            "email_verified_mx": "",
            "role": trim_words(title, 52),
            "location": trim_words(location, 40),
            "source": "RemoteOK",
            "source_url": job.get("apply_url") or job.get("url") or "",
            "match_score": score,
            "badge": badge,
            "reason": f"{skill_note}. Posted on RemoteOK ({location}).",
            "details": trim_words(desc, 480),
            "what_they_build": trim_words(f"{company} — Tags: {', '.join(tags[:5]) or 'Remote'}.", 180),
            "hook_hint": f"the {title} role at {company}",
            "posted_at": posted_at,
            "age_days": age_days,
            "freshness_label": freshness_label,
            "status": "draft",
            "claimed": False,
        })
    results.sort(key=lambda x: (x["match_score"], -(x["age_days"] if x["age_days"] is not None else 99)), reverse=True)
    return results[offset:offset + max_items]


def refresh_default_feeds() -> None:
    """Silently warm/refresh shared upstream caches so concurrent visitors stay fast & fresh."""
    default_p = {"skills": "Python, C, Web Development, APIs", "location_pref": "Remote India"}
    tasks = [
        lambda: _load_yc_hiring(force=False),
        lambda: fetch_himalayas_jobs(default_p, max_items=10, offset=0, force=False),
        lambda: fetch_remoteok_jobs(default_p, max_items=8, offset=0, force=False),
        lambda: fetch_remotive_jobs(default_p, max_items=8, force=False),
        lambda: fetch_jobicy_jobs(default_p, max_items=8, force=False),
        lambda: fetch_hn_who_is_hiring(default_p, max_items=10, force=False),
    ]
    with _TPE(max_workers=4) as pool:
        futs = [pool.submit(fn) for fn in tasks]
        for f in futs:
            try:
                f.result(timeout=12)
            except Exception:
                continue


def discover_startups(
    profile: dict[str, Any],
    sources: list[str] | None = None,
    limit: int = 16,
    offset: int = 0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Scan live free startup & remote job APIs in parallel with single-flight caching & freshness sorting."""
    force = bool(force_refresh and allow_force_refresh())
    visa_low = (profile.get("visa_status") or "").lower()
    want_visa = ("visa" in visa_low or "sponsor" in visa_low) and "no sponsor" not in visa_low and "no visa" not in visa_low
    default_sources = ["yc", "hn", "himalayas", "remoteok", "jobicy", "remotive"]
    if want_visa:
        default_sources.append("arbeitnow")
    chosen = sources or default_sources
    collected: list[dict[str, Any]] = []
    source_stats: dict[str, Any] = {}
    source_totals: dict[str, int] = {}

    def _run_hn():
        return ("hn", fetch_hn_who_is_hiring(profile, max_items=12, force=force), 0)

    def _run_yc():
        items, total = fetch_yc_hiring_startups(profile, max_items=10, offset=offset, force=force)
        return ("yc", items, total)

    def _run_him():
        him_offset = offset * 2
        items, total = fetch_himalayas_jobs(profile, max_items=8, offset=him_offset, force=force)
        return ("himalayas", items, total)

    def _run_rok():
        return ("remoteok", fetch_remoteok_jobs(profile, max_items=6, offset=offset, force=force), 0)

    def _run_jobicy():
        return ("jobicy", fetch_jobicy_jobs(profile, max_items=5, force=force), 0)

    def _run_remotive():
        return ("remotive", fetch_remotive_jobs(profile, max_items=6, force=force), 0)

    def _run_arbeitnow():
        return ("arbeitnow", fetch_arbeitnow_jobs(profile, max_items=5, force=force), 0)

    runners = []
    if "yc" in chosen:
        runners.append(("yc", _run_yc))
    if "hn" in chosen and offset == 0:
        runners.append(("hn", _run_hn))
    if "himalayas" in chosen:
        runners.append(("himalayas", _run_him))
    if "remoteok" in chosen:
        runners.append(("remoteok", _run_rok))
    if "jobicy" in chosen and offset == 0:
        runners.append(("jobicy", _run_jobicy))
    if "remotive" in chosen and offset == 0:
        runners.append(("remotive", _run_remotive))
    if "arbeitnow" in chosen and offset == 0 and (want_visa or (sources is not None and len(sources) == 1)):
        runners.append(("arbeitnow", _run_arbeitnow))

    with _TPE(max_workers=min(6, max(1, len(runners)))) as pool:
        futures = {name: pool.submit(fn) for name, fn in runners}
        for name, fut in futures.items():
            try:
                src, items, total = fut.result(timeout=10)
                collected.extend(items)
                source_stats[src] = len(items)
                if total:
                    source_totals[src] = total
            except Exception:
                source_stats[name] = 0
                source_stats[f"{name}_error"] = "Feed temporarily unavailable"

    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in sorted(
        collected,
        key=lambda x: (
            x["match_score"],
            1 if x.get("founder_email") else 0,
            1 if (x.get("age_days") is not None and x["age_days"] <= 7) else 0,
            -(x["age_days"] if x.get("age_days") is not None else 50),
        ),
        reverse=True,
    ):
        key = re.sub(r"[^a-z0-9]", "", item["company"].lower())[:24]
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(item)

    if len(chosen) >= 3 and offset == 0:
        hn_bucket = [x for x in unique if "hn" in (x.get("source") or "").lower()]
        hn_bucket.sort(key=lambda x: (1 if x.get("founder_email") else 0, x["match_score"]), reverse=True)
        fresh_bucket = [
            x for x in unique
            if x.get("age_days") is not None and x["age_days"] <= 7 and "hn" not in (x.get("source") or "").lower()
        ]
        fresh_bucket.sort(key=lambda x: (-(x["age_days"]), x["match_score"]), reverse=True)
        yc_bucket = [x for x in unique if "combinator" in (x.get("source") or "").lower()]
        batch: list[dict[str, Any]] = []
        used_ids: set[str] = set()

        def _take(src_list: list[dict[str, Any]], n: int) -> None:
            taken = 0
            for it in src_list:
                if taken >= n or len(batch) >= limit:
                    break
                if it["id"] in used_ids:
                    continue
                used_ids.add(it["id"])
                batch.append(it)
                taken += 1

        _take(hn_bucket, 5)
        _take(fresh_bucket, 5)
        _take(yc_bucket, 6)
        _take(unique, limit)
        batch.sort(
            key=lambda x: (
                1 if (x.get("age_days") is not None and x["age_days"] <= 7) else 0,
                1 if x.get("founder_email") else 0,
                x["match_score"],
            ),
            reverse=True,
        )
    else:
        batch = unique[:limit]

    fresh_7d = sum(1 for x in batch if x.get("age_days") is not None and x["age_days"] <= 7)
    has_more = any(src in chosen for src in ("yc", "himalayas", "remoteok"))
    return {
        "leads": batch,
        "stats": source_stats,
        "totals": source_totals,
        "freshness": {**get_pool_freshness(), "fresh_7d": fresh_7d, "forced": force},
        "next_offset": offset + limit,
        "has_more": has_more,
    }


def scrape_startup_url(url: str) -> dict[str, Any]:
    """Fetch a public startup homepage or job URL (SSRF-guarded) and extract summary, emails, and MX."""
    target = url.strip()
    if not target.startswith(("http://", "https://")):
        target = "https://" + target
    target = _validate_public_url(target)
    parsed = urllib.parse.urlparse(target)
    domain = (parsed.hostname or "").lower().replace("www.", "")
    raw = _http_get_text(target, timeout=10, max_bytes=400_000, validate_ssrf=True)

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.I | re.S)
    title = html.unescape(re.sub(r"\s+", " ", title_m.group(1))).strip()[:90] if title_m else domain
    desc_m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', raw, flags=re.I)
    if not desc_m:
        desc_m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description["\']', raw, flags=re.I)
    desc = html.unescape(desc_m.group(1)).strip()[:220] if desc_m else trim_words(strip_html(raw), 220)

    emails = extract_emails(raw)
    for mail in re.findall(r"mailto:([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,12})", raw, flags=re.I):
        ml = mail.lower()
        if ml not in emails and not any(b in ml for b in IGNORE_EMAIL_SUBSTR):
            emails.insert(0, ml)

    mx = check_mx(emails[0] if emails else domain)
    company = re.split(r"[\|\-–—:]", title)[0].strip()[:40] or domain.split(".")[0].title()
    return {
        "company": company,
        "domain": domain,
        "summary": desc,
        "emails": emails[:8],
        "mx": mx,
        "source_url": target,
    }
