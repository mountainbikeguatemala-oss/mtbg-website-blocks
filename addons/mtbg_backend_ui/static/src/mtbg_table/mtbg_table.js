/**
 * Table / Cards (Admin Look 19.0.0.6.0; owner, 2026-12-16: "that table card view should be universal. any time there
 * is a table ANYWHERE it should have a card view on mobile"). Every table of the site is this one component (or, for
 * a table a server already wrote as HTML, ``useTableCards`` below): a Table / Cards switch on top, Cards the default at
 * phone width and Table on a desktop, the user's choice remembered per table (localStorage ``mtbg_table.<tableKey>``).
 *
 *     <MtbgTable tableKey="'acc.expenses'" columns="columns" rows="rows" card="{title: 'vendor', subtitle: 'date',
 *                amount: 'amount', status: 'state', image: 'receipt'}" onOpen="(row) => this.open(row)"/>
 *
 * * ``columns``: ``[{key, label, kind}]``; kind ``text`` (default), ``money`` / ``number`` (right, tabular),
 *   ``status`` (a badge), ``date``, ``image`` (a picture's URL: a thumbnail in the table, the card's picture).
 * * ``rows``: objects keyed by column; a cell is a value or ``{text, level (a badge's success / warning / danger /
 *   info / muted), open, url, src}``; ``_open``: what tapping the row opens (given to ``onOpen``); ``_key``: its key.
 * * ``card`` (optional): the column keys of the card's ``title``, ``subtitle``, ``amount``, ``status``, ``image`` and
 *   ``fields`` (the label / value rows; default: every other column). Without it the card is made of the visible
 *   columns: the first text column its title, the first money column its amount, the first status its badge.
 * * ``total`` (optional): ``{key: text}`` (a footer row; on cards the money totals); ``empty``: the text with no row;
 *   ``title``: a heading with the row count.
 * * ``onOpen(row)``: a row / card tapped (rows with an ``_open``, or every row when ``openAll``); ``onOpenCell(ev,
 *   cell)``: a cell's own record link; ``hrefFor(open)``: the href of such a link (a new tab / copy).
 *
 * Tapping a card opens the record's own page: never a popup (the page decides, through ``onOpen``).
 *
 * A row's buttons (0.6.2): ``_actions: [{label, icon, danger, confirm, yes, no, refused}]`` on the row, run through
 * ``onRowAction(row, action)`` (a promise of nothing, or of a text to say: why it failed). Shown at the row's end
 * (an extra column) and at its card's foot. ``confirm``: tapped, the row itself asks it ("Delete this quote?
 * Yes · No"), never a popup; ``refused``: tapped, the row says why, nothing runs.
 */
import { Component, useEffect, useRef, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const PREFIX = "mtbg_table.";

/** The mode kept for a table, or null (none chosen yet). */
export function readTableMode(key) {
    try {
        const value = window.localStorage.getItem(PREFIX + key);
        return value === "cards" || value === "table" ? value : null;
    } catch {
        return null;
    }
}

export function writeTableMode(key, mode) {
    try {
        window.localStorage.setItem(PREFIX + key, mode);
    } catch {
        // kept for this page only
    }
}

/** The mode a table opens in: the user's choice, else Cards on a phone and Table on a desktop. */
export function tableMode(key, isSmall) {
    return readTableMode(key) || (isSmall ? "cards" : "table");
}

export function cellOf(value) {
    return value && typeof value === "object" ? value : { text: value ?? "" };
}

/** The card's parts: declared (``card``) or made from the columns. */
export function cardParts(columns, card) {
    const byKey = Object.fromEntries(columns.map((c) => [c.key, c]));
    const pick = (key) => (key && byKey[key]) || null;
    let parts;
    if (card && (card.title || card.amount || card.subtitle || card.fields)) {
        parts = { title: pick(card.title), subtitle: pick(card.subtitle), amount: pick(card.amount),
                  status: pick(card.status), image: pick(card.image) };
    } else {
        const status = columns.find((c) => c.kind === "status") || null;
        const image = columns.find((c) => c.kind === "image") || null;
        const amount = columns.find((c) => c.kind === "money") || null;
        const title = columns.find((c) => c !== status && c !== image && c !== amount) || amount;
        parts = { title, subtitle: null, amount: amount === title ? null : amount, status, image };
    }
    const used = new Set(Object.values(parts).filter(Boolean).map((c) => c.key));
    parts.fields = card?.fields ? card.fields.map(pick).filter(Boolean) : columns.filter((c) => !used.has(c.key));
    return parts;
}

export class MtbgTable extends Component {
    static template = "mtbg_backend_ui.MtbgTable";
    static props = {
        tableKey: String,
        columns: Array,
        rows: Array,
        card: { type: Object, optional: true },
        total: { optional: true },
        empty: { optional: true },
        title: { optional: true },
        onOpen: { type: Function, optional: true },
        onOpenCell: { type: Function, optional: true },
        hrefFor: { type: Function, optional: true },
        openAll: { type: Boolean, optional: true },
        rowClass: { type: Function, optional: true },
        // given: the mode is the page's (one switch for several tables: MtbgTableSwitch), no switch of its own
        mode: { type: String, optional: true },
        // a row's buttons (``_actions``): (row, action) => a promise of nothing, or of a text (why it failed)
        onRowAction: { type: Function, optional: true },
        slots: { optional: true },
    };

    setup() {
        this.ui = useService("ui");
        // ask: the row (its key) and the button asking "Delete this ...? Yes · No"; said: what a row says (a refusal,
        // an error), by its key
        this.state = useState({ mode: tableMode(this.props.tableKey, this.ui.isSmall), ask: null, said: {}, busy: false });
        this.cell = cellOf;
    }

    get hasActions() {
        return Boolean(this.props.onRowAction) && this.props.rows.some((row) => row._actions?.length);
    }

    actionsOf(row) {
        return this.props.onRowAction ? row._actions || [] : [];
    }

    /** The row's state: asking (the button asking), saying (a text) or nothing. */
    askingOf(row, index) {
        const ask = this.state.ask;
        return ask && ask.key === this.rowKey(row, index) ? ask.action : null;
    }

    saidOf(row, index) {
        return this.state.said[this.rowKey(row, index)] || "";
    }

    /** A row's button tapped: refused, it says why; with ``confirm``, the row asks; else it runs. */
    async tapAction(ev, row, index, action) {
        ev.stopPropagation();
        const key = this.rowKey(row, index);
        delete this.state.said[key];
        if (action.refused) {
            this.state.ask = null;
            this.state.said[key] = action.refused;
            return;
        }
        if (action.confirm) {
            this.state.ask = { key, action };
            return;
        }
        await this.runAction(row, index, action);
    }

    async runAction(row, index, action) {
        if (this.state.busy) {
            return;
        }
        const key = this.rowKey(row, index);
        this.state.busy = true;
        try {
            const said = await this.props.onRowAction(row, action);
            this.state.ask = null;
            if (said) {
                this.state.said[key] = said;
            }
        } finally {
            this.state.busy = false;
        }
    }

    yes(ev, row, index) {
        ev.stopPropagation();
        const action = this.askingOf(row, index);
        return action ? this.runAction(row, index, action) : undefined;
    }

    no(ev) {
        ev.stopPropagation();
        this.state.ask = null;
    }

    dismiss(ev, row, index) {
        ev.stopPropagation();
        delete this.state.said[this.rowKey(row, index)];
    }

    get mode() {
        return this.props.mode || this.state.mode;
    }

    get parts() {
        return cardParts(this.props.columns, this.props.card);
    }

    setMode(mode) {
        this.state.mode = mode;
        writeTableMode(this.props.tableKey, mode);
    }

    canOpen(row) {
        return Boolean(this.props.onOpen && (row._open || this.props.openAll));
    }

    open(row, index) {
        if (index !== undefined && (this.askingOf(row, index) || this.saidOf(row, index))) {
            return;  // the row is asking or saying something: a tap there opens nothing
        }
        if (this.canOpen(row)) {
            this.props.onOpen(row);
        }
    }

    openCell(ev, c) {
        if (this.props.onOpenCell) {
            this.props.onOpenCell(ev, c);
        }
    }

    href(open) {
        return this.props.hrefFor ? this.props.hrefFor(open) : (open?.model && open.id ? `/odoo/${open.model}/${open.id}` : "#");
    }

    followCell(ev) {
        ev.stopPropagation();
    }

    src(value) {
        const c = cellOf(value);
        return c.src || (typeof value === "string" ? value : "");
    }

    moneyTotals() {
        const total = this.props.total || {};
        return this.props.columns.filter((c) => total[c.key] && (c.kind === "money" || c.kind === "number"));
    }

    rowKey(row, index) {
        return row._key ?? row.id ?? index;
    }

    get labels() {
        return { table: _t("Table"), cards: _t("Cards"), yes: _t("Yes"), no: _t("No"), ok: _t("OK") };
    }
}

/**
 * One Table / Cards switch for several tables (a list split by day): ``<MtbgTableSwitch tableKey="'ops.list'"
 * mode="state.mode" onMode="(m) => state.mode = m"/>``, each table given ``mode``. Start with
 * ``tableMode(key, ui.isSmall)``; the choice is kept under the key.
 */
export class MtbgTableSwitch extends Component {
    static template = "mtbg_backend_ui.MtbgTableSwitch";
    static props = { tableKey: String, mode: String, onMode: Function };

    set(mode) {
        writeTableMode(this.props.tableKey, mode);
        this.props.onMode(mode);
    }

    get labels() {
        return { table: _t("Table"), cards: _t("Cards") };
    }
}

// ---------------------------------------------------------------------------------- a table already written as HTML
/**
 * ``useTableCards(refName, getHtml, key)``: HTML a server wrote (a report), shown in the element of ``refName`` (an
 * empty element of the page's template: this hook writes its content, never ``t-out``), each ``<table>`` in it with
 * the same Table / Cards switch and cards: each body row a card (its first cell the title, its last number the
 * amount, the other cells as label / value rows under the header's labels; a row with a link opens it when tapped).
 * A table marked ``data-mtbg-no-cards`` is left as it is; ``data-mtbg-table`` names it (else ``<key>.<n>``).
 * ``key``: a string or a function giving one (e.g. the report's kind).
 */
export function useTableCards(refName, getHtml, key) {
    const ref = useRef(refName);
    const ui = useService("ui");
    useEffect(
        (html) => {
            const root = ref.el;
            if (root) {
                root.innerHTML = html || "";
                enhanceTables(root, typeof key === "function" ? key() : key, ui.isSmall);
            }
        },
        () => [getHtml()]
    );
}

/** A translated label, or the English one where no translations are loaded (a unit test). */
function label_(text) {
    try {
        return String(_t(text));
    } catch {
        return text;
    }
}

const NUMBER = /^[−\-+$€£Q(]*[\d.,]+%?\)?$/;

export function enhanceTables(root, key, isSmall) {
    root.querySelectorAll("table").forEach((table, n) => {
        if (table.dataset.mtbgNoCards !== undefined || table.closest(".mtbg_table_cards, .mtbg_table:not(.mtbg_table_html)") ||
                table.dataset.mtbgCardsDone) {
            return;
        }
        table.dataset.mtbgCardsDone = "1";
        const name = table.dataset.mtbgTable || `${key}.${n}`;
        const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
        const wrap = document.createElement("div");
        wrap.className = "mtbg_table mtbg_table_html";
        const bar = document.createElement("div");
        bar.className = "mtbg_table_switch btn-group btn-group-sm";
        bar.setAttribute("role", "group");
        const cards = document.createElement("div");
        cards.className = "mtbg_table_cards";
        for (const tr of table.querySelectorAll("tbody tr, tfoot tr")) {
            const cells = [...tr.children];
            if (!cells.length) {
                continue;
            }
            const card = document.createElement("div");
            card.className = "mtbg_table_card" + (tr.closest("tfoot") || tr.classList.contains("o_grand") ? " is-total" : "");
            const link = tr.querySelector("a[href]");
            const texts = cells.map((td) => td.textContent.trim());
            let amountAt = -1;
            for (let i = texts.length - 1; i > 0; i--) {
                if (NUMBER.test(texts[i].replace(/\s/g, ""))) {
                    amountAt = i;
                    break;
                }
            }
            const head = document.createElement("div");
            head.className = "mtbg_table_card_head";
            const title = document.createElement("div");
            title.className = "mtbg_table_card_title";
            title.innerHTML = cells[0].innerHTML;
            head.appendChild(title);
            if (amountAt > 0) {
                const amount = document.createElement("div");
                amount.className = "mtbg_table_card_amount";
                amount.textContent = texts[amountAt];
                head.appendChild(amount);
            }
            card.appendChild(head);
            const dl = document.createElement("dl");
            dl.className = "mtbg_table_card_fields";
            cells.forEach((td, i) => {
                if (i === 0 || i === amountAt || !texts[i]) {
                    return;
                }
                const dt = document.createElement("dt");
                dt.textContent = heads[i] || "";
                const dd = document.createElement("dd");
                dd.innerHTML = td.innerHTML;
                dl.append(dt, dd);
            });
            if (dl.children.length) {
                card.appendChild(dl);
            }
            if (link && cells.length) {
                card.classList.add("is-open");
                card.addEventListener("click", (ev) => {
                    if (!ev.target.closest("a")) {
                        link.click();
                    }
                });
            }
            cards.appendChild(card);
        }
        const show = (mode) => {
            wrap.dataset.mode = mode;
            for (const b of bar.children) {
                b.classList.toggle("active", b.dataset.mode === mode);
                b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
            }
        };
        for (const [mode, label] of [["table", label_("Table")], ["cards", label_("Cards")]]) {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "btn btn-outline-secondary";
            b.dataset.mode = mode;
            b.textContent = label;
            b.addEventListener("click", () => {
                writeTableMode(name, mode);
                show(mode);
            });
            bar.appendChild(b);
        }
        table.parentNode.insertBefore(wrap, table);
        const tableBox = document.createElement("div");
        tableBox.className = "mtbg_table_box";
        tableBox.appendChild(table);
        wrap.append(bar, tableBox, cards);
        show(tableMode(name, isSmall));
    });
}
