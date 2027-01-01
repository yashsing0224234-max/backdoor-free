# ReachFounders

**Live app:** https://reachfounders.cloud.run (legacy alias: https://backdoorfree.cloud.run)

A free tool that finds freshly hiring startups and drafts founder outreach emails. Paste a LinkedIn URL, GitHub handle or resume (`.pdf`, `.txt`, or `.md`), get matched with hiring startups, check DNS MX records for a company's email domain, and get a cold-email draft.

## What it does

- **Startup discovery:** searches public job sources in parallel (YC hiring, Himalayas, HN "Who is Hiring?", RemoteOK, Jobicy, Remotive, plus Arbeitnow for visa-sponsorship searches), reads posting dates when a source provides them, drops stale or expired listings, and ranks newer roles higher.
- **Email domain check:** looks up DNS MX records for a company's domain before you send.
- **Email drafts:** template-based drafts with several tones (short, casual, intern, proof) and angles, plus follow-up drafts for Day 4 and Day 8. You can tweak a draft with short chat instructions. An optional Gemini or Groq key can be added for AI rewriting.
- **Gmail follow-ups:** a Google Apps Script (`google_apps_script.js`) that you install in your own Google account to send Day 4 / Day 8 follow-ups, plus `.ics` calendar reminders.
- **Resume:** builds a printable 1-page resume from your GitHub, profile or uploaded resume.
- **No login needed:** your data is saved in the browser's `localStorage`. Optional Google Sign-In syncs it across devices through Firestore.

## Stack

- Backend: Python, FastAPI, Uvicorn, Pydantic, dnspython, pypdf
- Frontend: HTML, CSS, JavaScript
- Storage/auth (optional): Firebase Auth + Firestore, with owner-only security rules
- Hosting: Google Cloud Run (live). Deploy configs are also included for Vercel, Render and Railway.

## Security notes

The codebase includes a strict Content-Security-Policy, HSTS and other security headers, SSRF checks on user-supplied URLs (including redirect hops), per-IP rate limiting, a 5 MB upload cap, and owner-scoped Firestore rules.

## Run locally

```bash
chmod +x start.sh
./start.sh
```

Then open http://localhost:8787.

## Deploy

- **Vercel:** `vercel.json` + `api/index.py`
- **Railway:** `railway.json` + `Procfile` + `main.py`
- **Render:** `render.yaml`

## Project layout

```
backend/        discovery, drafting, automation and the FastAPI server
frontend/       index.html, app.js, styles.css
api/index.py    Vercel entrypoint
main.py         Cloud Run / Railway / Render entrypoint
google_apps_script.js
```

<!-- TODO (Yash): add a screenshot or short GIF of the live app, and a LICENSE file if you want it to be formally open source. -->
