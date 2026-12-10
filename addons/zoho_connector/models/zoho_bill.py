"""Zoho Books bills, kept in Odoo: a company's bills show on its record (the company feed, its Zoho Books vendor).

* **Synced:** each vendor contact with a Zoho Books vendor (``mtbg_zoho_vendor_id``) has its bills read from Zoho
  Books (GET bills?vendor_id=...), paged, and kept here by the bill's id: a new bill is added, a changed one updated.
  The hourly cron does every vendor; ``mtbg_sync_vendor`` does one (the company page can call it).
* **Read:** the company feed reads these copies, so the page works while Zoho is down (the last sync's copies show).
* **Errors:** a Zoho error is logged and the next run tries again; nothing is deleted here (a bill deleted in Zoho
  stays until it is removed from the list by hand).
"""
import logging

from odoo import api, fields, models

from ..services.client import Zoho, ZohoError

_logger = logging.getLogger(__name__)

PER_PAGE = 200
MAX_PAGES = 50


class MtbgZohoBill(models.Model):
    _name = 'mtbg.zoho.bill'
    _description = 'Zoho Books bill (a copy kept in Odoo)'
    _order = 'bill_date desc, id desc'
    _rec_name = 'number'

    zoho_id = fields.Char(string='Zoho Books bill', required=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Vendor', index=True, ondelete='cascade')
    number = fields.Char(string='Bill #')
    bill_date = fields.Date(string='Date')
    due_date = fields.Date(string='Due')
    status = fields.Char(string='Status')
    currency_code = fields.Char(string='Currency')
    total = fields.Float(string='Total', digits=(16, 2))
    balance = fields.Float(string='Balance', digits=(16, 2))
    synced_at = fields.Datetime(string='Synced', readonly=True)

    _sql_constraints = [('zoho_id_unique', 'unique(zoho_id)', 'A Zoho Books bill is kept once.')]

    @api.model
    def _mtbg_vals(self, partner, bill):
        return {
            'zoho_id': str(bill.get('bill_id') or ''),
            'partner_id': partner.id,
            'number': bill.get('bill_number') or '',
            'bill_date': bill.get('date') or False,
            'due_date': bill.get('due_date') or False,
            'status': bill.get('status') or '',
            'currency_code': bill.get('currency_code') or '',
            'total': float(bill.get('total') or 0),
            'balance': float(bill.get('balance') or 0),
            'synced_at': fields.Datetime.now(),
        }

    @api.model
    def mtbg_sync_vendor(self, partner):
        """Read the bills of one vendor from Zoho Books and keep them here. Returns how many were read; a Zoho error
        is raised to the caller (the cron logs it and goes on)."""
        vendor_id = partner.mtbg_zoho_vendor_id
        if not vendor_id:
            return 0
        books = Zoho(self.env, 'books')
        bills = self.sudo()
        read = 0
        for page in range(1, MAX_PAGES + 1):
            body = books.request('GET', 'bills', params={'vendor_id': vendor_id, 'page': page, 'per_page': PER_PAGE})
            for bill in body.get('bills') or []:
                if not bill.get('bill_id'):
                    continue
                vals = self._mtbg_vals(partner, bill)
                existing = bills.search([('zoho_id', '=', vals['zoho_id'])], limit=1)
                if existing:
                    existing.write(vals)
                else:
                    bills.create(vals)
                read += 1
            if not (body.get('page_context') or {}).get('has_more_page'):
                break
        return read

    @api.model
    def _cron_sync_bills(self):
        """Hourly: every vendor's bills (a Zoho error for one vendor is logged; the others go on)."""
        partners = self.env['res.partner'].sudo().search([('mtbg_zoho_vendor_id', '!=', False)])
        for partner in partners:
            try:
                self.mtbg_sync_vendor(partner)
            except ZohoError as error:
                _logger.warning("Zoho Books bills of %s not synced: %s", partner.display_name, error)
