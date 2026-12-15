"""Merge duplicates automatically (0.7.0, owner 2026-12-15: "need option to deduplicate or auto deduplicate for
contacts with same email or phone"; "When updating vendor employee with email for second contact they should merge
instantly and feed should be updated instantly with all communication from record #2").

* **The rule** (``merge_duplicates``, off until switched on): when a contact is created or its email or phone is
  written, every other ACTIVE contact with the same email (``email_normalized``) or the same phone (its digits; the
  last 10 of a US / Canadian number; numbers under 7 digits ignored) is merged into it at once, in the same
  transaction, by Odoo's own merge engine (``base.partner.merge.automatic.wizard._merge``): every link moves (the
  conversations and messages of the Communication Flows, calendar events, invoices, work orders, chatter,
  attachments, followers...). The contact being edited is kept; the other's details only fill its EMPTY fields (the
  contact merge rule: never blank out, every detail filled written in its chatter). What to match on is a site
  setting (``mtbg_tours_crm_rules.merge_match``: email, phone or both; on the rule's page).
* **Never merged, flagged as a Possible duplicate instead**: a company with a person, two people working for
  different companies, a contact of a user, contacts of different companies of the database (``company_id``), two
  contacts with two different emails, and anything Odoo's merge refuses. Addresses (invoice / delivery / other) are
  never looked at; a phone that is the person's company's own number is not a match.
* **Logged**: each merge in the Changes tab ("Merged #12 Russell Potts into #7 Russell Potts (same email ...): 1 email
  conversation, 3 messages...") and in the kept contact's chatter. A merge cannot be undone (the merged contact is
  deleted): the log line says so; the dry run lists what would be merged.
* **Deduplicate now** (the rule's button, and "Merge duplicates" on contacts picked in a list): every group of
  contacts matching by the same rules, a dry run first; the contact kept is the most complete (details filled, then
  with a company, then the oldest).
* **The Communication Flows** (without changing them): their conversations and messages move with Odoo's merge (their
  contact is a plain link); the counts and reply status they keep on the contact are refreshed with their own
  methods right after the merge.
"""
import logging
import re
from collections import defaultdict

import psycopg2
from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import email_normalize, mute_logger

from .contact_dedupe import KEY_FIELDS

_logger = logging.getLogger(__name__)

try:
    import phonenumbers
except ImportError:  # the digits alone then
    phonenumbers = None

MERGE_PARAM = 'mtbg_tours_crm_rules.merge_match'
MERGE_MATCHES = [('both', "Email or phone"), ('email', "Email"), ('phone', "Phone")]
MERGE_CODE = 'merge_duplicates'
PHONE_MIN = 7  # fewer digits: not a phone number to match on
PHONE_COLUMNS = ('phone', 'mobile')


def phone_key(value, country_code=None):
    """The phone number as compared: its digits (an international ``00`` dropped), a US / Canadian number its last
    10 digits, a number of another country its country code and national number; '' under 7 digits."""
    raw = str(value or '').strip()
    digits = re.sub(r'\D', '', raw)
    if raw.startswith('00'):
        digits, raw = digits[2:], '+' + digits[2:]
    if len(digits) < PHONE_MIN:
        return ''
    if phonenumbers:
        try:
            number = phonenumbers.parse(raw if raw.startswith('+') else digits, (country_code or '').upper() or None)
        except phonenumbers.NumberParseException:
            number = None
        if number is not None and phonenumbers.is_valid_number(number):
            national = str(number.national_number)
            return national[-10:] if number.country_code == 1 else '%s%s' % (number.country_code, national)
    if len(digits) == 11 and digits.startswith('1'):
        return digits[1:]
    return digits


def _plural(env, count, one, many):
    return (one if count == 1 else many) % count


class ResPartnerMerge(models.Model):
    _inherit = 'res.partner'

    # -- what to match on --------------------------------------------------------------------------------------

    @api.model
    def _mtbg_merge_match(self):
        value = self.env['ir.config_parameter'].sudo().get_param(MERGE_PARAM) or 'both'
        return value if value in dict(MERGE_MATCHES) else 'both'

    def _mtbg_merge_country(self):
        self.ensure_one()
        return self.country_id.code or self.commercial_partner_id.country_id.code or self.env.company.country_id.code

    def _mtbg_merge_phone_keys(self):
        """The phone keys of this contact (phone, mobile when the site has it), the company's own number aside."""
        self.ensure_one()
        country = self._mtbg_merge_country()
        keys = {phone_key(self[f], country) for f in PHONE_COLUMNS if f in self._fields and self[f]} - {''}
        company = self.parent_id
        if keys and company:  # the office line is not the person's
            keys -= {phone_key(company[f], country) for f in PHONE_COLUMNS if f in company._fields and company[f]}
        return keys

    def _mtbg_merge_keys(self, match=None):
        """{(reason, value)} this contact is matched by: ('email', normalised email), ('phone', phone key)."""
        self.ensure_one()
        match = match or self._mtbg_merge_match()
        keys = set()
        if match in ('both', 'email'):
            email = self.email_normalized or email_normalize(self.email or '')
            if email:
                keys.add(('email', email))
        if match in ('both', 'phone'):
            keys |= {('phone', k) for k in self._mtbg_merge_phone_keys()}
        return keys

    @api.model
    def _mtbg_merge_domain(self):
        """The contacts merging looks at: active contacts (no addresses)."""
        return [('active', '=', True), ('type', 'in', ('contact', False))]

    def _mtbg_merge_matches(self, match=None):
        """[(other, reason, value)]: the other active contacts with the same email or phone (each once, the email
        first)."""
        self.ensure_one()
        keys = self._mtbg_merge_keys(match)
        if not keys:
            return []
        Partner = self.sudo().with_context(active_test=True)
        Partner.flush_model()
        found = {}
        for reason, value in sorted(keys):  # email before phone
            if reason == 'email':
                others = Partner.search(self._mtbg_merge_domain() + [('email_normalized', '=', value),
                                                                    ('id', '!=', self.id)])
            else:
                columns = [c for c in PHONE_COLUMNS if c in self._fields and self._fields[c].store]
                where = ' OR '.join("right(regexp_replace(coalesce(%s, ''), '\\D', '', 'g'), %d) = %%s"
                                    % (c, PHONE_MIN) for c in columns)
                self.env.cr.execute("SELECT id FROM res_partner WHERE id != %%s AND (%s)" % where,
                                    [self.id] + [value[-PHONE_MIN:]] * len(columns))
                others = Partner.search(self._mtbg_merge_domain() + [('id', 'in', [r[0] for r in
                                                                                   self.env.cr.fetchall()])])
                others = others.filtered(lambda p: value in p._mtbg_merge_phone_keys())
            for other in others:
                found.setdefault(other, (reason, value))
        return [(other, reason, value) for other, (reason, value) in found.items()]

    # -- may they be merged ------------------------------------------------------------------------------------

    def _mtbg_merge_block(self, other):
        """Why this contact and ``other`` are never merged automatically ('' when they may be)."""
        self.ensure_one()
        _ = self.env._
        if self.is_company != other.is_company:
            return _("a company and a person are never merged")
        if self.parent_id and other.parent_id and self.parent_id != other.parent_id:
            return _("they work for different companies (%(one)s, %(two)s)", one=self.parent_id.display_name,
                     two=other.parent_id.display_name)
        if other.parent_id == self or self.parent_id == other:
            return _("one belongs to the other")
        if (self | other).sudo().with_context(active_test=False).user_ids:
            return _("one of them is a user's contact")
        if self.company_id and other.company_id and self.company_id != other.company_id:
            return _("they belong to different companies of this database (%(one)s, %(two)s)",
                     one=self.company_id.name, two=other.company_id.name)
        mine, theirs = self.email_normalized, other.email_normalized
        if mine and theirs and mine != theirs:
            return _("they have different emails (%(one)s, %(two)s)", one=mine, two=theirs)
        return ''

    # -- which one to keep (Deduplicate now) -------------------------------------------------------------------

    def _mtbg_merge_survivor(self):
        """The most complete of these: the most details filled, then with a company, then the oldest."""
        def key(partner):
            filled = sum(1 for f in KEY_FIELDS if f in partner._fields and partner[f])
            return (filled, bool(partner.parent_id), -(partner.create_date.timestamp() if partner.create_date
                                                       else 0), -partner.id)
        return max(self, key=key) if self else self

    @api.model
    def _mtbg_merge_groups(self, match=None, scope=None):
        """[(survivor, [(other, reason, value)])]: the groups of active contacts that share an email or a phone
        (two contacts sharing one, a third sharing another with one of them: one group); with ``scope`` (contact
        ids) only the groups with one of them."""
        match = match or self._mtbg_merge_match()
        Partner = self.sudo().with_context(active_test=True)
        domain = self._mtbg_merge_domain()
        has = []
        if match in ('both', 'email'):
            has.append([('email_normalized', '!=', False)])
        if match in ('both', 'phone'):
            has += [[(c, '!=', False)] for c in PHONE_COLUMNS if c in Partner._fields and Partner._fields[c].store]
        if not has:
            return []
        partners = Partner.search(domain + ['|'] * (len(has) - 1) + [leaf for leaves in has for leaf in leaves],
                                  order='id')
        keys = {p.id: p._mtbg_merge_keys(match) for p in partners}
        by_key = defaultdict(list)
        for pid, pkeys in keys.items():
            for k in pkeys:
                by_key[k].append(pid)
        parent = {}

        def find(x):
            while parent.get(x, x) != x:
                parent[x] = parent.get(parent[x], parent[x])
                x = parent[x]
            return x

        for ids in by_key.values():
            for other in ids[1:]:
                a, b = find(ids[0]), find(other)
                if a != b:
                    parent[b] = a
        members = defaultdict(list)
        for pid in keys:
            members[find(pid)].append(pid)
        scope = set(scope or [])
        groups = []
        for ids in members.values():
            if len(ids) < 2 or (scope and not scope & set(ids)):
                continue
            group = Partner.browse(ids)
            survivor = group._mtbg_merge_survivor()
            others = []
            for other in group - survivor:
                shared = sorted(keys[other.id] & keys[survivor.id]) or sorted(
                    k for oid in ids if oid != other.id for k in keys[other.id] & keys[oid])
                reason, value = shared[0]
                others.append((other, reason, value))
            groups.append((survivor, others))
        return groups

    # -- what moves ----------------------------------------------------------------------------------------------

    def _mtbg_merge_summary(self):
        """What this contact holds, in words ("1 email conversation, 3 messages, 2 chatter messages...")."""
        self.ensure_one()
        _ = self.env._
        env = self.env
        parts = []
        if 'omni.conversation' in env:
            groups = env['omni.conversation'].sudo()._read_group([('partner_id', '=', self.id)], ['channel'],
                                                                 ['__count'])
            for channel, count in groups:
                parts.append(_plural(env, count, _("%%s %s conversation") % (channel or _("unknown")),
                                     _("%%s %s conversations") % (channel or _("unknown"))))
            count = env['omni.message'].sudo().search_count([('partner_id', '=', self.id)])
            if count:
                parts.append(_plural(env, count, _("%s message"), _("%s messages")))
        count = env['mail.message'].sudo().search_count([('model', '=', 'res.partner'), ('res_id', '=', self.id),
                                                         ('message_type', '!=', 'user_notification')])
        if count:
            parts.append(_plural(env, count, _("%s chatter message"), _("%s chatter messages")))
        if 'calendar.event' in env:
            count = env['calendar.event'].sudo().with_context(active_test=False).search_count(
                [('partner_ids', 'in', self.id)])
            if count:
                parts.append(_plural(env, count, _("%s calendar event"), _("%s calendar events")))
        if 'account.move' in env:
            count = env['account.move'].sudo().search_count([('partner_id', '=', self.id)])
            if count:
                parts.append(_plural(env, count, _("%s invoice or bill"), _("%s invoices and bills")))
        links = self._mtbg_dedupe_links().get(self.id, 0)
        if links:
            parts.append(_plural(env, links, _("%s linked record in all"), _("%s linked records in all")))
        return ", ".join(parts) or _("no linked records")

    # -- the merge -----------------------------------------------------------------------------------------------

    def _mtbg_merge_into(self, survivor, run, reason, value, dry=False):
        """Merge this contact into ``survivor`` (or, when it may not be, flag them as a Possible duplicate): the
        change logged (a dry run: logged only)."""
        self.ensure_one()
        _ = self.env._
        Change = self.env['mtbg.crm.rule.change'].sudo()
        why = _("same email %s", value) if reason == 'email' else _("same phone %s", value)
        block = survivor._mtbg_merge_block(self)
        if block:
            return self._mtbg_merge_flag(survivor, run, reason, value, block, dry)
        summary = self._mtbg_merge_summary()
        line = _("Merged #%(old)s %(old_name)s into #%(new)s %(new_name)s (%(why)s): %(what)s. A merge cannot be "
                 "undone.", old=self.id, old_name=self.name or '', new=survivor.id, new_name=survivor.name or '',
                 why=why, what=summary)
        if dry:
            line = _("Would merge #%(old)s %(old_name)s into #%(new)s %(new_name)s (%(why)s): %(what)s.",
                     old=self.id, old_name=self.name or '', new=survivor.id, new_name=survivor.name or '', why=why,
                     what=summary)
            return Change.create(dict(Change._mtbg_base(run, survivor), kind='merge', note=line[:250],
                                      old_text='#%s %s' % (self.id, self.name or ''),
                                      new_text='#%s %s' % (survivor.id, survivor.name or '')))
        old_id, old_name = self.id, self.name or ''
        lost = self._mtbg_merge_lost(survivor)
        Wizard = self.env['base.partner.merge.automatic.wizard'].sudo().with_context(mtbg_crm_rule_running=True)
        try:
            with self.env.cr.savepoint():
                Wizard._merge((survivor | self).ids, survivor.sudo(), extra_checks=False)
        except (UserError, ValidationError) as error:
            return self._mtbg_merge_flag(survivor, run, reason, value, str(error), dry)
        self.env.invalidate_all()
        survivor = survivor.sudo().with_context(mtbg_crm_rule_running=True)
        survivor._mtbg_merge_clear_self_links()
        body = Markup('%s') % escape(line)
        if lost:
            body += Markup('<br/>') + escape(_("Not kept (this contact had its own): %s", ", ".join(lost)))
        survivor.message_post(body=body, subtype_xmlid='mail.mt_note')
        survivor._mtbg_merge_refresh_cfd()
        return Change.create(dict(Change._mtbg_base(run, survivor), kind='merge', note=line[:250],
                                  old_text='#%s %s' % (old_id, old_name),
                                  new_text='#%s %s' % (survivor.id, survivor.name or '')))

    def _mtbg_merge_lost(self, survivor):
        """The other contact's phone / email the survivor keeps its own of (written in the chatter, never lost)."""
        lost = []
        for name in ('email',) + PHONE_COLUMNS:
            if name in self._fields and self[name] and survivor[name] and self[name] != survivor[name]:
                lost.append('%s %s' % (self._fields[name]._description_string(self.env), self[name]))
        return lost

    def _mtbg_merge_flag(self, survivor, run, reason, value, why, dry=False):
        """Not merged: a Possible duplicate (once per pair) and the change logged with why."""
        Flag = self.env['mtbg.crm.duplicate'].sudo()
        Change = self.env['mtbg.crm.rule.change'].sudo()
        low, high = sorted((survivor.id, self.id))
        note = self.env._("Not merged with %(other)s: %(why)s", other=self.display_name, why=why)
        flag = Flag.search([('res_model', '=', 'res.partner'), ('res_id', '=', low), ('other_id', '=', high),
                            ('reason', '=', reason)], limit=1)
        if flag and flag.note == why:
            return Change
        ref = flag.id
        if not dry:
            first, second = self.browse([low, high])
            if flag:
                flag.note = why
            else:
                ref = Flag.create({'rule_id': run.rule_id.id, 'res_model': 'res.partner', 'res_id': low,
                                   'other_id': high, 'res_name': first.display_name,
                                   'other_name': second.display_name, 'reason': reason, 'value': value,
                                   'note': why}).id
        return Change._mtbg_log(run, survivor, 'duplicate', note=note[:250], ref_id=ref or 0)

    def _mtbg_merge_clear_self_links(self):
        """A link of the kept contact to the merged one now points to itself (e.g. a possible match): cleared."""
        self.ensure_one()
        values = {name: False for name, field in self._fields.items()
                  if field.type == 'many2one' and field.comodel_name == 'res.partner' and field.store
                  and not field.compute and not field.related and name not in ('parent_id', 'commercial_partner_id')
                  and self[name] == self}
        if values:
            self.write(values)

    def _mtbg_merge_refresh_cfd(self):
        """The figures the Communication Flows keep on the contact (its feed's counts, its reply status), refreshed
        with their own methods now that the conversations moved here. Never fails the merge."""
        self.ensure_one()
        partner = self.sudo()
        try:
            with self.env.cr.savepoint():
                if hasattr(partner, '_cfd_reply_refresh'):
                    partner._cfd_reply_refresh()
                if 'cfd.feed' in self.env and hasattr(partner, '_cfd_store_stats'):
                    partner._cfd_store_stats(self.env['cfd.feed'].sudo()._cfd_stats(partner))
        except Exception:  # noqa: BLE001 - only figures: the nightly jobs store them
            _logger.exception("Contacts & Leads: the Communication Flows' figures of contact %s not refreshed",
                              partner.id)

    # -- the list's "Merge duplicates" ----------------------------------------------------------------------------

    def action_mtbg_merge_duplicates(self):
        """The contacts picked (a list's Actions): a dry run of the groups of duplicates they are in, with a button to
        merge them."""
        rule = self.env['mtbg.crm.rule'].sudo().search([('code', '=', MERGE_CODE)], limit=1)
        if not rule:
            raise UserError(self.env._("The rule \"Merge duplicates automatically\" is not installed."))
        return rule.action_mtbg_dedupe_now(scope=self.ids)


class MtbgCrmRuleMerge(models.Model):
    _inherit = 'mtbg.crm.rule'

    merge_match = fields.Selection(MERGE_MATCHES, string='Merge by', compute='_compute_merge_match',
                                   inverse='_inverse_merge_match',
                                   help="Merge duplicates automatically: contacts with the same email, phone, or "
                                        "either (a setting of the site)")

    def _compute_merge_match(self):
        value = self.env['res.partner']._mtbg_merge_match()
        for rule in self:
            rule.merge_match = value

    def _inverse_merge_match(self):
        for rule in self.filtered(lambda r: r.code == MERGE_CODE and r.merge_match):
            if not self.env.user._mtbg_ui_manager():
                raise UserError(self.env._("Only managers change the Contact rules."))
            self.env['ir.config_parameter'].sudo().set_param(MERGE_PARAM, rule.merge_match)

    def _mtbg_crm_merge_duplicates(self, rule, records):
        """The rule's run: a contact created or written merges its duplicates into itself; a dry run or Deduplicate
        now (Run now) takes every group of duplicates (the scope's, from a list). Returns the changes logged."""
        run = self.env['mtbg.crm.rule.run'].sudo().browse(self.env.context.get('mtbg_crm_run_id'))
        dry = bool(self.env.context.get('mtbg_crm_dry'))
        Partner = self.env['res.partner'].sudo().with_context(mtbg_crm_rule_running=True)
        Change = self.env['mtbg.crm.rule.change'].sudo()
        changes = Change
        match = Partner._mtbg_merge_match()
        if run.trigger in ('created', 'changed', 'received'):
            checked = 0
            for record in records.sudo():
                if not record.exists() or not record.active or record.type not in ('contact', False):
                    continue
                checked += 1
                for other, reason, value in record._mtbg_merge_matches(match):
                    if other.exists():
                        changes |= other._mtbg_merge_into(record, run, reason, value, dry=dry)
        else:
            groups = Partner._mtbg_merge_groups(match, scope=run.merge_scope or None)
            checked = sum(1 + len(others) for _s, others in groups)
            for survivor, others in groups:
                for other, reason, value in others:
                    if other.exists() and survivor.exists():
                        changes |= other._mtbg_merge_into(survivor, run, reason, value, dry=dry)
        run.write({'checked': checked, 'matched': len(changes.filtered(lambda c: c.kind == 'merge')),
                   'changed': len(set(changes.mapped('res_id')))})
        return changes

    # -- Deduplicate now --------------------------------------------------------------------------------------------

    def action_mtbg_dedupe_now(self, scope=None):
        """Deduplicate now: a dry run of every group of duplicates (or of the contacts picked), opened with a button
        to merge them."""
        self.ensure_one()
        self._check_manager()
        if not self.ready:
            raise UserError(self.env._("This rule waits for its extension or its records' model."))
        run = self.with_context(mtbg_crm_merge_scope=scope or False)._mtbg_run(self.env['res.partner'], 'dry',
                                                                               dry=True)
        return run.action_mtbg_open()


class MtbgCrmRuleRunMerge(models.Model):
    _inherit = 'mtbg.crm.rule.run'

    merge_scope = fields.Json(readonly=True, help="Merge duplicates: the contacts picked (empty: every contact)")
    rule_code = fields.Char(related='rule_id.code')

    def action_mtbg_merge_now(self):
        """The dry run's "Merge these now": the same groups (as they are now) merged; the run opened."""
        self.ensure_one()
        rule = self.rule_id
        rule._check_manager()
        if rule.code != MERGE_CODE or not self.dry_run:
            raise UserError(self.env._("Only a dry run of \"Merge duplicates automatically\" merges from here."))
        run = rule.with_context(mtbg_crm_merge_scope=self.merge_scope or False)._mtbg_run(
            self.env['res.partner'], 'manual')
        return run.action_mtbg_open()


class MtbgCrmDuplicateMerge(models.Model):
    _inherit = 'mtbg.crm.duplicate'

    note = fields.Char(string='Why not merged', help="Merge duplicates automatically: why it left them to a person")


class MergePartnerOneByOne(models.TransientModel):
    _inherit = 'base.partner.merge.automatic.wizard'

    def _update_foreign_keys(self, src_partners, dst_partner):
        """Odoo moves the rows of a table with a unique key all at once, and deletes them all when one clashes with a
        row of the kept contact (e.g. an opt-out of another channel lost with the clashing one): here each row is
        moved first on its own, so only the rows that really clash are left to Odoo (deleted, as before)."""
        self.env.flush_all()
        cr = self.env.cr
        for table, column in self._get_fk_on('res_partner'):
            if 'base_partner_merge_' in table or not self._has_check_or_unique_constraint(table, column):
                continue
            cr.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema "
                       "AND table_name = %s AND column_name = 'id'", [table])
            if not cr.fetchone():
                continue
            cr.execute('SELECT id FROM "%s" WHERE "%s" IN %%s' % (table, column), [tuple(src_partners.ids)])
            for (row_id,) in cr.fetchall():
                try:
                    with mute_logger('odoo.sql_db'), cr.savepoint():
                        cr.execute('UPDATE "%s" SET "%s" = %%s WHERE id = %%s' % (table, column),
                                   [dst_partner.id, row_id])
                except psycopg2.Error:
                    continue
        return super()._update_foreign_keys(src_partners, dst_partner)
