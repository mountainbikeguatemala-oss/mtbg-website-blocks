"""The connector's Google Contacts card (moved from cfd_google_contacts, same behaviour, one way): Odoo contacts
copied to Google Contacts, with a fake People API: off changes nothing (scopes, connection, calls);
counts first; new contacts with the label; a contact already in Google updated + labelled (its own extras kept) or
left alone; changes sent again, unchanged not; archived = label removed, never a delete; the daily cap goes on the
next day; a contact deleted in Google is not made again; the 25,000 limit; who is copied. Copy to Google only starts
the job (Google is called from the job, not the request); batches commit outside tests only; the run's time budget;
a run cut off (links lost) merges again, never a duplicate."""
import base64
from unittest.mock import patch

from odoo.modules import module as odoo_module

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.google_connector.models import contacts as google_push
from odoo.addons.google_connector.models.contacts import GOOGLE_LIMIT, WRITE_SCOPES

READ_SCOPES = ["https://www.googleapis.com/auth/contacts.readonly"]  # granted earlier (e.g. for contact photos)

PEOPLE = "https://people.googleapis.com/v1"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")


class FakePeople:
    def __init__(self):
        self.calls = []
        self.people = {}   # resourceName -> person
        self.groups = {}   # resourceName -> {"name", "members": set()}
        self.next_id = 1
        self.extra_total = 0

    def _id(self, prefix):
        self.next_id += 1
        return "%s/%s" % (prefix, self.next_id)

    def add(self, **person):
        rn = self._id("people")
        self.people[rn] = dict(person, resourceName=rn, etag="e0")
        return rn

    def get(self, url, params=None):
        self.calls.append(("GET", url))
        params = params or {}
        if url.endswith("/contactGroups"):
            return {"contactGroups": [{"resourceName": rn, "name": g["name"], "groupType": "USER_CONTACT_GROUP"}
                                      for rn, g in self.groups.items()]}
        if url.endswith("/people/me/connections"):
            people = list(self.people.values())
            return {"connections": people, "totalItems": len(people) + self.extra_total}
        if url.endswith("/people:batchGet"):
            return {"responses": [{"requestedResourceName": rn, "person": self.people[rn]}
                                  for rn in params["resourceNames"] if rn in self.people]}
        raise AssertionError(url)

    def post(self, url, json=None):  # noqa: A002
        self.calls.append(("POST", url))
        if url.endswith("/contactGroups"):
            rn = self._id("contactGroups")
            self.groups[rn] = {"name": json["contactGroup"]["name"], "members": set()}
            return {"resourceName": rn}
        if url.endswith(":modify"):
            group = self.groups[url.split("/v1/")[1].rsplit("/members", 1)[0]]
            group["members"] |= set(json["resourceNamesToAdd"])
            group["members"] -= set(json["resourceNamesToRemove"])
            return {}
        if url.endswith("/people:batchCreateContacts"):
            created = []
            for item in json["contacts"]:
                person = dict(item["contactPerson"])
                rn = self.add(**{k: v for k, v in person.items() if k != "memberships"})
                for membership in person.get("memberships") or []:
                    self.groups[membership["contactGroupMembership"]["contactGroupResourceName"]]["members"].add(rn)
                created.append({"person": {"resourceName": rn, "etag": "e0"}})
            return {"createdPeople": created}
        if url.endswith("/people:batchUpdateContacts"):
            result = {}
            for rn, person in json["contacts"].items():
                assert person["etag"] == self.people[rn]["etag"], "a stale etag"
                self.people[rn].update({k: v for k, v in person.items() if k != "etag"})
                self.people[rn]["etag"] = "e%s" % (int(self.people[rn]["etag"][1:]) + 1)
                result[rn] = {"person": {"resourceName": rn, "etag": self.people[rn]["etag"]}}
            return {"updateResult": result}
        raise AssertionError(url)

    def patch(self, url, json=None):  # noqa: A002
        self.calls.append(("PATCH", url))
        return {}

    def delete(self, url, **kwargs):
        raise AssertionError("never a delete in Google: %s" % url)

    def members(self):
        return next(iter(self.groups.values()))["members"] if self.groups else set()


@tagged("post_install", "-at_install")
class TestGoogleContactsPush(TransactionCase):

    def setUp(self):
        super().setUp()
        self.account = self.env["google.connector.account"].create({
            "name": "ops@example.com", "email": "ops@example.com", "state": "connected", "refresh_token": "r",
            "access_token": "a", "token_expiry": 9999999999, "granted_scopes": " ".join(READ_SCOPES)})
        self.app = self.env["google.connector"]._google_app("contacts")
        # the read access other modules add to the card (e.g. contact photos), granted earlier
        self.read_scopes = sorted(set(READ_SCOPES + (self.app.read_scopes or "").split()))
        self.account.granted_scopes = " ".join(self.read_scopes)
        self.app.write({"on": True})
        self.google = FakePeople()
        connector = type(self.env["google.connector"])
        patcher = patch.object(connector, "client", lambda _self, code, write=False, account=None: self.google)
        patcher.start()
        self.addCleanup(patcher.stop)
        Partner = self.env["res.partner"]
        # only these people in the test: every other contact archived
        Partner.search([("is_company", "=", False)]).filtered(lambda p: not p.user_ids).write({"active": False})
        self.env.ref("base.partner_admin").email = False
        self.env.ref("base.partner_admin").phone = False
        self.company = Partner.create({"name": "Hotel Lago", "is_company": True, "email": "info@lago.com"})
        self.ana = Partner.create({"name": "Ana Pérez", "email": "ana@gmail.com", "phone": "+502 5555 1234"})
        self.luis = Partner.create({"name": "Luis Gómez", "phone": "+502 4444 9999", "parent_id": self.company.id,
                                    "function": "Manager"})
        self.nothing = Partner.create({"name": "No Address"})
        self.spam = Partner.create({"name": "Spam", "email": "spam@x.com"})
        self.Push = self.env["google.contacts.push"]
        excluded = patch.object(type(self.Push), "_google_contacts_excluded_ids",
                                lambda _self: [self.spam.id])  # a module leaving a contact out (blocked senders)
        excluded.start()
        self.addCleanup(excluded.stop)

    def switch_on(self):
        self.app.write({"writes_allowed": True})
        self.account.granted_scopes = " ".join(self.read_scopes + WRITE_SCOPES)

    def wizard(self, **values):
        return self.env["google.contacts.settings"].create(values)

    def start(self, wizard):
        """Copy to Google, then the job's run (in the background on a real server)."""
        wizard.action_start()
        self.Push._cron_push()
        wizard.invalidate_recordset()

    # ------------------------------------------------------------------ off
    def test_off_changes_nothing(self):
        self.assertEqual(self.app._google_scopes(), self.app.read_scopes.split() if self.app.read_scopes else [],
                         "no write access asked while it is off")
        self.assertEqual(self.app.status, "ready", "the read-only connection stays as it is")
        self.assertEqual(self.env["google.connector"].missing_scopes(), [], "no Reconnect asked")
        wizard = self.wizard()
        self.assertFalse(wizard.push)
        wizard.action_save()
        self.assertFalse(self.app.writes_allowed)
        self.assertEqual(self.account.granted_scopes, " ".join(self.read_scopes))
        self.assertTrue(self.Push._run()["stopped"])
        self.Push._cron_push()
        self.assertEqual(self.google.calls, [])
        self.assertFalse(self.env["google.contact.link"].search([]))
        self.assertFalse(self.env.ref("google_connector.ir_cron_google_contacts_push").active, "the job ships off")

    def test_switching_on_asks_for_reconnect(self):
        self.app.write_scopes = False  # a row from before 1.1.0 (the card not refreshed yet)
        wizard = self.wizard(push=True)
        wizard.action_save()
        self.assertTrue(self.app.writes_allowed)
        self.assertEqual(self.app.status, "missing")
        self.assertTrue(wizard.reconnect)
        self.assertIn(WRITE_SCOPES[0], self.env["google.connector"]._google_scopes_wanted(), "Reconnect asks for it")
        self.assertFalse(self.Push._on())
        self.Push._cron_push()
        self.assertEqual(self.google.calls, [])

    # ------------------------------------------------------------------ the copy
    def test_count_then_copy(self):
        self.switch_on()
        mine = self.google.add(names=[{"unstructuredName": "Ana P"}],
                               emailAddresses=[{"value": "ANA@gmail.com"}, {"value": "ana.work@x.com"}],
                               phoneNumbers=[{"value": "1234"}], organizations=[{"name": "Own"}])
        wizard = self.wizard(push=True, label="Our Riders")
        wizard.action_check()
        self.assertEqual((wizard.to_create, wizard.to_merge, wizard.to_skip, wizard.google_total, wizard.after),
                         (1, 1, 0, 1, 2), "Luis new, Ana in Google already; no company, no blocked, no empty one")
        self.assertFalse(any(m == "POST" for m, _url in self.google.calls), "counting writes nothing")
        self.start(wizard)
        self.assertTrue(self.env.ref("google_connector.ir_cron_google_contacts_push").active)
        ana = self.google.people[mine]
        self.assertEqual(ana["names"], [{"unstructuredName": "Ana Pérez"}])
        self.assertEqual([e["value"] for e in ana["emailAddresses"]], ["ana@gmail.com", "ana.work@x.com"],
                         "Google's own extra address kept")
        self.assertEqual([p["value"] for p in ana["phoneNumbers"]], ["+502 5555 1234", "1234"])
        self.assertEqual(ana["organizations"], [{"name": "Own"}], "no company in Odoo: Google's kept")
        luis = next(p for p in self.google.people.values() if p["names"][0]["unstructuredName"] == "Luis Gómez")
        self.assertEqual(luis["organizations"], [{"name": "Hotel Lago", "title": "Manager"}])
        self.assertEqual(self.google.members(), {mine, luis["resourceName"]})
        self.assertEqual([g["name"] for g in self.google.groups.values()], ["Our Riders"])
        names = {p["names"][0]["unstructuredName"] for p in self.google.people.values()}
        self.assertNotIn("Hotel Lago", names)
        self.assertNotIn("Spam", names)
        self.assertNotIn("No Address", names)
        # nothing changed: nothing sent; a change: sent again (only what Odoo sent replaced)
        self.google.calls.clear()
        self.Push._run()
        self.assertFalse([u for m, u in self.google.calls if "batchUpdate" in u or "batchCreate" in u])
        self.ana.email = "ana.new@gmail.com"
        self.Push._run()
        self.assertEqual([e["value"] for e in self.google.people[mine]["emailAddresses"]],
                         ["ana.new@gmail.com", "ana.work@x.com"])
        # archived: the label goes, the contact stays (never a delete)
        self.luis.active = False
        stats = self.Push._run()
        self.assertEqual(stats["unlabeled"], 1)
        self.assertIn(luis["resourceName"], self.google.people)
        self.assertEqual(self.google.members(), {mine})
        # back: labelled again
        self.luis.active = True
        self.Push._run()
        self.assertEqual(self.google.members(), {mine, luis["resourceName"]})

    def test_leave_alone(self):
        self.switch_on()
        mine = self.google.add(names=[{"unstructuredName": "Ana P"}], emailAddresses=[{"value": "ana@gmail.com"}])
        wizard = self.wizard(push=True, match="skip")
        wizard.action_check()
        self.assertEqual((wizard.to_create, wizard.to_merge, wizard.to_skip), (1, 0, 1))
        self.start(wizard)
        self.assertEqual(self.google.people[mine]["names"], [{"unstructuredName": "Ana P"}], "left alone")
        self.assertNotIn(mine, self.google.members())
        self.assertEqual(len(self.google.people), 2, "no copy of Ana")
        link = self.env["google.contact.link"].search([("partner_id", "=", self.ana.id)])
        self.assertEqual(link.state, "skipped")

    def test_daily_cap_goes_on_next_day(self):
        self.switch_on()
        wizard = self.wizard(push=True, per_day=1)
        wizard.action_check()
        self.assertEqual(wizard.days, 2)
        self.start(wizard)
        self.assertEqual(len(self.google.people), 1)
        self.Push._run()
        self.assertEqual(len(self.google.people), 1, "the day's cap reached")
        self.Push._set_param("push_day", "2000-01-01")
        self.Push._cron_push()
        self.assertEqual(len(self.google.people), 2, "the next day: where it stopped")

    def test_deleted_in_google_not_made_again(self):
        self.switch_on()
        self.wizard(push=True).action_check()
        self.start(self.wizard(push=True, checked=True))
        link = self.env["google.contact.link"].search([("partner_id", "=", self.ana.id)])
        del self.google.people[link.resource_name]
        self.ana.name = "Ana María Pérez"
        self.Push._run()
        self.assertEqual(link.state, "gone")
        self.Push._run()
        self.assertFalse([p for p in self.google.people.values() if "Ana" in p["names"][0]["unstructuredName"]])

    def test_google_limit(self):
        self.switch_on()
        self.google.extra_total = GOOGLE_LIMIT - 500
        wizard = self.wizard(push=True)
        wizard.action_check()
        self.assertTrue(wizard.too_many)
        self.start(wizard)
        self.assertFalse(self.google.people, "no new contact past the limit")
        self.assertIn("nearly full", wizard.last_error)

    # ------------------------------------------------------------------ in the background
    def test_start_runs_in_background(self):
        self.switch_on()
        self.google.add(names=[{"unstructuredName": "Ana P"}], emailAddresses=[{"value": "ana@gmail.com"}])
        cron = self.env.ref("google_connector.ir_cron_google_contacts_push")
        wizard = self.wizard(push=True)
        wizard.action_check()
        self.google.calls.clear()
        with patch.object(type(self.Push), "_run", side_effect=AssertionError("never in the request")):
            wizard.action_start()
        self.assertEqual(self.google.calls, [], "Copy to Google calls Google from the job only")
        self.assertTrue(cron.active)
        self.assertTrue(self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)]), "the job starts soon")
        self.assertIn("background", wizard.result)
        self.assertFalse(self.env["google.contact.link"].search([]))
        self.assertTrue(wizard.started)
        self.assertEqual(wizard.still_to_send, 2)
        # the job's run copies; the page shows its progress
        self.Push._cron_push()
        wizard.invalidate_recordset()
        self.assertEqual(len(self.google.people), 2)
        self.assertEqual((wizard.today_created, wizard.today_updated, wizard.still_to_send), (1, 1, 0))
        self.assertTrue(wizard.last_run)
        self.assertFalse(wizard.last_error)
        # a Google error is shown on the page
        self.ana.name = "Ana María Pérez"
        with patch.object(type(self.Push), "_group", side_effect=google_push.GoogleError("Google says no")):
            self.Push._cron_push()
        wizard.invalidate_recordset()
        self.assertIn("Google says no", wizard.last_error)
        wizard.action_stop()
        self.assertFalse(cron.active)

    def test_start_needs_counts_and_access(self):
        wizard = self.wizard(push=True)
        with self.assertRaises(UserError):
            wizard.action_start()
        self.switch_on()
        with self.assertRaises(UserError):
            self.wizard(push=True).action_start()  # not counted
        self.assertFalse(self.Push._param("push_started"))

    def test_batch_commit_only_outside_tests(self):
        self.switch_on()
        self.Push._set_param("push_started", "1")
        cron = type(self.env["ir.cron"])
        with patch.object(cron, "_commit_progress", autospec=True, return_value=1.0) as commit:
            self.Push._run()
            self.assertFalse(commit.called, "no commit while testing")
            self.assertEqual(len(self.google.people), 2)
            self.ana.name = "Ana María Pérez"
            with patch.object(odoo_module, "current_test", False):
                self.Push._run()
            self.assertTrue(commit.called, "a commit after every batch on a real run")

    def test_time_budget(self):
        self.switch_on()
        self.google.add(names=[{"unstructuredName": "Ana P"}], emailAddresses=[{"value": "ana@gmail.com"}])
        with patch.object(google_push, "RUN_SECONDS", -1):
            stats = self.Push._run()
        self.assertTrue(stats["time_up"])
        self.assertEqual(len(self.google.people), 1, "the time is up: nothing more this run")
        self.assertGreater(stats["left"], 0)
        stats = self.Push._run()
        self.assertFalse(stats["time_up"])
        self.assertEqual((stats["merged"], stats["created"], stats["left"]), (1, 1, 0), "the next run goes on")

    def test_cut_off_run_not_duplicated(self):
        """A run cut off after Google created the contacts but before Odoo kept the links (rolled back): the next
        run finds them by email / phone and merges them, never a second copy."""
        self.switch_on()
        self.Push._run()
        self.assertEqual(len(self.google.people), 2)
        Link = self.env["google.contact.link"]
        Link.search([]).unlink()  # the links lost
        self.Push._set_param("push_done", 0)
        wizard = self.wizard(push=True)
        wizard.action_check()
        self.assertEqual((wizard.to_create, wizard.to_merge), (0, 2), "both found in Google by email / phone")
        stats = self.Push._run()
        self.assertEqual((stats["created"], stats["merged"]), (0, 2))
        self.assertEqual(len(self.google.people), 2, "no duplicate in Google")
        self.assertEqual(set(Link.search([]).mapped("state")), {"merged"})
        self.assertEqual(self.google.members(), set(self.google.people))

    def test_card_is_the_connectors_own(self):
        """The card comes with the connector: its settings are the copy's, its access the contacts write."""
        self.assertEqual(self.app.module, "google_connector")
        self.assertEqual(self.app.settings_action, "google_connector.action_google_contacts_settings")
        self.assertEqual(self.app.write_scopes, " ".join(WRITE_SCOPES))
        action = self.app.action_open_settings()
        self.assertEqual(action["res_model"], "google.contacts.settings")

    def test_photo_from_google_never_sent_back(self):
        self.switch_on()
        self.ana.image_1920 = base64.b64encode(PNG)
        with patch.object(type(self.Push), "_google_contacts_photo_from_google", lambda _self, partner: True):
            self.assertEqual(self.Push._photo(self.ana), (None, False))
        self.assertTrue(self.Push._photo(self.ana)[0])
