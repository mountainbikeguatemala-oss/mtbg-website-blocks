"""Google Calendar, brought by the connector itself (the "calendar" card): Odoo's calendar (calendar.event) and one
Google calendar kept in step both ways, and a small registry for modules that send their own records as events.

Two-way sync (Settings › Google › Google Calendar › Settings; off until switched on):

* The calendar: one of the account's calendars (Load calendars) or a new one (Create calendar).
* Odoo -> Google: an event created, changed, archived or deleted in Odoo announces it on the connector's
  dispatcher (mtbg.google.broadcast); it is marked to send and the sync job runs within the minute. Archived or
  deleted in Odoo: deleted in Google. Needs "Writes allowed".
* Google -> Odoo: the job (every 5 minutes) reads what changed since the last read (Google's syncToken; the first
  read, and a full one again when Google answers 410, takes PAST_DAYS back and FUTURE_DAYS ahead). New in Google:
  created in Odoo; changed: updated; deleted (cancelled) in Google: archived in Odoo.
* Latest update wins: a Google change older than an Odoo change not sent yet is left out (Odoo's is sent); Odoo
  sends with the etag it last read (If-Match) and on Google's 412 the newer side is kept. An event gone from Google
  when Odoo sends a change is archived in Odoo (never made again).
* Recurring events: Google's series are read as their single occurrences (singleEvents), each one an Odoo event
  of its own; Odoo's recurrences are already single events in Odoo, each sent as one Google event. Nothing is
  duplicated, no rule is translated.
* Attendees are never synced and Google never emails anyone (sendUpdates=none); Odoo sends no invitation for an
  event made from Google.
* The Google event id, its etag and Google's last update are kept on the Odoo event.

Registry (``google.calendar.source``, one way Odoo -> Google): a module adds its records as events by extending
``_google_calendar_sources()`` with {key, label, model, domain, window (optional: the dates sent; an older record
keeps its event), body (record -> Google event), notify (optional: record -> Google's sendUpdates, default 'none'),
calendar_id (optional: a calendar id or a callable returning it; default the card's calendar), on (optional:
callable -> bool)}. One ``google.calendar.link`` row per record and source remembers its Google event and the
fingerprint of what was sent: only changes are sent; a record no longer wanted (gone, cancelled) has its event
deleted. Call ``env['google.calendar.sync']._google_calendar_changed()`` after a change for a run within the
minute. Runs with "Writes allowed", whether or not the two-way sync is on."""
import hashlib
import json
import logging
from datetime import datetime, time as dt_time, timedelta, timezone
from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import html2plaintext, plaintext2html

from .client import GoogleError

_logger = logging.getLogger(__name__)

APP = "calendar"
READ_SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
WRITE_SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
OPTIONAL_SCOPES = ["https://www.googleapis.com/auth/calendar.app.created"]  # Create calendar only
CAL_API = "https://www.googleapis.com/calendar/v3"
EVENTS = CAL_API + "/calendars/%s/events"
PARAM = "google_connector.calendar_"
PAST_DAYS = 30
FUTURE_DAYS = 365
BATCH = 200
PAGE = 250
# what an Odoo event sends: a write of one of these marks it to send
SYNC_FIELDS = ["name", "start", "stop", "allday", "start_date", "stop_date", "description", "location", "active",
               "privacy", "show_as"]
SKIPPED_TYPES = ("workingLocation", "birthday", "fromGmail")
SOURCE_KEYS = {"odoo_source", "mtbg_ref"}  # private properties of events sent from a record, not calendar.event
SILENT = {"mtbg_google_silent": True, "no_mail_to_attendees": True, "dont_notify": True, "tracking_disable": True,
          "mail_create_nosubscribe": True, "mail_notrack": True, "skip_attendee_notification": True}


def fingerprint(calendar_id, body):
    return hashlib.sha1(json.dumps([calendar_id, body], sort_keys=True, default=str).encode()).hexdigest()


def parse_google_time(value):
    """Google's RFC 3339 time as a naive UTC datetime (Odoo's), or None."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment.replace(microsecond=0)


def is_true(value):
    return value not in (None, False, "", "0", "False", "false")


class GoogleConnector(models.AbstractModel):
    _inherit = "google.connector"

    @api.model
    def _google_calendar_native(self):
        return {
            "label": "Google Calendar", "module": "google_connector", "sequence": 30,
            "read_scopes": READ_SCOPES, "write_scopes": WRITE_SCOPES, "optional_scopes": OPTIONAL_SCOPES,
            "needs_account": True, "settings_action": "google_connector.action_google_calendar_settings",
            "settings_label": "Calendar two-way sync",
            "description": "Odoo's calendar and a Google calendar kept in step both ways (off until switched on "
                           "in its settings).",
        }

    @api.model
    def _google_app_specs(self):
        specs = super()._google_app_specs()
        specs.setdefault(APP, self._google_calendar_native())
        return specs

    @api.model
    def _google_native_specs(self):
        return dict(super()._google_native_specs(), **{APP: self._google_calendar_native()})


class GoogleConnectorApp(models.Model):
    _inherit = "google.connector.app"

    @api.model
    def google_card_data(self):
        cards = super().google_card_data()
        Sync = self.env["google.calendar.sync"]
        for card in cards:
            if card["code"] == APP and Sync._gcal_param("sync") and card.get("on"):
                card["summary"] = Sync._gcal_summary()
                card["error"] = card.get("error") or Sync._gcal_param("last_error") or ""
        return cards


class CalendarEvent(models.Model):
    _name = "calendar.event"
    _inherit = ["calendar.event", "mtbg.google.broadcaster"]

    google_connector_event_id = fields.Char(string="Google Event ID", copy=False, readonly=True,
                                            index="btree_not_null")
    google_connector_calendar_id = fields.Char(string="Google Calendar ID", copy=False, readonly=True)
    google_connector_etag = fields.Char(copy=False, readonly=True)
    google_connector_updated = fields.Datetime(string="Updated in Google", copy=False, readonly=True)
    google_connector_pending = fields.Boolean(copy=False, readonly=True, help="Changed in Odoo, not sent yet.")

    def unlink(self):
        """Deleted in Odoo: deleted in Google at the next run (the event's id kept until then)."""
        linked = self.sudo().filtered("google_connector_event_id")
        if linked:
            self.env["google.calendar.tombstone"].sudo().create([
                {"calendar_id": event.google_connector_calendar_id, "google_event_id": event.google_connector_event_id}
                for event in linked if event.google_connector_calendar_id])
        res = super().unlink()
        if linked:
            self.env["google.calendar.sync"]._google_calendar_changed()
        return res


class GoogleCalendarTombstone(models.Model):
    _name = "google.calendar.tombstone"
    _description = "Google Calendar event to delete"

    calendar_id = fields.Char(required=True)
    google_event_id = fields.Char(required=True)


class MtbgGoogleBroadcast(models.AbstractModel):
    _inherit = "mtbg.google.broadcast"

    @api.model
    def _mtbg_google_events(self):
        return super()._mtbg_google_events() + [
            {"event": "calendar_event_created", "model": "calendar.event", "on": ("create",)},
            {"event": "calendar_event_changed", "model": "calendar.event", "on": ("write",), "fields": SYNC_FIELDS},
        ]

    @api.model
    def _mtbg_google_notify(self, event, records, vals=None):
        res = super()._mtbg_google_notify(event, records, vals)
        if event in ("calendar_event_created", "calendar_event_changed") and records:
            Sync = self.env["google.calendar.sync"]
            if Sync._gcal_push_on():
                records.flush_recordset()  # a write still in the cache would undo the mark
                self.env.cr.execute("UPDATE calendar_event SET google_connector_pending = TRUE WHERE id IN %s",
                                    (tuple(records.ids),))
                records.invalidate_recordset(["google_connector_pending"])
                Sync._google_calendar_changed()
        return res


class GoogleCalendarLink(models.Model):
    """One record of a registered source and its Google event (the registry, one way)."""
    _name = "google.calendar.link"
    _description = "Google Calendar event of a record"
    _order = "id desc"

    source = fields.Char(required=True, index=True, readonly=True)
    res_model = fields.Char(string="Record Model", required=True, readonly=True)
    res_id = fields.Integer(string="Record ID", required=True, readonly=True, index=True)
    calendar_id = fields.Char(string="Google Calendar", readonly=True)
    google_event_id = fields.Char(string="Google Event", readonly=True, index=True)
    html_link = fields.Char(string="Open in Google Calendar", readonly=True)
    fingerprint = fields.Char(readonly=True)
    state = fields.Selection([("synced", "In Google Calendar"), ("error", "Error")], default="synced", readonly=True)
    error = fields.Char(readonly=True)
    last_sync = fields.Datetime(readonly=True)

    _record_unique = models.Constraint("UNIQUE(source, res_model, res_id)", "One Google event per record and source.")


class GoogleCalendarSource(models.AbstractModel):
    _name = "google.calendar.source"
    _description = "Google Calendar sources"

    @api.model
    def _google_calendar_sources(self):
        """The records modules send as events (see the module docstring): none of the connector's own."""
        return []


class GoogleCalendarSync(models.AbstractModel):
    _name = "google.calendar.sync"
    _description = "Google Calendar sync"

    # ------------------------------------------------------------------ settings
    @api.model
    def _gcal_param(self, key, default=False):
        value = self.env["ir.config_parameter"].sudo().get_param(PARAM + key, default)
        return is_true(value) if key == "sync" else value

    @api.model
    def _gcal_set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(PARAM + key, value)

    @api.model
    def _gcal_calendar_id(self):
        return (self._gcal_param("id") or "").strip()

    @api.model
    def _gcal_pull_on(self):
        """The two-way sync may read Google: switched on, a calendar chosen, the app on."""
        return bool(self._gcal_param("sync") and self._gcal_calendar_id() and
                    self.env["google.connector"].app_on(APP))

    @api.model
    def _gcal_push_on(self):
        return self._gcal_pull_on() and self.env["google.connector"].writes_allowed(APP)

    @api.model
    def _google_calendar_changed(self):
        """Something to send: the job runs within the minute (when it may)."""
        G = self.env["google.connector"].sudo()
        cron = self.env.ref("google_connector.ir_cron_google_calendar_sync", raise_if_not_found=False)
        if cron and cron.active and G.app_on(APP) and G.writes_allowed(APP):
            cron.sudo()._trigger(fields.Datetime.now())

    @api.model
    def _gcal_summary(self):
        last = self._gcal_param("last_run")
        stats = self._gcal_param("last_stats") or ""
        return _("Two-way sync with %(calendar)s; last run %(when)s %(stats)s", calendar=self._gcal_calendar_name(),
                 when=last or _("not yet"), stats=stats)

    @api.model
    def _gcal_calendar_name(self):
        cal_id = self._gcal_calendar_id()
        return dict(self._gcal_known_calendars()).get(cal_id, cal_id)

    # ------------------------------------------------------------------ the account's calendars
    @api.model
    def _gcal_check_admin(self):
        if not self.env.user.has_group("base.group_system"):
            raise UserError(_("Only administrators can set up Google Calendar."))

    @api.model
    def gcal_calendars(self):
        """The calendars the account can change: [(id, name)], kept for the settings' dropdown."""
        self._gcal_check_admin()
        client = self.env["google.connector"].client(APP)
        listed, token = [], None
        while True:
            answer = client.get(CAL_API + "/users/me/calendarList",
                                params=dict({"minAccessRole": "writer"}, **({"pageToken": token} if token else {})))
            listed += [(item["id"], item.get("summaryOverride") or item.get("summary") or item["id"])
                       for item in (answer or {}).get("items", [])]
            token = (answer or {}).get("nextPageToken")
            if not token:
                break
        self._gcal_set("list", json.dumps(listed))
        return listed

    @api.model
    def _gcal_known_calendars(self):
        try:
            listed = json.loads(self._gcal_param("list") or "[]")
        except ValueError:
            listed = []
        return [(str(cal_id), str(name)) for cal_id, name in listed if cal_id]

    @api.model
    def gcal_create_calendar(self, name):
        """A new calendar in the account (needs writes, and the calendar creation access): its id."""
        self._gcal_check_admin()
        name = (name or "").strip()
        if not name:
            raise UserError(_("Name the new calendar."))
        tz = self.env.user.tz or self.env.company.partner_id.tz or "UTC"
        created = self.env["google.connector"].client(APP, write=True).post(
            CAL_API + "/calendars", json={"summary": name, "timeZone": tz})
        if not (created or {}).get("id"):
            raise UserError(_("Google did not create the calendar."))
        listed = self._gcal_known_calendars()
        if created["id"] not in dict(listed):
            self._gcal_set("list", json.dumps(listed + [(created["id"], created.get("summary") or name)]))
        return created["id"]

    # ------------------------------------------------------------------ the job
    @api.model
    def _cron_sync(self):
        G = self.env["google.connector"]
        if not G.app_on(APP):
            return
        try:
            self.gcal_sync()
        except GoogleError as error:
            _logger.warning("Google Calendar sync: %s", error)
            self._gcal_set("last_error", str(error)[:500])
            self._gcal_set("last_run", fields.Datetime.to_string(fields.Datetime.now()))

    @api.model
    def gcal_sync(self):
        """One run: Google's changes read, Odoo's sent, then the sources. Returns its numbers."""
        G = self.env["google.connector"]
        stats = {}
        if self._gcal_pull_on():
            calendar_id = self._gcal_calendar_id()
            with G.sync_log(APP, "two-way sync") as log:
                stats["pull"] = self._gcal_pull(G.client(APP), calendar_id)
                if self._gcal_push_on():
                    stats["push"] = self._gcal_push(G.client(APP, write=True), calendar_id)
                log.add(created=stats["pull"]["created"] + stats.get("push", {}).get("created", 0),
                        updated=stats["pull"]["updated"] + stats["pull"]["archived"]
                        + stats.get("push", {}).get("updated", 0) + stats.get("push", {}).get("deleted", 0),
                        failed=stats.get("push", {}).get("failed", 0), note=json.dumps(stats))
        if G.app_on(APP) and G.writes_allowed(APP) and self.env["google.calendar.source"]._google_calendar_sources():
            stats["sources"] = self._gcal_sync_sources(G.client(APP, write=True))
        self._gcal_set("last_run", fields.Datetime.to_string(fields.Datetime.now()))
        self._gcal_set("last_error", "")
        if "pull" in stats:
            self._gcal_set("last_stats", "(%s)" % ", ".join(
                "%s %s" % (value, key) for part in ("pull", "push") for key, value in stats.get(part, {}).items()
                if value))
        return stats

    @api.model
    def gcal_mark_all(self):
        """The two-way sync switched on: Odoo's events from PAST_DAYS ago, not in Google yet, marked to send."""
        since = fields.Datetime.now() - timedelta(days=PAST_DAYS)
        events = self.env["calendar.event"].sudo().search([("stop", ">=", since),
                                                           ("google_connector_event_id", "=", False)])
        if events:
            events.flush_recordset()
            self.env.cr.execute("UPDATE calendar_event SET google_connector_pending = TRUE WHERE id IN %s",
                                (tuple(events.ids),))
            events.invalidate_recordset(["google_connector_pending"])
        return len(events)

    # ------------------------------------------------------------------ Google -> Odoo
    @api.model
    def _gcal_pull(self, client, calendar_id):
        stats = {"created": 0, "updated": 0, "archived": 0, "skipped": 0, "full": False}
        token = self._gcal_param("sync_token") if self._gcal_param("token_for") == calendar_id else False
        try:
            self._gcal_read(client, calendar_id, token, stats)
        except GoogleError as error:
            if not token or error.status != 410:
                raise
            self._gcal_set("sync_token", "")  # Google forgot the token: a full read again
            self._gcal_read(client, calendar_id, False, stats)
        return stats

    @api.model
    def _gcal_read(self, client, calendar_id, token, stats):
        params = {"singleEvents": "true", "showDeleted": "true", "maxResults": PAGE}
        if token:
            params["syncToken"] = token
        else:
            stats["full"] = True
            now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
            params.update(timeMin=(now - timedelta(days=PAST_DAYS)).isoformat() + "Z",
                          timeMax=(now + timedelta(days=FUTURE_DAYS)).isoformat() + "Z")
        url = EVENTS % quote(calendar_id, safe="")
        page_token = None
        while True:
            answer = client.get(url, params=dict(params, **({"pageToken": page_token} if page_token else {}))) or {}
            for item in answer.get("items") or []:
                stats[self._gcal_apply_google(item, calendar_id)] += 1
            page_token = answer.get("nextPageToken")
            if not page_token:
                break
        if answer.get("nextSyncToken"):
            self._gcal_set("sync_token", answer["nextSyncToken"])
            self._gcal_set("token_for", calendar_id)

    @api.model
    def _gcal_odoo_ref(self, event):
        return "%s:%s" % (self.env["ir.config_parameter"].sudo().get_param("database.uuid", ""), event.id)

    @api.model
    def _gcal_find(self, item):
        Event = self.env["calendar.event"].sudo().with_context(active_test=False)
        event = Event.search([("google_connector_event_id", "=", item.get("id"))], limit=1)
        if not event:  # sent by this site but its id not kept (a run cut off)
            ref = ((item.get("extendedProperties") or {}).get("private") or {}).get("odoo_event")
            db, _sep, res_id = (ref or "").rpartition(":")
            if res_id.isdigit() and db == self.env["ir.config_parameter"].sudo().get_param("database.uuid", ""):
                event = Event.browse(int(res_id)).exists()
        return event

    @api.model
    def _gcal_from_a_source(self, item):
        """An event a source sent (the registry, or an extension's own sender marking it ``mtbg_ref``): it belongs
        to its record, never read back as an Odoo event."""
        private = (item.get("extendedProperties") or {}).get("private") or {}
        if SOURCE_KEYS & set(private):
            return True
        return bool(item.get("id") and self.env["google.calendar.link"].sudo().search_count(
            [("google_event_id", "=", item["id"])], limit=1))

    @api.model
    def _gcal_apply_google(self, item, calendar_id):
        """One Google event into Odoo: 'created', 'updated', 'archived' or 'skipped'."""
        if item.get("eventType") in SKIPPED_TYPES or self._gcal_from_a_source(item):
            return "skipped"
        event = self._gcal_find(item)
        updated = parse_google_time(item.get("updated"))
        link = {"google_connector_event_id": item.get("id"), "google_connector_calendar_id": calendar_id,
                "google_connector_etag": item.get("etag"), "google_connector_updated": updated}
        if item.get("status") == "cancelled":
            if event and event.active:
                event.with_context(**SILENT).write(dict(link, active=False, google_connector_pending=False))
                return "archived"
            return "skipped"
        values = self._gcal_values(item)
        if not values:
            return "skipped"
        if not event:
            self.env["calendar.event"].sudo().with_context(**SILENT).create(dict(values, **link, partner_ids=[]))
            return "created"
        if event.google_connector_etag == item.get("etag") and event.google_connector_event_id == item.get("id"):
            return "skipped"  # what this site sent, or already read
        if event.google_connector_pending and updated and event.write_date and event.write_date > updated:
            return "skipped"  # Odoo's change is the latest: it is sent
        changed = {key: value for key, value in values.items() if self._gcal_differs(event, key, value)}
        event.with_context(**SILENT).write(dict(changed, **link, google_connector_pending=False))
        return "updated"

    @staticmethod
    def _gcal_differs(event, key, value):
        current = event[key]
        if key == "description":
            return html2plaintext(current or "").strip() != html2plaintext(value or "").strip()
        if key in ("start", "stop") and current and value:
            return fields.Datetime.to_datetime(current) != fields.Datetime.to_datetime(value)
        return (current or False) != (value or False)

    @api.model
    def _gcal_values(self, item):
        """Odoo's values of a Google event (None when it has no usable dates)."""
        start, end = item.get("start") or {}, item.get("end") or {}
        values = {"name": item.get("summary") or _("(No title)"), "location": item.get("location") or False,
                  "description": plaintext2html(item["description"]) if item.get("description") else False,
                  "show_as": "free" if item.get("transparency") == "transparent" else "busy",
                  "active": True}
        if item.get("visibility") in ("private", "confidential"):
            values["privacy"] = "private"
        elif item.get("visibility") == "public":
            values["privacy"] = "public"
        if start.get("date"):
            first = fields.Date.to_date(start["date"])
            last = fields.Date.to_date(end.get("date") or start["date"]) - timedelta(days=1)
            values.update(allday=True, start=datetime.combine(first, dt_time(8, 0)),
                          stop=datetime.combine(max(first, last), dt_time(18, 0)))
        elif start.get("dateTime"):
            begin = parse_google_time(start["dateTime"])
            finish = parse_google_time(end.get("dateTime")) or begin + timedelta(hours=1)
            if not begin:
                return None
            values.update(allday=False, start=begin, stop=max(finish, begin))
        else:
            return None
        return values

    # ------------------------------------------------------------------ Odoo -> Google
    @api.model
    def _gcal_body(self, event):
        if event.allday:
            first = event.start_date or event.start.date()
            last = event.stop_date or event.stop.date()
            start, end = {"date": first.isoformat()}, {"date": (max(first, last) + timedelta(days=1)).isoformat()}
        else:
            start = {"dateTime": fields.Datetime.to_datetime(event.start).isoformat() + "Z"}
            end = {"dateTime": fields.Datetime.to_datetime(event.stop or event.start).isoformat() + "Z"}
        body = {"summary": event.name or "", "start": start, "end": end, "location": event.location or "",
                "description": html2plaintext(event.description or "") if event.description else "",
                "transparency": "transparent" if event.show_as == "free" else "opaque",
                "extendedProperties": {"private": {"odoo_event": self._gcal_odoo_ref(event)}}}
        if event.privacy == "private":
            body["visibility"] = "private"
        elif event.privacy == "public":
            body["visibility"] = "public"
        return body

    @api.model
    def _gcal_push(self, client, calendar_id):
        """Deletions first, then the events marked to send (BATCH a run; the rest the next run)."""
        stats = {"created": 0, "updated": 0, "deleted": 0, "failed": 0}
        notify = {"sendUpdates": "none"}
        for stone in self.env["google.calendar.tombstone"].sudo().search([], limit=BATCH):
            try:
                client.delete((EVENTS % quote(stone.calendar_id, safe="")) + "/" + quote(stone.google_event_id, safe=""),
                              params=notify)
            except GoogleError as error:
                if error.retryable or error.auth:
                    raise
                if error.status not in (404, 410):
                    stats["failed"] += 1
                    _logger.info("Google Calendar delete %s: %s", stone.google_event_id, error)
            stone.unlink()
            stats["deleted"] += 1
        Event = self.env["calendar.event"].sudo().with_context(active_test=False)
        url = EVENTS % quote(calendar_id, safe="")
        for event in Event.search([("google_connector_pending", "=", True)], limit=BATCH, order="id"):
            try:
                self._gcal_push_one(client, url, calendar_id, event, notify, stats)
            except GoogleError as error:
                if error.retryable or error.auth:
                    raise  # Google busy, the day's limit, the sign-in: the next run goes on
                stats["failed"] += 1
                _logger.info("Google Calendar event %s: %s", event.id, error)
                event.with_context(**SILENT).write({"google_connector_pending": False})
        return stats

    @api.model
    def _gcal_push_one(self, client, url, calendar_id, event, notify, stats):
        silent = event.with_context(**SILENT)
        gid = event.google_connector_event_id
        if gid and event.google_connector_calendar_id and event.google_connector_calendar_id != calendar_id:
            gid = False  # another calendar chosen since: made in this one (the old one keeps its copy)
        if not event.active:
            if gid:
                try:
                    client.delete(url + "/" + quote(gid, safe=""), params=notify)
                except GoogleError as error:
                    if error.status not in (404, 410):
                        raise
                stats["deleted"] += 1
            silent.write({"google_connector_pending": False, "google_connector_event_id": False,
                          "google_connector_etag": False})
            return
        body = self._gcal_body(event)
        answer = None
        if gid:
            event_url = url + "/" + quote(gid, safe="")
            headers = {"If-Match": event.google_connector_etag} if event.google_connector_etag else None
            try:
                answer = client.patch(event_url, json=body, params=notify, headers=headers)
            except GoogleError as error:
                if error.status in (404, 410):  # gone in Google: archived here (deleted on one side)
                    silent.write({"active": False, "google_connector_pending": False})
                    stats["deleted"] += 1
                    return
                if error.status != 412:
                    raise
                # changed in Google since it was last read: the latest change wins
                remote = client.get(event_url) or {}
                remote_updated = parse_google_time(remote.get("updated"))
                if remote_updated and event.write_date and remote_updated >= event.write_date:
                    silent.write({"google_connector_pending": False, "google_connector_etag": False})
                    self._gcal_apply_google(remote, calendar_id)
                    return
                answer = client.patch(event_url, json=body, params=notify)
            stats["updated"] += 1
        if answer is None:
            answer = client.post(url, json=body, params=notify)
            stats["created"] += 1
        silent.write({"google_connector_pending": False, "google_connector_event_id": answer.get("id"),
                      "google_connector_calendar_id": calendar_id, "google_connector_etag": answer.get("etag"),
                      "google_connector_updated": parse_google_time(answer.get("updated"))})

    # ------------------------------------------------------------------ the registry (one way)
    @api.model
    def _gcal_source_calendar(self, spec, record=None):
        cal = spec.get("calendar_id")
        if callable(cal):
            cal = cal()
        return (cal or self._gcal_calendar_id() or "").strip()

    @api.model
    def _gcal_sync_sources(self, client, keys=None):
        """{source: {created, updated, deleted, failed}} or {source: {skipped: why}}."""
        results = {}
        for spec in self.env["google.calendar.source"]._google_calendar_sources():
            if keys and spec["key"] not in keys:
                continue
            if spec.get("on") and not spec["on"]():
                results[spec["key"]] = {"skipped": _("switched off")}
                continue
            calendar_id = self._gcal_source_calendar(spec)
            if not calendar_id:
                results[spec["key"]] = {"skipped": _("no Google calendar chosen")}
                continue
            results[spec["key"]] = self._gcal_source_run(client, spec, calendar_id)
        return results

    @api.model
    def _gcal_source_plan(self, spec, calendar_id):
        Model = self.env[spec["model"]].sudo().with_context(active_test=False)
        wanted = Model.search(spec["domain"] + spec.get("window", []), order="id")
        Link = self.env["google.calendar.link"].sudo()
        by_id = {row.res_id: row for row in Link.search([("source", "=", spec["key"]),
                                                         ("res_model", "=", spec["model"])])}
        plan = []
        for record in wanted:
            body = spec["body"](record)
            row = by_id.pop(record.id, None)
            print_ = fingerprint(calendar_id, body)
            if not row or not row.google_event_id:
                plan.append(("create", record, row, body, print_))
            elif row.calendar_id != calendar_id:
                plan.append(("delete", record, row, None, None))
                plan.append(("create", record, None, body, print_))
            elif row.fingerprint != print_ or row.state == "error":
                plan.append(("update", record, row, body, print_))
        if by_id:  # not wanted in the window: gone or no longer wanted (else past: kept)
            still = Model.search(spec["domain"] + [("id", "in", list(by_id))]).ids
            for res_id, row in by_id.items():
                if res_id not in still:
                    plan.append(("delete", Model.browse(res_id), row, None, None))
        return plan

    @api.model
    def _gcal_source_run(self, client, spec, calendar_id):
        counts = {"created": 0, "updated": 0, "deleted": 0, "failed": 0}
        plan = self._gcal_source_plan(spec, calendar_id)[:BATCH]
        if not plan:
            return counts
        Link = self.env["google.calendar.link"].sudo()
        with self.env["google.connector"].sync_log(APP, spec.get("label") or spec["key"]) as log:
            for op, record, row, body, print_ in plan:
                try:
                    notify = {"sendUpdates": spec["notify"](record) if spec.get("notify") else "none"}
                    self._gcal_source_apply(client, op, spec, calendar_id, record, row, body, print_, notify)
                    counts[{"create": "created", "update": "updated", "delete": "deleted"}[op]] += 1
                except GoogleError as error:
                    if error.retryable or error.auth:
                        log.add(note=str(error))
                        break
                    counts["failed"] += 1
                    log.add(note="%s %s: %s" % (spec["model"], record.id, error))
                    if row and row.exists():
                        row.write({"state": "error", "error": str(error)[:250]})
                    elif op == "create":
                        Link.create({"source": spec["key"], "res_model": spec["model"], "res_id": record.id,
                                     "calendar_id": calendar_id, "state": "error", "error": str(error)[:250]})
            log.add(created=counts["created"], updated=counts["updated"] + counts["deleted"], failed=counts["failed"])
        return counts

    @api.model
    def _gcal_source_apply(self, client, op, spec, calendar_id, record, row, body, print_, notify):
        if op == "delete":
            if row.google_event_id:
                try:
                    client.delete((EVENTS % quote(row.calendar_id, safe="")) + "/" + quote(row.google_event_id, safe=""),
                                  params=notify)
                except GoogleError as error:
                    if error.status not in (404, 410):
                        raise
            row.unlink()
            return
        url = EVENTS % quote(calendar_id, safe="")
        body = dict(body)
        props = dict(body.get("extendedProperties") or {})
        props["private"] = dict(props.get("private") or {}, odoo_source="%s,%s,%s" % (spec["key"], record._name,
                                                                                         record.id))
        body["extendedProperties"] = props
        answer = None
        if op == "update":
            try:
                answer = client.put(url + "/" + quote(row.google_event_id, safe=""), json=body, params=notify)
            except GoogleError as error:
                if error.status not in (404, 410):
                    raise
        if answer is None:
            answer = client.post(url, json=body, params=notify)
        values = {"calendar_id": calendar_id, "google_event_id": answer.get("id"), "html_link": answer.get("htmlLink"),
                  "fingerprint": print_, "state": "synced", "error": False, "last_sync": fields.Datetime.now()}
        if row:
            row.write(values)
        else:
            self.env["google.calendar.link"].sudo().create(
                dict(values, source=spec["key"], res_model=spec["model"], res_id=record.id))


class GoogleCalendarSettings(models.TransientModel):
    """Settings › Google › Google Calendar: the calendar, the two-way switch, Sync now."""
    _name = "google.calendar.settings"
    _description = "Google Calendar settings"

    calendar_id = fields.Selection(selection="_calendar_choices", string="Google Calendar",
                                   help="The Google calendar Odoo's calendar is kept in step with.")
    sync_on = fields.Boolean(string="Two-way sync",
                             help="Odoo's calendar events and this Google calendar kept in step both ways. Sending "
                                  "to Google also needs Writes allowed on the card.")
    new_calendar_name = fields.Char(string="New calendar")
    status = fields.Char(compute="_compute_status")
    last_run = fields.Char(compute="_compute_status")
    last_error = fields.Char(compute="_compute_status")
    result = fields.Text(readonly=True)

    @api.model
    def _calendar_choices(self):
        Sync = self.env["google.calendar.sync"]
        choices = list(Sync._gcal_known_calendars())
        current = Sync._gcal_calendar_id()
        if current and current not in dict(choices):
            choices.append((current, current))
        return choices

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        Sync = self.env["google.calendar.sync"]
        values.update(calendar_id=Sync._gcal_calendar_id() or False, sync_on=bool(Sync._gcal_param("sync")))
        return values

    @api.depends("sync_on", "calendar_id")
    def _compute_status(self):
        G = self.env["google.connector"]
        Sync = self.env["google.calendar.sync"]
        for wizard in self:
            wizard.last_run = Sync._gcal_param("last_run") or False
            wizard.last_error = Sync._gcal_param("last_error") or False
            if not G.app_on(APP):
                wizard.status = _("Switch the Google Calendar card on in Settings › Google.")
            elif not wizard.sync_on:
                wizard.status = _("Two-way sync off: nothing is read or sent.")
            elif not wizard.calendar_id:
                wizard.status = _("Choose the Google calendar (Load calendars, or Create calendar).")
            elif not G.writes_allowed(APP):
                wizard.status = _("Reading Google only: allow writes on the card to send Odoo's events too.")
            else:
                wizard.status = _("Two-way sync on.")

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "views": [(False, "form")], "target": "new", "name": _("Google Calendar")}

    def _save(self):
        self.ensure_one()
        Sync = self.env["google.calendar.sync"]
        Sync._gcal_check_admin()
        was_on, was_calendar = bool(Sync._gcal_param("sync")), Sync._gcal_calendar_id()
        Sync._gcal_set("id", (self.calendar_id or "").strip() or False)
        Sync._gcal_set("sync", "1" if self.sync_on else "0")
        if self.sync_on and self.calendar_id and (not was_on or was_calendar != self.calendar_id):
            Sync._gcal_set("sync_token", "")
            if Sync._gcal_push_on():
                Sync.gcal_mark_all()
        if self.sync_on:
            Sync._google_calendar_changed()

    def action_save(self):
        self._save()
        return {"type": "ir.actions.act_window_close"}

    def action_load_calendars(self):
        self.env["google.calendar.sync"]._gcal_check_admin()
        try:
            listed = self.env["google.calendar.sync"].gcal_calendars()
        except GoogleError as error:
            raise UserError(str(error)) from error
        self.result = _("%s calendars this account can change: choose one above.", len(listed)) if listed \
            else _("No calendar this account can change.")
        return self._reopen()

    def action_create_calendar(self):
        try:
            self.calendar_id = self.env["google.calendar.sync"].gcal_create_calendar(self.new_calendar_name)
        except GoogleError as error:
            raise UserError(_("%s\nCreating a calendar needs writes allowed and the account reconnected once "
                              "(it asks for the calendar creation access).", error)) from error
        self.new_calendar_name = False
        return self._reopen()

    def action_sync_now(self):
        """Saved, and the sync job started in the background (within a minute)."""
        self._save()
        cron = self.env.ref("google_connector.ir_cron_google_calendar_sync", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
        self.result = _("Sync started in the background: this page shows the last run.")
        return self._reopen()
