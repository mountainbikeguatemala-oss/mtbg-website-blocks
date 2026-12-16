/**
 * ``widget="mtbg_html_tables"``: a read-only HTML field (a server's summary, an import's report) whose tables get the
 * kit's Table / Cards switch (Admin Look 19.0.0.6.0). The tables keep their names per model and field.
 */
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useTableCards } from "./mtbg_table";

export class MtbgHtmlTablesField extends Component {
    static template = "mtbg_backend_ui.HtmlTablesField";
    static props = { ...standardFieldProps };

    setup() {
        useTableCards("body", () => this.props.record.data[this.props.name] || "",
                      () => `html.${this.props.record.resModel}.${this.props.name}`);
    }
}

registry.category("fields").add("mtbg_html_tables", {
    component: MtbgHtmlTablesField,
    supportedTypes: ["html"],
});
