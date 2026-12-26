# ReachFounders — Skip the queue. Write straight to founders.

**Live app:** **https://reachfounders.cloud.run** *(legacy alias: https://backdoorfree.cloud.run)*  
**Support:** [Buy me a coffee (`buymeacoffee.com/yashsing`)](https://buymeacoffee.com/yashsing)  
**Zero paywalls. Zero login required. Open source.**

A free, hardened, fast alternative to paid founder-outreach tools. Paste a LinkedIn URL, GitHub handle, or PDF resume and get matched with freshly posted hiring startups, MX-verified public emails, creative anti-slop email drafts, and free Gmail follow-ups.

---

## Features

- **Always-Fresh Parallel Discovery** — scans `YC Hiring` (**1,468+** actively hiring startups), `Himalayas` (**125K+** remote jobs), `Ask HN: Who is Hiring?` (latest monthly thread), `RemoteOK`, `Jobicy`, and `Remotive` (plus `Arbeitnow` for visa-sponsorship searches). Parses real timestamps, drops expired listings, filters out stale (>45d) posts when fresh roles exist, and ranks newest roles first with a `Fresh ≤7d` filter chip.
- **Zero-Login First** — claims, drafts, status tracking, profile, resume, and chat tweaks save straight to browser `localStorage`. Optional Google Sign-In adds multi-device cloud sync via Firestore.
- **DNS MX Email Checker** — verifies domain mail servers (`Google Workspace`, `Microsoft 365`, `Zoho Mail`, etc.) in parallel before you hit send.
- **Creative Anti-Slop Email Engine + Chat Edits** — startup-specific openers, matched skills, 4 tones (`Short`, `Casual`, `Intern`, `Builder`) × 3 angles (`↻ New angle`), sharper Day 4/Day 8 follow-ups, live cliché scoring, and optional BYO free **Gemini / Groq** key in session memory.
- **Free Gmail Follow-ups** — 1-click Google Apps Script (`google_apps_script.js`) for Day 4 & Day 8 in-thread follow-ups and reply alerts inside your own Google account, plus `.ics` calendar reminders.
- **1-Page Printable Startup Resume** — synced from your GitHub, profile, or uploaded PDF.

---

## Security & Scalability

- **No exposed admin/private keys:** only standard public Firebase Web client config is served; data isolation is strictly enforced by owner-only Firestore rules (`request.auth.uid == resource.data.ownerId`).
- **Strict HTTP hardening:** zero-`'unsafe-inline'` `script-src` CSP, HSTS, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy: same-origin-allow-popups`, and restricted CORS allowlist.
- **SSRF defense:** every user-supplied URL fetch validates `http(s)` scheme, blocks internal/loopback/cloud-metadata IPs via DNS resolution, and re-validates every HTTP redirect hop.
- **Abuse & DoS protection:** bounded-memory per-IP sliding-window rate limiter (`HTTP 429` + `Retry-After`), 5 MB resume upload cap (`HTTP 413`), strict Pydantic bounds, disabled prod `/docs`, global error masking (zero stack traces), and CSV formula-injection neutralization.
- **High-concurrency caching:** single-flight cache locks prevent upstream cache stampedes, stale-while-revalidate serves cached data seamlessly during blips, and a background refresher updates shared feeds every 12 minutes (with a 60s global cooldown on forced refreshes).

---

## Architecture

```mermaid
flowchart LR
    U[Browser / Zero-Login UI] -->|localStorage| LS[(Local Browser State)]
    U -->|Optional Google Sign-In| FB[(Firebase Auth + Firestore)]
    U -->|CSP + Rate Limit + GZip| API[FastAPI Backend]
    API --> CACHE[Single-Flight TTL Cache + BG Refresh]
    API --> POOL[Parallel ThreadPoolExecutor]
    POOL --> YC[YC Hiring · 1,468+]
    POOL --> HN[Ask HN: Latest Monthly Thread]
    POOL --> HIM[Himalayas · 125K+]
    POOL --> ROK[RemoteOK / Jobicy / Remotive]
    API --> MX[Parallel DNS MX Resolver]
    API --> DRAFT[Creative Anti-Slop Draft Engine]
```

---

## Measured Cloud Run Performance

Benchmarked against the live Cloud Run service (`asia-east1`):

| Metric | Before | After | Improvement |
|---|---|---|---|
| Warm live scan | `9.6s` | **`1.0s`** (`0.5s` server) | **~9× faster** |
| Discovery payload (`POST /api/search-startups`) | `52.3 KB` | **`5.0 KB` gzip** | **10× smaller** |
| Pagination payload (`Load more`) | `31.8 KB` | **`3.0 KB` gzip** | **10× smaller** |
| Signed-in batch save (24 leads) | `24` sequential writes | **`1` atomic `writeBatch`** | **1 round trip** |

---

## Deploy in 1 click

- **Vercel:** Import this repo at [vercel.com/new](https://vercel.com/new) (`vercel.json` + `api/index.py` ready).
- **Railway:** Deploy from GitHub repo (`railway.json` + `Procfile` + `main.py` ready).
- **Render:** Import via Blueprints using `render.yaml`.
- **Optional Support Button:** Set `BMC_URL=https://buymeacoffee.com/<handle>` or edit `support-config.json`.

## Run locally

```bash
chmod +x start.sh
./start.sh
```
Open `http://localhost:8787`.
