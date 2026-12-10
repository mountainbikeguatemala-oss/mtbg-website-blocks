"""0.6.4 (owner, 2026-12-10: vendors, vendor employees and company people are universal, not Tours'): 'Works for'
(mtbg_works_for_id), the contact type's Vendor employee and the company's People section come here from Tours
Communications 0.9.57 and Tours Core 0.9.24, under the same names. Their xml ids are handed over BEFORE this version
loads (and before the Tours modules load without them), so Odoo never deletes the field or the choice: the column,
every Works for and every vendor employee stay as they are (the choice's ondelete, "becomes Vendor", never runs)."""
import logging

from odoo.addons.mtbg_tours_crm_rules.hooks import take_over

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    moved = take_over(cr)
    if moved:
        _logger.info("Contact Rules 0.6.4: %s records taken over from Tours (vendor employees, company people)", moved)
