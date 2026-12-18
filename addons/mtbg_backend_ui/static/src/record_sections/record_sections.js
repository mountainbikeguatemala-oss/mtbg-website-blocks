/**
 * (Admin Look 19.0.0.4.0: moved here from Tours Core, unchanged: the same widget and data contract; a ``donut`` block
 * and table cells with a ``url`` added.)
 *
 * Record sections (widget ``mtbg_record_sections``, ``options="{'area': 'main'}"``, ``'keys': [...]``: only those
 * sections, e.g. an invoice page's): a Core page presents what the
 * extensions give as data (``<model>.mtbg_record_sections``): figures, facts, tables, a framed page, buttons, all in
 * one style. Re-read when the record is saved; a button calls its method on the record (``mtbg_section_call``).
 */
import { Component, onWillStart, status, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useRecordObserver } from "@web/model/relational_model/utils";
import { browser } from "@web/core/browser/browser";
import { _t } from "@web/core/l10n/translation";
import { RecordCard } from "@mtbg_backend_ui/record_card/record_card";
import { Donut } from "@mtbg_backend_ui/donut/donut";
import { MtbgTable } from "@mtbg_backend_ui/mtbg_table/mtbg_table";
import { getUserPref, setUserPref } from "@mtbg_backend_ui/user_prefs/user_prefs";

export class RecordSections extends Component {
    static template = "mtbg_backend_ui.RecordSections";
    static components = { RecordCard, Donut, MtbgTable };
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({ sections: [], key: 0, folds: {} });
        this.lastWrite = null;
        onWillStart(() => this.load());
        // saved (or another record): read the sections again
        useRecordObserver(async (record) => {
            const stamp = `${record.resId}:${record.data.write_date || ""}`;
            if (this.lastWrite !== null && stamp !== this.lastWrite) {
                await this.load();
            }
            this.lastWrite = stamp;
        });
    }

    get recordId() {
        return this.props.record.resId || 0;
    }

    async load() {
        this.state.sections = this.recordId
            ? await this.orm.call(this.props.record.resModel, "mtbg_record_sections", [[this.recordId], this.props.area || "main"],
                                  { keys: this.props.keys || null })
            : [];
        this.state.key++;
    }

    async run(item) {
        if (this.props.record.isDirty && (await this.props.record.isDirty())) {
            await this.props.record.save();
        }
        const result = await this.orm.call(this.props.record.resModel, "mtbg_section_call", [[this.recordId], item.method]);
        if (result) {
            await this.action.doAction(result, { onClose: (infos) => this.afterDialog(infos) });
        } else {
            await this.reloadRecord();
        }
    }

    /** A dialog opened from the page closed. It may ask to go elsewhere (``infos.mtbg_open``: an action, e.g. the
     * Invoices page after its record was deleted): then nothing on this page is read again; else the page reloads. */
    async afterDialog(infos) {
        if (infos?.mtbg_open) {
            await this.action.doAction(infos.mtbg_open, { clearBreadcrumbs: Boolean(infos.mtbg_clear) });
            return;
        }
        await this.reloadRecord();
    }

    async reloadRecord() {
        // never a read for a page already closed or left (www, 2026-11-03: "Component is destroyed" after a delete)
        if (status(this) === "destroyed") {
            return;
        }
        await this.props.record.load();
        if (status(this) !== "destroyed") {
            await this.load();
        }
    }

    /** A table row's record, in its own form (a dialog; the page reloads when it closes), or (``page``) as a page of
     * its own, with the breadcrumbs. */
    async openRow(row) {
        return this.openTarget(row._open);
    }

    async openTarget(open) {
        if (!open?.model || !open.id) {
            return;
        }
        if (open.page) {
            await this.action.doAction({ type: "ir.actions.act_window", res_model: open.model, res_id: open.id,
                                         views: [[open.view || false, "form"]], target: "current" });
            return;
        }
        await this.action.doAction({ type: "ir.actions.act_window", res_model: open.model, res_id: open.id,
                                     views: [[open.view || false, "form"]], target: "new" },
                                   { onClose: (infos) => this.afterDialog(infos) });
    }

    /** A cell (or a fact) linking a record (``open``): that record, not the row's. */
    openCell(ev, c) {
        ev.preventDefault();
        ev.stopPropagation();
        return this.openTarget(c.open);
    }

    /** The href of a link to a record (copied / opened in a new tab as the record's page). */
    recordHref(open) {
        return open?.model && open.id ? `/odoo/${open.model}/${open.id}` : "#";
    }

    /** A tile's record (``open``), in its own form (a dialog). */
    openTile(tile) {
        return this.openRow({ _open: tile.open });
    }

    /** A tile's link: its record (``open``), a method of its ``target`` record (a button, e.g. Resend quote), a page
     * in a new tab, or (``copy``) copied. */
    async followLink(ev, link, tile) {
        ev.stopPropagation();
        if (link.method) {
            const result = await this.orm.call(this.props.record.resModel, "mtbg_section_call",
                                               [[this.recordId], link.method], { target: link.target || null });
            if (result) {
                await this.action.doAction(result, { onClose: (infos) => this.afterDialog(infos) });
            } else {
                await this.reloadRecord();
            }
        } else if (link.open) {
            await this.openTile(tile);
        } else if (link.copy) {
            await browser.navigator.clipboard.writeText(link.url);
            this.notification.add(link.copied || _t("Copied"), { type: "success" });
        } else {
            browser.open(link.url, "_blank");
        }
    }

    /** A table row's button (``_actions``, 0.6.2): its method on its target, through the sections (only as a row
     * offers it). Done: an action it returns opens, else the page reloads. Refused or failed: the text the row says
     * (never an error dialog). */
    async rowAction(action) {
        let result;
        try {
            result = await this.orm.call(this.props.record.resModel, "mtbg_section_call",
                                         [[this.recordId], action.method], { target: action.target || null });
        } catch (error) {
            return error?.data?.message || error?.message || _t("This did not work. Reload the page and try again.");
        }
        if (result) {
            await this.action.doAction(result, { onClose: (infos) => this.afterDialog(infos) });
        } else {
            await this.reloadRecord();
        }
        return "";
    }

    /** A folding block: open? (the user's choice, kept on the server; else closed) */
    isOpen(block) {
        if (!block.fold) {
            return true;
        }
        const key = `fold:${block.fold}`;
        return key in this.state.folds ? this.state.folds[key] : Boolean(getUserPref(key, false));
    }

    toggleFold(block) {
        const key = `fold:${block.fold}`;
        const open = !this.isOpen(block);
        this.state.folds[key] = open;
        setUserPref(key, open);
    }

    /** A link to another section on the page: scrolled to. */
    jump(key) {
        document.getElementById(`mtbg_rs_${key}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    /** The index of the first past item (the "Past" line goes before it), or -1. */
    firstPast(items) {
        return items.findIndex((item) => item.past);
    }

    /** A cell's link (tel:, mailto:, a page): followed, the row not opened. */
    followCell(ev) {
        ev.stopPropagation();
    }

    cell(value) {
        return value && typeof value === "object" ? value : { text: value ?? "" };
    }

    /** A table's key (its Table / Cards choice is kept per table): the model, the section, the block. */
    tableKey(section, block, index) {
        return `rs.${this.props.record.resModel}.${section.key}.${block.key || block.title || index}`;
    }
}

registry.category("view_widgets").add("mtbg_record_sections", {
    component: RecordSections,
    extractProps: ({ options }) => ({ area: options?.area || "main", keys: options?.keys || null,
                                      bare: options?.bare || false }),
    fieldDependencies: [{ name: "write_date", type: "datetime" }],
});
