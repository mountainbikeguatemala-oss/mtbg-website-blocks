"""Merge duplicates automatically (0.7.0, owner 2026-12-15): a contact created or given an email / phone that another
active contact has is merged with it at once (the one edited kept, never blanked out); the cases never merged are
flagged; Deduplicate now merges the duplicates already there (the most complete kept). Nothing is sent."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models.contact_merge import phone_key


@tagged('post_install', '-at_install')
class TestContactMerge(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Rule = cls.env['mtbg.crm.rule']
        cls.Rule._mtbg_sync_sources()
        cls.rule = cls.Rule.search([('code', '=', 'merge_duplicates')])
        cls.admin = cls.env.ref('base.user_admin')
        cls.Partner = cls.env['res.partner']
        cls.netfor = cls.Partner.create({'name': 'Netfor Merge Test', 'is_company': True})

    def _on(self, match='both'):
        self.env['ir.config_parameter'].sudo().set_param('mtbg_tours_crm_rules.merge_match', match)
        self.rule.enabled = True

    def _changes(self, kind='merge'):
        return self.env['mtbg.crm.rule.change'].search([('rule_id', '=', self.rule.id), ('kind', '=', kind),
                                                        ('dry_run', '=', False)])

    def _flags(self, one, two):
        low, high = sorted((one.id, two.id))
        return self.env['mtbg.crm.duplicate'].search([('res_model', '=', 'res.partner'), ('res_id', '=', low),
                                                      ('other_id', '=', high)])

    # -- the rule ----------------------------------------------------------------------------------------------

    def test_rule_synced_off(self):
        self.assertTrue(self.rule)
        self.assertFalse(self.rule.enabled)
        self.assertFalse(self.rule.once)
        self.assertIn('cannot be undone', self.rule.description)
        self.assertEqual(self.rule.merge_match, 'both')

    def test_rule_off_nothing_happens(self):
        a = self.Partner.create({'name': 'Off Merge', 'parent_id': self.netfor.id})
        b = self.Partner.create({'name': 'Off Merge', 'email': 'off@merge-test.example'})
        a.email = 'off@merge-test.example'
        self.assertTrue(a.exists() and b.exists(), "off: nothing merged")

    # -- the Russell case --------------------------------------------------------------------------------------

    def test_russell_email_written_merges_at_once(self):
        self._on()
        a = self.Partner.create({'name': 'Russell Potts', 'parent_id': self.netfor.id, 'function': 'IT'})
        b = self.Partner.create({'name': 'Russell Potts', 'email': 'rpotts@merge-test.example',
                                 'phone': '+1 317 555 0142'})
        self.assertTrue(b.exists(), "b alone: nothing to merge")
        note = b.message_post(body="Re: the quote", message_type='comment')
        b_id = b.id
        a.write({'email': 'RPotts@merge-test.example'})
        self.assertFalse(b.exists(), "b merged into a at once")
        self.assertEqual(note.res_id, a.id, "b's chatter is on a")
        self.assertEqual(a.parent_id, self.netfor, "a keeps its company")
        self.assertEqual(a.function, 'IT')
        self.assertEqual(a.email, 'RPotts@merge-test.example', "a's own email stays")
        self.assertEqual(a.phone, '+1 317 555 0142', "an empty detail filled from b")
        change = self._changes()
        self.assertEqual(len(change), 1)
        self.assertEqual(change.res_id, a.id)
        self.assertIn('Merged #%s Russell Potts into #%s Russell Potts' % (b_id, a.id), change.note)
        self.assertIn('cannot be undone', change.note)
        self.assertIn('chatter message', change.note)
        logged = a.message_ids.filtered(lambda m: 'Merged #%s' % b_id in (m.body or ''))
        self.assertTrue(logged, "the merge in a's chatter")
        with self.assertRaises(UserError):
            change.action_mtbg_undo()

    def test_created_contact_is_kept(self):
        self._on()
        old = self.Partner.create({'name': 'Old Merge', 'email': 'created@merge-test.example', 'city': 'Antigua'})
        new = self.Partner.create({'name': 'New Merge', 'email': 'created@merge-test.example'})
        self.assertFalse(old.exists())
        self.assertEqual(new.name, 'New Merge', "never overwritten")
        self.assertEqual(new.city, 'Antigua', "filled")

    # -- phones ------------------------------------------------------------------------------------------------

    def test_phone_keys(self):
        self.assertEqual(phone_key('+1 (317) 555-0142'), phone_key('317.555.0142'))
        self.assertEqual(phone_key('+1 (317) 555-0142'), '3175550142')
        self.assertEqual(phone_key('0050255551234'), phone_key('+502 5555 1234'))
        self.assertEqual(phone_key('+502 5555 1234'), phone_key('5555-1234', 'GT'))
        self.assertEqual(phone_key('12345'), '', "under 7 digits: no match")

    def test_phone_match(self):
        self._on('phone')
        a = self.Partner.create({'name': 'Phone Merge', 'phone': '+1 (317) 555-0199', 'city': 'Indy'})
        b = self.Partner.create({'name': 'Phone Merge B', 'email': 'pm@merge-test.example'})
        b.phone = '317.555.0199'
        self.assertFalse(a.exists(), "the same phone: merged into the one edited")
        self.assertEqual(b.city, 'Indy')
        short_a = self.Partner.create({'name': 'Short', 'phone': '12345'})
        short_b = self.Partner.create({'name': 'Short 2', 'phone': '12-345'})
        self.assertTrue(short_a.exists() and short_b.exists(), "short numbers never match")

    def test_email_only_setting_ignores_phone(self):
        self._on('email')
        a = self.Partner.create({'name': 'Email Only', 'phone': '+1 317 555 0111'})
        b = self.Partner.create({'name': 'Email Only', 'phone': '+1 317 555 0111'})
        self.assertTrue(a.exists() and b.exists())

    def test_company_line_is_not_a_match(self):
        self._on('phone')
        self.netfor.phone = '+1 317 555 0100'
        a = self.Partner.create({'name': 'Worker One', 'parent_id': self.netfor.id, 'phone': '+1 317 555 0100'})
        b = self.Partner.create({'name': 'Worker Two', 'parent_id': self.netfor.id, 'phone': '+1 317 555 0100'})
        self.assertTrue(a.exists() and b.exists(), "the office line is not the person's")

    # -- never merged: flagged ---------------------------------------------------------------------------------

    def test_company_and_person_flagged(self):
        self._on()
        company = self.Partner.create({'name': 'Flag Co', 'is_company': True, 'email': 'flag@merge-test.example'})
        person = self.Partner.create({'name': 'Flag Person', 'email': 'flag@merge-test.example'})
        self.assertTrue(company.exists() and person.exists())
        flag = self._flags(company, person)
        self.assertTrue(flag)
        self.assertIn('company and a person', flag.note)
        self.assertTrue(self._changes('duplicate'))

    def test_different_companies_flagged(self):
        self._on()
        other_co = self.Partner.create({'name': 'Other Co', 'is_company': True})
        a = self.Partner.create({'name': 'Two Jobs', 'parent_id': self.netfor.id, 'email': 'jobs@merge-test.example'})
        b = self.Partner.create({'name': 'Two Jobs', 'parent_id': other_co.id, 'email': 'jobs@merge-test.example'})
        self.assertTrue(a.exists() and b.exists())
        self.assertIn('different companies', self._flags(a, b).note)

    def test_user_contact_flagged(self):
        self._on()
        user = self.env['res.users'].create({'name': 'Merge User', 'login': 'merge-user@merge-test.example',
                                             'email': 'merge-user@merge-test.example'})
        other = self.Partner.create({'name': 'Merge User', 'email': 'merge-user@merge-test.example'})
        self.assertTrue(user.partner_id.exists() and other.exists())
        self.assertIn("user's contact", self._flags(user.partner_id, other).note)

    def test_other_database_company_flagged(self):
        self._on()
        second = self.env['res.company'].create({'name': 'Second Merge Co'})
        a = self.Partner.create({'name': 'Cross', 'email': 'cross@merge-test.example',
                                 'company_id': self.env.company.id})
        b = self.Partner.create({'name': 'Cross', 'email': 'cross@merge-test.example', 'company_id': second.id})
        self.assertTrue(a.exists() and b.exists())
        self.assertIn('different companies of this database', self._flags(a, b).note)

    def test_different_emails_same_phone_flagged(self):
        self._on()
        a = self.Partner.create({'name': 'Spouse One', 'email': 'one@merge-test.example', 'phone': '+1 317 555 0177'})
        b = self.Partner.create({'name': 'Spouse Two', 'email': 'two@merge-test.example', 'phone': '+1 317 555 0177'})
        self.assertTrue(a.exists() and b.exists())
        self.assertIn('different emails', self._flags(a, b).note)

    def test_odoo_refusal_flagged(self):
        """A person and their own contact person (Odoo's merge refuses it too): flagged."""
        self._on()
        boss = self.Partner.create({'name': 'Boss', 'email': 'boss@merge-test.example'})
        helper = self.Partner.create({'name': 'Boss Helper', 'parent_id': boss.id})
        helper.email = 'boss@merge-test.example'
        self.assertTrue(boss.exists() and helper.exists())
        self.assertTrue(self._flags(boss, helper))

    # -- Deduplicate now -----------------------------------------------------------------------------------------

    def test_dedupe_now_survivor_and_dry_run(self):
        # the rule is off: Deduplicate now is a click of its own
        thin = self.Partner.create({'name': 'Bulk Merge', 'email': 'bulk@merge-test.example'})
        full = self.Partner.create({'name': 'Bulk Merge', 'email': 'bulk@merge-test.example',
                                    'phone': '+1 317 555 0123', 'city': 'Indy', 'street': 'Main St'})
        by_phone = self.Partner.create({'name': 'B. Merge', 'phone': '317 555 0123'})
        tie_old = self.Partner.create({'name': 'Tie Merge', 'email': 'tie@merge-test.example'})
        tie_co = self.Partner.create({'name': 'Tie Merge', 'email': 'tie@merge-test.example',
                                      'parent_id': self.netfor.id})
        action = self.rule.with_user(self.admin).action_mtbg_dedupe_now()
        run = self.env['mtbg.crm.rule.run'].browse(action['res_id'])
        self.assertTrue(run.dry_run)
        self.assertTrue(thin.exists() and by_phone.exists() and tie_old.exists(), "a dry run merges nothing")
        merges = run.change_ids.filtered(lambda c: c.kind == 'merge')
        self.assertEqual(set(merges.mapped('res_id')) & {full.id, tie_co.id, thin.id}, {full.id, tie_co.id})
        self.assertTrue(all(n.startswith('Would merge') for n in merges.mapped('note')))
        run.with_user(self.admin).action_mtbg_merge_now()
        self.assertFalse(thin.exists() or by_phone.exists(), "merged into the most complete")
        self.assertTrue(full.exists())
        self.assertFalse(tie_old.exists(), "a tie: the one with a company kept")
        self.assertTrue(tie_co.exists())

    def test_dedupe_tie_oldest(self):
        first = self.Partner.create({'name': 'Oldest Merge', 'email': 'oldest@merge-test.example'})
        second = self.Partner.create({'name': 'Oldest Merge', 'email': 'oldest@merge-test.example'})
        self.assertEqual((first | second)._mtbg_merge_survivor(), first)

    def test_list_action_scope(self):
        a = self.Partner.create({'name': 'Scope Merge', 'email': 'scope@merge-test.example'})
        b = self.Partner.create({'name': 'Scope Merge', 'email': 'scope@merge-test.example'})
        c = self.Partner.create({'name': 'Out Of Scope', 'email': 'outside@merge-test.example'})
        d = self.Partner.create({'name': 'Out Of Scope', 'email': 'outside@merge-test.example'})
        action = self.env.ref('mtbg_tours_crm_rules.action_contact_merge_duplicates').with_user(self.admin) \
            .with_context(active_model='res.partner', active_ids=a.ids, active_id=a.id).run()
        run = self.env['mtbg.crm.rule.run'].browse(action['res_id'])
        self.assertEqual(run.merge_scope, a.ids)
        run.with_user(self.admin).action_mtbg_merge_now()
        self.assertEqual(len((a | b).exists()), 1, "the group of the contact picked merged")
        self.assertTrue(c.exists() and d.exists(), "another group left alone")

    def test_page_dry_run_and_merge_now(self):
        a = self.Partner.create({'name': 'Page Merge', 'email': 'page@merge-test.example'})
        b = self.Partner.create({'name': 'Page Merge', 'email': 'page@merge-test.example'})
        Rule = self.Rule.with_user(self.admin)
        dry = Rule.mtbg_crm_dry_run(self.rule.id)
        self.assertTrue(dry['can_merge'])
        self.assertTrue(a.exists() and b.exists())
        Rule.mtbg_save_crm_rule(self.rule.id, {'merge_match': 'phone'})
        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param('mtbg_tours_crm_rules.merge_match'),
                         'phone')
        Rule.mtbg_save_crm_rule(self.rule.id, {'merge_match': 'email'})
        done = Rule.mtbg_crm_merge_now(self.rule.id)
        self.assertTrue(done['done'])
        self.assertEqual(len((a | b).exists()), 1)

    # -- the Communication Flows (when installed) ----------------------------------------------------------------

    def test_conversations_move_with_the_merge(self):
        if 'omni.conversation' not in self.env:
            self.skipTest("the Communication Flow Designer is not installed")
        self._on()
        a = self.Partner.create({'name': 'Russell Feed', 'parent_id': self.netfor.id})
        b = self.Partner.create({'name': 'Russell Feed', 'email': 'rfeed@merge-test.example'})
        conversation = self.env['omni.conversation'].create({
            'name': 'Re: quote', 'channel': 'email', 'account_ref': 'info@merge-test.example',
            'external_id': '<thread-merge-test@example>', 'partner_id': b.id})
        Message = self.env['omni.message']
        for n in range(3):
            Message._omni_upsert(conversation, {'external_id': 'm%s' % n, 'direction': 'in', 'body': 'hello %s' % n,
                                                'sent_at': '2026-12-01 10:0%s:00' % n, 'author_name': 'Russell'})
        OptOut = self.env['cfd.opt.out']
        channels = [c for c, _l in OptOut._fields['channel']._description_selection(self.env)][:2]
        OptOut.create({'partner_id': b.id, 'channel': channels[0]})
        OptOut.create({'partner_id': a.id, 'channel': channels[0]})
        if len(channels) > 1:
            OptOut.create({'partner_id': b.id, 'channel': channels[1]})
        a.email = 'rfeed@merge-test.example'
        self.assertFalse(b.exists())
        self.assertEqual(conversation.partner_id, a, "b's conversation is a's")
        self.env.cr.execute("SELECT count(*) FROM omni_message WHERE conversation_id = %s AND partner_id = %s",
                            [conversation.id, a.id])
        self.assertEqual(self.env.cr.fetchone()[0], 3, "its messages too (the stored contact)")
        self.assertEqual(Message.search_count(Message._cfd_family_domain(a)), 3, "a's feed shows them")
        self.assertEqual(a.cfd_c360_message_count, 3, "the feed's count refreshed")
        self.assertIn('1 email conversation', self._changes().note)
        self.assertIn('3 messages', self._changes().note)
        self.assertEqual(set(OptOut.search([('partner_id', '=', a.id)]).mapped('channel')), set(channels),
                         "an opt-out of another channel kept (only the clashing one dropped)")

    def test_two_conversations_same_channel_stay_two(self):
        if 'omni.conversation' not in self.env:
            self.skipTest("the Communication Flow Designer is not installed")
        self._on()
        a = self.Partner.create({'name': 'Two Threads', 'email': 'threads@merge-test.example'})
        Conversation = self.env['omni.conversation']
        mine = Conversation.create({'name': 'One', 'channel': 'email', 'account_ref': 'info@merge-test.example',
                                    'external_id': '<one@merge-test>', 'partner_id': a.id})
        b = self.Partner.create({'name': 'Two Threads B'})
        theirs = Conversation.create({'name': 'Two', 'channel': 'email', 'account_ref': 'info@merge-test.example',
                                      'external_id': '<two@merge-test>', 'partner_id': b.id})
        b.email = 'threads@merge-test.example'  # b edited: a merged into b
        self.assertFalse(a.exists())
        self.assertEqual((mine | theirs).partner_id, b, "both conversations on the one kept")
