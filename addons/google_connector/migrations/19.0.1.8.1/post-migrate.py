"""19.0.1.8.1: Google Calendar is a copy to Google only (Odoo is the master). What the two-way sync of 19.0.1.8.0
left goes: its 5-minute job (Google read into Odoo) and its parameters (the Two-way sync switch, Google's sync token).
A calendar chosen while the two-way sync was off is forgotten, so nothing starts copying by itself (choosing the
calendar starts the copy now). Events already sent keep their Google ids. Safe to run twice."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

PARAM = "google_connector.calendar_"
GONE = ("sync", "sync_token", "token_for", "last_stats")


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    ICP = env["ir.config_parameter"].sudo()
    switch = ICP.search([("key", "=", PARAM + "sync")])  # only 19.0.1.8.0 left it: run once
    was_on = not switch or (switch.value or "") not in ("", "0", "False", "false")
    if not was_on and ICP.get_param(PARAM + "id"):
        ICP.search([("key", "=", PARAM + "id")]).unlink()
    ICP.search([("key", "in", [PARAM + key for key in GONE])]).unlink()
    cron = env.ref("google_connector.ir_cron_google_calendar_sync", raise_if_not_found=False)
    if cron:
        cron.unlink()
    env["ir.model.data"].search([("module", "=", "google_connector"),
                                 ("name", "=", "ir_cron_google_calendar_sync")]).unlink()
    _logger.info("google_connector 19.0.1.8.1: Google Calendar is a copy to Google only (two-way sync removed%s)",
                 "" if was_on else "; no calendar kept")
