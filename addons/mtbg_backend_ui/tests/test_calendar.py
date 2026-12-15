from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged


def rate_feed(self):
    """A sample feed: a sample currency's rates by their day (``res.currency.rate.name``), for these tests only."""
    return [{'code': 'sample_dates', 'name': "Sample dates", 'group': 'samples', 'color': '#2e7d32',
             'date_start': 'name', 'domain': [('currency_id.name', 'in', ('XSA', 'XSB'))], 'title': 'currency_id',
             'detail': 'rate'}]


class CalendarFeedCase:

    def start_feed(self, day=date(2037, 3, 21)):
        Rate = type(self.env['res.currency.rate'])
        self.startPatcher(patch.object(Rate, '_mtbg_calendar_feeds', rate_feed, create=True))
        self.env.registry.clear_cache()
        self.addCleanup(self.env.registry.clear_cache)
        currency = self.env['res.currency'].create({'name': 'XSA', 'symbol': 'S1'})
        other = self.env['res.currency'].create({'name': 'XSB', 'symbol': 'S2'})
        Rate = self.env['res.currency.rate']
        self.anna = Rate.create({'currency_id': currency.id, 'name': day, 'rate': 2.0})
        Rate.create({'currency_id': other.id, 'name': date(2037, 5, 1), 'rate': 3.0})
        Rate.create({'currency_id': self.env.company.currency_id.id, 'name': date(2037, 3, 22), 'rate': 1.0})


@tagged('post_install', '-at_install', 'mtbg')
class TestCalendar(CalendarFeedCase, TransactionCase):
    """The operations calendar (moved from Tours Core, Admin Look 19.0.0.5.0): models broadcast feeds, each gets a
    layer, switched on and off per person; entries in a range; what an entry opens."""

    def setUp(self):
        super().setUp()
        self.start_feed()
        self.Calendar = self.env['mtbg.calendar']

    def test_feed_found_and_layer_made(self):
        Layer = self.env['mtbg.calendar.layer']
        self.assertIn('res.currency.rate', Layer._mtbg_feed_models())
        self.assertNotIn('res.users', Layer._mtbg_feed_models(), "only models that broadcast")
        layers = {l['code']: l for l in self.Calendar.mtbg_get_layers()}
        self.assertEqual((layers['sample_dates']['group'], layers['sample_dates']['group_name'], layers['sample_dates']['color']),
                         ('samples', 'Samples', '#2e7d32'))
        self.assertTrue(Layer.search([('code', '=', 'sample_dates')]).ready)

    def test_groups_hook(self):
        Layer = type(self.env['mtbg.calendar.layer'])
        with patch.object(Layer, '_mtbg_calendar_groups', lambda self: [('samples', "Sample things")]):
            layers = {l['code']: l for l in self.Calendar.mtbg_get_layers()}
            self.assertEqual(layers['sample_dates']['group_name'], "Sample things")

    def test_entries_search_and_open(self):
        events = self.Calendar.mtbg_get_events('2037-03-01', '2037-03-31', ['sample_dates'])
        self.assertEqual([e['title'] for e in events], ['XSA'])
        first = events[0]
        self.assertEqual((first['start'], first['all_day'], first['detail'], first['res_id'], first['layer']),
                         ('2037-03-21', True, '2.0', self.anna.id, 'Sample dates'))
        self.assertFalse(self.Calendar.mtbg_get_events('2037-03-01', '2037-03-31', ['sample_dates'], ['nobody']))
        target = {'res_model': 'res.currency.rate', 'res_id': self.anna.id}
        action = self.Calendar.mtbg_open_event('sample_dates', target)
        self.assertEqual((action['res_model'], action['res_id']), ('res.currency.rate', self.anna.id))
        with self.assertRaises(UserError):
            self.Calendar.mtbg_open_event('no_such_layer', target)

    def test_layers_per_user(self):
        self.Calendar.mtbg_get_layers()
        self.Calendar.mtbg_set_layers(['sample_dates'], False)
        self.assertFalse({l['code']: l for l in self.Calendar.mtbg_get_layers()}['sample_dates']['on'])
        self.assertFalse([e for e in self.Calendar.mtbg_get_events('2037-03-21', '2037-03-21')
                          if e['code'] == 'sample_dates'], "switched off: not loaded")
        someone = self.env['res.users'].create({'name': 'Layer Sample User', 'login': 'layer_sample_user',
                                                'group_ids': [(4, self.env.ref('base.group_user').id)]})
        self.assertTrue({l['code']: l for l in self.Calendar.with_user(someone).mtbg_get_layers()}['sample_dates']['on'],
                        "per person")
        layer = self.env['mtbg.calendar.layer'].search([('code', '=', 'sample_dates')])
        layer.user_ids = someone
        self.assertNotIn('sample_dates', [l['code'] for l in self.Calendar.mtbg_get_layers()], "shown to others only")


@tagged('post_install', '-at_install', 'mtbg')
class TestCalendarScreen(CalendarFeedCase, HttpCase):

    def test_layers_bar_list_timeline(self):
        """The layers on the left: switching one off empties it; the List and the Timeline show the same entries."""
        from odoo import fields
        self.start_feed(fields.Date.today())
        code = """
            const deadline = Date.now() + 25000;
            const has = () => [...document.querySelectorAll('.fc-event')].some((e) => e.textContent.includes('XSA'));
            const layer = () => [...document.querySelectorAll('.o_mtbg_ops_layer')].find((l) => l.textContent.includes('Sample dates'));
            let step = 0;
            (function check() {
                if (Date.now() > deadline) { return console.error('stuck at step ' + step); }
                if (step === 0 && layer() && has()) { layer().querySelector('input').click(); step = 1; }
                else if (step === 1 && !has()) { layer().querySelector('input').click(); step = 2; }
                else if (step === 2 && has()) {
                    [...document.querySelectorAll('.o_mtbg_ops_views button')].find((b) => b.title === 'List').click();
                    step = 3;
                } else if (step === 3 && document.querySelector('.o_mtbg_ops_list')?.textContent.includes('XSA')) {
                    [...document.querySelectorAll('.o_mtbg_ops_views button')].find((b) => b.title === 'Timeline').click();
                    step = 4;
                } else if (step === 4 && [...document.querySelectorAll('.o_mtbg_tl_bar')].some((b) => b.textContent.includes('XSA'))) {
                    [...document.querySelectorAll('.o_mtbg_ops_views button')].find((b) => b.title === 'Calendar').click();
                    return console.log('test successful');
                }
                setTimeout(check, 300);
            })();
        """
        self.browser_js('/odoo/action-mtbg_backend_ui.action_operations_calendar', code,
                        ready="document.readyState === 'complete'", login='admin', timeout=90)
