"""Google Contacts, brought by the connector itself (the "contacts" card): Odoo contacts copied to Google Contacts,
one way (Odoo -> Google: contacts are managed in Odoo), on the Google account of the card. Moved here from
cfd_google_contacts (19.0.1.1.4), same behaviour; that module keeps only the Google photos of its contacts and
moves its links and settings here (its 19.0.1.2.0 migration).

* Switched by the app's "Writes Allowed" (Settings › Google, or "Copy Odoo contacts to Google" here): only then does
  the connector ask Google for the contacts write access (a Reconnect); switched off, the connection is as before.
* Who: every active person (not a company) with an email address or a phone number, but those a module leaves out
  (``_google_contacts_excluded_ids()``: e.g. Communication Flows' blocked senders).
* What: name, email addresses, phone numbers, company and job title, and the photo (not one that came from Google:
  ``_google_contacts_photo_from_google(partner)``).
  Google's own extra addresses / numbers on a contact are kept; only what Odoo sent before is replaced.
* A label (Settings) marks them in Google. A contact already in Google with the same email / phone is updated and
  labelled, or left alone and not copied (Settings). Archived, deleted or no longer copied: the label is removed,
  nothing is ever deleted in Google; a contact deleted in Google is not made again.
* The first run starts from "Copy to Google" (the counts first): it switches the hourly job on and starts it in the
  background (never in the web request: a long copy would be cut off). The job sends what changed, at most the day's
  cap, and goes on where it stopped. Progress is committed after every batch, so a run that is cut off keeps the
  links of the contacts already written to Google; a run stops after RUN_SECONDS, the next one goes on."""
import base64
import hashlib
import json
import logging
import re
import time

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.modules import module as odoo_module

from .client import GoogleError

_logger = logging.getLogger(__name__)

PEOPLE = "https://people.googleapis.com/v1"
WRITE_SCOPES = ["https://www.googleapis.com/auth/contacts"]
PARAM = "google_connector.contacts_"
APP = "contacts"
BATCH = 200            # People API: at most 200 contacts per batch create / update / get
GROUP_BATCH = 1000     # contactGroups members:modify: at most 1000 per call
GOOGLE_LIMIT = 25000   # contacts per Google account
GOOGLE_MARGIN = 500    # room kept for the account's own new contacts
DEFAULT_PER_DAY = 2000
PHOTOS_PER_DAY = 200   # one call each
UPDATE_MASK = "names,emailAddresses,phoneNumbers,organizations"
RUN_SECONDS = 600      # one run stops cleanly after this (the next hourly run goes on)
PHOTO_COMMIT = 20      # photos sent between two commits


def digits(value):
    return re.sub(r"\D", "", value or "")


def norm_email(value):
    value = (value or "").strip().lower()
    return value if "@" in value else ""


class GoogleContactLink(models.Model):
    """One Odoo contact and its Google contact, per Google account: what was sent last."""

    _name = "google.contact.link"
    _description = "Google Contacts copy"
    _rec_name = "resource_name"

    account_id = fields.Many2one("google.connector.account", required=True, ondelete="cascade", index=True)
    partner_id = fields.Many2one("res.partner", ondelete="set null", index=True)
    resource_name = fields.Char(index=True, help="Google's id of the contact (people/...).")
    etag = fields.Char()
    state = fields.Selection([("linked", "Copied"), ("merged", "Copied (was in Google)"),
                              ("skipped", "In Google already (left alone)"), ("unlabeled", "Label removed"),
                              ("gone", "Deleted in Google")], required=True, default="linked")
    data_hash = fields.Char(help="What was sent last (changed: sent again).")
    photo_hash = fields.Char()
    sent_emails = fields.Text(help="The email addresses Odoo sent (JSON): only these are replaced next time.")
    sent_phones = fields.Text(help="The phone numbers' digits Odoo sent (JSON).")
    synced_at = fields.Datetime()

    _account_partner_unique = models.Constraint("UNIQUE(account_id, partner_id)",
                                                "One Google contact per Odoo contact and account.")


class GoogleContactsPush(models.AbstractModel):
    _name = "google.contacts.push"
    _description = "Odoo contacts to Google Contacts"

    # ------------------------------------------------------------------ settings
    @api.model
    def _param(self, key, default=False):
        return self.env["ir.config_parameter"].sudo().get_param(PARAM + key, default)

    @api.model
    def _set_param(self, key, value):
        self.env["ir.config_parameter"].sudo().set_param(PARAM + key, value)

    @api.model
    def _label_name(self):
        return (self._param("push_label") or "").strip() or self.env.company.name or "Odoo"

    @api.model
    def _merge(self):
        return self._param("push_match", "merge") != "skip"

    @api.model
    def _per_day(self):
        try:
            return max(1, int(self._param("push_per_day", DEFAULT_PER_DAY)))
        except (TypeError, ValueError):
            return DEFAULT_PER_DAY

    @api.model
    def _app(self):
        return self.env["google.connector"]._google_app(APP)

    @api.model
    def _on(self):
        """The copy may run: the app on with writes, its account connected with the write access."""
        app = self._app()
        if not (app and app.on and app.writes_allowed):
            return False
        account = app._google_account()
        return bool(account and account.state == "connected" and not account._google_has_scopes(WRITE_SCOPES))

    @api.model
    def _account(self):
        return self._app()._google_account()

    # ------------------------------------------------------------------ what Odoo sends
    @api.model
    def _google_contacts_excluded_ids(self):
        """The contacts never copied (ids): modules add theirs (e.g. blocked senders)."""
        return []

    @api.model
    def _google_contacts_photo_from_google(self, partner):
        """True when the contact's photo came from Google (never sent back): modules that fetch them say so."""
        return False

    @api.model
    def _partners(self):
        """The contacts copied: active people (not companies) with an email or a phone, not left out."""
        excluded = self._google_contacts_excluded_ids()
        return self.env["res.partner"].sudo().with_context(active_test=True).search([
            ("is_company", "=", False), ("name", "!=", False), ("id", "not in", excluded),
            "|", ("email", "!=", False), ("phone", "!=", False)])

    @api.model
    def _odoo_values(self, partner):
        emails = []
        for value in re.split(r"[,;\s]+", partner.email or ""):
            value = norm_email(value)
            if value and value not in emails:
                emails.append(value)
        phones = []
        for field in ("phone", "mobile"):
            value = partner[field] if field in partner._fields else ""
            if value and digits(value) and digits(value) not in [digits(p) for p in phones]:
                phones.append(value.strip())
        company = partner.parent_id.name if partner.parent_id else (partner.commercial_company_name or "")
        return {"name": partner.name.strip(), "emails": emails, "phones": phones,
                "company": company or "", "title": partner.function or ""}

    @staticmethod
    def _hash(values):
        return hashlib.sha1(json.dumps(values, sort_keys=True).encode()).hexdigest()

    @api.model
    def _photo(self, partner):
        """The contact's own photo (bytes) and its hash; none for a photo that came from Google."""
        if not partner.image_1920 or self._google_contacts_photo_from_google(partner):
            return None, False
        data = base64.b64decode(partner.image_1920)
        return data, hashlib.sha1(data).hexdigest()

    @staticmethod
    def _person(values, current=None, sent_emails=(), sent_phones=()):
        """The Google person for ``values``; ``current`` (the contact now in Google): its own extra addresses and
        numbers (never sent by Odoo) are kept, its company kept when Odoo has none."""
        current = current or {}
        emails = [{"value": e} for e in values["emails"]]
        mine = set(values["emails"]) | set(sent_emails)
        emails += [e for e in current.get("emailAddresses") or [] if norm_email(e.get("value")) not in mine]
        phones = [{"value": p} for p in values["phones"]]
        mine = {digits(p) for p in values["phones"]} | set(sent_phones)
        phones += [p for p in current.get("phoneNumbers") or []
                   if digits(p.get("canonicalForm") or p.get("value")) not in mine
                   and digits(p.get("value")) not in mine]
        person = {"names": [{"unstructuredName": values["name"]}], "emailAddresses": emails, "phoneNumbers": phones}
        if values["company"] or values["title"]:
            person["organizations"] = [{"name": values["company"], "title": values["title"]}]
        else:
            person["organizations"] = current.get("organizations") or []
        return person

    # ------------------------------------------------------------------ Google
    @api.model
    def _client(self):
        return self.env["google.connector"].client(APP, write=True, account=self._account())

    @api.model
    def _group(self, client, create=True):
        """The label's contact group (resourceName), made when missing."""
        name = self._label_name()
        token = None
        while True:
            page = client.get("%s/contactGroups" % PEOPLE, params=dict(pageSize=1000, **(
                {"pageToken": token} if token else {})))
            for group in page.get("contactGroups") or []:
                if group.get("groupType") == "USER_CONTACT_GROUP" and (group.get("name") or "") == name:
                    return group["resourceName"]
            token = page.get("nextPageToken")
            if not token:
                break
        if not create:
            return False
        return client.post("%s/contactGroups" % PEOPLE, json={"contactGroup": {"name": name}})["resourceName"]

    @api.model
    def _google_total(self, client):
        page = client.get("%s/people/me/connections" % PEOPLE, params={"personFields": "metadata", "pageSize": 1})
        return int(page.get("totalItems") or page.get("totalPeople") or 0)

    @api.model
    def _google_index(self, client):
        """The account's contacts by email and by phone digits: {("email"|"phone", value): resourceName}."""
        index = {}
        token = None
        while True:
            page = client.get("%s/people/me/connections" % PEOPLE, params=dict(
                personFields="emailAddresses,phoneNumbers", pageSize=1000, **({"pageToken": token} if token else {})))
            for person in page.get("connections") or []:
                for email in person.get("emailAddresses") or []:
                    if norm_email(email.get("value")):
                        index.setdefault(("email", norm_email(email.get("value"))), person["resourceName"])
                for phone in person.get("phoneNumbers") or []:
                    value = digits(phone.get("canonicalForm") or phone.get("value"))
                    if len(value) >= 8:
                        index.setdefault(("phone", value), person["resourceName"])
            token = page.get("nextPageToken")
            if not token:
                break
        return index

    @api.model
    def _batch_get(self, client, names):
        """{resourceName: person} of the contacts still in Google (a deleted one is missing)."""
        found = {}
        for start in range(0, len(names), BATCH):
            page = client.get("%s/people:batchGet" % PEOPLE, params={
                "resourceNames": names[start:start + BATCH],
                "personFields": "metadata,emailAddresses,phoneNumbers,organizations"})
            for response in page.get("responses") or []:
                person = response.get("person")
                if person and not (person.get("metadata") or {}).get("deleted"):
                    found[response.get("requestedResourceName") or person["resourceName"]] = person
        return found

    @api.model
    def _label(self, client, group, add=(), remove=()):
        add, remove = list(add), list(remove)
        for start in range(0, max(len(add), len(remove)), GROUP_BATCH):
            body = {"resourceNamesToAdd": add[start:start + GROUP_BATCH],
                    "resourceNamesToRemove": remove[start:start + GROUP_BATCH]}
            if body["resourceNamesToAdd"] or body["resourceNamesToRemove"]:
                client.post("%s/%s/members:modify" % (PEOPLE, group), json=body)

    # ------------------------------------------------------------------ the plan
    @api.model
    def _plan(self, index=None):
        """What a run does: {to_create: [partner], to_update: [(link, partner)], to_merge: [(partner, rn)],
        to_skip: [(partner, rn)], to_unlabel: [link], unchanged}. ``index`` (the account's contacts by email /
        phone) is needed to tell new contacts from those already in Google."""
        account = self._account()
        Link = self.env["google.contact.link"].sudo()
        links = {link.partner_id.id: link for link in Link.search([("account_id", "=", account.id)]) if link.partner_id}
        partners = self._partners()
        plan = {"to_create": [], "to_update": [], "to_merge": [], "to_skip": [], "to_unlabel": [], "unchanged": 0}
        wanted = set(partners.ids)
        for partner in partners:
            link = links.get(partner.id)
            if link and link.state in ("gone", "skipped"):
                continue
            if link and link.state in ("linked", "merged", "unlabeled"):
                values = self._odoo_values(partner)
                if link.state == "unlabeled" or link.data_hash != self._hash(values) \
                        or link.photo_hash != self._photo(partner)[1]:
                    plan["to_update"].append((link, partner))
                else:
                    plan["unchanged"] += 1
                continue
            match = None
            if index is not None:
                values = self._odoo_values(partner)
                keys = [("email", e) for e in values["emails"]] + [("phone", digits(p)) for p in values["phones"]]
                match = next((index[key] for key in keys if key in index), None)
            if match:
                plan["to_merge" if self._merge() else "to_skip"].append((partner, match))
            else:
                plan["to_create"].append(partner)
        plan["to_unlabel"] = Link.search([("account_id", "=", account.id), ("state", "in", ("linked", "merged")),
                                          "|", ("partner_id", "=", False), ("partner_id", "not in", list(wanted))])
        return plan

    @api.model
    def _counts(self, client):
        index = self._google_index(client)
        plan = self._plan(index)
        total = self._google_total(client)
        return {"google_total": total, "to_create": len(plan["to_create"]), "to_merge": len(plan["to_merge"]),
                "to_skip": len(plan["to_skip"]), "to_update": len(plan["to_update"]),
                "to_unlabel": len(plan["to_unlabel"]), "unchanged": plan["unchanged"],
                "after": total + len(plan["to_create"]), "per_day": self._per_day()}

    # ------------------------------------------------------------------ the run
    @api.model
    def _today_left(self):
        today = fields.Date.to_string(fields.Date.context_today(self))
        if self._param("push_day") != today:
            self._set_param("push_day", today)
            self._set_param("push_done", 0)
            self._set_param("push_photos", 0)
            self._set_param("push_today", "")
        return self._per_day() - int(self._param("push_done", 0) or 0)

    @api.model
    def _count_done(self, count, key="push_done"):
        self._set_param(key, int(self._param(key, 0) or 0) + count)

    @api.model
    def _today_stats(self):
        """Today's numbers so far ({created, updated, merged, ...}); none on a new day."""
        if self._param("push_day") != fields.Date.to_string(fields.Date.context_today(self)):
            return {}
        try:
            return json.loads(self._param("push_today") or "{}")
        except ValueError:
            return {}

    @api.model
    def _add_today(self, **counts):
        today = self._today_stats()
        for key, count in counts.items():
            today[key] = today.get(key, 0) + count
        self._set_param("push_today", json.dumps(today))

    @api.model
    def _checkpoint(self, processed, deadline):
        """After a batch: progress committed (not in tests, which forbid commits), so a run cut off later keeps what
        was written to Google. False once the run's time is up (the next run goes on)."""
        if not odoo_module.current_test:  # read at run time
            self.env["ir.cron"]._commit_progress(processed, remaining=0)
        return time.monotonic() < deadline

    @api.model
    def _run(self):
        """One run: labels removed, then updates, merges, new contacts, photos, within the day's cap (the rest the
        next run, where it stopped). Returns its numbers. Never deletes anything in Google."""
        stats = {"created": 0, "updated": 0, "merged": 0, "skipped": 0, "unlabeled": 0, "gone": 0, "photos": 0,
                 "left": 0, "stopped": "", "time_up": False}
        deadline = time.monotonic() + RUN_SECONDS
        if not self._on():
            stats["stopped"] = _("Copy to Google is off, or the Google account needs Reconnect.")
            return stats
        account = self._account()
        Connector = self.env["google.connector"]
        Link = self.env["google.contact.link"].sudo()
        with Connector.sync_log(APP, "copy to Google", account=account) as log:
            client = self._client()
            group = self._group(client)
            left = self._today_left()
            plan = self._plan()
            if plan["to_create"]:
                plan = self._plan(self._google_index(client))
            # archived, deleted, no longer copied: the label only
            if plan["to_unlabel"]:
                self._label(client, group, remove=plan["to_unlabel"].filtered("resource_name").mapped("resource_name"))
                plan["to_unlabel"].write({"state": "unlabeled", "synced_at": fields.Datetime.now()})
                stats["unlabeled"] = len(plan["to_unlabel"])
            # already in Google, left alone (Settings): remembered, not copied
            for partner, rn in plan["to_skip"]:
                Link.create({"account_id": account.id, "partner_id": partner.id, "resource_name": rn,
                             "state": "skipped", "synced_at": fields.Datetime.now()})
                stats["skipped"] += 1
            self._add_today(unlabeled=stats["unlabeled"], skipped=stats["skipped"])
            if not self._checkpoint(stats["unlabeled"] + stats["skipped"], deadline):
                stats["time_up"] = True
            # updates (changed in Odoo, or labelled again) and merges: Google's contact read first (fresh etag)
            updates = [(link, partner, link.resource_name) for link, partner in plan["to_update"]]
            work = []
            if not stats["time_up"]:
                merges = [(Link.create({"account_id": account.id, "partner_id": partner.id, "resource_name": rn,
                                        "state": "merged"}), partner, rn) for partner, rn in plan["to_merge"]]
                work = updates + merges
            while work and left > 0:
                chunk, work = work[:min(BATCH, left)], work[min(BATCH, left):]
                current = self._batch_get(client, [rn for _link, _partner, rn in chunk])
                contacts, relabel, by_rn = {}, [], {}
                for link, partner, rn in chunk:
                    if rn not in current:
                        link.write({"state": "gone", "synced_at": fields.Datetime.now()})
                        stats["gone"] += 1
                        continue
                    values = self._odoo_values(partner)
                    person = self._person(values, current[rn], json.loads(link.sent_emails or "[]"),
                                          json.loads(link.sent_phones or "[]"))
                    person["etag"] = current[rn].get("etag")
                    contacts[rn] = person
                    by_rn[rn] = (link, partner, values)
                    if link.state in ("unlabeled", "merged") or not link.data_hash:
                        relabel.append(rn)
                if contacts:
                    result = client.post("%s/people:batchUpdateContacts" % PEOPLE, json={
                        "contacts": contacts, "updateMask": UPDATE_MASK, "readMask": "metadata"})
                    results = result.get("updateResult") or {}
                    self._label(client, group, add=relabel)
                    done = {"merged": 0, "updated": 0}
                    for rn, (link, partner, values) in by_rn.items():
                        etag = ((results.get(rn) or {}).get("person") or {}).get("etag")
                        was = link.state
                        self._remember(link, partner, values, etag, state="merged" if was == "merged" else "linked")
                        done["merged" if was == "merged" else "updated"] += 1
                    stats["merged"] += done["merged"]
                    stats["updated"] += done["updated"]
                    self._add_today(**done)
                    self._count_done(len(contacts))
                left -= len(chunk)
                if not self._checkpoint(len(chunk), deadline):
                    stats["time_up"] = True
                    break
            # new contacts, with the label, while the account has room
            creates = plan["to_create"] if left > 0 and not stats["time_up"] else []
            if creates:
                room = GOOGLE_LIMIT - GOOGLE_MARGIN - self._google_total(client)
                if room < len(creates):
                    stats["stopped"] = _("The Google account is nearly full (%s contacts at most): new contacts wait.",
                                         GOOGLE_LIMIT)
                creates = creates[:max(0, min(room, left))]
            for start in range(0, len(creates), BATCH):
                if stats["time_up"]:
                    break
                chunk = creates[start:start + BATCH]
                values = [self._odoo_values(partner) for partner in chunk]
                people = []
                for item in values:
                    person = self._person(item)
                    person["memberships"] = [{"contactGroupMembership": {"contactGroupResourceName": group}}]
                    people.append({"contactPerson": person})
                result = client.post("%s/people:batchCreateContacts" % PEOPLE, json={
                    "contacts": people, "readMask": "metadata"})
                for partner, item, created in zip(chunk, values, result.get("createdPeople") or []):
                    person = created.get("person") or {}
                    if not person.get("resourceName"):
                        continue
                    link = Link.create({"account_id": account.id, "partner_id": partner.id,
                                        "resource_name": person["resourceName"]})
                    self._remember(link, partner, item, person.get("etag"), state="linked", photo=False)
                    stats["created"] += 1
                    self._add_today(created=1)
                self._count_done(len(chunk))
                left -= len(chunk)
                if not self._checkpoint(len(chunk), deadline):
                    stats["time_up"] = True
            if not stats["time_up"]:
                stats["photos"] = self._photos(client, deadline)
            remaining = self._plan()
            stats["left"] = len(remaining["to_update"]) + len(remaining["to_create"]) + len(remaining["to_unlabel"])
            log.note = json.dumps(stats)
            self._set_param("push_left", stats["left"])
        return stats

    @api.model
    def _remember(self, link, partner, values, etag, state, photo=True):
        vals = {"state": state, "etag": etag or link.etag, "data_hash": self._hash(values),
                "sent_emails": json.dumps(values["emails"]), "sent_phones": json.dumps([digits(p) for p in values["phones"]]),
                "synced_at": fields.Datetime.now()}
        if not photo:
            vals["photo_hash"] = False
        link.write(vals)

    @api.model
    def _photos(self, client, deadline=None):
        """The photos changed since last sent (one call each, a few hundred a day)."""
        deadline = deadline or time.monotonic() + RUN_SECONDS
        today_left = PHOTOS_PER_DAY - int(self._param("push_photos", 0) or 0)
        if today_left <= 0:
            return 0
        sent = 0
        links = self.env["google.contact.link"].sudo().search([
            ("account_id", "=", self._account().id), ("state", "in", ("linked", "merged")),
            ("partner_id", "!=", False), ("resource_name", "!=", False)])
        for link in links:
            if sent >= today_left:
                break
            data, digest = self._photo(link.partner_id)
            if not data or digest == link.photo_hash:
                continue
            try:
                client.patch("%s/%s:updateContactPhoto" % (PEOPLE, link.resource_name),
                             json={"photoBytes": base64.b64encode(data).decode()})
            except GoogleError as error:
                _logger.info("Google Contacts photo of %s: %s", link.partner_id.display_name, error)
            link.photo_hash = digest
            sent += 1
            if not sent % PHOTO_COMMIT:
                self._count_done(PHOTO_COMMIT, "push_photos")
                self._add_today(photos=PHOTO_COMMIT)
                if not self._checkpoint(PHOTO_COMMIT, deadline):
                    return sent
        self._count_done(sent % PHOTO_COMMIT, "push_photos")
        self._add_today(photos=sent % PHOTO_COMMIT)
        return sent

    @api.model
    def _cron_push(self):
        """Every hour (the job is off until switched on): what changed, once the first run was started."""
        if not self._param("push_started") or not self._on():
            return
        try:
            stats = self._run()
        except Exception as error:  # noqa: BLE001 - kept for the settings page; the batches done stay committed
            if isinstance(error, GoogleError):
                _logger.warning("Google Contacts copy: %s", error)
            else:
                _logger.exception("Google Contacts copy failed")
                if not odoo_module.current_test:
                    self.env.cr.rollback()  # only this batch: the ones before are committed
            self._set_param("push_last_run", fields.Datetime.to_string(fields.Datetime.now()))
            self._set_param("push_last_error", str(error) or error.__class__.__name__)
            return
        self._set_param("push_last_run", fields.Datetime.to_string(fields.Datetime.now()))
        self._set_param("push_last_error", stats["stopped"] or "")


class GoogleConnector(models.AbstractModel):
    _inherit = "google.connector"

    @api.model
    def _google_contacts_native(self):
        return {
            "label": "Google Contacts", "module": "google_connector", "sequence": 20,
            "read_scopes": [], "write_scopes": WRITE_SCOPES, "needs_account": True,
            "settings_action": "google_connector.action_google_contacts_settings",
            "settings_label": "Copy to Google",
            "description": "Odoo contacts copied to Google Contacts, one way (contacts are managed in Odoo): off "
                           "until switched on in its settings; nothing is ever deleted in Google.",
        }

    @api.model
    def _google_app_specs(self):
        specs = super()._google_app_specs()
        specs.setdefault(APP, self._google_contacts_native())
        return specs

    @api.model
    def _google_native_specs(self):
        return dict(super()._google_native_specs(), **{APP: self._google_contacts_native()})


class GoogleContactsSettings(models.TransientModel):
    """Settings › Google › Google Contacts: the copy to Google (switch, account, label, matches, cap), its counts,
    Copy to Google."""

    _name = "google.contacts.settings"
    _description = "Google Contacts settings"

    push = fields.Boolean(string="Copy Odoo contacts to Google",
                          help="Odoo's contacts (people with an email or a phone) are copied to Google Contacts and "
                               "kept up to date. Switching it on asks Google for the contacts access: Reconnect the "
                               "account once. Nothing is ever deleted in Google.")
    account_id = fields.Many2one("google.connector.account", string="Google account",
                                 domain=[("state", "=", "connected")],
                                 help="The Google account the contacts go to (empty: the first connected one).")
    label = fields.Char(string="Label in Google", help="The Google Contacts label the copied contacts get.")
    match = fields.Selection([("merge", "Update it and add the label"), ("skip", "Leave it alone (not copied)")],
                             string="A contact already in Google", required=True, default="merge",
                             help="A Google contact with the same email address or phone number.")
    per_day = fields.Integer(string="Contacts sent per day", help="At most this many a day; the rest the next day.")
    reconnect = fields.Boolean(compute="_compute_status")
    status = fields.Char(compute="_compute_status")
    started = fields.Boolean(compute="_compute_status")
    checked = fields.Boolean()
    google_total = fields.Integer(string="Contacts in Google now", readonly=True)
    to_create = fields.Integer(string="New in Google", readonly=True)
    to_merge = fields.Integer(string="Already in Google: updated + labelled", readonly=True)
    to_skip = fields.Integer(string="Already in Google: left alone", readonly=True)
    to_update = fields.Integer(string="Copied before: changed", readonly=True)
    to_unlabel = fields.Integer(string="Label removed (archived / no longer copied)", readonly=True)
    unchanged = fields.Integer(string="Copied, unchanged", readonly=True)
    after = fields.Integer(string="Contacts in Google after", readonly=True)
    days = fields.Integer(string="Days at the daily cap", readonly=True)
    too_many = fields.Boolean(readonly=True)
    result = fields.Text(readonly=True)
    # progress of the copy in the background (the hourly job), once started
    last_run = fields.Datetime(string="Last run", compute="_compute_progress")
    today_created = fields.Integer(string="Created today", compute="_compute_progress")
    today_updated = fields.Integer(string="Updated today", compute="_compute_progress",
                                   help="Copied before and changed, or already in Google (updated + labelled).")
    still_to_send = fields.Integer(string="Still to send", compute="_compute_progress",
                                   help="New, changed or to be labelled: the next runs, at most the daily number a "
                                        "day.")
    last_error = fields.Char(string="Last error", compute="_compute_progress")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        self.env["google.connector"]._google_sync_apps()  # the card's scopes / settings as this version declares them
        Push = self.env["google.contacts.push"]
        app = Push._app()
        values.update({"push": bool(app.on and app.writes_allowed), "account_id": app.account_id.id,
                       "label": Push._label_name(), "match": "skip" if not Push._merge() else "merge",
                       "per_day": Push._per_day()})
        return values

    @api.depends("push", "account_id")
    def _compute_status(self):
        Push = self.env["google.contacts.push"]
        app = Push._app()
        account = self.account_id or app._google_account()
        for wizard in self:
            wizard.started = bool(Push._param("push_started"))
            wizard.reconnect = bool(wizard.push and account and account._google_has_scopes(WRITE_SCOPES))
            if not wizard.push:
                wizard.status = _("Off: nothing is sent to Google.")
            elif not app.on:
                wizard.status = _("Switch the Google Contacts card on in Settings › Google.")
            elif not account:
                wizard.status = _("No Google account yet: Set up Google.")
            elif wizard.reconnect:
                wizard.status = _("Reconnect %s in Set up Google: it asks for the contacts access once.", account.email)
            else:
                wizard.status = _("Ready: %s.", account.email)

    def _compute_progress(self):
        Push = self.env["google.contacts.push"]
        today = Push._today_stats()
        for wizard in self:
            wizard.last_run = Push._param("push_last_run") or False
            wizard.today_created = today.get("created", 0)
            wizard.today_updated = today.get("updated", 0) + today.get("merged", 0)
            wizard.still_to_send = int(Push._param("push_left", 0) or 0)
            wizard.last_error = Push._param("push_last_error") or False

    def _save(self):
        self.ensure_one()
        Connector = self.env["google.connector"]
        Connector._check_admin()
        Connector._google_sync_apps()
        Push = self.env["google.contacts.push"]
        app = Push._app()
        vals = {}
        if bool(app.writes_allowed) != bool(self.push):
            vals["writes_allowed"] = self.push
        if self.push and not app.on:
            vals["on"] = True
        if app.account_id != self.account_id:
            vals["account_id"] = self.account_id.id
        if vals:
            app.write(vals)
        Push._set_param("push_label", (self.label or "").strip() or self.env.company.name or "Odoo")
        Push._set_param("push_match", self.match)
        Push._set_param("push_per_day", max(1, self.per_day or DEFAULT_PER_DAY))

    def action_save(self):
        self._save()
        return self._reopen()

    def action_check(self):
        """The counts, before anything is sent (reads Google only)."""
        self._save()
        Push = self.env["google.contacts.push"]
        if not Push._on():
            raise UserError(self.status)
        try:
            counts = Push._counts(Push._client())
        except GoogleError as error:
            raise UserError(str(error)) from error
        work = counts["to_create"] + counts["to_merge"] + counts["to_update"]
        self.write(dict({k: v for k, v in counts.items() if k != "per_day"}, checked=True,
                        days=-(-work // counts["per_day"]) if work else 0,
                        too_many=counts["after"] > GOOGLE_LIMIT - GOOGLE_MARGIN))
        return self._reopen()

    def action_start(self):
        """Copy to Google: the hourly job switched on and started in the background within a minute (never in this
        request: a long copy would be cut off and rolled back)."""
        self._save()
        Push = self.env["google.contacts.push"]
        if not self.checked and not self.started:
            raise UserError(_("Check the counts first."))
        if not Push._on():
            raise UserError(self.status)
        Push._set_param("push_started", "1")
        Push._set_param("push_last_error", "")
        if self.checked:
            Push._set_param("push_left", self.to_create + self.to_merge + self.to_update + self.to_unlabel)
        cron = self.env.ref("google_connector.ir_cron_google_contacts_push", raise_if_not_found=False)
        if cron:
            cron = cron.sudo()
            if not cron.active:
                cron.active = True
            cron._trigger()
        self.result = _("Copy started in the background: up to %s a day; this page shows progress.",
                        Push._per_day())
        return self._reopen()

    def action_stop(self):
        """Stop the copy (the hourly job off); what is in Google stays."""
        Push = self.env["google.contacts.push"]
        self.env["google.connector"]._check_admin()
        Push._set_param("push_started", "")
        cron = self.env.ref("google_connector.ir_cron_google_contacts_push", raise_if_not_found=False)
        if cron:
            cron.sudo().active = False
        return self._reopen()

    def action_reconnect(self):
        self._save()
        account = self.account_id or self.env["google.contacts.push"]._app()._google_account()
        return account.action_connect()

    def _reopen(self):
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "views": [(False, "form")], "target": "new", "name": _("Google Contacts")}
