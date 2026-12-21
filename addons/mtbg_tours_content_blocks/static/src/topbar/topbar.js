/**
 * The admin's top bar icons (Odoo's systray) in the order the Menu Designer keeps for everyone (models/topbar.py,
 * owner 2026-10-29): items by their registry key, the hidden ones left out, an item not listed (a module's new icon)
 * on the left as Odoo places it, the user menu (and the phone's menu button) always on the far right. A key of a
 * module not installed is skipped. The company switcher shows its icon only unless "Show company name" is on.
 *
 * The bar's size and colours (owner, 2026-12-21: "menubar scale and color to be defined in the menu customizer"):
 * CSS variables on the page, set only when they differ from the theme's (the bars as they were otherwise), for every
 * top bar to read (Odoo's here in topbar.scss; an app's own bar, e.g. the Staff App's, reads them with its own
 * fallbacks): ``--mtbg-topbar-scale`` (a number, 1 = as designed), ``--mtbg-topbar-bg`` (the background),
 * ``--mtbg-topbar-fg`` (the icons and text). The body gets o_mtbg_topbar_scaled / _bg / _fg with them.
 */
import { reactive, whenReady } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { NavBar } from "@web/webclient/navbar/navbar";

export const TOPBAR_PINNED = ["burger_menu", "web.user_menu"];

// what the server sent (none: a server without it, Odoo's own bar)
export const topbarSettings = reactive({ items: [], company_name: true, ...(session.mtbg_topbar || {}) });

/** ``items``: Odoo's systray items left to right ({key, ...}); returns them in the kept order. */
export function orderTopbar(items, settings) {
    const byKey = new Map(items.map((item) => [item.key, item]));
    const listed = new Set(settings.items.map((item) => item.key));
    const others = items.filter((item) => !listed.has(item.key) && !TOPBAR_PINNED.includes(item.key));
    const kept = settings.items.filter((item) => !item.hidden && byKey.has(item.key)).map((item) => byKey.get(item.key));
    const pinned = TOPBAR_PINNED.filter((key) => byKey.has(key)).map((key) => byKey.get(key));
    return [...others, ...kept, ...pinned];
}

export function applyCompanyName() {
    document.body.classList.toggle("o_mtbg_topbar_company_icon", Boolean(session.mtbg_topbar) && !topbarSettings.company_name);
}

/** ``settings``: {scale (percent), color, icon_color}; the variables and classes they give, null: none. */
export function topbarStyle(settings) {
    const scale = Number(settings?.scale) || 100;
    return {
        "--mtbg-topbar-scale": scale !== 100 ? String(Math.round(scale) / 100) : null,
        "--mtbg-topbar-bg": settings?.color || null,
        "--mtbg-topbar-fg": settings?.icon_color || null,
    };
}

const STYLE_CLASSES = {
    "--mtbg-topbar-scale": "o_mtbg_topbar_scaled",
    "--mtbg-topbar-bg": "o_mtbg_topbar_bg",
    "--mtbg-topbar-fg": "o_mtbg_topbar_fg",
};

export function applyTopbarStyle() {
    const root = document.documentElement;
    const style = topbarStyle(session.mtbg_topbar ? topbarSettings : null);
    for (const [name, value] of Object.entries(style)) {
        if (value === null) {
            root.style.removeProperty(name);
        } else {
            root.style.setProperty(name, value);
        }
        document.body?.classList.toggle(STYLE_CLASSES[name], value !== null);
    }
}

/** New settings (the Menu Designer saved them): the top bar redrawn now, other users on their next page load. */
export function setTopbarSettings(settings) {
    Object.assign(topbarSettings, settings);
    session.mtbg_topbar = settings;
    applyCompanyName();
    applyTopbarStyle();
    registry.category("systray").trigger("UPDATE", {});
}

patch(NavBar.prototype, {
    get systrayItems() {
        const items = super.systrayItems;
        return session.mtbg_topbar ? orderTopbar(items, topbarSettings) : items;
    },
});

whenReady(() => {
    applyCompanyName();
    applyTopbarStyle();
});
