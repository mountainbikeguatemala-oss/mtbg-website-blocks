"""A vendor's Zoho Books bills on its page (owner, 2026-12-16: "sync vendor bills on demand on each page for vendor").

The contact page's Bills section (record sections, area ``zoho_bills``, shown to administrators on a contact with a
Zoho Books vendor) shows the copies kept in Odoo; opening the page calls nothing (0.3.11, owner 2026-12-16: "we had 2
vendor bills in the last year"). **Load bills from Zoho** reads that vendor's bills now
(``mtbg.zoho.bill.mtbg_sync_vendor``, one call). A Zoho error shows in the section (the last copies still show).
Nothing reads bills in the background.
"""
import logging

from odoo import api, fields, models

from ..services.client import ZohoError

_logger = logging.getLogger(__name__)

AREA = 'zoho_bills'


class ResPartnerZohoBills(models.Model):
    _name = 'res.partner'
    _inherit = ['res.partner', 'mtbg.sections.mixin']

    mtbg_zoho_bills_synced_at = fields.Datetime(string='Bills Read', readonly=True, copy=False,
                                                help="When this vendor's bills were last read from Zoho Books.")
    mtbg_zoho_bills_error = fields.Char(string='Bills Error', readonly=True, copy=False)

    def _mtbg_zoho_bills_shown(self):
        self.ensure_one()
        return bool(self.mtbg_zoho_vendor_id) and self.env.user.has_group('base.group_system')

    def _mtbg_zoho_bills_refresh(self):
        """Read this vendor's bills from Zoho Books now. Returns the error text, or ''."""
        self.ensure_one()
        if not self._mtbg_zoho_bills_shown():
            return ''
        error = ''
        try:
            self.env['mtbg.zoho.bill'].sudo().mtbg_sync_vendor(self)
        except ZohoError as e:
            error = str(e)
            _logger.warning("Zoho Books bills of %s not read: %s", self.display_name, error)
        self.sudo().with_context(tracking_disable=True, mtbg_zoho_vendor_sync=True).write({
            'mtbg_zoho_bills_synced_at': fields.Datetime.now(), 'mtbg_zoho_bills_error': error})
        return error

    def action_mtbg_zoho_bills_refresh(self):
        """The section's button, Load bills from Zoho: read them now."""
        for partner in self:
            partner._mtbg_zoho_bills_refresh()
        return False

    def _mtbg_record_sections(self):
        sections = super()._mtbg_record_sections()
        if not self._mtbg_zoho_bills_shown():
            return sections
        _ = self.env._
        bills = self.env['mtbg.zoho.bill'].sudo().search([('partner_id', '=', self.id)])
        currencies = {}

        def money(amount, code):
            if code not in currencies:
                currencies[code] = self.env['res.currency'].sudo().with_context(active_test=False).search(
                    [('name', '=', code)], limit=1) if code else self.env.company.currency_id
            return self._mtbg_section_money(amount, currencies[code])

        levels = {'paid': 'success', 'overdue': 'danger', 'open': 'warning', 'partially_paid': 'warning',
                  'void': 'muted', 'draft': 'muted'}
        rows = [{'number': b.number or '', 'date': self._mtbg_section_date(b.bill_date),
                 'due': self._mtbg_section_date(b.due_date),
                 'status': {'text': (b.status or '').replace('_', ' ').capitalize(),
                            'level': levels.get(b.status, 'info')},
                 'total': money(b.total, b.currency_code), 'balance': money(b.balance, b.currency_code),
                 '_own': True} for b in bills]
        read = self.mtbg_zoho_bills_synced_at
        facts = [{'label': _("Loaded from Zoho Books"),
                  'value': fields.Datetime.context_timestamp(self, read).strftime('%Y-%m-%d %H:%M') if read
                  else _("Not loaded yet")}]
        if self.mtbg_zoho_bills_error:
            facts.append({'label': _("Zoho Books"), 'value': self.mtbg_zoho_bills_error, 'level': 'danger'})
        sections.append({'key': 'zoho_bills', 'title': _("Bills"), 'count': len(bills), 'area': AREA,
                         'sequence': 80, 'blocks': [
            {'type': 'facts', 'items': facts},
            {'type': 'table', 'columns': [
                {'key': 'number', 'label': _("Bill #")}, {'key': 'date', 'label': _("Date")},
                {'key': 'due', 'label': _("Due")}, {'key': 'status', 'label': _("Status"), 'kind': 'status'},
                {'key': 'total', 'label': _("Total"), 'kind': 'money'},
                {'key': 'balance', 'label': _("Balance"), 'kind': 'money'}],
             'rows': rows, 'summary': True, 'empty': _("No bills in Zoho Books.")},
            {'type': 'actions', 'items': [{'label': _("Load bills from Zoho"),
                                           'method': 'action_mtbg_zoho_bills_refresh', 'icon': 'fa-refresh'}]}]})
        return sections
