import { describe, expect, test } from "@odoo/hoot";
import { click, queryAllTexts } from "@odoo/hoot-dom";
import { animationFrame } from "@odoo/hoot-mock";
import { Component, xml } from "@odoo/owl";
import { mountWithCleanup } from "@web/../tests/web_test_helpers";
import { MtbgTable, cardParts, enhanceTables, tableMode } from "@mtbg_backend_ui/mtbg_table/mtbg_table";

describe.current.tags("desktop");

const COLUMNS = [
    { key: "vendor", label: "Vendor" }, { key: "date", label: "Date", kind: "date" },
    { key: "state", label: "Status", kind: "status" }, { key: "amount", label: "Amount", kind: "money" },
];

test("cardParts: declared, or made of the columns", () => {
    const made = cardParts(COLUMNS);
    expect([made.title.key, made.amount.key, made.status.key]).toEqual(["vendor", "amount", "state"]);
    expect(made.fields.map((c) => c.key)).toEqual(["date"]);
    const declared = cardParts(COLUMNS, { title: "date", subtitle: "vendor", amount: "amount" });
    expect([declared.title.key, declared.subtitle.key]).toEqual(["date", "vendor"]);
    expect(declared.fields.map((c) => c.key)).toEqual(["state"]);
});

test("tableMode: cards on a phone, the table on a desktop, else the choice kept", () => {
    window.localStorage.removeItem("mtbg_table.t.mode");
    expect(tableMode("t.mode", true)).toBe("cards");
    expect(tableMode("t.mode", false)).toBe("table");
    window.localStorage.setItem("mtbg_table.t.mode", "cards");
    expect(tableMode("t.mode", false)).toBe("cards");
});

test("MtbgTable: the switch, the cards and tapping a card opens its record", async () => {
    window.localStorage.removeItem("mtbg_table.t.expenses");
    const opened = [];
    class Parent extends Component {
        static components = { MtbgTable };
        static props = ["*"];
        static template = xml`<MtbgTable tableKey="'t.expenses'" columns="columns" rows="rows"
            card="{title: 'vendor', subtitle: 'date', amount: 'amount', status: 'state'}" onOpen="(row) => this.open(row)"/>`;
        setup() {
            this.columns = COLUMNS;
            this.rows = [{ _key: 1, _open: { id: 1 }, vendor: "Sample Fuel", date: "2026-12-01",
                           state: { text: "Paid", level: "success" }, amount: "$40.00" }];
        }
        open(row) {
            opened.push(row._open.id);
        }
    }
    await mountWithCleanup(Parent);
    expect(queryAllTexts(".mtbg_table thead th").map((t) => t.toLowerCase())).toEqual(["vendor", "date", "status", "amount"]);
    await click(".mtbg_table_switch button:last-child");
    await animationFrame();
    expect(".mtbg_table_card_title").toHaveText("Sample Fuel");
    expect(".mtbg_table_card_subtitle").toHaveText("2026-12-01");
    expect(".mtbg_table_card_amount").toHaveText("$40.00");
    expect(".mtbg_table_badge.is-success").toHaveText("Paid");
    await click(".mtbg_table_card");
    expect(opened).toEqual([1]);
});

test("enhanceTables: a server's table gets the switch and a card per row", async () => {
    window.localStorage.removeItem("mtbg_table.r.0");
    const root = document.createElement("div");
    root.innerHTML = `<table><thead><tr><th>Account</th><th>Note</th><th>Balance</th></tr></thead>
        <tbody><tr><td>Sample Bank</td><td>open</td><td>$1,200.00</td></tr></tbody></table>
        <table data-mtbg-no-cards=""><tbody><tr><td>x</td></tr></tbody></table>`;
    enhanceTables(root, "r", true);
    expect(root.querySelectorAll(".mtbg_table_html").length).toBe(1);
    expect(root.querySelector(".mtbg_table_html").dataset.mode).toBe("cards");
    expect(root.querySelector(".mtbg_table_card_title").textContent).toBe("Sample Bank");
    expect(root.querySelector(".mtbg_table_card_amount").textContent).toBe("$1,200.00");
    expect(root.querySelector(".mtbg_table_card_fields dt").textContent).toBe("Note");
    root.querySelector(".mtbg_table_switch button").click();
    expect(root.querySelector(".mtbg_table_html").dataset.mode).toBe("table");
    expect(window.localStorage.getItem("mtbg_table.r.0")).toBe("table");
});

test("MtbgTable: a row's button asks in the row (no popup), refused says why, its card has it too", async () => {
    window.localStorage.removeItem("mtbg_table.t.actions");
    const ran = [];
    let answer = "";
    class Parent extends Component {
        static components = { MtbgTable };
        static props = ["*"];
        static template = xml`<MtbgTable tableKey="'t.actions'" columns="columns" rows="rows"
            onOpen="(row) => this.open(row)" onRowAction="(row, action) => this.act(row, action)"/>`;
        setup() {
            this.columns = COLUMNS;
            this.rows = [
                { _key: 1, _open: { id: 1 }, vendor: "Sample Quote", state: "Quote", amount: "$10.00",
                  _actions: [{ label: "Delete", icon: "fa-trash-o", danger: true, confirm: "Delete this quote?" }] },
                { _key: 2, _open: { id: 2 }, vendor: "Sample Paid", state: "Paid", amount: "$20.00",
                  _actions: [{ label: "Delete", icon: "fa-trash-o", refused: "It has a payment." }] },
            ];
        }
        open(row) {
            ran.push(`open ${row._key}`);
        }
        async act(row, action) {
            ran.push(`run ${row._key}`);
            return answer;
        }
    }
    await mountWithCleanup(Parent);
    expect(".mtbg_table thead th.is-actions").toHaveCount(1);
    await click(".mtbg_table tbody tr:first-child .mtbg_table_row_button");
    await animationFrame();
    expect(".mtbg_table tbody tr:first-child .mtbg_table_ask_text").toHaveText("Delete this quote?");
    expect(".modal").toHaveCount(0);
    expect(ran).toEqual([], { message: "nothing runs, nothing opens until Yes" });
    await click(".mtbg_table_ask .btn-secondary");  // No
    await animationFrame();
    expect(".mtbg_table_ask").toHaveCount(0);
    await click(".mtbg_table tbody tr:first-child .mtbg_table_row_button");
    await animationFrame();
    answer = "Refused by the server.";
    await click(".mtbg_table_ask .btn-danger");  // Yes
    await animationFrame();
    expect(ran).toEqual(["run 1"]);
    expect(".mtbg_table tbody tr:first-child .mtbg_table_said_text").toHaveText("Refused by the server.");
    await click(".mtbg_table tbody tr:last-child .mtbg_table_row_button");
    await animationFrame();
    expect(".mtbg_table tbody tr:last-child .mtbg_table_said_text").toHaveText("It has a payment.");
    expect(ran).toEqual(["run 1"], { message: "a refused button runs nothing" });
    await click(".mtbg_table_switch button:last-child");
    await animationFrame();
    expect(".mtbg_table_card_actions").toHaveCount(2);
    expect(".mtbg_table_card:first-child .mtbg_table_said_text").toHaveText("Refused by the server.");
    await click(".mtbg_table_card:first-child .mtbg_table_said .btn");  // OK
    await animationFrame();
    expect(".mtbg_table_card:first-child .mtbg_table_row_label").toHaveText("Delete");
    await click(".mtbg_table_card:first-child .mtbg_table_row_button");
    await animationFrame();
    expect(".mtbg_table_card:first-child .mtbg_table_ask_text").toHaveText("Delete this quote?");
    expect(ran).toEqual(["run 1"], { message: "the card's tap opened nothing" });
});
