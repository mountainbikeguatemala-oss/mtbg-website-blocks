/**
 * A calendar with panels above it: extensions add theirs to the registry category ``mtbg_tours.calendar_panels``
 * ({Component, sequence}), the Alert Feed's bar for instance. The panels sit at the top of the page, above the search
 * and the calendar's date controls (the control panel). They can be put away so the calendar takes the whole window;
 * a bell in the calendar header brings them back. View type ``mtbg_panel_calendar`` (the operations calendar extends
 * its controller).
 */
import { useState, useSubEnv } from "@odoo/owl";
import { ControlPanel } from "@web/search/control_panel/control_panel";
import { calendarView } from "@web/views/calendar/calendar_view";
import { CalendarController } from "@web/views/calendar/calendar_controller";
import { registry } from "@web/core/registry";

const SHOWN_KEY = "mtbg_tours.calendar_panels_shown";  // put away for a full-window calendar (per browser)
export const calendarPanels = registry.category("mtbg_tours.calendar_panels");

/** The control panel with the panels above it (the calendar's slot ``mtbg-calendar-panels``). */
export class PanelControlPanel extends ControlPanel {
    static template = "mtbg_tours_core.PanelControlPanel";
}

function readShown() {
    try {
        return window.localStorage.getItem(SHOWN_KEY) !== "0";
    } catch {
        return true;  // blocked storage: shown
    }
}

export class PanelCalendarController extends CalendarController {
    static template = "mtbg_tours_core.PanelCalendarController";

    setup() {
        super.setup();
        this.panelState = useState({ shown: readShown() });
        // this view's control panel only (the action's config itself is left alone)
        const config = Object.create(this.env.config);
        config.ControlPanel = PanelControlPanel;
        useSubEnv({ config });
    }

    get panels() {
        return calendarPanels.getEntries().map(([key, panel]) => ({ key, ...panel }))
            .sort((a, b) => (a.sequence || 10) - (b.sequence || 10));
    }

    togglePanels() {
        this.panelState.shown = !this.panelState.shown;
        try {
            window.localStorage.setItem(SHOWN_KEY, this.panelState.shown ? "1" : "0");
        } catch {
            // private mode: not remembered
        }
    }
}

registry.category("views").add("mtbg_panel_calendar", { ...calendarView, Controller: PanelCalendarController });
