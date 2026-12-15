"""A company's people and vendor employees (0.6.4, owner 2026-12-10: vendors, vendor employees, company people and
their cards are universal, not Tours'; moved here from Tours Communications 0.9.57 and Tours Core 0.9.24, same names).

* 0.7.1 (owner, 2026-12-15): a person created from a company's page (any company) is a Vendor employee who works
  for that company. 0.7.2: one company field: a vendor employee's Company is who they work for ('Works for' is
  the same value, kept for code; never a second field on the form); Company is required for a vendor employee.
* 0.7.2: a person with a company (made under it, moved under it, or already there) is that company's Vendor
  employee, whatever type was set; the type is chosen by hand only for people without a company.
* Before 0.7.1: a company's people took the company's contact type ("when creating an employee of the company, it should
  automatically set their contact type to vendor, supplier, or whatever their overarching company contact type is"):
  set when a person is made under a company and when they are moved under one; changeable by hand after that.
* A vendor employee ("vendor employees should have their own record type ... a dropdown picklist to select which
  company they work for ... all vendor employees need an overarching company / vendor record"): the type stays
  Vendor employee, 'Works for' (a vendor company) is required and is the person's company (parent); always a person.
* A company's People cards (the company page's Vendor contacts): a card opens that person's own record.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

VENDOR_EMPLOYEE = 'vendor_employee'


class ResPartnerCompanyPeople(models.Model):
    _inherit = 'res.partner'

    mtbg_contact_type = fields.Selection(
        selection_add=[(VENDOR_EMPLOYEE, 'Vendor employee')],
        ondelete={VENDOR_EMPLOYEE: lambda partners: partners.write({'mtbg_contact_type': 'vendor'})})
    # 0.7.2 (owner, 2026-12-15: "If a contact is a vendor employee it should automatically assign them to the company
    # it is ridiculous that the record has two fields for company"): one field, the person's Company (parent_id).
    # 'Works for' stays as the same value (stored, for code and searches that read it): set from the Company, and
    # writing it sets the Company.
    mtbg_works_for_id = fields.Many2one(
        'res.partner', string='Works for', index=True, ondelete='set null',
        compute='_compute_mtbg_works_for_id', inverse='_inverse_mtbg_works_for_id', store=True, readonly=False,
        domain="[('is_company', '=', True)]",
        help="A vendor employee's company: the same as their Company.")

    @api.depends('parent_id', 'parent_id.is_company', 'mtbg_contact_type')
    def _compute_mtbg_works_for_id(self):
        for person in self:
            company = person.parent_id
            person.mtbg_works_for_id = company if (
                person.mtbg_contact_type == VENDOR_EMPLOYEE and company.is_company) else False

    def _inverse_mtbg_works_for_id(self):
        for person in self.filtered('mtbg_works_for_id'):
            if person.parent_id != person.mtbg_works_for_id:
                person.parent_id = person.mtbg_works_for_id

    @api.constrains('mtbg_contact_type', 'parent_id')
    def _check_vendor_employee_company(self):
        for person in self:
            if person.mtbg_contact_type == VENDOR_EMPLOYEE and not person.parent_id.is_company:
                raise ValidationError(self.env._("A vendor employee needs the company they work for (Company)."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('mtbg_contact_type') == VENDOR_EMPLOYEE:
                vals['is_company'] = False  # a vendor employee is a person, always (owner, 2026-12-10)
                if vals.get('mtbg_works_for_id') and not vals.get('parent_id'):
                    vals['parent_id'] = vals['mtbg_works_for_id']
                continue  # keeps its own type: never the company's
            if vals.get('parent_id') and not vals.get('is_company'):
                company = self.env['res.partner'].browse(vals['parent_id'])
                if company.is_company:
                    # 0.7.2 (owner, 2026-12-15: "if the record has a company they are vendor employees for that same
                    # company")
                    vals['mtbg_contact_type'] = VENDOR_EMPLOYEE
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('mtbg_contact_type') == VENDOR_EMPLOYEE:
            vals = dict(vals, is_company=False)  # a vendor employee is a person, always (owner, 2026-12-10)
            if vals.get('mtbg_works_for_id') and 'parent_id' not in vals:
                vals['parent_id'] = vals['mtbg_works_for_id']
        result = super().write(vals)
        if vals.get('parent_id') or 'mtbg_contact_type' in vals or 'is_company' in vals:
            # 0.7.2: a person with a company is that company's vendor employee (owner, 2026-12-15)
            people = self.filtered(lambda p: not p.is_company and p.parent_id.is_company
                                   and p.mtbg_contact_type != VENDOR_EMPLOYEE)
            if people:
                super(ResPartnerCompanyPeople, people).write({'mtbg_contact_type': VENDOR_EMPLOYEE})
        return result

    def action_mtbg_open_person(self):
        """A company's People card: opens that person's own record (not a dialog)."""
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'res.partner', 'res_id': self.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}
