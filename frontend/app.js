import { initializeApp } from "https://www.gstatic.com/firebasejs/11.10.0/firebase-app.js";
import {
  GoogleAuthProvider,
  getAuth,
  onAuthStateChanged,
  signInWithPopup,
  signOut,
} from "https://www.gstatic.com/firebasejs/11.10.0/firebase-auth.js";
import {
  addDoc,
  collection,
  deleteDoc,
  doc,
  getDoc,
  getFirestore,
  onSnapshot,
  query,
  setDoc,
  where,
  writeBatch,
} from "https://www.gstatic.com/firebasejs/11.10.0/firebase-firestore.js";

// Normalize 127.0.0.1 to localhost before Firebase Auth runs
const standaloneUrl = new URL(window.location.href);
if (standaloneUrl.hostname === "127.0.0.1") {
  standaloneUrl.hostname = "localhost";
  window.location.replace(standaloneUrl.toString());
}

const OperationType = {
  CREATE: "create",
  UPDATE: "update",
  DELETE: "delete",
  LIST: "list",
  GET: "get",
  WRITE: "write",
};

const state = {
  firebaseReady: false,
  user: null,
  profile: {},
  sampleLeads: [],
  leads: [],
  selectedId: null,
  activeView: "matches",
  activeFilter: "all",
  activeSeqTab: "initial",
  activeTone: "short",
  variantCounter: 0,
  searchQuery: "",
  expandedIds: new Set(),
  chatByLead: {},
  appsScriptLoaded: false,
  followup1Days: 4,
  followup2Days: 8,
  dailyLimit: 10,
  pulledRepos: [],
  llmSettings: { llm_provider: "none", llm_api_key: "" },
  activeSourceFilter: "all",
  nextOffset: 0,
  totals: { yc: 1468, himalayas: 125427 },
  isDiscovering: false,
  isLoadingMore: false,
};

const SLOP_PHRASES = [
  "i hope this email finds you well",
  "synerg",
  "passionate",
  "results-driven",
  "proven track record",
  "fast-paced environment",
  "earliest convenience",
  "dear sir",
  "dear madam",
  "esteem",
  "kindly consider",
  "aligns with my values",
  "great cultural fit",
  "bring a lot to the table",
  "quick learner",
];

function analyzeEmailSlop(text = "") {
  const clean = text.trim();
  const words = clean ? clean.split(/\s+/).length : 0;
  const low = clean.toLowerCase();
  const hits = SLOP_PHRASES.filter((p) => low.includes(p));
  if (hits.length) {
    return { words, ok: false, msg: `Avoid AI cliché: "${hits[0]}"` };
  }
  if (words > 110) {
    return { words, ok: false, msg: `${words}w is long — founders skim! Try "make it shorter"` };
  }
  if (words === 0) {
    return { words: 0, ok: true, msg: "Write a short, concrete note." };
  }
  return { words, ok: true, msg: `Human & crisp · ~${Math.max(5, Math.round(words / 3.5))}s read` };
}

function icsDate(iso) {
  return new Date(iso).toISOString().replace(/[-:]/g, "").split(".")[0] + "Z";
}

function downloadFollowupIcs(lead) {
  const base = lead.sent_at || new Date().toISOString();
  const f1 = addDays(base, state.followup1Days);
  const f2 = addDays(base, state.followup2Days);
  const f1End = new Date(new Date(f1).getTime() + 30 * 60000).toISOString();
  const f2End = new Date(new Date(f2).getTime() + 30 * 60000).toISOString();
  const company = (lead.company || "Startup").replace(/[\r\n,;]/g, " ");
  const ics = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//BackdoorFree//FollowUp//EN",
    "BEGIN:VEVENT",
    `UID:f1-${lead.id}@backdoorfree`,
    `DTSTART:${icsDate(f1)}`,
    `DTEND:${icsDate(f1End)}`,
    `SUMMARY:Follow-up #1: ${company}`,
    `DESCRIPTION:Reply in the same Gmail thread for ${company} (${lead.founder_email || "check Gmail"}).`,
    "END:VEVENT",
    "BEGIN:VEVENT",
    `UID:f2-${lead.id}@backdoorfree`,
    `DTSTART:${icsDate(f2)}`,
    `DTEND:${icsDate(f2End)}`,
    `SUMMARY:Follow-up #2 (Final): ${company}`,
    `DESCRIPTION:Send final polite follow-up to ${company} if no reply yet.`,
    "END:VEVENT",
    "END:VCALENDAR",
  ].join("\r\n");
  const blob = new Blob([ics], { type: "text/calendar;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `followup-${company.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.ics`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  toast(`Saved Day ${state.followup1Days} & Day ${state.followup2Days} calendar reminders!`);
}

let app = null;
let auth = null;
let db = null;
let unsubLeads = null;
let unsubChat = null;

const BRAND_PALETTE = [
  ["#18181b", "#ffffff"],
  ["#2563eb", "#ffffff"],
  ["#dc2626", "#ffffff"],
  ["#0f766e", "#ffffff"],
  ["#1e1b4b", "#e0e7ff"],
  ["#ea580c", "#ffffff"],
  ["#047857", "#ffffff"],
  ["#334155", "#ffffff"],
];

function esc(str = "") {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function colorFor(name = "") {
  let sum = 0;
  for (let i = 0; i < name.length; i++) sum += name.charCodeAt(i);
  return BRAND_PALETTE[sum % BRAND_PALETTE.length];
}

function safeHttpUrl(url = "") {
  const s = String(url || "").trim();
  if (!s) return "";
  const m = s.match(/^(https?):\/\/(.+)/i);
  if (!m) return "";
  return `${m[1].toLowerCase()}://${m[2]}`.slice(0, 1000);
}

function sourcesString(sources) {
  if (Array.isArray(sources)) {
    return Array.from(new Set(sources.map((s) => String(s || "").trim()).filter(Boolean))).slice(0, 20).join(", ").slice(0, 800);
  }
  return Array.from(new Set(String(sources || "Sample preview").split(",").map((s) => s.trim()).filter(Boolean))).join(", ").slice(0, 800);
}

function sourcesCount(sources) {
  const s = sourcesString(sources);
  return s ? s.split(",").filter((x) => x.trim()).length : 1;
}

function scopedLeadId(rawId, uid) {
  const prefix = `${uid}_`;
  const clean = String(rawId || `lead_${Date.now()}`).replace(/[^a-zA-Z0-9_-]/g, "_");
  const base = clean.startsWith(prefix) ? clean : `${prefix}${clean}`;
  return base.slice(0, 195);
}

function logoHtml(lead, cls = "company-logo", extraStyle = "") {
  const [bg, fg] = colorFor(lead.company);
  const letter = esc((lead.company || "?").slice(0, 1).toUpperCase());
  const directLogo = safeHttpUrl(lead.logo_url);
  if (directLogo) {
    return `<div class="${cls}" style="background:${bg};color:${fg};${extraStyle}" title="${esc(lead.company)}"><img src="${esc(directLogo)}" alt="" loading="lazy" decoding="async" data-fallback-letter="${letter}" /></div>`;
  }
  const domain = (lead.domain || "").replace(/[^a-zA-Z0-9.-]/g, "");
  if (domain && domain.includes(".")) {
    const src = `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=128`;
    return `<div class="${cls}" style="background:${bg};color:${fg};${extraStyle}" title="${esc(lead.company)}"><img src="${src}" alt="" loading="lazy" decoding="async" data-fallback-letter="${letter}" /></div>`;
  }
  return `<div class="${cls}" style="background:${bg};color:${fg};${extraStyle}" title="${esc(lead.company)}">${letter}</div>`;
}

function initials(name = "") {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "BF";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function shortDate(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function addDays(iso, days) {
  const d = new Date(iso);
  d.setDate(d.getDate() + Number(days || 0));
  return d.toISOString();
}

function handleFirestoreError(error, operationType, path) {
  const u = auth?.currentUser;
  const errInfo = {
    error: error instanceof Error ? error.message : String(error),
    operationType,
    path,
    authInfo: {
      userId: u?.uid || null,
      email: u?.email || null,
      emailVerified: u?.emailVerified ?? null,
      isAnonymous: u?.isAnonymous ?? null,
      tenantId: u?.tenantId || null,
      providerInfo: (u?.providerData || []).map((p) => ({ providerId: p.providerId, email: p.email })),
    },
  };
  console.error("Firestore Error: ", JSON.stringify(errInfo));
  toast(errInfo.error.includes("permission") ? "Permission denied — please sign in and retry." : "Sync error. Check console.");
  throw new Error(JSON.stringify(errInfo));
}

let toastTimer;
function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 2900);
}

function showAuthFallback(msg) {
  const banner = document.getElementById("authBanner");
  document.getElementById("authStandaloneLink").href = window.location.href;
  document.getElementById("authBannerText").textContent = msg;
  banner.classList.remove("hidden");
}

function hideAuthFallback() {
  document.getElementById("authBanner").classList.add("hidden");
}

async function ensureSignedIn() {
  if (!auth) throw new Error("Sign-in is still loading. Try again in a moment.");
  if (auth.currentUser) return auth.currentUser;
  try {
    const cred = await signInWithPopup(auth, new GoogleAuthProvider());
    hideAuthFallback();
    return cred.user;
  } catch (err) {
    const code = err?.code || "";
    if (
      window.self !== window.top ||
      ["auth/popup-blocked", "auth/popup-closed-by-user", "auth/cancelled-popup-request", "auth/unauthorized-domain"].includes(code)
    ) {
      showAuthFallback("Sign-in popup was blocked or closed. Open this page in a browser tab to sign in with Google.");
    }
    throw err;
  }
}

async function api(url, opts = {}) {
  const headers = opts.body instanceof FormData ? {} : { "Content-Type": "application/json", ...(opts.headers || {}) };
  const res = await fetch(url, { ...opts, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
  return data;
}

function cleanLeadForFirestore(lead, uid) {
  const drafts = {};
  for (const step of ["initial", "f1", "f2"]) {
    const d = lead.drafts?.[step];
    if (d) {
      drafts[step] = {
        subject: String(d.subject || "").slice(0, 300),
        body: String(d.body || "").slice(0, 4000),
        tone: String(d.tone || "short").slice(0, 30),
        is_custom: Boolean(d.is_custom),
      };
    }
  }
  return {
    ownerId: uid,
    company: String(lead.company || "Startup").slice(0, 120),
    domain: String(lead.domain || "").slice(0, 180),
    summary: String(lead.summary || "").slice(0, 400),
    founder: String(lead.founder || "").slice(0, 120),
    founder_role: String(lead.founder_role || "Founder").slice(0, 120),
    founder_email: String(lead.founder_email || "").slice(0, 254),
    email_verified_mx: String(lead.email_verified_mx || "").slice(0, 120),
    role: String(lead.role || "Software Engineer").slice(0, 160),
    location: String(lead.location || "Remote").slice(0, 120),
    source: String(lead.source || "Match").slice(0, 160),
    source_url: safeHttpUrl(lead.source_url),
    match_score: Math.max(0, Math.min(100, Number(lead.match_score || 75))),
    badge: String(lead.badge || "").slice(0, 80),
    reason: String(lead.reason || "").slice(0, 600),
    details: String(lead.details || "").slice(0, 2500),
    what_they_build: String(lead.what_they_build || "").slice(0, 600),
    hook_hint: String(lead.hook_hint || "").slice(0, 300),
    status: ["draft", "sent", "replied", "skipped"].includes(lead.status) ? lead.status : "draft",
    claimed: Boolean(lead.claimed),
    sent_at: String(lead.sent_at || "").slice(0, 64),
    replied_at: String(lead.replied_at || "").slice(0, 64),
    drafts,
    updatedAt: new Date().toISOString(),
  };
}

function cleanProfileForFirestore(profile, uid) {
  return {
    ownerId: uid,
    first_name: String(profile.first_name || "Friend").slice(0, 80),
    full_name: String(profile.full_name || profile.first_name || "Builder").slice(0, 120),
    email: String(profile.email || "").slice(0, 254),
    linkedin_url: safeHttpUrl(profile.linkedin_url).slice(0, 500),
    portfolio_url: safeHttpUrl(profile.portfolio_url).slice(0, 500),
    github_url: safeHttpUrl(profile.github_url).slice(0, 500),
    headline: String(profile.headline || "").slice(0, 400),
    role_target: String(profile.role_target || "Software Engineer Intern").slice(0, 120),
    skills: String(profile.skills || "").slice(0, 500),
    experience_level: String(profile.experience_level || "intern").slice(0, 40),
    location_pref: String(profile.location_pref || "Remote").slice(0, 120),
    visa_status: String(profile.visa_status || "").slice(0, 160),
    proof: String(profile.proof || "").slice(0, 1000),
    education: String(profile.education || "").slice(0, 250),
    sources: sourcesString(profile.sources),
    updatedAt: new Date().toISOString(),
  };
}

async function saveLeadDoc(lead) {
  const user = await ensureSignedIn();
  const docId = scopedLeadId(lead.id, user.uid);
  const payload = cleanLeadForFirestore(lead, user.uid);
  try {
    await setDoc(doc(db, "leads", docId), payload);
    lead.id = docId;
    lead.ownerId = user.uid;
    return docId;
  } catch (err) {
    handleFirestoreError(err, OperationType.WRITE, `leads/${docId}`);
  }
}

async function saveLeadsBatch(leads) {
  if (!leads || !leads.length) return;
  const user = await ensureSignedIn();
  const batch = writeBatch(db);
  const chunk = leads.slice(0, 400);
  for (const lead of chunk) {
    const docId = scopedLeadId(lead.id, user.uid);
    const payload = cleanLeadForFirestore(lead, user.uid);
    batch.set(doc(db, "leads", docId), payload);
    lead.id = docId;
    lead.ownerId = user.uid;
  }
  try {
    await batch.commit();
  } catch (err) {
    handleFirestoreError(err, OperationType.WRITE, "leads/batch");
  }
}

async function saveProfileDoc(profile) {
  const user = await ensureSignedIn();
  const payload = cleanProfileForFirestore(profile, user.uid);
  try {
    await setDoc(doc(db, "profiles", user.uid), payload);
    state.profile = payload;
  } catch (err) {
    handleFirestoreError(err, OperationType.WRITE, `profiles/${user.uid}`);
  }
}

function openModal(id) { document.getElementById(id).classList.add("open"); }
function closeModal(id) { document.getElementById(id).classList.remove("open"); }
function openMobileDrawer() {
  document.getElementById("mobileComposerDrawer").classList.add("open");
  renderComposerInto(document.getElementById("mobileComposerMount"), true);
}
function closeMobileDrawer() { document.getElementById("mobileComposerDrawer").classList.remove("open"); }

function activeLeadsList() {
  return state.user ? (state.leads.length ? state.leads : state.sampleLeads) : state.sampleLeads;
}

function selectedLead() {
  const list = activeLeadsList();
  return list.find((l) => l.id === state.selectedId) || list[0] || null;
}

function gmailUrl(lead, draft) {
  const params = new URLSearchParams({
    view: "cm", fs: "1", to: lead.founder_email || "", su: draft.subject || "", body: draft.body || "",
  });
  return `https://mail.google.com/mail/?${params.toString()}`;
}

function googleSearchFounderUrl(lead) {
  const q = lead.founder && !lead.founder.toLowerCase().includes("hiring")
    ? `"${lead.founder}" "${lead.company}" email OR linkedin`
    : `"${lead.company}" founder email linkedin`;
  return `https://www.google.com/search?q=${encodeURIComponent(q)}`;
}

const GUEST_KEYS = {
  leads: "bf_guest_leads_v1",
  profile: "bf_guest_profile_v1",
  chat: "bf_guest_chat_v1",
};

let _guestSaveTimer;
function saveGuestState(immediate = false) {
  if (state.user) return;
  const run = () => {
    try {
      localStorage.setItem(GUEST_KEYS.leads, JSON.stringify((state.sampleLeads || []).slice(0, 120)));
      localStorage.setItem(GUEST_KEYS.profile, JSON.stringify(state.profile || {}));
      localStorage.setItem(GUEST_KEYS.chat, JSON.stringify(state.chatByLead || {}));
    } catch { /* quota or privacy mode */ }
  };
  clearTimeout(_guestSaveTimer);
  if (immediate) run();
  else _guestSaveTimer = setTimeout(run, 180);
}

function loadGuestState() {
  try {
    const rawLeads = localStorage.getItem(GUEST_KEYS.leads);
    const rawProfile = localStorage.getItem(GUEST_KEYS.profile);
    const rawChat = localStorage.getItem(GUEST_KEYS.chat);
    return {
      leads: rawLeads ? JSON.parse(rawLeads) : null,
      profile: rawProfile ? JSON.parse(rawProfile) : null,
      chat: rawChat ? JSON.parse(rawChat) : null,
    };
  } catch {
    return { leads: null, profile: null, chat: null };
  }
}

function renderAuthArea() {
  const area = document.getElementById("authArea");
  const hint = document.getElementById("signedInHint");
  if (state.user) {
    const label = state.user.displayName || state.user.email || "Signed in";
    area.innerHTML = `<span class="pill pill-gray" style="padding:5px 10px;">${esc(label)}</span><button class="btn btn-sm" id="btnSignOut" type="button">Sign out</button>`;
    document.getElementById("btnSignOut")?.addEventListener("click", async () => { await signOut(auth); toast("Signed out"); });
    hint.textContent = state.leads.length ? "· synced to your account" : "· showing samples (scan or save to add yours)";
  } else {
    area.innerHTML = `<button class="btn btn-sm btn-primary" id="btnSignIn" type="button">Sign in with Google</button>`;
    document.getElementById("btnSignIn")?.addEventListener("click", async () => {
      try { await ensureSignedIn(); toast("Signed in!"); } catch (e) {
        if (e?.code !== "auth/popup-closed-by-user") toast("Sign-in cancelled or blocked.");
      }
    });
    hint.textContent = "· saved locally (no login needed)";
  }
}

function renderHeader() {
  const list = activeLeadsList();
  const name = (state.profile.first_name || "").trim();
  const count = list.length;
  const emailReady = list.filter((l) => (l.founder_email || "").includes("@")).length;
  const srcCount = sourcesCount(state.profile.sources);

  document.getElementById("heroTitle").textContent = name
    ? `${name}, ${count} founders could hire you`
    : `${count} startups could hire you`;
  document.getElementById("heroSub").textContent = emailReady > 0
    ? `${emailReady} of ${count} loaded startups have public emails ready to send. Click Find live startups anytime for fresh roles from YC, HN, Himalayas & more — free.`
    : `All ${count} tailored founder drafts & Day ${state.followup1Days}/Day ${state.followup2Days} follow-ups are free. Click Find live startups for fresh openings with public emails.`;
  document.getElementById("avatarDot").textContent = state.profile.full_name || name ? initials(state.profile.full_name || name) : "RF";
  document.getElementById("researchLabel").textContent = name ? `Researched from ${srcCount} source${srcCount === 1 ? "" : "s"} ›` : "Your profile & GitHub ›";
  document.getElementById("navPipelineCount").textContent = count;

  document.getElementById("logoCluster").innerHTML = list.slice(0, 5).map((l) => logoHtml(l, "squircle")).join("");
}

function isFresh7d(lead) {
  return lead.age_days !== null && lead.age_days !== undefined && Number(lead.age_days) <= 7;
}

function freshnessPill(lead) {
  const lbl = (lead.freshness_label || "").trim();
  if (!lbl || lbl === "Sample") return "";
  if (isFresh7d(lead)) return `<span class="pill pill-fresh">● ${esc(lbl)}</span>`;
  if (lbl === "Actively hiring") return `<span class="pill pill-green">${esc(lbl)}</span>`;
  return `<span class="pill pill-gray">${esc(lbl)}</span>`;
}

function renderFilters() {
  const list = activeLeadsList();
  const total = list.length;
  const fresh = list.filter(isFresh7d).length;
  const hasEmail = list.filter((l) => (l.founder_email || "").includes("@")).length;
  const claimed = list.filter((l) => l.claimed).length;
  const sent = list.filter((l) => l.status === "sent").length;
  const replied = list.filter((l) => l.status === "replied").length;

  document.getElementById("cAll").textContent = total;
  const cFresh = document.getElementById("cFresh");
  if (cFresh) cFresh.textContent = fresh;
  document.getElementById("cEmail").textContent = hasEmail;
  document.getElementById("cClaimed").textContent = claimed;
  document.getElementById("cSent").textContent = sent;
  document.getElementById("cReplied").textContent = replied;
  document.getElementById("claimedSummary").textContent = `${claimed} of ${total} claimed`;
  document.getElementById("btnClaimAll").textContent = claimed === total && total > 0 ? "Unclaim all" : `Claim all ${total}`;

  document.querySelectorAll(".chip[data-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.filter === state.activeFilter);
  });
  document.querySelectorAll(".src-chip[data-source-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.sourceFilter === state.activeSourceFilter);
  });
}

function filteredLeads() {
  const q = state.searchQuery.trim().toLowerCase();
  const srcF = state.activeSourceFilter;
  return activeLeadsList().filter((l) => {
    if (srcF && srcF !== "all") {
      const srcName = (l.source || "").toLowerCase();
      if (srcF === "yc" && !srcName.includes("combinator")) return false;
      if (srcF === "hn" && !srcName.includes("hn")) return false;
      if (srcF === "himalayas" && !srcName.includes("himalayas")) return false;
      if (srcF === "remoteok" && !srcName.includes("remoteok")) return false;
      if (srcF === "jobicy" && !srcName.includes("jobicy")) return false;
      if (srcF === "remotive" && !srcName.includes("remotive")) return false;
    }
    if (state.activeFilter === "fresh" && !isFresh7d(l)) return false;
    if (state.activeFilter === "has_email" && !(l.founder_email || "").includes("@")) return false;
    if (state.activeFilter === "claimed" && !l.claimed) return false;
    if (state.activeFilter === "sent" && l.status !== "sent") return false;
    if (state.activeFilter === "replied" && l.status !== "replied") return false;
    if (!q) return true;
    return [l.company, l.founder, l.founder_email, l.role, l.location, l.source, l.summary]
      .some((v) => (v || "").toLowerCase().includes(q));
  });
}

function mxPill(lead) {
  const v = lead.email_verified_mx || "";
  if (!v) return "";
  if (v.startsWith("valid")) return `<span class="pill pill-green">MX ✓ ${esc(v.replace(/^valid\s*/i, ""))}</span>`;
  return `<span class="pill pill-red">MX ✗ ${esc(v.replace(/^invalid\s*/i, ""))}</span>`;
}

function statusPillFor(lead) {
  if (lead.status === "replied") return `<span class="pill pill-green">Replied</span>`;
  if (lead.status === "sent") return `<span class="pill pill-blue">Sent ${shortDate(lead.sent_at)}</span>`;
  if (lead.status === "skipped") return `<span class="pill pill-gray">Skipped</span>`;
  if ((lead.founder_email || "").includes("@")) return `<span class="pill pill-green">Email found</span>`;
  return `<span class="pill pill-gray">Draft ready</span>`;
}

function renderMatchList() {
  const list = document.getElementById("matchList");
  const rows = filteredLeads();
  if (!rows.length) {
    list.innerHTML = `<div style="padding:36px 20px; text-align:center; color:var(--ink-muted);">No matches in this filter yet. Click <strong>↻ Find live startups</strong> or <strong>Load more</strong> to scan fresh openings.</div>`;
    return;
  }

  const activeId = selectedLead()?.id;
  list.innerHTML = rows.map((l) => {
    const isSelected = l.id === activeId;
    const isExpanded = state.expandedIds.has(l.id);
    const badgeTone = (l.badge || "").startsWith("YC") ? "pill-yc"
      : (l.badge || "").toLowerCase().includes("nobody") ? "pill-amber"
      : (l.badge || "").toLowerCase().includes("direct") ? "pill-green"
      : "pill-gray";
    const safeUrl = safeHttpUrl(l.source_url);

    return `
      <article class="match-row ${isSelected ? "selected" : ""}" data-id="${esc(l.id)}">
        ${logoHtml(l)}
        <div class="match-body">
          <div class="match-top">
            <div style="min-width:0;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <h3 class="match-name">${esc(l.company)}</h3>
                <span class="pill pill-blue">${l.match_score || 75}% fit</span>
                ${l.badge ? `<span class="pill ${badgeTone}">${esc(l.badge)}</span>` : ""}
                ${freshnessPill(l)}
              </div>
              <p class="match-summary">${esc(l.summary)}</p>
            </div>
            <button type="button" class="btn btn-sm ${l.claimed ? "btn-primary" : ""}" data-claim="${esc(l.id)}">
              ${l.claimed ? "✓ Claimed" : "Claim"}
            </button>
          </div>

          <div class="match-meta">
            <strong>${esc(l.founder || "Hiring team")}</strong>
            <span>· ${esc(l.location || "Remote")}</span>
            <span>· ${esc(l.source || "Match")}</span>
            ${(l.founder_email || "").includes("@") ? `<button type="button" class="email-copy-pill" data-copy-email="${esc(l.founder_email)}" data-stop="1" title="Click to copy email">${esc(l.founder_email)}</button>` : ""}
            ${statusPillFor(l)}
            ${mxPill(l)}
          </div>

          <p class="match-reason">
            ${esc(l.reason)}
            <button type="button" data-details="${esc(l.id)}" style="background:none;border:none;padding:0 0 0 4px;color:var(--ink-muted);text-decoration:underline;font-weight:600;">
              ${isExpanded ? "Less ▴" : "Details ▾"}
            </button>
          </p>

          ${isExpanded ? `
            <div class="match-details-box">
              <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;">
                <span class="pill pill-gray">${esc(l.role)}</span>
                <span class="pill pill-gray">${esc(l.location)}</span>
              </div>
              <div style="margin-bottom:8px;"><strong>Details:</strong> ${esc(l.details || l.what_they_build)}</div>
              <div style="display:flex;flex-wrap:wrap;gap:12px;font-weight:600;font-size:12px;">
                <a href="${esc(googleSearchFounderUrl(l))}" target="_blank" rel="noopener noreferrer" data-stop="1" style="color:var(--accent);">Find founder email ↗</a>
                ${safeUrl ? `<a href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer" data-stop="1" style="color:var(--accent);">View original post ↗</a>` : ""}
                <button type="button" data-delete="${esc(l.id)}" style="background:none;border:none;padding:0;color:var(--red-ink);font-weight:600;">Remove</button>
              </div>
            </div>
          ` : ""}

          <button type="button" class="btn btn-sm mobile-edit-btn" data-mobile-open="${esc(l.id)}">Open &amp; edit email draft →</button>
        </div>
      </article>
    `;
  }).join("");
}

function renderComposer() {
  renderComposerInto(document.getElementById("composerMount"), false);
  if (document.getElementById("mobileComposerDrawer").classList.contains("open")) {
    renderComposerInto(document.getElementById("mobileComposerMount"), true);
  }
}

function renderComposerInto(mount, isMobile) {
  if (!mount) return;
  const lead = selectedLead();
  if (!lead) {
    mount.innerHTML = `<div class="card" style="padding:28px;text-align:center;color:var(--ink-muted);">Select a startup to edit &amp; send its email.</div>`;
    return;
  }

  const draft = lead.drafts?.[state.activeSeqTab] || { subject: "", body: "", tone: "short" };
  const slop = analyzeEmailSlop(draft.body || "");
  const wordCount = slop.words;
  const f1Label = lead.sent_at ? shortDate(addDays(lead.sent_at, state.followup1Days)) : `Day ${state.followup1Days}`;
  const f2Label = lead.sent_at ? shortDate(addDays(lead.sent_at, state.followup2Days)) : `Day ${state.followup2Days}`;
  const chatMsgs = state.chatByLead[lead.id] || [];
  const pfx = isMobile ? "m_" : "d_";
  const aiActive = state.llmSettings.llm_provider !== "none" && state.llmSettings.llm_api_key;

  mount.innerHTML = `
    <div class="card">
      <div class="composer-head">
        <span><strong style="color:#d93025;">M</strong> &nbsp;Tailored draft ${aiActive ? `<span class="ai-badge-on">AI active</span>` : "· Free &amp; unlocked"}</span>
        <span class="pill ${slop.ok ? "pill-green" : "pill-amber"}" data-el="wordpill">${wordCount} words</span>
      </div>

      <div class="composer-to">
        <div style="display:flex;align-items:center;gap:9px;">
          ${logoHtml(lead, "company-logo", "width:28px;height:28px;border-radius:8px;font-size:12px;")}
          <div style="font-size:12.5px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
            To: <strong>${esc(lead.founder || "Hiring team")}</strong> · ${esc(lead.company)}
          </div>
        </div>
        <div style="display:flex;gap:6px;">
          <input class="input" data-el="email" type="email" value="${esc(lead.founder_email || "")}" placeholder="Paste email (e.g. name@${esc(lead.domain || "startup.com")})" style="padding:7px 10px;font-size:12.5px;" />
          <button class="btn btn-sm" data-el="mx" type="button">MX</button>
          <a class="btn btn-sm" href="${esc(googleSearchFounderUrl(lead))}" target="_blank" rel="noopener noreferrer">Find ↗</a>
        </div>
        ${lead.email_verified_mx ? `<div style="font-size:11.5px;">${mxPill(lead)}</div>` : ""}
      </div>

      <div class="seq-tabs">
        <button class="seq-tab ${state.activeSeqTab === "initial" ? "active" : ""}" data-seq="initial" type="button">Initial</button>
        <button class="seq-tab ${state.activeSeqTab === "f1" ? "active" : ""}" data-seq="f1" type="button">Follow-up 1 (${esc(f1Label)})</button>
        <button class="seq-tab ${state.activeSeqTab === "f2" ? "active" : ""}" data-seq="f2" type="button">Follow-up 2 (${esc(f2Label)})</button>
      </div>

      <div class="subject-row">
        <span style="color:var(--ink-muted); flex-shrink:0;">Subject:</span>
        <input data-el="subject" type="text" value="${esc(draft.subject || "")}" aria-label="Email subject" />
      </div>

      ${state.activeSeqTab === "initial" ? `
        <div class="tone-strip">
          <div style="display:flex;gap:5px;flex-wrap:wrap;">
            ${["short", "casual", "intern", "proof"].map((t) => `
              <button type="button" class="chip ${state.activeTone === t ? "active" : ""}" data-tone="${t}" style="padding:4px 10px;">
                ${t === "proof" ? "Builder" : t[0].toUpperCase() + t.slice(1)}
              </button>
            `).join("")}
          </div>
          <button type="button" data-el="regen" class="btn btn-sm" style="padding:4px 10px;">↻ New angle</button>
        </div>
      ` : ""}

      <div class="composer-body">
        <textarea data-el="body" id="${pfx}body" aria-label="Email body">${esc(draft.body || "")}</textarea>
        <div class="slop-bar ${slop.ok ? "slop-good" : "slop-warn"}" data-el="slopbar">
          <span>${slop.ok ? "✓" : "⚠"} ${esc(slop.msg)}</span>
        </div>
      </div>

      <div class="chat-box">
        <div class="chat-log" data-el="chatlog">
          ${chatMsgs.length
            ? chatMsgs.map((m) => `<div class="chat-msg ${m.sender === "user" ? "user" : "assistant"}">${esc(m.text)}</div>`).join("")
            : `<div class="chat-msg assistant">Try: "make it shorter", "more casual", "add github link", "mention Python", or "skip".</div>`
          }
        </div>
        <form class="chat-form" data-el="chatform">
          <input class="input" data-el="chatinput" placeholder="Ask to tweak this email..." style="padding:7px 10px;font-size:12px;" />
          <button class="btn btn-sm btn-primary" type="submit">Edit</button>
        </form>
      </div>

      <div class="composer-footer">
        <a class="big-cta" data-el="gmail" href="${esc(gmailUrl(lead, draft))}" target="_blank" rel="noopener noreferrer">
          <span>Open draft in Gmail</span>
          <span class="big-cta-arrow">›</span>
        </a>
        <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px;">
          <button type="button" class="btn btn-sm" data-el="copy">Copy</button>
          <button type="button" class="btn btn-sm" data-el="save">Save</button>
          <button type="button" class="btn btn-sm" data-el="status">
            ${lead.status === "sent" ? "Replied?" : lead.status === "replied" ? "✓ Replied" : "Mark Sent"}
          </button>
        </div>
        ${lead.status === "sent" ? `<button type="button" class="btn btn-sm" data-el="ics" style="width:100%;">Add Day ${state.followup1Days} &amp; ${state.followup2Days} reminders to Calendar (.ics)</button>` : ""}
        <div style="text-align:center;font-size:11.5px;color:var(--ink-muted);">Sent from your own Gmail · Nothing goes out automatically</div>
        <div class="kbd-hint">
          <span><kbd>↑</kbd><kbd>↓</kbd> switch</span>
          <span><kbd>/</kbd> search</span>
          <span><kbd>c</kbd> copy</span>
          <span><kbd>g</kbd> Gmail</span>
        </div>
      </div>
    </div>
  `;

  const emailEl = mount.querySelector('[data-el="email"]');
  const subjEl = mount.querySelector('[data-el="subject"]');
  const bodyEl = mount.querySelector('[data-el="body"]');
  const gmailBtn = mount.querySelector('[data-el="gmail"]');
  const syncLink = () => {
    lead.founder_email = emailEl.value.trim();
    lead.drafts = {
      ...(lead.drafts || {}),
      [state.activeSeqTab]: {
        ...(lead.drafts?.[state.activeSeqTab] || {}),
        subject: subjEl.value,
        body: bodyEl.value,
        tone: state.activeTone,
        is_custom: true,
      },
    };
    if (!state.user) saveGuestState();
    gmailBtn.href = gmailUrl(lead, { subject: subjEl.value, body: bodyEl.value });
    const s = analyzeEmailSlop(bodyEl.value);
    const wp = mount.querySelector('[data-el="wordpill"]');
    if (wp) {
      wp.textContent = `${s.words} words`;
      wp.className = `pill ${s.ok ? "pill-green" : "pill-amber"}`;
    }
    const sb = mount.querySelector('[data-el="slopbar"]');
    if (sb) {
      sb.className = `slop-bar ${s.ok ? "slop-good" : "slop-warn"}`;
      sb.innerHTML = `<span>${s.ok ? "✓" : "⚠"} ${esc(s.msg)}</span>`;
    }
  };
  emailEl?.addEventListener("input", syncLink);
  subjEl?.addEventListener("input", syncLink);
  bodyEl?.addEventListener("input", syncLink);
  mount.querySelector('[data-el="ics"]')?.addEventListener("click", () => downloadFollowupIcs(lead));

  mount.querySelector('[data-el="mx"]')?.addEventListener("click", async () => {
    const target = emailEl.value.trim() || lead.domain;
    if (!target) return toast("Add an email or domain first.");
    try {
      const res = await api("/api/check-mx", { method: "POST", body: JSON.stringify({ target }) });
      lead.founder_email = emailEl.value.trim();
      lead.email_verified_mx = `${res.valid ? "valid" : "invalid"} (${res.provider})`;
      if (state.user) await saveLeadDoc(lead); else saveGuestState(true);
      toast(res.valid ? `MX verified: ${res.provider}` : `MX warning: ${res.provider}`);
      renderAll();
    } catch (e) { toast(e.message); }
  });

  mount.querySelectorAll(".seq-tab").forEach((btn) => {
    btn.addEventListener("click", () => { state.activeSeqTab = btn.dataset.seq; renderComposer(); });
  });

  const useAi = () => state.llmSettings.llm_provider !== "none" && Boolean(state.llmSettings.llm_api_key);

  mount.querySelectorAll("[data-tone]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.activeTone = btn.dataset.tone;
      state.variantCounter = 0;
      try {
        const res = await api("/api/draft", {
          method: "POST",
          body: JSON.stringify({
            lead, profile: state.profile, settings: state.llmSettings,
            step: state.activeSeqTab, tone: state.activeTone, variant: 0, use_llm: useAi(),
          }),
        });
        lead.drafts = { ...(lead.drafts || {}), [state.activeSeqTab]: res.draft };
        if (state.user) await saveLeadDoc(lead); else saveGuestState(true);
        renderComposer();
      } catch (e) { toast(e.message); }
    });
  });

  mount.querySelector('[data-el="regen"]')?.addEventListener("click", async () => {
    state.variantCounter = (state.variantCounter + 1) % 3;
    try {
      const res = await api("/api/draft", {
        method: "POST",
        body: JSON.stringify({
          lead, profile: state.profile, settings: state.llmSettings,
          step: state.activeSeqTab, tone: state.activeTone, variant: state.variantCounter, use_llm: useAi(),
        }),
      });
      lead.drafts = { ...(lead.drafts || {}), [state.activeSeqTab]: res.draft };
      if (state.user) await saveLeadDoc(lead); else saveGuestState(true);
      toast(useAi() ? "Rewrote with AI!" : `Switched to angle #${state.variantCounter + 1}`);
      renderComposer();
    } catch (e) { toast(e.message); }
  });

  mount.querySelector('[data-el="save"]')?.addEventListener("click", async () => {
    lead.founder_email = emailEl.value.trim();
    lead.drafts = { ...(lead.drafts || {}), [state.activeSeqTab]: { subject: subjEl.value, body: bodyEl.value, tone: state.activeTone, is_custom: true } };
    if (state.user) {
      try { await saveLeadDoc(lead); toast("Saved to your Google account!"); }
      catch (e) { toast(e.message || "Could not save draft."); }
    } else {
      saveGuestState(true);
      toast("Saved in this browser!");
    }
    renderMatchList();
  });

  mount.querySelector('[data-el="copy"]')?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(`Subject: ${subjEl.value}\n\n${bodyEl.value}`);
      toast("Copied subject & body");
    } catch { toast("Copy failed — select manually"); }
  });

  mount.querySelector('[data-el="status"]')?.addEventListener("click", async () => {
    const next = lead.status === "draft" ? "sent" : lead.status === "sent" ? "replied" : "draft";
    lead.status = next;
    if (next === "sent") { lead.sent_at = new Date().toISOString(); lead.claimed = true; }
    if (next === "replied") { lead.replied_at = new Date().toISOString(); }
    if (next === "draft") { lead.sent_at = ""; lead.replied_at = ""; }
    if (state.user) {
      try { await saveLeadDoc(lead); } catch { /* handled */ }
    } else {
      saveGuestState(true);
    }
    toast(`Marked ${lead.company} as ${next}`);
    renderAll();
  });

  mount.querySelector('[data-el="chatform"]')?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = mount.querySelector('[data-el="chatinput"]');
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    try {
      const res = await api("/api/chat-edit", {
        method: "POST",
        body: JSON.stringify({
          lead, profile: state.profile, settings: state.llmSettings,
          draft: { subject: subjEl.value, body: bodyEl.value }, step: state.activeSeqTab, instruction: msg,
        }),
      });
      if (res.action === "edit") lead.drafts = { ...(lead.drafts || {}), [state.activeSeqTab]: res.draft };
      if (res.action === "skip") { lead.status = "skipped"; lead.claimed = false; }
      if (state.user) {
        const existsInCloud = state.leads.some((l) => l.id === lead.id && l.id.startsWith(`${state.user.uid}_`));
        const parentId = (res.action === "edit" || res.action === "skip" || !existsInCloud) ? await saveLeadDoc(lead) : lead.id;
        const replyText = String(res.reply || "Updated.").trim().slice(0, 2000) || "Updated.";
        await addDoc(collection(db, "chat_messages"), { ownerId: state.user.uid, leadId: parentId, sender: "user", text: msg.slice(0, 2000), createdAt: new Date().toISOString() });
        await addDoc(collection(db, "chat_messages"), { ownerId: state.user.uid, leadId: parentId, sender: "assistant", text: replyText, createdAt: new Date().toISOString() });
      } else {
        state.chatByLead[lead.id] = [...(state.chatByLead[lead.id] || []), { sender: "user", text: msg }, { sender: "assistant", text: res.reply }];
        saveGuestState(true);
      }
      toast(res.reply);
      renderAll();
    } catch (err) { toast(err.message); }
  });

  const log = mount.querySelector('[data-el="chatlog"]');
  if (log) log.scrollTop = log.scrollHeight;
}

function renderPipeline() {
  const list = activeLeadsList();
  document.getElementById("pipelineStats").innerHTML = [
    ["Total leads", list.length],
    ["Has email", list.filter((l) => (l.founder_email || "").includes("@")).length],
    ["Sent", list.filter((l) => l.status === "sent").length],
    ["Replied", list.filter((l) => l.status === "replied").length],
    ["Skipped", list.filter((l) => l.status === "skipped").length],
  ].map(([label, num]) => `<div class="stat-card"><div class="stat-num">${num}</div><div class="stat-label">${label}</div></div>`).join("");

  const tbody = document.getElementById("pipelineTableBody");
  tbody.innerHTML = list.map((l) => `
    <tr>
      <td><strong>${esc(l.company)}</strong><div style="font-size:12px;color:var(--ink-muted);">${esc(l.role)}</div></td>
      <td>
        <div>${esc(l.founder_email || "—")}</div>
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;align-items:center;">
          ${mxPill(l)}
          ${!l.founder_email ? `<a href="${esc(googleSearchFounderUrl(l))}" target="_blank" rel="noopener noreferrer" style="font-size:12px;color:var(--accent);font-weight:600;">Find email ↗</a>` : ""}
        </div>
      </td>
      <td><div>${esc(l.source || "Match")}</div><div style="margin-top:4px;"><span class="pill pill-blue">${l.match_score || 75}% fit</span></div></td>
      <td>
        ${statusPillFor(l)}
        ${l.sent_at ? `<div style="font-size:11.5px;color:var(--ink-muted);margin-top:4px;">F1: ${shortDate(addDays(l.sent_at, state.followup1Days))} · F2: ${shortDate(addDays(l.sent_at, state.followup2Days))}</div>` : ""}
      </td>
      <td><button class="btn btn-sm" data-pipe-open="${esc(l.id)}">Open draft</button></td>
    </tr>
  `).join("");

  tbody.querySelectorAll("[data-pipe-open]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedId = btn.dataset.pipeOpen;
      state.activeSeqTab = "initial";
      switchView("matches");
      renderAll();
      if (window.innerWidth <= 960) openMobileDrawer();
      else window.scrollTo({ top: 0, behavior: "smooth" });
    });
  });
}

function renderResume() {
  const p = state.profile;
  document.querySelectorAll("[data-res-field]").forEach((el) => { el.value = p[el.dataset.resField] || ""; });
  const skillsList = (p.skills || "").split(",").map((s) => s.trim()).filter(Boolean);
  const contacts = [p.email, p.portfolio_url || p.github_url, p.linkedin_url, p.location_pref].filter(Boolean);
  const rawHeadline = (p.headline || "").trim();
  const headline = rawHeadline ? (rawHeadline.endsWith(".") ? rawHeadline : `${rawHeadline}.`) : "";

  document.getElementById("resumePreview").innerHTML = `
    <h1>${esc(p.full_name || p.first_name || "Your Name")}</h1>
    <div style="color:#444; font-size:12.5px; margin-top:4px;">${esc(contacts.join("  ·  "))}</div>
    <h2>Summary</h2>
    <p style="margin:6px 0;">${esc(headline)} Targeting <strong>${esc(p.role_target || "Software Engineer Intern")}</strong> roles.</p>
    <h2>Skills</h2>
    <p style="margin:6px 0;">${esc(skillsList.join(" · "))}</p>
    <h2>Highlights &amp; Proof of Work</h2>
    <p style="margin:6px 0;">${esc(p.proof || "")}</p>
    <h2>Education</h2>
    <p style="margin:6px 0;">${esc(p.education || "")}</p>
  `;
}

async function loadAppsScript() {
  const url = `/api/export/apps-script?daily_limit=${state.dailyLimit}&f1_days=${state.followup1Days}&f2_days=${state.followup2Days}`;
  try {
    const res = await fetch(url);
    document.getElementById("appsScriptCode").textContent = await res.text();
    state.appsScriptLoaded = true;
  } catch { document.getElementById("appsScriptCode").textContent = "Could not load script."; }
}

async function exportCsv() {
  try {
    const res = await fetch("/api/export/csv", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ leads: activeLeadsList(), profile: state.profile }),
    });
    if (!res.ok) throw new Error("Export failed");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = "reachfounders-outreach.csv";
    document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    toast("Downloaded reachfounders-outreach.csv");
  } catch (e) { toast(e.message); }
}

function switchView(view) {
  state.activeView = view;
  document.querySelectorAll(".nav-tab").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  document.querySelectorAll(".view-section").forEach((s) => s.classList.toggle("hidden", s.id !== `view-${view}`));
  if (view === "pipeline") renderPipeline();
  if (view === "resume") renderResume();
  if (view === "automation" && !state.appsScriptLoaded) loadAppsScript();
}

function renderAll() {
  renderAuthArea();
  renderHeader();
  renderFilters();
  renderMatchList();
  renderComposer();
  if (state.activeView === "pipeline") renderPipeline();
  if (state.activeView === "resume") renderResume();
}

function updateFreshnessBanner(freshness) {
  const el = document.getElementById("feedFreshnessText");
  if (!el || !freshness) return;
  const ageS = freshness.age_seconds;
  let syncTxt = "Live feeds ready";
  if (typeof ageS === "number") {
    syncTxt = ageS < 60 ? "Synced just now" : `Synced ${Math.round(ageS / 60)}m ago`;
  }
  const f7 = typeof freshness.fresh_7d === "number" && freshness.fresh_7d > 0 ? ` · ${freshness.fresh_7d} posted ≤7d` : "";
  el.textContent = `reachfounders.cloud.run · ${syncTxt}${f7}`;
}

async function runLiveDiscovery(extraNote = "", chosenSources = null, forceRefresh = false) {
  if (state.isDiscovering) return;
  state.isDiscovering = true;
  const t0 = performance.now();
  const noteText = typeof extraNote === "string" ? extraNote : "";
  const isSingle = Array.isArray(chosenSources) && chosenSources.length === 1;
  const sources = Array.isArray(chosenSources) && chosenSources.length ? chosenSources : null;
  if (!isSingle) state.activeSourceFilter = "all";
  const sourceLabels = {
    yc: "YC Hiring (1,468)",
    hn: "Ask HN: Who is Hiring?",
    himalayas: "Himalayas (125K+)",
    remoteok: "RemoteOK",
    jobicy: "Jobicy",
    remotive: "Remotive",
    arbeitnow: "Arbeitnow",
  };
  const scanDesc = isSingle
    ? `Scanning ${esc(sourceLabels[sources[0]] || sources[0])} for fresh startups`
    : "Scanning YC Hiring (1,468), Himalayas (125K+), HN, RemoteOK, Jobicy &amp; Remotive";
  openModal("liveModal");
  const body = document.getElementById("liveModalBody");
  const stepHtml = (s1, s2, s3) => `
    <div style="display:flex;flex-direction:column;gap:10px;padding:4px 0;">
      <div class="step-item ${s1}">${s1 === "done" ? "✓" : "○"} Reading your skills &amp; remote preferences</div>
      <div class="step-item ${s2}">${s2 === "done" ? "✓" : s2 === "active" ? "●" : "○"} ${scanDesc}</div>
      <div class="step-item ${s3}">${s3 === "done" ? "✓" : s3 === "active" ? "●" : "○"} Ranking freshest matches &amp; verifying email MX records</div>
    </div>
  `;
  body.innerHTML = stepHtml("done", "active", "");
  try {
    const reqBody = { profile: state.profile, limit: 16, offset: 0, force_refresh: Boolean(forceRefresh) };
    if (sources) reqBody.sources = sources;
    const res = await api("/api/search-startups", {
      method: "POST",
      body: JSON.stringify(reqBody),
    });
    body.innerHTML = stepHtml("done", "done", "done");
    if (!isSingle) state.nextOffset = res.next_offset || 16;
    if (res.totals && Object.keys(res.totals).length) state.totals = { ...state.totals, ...res.totals };
    if (res.freshness) updateFreshnessBanner(res.freshness);

    if (state.user) {
      await saveLeadsBatch(res.leads);
    } else {
      state.sampleLeads = [...res.leads, ...state.sampleLeads.filter((s) => !res.leads.some((n) => n.id === s.id))];
      saveGuestState(true);
    }
    if (res.leads.length) state.selectedId = res.leads[0].id;
    renderAll();

    const elapsed = ((performance.now() - t0) / 1000).toFixed(1);
    const withEmail = res.leads.filter((l) => (l.founder_email || "").includes("@")).length;
    const fresh7 = res.leads.filter(isFresh7d).length;
    const summaryParts = [];
    if (res.stats.yc) summaryParts.push(`${res.stats.yc} YC startups`);
    if (res.stats.hn) summaryParts.push(`${res.stats.hn} HN`);
    if (res.stats.himalayas) summaryParts.push(`${res.stats.himalayas} Himalayas`);
    if (res.stats.remoteok) summaryParts.push(`${res.stats.remoteok} RemoteOK`);
    if (res.stats.jobicy) summaryParts.push(`${res.stats.jobicy} Jobicy`);
    if (res.stats.remotive) summaryParts.push(`${res.stats.remotive} Remotive`);
    if (res.stats.arbeitnow) summaryParts.push(`${res.stats.arbeitnow} Arbeitnow`);
    const ycTotal = state.totals.yc ? state.totals.yc.toLocaleString() : "1,468";
    const himTotal = state.totals.himalayas ? `${Math.round(state.totals.himalayas / 1000)}K+` : "125K+";
    const subEl = document.getElementById("footerCountSub");
    if (subEl) subEl.textContent = `${ycTotal} YC startups + ${himTotal} remote jobs available — tap Load more for the next batch.`;

    body.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:12px;">
        <div style="font-size:15px;font-weight:700;color:var(--green-ink);">✓ Loaded ${res.leads.length} matches in ${elapsed}s (${withEmail} with public emails · ${fresh7} posted ≤7d)</div>
        <div style="color:var(--ink-muted);font-size:13px;">${esc(summaryParts.join(" · ") || "Fresh openings ranked by fit.")}</div>
        <div style="color:var(--ink-faint);font-size:12px;">Pool: ${ycTotal} hiring YC startups · ${himTotal} live remote jobs. Tap "Load more startups →" anytime for the next page.</div>
        ${noteText ? `<div style="padding:10px 12px;border-radius:10px;background:var(--amber-bg);border:1px solid var(--amber-border);color:var(--amber-ink);font-size:12.5px;line-height:1.45;">${esc(noteText)}</div>` : ""}
        <button class="btn btn-primary" type="button" id="btnCloseLiveResults">View matches</button>
      </div>
    `;
    document.getElementById("btnCloseLiveResults")?.addEventListener("click", () => closeModal("liveModal"));
    toast(`Loaded ${res.leads.length} fresh matches in ${elapsed}s!`);
  } catch (e) {
    body.innerHTML = `<div style="color:var(--red-ink);">Error: ${esc(e.message)}</div>`;
  } finally {
    state.isDiscovering = false;
  }
}

async function loadMoreStartups() {
  if (state.isLoadingMore) return;
  const btn = document.getElementById("btnLoadMore");
  if (!btn) return;
  state.isLoadingMore = true;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Loading more…";
  try {
    const src = state.activeSourceFilter !== "all" ? [state.activeSourceFilter] : ["yc", "himalayas", "remoteok"];
    const res = await api("/api/search-startups", {
      method: "POST",
      body: JSON.stringify({ profile: state.profile, sources: src, limit: 12, offset: state.nextOffset }),
    });
    state.nextOffset = res.next_offset || (state.nextOffset + 12);
    const existingIds = new Set(activeLeadsList().map((l) => l.id));
    const existingNames = new Set(activeLeadsList().map((l) => (l.company || "").toLowerCase()));
    const fresh = (res.leads || []).filter((l) => !existingIds.has(l.id) && !existingNames.has((l.company || "").toLowerCase()));
    if (state.user) {
      await saveLeadsBatch(fresh);
    } else {
      state.sampleLeads = [...state.sampleLeads, ...fresh];
    }
    renderAll();
    toast(fresh.length ? `Added ${fresh.length} more startups!` : "No new unique matches on this page — click again for next page.");
  } catch (err) {
    toast(err.message);
  } finally {
    state.isLoadingMore = false;
    btn.disabled = false;
    btn.textContent = orig;
  }
}

async function handleResumeUpload(file) {
  if (!file) return;
  const lowName = (file.name || "").toLowerCase();
  if (![".pdf", ".txt", ".md"].some((ext) => lowName.endsWith(ext))) {
    return toast("Only .pdf, .txt, or .md resumes are supported.");
  }
  if (file.size > 5 * 1024 * 1024) {
    return toast("Resume file is too large (max 5 MB).");
  }
  const fd = new FormData();
  fd.append("file", file);
  toast("Reading resume…");
  try {
    const res = await api("/api/parse-resume", { method: "POST", body: fd });
    const p = res.parsed;
    const merged = {
      ...state.profile,
      first_name: p.first_name || state.profile.first_name,
      full_name: p.full_name || state.profile.full_name,
      email: p.email || state.profile.email,
      linkedin_url: p.linkedin_url || state.profile.linkedin_url,
      github_url: p.github_url || state.profile.github_url,
      portfolio_url: p.portfolio_url || state.profile.portfolio_url,
      skills: p.skills || state.profile.skills,
      sources: sourcesString([...sourcesString(state.profile.sources).split(","), `Resume (${p.filename})`]),
    };
    state.profile = merged;
    if (state.user) await saveProfileDoc(merged);
    renderAll();
    toast(`Extracted ${p.extracted_skills.length} skills from ${p.filename}!`);
  } catch (err) { toast(err.message); }
}

function attachUserListeners(user) {
  unsubLeads?.();
  unsubChat?.();
  unsubLeads = onSnapshot(
    query(collection(db, "leads"), where("ownerId", "==", user.uid)),
    (snap) => {
      const items = [];
      snap.forEach((d) => items.push({ id: d.id, ...d.data() }));
      items.sort((a, b) => (b.claimed - a.claimed) || ((b.match_score || 0) - (a.match_score || 0)));
      state.leads = items;
      if (items.length && !items.some((i) => i.id === state.selectedId)) state.selectedId = items[0].id;
      renderAll();
    },
    (err) => handleFirestoreError(err, OperationType.LIST, "leads")
  );
  unsubChat = onSnapshot(
    query(collection(db, "chat_messages"), where("ownerId", "==", user.uid)),
    (snap) => {
      const map = {};
      const all = [];
      snap.forEach((d) => all.push(d.data()));
      all.sort((a, b) => String(a.createdAt || "").localeCompare(String(b.createdAt || "")));
      for (const m of all) {
        if (!map[m.leadId]) map[m.leadId] = [];
        map[m.leadId].push(m);
      }
      state.chatByLead = map;
      renderComposer();
    },
    (err) => handleFirestoreError(err, OperationType.LIST, "chat_messages")
  );
}

// Event wiring
document.querySelectorAll(".nav-tab").forEach((btn) => btn.addEventListener("click", () => switchView(btn.dataset.view)));
document.querySelectorAll(".chip[data-filter]").forEach((btn) => {
  btn.addEventListener("click", () => { state.activeFilter = btn.dataset.filter; renderFilters(); renderMatchList(); });
});
let _searchTimer;
document.getElementById("searchInput").addEventListener("input", (e) => {
  const val = e.target.value;
  clearTimeout(_searchTimer);
  _searchTimer = setTimeout(() => { state.searchQuery = val; renderMatchList(); }, 120);
});
document.getElementById("btnCloseMobileDrawer").addEventListener("click", closeMobileDrawer);

document.getElementById("matchList").addEventListener("click", async (e) => {
  const copyEmailBtn = e.target.closest("[data-copy-email]");
  if (copyEmailBtn) {
    const mail = copyEmailBtn.dataset.copyEmail || "";
    try { await navigator.clipboard.writeText(mail); toast(`Copied ${mail}`); }
    catch { toast(mail); }
    return;
  }
  if (e.target.closest("[data-stop='1']")) return;
  const claimBtn = e.target.closest("[data-claim]");
  if (claimBtn) {
    const id = claimBtn.dataset.claim;
    const lead = activeLeadsList().find((l) => l.id === id);
    if (!lead) return;
    lead.claimed = !lead.claimed;
    if (state.user) {
      try { await saveLeadDoc(lead); } catch { /* handled */ }
    } else {
      saveGuestState(true);
      renderFilters();
      renderMatchList();
    }
    toast(lead.claimed ? `Claimed ${lead.company}` : `Unclaimed ${lead.company}`);
    return;
  }
  const detBtn = e.target.closest("[data-details]");
  if (detBtn) {
    const id = detBtn.dataset.details;
    if (state.expandedIds.has(id)) state.expandedIds.delete(id); else state.expandedIds.add(id);
    renderMatchList();
    return;
  }
  const delBtn = e.target.closest("[data-delete]");
  if (delBtn) {
    const id = delBtn.dataset.delete;
    const isCloudDoc = state.user && state.leads.some((l) => l.id === id && id.startsWith(`${state.user.uid}_`));
    if (isCloudDoc) {
      try { await deleteDoc(doc(db, "leads", id)); toast("Removed startup"); }
      catch (err) { handleFirestoreError(err, OperationType.DELETE, `leads/${id}`); }
    } else {
      state.sampleLeads = state.sampleLeads.filter((l) => l.id !== id);
      saveGuestState(true);
      renderAll();
      toast("Removed startup");
    }
    return;
  }
  const mobBtn = e.target.closest("[data-mobile-open]");
  if (mobBtn) {
    state.selectedId = mobBtn.dataset.mobileOpen;
    renderMatchList();
    openMobileDrawer();
    return;
  }
  const row = e.target.closest(".match-row");
  if (row) {
    selectLeadRow(row.dataset.id);
  }
});

function selectLeadRow(id) {
  if (!id || state.selectedId === id) return;
  state.selectedId = id;
  document.querySelectorAll("#matchList .match-row.selected").forEach((el) => el.classList.remove("selected"));
  const target = document.querySelector(`#matchList .match-row[data-id="${CSS.escape(id)}"]`);
  if (target) target.classList.add("selected");
  renderComposer();
}

document.getElementById("btnDiscoverLive")?.addEventListener("click", () => runLiveDiscovery("", null, true));
document.getElementById("btnLoadMore")?.addEventListener("click", loadMoreStartups);
document.querySelectorAll(".src-chip[data-source-filter]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const src = btn.dataset.sourceFilter || "all";
    state.activeSourceFilter = src;
    const vis = filteredLeads();
    if (vis.length && !vis.some((l) => l.id === state.selectedId)) {
      state.selectedId = vis[0].id;
    }
    renderFilters();
    renderMatchList();
    renderComposer();
    if (src !== "all" && vis.length === 0) {
      runLiveDiscovery("", [src]);
    }
  });
});
document.getElementById("btnOpenScrape").addEventListener("click", () => openModal("scrapeModal"));
document.getElementById("btnOpenAdd").addEventListener("click", () => openModal("addModal"));
document.getElementById("btnExportCsv").addEventListener("click", exportCsv);
document.getElementById("btnFooterExport").addEventListener("click", exportCsv);
document.getElementById("btnAutoExportCsv").addEventListener("click", exportCsv);

document.getElementById("btnOpenProfile").addEventListener("click", () => {
  const form = document.getElementById("profileForm");
  ["first_name", "full_name", "role_target", "experience_level", "skills", "location_pref", "visa_status", "headline", "proof", "portfolio_url", "linkedin_url"].forEach((k) => {
    if (form.elements[k]) form.elements[k].value = state.profile[k] || "";
  });
  renderPulledRepos();
  openModal("profileModal");
});

function renderPulledRepos() {
  const box = document.getElementById("pulledReposBox");
  if (!box) return;
  if (!state.pulledRepos.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = state.pulledRepos.slice(0, 3).map((r) => `
    <div class="repo-card">
      <div style="display:flex;justify-content:space-between;gap:8px;">
        <strong>${esc(r.name)}</strong>
        <span style="color:var(--ink-muted);">${esc(r.language || "Code")}${r.stars ? ` · ★ ${r.stars}` : ""}</span>
      </div>
      ${r.description ? `<div style="color:var(--ink-muted);">${esc(r.description)}</div>` : ""}
    </div>
  `).join("");
}

document.getElementById("btnResearchGh").addEventListener("click", async () => {
  const handle = document.getElementById("ghHandleInput").value.trim();
  if (!handle) return toast("Enter a GitHub username or link.");
  toast("Pulling GitHub profile…");
  try {
    const res = await api("/api/research-github", { method: "POST", body: JSON.stringify({ github: handle }) });
    const g = res.profile;
    const form = document.getElementById("profileForm");
    if (g.first_name) form.elements.first_name.value = g.first_name;
    if (g.full_name) form.elements.full_name.value = g.full_name;
    if (g.headline) form.elements.headline.value = g.headline;
    if (g.skills) form.elements.skills.value = g.skills;
    if (g.proof) form.elements.proof.value = g.proof;
    if (g.portfolio_url) form.elements.portfolio_url.value = g.portfolio_url;
    state.pulledRepos = g.projects || [];
    state.profile.sources = sourcesString([...sourcesString(state.profile.sources).split(","), g.source_label]);
    renderPulledRepos();
    toast(`Pulled ${g.public_repos} repos from @${g.username}! Review & hit Save.`);
  } catch (err) { toast(err.message); }
});

document.getElementById("quickstartForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  const handle = document.getElementById("quickstartInput").value.trim();
  let extraNote = "";
  if (handle) {
    toast("Reading your profile…");
    try {
      const res = await api("/api/research-profile", { method: "POST", body: JSON.stringify({ input: handle }) });
      const g = res.profile;
      state.profile = {
        ...state.profile,
        first_name: g.first_name || state.profile.first_name,
        full_name: g.full_name || state.profile.full_name,
        email: g.email || state.profile.email,
        headline: g.headline || state.profile.headline,
        skills: g.skills || state.profile.skills,
        proof: g.proof || state.profile.proof,
        linkedin_url: g.linkedin_url || state.profile.linkedin_url,
        portfolio_url: g.portfolio_url || state.profile.portfolio_url,
        github_url: g.github_url || state.profile.github_url,
        sources: sourcesString([...sourcesString(state.profile.sources).split(","), g.source_label]),
      };
      if (Array.isArray(g.projects) && g.projects.length) state.pulledRepos = g.projects;
      if (state.user) await saveProfileDoc(state.profile); else saveGuestState(true);
      extraNote = g.note || "";
      renderHeader();
      toast(g.kind === "linkedin" ? `LinkedIn saved for ${g.first_name}! Finding matches…` : (extraNote || "Profile updated!"));
    } catch (err) {
      toast(err.message);
      return;
    }
  }
  await runLiveDiscovery(extraNote);
});

document.getElementById("heroResumeInput")?.addEventListener("change", (e) => {
  handleResumeUpload(e.target.files?.[0]);
  e.target.value = "";
});

document.getElementById("btnApplyAiKey")?.addEventListener("click", () => {
  const provider = document.getElementById("aiProviderSelect").value;
  const key = document.getElementById("aiKeyInput").value.trim();
  const badge = document.getElementById("aiModeBadge");
  if (provider === "none") {
    state.llmSettings = { llm_provider: "none", llm_api_key: "" };
    badge.className = "pill pill-gray";
    badge.textContent = "Offline engine";
    toast("Using built-in anti-slop engine");
    renderComposer();
    return;
  }
  if (!key) return toast("Paste your free API key first.");
  state.llmSettings = { llm_provider: provider, llm_api_key: key };
  badge.className = "pill pill-blue";
  badge.textContent = `${provider === "gemini" ? "Gemini" : "Groq"} active`;
  toast(`${provider === "gemini" ? "Gemini" : "Groq"} AI writer activated for this tab!`);
  renderComposer();
});

document.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", () => closeModal(btn.dataset.close)));

document.getElementById("btnClaimAll").addEventListener("click", async () => {
  const list = activeLeadsList();
  const next = !(list.length > 0 && list.every((l) => l.claimed));
  for (const l of list) l.claimed = next;
  if (state.user) {
    try { await saveLeadsBatch(list); } catch { /* handled */ }
  } else {
    saveGuestState(true);
    renderFilters();
    renderMatchList();
  }
  toast(next ? `Claimed all ${list.length}` : "Unclaimed all");
});

document.getElementById("profileForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const nextProfile = { ...state.profile };
  for (const [k, v] of fd.entries()) {
    if (k !== "regenerate_drafts") nextProfile[k] = String(v).trim();
  }
  state.profile = nextProfile;
  const targetList = state.user ? state.leads : state.sampleLeads;
  if (state.user) {
    try { await saveProfileDoc(nextProfile); } catch { /* handled */ }
  } else {
    saveGuestState(true);
  }
  if (fd.get("regenerate_drafts") === "on" && targetList.length) {
    await Promise.all(targetList.slice(0, 20).map(async (l) => {
      for (const step of ["initial", "f1", "f2"]) {
        if (!l.drafts?.[step]?.is_custom) {
          const res = await api("/api/draft", { method: "POST", body: JSON.stringify({ lead: l, profile: nextProfile, step, tone: "short" }) }).catch(() => null);
          if (res?.draft) l.drafts = { ...(l.drafts || {}), [step]: res.draft };
        }
      }
    }));
    if (state.user) await saveLeadsBatch(targetList.slice(0, 20)); else saveGuestState(true);
  }
  closeModal("profileModal");
  renderAll();
  toast(state.user ? "Profile saved & synced!" : "Profile saved locally!");
});

document.getElementById("resumeFileInput").addEventListener("change", (e) => { handleResumeUpload(e.target.files?.[0]); e.target.value = ""; });
document.getElementById("resumeTabFileInput").addEventListener("change", (e) => { handleResumeUpload(e.target.files?.[0]); e.target.value = ""; });

document.getElementById("scrapeForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  toast("Fetching public startup page…");
  try {
    const res = await api("/api/scrape-url", { method: "POST", body: JSON.stringify({ url: fd.get("url"), role: fd.get("role"), profile: state.profile }) });
    if (state.user) await saveLeadDoc(res.lead); else { state.sampleLeads.unshift(res.lead); saveGuestState(true); }
    state.selectedId = res.lead.id;
    closeModal("scrapeModal");
    e.target.reset();
    renderAll();
    toast(`Found ${res.scraped.emails.length} email(s) at ${res.scraped.domain}`);
  } catch (err) { toast(err.message); }
});

document.getElementById("addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const company = String(fd.get("company") || "").trim();
  const role = String(fd.get("role") || "Software Engineer").trim();
  const email = String(fd.get("founder_email") || "").trim();
  const domain = String(fd.get("domain") || "").trim().replace(/^https?:\/\//i, "").replace(/\/.*$/, "");
  const lead = {
    id: `manual_${Date.now()}`, company, domain,
    summary: String(fd.get("summary") || "").trim(),
    founder: String(fd.get("founder") || "").trim(), founder_role: "Founder",
    founder_email: email, email_verified_mx: "", role,
    location: String(fd.get("location") || "Remote").trim(),
    source: "Added by you", source_url: "", match_score: 85, badge: "Added by you",
    reason: String(fd.get("reason") || `Targeted ${role} outreach to ${company}.`).trim(),
    details: String(fd.get("reason") || fd.get("summary") || "").trim(),
    what_they_build: String(fd.get("summary") || "").trim(),
    hook_hint: `the ${role} opportunity at ${company}`, status: "draft", claimed: true, drafts: {},
  };
  try {
    const [mx, d0, d1, d2] = await Promise.all([
      (email || domain) ? api("/api/check-mx", { method: "POST", body: JSON.stringify({ target: email || domain }) }).catch(() => null) : Promise.resolve(null),
      api("/api/draft", { method: "POST", body: JSON.stringify({ lead, profile: state.profile, step: "initial", tone: "short" }) }),
      api("/api/draft", { method: "POST", body: JSON.stringify({ lead, profile: state.profile, step: "f1", tone: "short" }) }),
      api("/api/draft", { method: "POST", body: JSON.stringify({ lead, profile: state.profile, step: "f2", tone: "short" }) }),
    ]);
    if (mx) lead.email_verified_mx = `${mx.valid ? "valid" : "invalid"} (${mx.provider})`;
    lead.drafts = { initial: d0.draft, f1: d1.draft, f2: d2.draft };
    if (state.user) await saveLeadDoc(lead); else { state.sampleLeads.unshift(lead); saveGuestState(true); }
    state.selectedId = lead.id;
    closeModal("addModal");
    e.target.reset();
    renderAll();
    toast(`Added ${company} & drafted email!`);
  } catch (err) { toast(err.message || "Could not add startup."); }
});

document.getElementById("btnPrintResume").addEventListener("click", () => window.print());
document.querySelectorAll("[data-res-field]").forEach((el) => {
  el.addEventListener("input", () => {
    state.profile[el.dataset.resField] = el.value;
    if (!state.user) saveGuestState();
    renderResume();
  });
});
document.getElementById("btnSaveResumeProfile").addEventListener("click", async () => {
  if (state.user) {
    try { await saveProfileDoc(state.profile); toast("Resume profile synced!"); }
    catch (e) { toast(e.message || "Could not save resume."); }
  } else {
    saveGuestState(true);
    toast("Resume profile saved locally!");
  }
  renderHeader();
});

document.getElementById("btnCopyAppsScript").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText(document.getElementById("appsScriptCode").textContent); toast("Google Apps Script copied!"); }
  catch { toast("Select and copy manually"); }
});
document.getElementById("btnRefreshScript").addEventListener("click", () => {
  state.dailyLimit = Number(document.getElementById("cfgDailyLimit").value || 10);
  state.followup1Days = Number(document.getElementById("cfgF1Days").value || 4);
  state.followup2Days = Number(document.getElementById("cfgF2Days").value || 8);
  loadAppsScript();
  renderAll();
  toast("Updated follow-up schedule");
});

// Keyboard shortcuts for blazing-fast triage
document.addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const tag = (document.activeElement?.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select" || document.activeElement?.isContentEditable) return;
  if (document.querySelector(".modal-backdrop.open")) {
    if (e.key === "Escape") document.querySelectorAll(".modal-backdrop.open").forEach((m) => m.classList.remove("open"));
    return;
  }
  if (state.activeView !== "matches") return;
  const rows = filteredLeads();
  if (e.key === "/") {
    e.preventDefault();
    document.getElementById("searchInput")?.focus();
  } else if ((e.key === "ArrowDown" || e.key === "j") && rows.length) {
    e.preventDefault();
    const idx = rows.findIndex((r) => r.id === selectedLead()?.id);
    const next = rows[(idx + 1) % rows.length];
    selectLeadRow(next.id);
    document.querySelector(`.match-row[data-id="${CSS.escape(next.id)}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  } else if ((e.key === "ArrowUp" || e.key === "k") && rows.length) {
    e.preventDefault();
    const idx = rows.findIndex((r) => r.id === selectedLead()?.id);
    const prev = rows[(idx - 1 + rows.length) % rows.length];
    selectLeadRow(prev.id);
    document.querySelector(`.match-row[data-id="${CSS.escape(prev.id)}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  } else if (e.key === "c") {
    document.querySelector('#composerMount [data-el="copy"]')?.click();
  } else if (e.key === "g") {
    const href = document.querySelector('#composerMount [data-el="gmail"]')?.href;
    if (href) window.open(href, "_blank", "noopener,noreferrer");
  }
});

function initSupport(supportCfg) {
  const bmcUrl = safeHttpUrl(supportCfg?.bmc_url || "");
  if (!bmcUrl) return;
  const creator = String(supportCfg?.creator_name || "Creator").trim() || "Creator";
  const avatarEl = document.getElementById("bmcAvatar");
  const nameEl = document.getElementById("bmcCreatorName");
  const handleEl = document.getElementById("bmcHandleText");
  if (avatarEl) avatarEl.textContent = creator.slice(0, 1).toUpperCase();
  if (nameEl) nameEl.textContent = `Built by ${creator}`;
  if (handleEl) handleEl.textContent = bmcUrl.replace(/^https?:\/\//i, "").replace(/\/$/, "");
  const openBmc = () => openModal("bmcModal");
  ["bmcTopBtn", "bmcFooterBtn"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("hidden");
    el.addEventListener("click", openBmc);
  });
  document.querySelectorAll("[data-bmc-link]").forEach((a) => {
    a.setAttribute("href", bmcUrl);
  });
  document.getElementById("bmcCopyShare")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(window.location.origin);
      toast("Link copied — share ReachFounders!");
    } catch { toast(window.location.origin); }
  });
  document.getElementById("footerShareBtn")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(window.location.origin);
      toast("Link copied — share ReachFounders!");
    } catch { toast(window.location.origin); }
  });
}

// Delegated logo image fallback (avoids inline onerror attributes for strict CSP)
document.addEventListener("error", (e) => {
  const img = e.target;
  if (img && img.tagName === "IMG" && img.dataset && img.dataset.fallbackLetter) {
    const parent = img.parentElement;
    const letter = img.dataset.fallbackLetter;
    img.remove();
    if (parent && !parent.textContent.trim()) parent.textContent = letter;
  }
}, true);

document.querySelectorAll("[data-jump-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    switchView(btn.dataset.jumpView);
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
});

// Boot fast: hydrate local guest state or samples immediately, silently warm YC cache, then attach Firebase Auth
(async function init() {
  try {
    const [cfg, samples] = await Promise.all([api("/api/config"), api("/api/samples")]);
    initSupport(cfg?.support);
    const guest = loadGuestState();
    state.profile = (guest.profile && Object.keys(guest.profile).length) ? { ...samples.profile, ...guest.profile } : samples.profile;
    state.sampleLeads = (Array.isArray(guest.leads) && guest.leads.length) ? guest.leads : samples.leads;
    state.chatByLead = (guest.chat && typeof guest.chat === "object") ? guest.chat : {};
    state.selectedId = state.sampleLeads[0]?.id || null;
    renderAll();

    // Silently warm YC Hiring cache so first live scan feels instant
    fetch("/api/warm").catch(() => {});

    app = initializeApp(cfg);
    auth = getAuth(app);
    db = getFirestore(app, cfg.firestoreDatabaseId);
    state.firebaseReady = true;

    onAuthStateChanged(auth, async (user) => {
      state.user = user;
      if (!user) {
        unsubLeads?.(); unsubChat?.(); unsubLeads = null; unsubChat = null;
        state.leads = [];
        const g = loadGuestState();
        state.chatByLead = (g.chat && typeof g.chat === "object") ? g.chat : {};
        renderAll();
        return;
      }
      try {
        const pSnap = await getDoc(doc(db, "profiles", user.uid));
        if (pSnap.exists()) {
          state.profile = { ...samples.profile, ...pSnap.data() };
        } else {
          const display = user.displayName || user.email?.split("@")[0] || "Builder";
          state.profile = { ...samples.profile, first_name: display.split(/\s+/)[0], full_name: display, email: user.email || "", sources: "Google Account" };
        }
      } catch (err) { handleFirestoreError(err, OperationType.GET, `profiles/${user.uid}`); }
      attachUserListeners(user);
      renderAll();
    });
  } catch (err) {
    document.getElementById("heroTitle").textContent = "Could not load app";
    document.getElementById("heroSub").textContent = err.message;
  }
})();
