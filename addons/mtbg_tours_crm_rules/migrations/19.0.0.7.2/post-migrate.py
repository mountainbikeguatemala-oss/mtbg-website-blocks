"""0.7.2: a person with a company is that company's vendor employee (owner, 2026-12-15: "if the record has a
company they are vendor employees for that same company"): every existing one becomes one. One company field. A vendor employee whose 'Works for' differs from their Company moves to that company
(Works for was the field people filled); then Works for is recomputed from the Company for everyone."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Partner = env['res.partner'].with_context(active_test=False)
    cr.execute("""
        UPDATE res_partner p SET mtbg_contact_type = 'vendor_employee'
          FROM res_partner c
         WHERE p.parent_id = c.id AND c.is_company AND NOT p.is_company
           AND p.mtbg_contact_type IS DISTINCT FROM 'vendor_employee'""")
    Partner.invalidate_model(['mtbg_contact_type'])
    people = Partner.search([('mtbg_contact_type', '=', 'vendor_employee'), ('mtbg_works_for_id', '!=', False)])
    for person in people.filtered(lambda p: p.parent_id != p.mtbg_works_for_id):
        person.parent_id = person.mtbg_works_for_id
    everyone = Partner.search(['|', ('mtbg_works_for_id', '!=', False), ('mtbg_contact_type', '=', 'vendor_employee')])
    env.add_to_compute(Partner._fields['mtbg_works_for_id'], everyone)
    everyone.flush_recordset(['mtbg_works_for_id'])
