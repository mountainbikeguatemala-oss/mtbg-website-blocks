"""A company's people and vendor employees (0.6.4, owner 2026-12-10: vendors, vendor employees, company people and
their cards are universal, not Tours'; moved here from Tours Communications 0.9.57 and Tours Core 0.9.24, same names).

* 0.7.1 (owner, 2026-12-15): a person created from a company's page (any company) is a Vendor employee who works
  for that company; 'Works for' offers every company; a vendor employee moved to another company works for it.
* Before 0.7.1, on creation too: a company's people take the company's contact type ("when creating an employee of the company, it should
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
    mtbg_works_for_id = fields.Many2one(
        'res.partner', string='Works for', index=True, ondelete='set null',
        domain="[('is_company', '=', True)]",
        help="The company a vendor employee works for (any company; required for a vendor employee).")

    @api.constrains('mtbg_contact_type', 'mtbg_works_for_id')
    def _check_vendor_employee_company(self):
        for person in self:
            if person.mtbg_contact_type == VENDOR_EMPLOYEE and not person.mtbg_works_for_id:
                raise ValidationError(self.env._("A vendor employee needs the vendor company they work for."))

    def _mtbg_sync_works_for(self):
        """A vendor employee's company is 'Works for' (its parent, so the company's people show them)."""
        for person in self.filtered(lambda p: p.mtbg_contact_type == VENDOR_EMPLOYEE and p.mtbg_works_for_id):
            if person.parent_id != person.mtbg_works_for_id:
                super(ResPartnerCompanyPeople, person).write({'parent_id': person.mtbg_works_for_id.id})

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('mtbg_contact_type') == VENDOR_EMPLOYEE:
                vals['is_company'] = False  # a vendor employee is a person, always (owner, 2026-12-10)
                if vals.get('mtbg_works_for_id') and not vals.get('parent_id'):
                    vals['parent_id'] = vals['mtbg_works_for_id']
                continue  # keeps its own type: never the company's
            if vals.get('parent_id') and not vals.get('mtbg_contact_type') and not vals.get('is_company'):
                company = self.env['res.partner'].browse(vals['parent_id'])
                if company.is_company:
                    # 0.7.1 (owner, 2026-12-15: "any contact created from a company page should automatically be a
                    # vendor employee and be assigned to that company")
                    vals['mtbg_contact_type'] = VENDOR_EMPLOYEE
                    vals['mtbg_works_for_id'] = company.id
        people = super().create(vals_list)
        people._mtbg_sync_works_for()
        return people

    def write(self, vals):
        if vals.get('mtbg_contact_type') == VENDOR_EMPLOYEE:
            vals = dict(vals, is_company=False)  # a vendor employee is a person, always (owner, 2026-12-10)
        if vals.get('mtbg_contact_type') == VENDOR_EMPLOYEE and not vals.get('mtbg_works_for_id'):
            # 0.7.1: made a vendor employee while already under a company: that company is who they work for
            for person in self.filtered(lambda p: not p.mtbg_works_for_id and p.parent_id.is_company):
                super(ResPartnerCompanyPeople, person).write({'mtbg_works_for_id': person.parent_id.id})
        result = super().write(vals)
        if vals.get('parent_id') and 'mtbg_works_for_id' not in vals:
            # 0.7.1: a vendor employee moved to another company works for it
            company = self.env['res.partner'].browse(vals['parent_id'])
            if company.is_company:
                movers = self.filtered(lambda p: p.mtbg_contact_type == VENDOR_EMPLOYEE
                                       and p.mtbg_works_for_id != company)
                if movers:
                    super(ResPartnerCompanyPeople, movers).write({'mtbg_works_for_id': company.id})
        if 'mtbg_works_for_id' in vals or 'mtbg_contact_type' in vals:
            self._mtbg_sync_works_for()
        if 'parent_id' in vals and vals.get('parent_id'):
            for person in self.filtered(lambda p: not p.is_company and p.parent_id.is_company
                                        and p.mtbg_contact_type != VENDOR_EMPLOYEE):
                company = person.parent_id
                if company.mtbg_contact_type and person.mtbg_contact_type != company.mtbg_contact_type:
                    super(ResPartnerCompanyPeople, person).write({'mtbg_contact_type': company.mtbg_contact_type})
        return result

    def action_mtbg_open_person(self):
        """A company's People card: opens that person's own record (not a dialog)."""
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'res.partner', 'res_id': self.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}
