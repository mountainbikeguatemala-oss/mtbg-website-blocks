# Changelog

Every version of this extension, newest first. Tags: `git tag -l 'google_connector-*'`.

## 19.0.1.8.2 · 2026-12-16

- **The Google call counter never fails a job any more.** Two Google jobs counting their calls at the same time on the same app row (e.g. "Gmail: read new mail" and "Google Voice: read new texts...") failed with "could not serialize access due to concurrent update" and the whole run was rolled back (a few percent of the Gmail runs since 2026-12-15, a few Voice runs too). The day's count is now one atomic `UPDATE ... RETURNING` (new day = 1, else +1, refused at the day's limit) on its own short cursor (read committed, 2 s lock timeout, committed at once), never in the job's transaction. A count that cannot be written allows the call and is only logged (debug). The daily limit works as before. In tests the test cursor is used.

## 19.0.1.8.1 · 2026-12-15

- **Google Calendar is a copy to Google only: Odoo is the master** (owner, 2026-12-15: "Odoo is master record no two way sync"), like Google Contacts. The card says "Copy to Google (Odoo is the master)"; its settings link is "Copy to Google".
- Nothing is read from Google any more: no syncToken read, no Google edits, cancellations or new events into `calendar.event`, no "newer side wins" (no If-Match: Odoo's copy overwrites Google's). An edit made in Google is overwritten at the event's next change in Odoo; an event deleted in Google is made again then (never archived in Odoo). Archived or deleted in Odoo: still deleted in Google. Attendees are not sent, nobody is emailed.
- No Two-way sync switch: the copy runs when the card is on with Writes allowed and a calendar is chosen in its settings (choosing it, or "Copy to Google now", sends the events from 30 days ago not in Google yet). Odoo's changes start the job within the minute; the job "Google connector: copy the calendar to Google" runs hourly as a safety net (the 5-minute read job is gone).
- Read access only for Load calendars: `calendar.calendarlist.readonly` (was `calendar.readonly`); write `calendar.events`; optional `calendar.app.created` (Create calendar).
- Migration: the 5-minute job and the parameters of the two-way sync (its switch, Google's sync token, its counts) are removed; a calendar chosen while the two-way sync was off is forgotten, so nothing starts copying by itself. Events already sent keep their Google ids.

## 19.0.1.8.0 · 2026-12-15

- **Google Calendar and Google Contacts are the connector's own** (owner, 2026-12-15: "both of those google syncs work on [the site] they should natively part of google connector"): any site with the connector has both cards in Settings › Google, nothing else to install. The connector now depends on Odoo's Calendar (installed with it when missing).
- **Google Calendar, two-way** (`calendar_sync.py`, card "calendar", off until switched on in its settings): choose one of the account's calendars (Load calendars) or Create calendar; Two-way sync on. Odoo -> Google: a `calendar.event` created, changed (name, dates, all day, description, location, privacy, show as, archived) or deleted announces it on the connector's dispatcher (`mtbg.google.broadcast`, the event is a `mtbg.google.broadcaster`) and is sent within the minute (with Writes allowed); archived or deleted in Odoo = deleted in Google. Google -> Odoo: every 5 minutes (cron "Google connector: Calendar sync") what changed since Google's syncToken (the first read, and again after a 410, 30 days back to 365 ahead); deleted in Google = archived in Odoo. The latest change wins (Odoo sends with the etag it last read, If-Match: when Google changed the event meanwhile, 412, Google's copy is read and the newer side kept; an event gone from Google when Odoo sends a change is archived in Odoo, not made again). Google's series come in as their single occurrences (singleEvents) and Odoo's recurrences go out as one Google event per occurrence: nothing duplicated, no rule translated. Attendees are not synced; Google never emails (`sendUpdates=none`) and Odoo sends no invitation for an event from Google. On the event: `google_connector_event_id`, `_calendar_id`, `_etag`, `_updated`, `_pending`. Scopes: `calendar.readonly` (read), `calendar.events` (write), `calendar.app.created` (optional: asked at sign-in with the writes, only Create calendar needs it).
- **Calendar registry for extensions** (one way, Odoo -> Google): `google.calendar.source._google_calendar_sources()` (key, label, model, domain, window, body, notify, calendar_id, on) and `google.calendar.link` (one row per record and source: its Google event, the fingerprint of what was sent). Same fields as the Tours' `mtbg.google.calendar.event`, so the Tours' glue can move onto it. Call `google.calendar.sync._google_calendar_changed()` for a run within the minute.
- **Google Contacts, one way Odoo -> Google** (`contacts.py`, card "contacts"; owner: "we will manage all contacts in odoo"): the copy engine of cfd_google_contacts 1.1.4 moved here unchanged (who, what, label, merge or leave alone, daily cap, Count first, Copy to Google in the background, batches committed, a run cut off merges again, nothing ever deleted in Google). Models `google.contact.link` and `google.contacts.push`, settings `google.contacts.settings`, cron "Google connector: copy contacts to Google Contacts" (off until Copy to Google), parameters `google_connector.contacts_push_*`. Hooks: `_google_contacts_excluded_ids()` (contacts never copied: Communication Flows adds its blocked senders) and `_google_contacts_photo_from_google(partner)` (a photo never sent back). Scope: `contacts` (write). cfd_google_contacts 1.2.0 keeps its Google photos and moves its links and settings here.
- **Card specs merge** (`_google_native_specs()`, `_google_merged_specs()`): a module declaring the same card (`dict(super(), calendar={...})` or `setdefault`) keeps its keys; the native keys it leaves out are added back, the scopes are merged, and the native settings become an extra link on the card when the module brings its own (`more_settings`). New spec keys: `optional_scopes`, `more_settings`.

### Moving the Tours' Google Calendar glue onto the engine (next step, not done here)

- Its `_google_app_specs` may stay as it is (its settings stay the card's Settings; the calendar copy shows as the "Copy to Google" link); better: `specs.setdefault("calendar", {}).update(...)` with only its own keys.
- Replace `mtbg.google.calendar.event` by `google.calendar.link`: a post-migrate `INSERT INTO google_calendar_link (source, res_model, res_id, calendar_id, google_event_id, html_link, fingerprint, state, error, last_sync, create_uid, create_date, write_uid, write_date) SELECT ... FROM mtbg_google_calendar_event ON CONFLICT DO NOTHING` (same columns), then drop its model.
- Its sources become `google.calendar.source._google_calendar_sources()` entries: the same dicts plus `calendar_id` (a callable reading its company / shifts calendar parameter) and `on` (its Sync and per-kind switches); its cron goes (the connector's runs them), its `_mtbg_google_notify` calls `env["google.calendar.sync"]._google_calendar_changed()`.
- Its settings keep the company and shifts calendars; Load calendars / Create calendar can call `google.calendar.sync.gcal_calendars()` / `gcal_create_calendar()`.
- Its departures, rentals and shifts are not `calendar.event`, so the calendar copy never sends them; since 19.0.1.8.1 nothing is read from Google, so sharing a Google calendar with them is safe.

## 19.0.1.7.3 · 2026-12-12

- **Step 6 (API keys) opens the project in Google** (owner, 2026-12-12: "this step in google config should have button to open the project in google"): an "Open the project's Credentials in Google Cloud" button at the top of the step, opening the Credentials page of the project typed in step 1 (without one, Google's last project, and the step says so). The server key's Credentials link opens that project too (it opened Google's last project).

## 19.0.1.7.0 · 2026-11-16

- **Google Search Console app** (owner, 2026-11-16: "Search Console access so we can see real rankings, clicks and positions"). A "Google Search Console" card in Settings › Google, brought by the connector itself (nothing to install), read only (`webmasters.readonly`, on the connector's Google account). Set up Google › APIs lists the Google Search Console API; the consent step explains the access in plain words.
- **The property**: the card's Settings is a dropdown of the account's Search Console properties (sites.list), refreshed on opening once the access is granted; a domain property (`sc-domain:`) is offered first when there is one, else the URL-prefix one (`https://www.example.com/`, sent URL-encoded whole to Google). Import now, Find properties again, Reconnect the Google account (when the access is missing), Open the report.
- **Import** (`google.search.console.site` / `.day` / `.row`): an hourly cron (`Google connector: Search Console import`) runs the nightly import once a day from 04:00 in the company's time zone (else the admin's, else UTC): the last 3 days read again (Google's figures settle 2-3 days late, `dataState: all`). After the property is chosen, 16 months of history come newest first in 30-day chunks, one chunk an hour (a refused chunk comes again). Per day: the totals; by query and by page the day's top 250; by country; by device; with clicks, impressions, CTR and average position. A day read again is updated and its rows replaced (idempotent). Kept 18 months. Nothing happens while the app is off.
- **Reports**: Search Console (clicks and impressions trend; graph, pivot, list), Search Console Queries (top queries and pages, with countries and devices; a Date period with Comparison › Previous period shows each one's change; filters Queries, Pages, Countries, Devices, Mobile/Desktop/Tablet) and Search Console Position (the average position trend). They sit under Website › Reporting when Website is installed, else under their own Search Console menu (administrators): Website is no dependency, the cron moves them when it comes later.
- **The card** shows the SEO summary: the last 28 days imported against the 28 before (clicks, impressions, CTR, average position weighted by impressions, as Google does), and what stops the import in red: app off, no Google account, Search Console access not granted (Reconnect), no property chosen, Google's refusal (the account must be an Owner or Full user of the property; the API must be enabled), quota reached. Every run is in the sync log.
- **Setup** (the module description says it too): the property verified in Search Console (a domain property by a DNS TXT record, or a URL-prefix one; a property already verified needs nothing); the connected Google account an Owner or Full user of it; switch Google Search Console on, Google accounts › Reconnect that account and accept Search Console; the card's Settings: choose the property, Save.
- Spanish: the .pot regenerated from Odoo's export (291 strings, including the Photos and PageSpeed strings it lacked; 6 strings no longer in the code removed) and es.po rebuilt from it, every string translated.

## 19.0.1.6.0 · 2026-11-14

- **Google Photos** (owner, 2026-11-14: tour photo albums can be kept in Google Photos; the Google calls live in the connector). `google.photos` serves any app that declares Google Photos access through `_google_app_specs` (read `photoslibrary.readonly.appcreateddata`; write `photoslibrary.appendonly` + `photoslibrary.edit.appcreateddata`): `_gp_app(code)`, `_gp_ready(code, write=False)`, `create_album(code, title)`, `rename_album(code, album_id, title)`, `upload(code, album_id, filename, data, mimetype, description=None)` (a photo or a video, bytes or a stream with the caller's mimetype; a raw upload up to 8 MB, else Google's resumable protocol, read and sent a chunk at a time: 8 MB chunks, 32 MB over 256 MB; a photo at most 200 MB, a video 2 GB), `batch_create(code, album_id, items)` (50 a call; a refused item does not stop the others), `album_info(code, album_id)` (one count: Google's album has only the total), `list_album(code, album_id, limit=None)` (every page; each item's `type` photo or video, `duration` when Google gives one, `video_status`) and `fetch_image(code, base_url, width=1200)` (base URLs expire within the hour: never kept). Errors are `GoogleError`; every call is in the sync log, with the connector's limits and retries.
- Google allows an app to see only the albums and photos it created, and no sharing through the API since 2025-03-31: the administrator makes the share link in Google Photos. The app's card and Set up Google › APIs (the Photos Library API, one link) say so; the consent step explains the three accesses in plain words.
- The client can return Google's whole response (`full=True`), for the resumable upload's address.

## 19.0.1.5.2 · 2026-11-11

- Moved to the universal extensions repository (owner, 2026-11-11: extensions that are not only for running tours live in their own repository, installable without Tours Core). Its manifest names its new repository, so the updater takes it from there; nothing else changes (no data, no behaviour). Author: MTBG Tours contributors.

## 19.0.1.5.1 · 2026-11-10

- **Review photos** (owner, 2026-11-10: a customer's review pictures did not come in): the review parser returns each review's media items (Business Profile v4.9, 2026-04-20: `reviewMediaItems`, on reviews.list / get / batchGetReviews) as `media`: `photo_url` (FIFE), `label`, `video_url`. `google.connector._google_review_photo(url)` fetches one photo (at most 1600px, public, no sign-in; None when it is not an image, over 15 MB or Google does not answer; never raises): the app keeps its own copy, since FIFE URLs change. Customer location photos (media.customers.list) are not read.

## 19.0.1.5.0 · 2026-11-10

- **Events for the Google apps** (owner, 2026-11-10, the Google clean-up: connector code lives only in the connector): the dispatcher of the Tours' Google glue (`mtbg_tours_google`) is the connector's: `mtbg.google.broadcast` (`_mtbg_google_events()`, `_mtbg_google_notify(event, records, vals)`, the `mtbg_google_silent` context) and the mixin `mtbg.google.broadcaster`. It names no business model: each app adds its events and puts the mixin on its records; an event two apps add counts once.
- `mtbg_tours_google` is retired into the connector (its pre- and end-migrate, with the Tours Core's `retire_into` / `retire_finish` where it is on the server): its xml ids become the connector's, it is marked uninstallable. Nothing removed, nothing sent.

## 19.0.1.4.0 · 2026-11-08

- **PageSpeed Insights app** (owner, 2026-11-08: "the new pagespeed should get its api info from our main google connector there is no reason for it to have its own google link"): Page Speed's nightly speed log measures through this connector. A "PageSpeed Insights" card (Install while Page Speed is not installed), its API in the APIs step, and `google.connector._google_pagespeed_ready()` / `_google_pagespeed_run(url, strategy)` (the runPagespeed call, here per the rule that a connector's API code lives in the connector). No Google account needed.
- **Server API key** (Set up Google › 6. API keys, the step formerly "Maps key"): a key for calls from this site's server (PageSpeed), separate from the Maps key (which is limited to the website's pages). Apps declare `uses_server_key`; their status says "No API key" without it. Never shown; a copy of the site drops it.
- The client takes a per-call timeout (a PageSpeed measurement takes up to a minute or more).

## 19.0.1.3.0 · 2026-11-07

- **Google Business Profile reviews are read here** (owner, 2026-11-07: "any connector should live in a seperate extension and any connector script should not live in a main extension"). The accounts, locations and reviews calls, the review parser (Google's machine translation dropped) and the plain-words errors moved here from the Tours' Reviews: `google.connector._google_reviews_ready()`, `_google_reviews_locations()` and `_google_reviews_fetch(account_ref, location_ref)`. The errors are: 429 + quota means access is not approved yet; 403 means the APIs or the access; anything else is Google's message, shortened. This module declares the "reviews" app itself once Reviews is installed. Reviews asks for it only when the connector is installed, with no dependency either way.

## 19.0.1.2.2 · 2026-11-07

- **Google Business Profile in the catalog** (the Tours' Reviews 0.6.0 app "reviews"). Its card shows in Settings › Google. Set up Google › APIs lists the three Business Profile APIs; Google grants them on request before they can be enabled. The consent step explains the `business.manage` access in plain words. The last step says to find the locations and sync. No API change.

## 19.0.1.2.1 · 2026-11-03

- Spanish (bulk translation pass): the .pot regenerated from Odoo's export and es.po rebuilt from it; 19 strings no longer in the code removed. No English text changed.

## 19.0.1.2.0 · 2026-10-27

- **Set up Google, step by step in Google Cloud's order, with a link to each page** (owner, 2026-10-27: "clearer and
  have links to each step in the cloud platform with clear steps in order"):
  1. the project (its ID makes every link open in it; Google's project limit, billing for Maps);
  2. the apps;
  3. the APIs those apps need, one link each (Gmail, People, Calendar, Places (New), Geocoding, Maps Static,
     Maps JavaScript);
  4. the consent screen: Branding, Data access with every scope to paste, Audience "In production" (Testing ends
     the sign-in every 7 days);
  5. the OAuth client with the redirect address of every site address;
  6. Maps billing and key;
  7. sign in;
  8. Check access, naming the missing access per app.

## 19.0.1.1.0 · 2026-10-27

- **Moved to the mtbg-tours repository** (owner, 2026-10-26: "centralize all connectors"), beside the Zoho
  connector. Same module, same data: nothing to set up again. The Communication Flows channels (Gmail, Google Voice,
  Google Contacts photos) keep connecting through it. Updates now come from the mtbg-tours source.

Earlier versions were released from the communication-flow-designer repository (tags `google_connector-19.0.1.0.*`).
