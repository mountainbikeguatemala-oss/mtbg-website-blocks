from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCompanyPeople(TransactionCase):
    """Owner, 2026-12-10: a company's employees are real contacts (child contacts), each with a title; the company
    page shows them as cards, each opening that person's own record (0.6.4: from Tours Core)."""

    def setUp(self):
        super().setUp()
        self.company = self.env['res.partner'].create({'name': 'Hotel Co', 'is_company': True})

    def test_employee_is_a_child_contact_with_a_title(self):
        person = self.env['res.partner'].create({'name': 'Maria Lopez', 'parent_id': self.company.id,
                                                 'function': 'Reservations manager'})
        self.assertIn(person, self.company.child_ids)
        self.assertEqual(person.function, 'Reservations manager')
        self.assertEqual(person.parent_id, self.company)

    def test_company_form_shows_people_cards_once(self):
        arch, _view = self.env['res.partner']._get_view(view_type='form')
        self.assertEqual(len(arch.xpath("//*[@name='mtbg_company_people' or @name='csec_mtbg_company_people']")), 1)
        self.assertEqual(len(arch.xpath("//kanban[hasclass('o_mtbg_company_people')]")), 1)
        self.assertTrue(arch.xpath("//*[@name='mtbg_company_people' or @name='csec_mtbg_company_people']//button[@name='action_mtbg_open_person']"))

    def test_company_hides_empty_contacts_tab(self):
        arch = self.env['res.partner'].get_view(self.env.ref('base.view_partner_form').id, 'form')['arch']
        # a backend may render tabs as sections (name="csec_contact_addresses"): either form must be hidden on companies
        self.assertRegex(arch, r'<[^>]*(invisible="is_company"[^>]*name="(csec_)?contact_addresses"|name="(csec_)?contact_addresses"[^>]*invisible="is_company")')

    def test_card_opens_the_person(self):
        person = self.env['res.partner'].create({'name': 'Luis', 'parent_id': self.company.id})
        action = person.action_mtbg_open_person()
        self.assertEqual((action['res_model'], action['res_id'], action['target']), ('res.partner', person.id, 'current'))


@tagged('post_install', '-at_install')
class TestEmployeeType(TransactionCase):

    def test_person_under_a_vendor_company_takes_its_type(self):
        company = self.env['res.partner'].create({'name': 'Hotel Co', 'is_company': True,
                                                  'mtbg_contact_type': 'vendor'})
        person = self.env['res.partner'].create({'name': 'Maria', 'parent_id': company.id})
        self.assertEqual(person.mtbg_contact_type, 'vendor')

    def test_moving_a_person_under_a_company_sets_the_type(self):
        company = self.env['res.partner'].create({'name': 'Staff Co', 'is_company': True,
                                                  'mtbg_contact_type': 'staff'})
        person = self.env['res.partner'].create({'name': 'Luis'})
        person.write({'parent_id': company.id})
        self.assertEqual(person.mtbg_contact_type, 'staff')

    def test_vendor_employee_is_a_person(self):
        company = self.env['res.partner'].create({'name': 'Vendor Co', 'is_company': True, 'mtbg_contact_type': 'vendor'})
        person = self.env['res.partner'].create({'name': 'Matias', 'mtbg_contact_type': 'vendor_employee',
                                                 'mtbg_works_for_id': company.id})
        self.assertFalse(person.is_company)
        other = self.env['res.partner'].create({'name': 'Luis', 'is_company': True})
        other.write({'mtbg_contact_type': 'vendor_employee', 'mtbg_works_for_id': company.id})
        self.assertFalse(other.is_company)


@tagged('post_install', '-at_install')
class TestVendorEmployee(TransactionCase):

    def setUp(self):
        super().setUp()
        self.vendor = self.env['res.partner'].create({'name': 'Hotel Vendor', 'is_company': True,
                                                      'mtbg_contact_type': 'vendor'})

    def test_vendor_employee_requires_a_company(self):
        with self.assertRaises(ValidationError):
            self.env['res.partner'].create({'name': 'Lone Employee', 'mtbg_contact_type': 'vendor_employee'})

    def test_vendor_employee_keeps_its_type_under_a_vendor_company(self):
        person = self.env['res.partner'].create({'name': 'Maria Staff', 'mtbg_contact_type': 'vendor_employee',
                                                 'mtbg_works_for_id': self.vendor.id})
        self.assertEqual(person.mtbg_contact_type, 'vendor_employee')
        self.assertEqual(person.parent_id, self.vendor)

    def test_normal_person_under_a_vendor_company_takes_vendor(self):
        person = self.env['res.partner'].create({'name': 'Plain Person', 'parent_id': self.vendor.id})
        self.assertEqual(person.mtbg_contact_type, 'vendor')

    def test_ids_are_contact_rules(self):
        data = self.env['ir.model.data']
        for name in ('field_res_partner__mtbg_works_for_id', 'selection__res_partner__mtbg_contact_type__vendor_employee',
                     'view_partner_form_company_people_mtbg'):
            self.assertTrue(data.search_count([('module', '=', 'mtbg_tours_crm_rules'), ('name', '=', name)]), name)
