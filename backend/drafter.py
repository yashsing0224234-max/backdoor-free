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


_MODEL_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]{2,64}$")

_BOILERPLATE_DESC_RE = re.compile(
    r"(—\s*(full[- ]?time|part[- ]?time|contract|remote|tags:|mid|senior|junior|entry)|^\s*remote\s+role\s*$)",
    re.I,
)


def _product_phrase(lead: dict[str, Any]) -> str:
    """Extract a natural, concise product/problem phrase without robotic boilerplate."""
    company = (lead.get("company") or "your team").strip()
    raw = (lead.get("what_they_build") or lead.get("summary") or "").strip()
    if not raw or _BOILERPLATE_DESC_RE.search(raw) or raw.lower().startswith(company.lower() + " —"):
        role = _short_role(lead.get("role", "engineering"))
        return f"the {role} work at {company}"
    clean = re.sub(r"\s*\([^)]*\)\s*", " ", raw)
    clean = re.sub(r"\s+", " ", clean).strip(" .,:;—–-")
    if len(clean) > 78:
        clean = clean[:78].rsplit(" ", 1)[0].rstrip(" ,:;—–-")
    if not clean:
        return f"what you're building at {company}"
    # Keep acronyms/company names intact while softening sentence starts
    if clean[0].isupper() and len(clean) > 1 and clean[1].islower():
        clean = clean[0].lower() + clean[1:]
    return clean


def _matched_skills(lead: dict[str, Any], profile: dict[str, Any]) -> list[str]:
    """Return user skills that actually overlap the startup's text, falling back to top profile skills."""
    user_skills = [s.strip() for s in (profile.get("skills") or "Python, APIs, web dev").split(",") if s.strip()]
    hay = " ".join([
        str(lead.get("summary") or ""),
        str(lead.get("reason") or ""),
        str(lead.get("details") or ""),
        str(lead.get("what_they_build") or ""),
        str(lead.get("role") or ""),
    ]).lower()
    matched = [s for s in user_skills if re.search(rf"(?<![a-z0-9]){re.escape(s.lower())}(?![a-z0-9])", hay)]
    if matched:
        return matched[:3]
    return user_skills[:3] if user_skills else ["Python", "web dev"]


def _source_context(lead: dict[str, Any]) -> tuple[str, str]:
    """Return (source_opener, source_flavor) tailored to YC, HN, or remote board."""
    src = (lead.get("source") or "").lower()
    badge = (lead.get("badge") or "").strip()
    company = (lead.get("company") or "your team").strip()
    product = _product_phrase(lead)
    if "combinator" in src or badge.startswith("YC"):
        batch_bit = badge.split("·")[0].strip() if "·" in badge else "YC"
        return (f"caught {company} ({batch_bit}) building {product}", "yc")
    if "hn" in src:
        return (f"spotted your HN Who is Hiring note for {company}", "hn")
    if product.startswith("the ") or product.startswith("what "):
        return (f"saw {company} is hiring for {product}", "board")
    return (f"saw what {company} is building — {product}", "board")


def _clean_proof(profile: dict[str, Any]) -> str:
    proof = re.sub(r"\s+", " ", (profile.get("proof") or "")).strip()
    if not proof:
        return ""
    if not proof.endswith((".", "!", "?")):
        proof += "."
    return proof


def _domain_word(lead: dict[str, Any]) -> str:
    company = (lead.get("company") or "team").strip()
    return re.sub(r"\s*\(.*?\)", "", company).strip() or company


def generate_template_draft(
    lead: dict[str, Any],
    profile: dict[str, Any],
    step: str = "initial",
    tone: str = "short",
    variant: int = 0,
) -> dict[str, str]:
    founder = _first_name(lead.get("founder", ""), "there")
    company = _domain_word(lead)
    role = _short_role(lead.get("role", "Software Engineer"))
    product = _product_phrase(lead)
    opener, flavor = _source_context(lead)
    headline = _human_headline(profile.get("headline") or "builder working with Python and web apps")
    proof = _clean_proof(profile)
    avail = _human_avail(profile.get("location_pref") or "")
    portfolio = (profile.get("portfolio_url") or profile.get("github_url") or "").strip()
    signoff = _safe_signoff(profile)
    skills = _matched_skills(lead, profile)
    lead_skill = skills[0]
    skills_txt = ", ".join(skills[:2]) if len(skills) >= 2 else lead_skill
    link_line = f" Work: {portfolio}" if portfolio else ""
    proof_line = f"{proof}{link_line}" if proof else (f"I ship mostly with {skills_txt}.{link_line}")
    if flavor == "yc":
        lean_note = "Small YC teams move fast, so I'd rather send a quick note than vanish into a form."
    elif flavor == "hn":
        lean_note = "Writing straight instead of dropping a cold form."
    else:
        lean_note = "Skipping the portal queue to write directly."

    short_subj = f"{role} — {company}"

    if step == "f1":
        options = [
            (
                f"Re: {short_subj}",
                f"Hi {founder},\n\nQuick nudge in case this got buried. Still genuinely interested in {company}'s work on {product}.\n\nIf it helps to judge fast, happy to send a tiny 1-page teardown or knock out a small starter issue in {lead_skill}.\n\nBest,\n{signoff}",
            ),
            (
                f"Re: {short_subj}",
                f"Hey {founder},\n\nBumping this once — if someone else on the team owns {role} hiring, feel free to forward me their way.\n\nNo pressure at all, just didn't want a real fit to slip through.\n\nThanks,\n{signoff}",
            ),
        ]
        s, b = options[variant % len(options)]
        return {"subject": s, "body": b}

    if step == "f2":
        options = [
            (
                f"Re: {short_subj}",
                f"Hi {founder},\n\nLast ping from me — I know founder inboxes move fast. If timing isn't right for {role}, totally fine.\n\nKeep my link handy if you ever need an extra {lead_skill} pair of hands.{link_line}\n\nBest,\n{signoff}",
            ),
            (
                f"Re: {short_subj}",
                f"Hey {founder},\n\nClosing the loop so I don't crowd your inbox. Cheering on {company} from the sidelines — happy to reconnect down the road.\n\n{signoff}",
            ),
        ]
        s, b = options[variant % len(options)]
        return {"subject": s, "body": b}

    if tone == "casual":
        variants = [
            (
                f"idea for {company.lower()}",
                f"Hey {founder},\n\n{opener.capitalize()}. {lean_note}\n\nI work mostly with {skills_txt}. {proof_line}\n\nIf you're open to it, could I ship a tiny trial task or grab 10 mins ({avail})?\n\n{signoff}",
            ),
            (
                f"quick note on {company.lower()}",
                f"Hey {founder},\n\nNo cover letter, just two lines: {opener}, and it sits right next to the {skills_txt} work I enjoy most.\n\n{proof_line}\n\nWorth a quick chat this week?\n\n{signoff}",
            ),
            (
                f"{lead_skill.lower()} help for {company.lower()}?",
                f"Hi {founder},\n\n{company} caught my eye because {product} feels like a genuinely fun engineering problem.\n\nI'm {headline}. {proof_line}\n\nOpen to a 10-min intro ({avail})?\n\n{signoff}",
            ),
        ]
    elif tone == "proof":
        variants = [
            (
                f"{lead_skill} builder → {company}",
                f"Hi {founder},\n\n{opener.capitalize()}.\n\nClosest overlap on my side: {skills_txt}. {proof_line}\n\nHappy to share a 2-minute walkthrough or take a small issue off your backlog this week.\n\nBest,\n{signoff}",
            ),
            (
                f"small PR / trial for {company}?",
                f"Hi {founder},\n\nInstead of sending a long resume for {role}, I'd rather show how I build.\n\n{proof_line}\n\nGot one low-priority {lead_skill} bug or feature I could prototype to prove fit ({avail})?\n\n{signoff}",
            ),
            (
                f"re: {skills_txt} at {company}",
                f"Hey {founder},\n\n{opener.capitalize()}. Relevant stack matches: {skills_txt}.\n\n{proof_line}\n\nFree for a 15-minute technical chat if you're still looking.\n\nBest,\n{signoff}",
            ),
        ]
    elif tone == "intern":
        variants = [
            (
                f"hungry {lead_skill} intern — {company}",
                f"Hi {founder},\n\n{opener.capitalize()}. I'm {headline} and want to earn my spot on a lean team instead of collecting certificates.\n\n{proof_line}\n\nHappy to start with unglamorous bugs or a tiny test task ({avail}).\n\nBest,\n{signoff}",
            ),
            (
                f"early-career note for {company}",
                f"Hey {founder},\n\nMost student applications read the same, so I'll keep this blunt: I love building with {skills_txt} and ship fast.\n\n{proof_line}\n\nAny chance you'd take a flyer on a sharp intern for {company} ({avail})?\n\n{signoff}",
            ),
            (
                f"extra pair of hands at {company}",
                f"Hi {founder},\n\n{opener.capitalize()}. If your engineers have a backlog of small {lead_skill} tasks they never get to, I'd love to tackle them.\n\n{proof_line}\n\nOpen to a 10-min chat?\n\nBest,\n{signoff}",
            ),
        ]
    else:
        # Default: crisp, memorable, high-reply-rate founder outreach (<=85 words)
        variants = [
            (
                f"{company} — {lead_skill} & {role.lower()[:28].strip()}",
                f"Hi {founder},\n\n{opener.capitalize()}. {lean_note}\n\nI'm {headline}. {proof_line}\n\nOpen to a 10-min chat or a tiny trial task ({avail})?\n\nBest,\n{signoff}",
            ),
            (
                f"quick note — {company}",
                f"Hey {founder},\n\nLoved seeing {company} tackle {product}.\n\nI build with {skills_txt} ({avail}). {proof_line}\n\nWant me to send a quick sample or hop on a 15-min call this week?\n\n{signoff}",
            ),
            (
                f"writing straight re: {role.lower()[:34].strip()}",
                f"Hi {founder},\n\n{opener.capitalize()} and figured one concrete note beats 500 portal resumes.\n\n{proof_line}\n\nWorth a quick yes/no on a short starter project for {company}?\n\nBest,\n{signoff}",
            ),
        ]

    subject, body = variants[variant % len(variants)]
    subject = re.sub(r"\s+", " ", subject).strip()[:120]
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return {"subject": subject, "body": body}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward BYO API keys across HTTP redirects
        return None


def _call_optional_llm(prompt: str, settings: dict[str, Any]) -> str | None:
    provider = (settings.get("llm_provider") or "none").lower()
    raw_key = str(settings.get("llm_api_key") or "").strip()
    if provider == "none" or not raw_key or len(raw_key) > 300:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_key):
        return None
    safe_prompt = str(prompt or "")[:4000]
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        if provider == "gemini":
            model = (settings.get("llm_model") or "gemini-2.0-flash").strip()
            if not _MODEL_NAME_RE.match(model):
                return None
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload = json.dumps({"contents": [{"parts": [{"text": safe_prompt}]}]}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "x-goog-api-key": raw_key},
            )
            with opener.open(req, timeout=20) as r:
                data = json.loads(r.read(250_000))
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if provider == "groq":
            model = (settings.get("llm_model") or "llama-3.1-8b-instant").strip()
            if not _MODEL_NAME_RE.match(model):
                return None
            url = "https://api.groq.com/openai/v1/chat/completions"
            payload = json.dumps({
                "model": model,
                "messages": [{"role": "user", "content": safe_prompt}],
                "temperature": 0.65,
            }).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {raw_key}"},
            )
            with opener.open(req, timeout=20) as r:
                data = json.loads(r.read(250_000))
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
