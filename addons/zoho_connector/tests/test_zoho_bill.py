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

    def test_cron_reads_one_list_and_stops_at_the_last_change(self):
        other = self.env['res.partner'].create({'name': 'Other Co', 'is_company': True,
                                                'mtbg_zoho_vendor_id': 'V2'})
        pages = [
            {'bills': [
                {'bill_id': 'B3', 'vendor_id': 'V2', 'bill_number': 'BILL-3', 'total': 30,
                 'last_modified_time': '2026-12-16T10:00:00-0600'},
                {'bill_id': 'B9', 'vendor_id': 'NOT-HERE', 'bill_number': 'BILL-9',
                 'last_modified_time': '2026-12-16T09:00:00-0600'},
            ], 'page_context': {'has_more_page': True}},
            {'bills': [
                {'bill_id': 'B1', 'vendor_id': 'V1', 'bill_number': 'BILL-1', 'total': 10,
                 'last_modified_time': '2026-12-15T08:00:00-0600'},
            ], 'page_context': {'has_more_page': False}},
        ]
        fake = FakeBooks(pages)
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            self.assertEqual(self.env['mtbg.zoho.bill']._cron_sync_bills(), 2)
        self.assertEqual(len(fake.calls), 2)  # one list for every vendor, not one call per vendor
        self.assertTrue(all('vendor_id' not in c[2] for c in fake.calls))
        Bill = self.env['mtbg.zoho.bill']
        self.assertEqual(Bill.search([('zoho_id', '=', 'B3')]).partner_id, other)
        self.assertEqual(Bill.search([('zoho_id', '=', 'B1')]).partner_id, self.vendor)
        self.assertFalse(Bill.search([('zoho_id', '=', 'B9')]))
        cursor = self.env['ir.config_parameter'].sudo().get_param('zoho_connector.bills_synced_to')
        self.assertEqual(cursor, '2026-12-16T10:00:00-0600')
        # the next run stops at the first bill it already has
        fake = FakeBooks([{'bills': [
            {'bill_id': 'B4', 'vendor_id': 'V1', 'bill_number': 'BILL-4',
             'last_modified_time': '2026-12-16T11:00:00-0600'},
            {'bill_id': 'B3', 'vendor_id': 'V2', 'bill_number': 'BILL-3',
             'last_modified_time': '2026-12-16T10:00:00-0600'},
        ], 'page_context': {'has_more_page': True}}])
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            self.assertEqual(self.env['mtbg.zoho.bill']._cron_sync_bills(), 1)
        self.assertEqual(len(fake.calls), 1)

    def test_cron_stops_at_a_zoho_error(self):
        fake = mock.Mock()
        fake.request.side_effect = ZohoError('429 45 limit')
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            self.assertEqual(self.env['mtbg.zoho.bill']._cron_sync_bills(), 0)
        self.assertEqual(fake.request.call_count, 1)
        self.assertFalse(self.env['ir.config_parameter'].sudo().get_param('zoho_connector.bills_synced_to'))
