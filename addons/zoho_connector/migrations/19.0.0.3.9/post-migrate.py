"""0.3.9: vendor bills are read on demand (the vendor's page), never by a job: the hourly job is removed."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    cron = env.ref('zoho_connector.cron_zoho_bills_sync', raise_if_not_found=False)
    if cron:
        cron.unlink()
    env['ir.config_parameter'].sudo().search([('key', '=', 'zoho_connector.bills_synced_to')]).unlink()
