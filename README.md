# BackdoorFree — Skip the queue. Write straight to founders.

**Live app:** **https://backdoorfree.cloud.run**  
**Support:** [Buy me a coffee (`buymeacoffee.com/yashsing`)](https://buymeacoffee.com/yashsing)  
**Zero paywalls. Zero login required. Open source.**

A free, fast alternative to paid founder-outreach tools (`backdoorai.app` / `remotejobsrightnow.com`). Paste a LinkedIn URL, GitHub handle, or PDF resume and get matched with actively hiring startups, MX-verified public emails, crisp anti-slop email drafts, and free Gmail follow-ups.

---

## Features

- **Parallel Live Startup Discovery** — scans `YC Hiring` (**1,468+** actively hiring startups), `Himalayas` (**125K+** remote jobs), `Ask HN: Who is Hiring?` (direct public emails), `RemoteOK`, `Jobicy`, and `Remotive` (plus `Arbeitnow` for visa-sponsorship searches) with source filter chips and **Load more** pagination.
- **Zero-Login First** — claims, drafts, status tracking, profile, resume, and chat tweaks save straight to browser `localStorage`. Optional Google Sign-In adds multi-device cloud sync via Firestore.
- **DNS MX Email Checker** — verifies domain mail servers (`Google Workspace`, `Microsoft 365`, `Zoho Mail`, etc.) in parallel before you hit send.
- **Anti-Slop Email Engine + Chat Edits** — `Short`, `Casual`, `Intern`, and `Builder` tones with `↻ New angle` variants, live word count & cliché coach, and optional BYO free **Gemini / Groq** key in session memory.
- **Free Gmail Follow-ups** — 1-click Google Apps Script (`google_apps_script.js`) for Day 4 & Day 8 in-thread follow-ups and reply alerts inside your own Google account, plus `.ics` calendar reminders.
- **1-Page Printable Startup Resume** — synced from your GitHub, profile, or uploaded PDF.

---

## Architecture

```mermaid
flowchart LR
    U[Browser / Zero-Login UI] -->|localStorage| LS[(Local Browser State)]
    U -->|Optional Google Sign-In| FB[(Firebase Auth + Firestore)]
    U -->|GZip JSON 5 KB| API[FastAPI Backend]
    API --> CACHE[Thread-Safe TTL Cache]
    API --> POOL[Parallel ThreadPoolExecutor]
    POOL --> YC[YC Hiring · 1,468+]
    POOL --> HN[Ask HN: Who is Hiring?]
    POOL --> HIM[Himalayas · 125K+]
    POOL --> ROK[RemoteOK / Jobicy / Remotive]
    API --> MX[Parallel DNS MX Resolver]
    API --> DRAFT[Anti-Slop Draft Engine]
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
