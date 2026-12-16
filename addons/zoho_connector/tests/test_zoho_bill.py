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

    def test_page_reads_on_demand_and_waits_15_minutes(self):
        fake = FakeBooks([{'bills': [{'bill_id': 'B1', 'bill_number': 'BILL-1', 'total': 10, 'balance': 10,
                                      'status': 'open', 'currency_code': 'GTQ'}],
                           'page_context': {'has_more_page': False}}])
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            sections = self.vendor.mtbg_record_sections(area='zoho_bills')
            self.assertEqual(len(fake.calls), 1)
            self.vendor.mtbg_record_sections(area='zoho_bills')  # opened again within 15 minutes: no call
            self.vendor.mtbg_record_sections(area='main')  # the page's other sections never read Zoho
            self.assertEqual(len(fake.calls), 1)
        self.assertEqual(sections[0]['key'], 'zoho_bills')
        table = [b for b in sections[0]['blocks'] if b['type'] == 'table'][0]
        self.assertEqual([r['number'] for r in table['rows']], ['BILL-1'])
        # Refresh reads now
        fake = FakeBooks([{'bills': [], 'page_context': {'has_more_page': False}}])
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            self.vendor.mtbg_section_call('action_mtbg_zoho_bills_refresh')
        self.assertEqual(len(fake.calls), 1)

    def test_page_shows_a_zoho_error(self):
        fake = mock.Mock()
        fake.request.side_effect = ZohoError('429 45 limit')
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho', return_value=fake):
            sections = self.vendor.mtbg_record_sections(area='zoho_bills')
        facts = sections[0]['blocks'][0]['items']
        self.assertTrue(any('429' in f['value'] for f in facts))

    def test_no_bills_section_without_a_vendor_or_for_staff(self):
        plain = self.env['res.partner'].create({'name': 'Not a vendor'})
        with mock.patch('odoo.addons.zoho_connector.models.zoho_bill.Zoho') as zoho:
            self.assertFalse(plain.mtbg_record_sections(area='zoho_bills'))
            user = self.env['res.users'].create({'name': 'Staff', 'login': 'staff_bills_test',
                                                 'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
            self.assertFalse(self.vendor.with_user(user).mtbg_record_sections(area='zoho_bills'))
        zoho.assert_not_called()

    def test_no_bills_job(self):
        self.assertFalse(self.env.ref('zoho_connector.cron_zoho_bills_sync', raise_if_not_found=False))
