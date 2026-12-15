"""The connector's Google Calendar card, a copy to Google only (Odoo is the master), with a fake Calendar API
(Google is never called): nothing until a calendar is chosen; Odoo's changes sent within the minute (create,
change, archive, delete); nothing is ever read from Google (an edit made there is overwritten, an event deleted
there made again, never archived in Odoo); recurring occurrences sent once each; writes not allowed = nothing
sent; the registry of sources; a module replacing the card's spec (the way an extension declares its own calendar
card) keeps the connector's settings and scopes; the 19.0.1.8.1 migration removes the two-way sync's leftovers."""
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.google_connector.models import calendar_sync
from odoo.addons.google_connector.models.calendar_sync import OPTIONAL_SCOPES, READ_SCOPES, WRITE_SCOPES
from odoo.addons.google_connector.models.client import GoogleError
from odoo.addons.google_connector.models.connector import GoogleConnector

CAL = "team@group.calendar.google.com"


class FakeCalendar:
    def __init__(self):
        self.calls = []
        self.events = {}     # id -> item
        self.changed = []    # ids changed since the last token
        self.next_id = 0
        self.token = 0
        self.expired = False

    def item(self, **values):
        self.next_id += 1
        gid = values.pop("id", None) or "g%s" % self.next_id
        item = dict({"id": gid, "status": "confirmed", "etag": '"%s-1"' % gid,
                     "updated": "2026-01-01T00:00:00.000Z"}, **values)
        self.events[gid] = item
        self.changed.append(gid)
        return item

    def touch(self, gid, **values):
        item = self.events[gid]
        item.update(values)
        item["etag"] = '"%s-%s"' % (gid, int(item["etag"].strip('"').rsplit("-", 1)[1]) + 1)
        item["updated"] = (datetime.utcnow() + timedelta(minutes=5)).isoformat() + "Z"
        self.changed.append(gid)
        return item

    def get(self, url, params=None):
        params = params or {}
        self.calls.append(("GET", url, dict(params)))
        if url.endswith("/users/me/calendarList"):
            return {"items": [{"id": CAL, "summary": "Team"}, {"id": "me@example.com", "summary": "Me"}]}
        raise AssertionError("Odoo is the master: nothing is read from Google (%s)" % url)

    def post(self, url, json=None, params=None):  # noqa: A002
        self.calls.append(("POST", url, params))
        if url.endswith("/calendars"):
            return {"id": "new@group.calendar.google.com", "summary": json["summary"]}
        assert (params or {}).get("sendUpdates") == "none", "Google never emails anyone"
        item = self.item(**json)
        self.changed.remove(item["id"])  # what this site sent comes back with the same etag
        self.changed.append(item["id"])
        return item

    def patch(self, url, json=None, params=None, headers=None):  # noqa: A002
        self.calls.append(("PATCH", url, params))
        assert (params or {}).get("sendUpdates") == "none"
        assert not (headers or {}).get("If-Match"), "Odoo is the master: Google's copy is overwritten"
        gid = url.rsplit("/", 1)[1]
        if gid not in self.events:
            raise GoogleError("Google error 404: Not Found", status=404)
        return self.touch(gid, **json)

    def put(self, url, json=None, params=None):  # noqa: A002
        self.calls.append(("PUT", url, params))
        gid = url.rsplit("/", 1)[1]
        self.events[gid] = dict(json, id=gid, etag='"%s-9"' % gid, status="confirmed")
        return self.events[gid]

    def delete(self, url, params=None):
        self.calls.append(("DELETE", url, params))
        gid = url.rsplit("/", 1)[1]
        if gid in self.events:
            self.touch(gid, status="cancelled")
        return {}

    def ops(self, method):
        return [call for call in self.calls if call[0] == method]


@tagged("post_install", "-at_install")
class TestGoogleCalendarSync(TransactionCase):

    def setUp(self):
        super().setUp()
        self.G = self.env["google.connector"]
        self.Sync = self.env["google.calendar.sync"]
        self.account = self.env["google.connector.account"].create({
            "name": "ops@example.com", "email": "ops@example.com", "state": "connected", "refresh_token": "r",
            "access_token": "a", "token_expiry": 9999999999,
            "granted_scopes": " ".join(READ_SCOPES + WRITE_SCOPES)})
        self.app = self.G._google_app("calendar")
        self.google = FakeCalendar()
        patcher = patch.object(GoogleConnector, "client", lambda _self, code, write=False, account=None: self.google)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cron = self.env.ref("google_connector.ir_cron_google_calendar_push")
        self.Event = self.env["calendar.event"].with_context(active_test=False)

    def switch_on(self, writes=True):
        self.app.write({"on": True, "writes_allowed": writes})
        wizard = self.env["google.calendar.settings"].create({})
        wizard.action_load_calendars()
        wizard.write({"calendar_id": CAL})
        wizard.action_save()
        return wizard

    def event(self, **values):
        start = datetime(2027, 3, 1, 15, 0)
        return self.env["calendar.event"].create(dict({"name": "Meeting", "start": start,
                                                       "stop": start + timedelta(hours=1), "partner_ids": []},
                                                      **values))

    def triggered(self):
        return self.env["ir.cron.trigger"].search_count([("cron_id", "=", self.cron.id)])

    # ------------------------------------------------------------------ the card
    def replaced(self):
        """The card's spec as an extension replaces it (the replacement of the test, or a real one installed)."""
        merged = self.G._google_merged_specs()["calendar"]
        return merged if merged.get("module") != "google_connector" else None

    def test_card_is_the_connectors_own_and_off(self):
        if not self.replaced():
            self.assertEqual(self.app.module, "google_connector")
            self.assertEqual(self.app.settings_action, "google_connector.action_google_calendar_settings")
        else:  # an extension's calendar card installed: the copy's settings are its extra link
            self.assertIn("google_connector.action_google_calendar_settings", self.app.more_settings)
        self.assertEqual(self.app.optional_scopes, " ".join(OPTIONAL_SCOPES))
        self.assertTrue(self.app.installed)
        self.assertFalse(self.app.on)
        event = self.event()
        self.assertFalse(event.google_connector_pending, "off: nothing marked")
        self.Sync._cron_sync()
        self.app.write({"on": True, "writes_allowed": True})
        self.Sync._cron_sync()
        self.assertEqual(self.google.calls, [], "nothing until a calendar is chosen")
        self.assertIn("Odoo is the master", self.app.description or "")
        self.assertIn(OPTIONAL_SCOPES[0], self.G._google_scopes_wanted(), "a sign-in asks for calendar creation")
        self.assertEqual(self.app.status, "ready", "the optional access is never required")

    def test_spec_replaced_by_a_module_keeps_the_native_parts(self):
        """An extension declaring its own calendar card (dict(super(), calendar={...})) wins on its keys; the
        connector's copy settings become an extra link and the scopes are merged."""
        real = self.replaced()
        if real:  # an extension replacing the card is installed: checked as it is
            self.G._google_sync_apps()
            self.assertEqual(real["optional_scopes"], OPTIONAL_SCOPES)
            self.assertEqual(set(real["write_scopes"]) & set(WRITE_SCOPES), set(WRITE_SCOPES))
            self.assertIn(("Copy to Google", "google_connector.action_google_calendar_settings"),
                          real["more_settings"])
            self.assertNotEqual(real["settings_action"], "google_connector.action_google_calendar_settings")
            self.assertEqual(self.app.action_open_settings(0)["res_model"], "google.calendar.settings")
            return
        original = GoogleConnector._google_app_specs

        def specs(this):
            return dict(original(this), calendar={
                "label": "Google Calendar", "module": "google_connector", "sequence": 30,
                "read_scopes": READ_SCOPES, "write_scopes": WRITE_SCOPES, "needs_account": True,
                "settings_action": "google_connector.action_google_contacts_settings",  # stands for its own
                "description": "Departures in a company calendar."})
        with patch.object(GoogleConnector, "_google_app_specs", specs):
            merged = self.G._google_merged_specs()["calendar"]
            self.assertEqual(merged["settings_action"], "google_connector.action_google_contacts_settings")
            self.assertEqual(merged["description"], "Departures in a company calendar.")
            self.assertEqual(merged["optional_scopes"], OPTIONAL_SCOPES)
            self.assertEqual(merged["more_settings"], [("Copy to Google",
                                                        "google_connector.action_google_calendar_settings")])
            self.G._google_sync_apps()
            card = next(c for c in self.env["google.connector.app"].google_card_data() if c["code"] == "calendar")
            self.assertEqual([m["label"] for m in card["more_settings"]], ["Copy to Google"])
            action = self.app.action_open_settings(0)
            self.assertEqual(action["res_model"], "google.calendar.settings")
            self.assertEqual(self.app.action_open_settings()["res_model"], "google.contacts.settings")
            self.assertFalse(self.app.action_open_settings(5))

    # ------------------------------------------------------------------ Odoo -> Google
    def test_odoo_changes_go_to_google(self):
        existing = self.event(name="Before")
        self.switch_on()
        self.assertEqual(self.Sync._gcal_known_calendars()[0], (CAL, "Team"))
        self.assertTrue(existing.google_connector_pending, "switched on: the events from before are marked")
        self.Sync.gcal_sync()
        self.google.calls.clear()
        event = self.event(name="Kickoff", location="Office", description="<p>Agenda</p>")
        self.assertTrue(event.google_connector_pending)
        self.assertTrue(self.triggered(), "the job runs within the minute")
        self.Sync.gcal_sync()
        post = self.google.ops("POST")
        self.assertEqual(len(post), 1)
        self.assertTrue(event.google_connector_event_id)
        self.assertEqual(event.google_connector_calendar_id, CAL)
        item = self.google.events[event.google_connector_event_id]
        self.assertEqual((item["summary"], item["location"], item["description"].strip()), ("Kickoff", "Office", "Agenda"))
        self.assertEqual(item["start"], {"dateTime": "2027-03-01T15:00:00Z"})
        self.assertFalse(event.google_connector_pending)
        self.assertEqual(event.google_connector_etag, item["etag"])
        self.assertTrue(existing.google_connector_event_id, "an event from before: sent too")
        # nothing changed: nothing sent
        self.google.calls.clear()
        self.Sync.gcal_sync()
        self.assertEqual(self.google.calls, [])
        # changed
        event.write({"name": "Kickoff (moved)", "start": datetime(2027, 3, 2, 15, 0),
                     "stop": datetime(2027, 3, 2, 16, 0)})
        self.Sync.gcal_sync()
        self.assertEqual(len(self.google.ops("PATCH")), 1)
        self.assertEqual(item["summary"], "Kickoff (moved)")
        self.assertEqual(item["start"], {"dateTime": "2027-03-02T15:00:00Z"})
        # a field that is not sent: nothing marked
        event.write({"alarm_ids": [(5, 0, 0)]})
        self.assertFalse(event.google_connector_pending)
        # archived: deleted in Google
        gid = event.google_connector_event_id
        event.active = False
        self.Sync.gcal_sync()
        self.assertEqual(self.google.events[gid]["status"], "cancelled")
        self.assertFalse(event.google_connector_event_id)
        # deleted in Odoo: deleted in Google
        gid = existing.google_connector_event_id
        existing.unlink()
        self.assertTrue(self.env["google.calendar.tombstone"].search([("google_event_id", "=", gid)]))
        self.Sync.gcal_sync()
        self.assertEqual(self.google.events[gid]["status"], "cancelled")
        self.assertFalse(self.env["google.calendar.tombstone"].search([]))

    def test_all_day_event(self):
        self.switch_on()
        event = self.event(name="Holiday", allday=True, start=datetime(2027, 4, 1, 8), stop=datetime(2027, 4, 2, 18))
        self.Sync.gcal_sync()
        item = self.google.events[event.google_connector_event_id]
        self.assertEqual((item["start"], item["end"]), ({"date": "2027-04-01"}, {"date": "2027-04-03"}),
                         "Google's end day is the day after")

    # ------------------------------------------------------------------ Google -> Odoo
    def test_writes_not_allowed_sends_nothing(self):
        self.switch_on(writes=False)
        event = self.event(name="Odoo only")
        self.assertFalse(event.google_connector_pending)
        self.Sync.gcal_sync()
        self.assertEqual(self.google.calls[1:], [], "only the calendar list was read (Load calendars)")

    def test_google_edit_overwritten_never_read_back(self):
        """Odoo is the master: an edit made in Google never comes into Odoo and is overwritten at the next send."""
        self.switch_on()
        event = self.event(name="Board meeting", location="Office")
        self.Sync.gcal_sync()
        gid = event.google_connector_event_id
        self.google.touch(gid, summary="Edited in Google", location="Elsewhere")
        self.Sync.gcal_sync()  # nothing to send, nothing read
        self.assertEqual((event.name, event.location), ("Board meeting", "Office"), "never read back")
        self.assertFalse(self.google.ops("GET")[1:], "Google's events are never read")
        event.description = "<p>Agenda</p>"
        self.Sync.gcal_sync()
        item = self.google.events[gid]
        self.assertEqual((item["summary"], item["location"]), ("Board meeting", "Office"), "Odoo's copy wins")
        self.assertEqual(self.Event.search_count([("google_connector_event_id", "=", gid)]), 1)
        # cancelled in Google: never archived in Odoo, made live again at the next send
        self.google.touch(gid, status="cancelled")
        event.name = "Board meeting (moved)"
        self.Sync.gcal_sync()
        self.assertTrue(event.active)
        self.assertEqual((item["status"], item["summary"]), ("confirmed", "Board meeting (moved)"))

    def test_deleted_in_google_made_again(self):
        self.switch_on()
        event = self.event(name="Purged")
        self.Sync.gcal_sync()
        del self.google.events[event.google_connector_event_id]
        event.name = "Purged (changed)"
        self.Sync.gcal_sync()
        self.assertTrue(event.active, "never archived in Odoo")
        self.assertEqual(len(self.google.ops("POST")), 2, "made again in Google")
        self.assertEqual(self.google.events[event.google_connector_event_id]["summary"], "Purged (changed)")

    def test_recurring_occurrences_not_duplicated(self):
        self.switch_on()
        # an Odoo recurrence: each occurrence one Google event, once
        self.event(name="Standup", recurrency=True, rrule_type="daily", interval=1, count=3, end_type="count")
        self.Sync.gcal_sync()
        self.Sync.gcal_sync()
        standups = self.Event.search([("name", "=", "Standup")])
        self.assertEqual(len(standups), 3)
        self.assertEqual(len(self.google.ops("POST")), 3)
        self.assertEqual(len(set(standups.mapped("google_connector_event_id"))), 3)

    def test_google_error_kept_for_the_card(self):
        self.switch_on()
        self.event(name="Something to send")
        with patch.object(type(self.Sync), "_gcal_push", side_effect=GoogleError("Google says no")):
            self.Sync._cron_sync()
        self.assertEqual(self.Sync._gcal_param("last_error"), "Google says no")
        card = next(c for c in self.env["google.connector.app"].google_card_data() if c["code"] == "calendar")
        self.assertEqual(card["error"], "Google says no")

    def test_create_calendar(self):
        self.app.write({"on": True, "writes_allowed": True})
        wizard = self.env["google.calendar.settings"].create({"new_calendar_name": "Company"})
        wizard.action_create_calendar()
        self.assertEqual(wizard.calendar_id, "new@group.calendar.google.com")

    # ------------------------------------------------------------------ the registry
    def test_sources_registry(self):
        self.app.write({"on": True, "writes_allowed": True})
        partner = self.env["res.partner"].create({"name": "Source record", "comment": "x"})

        def sources(this):
            return [{"key": "test", "label": "Test", "model": "res.partner",
                     "domain": [("id", "=", partner.id), ("active", "=", True)], "calendar_id": lambda: CAL,
                     "body": lambda rec: {"summary": rec.name, "start": {"date": "2027-05-01"},
                                          "end": {"date": "2027-05-02"}}}]
        with patch.object(type(self.env["google.calendar.source"]), "_google_calendar_sources", sources):
            stats = self.Sync.gcal_sync()
            self.assertEqual(stats["sources"]["test"]["created"], 1)
            link = self.env["google.calendar.link"].search([("res_id", "=", partner.id)])
            self.assertEqual(self.google.events[link.google_event_id]["summary"], "Source record")
            self.assertEqual(self.Sync.gcal_sync()["sources"]["test"], {"created": 0, "updated": 0, "deleted": 0,
                                                                       "failed": 0}, "unchanged: nothing sent")
            self.assertEqual(self.google.events[link.google_event_id]["extendedProperties"]["private"]["odoo_source"],
                             "test,res.partner,%s" % partner.id)
            self.Sync._gcal_set("id", CAL)
            self.Sync.gcal_sync()
            self.assertFalse(self.Event.search([("name", "=", "Source record")]), "never an Odoo event")
            partner.name = "Source renamed"
            self.assertEqual(self.Sync.gcal_sync()["sources"]["test"]["updated"], 1)
            self.assertEqual(self.google.events[link.google_event_id]["summary"], "Source renamed")
            partner.active = False
            self.assertEqual(self.Sync.gcal_sync()["sources"]["test"]["deleted"], 1)
            self.assertFalse(link.exists())
        self.assertNotIn("sources", self.Sync.gcal_sync(), "no source: nothing to do")

    def test_migration_removes_the_two_way_sync(self):
        """19.0.1.8.1: the 5-minute job and the two-way parameters go; a calendar chosen while the two-way sync
        was off is forgotten (nothing starts copying by itself), one chosen while it was on is kept."""
        import importlib.util
        from pathlib import Path
        path = Path(calendar_sync.__file__).parent.parent / "migrations" / "19.0.1.8.1" / "post-migrate.py"
        spec = importlib.util.spec_from_file_location("google_connector_1_8_1", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        ICP = self.env["ir.config_parameter"].sudo()

        def old_site(sync):
            cron = self.env["ir.cron"].create({
                "name": "Google connector: Calendar sync", "model_id": self.cron.model_id.id, "state": "code",
                "code": "model._cron_sync()", "interval_number": 5, "interval_type": "minutes"})
            self.env["ir.model.data"].create({"module": "google_connector", "name": "ir_cron_google_calendar_sync",
                                              "model": "ir.cron", "res_id": cron.id, "noupdate": True})
            for key, value in (("sync", sync), ("sync_token", "t9"), ("token_for", CAL), ("id", CAL),
                               ("last_stats", "(1 created)")):
                ICP.set_param("google_connector.calendar_" + key, value)
            return cron

        cron = old_site("1")
        migration.migrate(self.env.cr, "19.0.1.8.0")
        migration.migrate(self.env.cr, "19.0.1.8.0")  # twice: nothing more
        self.assertFalse(cron.exists())
        self.assertFalse(self.env.ref("google_connector.ir_cron_google_calendar_sync", raise_if_not_found=False))
        for key in ("sync", "sync_token", "token_for", "last_stats"):
            self.assertFalse(ICP.get_param("google_connector.calendar_" + key), key)
        self.assertEqual(self.Sync._gcal_calendar_id(), CAL, "the two-way sync was on: its calendar kept")
        self.assertTrue(self.cron.active, "the copy's own job stays")
        old_site("0")
        migration.migrate(self.env.cr, "19.0.1.8.0")
        self.assertFalse(self.Sync._gcal_calendar_id(), "it was off: nothing starts by itself")

    def test_constants(self):
        self.assertEqual(calendar_sync.parse_google_time("2027-01-05T10:00:00-06:00"), datetime(2027, 1, 5, 16, 0))
        self.assertEqual(calendar_sync.parse_google_time("2027-01-05T10:00:00.123Z"), datetime(2027, 1, 5, 10, 0))
        self.assertIsNone(calendar_sync.parse_google_time("nope"))
