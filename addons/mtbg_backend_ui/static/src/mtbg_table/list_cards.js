/**
 * Table / Cards on Odoo's own lists too (Admin Look 19.0.0.6.0; owner, 2026-12-16: "any time there is a table
 * ANYWHERE it should have a card view on mobile"): a read-only list (not an inline-editable one, not a list inside a
 * form) gets the same switch; in Cards each record is a card of its visible columns (the first one its title, each
 * other one labelled with its column's name), tapping it opens the record as the list does. Cards by default at
 * phone width; the choice kept per model (``mtbg_table.list.<model>``).
 */
import { onMounted, onPatched, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { ListRenderer } from "@web/views/list/list_renderer";
import { tableMode, writeTableMode } from "./mtbg_table";

patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        this.mtbgUi = useService("ui");
        const key = this.mtbgCardsKey;
        this.mtbgCards = useState({ mode: key ? tableMode(key, this.mtbgUi.isSmall) : "table" });
        const label = () => {
            const root = this.rootRef?.el || this.tableRef?.el?.parentElement;
            if (!root || this.mtbgCards.mode !== "cards") {
                return;
            }
            const heads = [...root.querySelectorAll("thead th")].map((th) => th.textContent.trim());
            for (const tr of root.querySelectorAll("tbody tr.o_data_row")) {
                [...tr.children].forEach((td, i) => {
                    if (heads[i] && td.dataset.mtbgLabel !== heads[i]) {
                        td.dataset.mtbgLabel = heads[i];
                    }
                    const empty = !td.textContent.trim() && !td.querySelector("img, .badge, .o_field_badge");
                    if (empty !== (td.dataset.mtbgEmpty !== undefined)) {
                        if (empty) {
                            td.dataset.mtbgEmpty = "";
                        } else {
                            delete td.dataset.mtbgEmpty;
                        }
                    }
                });
            }
        };
        onMounted(label);
        onPatched(label);
    },

    /** The list's switch key, or null: no switch (an editable list, a list in a form). */
    get mtbgCardsKey() {
        if (this.props.editable || this.isX2Many || !this.props.list?.resModel) {
            return null;
        }
        return `list.${this.props.list.resModel}`;
    },

    get mtbgCardsLabels() {
        return { table: _t("Table"), cards: _t("Cards") };
    },

    mtbgSetMode(mode) {
        this.mtbgCards.mode = mode;
        writeTableMode(this.mtbgCardsKey, mode);
    },
});
