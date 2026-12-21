from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, tagged

from ..models.topbar import DEFAULT_ORDER


@tagged('post_install', '-at_install', 'mtbg')
class TestTopbar(TransactionCase):
    """The top bar icons kept for everyone (owner, 2026-10-29)."""

    def setUp(self):
        super().setUp()
        self.Topbar = self.env['mtbg.topbar']
        self.Topbar.mtbg_topbar_reset()

    def test_default(self):
        """Messaging, emails, notifications, visits, the clock, the company; the company name off."""
        settings = self.Topbar.mtbg_topbar_settings()
        self.assertEqual([i['key'] for i in settings['items']], DEFAULT_ORDER)
        self.assertEqual(DEFAULT_ORDER[:5], ['cfd_inbox', 'cfd_mailbox', 'mtbg_tours_alerts.alert_menu',
                                             'cfd_visitors_online', 'mail.activity_menu'])
        self.assertFalse(any(i['hidden'] for i in settings['items']))
        self.assertFalse(settings['company_name'])
        self.assertFalse(settings['phone_menu'], "the phone's side menu as Odoo's")

    def test_save(self):
        """The order and the hidden ones kept; the user menu never (always last), a key once; the switch alone."""
        settings = self.Topbar.mtbg_topbar_save([
            {'key': 'mail.activity_menu'}, {'key': 'cfd_inbox', 'hidden': True}, {'key': 'web.user_menu'},
            {'key': 'mail.activity_menu'}, {'key': 'some_module.icon'}, 'junk'])
        self.assertEqual(settings['items'], [{'key': 'mail.activity_menu', 'hidden': False},
                                             {'key': 'cfd_inbox', 'hidden': True},
                                             {'key': 'some_module.icon', 'hidden': False}])
        settings = self.Topbar.mtbg_topbar_save(company_name=True)
        self.assertTrue(settings['company_name'])
        self.assertEqual(len(settings['items']), 3, "the switch alone leaves the order")
        settings = self.Topbar.mtbg_topbar_save(phone_menu=True)
        self.assertTrue(settings['phone_menu'])
        self.assertTrue(settings['company_name'], "the phone switch alone leaves the company name")
        settings = self.Topbar.mtbg_topbar_reset()
        self.assertEqual([i['key'] for i in settings['items']], DEFAULT_ORDER)
        self.assertFalse(settings['company_name'])
        self.assertFalse(settings['phone_menu'])

    def test_style(self):
        """The bar's size and colours (owner, 2026-12-21): none at first (the bars as designed), kept, cleaned (the
        size between 80% and 140%, colours #rrggbb or the theme's), left alone by the icons' reset, reset on their
        own."""
        self.Topbar.mtbg_topbar_style_reset()
        settings = self.Topbar.mtbg_topbar_settings()
        self.assertEqual((settings['scale'], settings['color'], settings['icon_color']), (100, '', ''))
        settings = self.Topbar.mtbg_topbar_save(scale=115, color='#1F6F43', icon_color='#fff')
        self.assertEqual((settings['scale'], settings['color'], settings['icon_color']), (115, '#1f6f43', '#ffffff'))
        self.assertEqual(len(settings['items']), len(DEFAULT_ORDER), "the icons stay as they are")
        settings = self.Topbar.mtbg_topbar_save(scale=999, color='red')
        self.assertEqual((settings['scale'], settings['color'], settings['icon_color']), (140, '', '#ffffff'))
        self.assertEqual(self.Topbar.mtbg_topbar_save(scale='junk')['scale'], 100)
        self.assertEqual(self.Topbar.mtbg_topbar_save(scale=10)['scale'], 80)
        self.Topbar.mtbg_topbar_save(scale=130, color='#123456')
        # (what the session sends: the browser tests below read it on the page)
        self.assertEqual(self.Topbar.mtbg_topbar_settings()['scale'], 130)
        self.assertEqual(self.Topbar.mtbg_topbar_settings()['color'], '#123456')
        settings = self.Topbar.mtbg_topbar_reset()
        self.assertEqual((settings['scale'], settings['color']), (130, '#123456'), "the icons' reset keeps the look")
        settings = self.Topbar.mtbg_topbar_style_reset()
        self.assertEqual((settings['scale'], settings['color'], settings['icon_color']), (100, '', ''))
        Param = self.env['ir.config_parameter'].sudo()
        self.assertFalse(Param.get_param('mtbg_tours_content_blocks.topbar_scale'), "the default keeps no value")
        self.Topbar.mtbg_topbar_save(scale=100)
        self.assertFalse(Param.get_param('mtbg_tours_content_blocks.topbar_scale'))

    def test_only_admins(self):
        user = self.env['res.users'].create({'name': 'Top Bar Staff', 'login': 'zz_topbar_staff',
                                             'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        Topbar = self.Topbar.with_user(user)
        self.assertTrue(Topbar.mtbg_topbar_settings()['items'], "everyone reads it")
        with self.assertRaises(AccessError):
            Topbar.mtbg_topbar_save([{'key': 'cfd_inbox'}])
        with self.assertRaises(AccessError):
            Topbar.mtbg_topbar_reset()
        with self.assertRaises(AccessError):
            Topbar.mtbg_topbar_save(phone_menu=True)
        with self.assertRaises(AccessError):
            Topbar.mtbg_topbar_save(scale=130, color='#000000')
        with self.assertRaises(AccessError):
            Topbar.mtbg_topbar_style_reset()


@tagged('post_install', '-at_install', 'mtbg')
class TestTopbarPage(HttpCase):
    """The web client applies it: the order kept, a hidden icon gone, the company name off, the user menu last."""

    def test_order_applied(self):
        self.env['mtbg.topbar'].mtbg_topbar_save(
            [{'key': 'SwitchCompanyMenu'}, {'key': 'mail.activity_menu', 'hidden': True}], company_name=False)
        code = """
            const deadline = Date.now() + 20000;
            (function check() {
                const tray = document.querySelector('.o_menu_systray');
                const kids = tray ? [...tray.children].filter((el) => el.getBoundingClientRect().width > 0) : [];
                const clock = tray && tray.querySelector('.fa-clock-o');
                const company = tray && tray.querySelector('.o_switch_company_menu');
                const user = tray && tray.querySelector('.o_user_menu');
                const iconOnly = document.body.classList.contains('o_mtbg_topbar_company_icon');
                if (kids.length && !clock && iconOnly && user && kids[kids.length - 1] === user
                        && (!company || kids.indexOf(company) === kids.length - 2)) {
                    console.log('test successful');
                    return;
                }
                if (Date.now() > deadline) {
                    console.error('kids: ' + kids.map((el) => el.className).join(' | ') + ' clock: ' + !!clock + ' iconOnly: ' + iconOnly);
                } else {
                    setTimeout(check, 300);
                }
            })();
        """
        self.browser_js('/odoo', code, ready="document.readyState === 'complete'", login='admin', timeout=90)


STYLE_CODE = """
    const want = WANT;  // {zoom, bg, fg} or null: Odoo's bar as designed
    const deadline = Date.now() + 20000;
    (function check() {
        const bar = document.querySelector('.o_main_navbar');
        const tray = bar && bar.querySelector('.o_menu_systray');
        const kids = tray ? [...tray.children].filter((el) => el.getBoundingClientRect().width > 0) : [];
        if (bar && kids.length) {
            const style = getComputedStyle(bar);
            const root = document.documentElement.style;
            const right = Math.max(0, ...kids.map((el) => el.getBoundingClientRect().right));
            const problems = [];
            if (right > window.innerWidth + 1) { problems.push('icons past the edge: ' + right); }
            if (want === null) {
                if (root.getPropertyValue('--mtbg-topbar-scale') || root.getPropertyValue('--mtbg-topbar-bg')) {
                    problems.push('variables set'); }
                if (document.body.className.match(/o_mtbg_topbar_(scaled|bg|fg)/)) { problems.push('classes set'); }
                if (style.zoom !== '1') { problems.push('zoom ' + style.zoom); }
            } else {
                if (Math.abs(parseFloat(style.zoom) - want.zoom) > 0.001) { problems.push('zoom ' + style.zoom); }
                if (style.backgroundColor !== want.bg) { problems.push('background ' + style.backgroundColor); }
                const icon = tray.querySelector('button i.fa, a i.fa');
                if (icon && getComputedStyle(icon).color !== want.fg) { problems.push('icon ' + getComputedStyle(icon).color); }
            }
            if (!problems.length) { console.log('test successful'); return; }
            if (Date.now() > deadline) { console.error('top bar look: ' + problems.join(' ; ')); return; }
        } else if (Date.now() > deadline) {
            console.error('no top bar'); return;
        }
        setTimeout(check, 300);
    })();
"""


@tagged('post_install', '-at_install', 'mtbg')
class TestTopbarLook(HttpCase):
    """The bar's size and colours reach Odoo's top bar (owner, 2026-12-21); none set: Odoo's bar as it was."""

    def test_default_untouched(self):
        self.env['mtbg.topbar'].mtbg_topbar_style_reset()
        self.browser_js('/odoo', STYLE_CODE.replace('WANT', 'null'), ready="document.readyState === 'complete'",
                        login='admin', timeout=90)

    def test_applied(self):
        self.env['mtbg.topbar'].mtbg_topbar_save(scale=130, color='#1f6f43', icon_color='#ffffff')
        want = "{zoom: 1.3, bg: 'rgb(31, 111, 67)', fg: 'rgb(255, 255, 255)'}"
        self.browser_js('/odoo', STYLE_CODE.replace('WANT', want), ready="document.readyState === 'complete'",
                        login='admin', timeout=90)


@tagged('post_install', '-at_install', 'mtbg')
class TestTopbarLookPhone(HttpCase):
    """On a 360px phone the biggest size is held at 115%: the icons still fit."""
    browser_size = '360x640'
    touch_enabled = True

    def test_phone_clamped(self):
        self.env['mtbg.topbar'].mtbg_topbar_save(scale=140, color='#1f6f43', icon_color='#ffffff')
        want = "{zoom: 1.15, bg: 'rgb(31, 111, 67)', fg: 'rgb(255, 255, 255)'}"
        self.browser_js('/odoo', STYLE_CODE.replace('WANT', want), ready="document.readyState === 'complete'",
                        login='admin', timeout=90)


@tagged('post_install', '-at_install', 'mtbg')
class TestTopbarPhone(HttpCase):
    """On a phone the top bar still fits: the icons in the kept order, the phone's menu button last, nothing past the
    screen's edge."""
    browser_size = '390x844'
    touch_enabled = True

    def test_phone(self):
        self.env['mtbg.topbar'].mtbg_topbar_reset()
        code = """
            const deadline = Date.now() + 20000;
            (function check() {
                const tray = document.querySelector('.o_menu_systray');
                const kids = tray ? [...tray.children].filter((el) => el.getBoundingClientRect().width > 0) : [];
                const last = kids[kids.length - 1];
                const right = Math.max(0, ...kids.map((el) => el.getBoundingClientRect().right));
                const burger = last && last.querySelector('.o_mobile_menu_toggle');
                if (kids.length > 1 && right <= window.innerWidth + 1 && burger) {
                    console.log('test successful');
                    return;
                }
                if (Date.now() > deadline) {
                    console.error('kids: ' + kids.map((el) => el.className).join(' | ') + ' right: ' + right + ' width: ' + window.innerWidth);
                } else {
                    setTimeout(check, 300);
                }
            })();
        """
        self.browser_js('/odoo', code, ready="document.readyState === 'complete'", login='admin', timeout=90)


@tagged('post_install', '-at_install', 'mtbg')
class TestTopbarBubbles(HttpCase):
    """A bubble with "125" stays readable: in its button's room, never under the next icon (www 2026-10-29)."""

    def test_bubble_room(self):
        self.env['mtbg.topbar'].mtbg_topbar_reset()
        code = """
            const deadline = Date.now() + 20000;
            (function check() {
                const tray = document.querySelector('.o_menu_systray');
                const kids = tray ? [...tray.children].filter((el) => el.getBoundingClientRect().width > 0) : [];
                const clock = tray && tray.querySelector('.fa-clock-o');
                if (clock && kids.length > 2) {
                    const button = clock.parentElement;
                    let badge = button.querySelector(':scope > .badge');
                    if (!badge) {
                        badge = document.createElement('span');
                        badge.className = 'badge rounded-pill';
                        button.appendChild(badge);
                    }
                    badge.textContent = '125';
                    const item = kids.find((el) => el.contains(button));
                    const next = kids[kids.indexOf(item) + 1];
                    const b = badge.getBoundingClientRect();
                    const nextIcon = next && next.querySelector('i.fa, img');
                    const clear = !nextIcon || nextIcon.getBoundingClientRect().left >= b.right;
                    const size = parseFloat(getComputedStyle(badge).fontSize);
                    if (clear && size >= 11.5 && b.right <= item.getBoundingClientRect().right + 1) {
                        console.log('test successful');
                        return;
                    }
                    if (Date.now() > deadline) {
                        console.error('badge ' + JSON.stringify(b) + ' size ' + size + ' clear ' + clear);
                        return;
                    }
                }
                if (Date.now() > deadline) {
                    console.error('no clock in the top bar: ' + kids.map((el) => el.className).join(' | '));
                } else {
                    setTimeout(check, 300);
                }
            })();
        """
        self.browser_js('/odoo', code, ready="document.readyState === 'complete'", login='admin', timeout=90)


@tagged('post_install', '-at_install', 'mtbg')
class TestPhoneMenu(HttpCase):
    """The phone's side menu with every menu (0.11.6, owner 2026-11-21: "everything that is horizontal on the main
    menu is in the vertical (icon) menu on the mobile backend"): every page of every app's top bar has its row (a
    menu under one that opens the same page left out), at 390 and 360 px; off, Odoo's own; a computer's top bar
    unchanged."""
    browser_size = '390x844'
    touch_enabled = True

    def setUp(self):
        super().setUp()
        self.env['mtbg.topbar'].mtbg_topbar_reset()

    def check(self, size=None, tour='mtbg_phone_menu'):
        if size:
            self.browser_size = size
        self.start_tour('/odoo', tour, login='admin')

    def test_phone_390(self):
        self.env['mtbg.menu.preset'].mtbg_preset_apply('phone_menu')
        self.check()

    def test_phone_360(self):
        self.env['mtbg.menu.preset'].mtbg_preset_apply('phone_menu')
        self.check('360x640')

    def test_off(self):
        self.check(tour='mtbg_phone_menu_off')


@tagged('post_install', '-at_install', 'mtbg')
class TestPhoneMenuDesktop(HttpCase):
    """On a computer, with the phone preset on: the top bar's menus are Odoo's, no phone menu."""

    def test_desktop(self):
        self.env['mtbg.menu.preset'].mtbg_preset_apply('phone_menu')
        self.start_tour('/odoo', 'mtbg_phone_menu_desktop', login='admin')
