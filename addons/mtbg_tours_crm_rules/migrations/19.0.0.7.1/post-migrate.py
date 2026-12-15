"""0.7.1: a vendor employee already under a company and without 'Works for' works for that company (the form asked
for it and offered only vendor companies)."""


def migrate(cr, version):
    cr.execute("""
        UPDATE res_partner p SET mtbg_works_for_id = c.id
          FROM res_partner c
         WHERE p.parent_id = c.id AND c.is_company AND p.mtbg_contact_type = 'vendor_employee'
           AND p.mtbg_works_for_id IS NULL""")
