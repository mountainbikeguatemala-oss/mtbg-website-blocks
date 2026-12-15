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

    def test_person_created_under_a_vendor_is_its_vendor_employee(self):
        """0.7.2: from a vendor's page: its vendor employee; other companies: their type."""
        vendor = self.env['res.partner'].create({'name': 'Acme Vendor', 'is_company': True, 'mtbg_contact_type': 'vendor'})
        person = self.env['res.partner'].create({'name': 'Pat', 'parent_id': vendor.id, 'mtbg_contact_type': 'lead'})
        self.assertEqual((person.mtbg_contact_type, person.mtbg_works_for_id), ('vendor_employee', vendor))
        lead_co = self.env['res.partner'].create({'name': 'Acme Lead Co', 'is_company': True, 'mtbg_contact_type': 'lead'})
        other = self.env['res.partner'].create({'name': 'Sam', 'parent_id': lead_co.id})
        self.assertEqual(other.mtbg_contact_type, 'lead')
        self.assertFalse(other.mtbg_works_for_id)

    def test_works_for_any_company(self):
        lead_co = self.env['res.partner'].create({'name': 'Acme Field Services', 'is_company': True, 'mtbg_contact_type': 'lead'})
        person = self.env['res.partner'].create({'name': 'Pat'})
        domain = self.env['res.partner']._fields['mtbg_works_for_id'].domain
        self.assertNotIn('mtbg_contact_type', domain)
        person.write({'mtbg_contact_type': 'vendor_employee', 'mtbg_works_for_id': lead_co.id})
        self.assertEqual(person.parent_id, lead_co)

    def test_made_vendor_employee_under_a_company(self):
        company = self.env['res.partner'].create({'name': 'Acme Field Services', 'is_company': True, 'mtbg_contact_type': 'lead'})
        person = self.env['res.partner'].create({'name': 'Pat'})
        super(type(person), person).write({'parent_id': company.id})
        person.write({'mtbg_contact_type': 'vendor_employee'})
        self.assertEqual(person.mtbg_works_for_id, company)

    def test_vendor_employee_moved_works_for_new_company(self):
        first = self.env['res.partner'].create({'name': 'A Co', 'is_company': True})
        second = self.env['res.partner'].create({'name': 'B Co', 'is_company': True})
        person = self.env['res.partner'].create({'name': 'Pat', 'parent_id': first.id,
                                                 'mtbg_contact_type': 'vendor_employee'})
        person.write({'parent_id': second.id})
        self.assertEqual((person.mtbg_works_for_id, person.parent_id), (second, second))

    def test_moving_a_person_under_a_company_sets_the_type(self):
        company = self.env['res.partner'].create({'name': 'Staff Co', 'is_company': True,
                                                  'mtbg_contact_type': 'staff'})
        person = self.env['res.partner'].create({'name': 'Luis'})
        person.write({'parent_id': company.id})
        self.assertEqual(person.mtbg_contact_type, 'staff')

    def test_moving_a_person_under_a_vendor_makes_them_its_employee(self):
        vendor = self.env['res.partner'].create({'name': 'Acme Vendor', 'is_company': True, 'mtbg_contact_type': 'vendor'})
        person = self.env['res.partner'].create({'name': 'Luis', 'mtbg_contact_type': 'client'})
        person.write({'parent_id': vendor.id})
        self.assertEqual((person.mtbg_contact_type, person.mtbg_works_for_id), ('vendor_employee', vendor))

    def test_choosing_vendor_employee_links_the_company(self):
        company = self.env['res.partner'].create({'name': 'Acme Lead Co', 'is_company': True, 'mtbg_contact_type': 'lead'})
        person = self.env['res.partner'].create({'name': 'Luis', 'parent_id': company.id})
        person.mtbg_contact_type = 'vendor_employee'
        self.assertEqual(person.mtbg_works_for_id, company)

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

    def test_normal_person_under_a_vendor_company_is_its_employee(self):
        # 0.7.2 (owner, 2026-12-15): created from a vendor's page = its vendor employee (was: takes 'vendor')
        person = self.env['res.partner'].create({'name': 'Plain Person', 'parent_id': self.vendor.id})
        self.assertEqual((person.mtbg_contact_type, person.mtbg_works_for_id), ('vendor_employee', self.vendor))

    def test_ids_are_contact_rules(self):
        data = self.env['ir.model.data']
        for name in ('field_res_partner__mtbg_works_for_id', 'selection__res_partner__mtbg_contact_type__vendor_employee',
                     'view_partner_form_company_people_mtbg'):
            self.assertTrue(data.search_count([('module', '=', 'mtbg_tours_crm_rules'), ('name', '=', name)]), name)


@tagged('post_install', '-at_install')
class TestOneCompanyField(TransactionCase):
    """0.7.2: a vendor employee's Company is who they work for: one field."""

    def setUp(self):
        super().setUp()
        self.first = self.env['res.partner'].create({'name': 'Acme Field Services', 'is_company': True,
                                                     'mtbg_contact_type': 'lead'})
        self.second = self.env['res.partner'].create({'name': 'Beta Installs', 'is_company': True})

    def test_company_is_works_for(self):
        person = self.env['res.partner'].create({'name': 'Pat', 'mtbg_contact_type': 'vendor_employee',
                                                 'parent_id': self.first.id})
        self.assertEqual(person.mtbg_works_for_id, self.first)
        person.parent_id = self.second
        self.assertEqual(person.mtbg_works_for_id, self.second)

    def test_writing_works_for_sets_the_company(self):
        person = self.env['res.partner'].create({'name': 'Pat', 'parent_id': self.first.id})
        person.mtbg_works_for_id = self.second
        self.assertEqual(person.parent_id, self.second)

    def test_typed_vendor_employee_on_a_person_with_a_company(self):
        person = self.env['res.partner'].create({'name': 'Pat'})
        person.parent_id = self.first
        person.mtbg_contact_type = 'vendor_employee'
        self.assertEqual(person.mtbg_works_for_id, self.first)

    def test_vendor_employee_without_company_refused(self):
        with self.assertRaises(ValidationError):
            self.env['res.partner'].create({'name': 'Pat', 'mtbg_contact_type': 'vendor_employee'})

    def test_form_has_one_company_field(self):
        arch, _view = self.env['res.partner']._get_view(view_type='form')
        self.assertFalse(arch.xpath("//field[@name='mtbg_works_for_id'][not(@invisible='1') and not(@invisible='True')]"))
        company = arch.xpath("//field[@name='parent_id']")[0]
        self.assertIn('vendor_employee', company.get('required', ''))
