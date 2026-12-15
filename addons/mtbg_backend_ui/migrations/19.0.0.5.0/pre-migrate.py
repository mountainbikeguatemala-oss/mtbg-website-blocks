"""0.5.0: the operations calendar's models (and their tables) become this module's, with their ids, before its code
loads; Tours Core 0.11.0's pre-migrate does the same if it runs first (the second finds nothing left)."""
from odoo.addons.mtbg_backend_ui.tools.move import CALENDAR_MOVE, NEW, OLD, check_core_hands_over_calendar, move_into


def migrate(cr, version):
    check_core_hands_over_calendar(cr)
    move_into(cr, OLD, NEW, **CALENDAR_MOVE)
