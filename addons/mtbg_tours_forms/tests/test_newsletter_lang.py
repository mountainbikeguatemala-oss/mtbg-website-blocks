from contextlib import nullcontext
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'mtbg')
class TestNewsletterLanguage(TransactionCase):
    """19.0.0.8.4: the newsletter sets the contact's language only while it is open; one staff set is kept."""

    def setUp(self):
        super().setUp()
        self.env['res.lang']._activate_lang('es_ES')
        self.Fields = self.env['mtbg.form.fields']
        self.Partner = self.env['res.partner']
        self.default = self.env['ir.default'].sudo()._get('res.partner', 'lang') or \
            self.env.company.partner_id.lang or 'en_US'
        self.other = 'es_ES' if self.default != 'es_ES' else 'en_US'
        self.short = {'es_ES': 'es', 'en_US': 'en'}

    def _known(self, name, lang, **extra):
        """A contact made before this request (an older create date)."""
        partner = self.Partner.create(dict({'name': name, 'email': '%s@example.com' % name.lower().replace(' ', '.'),
                                            'lang': lang}, **extra))
        self.env.cr.execute("UPDATE res_partner SET create_date = now() - interval '2 days' WHERE id = %s",
                            [partner.id])
        partner.invalidate_recordset(['create_date'])
        return partner

    def _without_rule(self):
        """Forms without Tours Core: no ``_mtbg_lang_open``."""
        return patch.object(type(self.Partner), '_mtbg_lang_open', None, create=True)

    def _with_rule(self, answer):
        calls = []

        def rule(partner):
            calls.append(partner.id)
            return answer
        return patch.object(type(self.Partner), '_mtbg_lang_open', rule, create=True), calls

    def test_open_language_is_set(self):
        with self._without_rule():
            partner = self._known('Oona Open', self.default)
            self.Fields._mtbg_subscribe_newsletter(partner, {'language': self.short[self.other]})
            self.assertEqual(partner.lang, self.other, "the default language is still open")
            empty = self._known('Ezra Empty', False)
            self.Fields._mtbg_subscribe_newsletter(empty, {'language': self.short[self.other]})
            self.assertEqual(empty.lang, self.other, "an empty language is open")

    def test_hand_set_language_is_kept(self):
        with self._without_rule():
            partner = self._known('Hugo Hand', self.other)
            self.Fields._mtbg_subscribe_newsletter(partner, {'language': self.short[self.default]})
            self.assertEqual(partner.lang, self.other, "a language someone chose is not changed")
            self.assertTrue(partner.mtbg_newsletter, "still subscribed")
            self.assertIn('Newsletter', partner.category_id.mapped('name'))

    def test_new_contact_gets_the_picked_language(self):
        for mode in ('without', 'installed'):
            email = 'nell.%s@example.com' % mode
            with self._without_rule() if mode == 'without' else nullcontext():
                result = self.Fields.mtbg_newsletter_submit({'name': 'Nell New', 'email': email,
                                                             'language': self.short[self.other]})
            self.assertTrue(result['ok'], result)
            partner = self.Partner.search([('email', '=', email)])
            self.assertEqual(partner.lang, self.other, mode)

    def test_core_rule_is_used_when_there(self):
        partner = self._known('Cora Closed', self.default)
        closed, calls = self._with_rule(False)
        with closed:
            self.Fields._mtbg_subscribe_newsletter(partner, {'language': self.short[self.other]})
        self.assertEqual(calls, [partner.id])
        self.assertEqual(partner.lang, self.default, "Core says chosen: kept, even the default")
        self.assertTrue(partner.mtbg_newsletter)
        chosen = self._known('Otto Opened', self.other)
        opened, calls = self._with_rule(True)
        with opened:
            self.Fields._mtbg_subscribe_newsletter(chosen, {'language': self.short[self.default]})
        self.assertEqual(chosen.lang, self.default, "Core says open: set")

    def test_staff_language_with_core(self):
        if 'mtbg_contact_sources' not in self.Partner._fields:
            self.skipTest("Tours Core not installed")
        partner = self._known('Stan Staff', self.default, mtbg_contact_sources={'lang': 'staff'})
        self.Fields._mtbg_subscribe_newsletter(partner, {'language': self.short[self.other]})
        self.assertEqual(partner.lang, self.default, "staff set it by hand: never changed by the website")
        plain = self._known('Pia Plain', self.default)
        self.Fields._mtbg_subscribe_newsletter(plain, {'language': self.short[self.other]})
        self.assertEqual(plain.lang, self.other, "nobody chose it: set")
