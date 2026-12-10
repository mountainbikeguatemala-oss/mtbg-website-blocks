from unittest import mock

from odoo.tests import TransactionCase, tagged

from odoo.addons.zoho_connector.services.client import ZohoError


class FakeBooks:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def request(self, method, path, params=None, **kwargs):
        self.calls.append((method, path, dict(params or {})))
        return self.pages.pop(0)


@tagged('post_install', '-at_install')
class TestZohoBill(TransactionCase):

    def setUp(self):
        super().setUp()
        self.vendor = self.env['res.partner'].create({'name': 'Vendor Co', 'is_company': True,
                                                      'mtbg_zoho_vendor_id': 'V1'})

    def test_sync_keeps_each_bill_once(self):
        pages = [
            {'bills': [{'bill_id': 'B1', 'bill_number': 'BILL-1', 'date': '2026-12-01', 'total': 100, 'balance': 100,
                        'status': 'open', 'currency_code': 'GTQ'}],
             'page_context': {'has_more_page': True}},
            {'bills': [{'bill_id': 'B2', 'bill_number': 'BILL-2', 'date': '2026-12-02', 'total': 50, 'balance': 0,
                        'status': 'paid', 'currency_code': 'GTQ'}],
             'page_context': {'has_more_page': False}},
        ]
        fake = FakeBooks(pages)
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            self.assertEqual(self.env['mtbg.zoho.bill'].mtbg_sync_vendor(self.vendor), 2)
        self.assertEqual([c[2]['page'] for c in fake.calls], [1, 2])
        self.assertTrue(all(c[2]['vendor_id'] == 'V1' for c in fake.calls))
        bills = self.env['mtbg.zoho.bill'].search([('partner_id', '=', self.vendor.id)])
        self.assertEqual(sorted(bills.mapped('number')), ['BILL-1', 'BILL-2'])
        # a second sync changes the balance, adds no copy
        fake = FakeBooks([{'bills': [{'bill_id': 'B1', 'bill_number': 'BILL-1', 'total': 100, 'balance': 0,
                                      'status': 'paid'}], 'page_context': {'has_more_page': False}}])
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            self.env['mtbg.zoho.bill'].mtbg_sync_vendor(self.vendor)
        self.assertEqual(self.env['mtbg.zoho.bill'].search_count([('zoho_id', '=', 'B1')]), 1)
        self.assertEqual(self.env['mtbg.zoho.bill'].search([('zoho_id', '=', 'B1')]).balance, 0)

    def test_no_vendor_id_reads_nothing(self):
        plain = self.env['res.partner'].create({'name': 'Not a vendor'})
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho') as zoho:
            self.assertEqual(self.env['mtbg.zoho.bill'].mtbg_sync_vendor(plain), 0)
        zoho.assert_not_called()

    def test_cron_goes_on_after_a_zoho_error(self):
        other = self.env['res.partner'].create({'name': 'Other Co', 'is_company': True,
                                                'mtbg_zoho_vendor_id': 'V2'})
        calls = []

        def fake_sync(partner):
            calls.append(partner.id)
            if partner == self.vendor:
                raise ZohoError('down')
            return 0

        with mock.patch.object(type(self.env['mtbg.zoho.bill']), 'mtbg_sync_vendor', side_effect=fake_sync):
            self.env['mtbg.zoho.bill']._cron_sync_bills()
        self.assertIn(other.id, calls)
