/**
 * ReachFounders — Standalone 100% Free Gmail Auto-Sender, Follow-Up & Reply Detector
 * Paste into Google Sheets -> Extensions -> Apps Script -> Save -> Add Hourly Trigger
 */
const CONFIG = {
  SHEET_NAME: '',
  MAX_NEW_PER_DAY: 10,
  FOLLOWUP_1_DAYS: 4,
  FOLLOWUP_2_DAYS: 8,
  NOTIFY_ON_REPLY: true,
};

const SAFE_EMAIL_RE = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,12}$/;

function sendApprovedAndFollowUps() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = CONFIG.SHEET_NAME ? ss.getSheetByName(CONFIG.SHEET_NAME) : ss.getSheets()[0];
  const data = sheet.getDataRange().getValues();
  if (data.length < 2) return;

  const headers = data[0].map(h => String(h).trim());
  const col = name => headers.indexOf(name);
  const requiredCols = ['Company', 'FounderEmail', 'Approved', 'Status', 'Subject', 'Body', 'Followup1Body', 'Followup2Body', 'SentAt', 'Followup1SentAt', 'Followup2SentAt', 'RepliedAt', 'ThreadId'];
  if (requiredCols.some(c => col(c) === -1)) {
    throw new Error('Missing required CSV columns. Re-export from ReachFounders.');
  }

  const myEmail = Session.getActiveUser().getEmail().toLowerCase();
  const now = new Date();
  let sentToday = 0;

  for (let i = 1; i < data.length; i++) {
    const row = data[i];
    const rowNum = i + 1;
    const company = String(row[col('Company')] || '').replace(/[\r\n]+/g, ' ').trim();
    const to = String(row[col('FounderEmail')] || '').trim();
    const approved = String(row[col('Approved')] || '').trim().toUpperCase();
    const status = String(row[col('Status')] || '').trim().toLowerCase();
    const threadId = String(row[col('ThreadId')] || '').trim();

    if (!SAFE_EMAIL_RE.test(to)) continue;

    // 1. Reply check (stops follow-ups automatically)
    if (threadId && status !== 'replied' && status !== 'skipped') {
      try {
        const thread = GmailApp.getThreadById(threadId);
        if (thread) {
          const hasReply = thread.getMessages().some(m => !m.getFrom().toLowerCase().includes(myEmail));
          if (hasReply) {
            sheet.getRange(rowNum, col('Status') + 1).setValue('replied');
            sheet.getRange(rowNum, col('RepliedAt') + 1).setValue(now.toISOString());
            if (CONFIG.NOTIFY_ON_REPLY) {
              GmailApp.sendEmail(
                myEmail,
                'Founder replied: ' + company,
                company + ' replied! Open thread: ' + thread.getPermalink()
              );
            }
            continue;
          }
        }
      } catch (e) {
        Logger.log('Reply check error for row ' + rowNum + ': ' + e);
      }
    }

    // 2. Initial send (only when Approved = YES)
    if (approved === 'YES' && (status === 'draft' || status === '') && sentToday < CONFIG.MAX_NEW_PER_DAY) {
      const subject = String(row[col('Subject')] || '').replace(/[\r\n]+/g, ' ').trim();
      const body = String(row[col('Body')] || '').trim();
      if (!subject || !body) continue;

      GmailApp.sendEmail(to, subject, body);
      Utilities.sleep(1500);
      const safeSubj = subject.replace(/["\\\r\n]/g, ' ').slice(0, 80);
      const found = GmailApp.search('to:' + to + ' subject:"' + safeSubj + '"', 0, 1);
      const newThreadId = found.length ? found[0].getId() : '';

      sheet.getRange(rowNum, col('Status') + 1).setValue('sent');
      sheet.getRange(rowNum, col('SentAt') + 1).setValue(now.toISOString());
      sheet.getRange(rowNum, col('ThreadId') + 1).setValue(newThreadId);
      sentToday++;
      continue;
    }

    // 3. Follow-ups in the SAME thread (Day 4 & Day 8)
    const sentAtStr = String(row[col('SentAt')] || '');
    const f1Sent = String(row[col('Followup1SentAt')] || '');
    const f2Sent = String(row[col('Followup2SentAt')] || '');
    if (status === 'sent' && sentAtStr && threadId) {
      const days = (now - new Date(sentAtStr)) / (1000 * 60 * 60 * 24);
      const thread = GmailApp.getThreadById(threadId);
      if (!thread) continue;

      if (!f1Sent && days >= CONFIG.FOLLOWUP_1_DAYS) {
        const f1Body = String(row[col('Followup1Body')] || '').trim();
        if (f1Body) {
          thread.reply(f1Body);
          sheet.getRange(rowNum, col('Followup1SentAt') + 1).setValue(now.toISOString());
        }
      } else if (f1Sent && !f2Sent && days >= CONFIG.FOLLOWUP_2_DAYS) {
        const f2Body = String(row[col('Followup2Body')] || '').trim();
        if (f2Body) {
          thread.reply(f2Body);
          sheet.getRange(rowNum, col('Followup2SentAt') + 1).setValue(now.toISOString());
        }
      }
    }
  }
}
