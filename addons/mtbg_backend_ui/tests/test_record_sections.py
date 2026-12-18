from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

SECTIONS = [
    {'key': 'b', 'title': "Second", 'sequence': 20, 'blocks': [{'type': 'facts', 'items': []}]},
    {'key': 'a', 'title': "First", 'sequence': 10, 'blocks': [
        {'type': 'actions', 'items': [{'label': "Do it", 'method': 'action_offered'}]},
        {'type': 'nonsense'},
        {'type': 'donut', 'items': [], 'total': '0'},
    ]},
    {'key': 'side', 'title': "Side", 'area': 'side', 'blocks': [{'type': 'figures', 'items': []}]},
    {'key': 'empty', 'title': "Only unknown blocks", 'blocks': [{'type': 'nonsense'}]},
    {'key': 'tiles', 'title': "Tiles", 'blocks': [{'type': 'tiles', 'items': [
        {'title': "A tile", 'links': [{'label': "Go", 'method': 'action_offered',
                                       'target': {'model': 'res.partner', 'id': 0}}]}]}]},
]


@tagged('post_install', '-at_install', 'mtbg')
class TestRecordSections(TransactionCase):
    """The record sections' server contract (moved from Tours Core, Admin Look 19.0.0.4.0): what the widget reads and
    which buttons it may call."""

    def setUp(self):
        super().setUp()
        self.Mixin = self.registry['mtbg.sections.mixin']
        self.record = self.env['mtbg.sections.mixin'].browse(1)
        self.partner = self.env['res.partner'].create({'name': "Sample Tile Co"})
        sections = [dict(s) for s in SECTIONS]
        sections[-1] = {'key': 'tiles', 'title': "Tiles", 'blocks': [{'type': 'tiles', 'items': [
            {'title': "A tile", 'links': [{'label': "Go", 'method': 'action_tile',
                                           'target': {'model': 'res.partner', 'id': self.partner.id}}]}]}]}
        self.startPatcher(patch.object(self.Mixin, '_mtbg_record_sections', lambda rec: sections, create=True))
        self.calls = []
        self.startPatcher(patch.object(self.Mixin, 'action_offered', lambda rec: self.calls.append('offered') or None,
                                       create=True))
        self.startPatcher(patch.object(self.Mixin, 'action_hidden', lambda rec: {'type': 'ir.actions.act_window_close'},
                                       create=True))

    def test_sections_cleaned_and_ordered(self):
        sections = self.record.mtbg_record_sections()
        self.assertEqual([s['key'] for s in sections], ['a', 'b', 'tiles'], "by sequence (default 100), then key")
        first = sections[0]
        self.assertEqual([b['type'] for b in first['blocks']], ['actions', 'donut'], "unknown blocks dropped")
        self.assertEqual(first['area'], 'main')
        self.assertEqual([s['key'] for s in self.record.mtbg_record_sections('side')], ['side'])
        self.assertEqual([s['key'] for s in self.record.mtbg_record_sections('main', keys=['b'])], ['b'])

    def test_sections_shown_hook(self):
        with patch.object(self.Mixin, '_mtbg_sections_shown', lambda rec, sections: [s for s in sections if s['key'] != 'a']):
            self.assertEqual([s['key'] for s in self.record.mtbg_record_sections()], ['b', 'tiles'])
            with self.assertRaises(UserError, msg="a hidden section's button is not offered"):
                self.record.mtbg_section_call('action_offered')

    def test_only_offered_buttons_run(self):
        self.assertIs(self.record.mtbg_section_call('action_offered'), False, "no action: the page reloads")
        self.assertEqual(self.calls, ['offered'])
        for method in ('action_hidden', '_mtbg_record_sections', 'unlink'):
            with self.assertRaises(UserError):
                self.record.mtbg_section_call(method)

    def test_tile_link_on_its_target(self):
        calls = []
        with patch.object(type(self.partner), 'action_tile', lambda rec: calls.append(rec.id) or {'type': 'x'},
                          create=True):
            target = {'model': 'res.partner', 'id': self.partner.id}
            self.assertEqual(self.record.mtbg_section_call('action_tile', target), {'type': 'x'})
            self.assertEqual(calls, [self.partner.id])
            with self.assertRaises(UserError, msg="another record than the tile's"):
                self.record.mtbg_section_call('action_tile', {'model': 'res.partner', 'id': self.partner.id + 1})

    def test_table_row_action_on_its_target(self):
        """A table row's ``_actions`` (0.6.2): called on its target, never one shown as refused."""
        other = self.env['res.partner'].create({'name': "Sample Refused Co"})
        target = {'model': 'res.partner', 'id': self.partner.id}
        refused = {'model': 'res.partner', 'id': other.id}
        sections = [{'key': 'rows', 'title': "Rows", 'blocks': [{'type': 'table', 'columns': [], 'rows': [
            {'_actions': [{'label': "Delete", 'method': 'action_row', 'target': target, 'confirm': "Sure?"}]},
            {'_actions': [{'label': "Delete", 'method': 'action_row', 'target': refused, 'refused': "Paid."}]}]}]}]
        calls = []
        with patch.object(self.Mixin, '_mtbg_record_sections', lambda rec: sections, create=True), \
                patch.object(type(self.partner), 'action_row', lambda rec: calls.append(rec.id), create=True):
            self.assertIs(self.record.mtbg_section_call('action_row', target), False)
            self.assertEqual(calls, [self.partner.id])
            with self.assertRaises(UserError, msg="a refused button is not offered"):
                self.record.mtbg_section_call('action_row', refused)
            with self.assertRaises(UserError, msg="without its target: not a section button"):
                self.record.mtbg_section_call('action_row')

    def test_donut_helper(self):
        usd = self.env.ref('base.USD')
        block = self.record._mtbg_section_donut([("Fees", 30.0, 'red'), ("Margin", 270.0), ("Odd", 5.0, 'pink')],
                                                300.0, currency=usd, total_label="pay", title="Where it goes")
        self.assertEqual(block['type'], 'donut')
        self.assertEqual([i['tone'] for i in block['items']], ['red', 'orange', 'green'],
                         "a tone of the admin look's, else by position")
        self.assertEqual([i['amount'] for i in block['items']], [30.0, 270.0, 5.0])
        self.assertIn('300.00', block['total'])
        self.assertIn('30.00', block['items'][0]['value'])
        self.assertEqual((block['title'], block['total_label']), ("Where it goes", "pay"))
        self.assertNotIn('note', block)
        self.assertEqual(self.record._mtbg_section_donut([], "n/a")['total'], "n/a")

    def test_value_helpers(self):
        usd = self.env.ref('base.USD')
        self.assertIn('12.50', self.record._mtbg_section_money(12.5, usd))
        self.assertEqual(self.record._mtbg_section_money(3, None), '3.00')
        self.assertEqual(self.record._mtbg_section_date(False), '')
        self.assertEqual(self.record._mtbg_section_choice(self.partner, 'type'), 'Contact')

    def test_ref_helper(self):
        """0.5.1: a cell linking a record (by its name; ``page``: as a page of its own)."""
        ref = self.record._mtbg_section_ref(self.partner)
        self.assertEqual(ref, {'text': self.partner.display_name,
                               'open': {'model': 'res.partner', 'id': self.partner.id}})
        self.assertTrue(self.record._mtbg_section_ref(self.partner, text="X", page=True)['open']['page'])
        self.assertEqual(self.record._mtbg_section_ref(self.env['res.partner']), '')
        self.assertEqual(self.record._mtbg_section_ref(self.env['res.partner'], text="none"), 'none')
