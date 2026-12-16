/**
 * The operations calendar (view type ``mtbg_operations_calendar`` on ``mtbg.calendar.entry``): the layers the installed
 * extensions broadcast (calendar feeds, see mtbg_backend_ui/models/calendar.py), switched on and off in the side bar on
 * the left, shown as a calendar or as a list of the same days. Its entries come from ``mtbg.calendar``
 * (``mtbg_get_events``), not from records of the model; one click on an entry opens what it stands for. The panels
 * above it (the Alert Feed's bar) are Core's calendar panels.
 */
import { Component, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { MtbgTable, MtbgTableSwitch, tableMode } from "@mtbg_backend_ui/mtbg_table/mtbg_table";
import { serializeDate } from "@web/core/l10n/dates";
import { calendarView } from "@web/views/calendar/calendar_view";
import { CalendarModel } from "@web/views/calendar/calendar_model";
import { CalendarRenderer } from "@web/views/calendar/calendar_renderer";
import { CalendarCommonRenderer } from "@web/views/calendar/calendar_common/calendar_common_renderer";
import { getFormattedDateSpan } from "@web/views/calendar/utils";
import { PanelCalendarController } from "@mtbg_backend_ui/calendar_panels/calendar_panels";

const { DateTime } = luxon;

const VIEW_KEY = "mtbg_tours.operations_calendar_view";  // calendar, timeline or list (per browser)
const VIEWS = ["calendar", "timeline", "list"];
const FOLD_KEY = "mtbg_tours.operations_calendar_layers_folded";

function readKey(key, fallback) {
    try {
        return window.localStorage.getItem(key) ?? fallback;
    } catch {
        return fallback;
    }
}

function writeKey(key, value) {
    try {
        window.localStorage.setItem(key, value);
    } catch {
        // private mode: not remembered
    }
}

/** The search bar's words: what the entries' titles or details must contain. */
function searchWords(domain) {
    const words = [];
    for (const leaf of domain || []) {
        if (Array.isArray(leaf) && leaf[1] === "ilike" && typeof leaf[2] === "string") {
            words.push(leaf[2]);
        }
    }
    return words;
}

export class OperationsCalendarModel extends CalendarModel {
    get layers() {
        return this.data.layers || [];
    }

    async updateData(data) {
        if (!data.layers) {
            data.layers = await this.orm.call("mtbg.calendar", "mtbg_get_layers", []);
        }
        await super.updateData(data);
    }

    fetchRecords(data) {
        const codes = data.layers.filter((l) => l.on).map((l) => l.code);
        if (!codes.length) {
            return Promise.resolve([]);
        }
        return this.orm.call("mtbg.calendar", "mtbg_get_events", [
            serializeDate(data.range.start), serializeDate(data.range.end), codes, searchWords(this.meta.domain),
        ]);
    }

    normalizeRecord(rawRecord) {
        const record = super.normalizeRecord({ ...rawRecord, display_name: rawRecord.title });
        record.isHatched = rawRecord.style === "hatched";
        return record;
    }

    /** Switch layers on or off (remembered for the user), then load the shown ones' entries. */
    async setLayers(codes, on) {
        for (const layer of this.layers) {
            if (codes.includes(layer.code)) {
                layer.on = on;
            }
        }
        this.notify();
        // quick clicks: saved one after the other, in order, then one load of what is shown
        this.layerQueue = (this.layerQueue || Promise.resolve())
            .then(() => this.orm.call("mtbg.calendar", "mtbg_set_layers", [codes, on]));
        const queued = this.layerQueue;
        await queued;
        if (queued === this.layerQueue) {
            await this.load();
        }
    }

    isOn(code) {
        return !!this.layers.find((l) => l.code === code)?.on;
    }

    /** Entries of the shown days by layer code. */
    get countsByLayer() {
        const counts = {};
        for (const record of Object.values(this.records)) {
            const code = record.rawRecord.code;
            counts[code] = (counts[code] || 0) + 1;
        }
        return counts;
    }
}

/** The layers on the left: their groups (folding, all on or off), each layer's switch, a search, Only. */
export class OperationsLayers extends Component {
    static template = "mtbg_tours_core.OperationsLayers";
    static props = ["model", "onFold?"];

    setup() {
        this.state = useState({ search: "", folded: {} });
    }

    get groups() {
        const search = this.state.search.trim().toLowerCase();
        const counts = this.props.model.countsByLayer;
        const groups = [];
        const byKey = {};
        for (const layer of this.props.model.layers) {
            const key = layer.group || "other";
            if (!byKey[key]) {
                byKey[key] = { key, label: layer.group_name || key, layers: [], all: [] };
                groups.push(byKey[key]);
            }
            byKey[key].all.push(layer);
            if (!search || layer.name.toLowerCase().includes(search) || byKey[key].label.toLowerCase().includes(search)) {
                byKey[key].layers.push({ ...layer, count: layer.on ? counts[layer.code] || 0 : false });
            }
        }
        return groups.filter((g) => g.layers.length);
    }

    get onCount() {
        return this.props.model.layers.filter((l) => l.on).length;
    }

    groupState(group) {
        const on = group.all.filter((l) => l.on).length;
        return on === 0 ? "off" : on === group.all.length ? "on" : "some";
    }

    toggleLayer(layer) {
        this.props.model.setLayers([layer.code], !this.props.model.isOn(layer.code));
    }

    toggleGroup(group) {
        this.props.model.setLayers(group.all.map((l) => l.code), this.groupState(group) !== "on");
    }

    async only(layer) {
        const model = this.props.model;
        const others = model.layers.filter((l) => l.on && l.code !== layer.code).map((l) => l.code);
        if (others.length) {
            model.setLayers(others, false);
        }
        if (!model.isOn(layer.code)) {
            model.setLayers([layer.code], true);
        }
    }

    setAll(on) {
        this.props.model.setLayers(this.props.model.layers.map((l) => l.code), on);
    }

    fold(group) {
        this.state.folded[group.key] = !this.state.folded[group.key];
    }
}

/** The same entries as a list, day by day (an entry of several days under its first). */
export class OperationsList extends Component {
    static template = "mtbg_tours_core.OperationsList";
    static components = { MtbgTable, MtbgTableSwitch };
    static props = ["model", "openEntry"];

    setup() {
        // Table / Cards (Admin Look 0.6.0): one switch for every day's table
        this.state = useState({ mode: tableMode("ops.list", useService("ui").isSmall) });
        this.columns = [{ key: "layer", label: "Layer" }, { key: "title", label: "Entry" },
                        { key: "detail", label: "Details" }, { key: "span", label: "When" }];
    }

    rows(day) {
        return day.entries.map((entry) => {
            const raw = entry.record.rawRecord;
            return { _key: entry.record.id, _open: entry.record, layer: raw.layer, title: raw.title,
                     detail: raw.detail || "", span: entry.span };
        });
    }

    get days() {
        const records = Object.values(this.props.model.records).sort(
            (a, b) => a.start - b.start || a.rawRecord.title.localeCompare(b.rawRecord.title)
        );
        const days = [];
        let current = null;
        for (const record of records) {
            const key = record.start.toISODate();
            if (!current || current.key !== key) {
                current = { key, label: record.start.toFormat("cccc d LLLL"), entries: [] };
                days.push(current);
            }
            current.entries.push({
                record,
                span: record.isAllDay
                    ? (record.start.hasSame(record.end, "day") ? "" : getFormattedDateSpan(record.start, record.end))
                    : `${record.start.toFormat("HH:mm")} – ${record.end.toFormat("HH:mm")}`,
            });
        }
        return days;
    }
}

/**
 * The timeline: the shown days as columns (no hours), a row per resource (a feed's ``row``: the person, the vehicle,
 * the tour; entries without one share their layer's rows), bars across their days, nothing hidden. Each row says how
 * many of the days it is busy; each layer, how many entries a day.
 */
export class OperationsTimeline extends Component {
    static template = "mtbg_tours_core.OperationsTimeline";
    static props = ["model", "openEntry"];

    setup() {
        this.state = useState({ folded: {} });
    }

    get days() {
        const { start, end } = this.props.model.data.range;
        const today = DateTime.local().startOf("day");
        const days = [];
        for (let day = start.startOf("day"); day <= end; day = day.plus({ days: 1 })) {
            days.push({
                key: day.toISODate(), date: day, name: day.toFormat("ccc"), number: day.toFormat("d"),
                isToday: day.hasSame(today, "day"), isWeekend: day.weekday >= 6, isFirst: day.day === 1,
                month: day.toFormat("LLL"),
            });
        }
        return days;
    }

    /** [first, last] column (0-based) an entry covers in ``days``, or null when outside. */
    span(record, days) {
        const first = days[0].date;
        let end = record.end;
        if (!record.isAllDay && end > record.start && end.equals(end.startOf("day"))) {
            end = end.minus({ milliseconds: 1 });  // up to midnight: its last day is the day before
        }
        const from = Math.floor(record.start.startOf("day").diff(first, "days").days);
        const to = Math.floor(end.startOf("day").diff(first, "days").days);
        if (to < 0 || from > days.length - 1) {
            return null;
        }
        return { from: Math.max(0, from), to: Math.min(days.length - 1, to), cutStart: from < 0, cutEnd: to > days.length - 1 };
    }

    get sections() {
        const days = this.days;
        const byLayer = {};
        for (const record of Object.values(this.props.model.records)) {
            const span = this.span(record, days);
            if (span) {
                (byLayer[record.rawRecord.code] ||= []).push({ record, ...span });
            }
        }
        const sections = [];
        for (const layer of this.props.model.layers.filter((l) => l.on)) {
            const entries = (byLayer[layer.code] || []).sort(
                (a, b) => a.from - b.from || b.to - a.to || a.record.rawRecord.title.localeCompare(b.record.rawRecord.title)
            );
            const perDay = days.map(() => 0);
            const rows = new Map();
            for (const entry of entries) {
                for (let i = entry.from; i <= entry.to; i++) {
                    perDay[i]++;
                }
                const label = entry.record.rawRecord.row || "";
                if (!rows.has(label)) {
                    rows.set(label, []);
                }
                rows.get(label).push(entry);
            }
            const named = [...rows.keys()].filter((l) => l).sort((a, b) => a.localeCompare(b));
            const rowList = [...named, ...(rows.has("") ? [""] : [])].map(
                (label) => this.packRow(label, rows.get(label), days.length, layer.exclusive));
            sections.push({ layer, rows: rowList, perDay, count: entries.length });
        }
        return sections;
    }

    /** One row: its entries in lanes (no two overlapping in a lane), the days it is busy; booked twice a day
     * (an exclusive layer's row: one person or unit) flagged. */
    packRow(label, entries, dayCount, exclusive) {
        const laneEnds = [];
        const busy = new Set();
        const bars = entries.map((entry) => {
            let lane = laneEnds.findIndex((end) => end < entry.from);
            if (lane === -1) {
                lane = laneEnds.length;
                laneEnds.push(entry.to);
            } else {
                laneEnds[lane] = entry.to;
            }
            for (let i = entry.from; i <= entry.to; i++) {
                busy.add(i);
            }
            return { ...entry, lane };
        });
        return {
            key: label || "_shared", label, bars, lanes: Math.max(1, laneEnds.length),
            busy: busy.size, percent: Math.round((busy.size / dayCount) * 100),
            overlap: !!exclusive && !!label && laneEnds.length > 1,
        };
    }

    barStyle(bar, row) {
        return `grid-column: ${bar.from + 2} / ${bar.to + 3}; grid-row: ${bar.lane + 1}; ` +
            `--mtbg-layer: ${bar.record.rawRecord.color};`;
    }

    gridStyle(dayCount) {
        return `--mtbg-tl-days: ${dayCount};`;
    }

    fold(section) {
        this.state.folded[section.layer.code] = !this.state.folded[section.layer.code];
    }
}

export class OperationsCommonRenderer extends CalendarCommonRenderer {
    /** No week numbers (Odoo's default shows them). Month: a day shows every event that fits its cell, "+N more"
     *  only when they don't (owner 2026-11-09; Odoo's fixed limit of 5 rows cut days off with room to spare). */
    get options() {
        const options = { ...super.options, weekNumbers: false };
        if (this.props.model.scale === "month") {
            options.dayMaxEventRows = true;
        }
        return options;
    }

    onEventClick(info) {
        this.props.editRecord(this.props.model.records[info.event.id]);
    }

    /** The timeline's bars: the layer's colour (a CSS variable) and its icon before the title. */
    onEventDidMount(info) {
        super.onEventDidMount(info);
        const raw = this.props.model.records[info.event.id]?.rawRecord;
        if (!raw) {
            return;
        }
        info.el.style.setProperty("--mtbg-layer", raw.color);
        const title = info.el.querySelector(".o_event_title");
        const icon = (raw.icon || "").replace(/[^\w -]/g, "");
        if (title && icon && !title.querySelector(".o_mtbg_cal_icon")) {
            const i = document.createElement("i");
            i.className = `fa ${icon} me-1 o_mtbg_cal_icon`;
            title.prepend(i);
        }
    }

    /** Each layer's own class (e.g. o_mtbg_cal_blackout) for a look of its own. */
    eventClassNames(info) {
        const classes = super.eventClassNames(info);
        const code = this.props.model.records[info.event.id]?.rawRecord?.code;
        if (code) {
            classes.push(`o_mtbg_cal_${code}`, "o_mtbg_cal_bar");
        }
        return classes;
    }
}

export class OperationsCalendarRenderer extends CalendarRenderer {
    static components = {
        ...CalendarRenderer.components,
        day: OperationsCommonRenderer,
        week: OperationsCommonRenderer,
        month: OperationsCommonRenderer,
    };
}

export class OperationsCalendarController extends PanelCalendarController {
    static template = "mtbg_tours_core.OperationsCalendarController";
    static components = { ...PanelCalendarController.components, OperationsLayers, OperationsList, OperationsTimeline };

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.opsState = useState({
            view: this.initialView(),
            folded: readKey(FOLD_KEY, "0") === "1",
            layersOpen: false,  // on a phone: the layers over the calendar
        });
    }

    /** The view this browser chose last; else, on a phone, the action's ``mtbg_phone_view`` (context: e.g. "list",
     * a week's seven columns being too narrow there); else the calendar. */
    initialView() {
        const saved = readKey(VIEW_KEY, "");
        if (VIEWS.includes(saved)) {
            return saved;
        }
        const phone = this.props.context?.mtbg_phone_view;
        return (this.ui?.isSmall ?? this.env.isSmall) && VIEWS.includes(phone) ? phone : "calendar";
    }

    setView(view) {
        this.opsState.view = view;
        writeKey(VIEW_KEY, view);
        // the timeline reads days: a week by default (not a day, nor a year of columns)
        if (view === "timeline" && !["week", "month"].includes(this.model.scale)) {
            this.setScale("week");
        }
    }

    toggleLayers() {
        if (this.env.isSmall) {
            this.opsState.layersOpen = !this.opsState.layersOpen;
        } else {
            this.opsState.folded = !this.opsState.folded;
            writeKey(FOLD_KEY, this.opsState.folded ? "1" : "0");
        }
    }

    get showLayers() {
        return this.env.isSmall ? this.opsState.layersOpen : !this.opsState.folded;
    }

    async editRecord(record) {
        await this.openEntry(record);
    }

    async openEntry(record) {
        const raw = record?.rawRecord;
        if (!raw) {
            return;
        }
        const target = raw.action || { res_model: raw.res_model, res_id: raw.res_id };
        const action = await this.orm.call("mtbg.calendar", "mtbg_open_event", [raw.code, target]);
        return this.action.doAction(action, { onClose: () => this.model.load() });
    }
}

registry.category("views").add("mtbg_operations_calendar", {
    ...calendarView,
    Model: OperationsCalendarModel,
    Controller: OperationsCalendarController,
    Renderer: OperationsCalendarRenderer,
});
