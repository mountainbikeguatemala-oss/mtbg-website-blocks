"""0.7.2 (owner, 2026-12-15: "We just started doing the vendor contacts so maybe we make a starting date. absolutely
every contact created from the vendor page should be linked to vendor and updated to vendor contact"):

* people created on or after 2026-12-10 (the day the Vendor employee type and 'Works for' came: Contact Rules 0.6.4 /
  Tours Communications 0.9.57) whose company is a Vendor become its Vendor employees. Everyone older stays as is.
* one company field: a vendor employee whose Works for differed from their Company moves to the Works for company
  (Works for was the field people filled); then Works for is set from the Company.
"""
from odoo import SUPERUSER_ID, api

START = "2026-12-10"


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Partner = env["res.partner"].with_context(active_test=False)
    cr.execute("""
        UPDATE res_partner p SET mtbg_contact_type = 'vendor_employee'
          FROM res_partner c
         WHERE p.parent_id = c.id AND c.is_company AND c.mtbg_contact_type = 'vendor' AND NOT p.is_company
           AND p.create_date >= %s AND p.mtbg_contact_type IS DISTINCT FROM 'vendor_employee'""", [START])
    Partner.invalidate_model(["mtbg_contact_type"])
    people = Partner.search([("mtbg_contact_type", "=", "vendor_employee"), ("mtbg_works_for_id", "!=", False)])
    for person in people.filtered(lambda p: p.parent_id != p.mtbg_works_for_id):
        person.parent_id = person.mtbg_works_for_id
    everyone = Partner.search(["|", ("mtbg_works_for_id", "!=", False), ("mtbg_contact_type", "=", "vendor_employee")])
    env.add_to_compute(Partner._fields["mtbg_works_for_id"], everyone)
    everyone.flush_recordset(["mtbg_works_for_id"])
