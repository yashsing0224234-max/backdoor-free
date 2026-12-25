# BackdoorFree — Free Startup Matches, Founder Emails & Outreach Agent

Live URL: **https://backdoorfree.cloud.run** (also: https://backdoor-free-573573129390.asia-east1.run.app)

A 100% free self-hosted alternative inspired by Backdoor AI (`backdoorai.app` / `remotejobsrightnow.com`):

- **Hero Quick-Start Bar** — paste a **LinkedIn URL**, **GitHub username/URL**, **portfolio link**, or upload a **PDF Resume**.
- **7 Parallel Live Free Discovery Feeds** — `YC Hiring` (**1,468+** actively hiring startups), `Himalayas` (**125K+** remote jobs), `Ask HN: Who is Hiring?` (direct founder emails), `RemoteOK`, `Jobicy`, `Remotive`, and `Arbeitnow` — with source filter chips, **Load more** pagination, clean parsing, boilerplate email filtering, real startup logos/favicons, and calibrated fit scores.
- **DNS MX Email Checker** — verifies domain mail servers (`Google Workspace`, `Microsoft 365`, `Zoho Mail`, etc.) before sending.
- **Anti-Slop Email Engine + Live Slop Coach** — crisp founder notes with `↻ New angle` variations, live word count & AI-cliché detection, and chat edits (`"make it shorter"`, `"more casual"`, `"add github link"`, `"mention Python"`).
- **Optional Free AI Writer** — bring your own free **Google Gemini** or **Groq** key in memory for the current session.
- **1-Page Startup Resume Builder** — synced with your profile/PDF/GitHub and printable to PDF.
- **Free Gmail Follow-ups & Reply Alerts** — 1-click **Google Apps Script** (`google_apps_script.js`) for `$0/month` automated sending, Day 4 & Day 8 in-thread follow-ups, reply detection, plus `.ics` calendar reminders.

## Deploy in 1 click

### Option 1: Vercel
1. Import this repo on [vercel.com/new](https://vercel.com/new).
2. `vercel.json` + `api/index.py` are pre-configured — click **Deploy**.
3. If using Google Sign-In on your new `.vercel.app` domain, add that domain under Firebase Console → Authentication → Settings → Authorized domains.

### Option 2: Railway
1. Create a new project on [railway.com](https://railway.com) → **Deploy from GitHub repo**.
2. `railway.json` + `Procfile` + `main.py` are pre-configured (`0.0.0.0:$PORT`, `/api/health`).
3. Add your `.up.railway.app` domain to Firebase Authorized Domains if using Google Sign-In.

### Option 3: Render
1. Import via **Blueprints** using `render.yaml`.

## Run locally
```bash
chmod +x start.sh
./start.sh
```
Open `http://localhost:8787`.

## Optional: Buy Me a Coffee button
Set `BMC_URL=https://buymeacoffee.com/<your-username>` as an environment variable (on Cloud Run / Vercel / Railway / AWS), **or** edit `support-config.json`. The yellow **☕ Buy me a coffee** topbar button, floating pill, footer link, and modal activate automatically when a valid URL is set.
