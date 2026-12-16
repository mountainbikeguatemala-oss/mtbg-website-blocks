"""External references: which Zoho record an Odoo record is, per app and kind. The business records carry no Zoho id;
the Zoho links keep theirs here.

    ref = env['mtbg.zoho.ref']._mtbg_find(departure, 'books', 'project')
    ref.zoho_id          # the project's id
    ref.zoho_parent_id   # its customer's (contact) id
    env['mtbg.zoho.ref']._mtbg_set(departure, 'books', 'project', zoho_id='…', zoho_parent_id='…')

Each extension using the connector keeps its own kinds here (e.g. books/project for a departure, books/vendor for a
vendor contact, shifts/time_entry for a time entry); the connector knows none of them.
"""
import logging
from datetime import datetime, timedelta

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import UserError

REF_STATES = [('waiting', 'Waiting'), ('done', 'Synced'), ('error', 'Error'), ('skipped', 'Skipped')]
SYSTEMS = [('books', 'Zoho Books'), ('expense', 'Zoho Expense'), ('shifts', 'Zoho Shifts'), ('crm', 'Zoho CRM (history)')]
RETRY_MAX_HOURS = 24  # an error is retried after 1, 2, 4… hours, at most a day apart (owner: no one has to press Retry)
# 0.3.13 (owner 2026-12-16): Zoho refusing the data (a 4xx that is not the login nor a limit: a contact of the wrong
# type, an amount over the balance...) gets the same answer every time: after RETRY_MAX_TRIES refusals in a row it is
# no longer tried by itself (parked: its next retry never comes) and its note says a person is needed; Retry (or the
# extension's own Send button) tries it again, counted from zero. Zoho not answering keeps its growing wait.
RETRY_MAX_TRIES = 6
PARKED_UNTIL = datetime(9999, 12, 31)  # the same "never by itself" as Zoho Books staff expenses' (0.7.27)


_logger = logging.getLogger(__name__)


class MtbgZohoRef(models.Model):
    _name = 'mtbg.zoho.ref'
    _description = 'Zoho reference'
    _order = 'write_date desc, id desc'
    _rec_name = 'name'

    system = fields.Selection(SYSTEMS, string='Zoho App', required=True, index=True)
    kind = fields.Char(required=True, index=True, help="What the Zoho record is (project, vendor, wage_expense...)")
    res_model = fields.Char(string='Odoo Model', required=True, index=True)
    res_id = fields.Many2oneReference(string='Odoo Record ID', model_field='res_model', required=True, index=True)
    name = fields.Char(help="The Odoo record's name when the reference was written")
    zoho_id = fields.Char(string='Zoho ID', index=True, copy=False)
    zoho_parent_id = fields.Char(string='Zoho Parent ID', copy=False,
                                 help="A second Zoho id the reference needs (a project's customer)")
    zoho_scope_id = fields.Char(string='Zoho Scope ID', copy=False, index='btree_not_null',
                                help="A third Zoho id the reference needs (an expense line's account)")
    state = fields.Selection(REF_STATES, default='waiting', required=True, index=True)
    error = fields.Char(copy=False)
    last_sync = fields.Datetime(string='Last Sync', copy=False)
    fingerprint = fields.Char(copy=False, help="A hash of what was sent last (sent again only when it changes)")
    retry_count = fields.Integer(string='Errors in a row', copy=False, readonly=True)
    retry_after = fields.Datetime(string='Next retry', copy=False, readonly=True,
                                  help="An error is tried again by itself from then (empty: on the next run)")
    zoho_url = fields.Char(string='Open in Zoho', compute='_compute_zoho_url')

    _ref_uniq = models.Constraint('UNIQUE(system, kind, res_model, res_id)',
                                  'An Odoo record has one Zoho reference of each kind.')

    def _compute_zoho_url(self):
        icp = self.env['ir.config_parameter'].sudo()
        accounts = icp.get_param('mtbg_tours.zoho_accounts_url') or 'https://accounts.zoho.com'
        domain = accounts.split('//')[-1].strip('/').removeprefix('accounts.') or 'zoho.com'
        books_org = icp.get_param('mtbg_tours.zoho_org_id') or ''
        paths = {('books', 'project'): 'projects', ('books', 'vendor'): 'contacts', ('books', 'wage_expense'): 'expenses',
                 ('books', 'vehicle_expense'): 'expenses', ('books', 'expense_out'): 'expenses'}
        for ref in self:
            path = paths.get((ref.system, ref.kind))
            # a vehicle expense's reference is one line of the Zoho expense: the page is the expense's
            zoho_id = ref.zoho_parent_id if ref.kind == 'vehicle_expense' else ref.zoho_id
            ref.zoho_url = f"https://books.{domain}/app/{books_org}#/{path}/{zoho_id}" if path and zoho_id else False

    # ------------------------------------------------------------------ API for the Zoho links
    @api.model
    def _mtbg_find(self, record, system, kind):
        """The reference of ``record`` (one record) for that app and kind, or an empty recordset."""
        if not record:
            return self.browse()
        return self.sudo().search([('system', '=', system), ('kind', '=', kind), ('res_model', '=', record._name),
                                   ('res_id', '=', record.id)], limit=1)

    @api.model
    def _mtbg_set(self, record, system, kind, **vals):
        """Create or update the reference; a ``done`` one gets its sync time. An error that is Zoho not answering
        (0.3.12) says it waits for Zoho; calls refused for now (the day's limit, a 429) keep it waiting."""
        ref = self._mtbg_find(record, system, kind)
        if vals.get('state') == 'error' and vals.get('error') and not self.env.context.get('mtbg_zoho_noted'):
            from ..services.client import limited, unavailable
            # 0.3.12: Zoho not answering is no error of the record's, for every extension that keeps its failures
            # here: while calls are refused (the day's limit, a 429) it waits, the next run sends it (nothing is
            # called while the limit lasts); Zoho down or not reachable keeps its growing wait (no call wasted on
            # every run). Either way its note says it waits for Zoho, not for a person.
            if limited(vals['error']):
                vals.update(state='waiting', error=self._mtbg_waiting_note(system, vals['error']))
            elif unavailable(vals['error']):
                vals['error'] = self._mtbg_waiting_note(system, vals['error'])
        if vals.get('state') == 'error':  # tried again by itself, later each time
            count = (ref.retry_count or 0) + 1
            vals.update(self._mtbg_backoff(system, count, vals.get('error') or ref.error))
        elif 'state' in vals:
            vals.update(retry_count=0, retry_after=False)
        if vals.get('state') == 'done':
            vals.setdefault('last_sync', fields.Datetime.now())
            vals.setdefault('error', False)
        vals.setdefault('name', (record.display_name or '')[:250])
        if ref:
            ref.write(vals)
            return ref
        return self.sudo().create(dict(vals, system=system, kind=kind, res_model=record._name, res_id=record.id))

    @api.model
    def _mtbg_set_failed(self, record, system, kind, error, **vals):
        """A send that failed (0.3.12, owner 2026-12-16: "the Zoho API call never stops the system from operating"):
        as ``_mtbg_set(state='error')``: calls refused for now (the day's limit, a 429) leave it waiting; Zoho down or
        not reachable is tried again after a growing wait, its note "Waiting for Zoho Books…"; anything else (Zoho
        refusing the data) is an error, tried again later each time."""
        from ..services.client import limited, unavailable
        noted = self.with_context(mtbg_zoho_noted=True)  # (the exception says it: its text is not looked at again)
        if limited(error):
            return noted._mtbg_set(record, system, kind, state='waiting',
                                   error=self._mtbg_waiting_note(system, error), **vals)
        if unavailable(error):
            return noted._mtbg_set(record, system, kind, state='error',
                                   error=self._mtbg_waiting_note(system, error), **vals)
        return noted._mtbg_set(record, system, kind, state='error', error=str(error)[:500], **vals)

    @api.model
    def _mtbg_backoff(self, system, count, error):
        """The retry values of the ``count``-th error in a row: the next try after 1, 2, 4… hours (at most a day);
        0.3.13: Zoho refusing the data ``RETRY_MAX_TRIES`` times in a row parks it for a person (Zoho not answering
        never does: it keeps its growing wait)."""
        from ..services.client import unavailable
        vals = {'retry_count': count,
                'retry_after': fields.Datetime.now() + timedelta(hours=min(2 ** (count - 1), RETRY_MAX_HOURS))}
        if count >= RETRY_MAX_TRIES and error and not unavailable(error):
            vals['retry_after'] = PARKED_UNTIL
            vals['error'] = self._mtbg_needs_person_note(system, count, error)
        return vals

    @api.model
    def _mtbg_needs_person_note(self, system, count, error):
        """The note of a reference parked after Zoho refused it ``count`` times in a row."""
        error = str(error)
        if error.startswith(_("Needs a person:")):
            return error[:500]
        label = dict(SYSTEMS).get(system) or 'Zoho'
        return _("Needs a person: %(app)s refused it %(count)s times in a row, so it is no longer sent by itself. "
                 "Fix the cause, then Retry. %(why)s", app=label, count=count, why=error)[:500]

    @api.model
    def _mtbg_waiting_note(self, system, error):
        """The note of a reference waiting for Zoho to answer again."""
        label = dict(SYSTEMS).get(system) or 'Zoho'
        return _("Waiting for %(app)s: sent by itself once it answers again (%(why)s).", app=label,
                 why=str(error)[:300])[:500]

    def _mtbg_failed(self, error):
        """``_mtbg_set_failed`` on these references themselves (one whose record is gone: a deletion to send)."""
        from ..services.client import limited, unavailable
        for ref in self:
            if limited(error):
                ref.write({'state': 'waiting', 'error': ref._mtbg_waiting_note(ref.system, error), 'retry_count': 0,
                           'retry_after': False})
                continue
            count = (ref.retry_count or 0) + 1
            text = ref._mtbg_waiting_note(ref.system, error) if unavailable(error) else str(error)[:500]
            ref.write(dict({'state': 'error', 'error': text}, **ref._mtbg_backoff(ref.system, count, text)))
        return self

    def _mtbg_note_waiting(self, error):
        """A run stopped (the day's calls used up): the waiting references it did not reach say why (their state and
        tries untouched; a note they have, e.g. "Writes allowed", kept)."""
        waiting = self.filtered(lambda r: r.state == 'waiting' and not r.error)
        for system in set(waiting.mapped('system')):
            waiting.filtered(lambda r: r.system == system).write({'error': self._mtbg_waiting_note(system, error)})
        return self

    @api.model
    def _mtbg_records(self, system, kind, model, zoho_id):
        """The Odoo records that are this Zoho record."""
        refs = self.sudo().search([('system', '=', system), ('kind', '=', kind), ('res_model', '=', model),
                                   ('zoho_id', '=', zoho_id)])
        return self.env[model].browse(refs.mapped('res_id')).exists()

    def _mtbg_lock(self):
        """This reference locked for this transaction (one send at a time: a run, the save's run and a button may
        meet), re-read after; False when another transaction holds it (it is sending: skip, never twice)."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute(f'SELECT id FROM "{self._table}" WHERE id = %s FOR UPDATE NOWAIT', [self.id])
        except psycopg2.errors.LockNotAvailable:
            _logger.info("Zoho reference %s is being sent by another run: skipped", self.id)
            return False
        self.invalidate_recordset()
        return True

    def _mtbg_retry_due(self):
        """The errors whose next retry has come (an error from before 0.3.7 has none: retried on the next run)."""
        now = fields.Datetime.now()
        return self.filtered(lambda r: r.state == 'error' and (not r.retry_after or r.retry_after <= now))

    def _mtbg_retry(self):
        """Try these references again now. Each extension retries its own kinds (it overrides this, handles its
        references and passes the others to super()); returns the references nobody knew how to retry."""
        return self

    def action_mtbg_retry_errors(self):
        """The References list's "Retry errors": the selected errors tried again now."""
        if not self._mtbg_zoho_manager():
            raise UserError(_("Only Zoho managers can retry Zoho errors."))
        errors = self.filtered(lambda r: r.state == 'error')
        errors.sudo().write({'retry_after': False, 'retry_count': 0})  # 0.3.13: a parked one counts from zero again
        errors.sudo()._mtbg_retry()
        return True

    @api.model
    def _mtbg_zoho_manager(self):
        """Whether the user may retry and open the sync's records: administrators; extensions add their managers."""
        return self.env.user.has_group('base.group_system')

    def action_mtbg_open_record(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': self.res_model, 'res_id': self.res_id, 'view_mode': 'form'}
