"""Humanized anti-slop cold email generator with distinct variations + chat refiner."""
from __future__ import annotations

import json
import re
import urllib.request
from typing import Any


def _first_name(name: str, fallback: str = "there") -> str:
    clean = (name or "").strip()
    if not clean or any(w in clean.lower() for w in ("lookup", "unknown", "verify", "poster", "hiring team")):
        return fallback
    return clean.split()[0].strip(",.")


def _short_role(role: str) -> str:
    s = re.sub(r"\s*\(.*?\)\s*", " ", role or "Software Engineer").strip()
    return re.sub(r"\s+", " ", s)[:55]


def _human_headline(raw: str) -> str:
    h = (raw or "").strip().rstrip(".")
    if not h:
        return "a developer building practical software projects"
    if h[0].lower() in "aeiou" and not re.match(r"^(a |an |i'm |i am |currently )", h, re.I):
        return f"an {h}"
    if not re.match(r"^(a |an |i'm |i am |currently )", h, re.I):
        return f"a {h}"
    return h


def _human_avail(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return "remote"
    # Clean robotic slashes like "Remote India / Remote Anywhere"
    first = s.split("/")[0].strip().lower()
    if first.startswith("remote india"):
        return "remote from India"
    if first.startswith("remote"):
        return "remote"
    return first


def _safe_signoff(profile: dict[str, Any]) -> str:
    full = (profile.get("full_name") or "").strip()
    first = (profile.get("first_name") or "").strip()
    if full and full.lower() not in ("your name", "friend", "there"):
        return full
    if first and first.lower() not in ("your name", "friend", "there"):
        return first
    return "[Your Name]"


def generate_template_draft(
    lead: dict[str, Any],
    profile: dict[str, Any],
    step: str = "initial",
    tone: str = "short",
    variant: int = 0,
) -> dict[str, str]:
    founder = _first_name(lead.get("founder", ""), "there")
    company = lead.get("company", "your team")
    role = _short_role(lead.get("role", "Software Engineer"))
    hook = lead.get("hook_hint") or f"your {role} opening at {company}"
    headline = _human_headline(profile.get("headline") or "CS student learning Python and C")
    proof = (profile.get("proof") or "").strip()
    if proof and not proof.endswith("."):
        proof += "."
    avail = _human_avail(profile.get("location_pref") or "")
    portfolio = (profile.get("portfolio_url") or profile.get("github_url") or "").strip()
    signoff = _safe_signoff(profile)
    skills = [s.strip() for s in (profile.get("skills") or "Python, web dev").split(",") if s.strip()][:3]
    skills_txt = ", ".join(skills)
    link_line = f"\nHere's my work: {portfolio}\n" if portfolio else ""

    base_subject = f"{role} at {company}"

    if step == "f1":
        options = [
            (
                f"Re: {base_subject}",
                f"Hi {founder},\n\nFloating this back up in case it got buried — still really excited about {company}. Happy to start with a small task or a quick 10-minute chat.\n\nBest,\n{signoff}",
            ),
            (
                f"Re: {base_subject}",
                f"Hey {founder},\n\nQuick nudge on my note below. If someone else on the team handles {role} hiring, feel free to point me their way!\n\nThanks,\n{signoff}",
            ),
        ]
        s, b = options[variant % len(options)]
        return {"subject": s, "body": b}

    if step == "f2":
        options = [
            (
                f"Re: {base_subject}",
                f"Hi {founder},\n\nLast note from me — I know founder inboxes move fast. If timing isn't right for {role}, totally fine. Keep my note handy if you need extra hands later!\n\nThanks,\n{signoff}",
            ),
            (
                f"Re: {base_subject}",
                f"Hey {founder},\n\nClosing the loop so I don't clutter your inbox. Wishing you and the {company} team a great month — always glad to connect later.\n\nBest,\n{signoff}",
            ),
        ]
        s, b = options[variant % len(options)]
        return {"subject": s, "body": b}

    if tone == "casual":
        variants = [
            (
                base_subject.lower(),
                f"Hey {founder},\n\nSaw {hook} and figured I'd write directly instead of landing in a portal queue.\n\nI'm {headline}. {proof}{link_line}\nUp for a quick 10-min chat or a tiny trial task ({avail})?\n\n{signoff}",
            ),
            (
                f"quick note — {role.lower()} at {company.lower()}",
                f"Hey {founder},\n\nCame across {company} today ({hook}). Right up my alley — I spend most of my time with {skills_txt}.\n\n{proof}{link_line}\nWould love to help ship. 15 mins next week?\n\n{signoff}",
            ),
            (
                f"re: {company.lower()} engineering",
                f"Hi {founder},\n\nSkipping the long cover letter: saw {hook}, and I'd genuinely love to work on this ({avail}).\n\n{proof}{link_line}\nOpen to sending a quick sample?\n\n{signoff}",
            ),
        ]
    elif tone == "proof":
        variants = [
            (
                base_subject,
                f"Hi {founder},\n\nSaw {hook}. My stack overlaps closely ({skills_txt}).\n\n{proof}{link_line}\nHappy to send a small code sample or hop on a 15-minute call this week.\n\nBest,\n{signoff}",
            ),
            (
                f"{skills[0]} / {role} — {company}",
                f"Hi {founder},\n\nReaching out about {hook}. Most relevant work on my side:\n{proof or f'I focus on {skills_txt}.'}{link_line}\nWant me to share a quick demo or knock out a small starter issue?\n\nBest,\n{signoff}",
            ),
            (
                f"Built with {skills[0]} — {company}",
                f"Hi {founder},\n\nNoticed {hook}. {proof} Currently sharpening {skills_txt} daily and looking to ship real production code ({avail}).{link_line}\nFree for a 15-min chat?\n\n{signoff}",
            ),
        ]
    elif tone == "intern":
        variants = [
            (
                base_subject,
                f"Hi {founder},\n\nSaw {hook}. I'm {headline}, looking for a lean startup where I can ship real features and learn fast ({avail}).\n\n{proof}{link_line}\nHappy to start with a small test task or quick call.\n\nBest,\n{signoff}",
            ),
            (
                f"Intern / early-career note for {company}",
                f"Hey {founder},\n\nI'm {headline} and really liked what I saw about {company}. I'm eager to take on unglamorous bugs, write clean {skills[0]} code, and earn a spot ({avail}).\n\n{proof}{link_line}\nOpen to a quick 10-min intro?\n\n{signoff}",
            ),
            (
                f"Helping {company} ship faster",
                f"Hi {founder},\n\nSaw {hook}. Rather than applying cold on a job board, wanted to ask directly if you're open to a hungry early-career builder ({skills_txt}, {avail}).\n\n{proof}{link_line}\nBest,\n{signoff}",
            ),
        ]
    else:
        # Default: short & punchy (3 distinct variations!)
        variants = [
            (
                base_subject,
                f"Hi {founder},\n\nSaw {hook}. That's exactly the kind of work I want to contribute to.\n\nI'm {headline}. {proof}{link_line}\nFree for a quick 15-minute chat or small trial task ({avail})?\n\nBest,\n{signoff}",
            ),
            (
                f"{role} — quick intro",
                f"Hi {founder},\n\nCame across {hook}. I work with {skills_txt} and can contribute right away ({avail}).\n\n{proof}{link_line}\nOpen to a quick 10-minute call this week?\n\n{signoff}",
            ),
            (
                f"Reaching out about {company}",
                f"Hey {founder},\n\nLoved seeing {hook}. Quick background: I'm {headline}. {proof}{link_line}\nIf you're open to a short chat or starter task, I'd love to jump in.\n\nBest,\n{signoff}",
            ),
        ]

    subject, body = variants[variant % len(variants)]
    return {"subject": subject, "body": re.sub(r"\n{3,}", "\n\n", body).strip()}


def _call_optional_llm(prompt: str, settings: dict[str, Any]) -> str | None:
    provider = (settings.get("llm_provider") or "none").lower()
    api_key = (settings.get("llm_api_key") or "").strip()
    if provider == "none":
        return None
    try:
        if provider == "gemini" and api_key:
            model = (settings.get("llm_model") or "gemini-2.0-flash").strip()
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read())
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if provider == "groq" and api_key:
            model = (settings.get("llm_model") or "llama-3.1-8b-instant").strip()
            url = "https://api.groq.com/openai/v1/chat/completions"
            payload = json.dumps({
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.6,
            }).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read())
                return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
    return None


def generate_draft(
    lead: dict[str, Any],
    profile: dict[str, Any],
    settings: dict[str, Any],
    step: str = "initial",
    tone: str = "short",
    use_llm: bool = True,
    variant: int = 0,
) -> dict[str, str]:
    base = generate_template_draft(lead, profile, step=step, tone=tone, variant=variant)
    if not use_llm or (settings.get("llm_provider") or "none") == "none":
        return base

    prompt = (
        "Write a crisp, human cold email (max 70 words, ZERO buzzwords, NO 'I hope this email finds you well', "
        "NO 'synergy', NO 'passionate'). Return ONLY JSON with keys 'subject' and 'body'.\n"
        f"Step: {step} | Tone: {tone}\n"
        f"Candidate: {json.dumps({k: profile.get(k) for k in ('full_name', 'headline', 'skills', 'proof', 'portfolio_url', 'github_url', 'location_pref', 'visa_status')})}\n"
        f"Startup: {json.dumps({k: lead.get(k) for k in ('company', 'founder', 'role', 'summary', 'hook_hint', 'location')})}\n"
    )
    llm_out = _call_optional_llm(prompt, settings)
    if llm_out:
        m = re.search(r"\{[\s\S]*\}", llm_out)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if parsed.get("subject") and parsed.get("body"):
                    return {"subject": str(parsed["subject"]).strip(), "body": str(parsed["body"]).strip()}
            except Exception:
                pass
    return base


def apply_chat_instruction(
    instruction: str,
    draft: dict[str, str],
    lead: dict[str, Any],
    profile: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any]:
    msg = instruction.strip()
    low = msg.lower()
    subject = draft.get("subject", "")
    body = draft.get("body", "")

    if any(k in low for k in ("skip", "drop", "pass", "remove")):
        return {"subject": subject, "body": body, "reply": f"Skipped {lead.get('company', 'this startup')}.", "action": "skip"}

    if any(k in low for k in ("approve", "ready", "send it", "looks good", "lgtm")):
        return {"subject": subject, "body": body, "reply": "Looks good! Tap 'Open draft in Gmail' to send.", "action": "approve"}

    if (settings.get("llm_provider") or "none") != "none" and (settings.get("llm_api_key") or "").strip():
        prompt = (
            "You are an expert startup job-search writer. Rewrite this cold email to apply the user's instruction. "
            "Strict rules: under 75 words, human founder-to-builder tone, ZERO AI clichés ('I hope this email finds you well', "
            "'synergy', 'passionate', 'results-driven', 'thrive in fast-paced environments', 'earliest convenience'). "
            "Return ONLY valid JSON: {\"subject\":\"...\",\"body\":\"...\",\"reply\":\"short friendly confirmation\"}.\n"
            f"Instruction: {msg}\n"
            f"Current Subject: {subject}\n"
            f"Current Body:\n{body}\n"
            f"Startup: {lead.get('company', '')} ({lead.get('summary', '')})\n"
            f"Candidate skills: {profile.get('skills', '')}\n"
            f"Proof of work: {profile.get('proof', '')}\n"
            f"Portfolio: {profile.get('portfolio_url') or profile.get('github_url') or ''}\n"
        )
        llm_out = _call_optional_llm(prompt, settings)
        if llm_out:
            m = re.search(r"\{[\s\S]*\}", llm_out)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    if parsed.get("body"):
                        return {
                            "subject": str(parsed.get("subject") or subject).strip(),
                            "body": str(parsed["body"]).strip(),
                            "reply": str(parsed.get("reply") or "Rewrote with AI.").strip(),
                            "action": "edit",
                        }
                except Exception:
                    pass

    if "short" in low or "concise" in low or "trim" in low or "tight" in low:
        founder = _first_name(lead.get("founder", ""), "there")
        company = lead.get("company", "your team")
        signoff = _safe_signoff(profile)
        short_skill = (profile.get("skills") or "Python").split(",")[0].strip()
        role_name = _short_role(lead.get("role", "role"))
        hook_txt = lead.get("hook_hint") or f"your {role_name} post at {company}"
        new_body = (
            f"Hi {founder},\n\n"
            f"Saw {hook_txt}. I work with {short_skill} and can start right away. Quick 10-min chat this week?\n\n"
            f"{signoff}"
        )
        wc = len(new_body.split())
        return {"subject": subject, "body": new_body, "reply": f"Trimmed to {wc} words — crisp & easy to skim.", "action": "edit"}

    if "casual" in low or "chill" in low or "friendly" in low:
        gen = generate_template_draft(lead, profile, step="initial", tone="casual", variant=1)
        return {"subject": gen["subject"], "body": gen["body"], "reply": "Switched to a casual founder-friendly tone.", "action": "edit"}

    if "intern" in low or "student" in low:
        gen = generate_template_draft(lead, profile, step="initial", tone="intern", variant=1)
        return {"subject": gen["subject"], "body": gen["body"], "reply": "Tailored for an internship / entry-level pitch.", "action": "edit"}

    if "proof" in low or "builder" in low or "technical" in low or "project" in low:
        gen = generate_template_draft(lead, profile, step="initial", tone="proof", variant=1)
        return {"subject": gen["subject"], "body": gen["body"], "reply": "Rewrote to lead with your skills & proof of work.", "action": "edit"}

    if "visa" in low or "opt" in low or "h1b" in low or "sponsorship" in low:
        visa_line = (profile.get("visa_status") or "No sponsorship required to get started.").strip()
        lines = body.strip().splitlines()
        insert_at = max(1, len(lines) - 2)
        lines.insert(insert_at, f"\nQuick note: {visa_line}")
        return {"subject": subject, "body": "\n".join(lines), "reply": "Added your work authorization note.", "action": "edit"}

    if "portfolio" in low or "github" in low or "link" in low:
        link = (profile.get("portfolio_url") or profile.get("github_url") or "").strip()
        if not link:
            return {"subject": subject, "body": body, "reply": "Add your GitHub username in Profile first so I can pull your link & top repo!", "action": "none"}
        if link not in body:
            lines = body.strip().splitlines()
            insert_at = max(1, len(lines) - 2)
            lines.insert(insert_at, f"\nHere's my work: {link}")
            body = "\n".join(lines)
        return {"subject": subject, "body": body, "reply": f"Added {link}.", "action": "edit"}

    m_mention = re.search(r"(?:mention|add|include|highlight)\s+(.+)", msg, flags=re.I)
    if m_mention:
        snippet = m_mention.group(1).strip().rstrip(".")
        lines = body.strip().splitlines()
        insert_at = max(1, len(lines) - 2)
        lines.insert(insert_at, f"\nAlso relevant: {snippet}.")
        return {"subject": subject, "body": "\n".join(lines), "reply": f"Added '{snippet}' to the draft.", "action": "edit"}

    return {
        "subject": subject,
        "body": body,
        "reply": "Try: 'make it shorter', 'more casual', 'intern tone', 'builder tone', 'add github link', or 'mention Python APIs'.",
        "action": "none",
    }
