# Changelog

Every version of this extension, newest first. Tags: `git tag -l 'zoho_connector-*'`.

## 19.0.0.3.13 · 2026-12-16
- **The day's limit waits for the new day, not an hour** (owner, 2026-12-16): Zoho Books' day of calls starts at
  midnight in the organization's time zone (verified: 06:00 UTC, midnight in Guatemala). A 429 with Zoho code 45 now
  blocks the app until the next midnight there, plus a minute (`next_reset`), instead of an hour: before, each hour one
  job's call was refused and blocked again, and staff saw a "no call before" that moved every hour. The zone is the
  system parameter `zoho_connector.<app>_day_tz` (default `America/Guatemala`; an unknown zone falls back to it). A
  limit answered in the first hour after midnight (Zoho's day not turned yet) blocks for an hour only.
- What staff read while it lasts: "Zoho Books' daily limit is used up; it will be sent after midnight (Guatemala
  time): … no call before 2026-12-17 00:01 (Guatemala time)" (`limited` / `unavailable` know the new text too).
- The site's Zoho jobs (scheduled actions whose name, model or code says Zoho) are triggered for the moment the block
  ends, so what waits goes right after the reset instead of up to an hour later.
- Zoho not answering (5xx, timeout, no network, a per-minute 429) keeps its short growing wait, as before.
- **Refused data stops being retried by itself**: a reference Zoho refuses (a 4xx about the data: 24016 an amount over
  the balance, 3045 a contact of the wrong type…) is tried again after 1, 2, 4… hours (at most a day, as before); after
  6 refusals in a row (`RETRY_MAX_TRIES`) it is parked (no automatic retry) and its note says "Needs a person: Zoho
  Books refused it 6 times in a row, so it is no longer sent by itself. Fix the cause, then Retry." Retry errors
  counts it from zero again. Zoho not answering is never parked. For every extension that keeps its references here.
- New strings for staff: the daily limit text, the "Needs a person" note. Tests: `tests/test_client.py`
  (`test_limit_blocks_until_midnight_guatemala`, `test_refused_data_backs_off_then_needs_a_person`).

## 19.0.0.3.12 · 2026-12-16
- **Zoho not answering never stops anyone's work** (owner, 2026-12-16: "the Zoho API call never stops the system from
  operating ever again"). Zoho not answering — the day's limit, any other 429, a 5xx, a timeout or no network, the
  OAuth server not answering, the linked site not answering — is now `ZohoUnavailable` (a `ZohoError`;
  `ZohoLimitReached` is one); `unavailable(error)` tells it from Zoho refusing the data, `limited(error)` the calls
  refused for now (the day's limit, a 429), from an exception or an error kept as text (Invoicing's day's limit
  included).
- **References, for every extension at once**: a reference marked as an error (`_mtbg_set(..., state='error')`) with
  such a text is kept **waiting** while calls are refused (the next run sends it; nothing is called while the day's
  limit lasts; no try counted), and its note says "Waiting for Zoho Books: sent by itself once it answers again
  (…)"; Zoho down or not reachable keeps its growing wait (1, 2, 4… hours: no call wasted on every run) with the same
  note. A refusal of the data is an error as before. New: `mtbg.zoho.ref._mtbg_set_failed(record, app, kind, error)`
  and `_mtbg_failed(error)` (the same from an exception), `_mtbg_note_waiting(error)` (a stopped run's waiting
  references say why), `Zoho(...).blocked` / `.blocked_error()`.
- Expenses recorded in Odoo (the shop's purchases, shipping receipts): the same, and while the day's calls are used
  up the run stops at once, the expenses it did not reach noting why (before: every expense of the run was marked
  Error). A deletion to send waits the same way.
- Zoho Books' currencies are kept (`zoho_connector.books_currencies`, read again once a day): no call for them on each
  expense sent, and the kept list when Zoho Books does not answer.
- Vendor contacts made here: any time Zoho Books does not answer stops the run (before: only the day's limit), the
  vendors left waiting.
- A site using a linked site's Zoho login: the day's limit there (Site Link Connector 0.2.10 says it, with until when;
  an older one in its text) blocks this site too, so its runs stop instead of asking the link for each record; the
  link not answering is `ZohoUnavailable`.

## 19.0.0.3.11 · 2026-12-16
- **Vendor bills: only on the button** (owner, 2026-12-16: "we had 2 vendor bills in the last year"). Opening a
  vendor's page calls nothing: its Bills section lists the copies kept in Odoo, and **Load bills from Zoho** reads
  that vendor's bills (one call). 0.3.9's read on opening (at most every 15 minutes) is gone.

## 19.0.0.3.10 · 2026-12-16
- **Zoho Books' day's limit stops the calls.** A 429 for the day's limit (Zoho code 45) now blocks that Zoho app for
  an hour: every later call raises at once, without reaching Zoho, until `zoho_connector.<app>_blocked_until` (UTC,
  a system parameter written on its own cursor, so every worker and a rolled-back sync see it). Then one call checks
  again: at most 24 calls a day while the limit lasts, whatever Zoho's day is. Receipt downloads too. A site using a
  linked site's Zoho login is blocked by that site.
- Vendor contacts that failed to reach Zoho Books are tried again after a growing wait (1, 2, 4… hours, at most a
  day), as the expenses, not on every run; the day's limit stops the run, the vendors left waiting.
- Import & Sync from Zoho Books: an expense Odoo sent itself (its reference, or one of its lines') is skipped before
  it is read: no GET expenses/{id} for it.

## 19.0.0.3.9 · 2026-12-16
- **Vendor bills on demand, no job** (owner, 2026-12-16: "We hardly ever use vendor bills… sync vendor bills on demand
  on each page for vendor"). The hourly "Zoho Books: vendor bills (copies)" job is removed (the migration deletes
  it). A contact with a Zoho Books vendor shows a **Bills** section on its page (administrators): opening the page
  reads that vendor's bills from Zoho Books (one call, at most every 15 minutes; the page's other sections never
  call Zoho), then lists them (bill #, date, due, status, total, balance); **Refresh from Zoho Books** reads them
  now. A Zoho error shows in the section, the last copies still listed. Before, no page showed the copies at all.

## 19.0.0.3.8 · 2026-12-16
- Fix: **vendor bills used up Zoho Books' 10,000 calls a day.** The hourly "Zoho Books: vendor bills (copies)" read
  each vendor's bills with its own call: about 1,800 vendors meant about 1,800 calls an hour, and other Zoho work (a
  staff payment) was refused with 429 "exceeded the maximum call rate limit". Now one list for the whole organization,
  newest change first, stopping at the last run's newest change (`zoho_connector.bills_synced_to`). (Superseded by
  0.3.9: no job at all.) A Zoho error stops the run instead of trying every
  vendor.
- A 429 for the day's limit (Zoho code 45) is no longer retried: waiting seconds doesn't help, and the retries made the
  hourly run run out of time.

## 19.0.0.3.7 · 2026-12-15
- Expenses recorded in Odoo: two hooks on the expense mixin for models whose records are not always expenses to send.
  `_mtbg_zoho_ready()` (default: always): a record that says no is not sent (a draft); one sent before is left as it
  is in Zoho Books, its reference noting why (a deletion still deletes it, as before). `_mtbg_zoho_receipt()` (default:
  the record's receipt): the file attached, so a model with several files can merge them into one. Nothing changes for
  the models using the mixin today.
- A skipped expense shows why on the record (its note), as an error or a waiting one does.

## 19.0.0.3.3 · 2026-11-20
- Fix: a call through the linked site sends the HTTP method as `verb` (Site Link Connector 0.2.7); before, every call
  through the link failed before leaving the site.

## 19.0.0.3.2 · 2026-11-20
- Fix: **Sync from Zoho Books** on Expense Categories and Expense Payment Methods failed from the list's button (the
  button passes the selected records; the method took none).
- **Its own card in Settings › Zoho**, "Zoho Books: expenses recorded in Odoo": Zoho Books **On** and **Writes
  allowed** (the same switches the other Zoho cards share), Sync now, and the two lists. A site without the Tours' Zoho
  cards (the shop site) had no switch for them.

## 19.0.0.3.1 · 2026-11-20
- **Zoho through a linked site** (owner, 2026-11-20: one Self Client for both sites): where Site Link Connector's
  link to another site ticks **Use its Zoho login** (a soft check, no dependency), this site needs no Zoho login of
  its own: every Zoho Books call goes to that site (`zoho_request`, Site Link Connector 0.2.6), which makes it with its
  login and its organization. Here still decide: Zoho Books On and Writes allowed (a write with Writes allowed off is
  never sent); there its Writes allowed applies too. Settings › Zoho says it is connected through that site. Files
  (an expense's receipt download for Import & Sync) and the organization list are not read through a link.

## 19.0.0.3.0 · 2026-11-20
- **Expenses recorded in Odoo go to Zoho Books** (owner, 2026-11-20: the shop's used purchases, "record it as an
  expense in zoho books"; the rule that every Odoo expense is in Zoho Books): any model with Admin Look's expense
  mixin (``mtbg.expense.source``, now a dependency) is a Zoho Books expense once its save is committed: its category's
  account, its payment method's paid through account, its vendor contact as the Zoho vendor (found by name, else
  made), its receipt attached, its currency at Zoho Books' rate (Odoo's when Zoho has none) unless it is Zoho's base,
  described with what it is and who recorded it, its reference ``ODOO-<MODEL>-<id>`` (the marker a retry finds it by:
  never twice). A change updates it, a deletion deletes it. A category or method without an account, or a refusal:
  Error on the record with the reason, tried again every hour (the job "Zoho Books: expenses recorded in Odoo", also
  run right after each save); Writes allowed off: Waiting. The job pushes the waiting vendor contacts first.
- **Sync from Zoho Books** on Expense Categories (Zoho's expense, cost of goods sold and other expense accounts) and
  Expense Payment Methods (its bank, cash, card and clearing accounts, with their currency): new ones come in
  unticked, for a manager to offer in the form; a known one keeps its name here.
- Reference kind ``expense_out`` (Open in Zoho goes to the expense); Import & Sync never brings these back in.

## 19.0.0.2.0 · 2026-11-18
- **Zoho Books expenses and vendors come here** (owner, 2026-11-18: "zoho connector should be global"), from the
  Tours' Zoho extension (0.5.2), under the same model and record names, so any site can use them without the Tours:
  - Import & Sync from Zoho Books: the Expense Categories (`mtbg.zoho.books.account`), a run
    (`mtbg.zoho.books.import`: the first sync, then every hour the changes) and its review list
    (`mtbg.zoho.books.review`), their pages, the two jobs and the block in Settings › Zoho. Extensions still bring the
    destinations (`_mtbg_destinations`, `_mtbg_suggest`, `_mtbg_import_line`, `_mtbg_apply_review`); without any, a
    category is skipped or counted as internal. Who may run it: the Zoho managers (`_mtbg_zoho_manager`:
    administrators, and each extension's own).
  - A vendor contact's Zoho Books vendor (`mtbg_zoho_vendor_id` and its sync fields on the contact),
    `_mtbg_zoho_vendor_ensure` and `_mtbg_zoho_push_vendors`. Which contacts are vendors: an extension's
    `mtbg_is_vendor` tick (a soft check); the jobs that push them: `_mtbg_zoho_vendor_crons` (extensions give theirs).
- **Nothing lost on an update**: a pre-migration (and the install hook) hands over the xml ids, the table constraints
  and the many2many table before this version loads: every table, row, setting, job and its state stays as it is,
  nothing is created twice, deleted or sent. The parameter names stay (`mtbg_tours.zoho_*`).
- Strings moved from the Tours' Zoho extension are English only here for now (its Spanish stays there).

## 19.0.0.1.0 · 2026-11-11
- **The Zoho connection, an extension of its own** (owner, 2026-11-11: the extensions split into their own releases;
  "authorized zoho connector"): taken over from the Tours' Zoho extension (0.4.7), which keeps the tours' Zoho Books
  work. Needs only Odoo: one login and the setup wizard, a switch per app (Books, Expense, Shifts), the client (paced,
  retried, logged), the references (`mtbg.zoho.ref`), the sync log (`mtbg.zoho.log`), the access token
  (`mtbg.zoho.token`), Settings › Zoho with its cards.
- Extensions plug in without the connector knowing them: their Zoho Books step in the wizard (`_mtbg_books_step`,
  `_mtbg_books_choices`, `_mtbg_books_finish`), their cards (`_mtbg_card_defaults`, glue module patterns, a glue's
  `zoho_connector_card`; `mtbg_tours_zoho_card` read too), the retry of their references (`_mtbg_retry`), who may
  retry (`_mtbg_zoho_manager`).
- On a site with the Tours' Zoho extension: its records are taken over under the same names (pre_init hook, xml ids
  moved, nothing created twice or deleted), the tables, rows, login and token stay as they are
  (`mtbg_takes_over`). The parameter names stay (`mtbg_tours.zoho_*`).
