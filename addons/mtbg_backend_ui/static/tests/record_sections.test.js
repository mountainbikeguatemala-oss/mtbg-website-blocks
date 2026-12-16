import { describe, expect, test } from "@odoo/hoot";
import { click, queryAll, queryAllTexts, queryFirst } from "@odoo/hoot-dom";
import { animationFrame } from "@odoo/hoot-mock";
import { defineModels, fields, models, mountView, onRpc } from "@web/../tests/web_test_helpers";

describe.current.tags("desktop");

class Job extends models.Model {
    _name = "x.job";
    name = fields.Char();
    _records = [{ id: 1, name: "Job one" }];
}
defineModels([Job]);

const SECTIONS = [
    { key: "earnings", title: "Earnings", area: "main", blocks: [
        { type: "actions", items: [{ label: "Create invoice", method: "action_make", primary: true }] },
        { type: "figures", items: [{ label: "Pay", value: "$300.00" }, { label: "Margin", value: "$180.00", level: "success" }] },
        { type: "donut", title: "Where the pay goes", total: "$300.00", total_label: "pay", items: [
            { label: "Fees", value: "$30.00", amount: 30, tone: "red" },
            { label: "Expenses", value: "$90.00", amount: 90, tone: "orange" },
            { label: "Margin", value: "$180.00", amount: 180, tone: "green" },
            { label: "Loss", value: "$0.00", amount: 0, tone: "grey" }] },
    ] },
    { key: "contacts", title: "Contacts", count: 1, area: "main", blocks: [
        { type: "table", columns: [{ key: "name", label: "Name" }, { key: "phone", label: "Phone" }],
          rows: [{ name: "Lee Sample", phone: { text: "555-0100", url: "tel:555-0100" } }] },
    ] },
];

test("mtbg_record_sections: figures, a donut, table links and buttons", async () => {
    const calls = [];
    onRpc("x.job", "mtbg_record_sections", ({ args }) => {
        calls.push(["sections", args[1]]);
        return SECTIONS;
    });
    onRpc("x.job", "mtbg_section_call", ({ args }) => {
        calls.push(["call", args[1]]);
        return false;
    });
    await mountView({
        type: "form",
        resModel: "x.job",
        resId: 1,
        arch: `<form><field name="name"/><widget name="mtbg_record_sections" options="{'area': 'main'}"/></form>`,
    });
    expect(queryAllTexts(".mtbg_rs_title")).toEqual(["Earnings", "Contacts1"]);
    expect(queryAllTexts(".mtbg_rs_value")).toEqual(["$300.00", "$180.00"]);
    // the donut: a slice per item with an amount, the total in the middle, every item in the legend
    expect(".mtbg_rs_donut .o_mtbg_donut_slice").toHaveCount(3);
    expect(queryFirst(".o_mtbg_donut_total")).toHaveText("$300.00");
    expect(".o_mtbg_donut_legend li").toHaveCount(5); // its title + 4 items
    expect(queryAll(".o_mtbg_donut_slice")[2]).toHaveClass("mtbg_tone-green");
    expect(queryAllTexts(".o_mtbg_donut_legend li .text-muted.small")).toEqual(["10%", "30%", "60%"]);
    // a cell with a url is a link
    expect("table .mtbg_table_link").toHaveAttribute("href", "tel:555-0100");
    // Table / Cards: the table on a desktop; Cards made of its columns (no card declared), the choice remembered
    expect(".mtbg_table_switch button.active").toHaveText("Table");
    await click(".mtbg_table_switch button:last-child");
    await animationFrame();
    expect(".mtbg_table table").toHaveCount(0);
    expect(".mtbg_table_card_title").toHaveText("Lee Sample");
    expect(".mtbg_table_card_fields dt").toHaveText("Phone");
    expect(".mtbg_table_card .mtbg_table_link").toHaveAttribute("href", "tel:555-0100");
    expect(window.localStorage.getItem("mtbg_table.rs.x.job.contacts.0")).toBe("cards");
    // a button calls its method on the record
    await click(".mtbg_rs_actions button");
    await animationFrame();
    expect(calls.map((c) => c[0])).toEqual(["sections", "call", "sections"]);
    expect(calls[1][1]).toBe("action_make");
});
