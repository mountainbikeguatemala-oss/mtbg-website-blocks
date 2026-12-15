/**
 * The donut (a hollow round chart, its total in the middle, its legend beside it), the admin look's tones in light and
 * dark: the one a departure's Profitability first drew (Tours Logistics Staff), as a component any page uses (a record
 * section's ``donut`` block: Admin Look 19.0.0.4.0).
 *
 * Props: ``items`` [{label, value (text), amount (number), tone?}], ``total`` (text), ``totalLabel``, ``title`` (above
 * the legend), ``note`` (under it). A slice's length is its share of the positive amounts; an item with nothing (or
 * less) has no slice but stays in the legend.
 */
import { Component } from "@odoo/owl";

export const DONUT_TONES = ["blue", "orange", "green", "purple", "teal", "red", "slate", "grey"];
const RING = 2 * Math.PI * 40; // the ring's length (r = 40)

export class Donut extends Component {
    static template = "mtbg_backend_ui.Donut";
    static props = {
        items: Array,
        total: { type: String, optional: true },
        totalLabel: { type: String, optional: true },
        title: { type: String, optional: true },
        note: { type: String, optional: true },
    };

    /** Each item with its tone, share (%) and slice (its dash and offset on the ring). */
    get slices() {
        const sum = this.props.items.reduce((total, item) => total + Math.max(item.amount || 0, 0), 0);
        let offset = 0;
        return this.props.items.map((item, index) => {
            const amount = Math.max(item.amount || 0, 0);
            const length = sum ? (amount / sum) * RING : 0;
            const slice = { item, index, tone: item.tone || DONUT_TONES[index % DONUT_TONES.length], length,
                            gap: RING - length, offset: -offset, share: sum ? Math.round((amount / sum) * 100) : 0 };
            offset += length;
            return slice;
        });
    }
}
