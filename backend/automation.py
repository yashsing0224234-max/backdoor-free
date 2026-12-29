"""Free Gmail automation: Google Apps Script generator + formula-safe CSV export."""
from __future__ import annotations

import csv
import io
from typing import Any


def generate_apps_script(daily_limit: int = 10, f1_days: int = 4, f2_days: int = 8) -> str:
    return f"""/**
 * ReachFounders — 100% Free Gmail Auto-Sender, Follow-Up & Reply Detector
 * Runs inside YOUR own Google Account (script.google.com) for $0/month.
 *
 * SETUP (3 minutes):
 * 1. Export CSV from ReachFounders (Pipeline -> Export CSV for Sheet)
 * 2. Open Google Sheets (sheets.google.com) -> File -> Import -> Upload that CSV
 * 3. Click Extensions -> Apps Script -> Paste this entire file -> Save
 * 4. Change column "Approved" to YES only on rows you want to send
 * 5. Run sendApprovedAndFollowUps() once to authorize Gmail access
 * 6. Add a Time-driven Trigger (clock icon -> Every hour or Daily morning)
 */

const CONFIG = {{
  SHEET_NAME: '',          // Leave blank to use the first sheet
  MAX_NEW_PER_DAY: {int(daily_limit)},
  FOLLOWUP_1_DAYS: {int(f1_days)},
  FOLLOWUP_2_DAYS: {int(f2_days)},
  NOTIFY_ON_REPLY: true,   // Emails yourself when a founder replies
}};

const SAFE_EMAIL_RE = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\.[a-zA-Z]{{2,12}}$/;

function sendApprovedAndFollowUps() {{
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = CONFIG.SHEET_NAME ? ss.getSheetByName(CONFIG.SHEET_NAME) : ss.getSheets()[0];
  const data = sheet.getDataRange().getValues();
  if (data.length < 2) return;

  const headers = data[0].map(h => String(h).trim());
  const col = name => headers.indexOf(name);
  const requiredCols = ['Company', 'FounderEmail', 'Approved', 'Status', 'Subject', 'Body', 'Followup1Body', 'Followup2Body', 'SentAt', 'Followup1SentAt', 'Followup2SentAt', 'RepliedAt', 'ThreadId'];
  if (requiredCols.some(c => col(c) === -1)) {{
    throw new Error('Missing required CSV columns. Re-export from ReachFounders.');
  }}

  const myEmail = Session.getActiveUser().getEmail().toLowerCase();
  const now = new Date();
  let sentToday = 0;

  for (let i = 1; i < data.length; i++) {{
    const row = data[i];
    const rowNum = i + 1;
    const company = String(row[col('Company')] || '').replace(/[\\r\\n]+/g, ' ').trim();
    const to = String(row[col('FounderEmail')] || '').trim();
    const approved = String(row[col('Approved')] || '').trim().toUpperCase();
    const status = String(row[col('Status')] || '').trim().toLowerCase();
    const threadId = String(row[col('ThreadId')] || '').trim();

    if (!SAFE_EMAIL_RE.test(to)) continue;

    // 1. Check for replies FIRST (stops follow-ups immediately!)
    if (threadId && status !== 'replied' && status !== 'skipped') {{
      try {{
        const thread = GmailApp.getThreadById(threadId);
        if (thread) {{
          const msgs = thread.getMessages();
          const hasReply = msgs.some(m => !m.getFrom().toLowerCase().includes(myEmail));
          if (hasReply) {{
            sheet.getRange(rowNum, col('Status') + 1).setValue('replied');
            sheet.getRange(rowNum, col('RepliedAt') + 1).setValue(now.toISOString());
            if (CONFIG.NOTIFY_ON_REPLY) {{
              GmailApp.sendEmail(
                myEmail,
                'Founder replied: ' + company,
                company + ' replied to your cold email! Open Gmail to respond: ' + thread.getPermalink()
              );
            }}
            continue;
          }}
        }}
      }} catch (e) {{
        Logger.log('Reply check error for row ' + rowNum + ': ' + e);
      }}
    }}

    // 2. Send initial email (ONLY if Approved == YES)
    if (approved === 'YES' && (status === 'draft' || status === '') && sentToday < CONFIG.MAX_NEW_PER_DAY) {{
      const subject = String(row[col('Subject')] || '').replace(/[\\r\\n]+/g, ' ').trim();
      const body = String(row[col('Body')] || '').trim();
      if (!subject || !body) continue;

      GmailApp.sendEmail(to, subject, body);
      Utilities.sleep(1500);
      const safeSubj = subject.replace(/["\\\\\\r\\n]/g, ' ').slice(0, 80);
      const found = GmailApp.search('to:' + to + ' subject:"' + safeSubj + '"', 0, 1);
      const newThreadId = found.length ? found[0].getId() : '';

      sheet.getRange(rowNum, col('Status') + 1).setValue('sent');
      sheet.getRange(rowNum, col('SentAt') + 1).setValue(now.toISOString());
      sheet.getRange(rowNum, col('ThreadId') + 1).setValue(newThreadId);
      sentToday++;
      continue;
    }}

    // 3. Send Follow-up 1 & 2 (same thread)
    const sentAtStr = String(row[col('SentAt')] || '');
    const f1Sent = String(row[col('Followup1SentAt')] || '');
    const f2Sent = String(row[col('Followup2SentAt')] || '');
    if (status === 'sent' && sentAtStr && threadId) {{
      const daysSinceSent = (now - new Date(sentAtStr)) / (1000 * 60 * 60 * 24);
      const thread = GmailApp.getThreadById(threadId);
      if (!thread) continue;

      if (!f1Sent && daysSinceSent >= CONFIG.FOLLOWUP_1_DAYS) {{
        const f1Body = String(row[col('Followup1Body')] || '').trim();
        if (f1Body) {{
          thread.reply(f1Body);
          sheet.getRange(rowNum, col('Followup1SentAt') + 1).setValue(now.toISOString());
        }}
      }} else if (f1Sent && !f2Sent && daysSinceSent >= CONFIG.FOLLOWUP_2_DAYS) {{
        const f2Body = String(row[col('Followup2Body')] || '').trim();
        if (f2Body) {{
          thread.reply(f2Body);
          sheet.getRange(rowNum, col('Followup2SentAt') + 1).setValue(now.toISOString());
        }}
      }}
    }}
  }}
}}
"""


def _csv_safe(val: Any) -> str:
    """Prevent CSV formula injection (=, +, -, @, tab, CR) in Sheets/Excel."""
    s = str(val if val is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def build_sheet_csv(leads: list[dict[str, Any]], draft_fn: Any) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Approved", "Company", "Founder", "FounderEmail", "Role", "Location",
        "Status", "Subject", "Body", "Followup1Body", "Followup2Body",
        "SentAt", "Followup1SentAt", "Followup2SentAt", "RepliedAt", "ThreadId", "SourceURL"
    ])
    for lead in leads:
        d = lead.get("drafts") or {}
        init = d.get("initial") or draft_fn(lead, "initial")
        f1 = d.get("f1") or draft_fn(lead, "f1")
        f2 = d.get("f2") or draft_fn(lead, "f2")
        writer.writerow([
            "NO",  # Explicit human approval required before auto-send
            _csv_safe(lead.get("company", "")),
            _csv_safe(lead.get("founder", "")),
            _csv_safe(lead.get("founder_email", "")),
            _csv_safe(lead.get("role", "")),
            _csv_safe(lead.get("location", "")),
            _csv_safe(lead.get("status", "draft")),
            _csv_safe(init.get("subject", "")),
            _csv_safe(init.get("body", "")),
            _csv_safe(f1.get("body", "")),
            _csv_safe(f2.get("body", "")),
            _csv_safe(lead.get("sent_at") or ""),
            _csv_safe(lead.get("followup_1_sent_at") or ""),
            _csv_safe(lead.get("followup_2_sent_at") or ""),
            _csv_safe(lead.get("replied_at") or ""),
            "",
            _csv_safe(lead.get("source_url", "")),
        ])
    return buf.getvalue()

