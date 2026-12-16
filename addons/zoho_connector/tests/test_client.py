from datetime import timedelta
from json import dumps as json_dumps, loads as json_loads
from unittest.mock import MagicMock, patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.zoho_connector.services import client as zoho_client
from odoo.addons.zoho_connector.services.client import Zoho, ZohoError, ZohoLimitReached, ZohoWriteBlocked


def answer(status=200, body=None, headers=None):
    res = MagicMock()
    res.status_code, res.headers = status, headers or {}
    res.content = b'{}'
    res.json.return_value = body if body is not None else {'code': 0}
    return res


class ZohoCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ICP = cls.env['ir.config_parameter']
        # a neutral connection: a copy of a site may hold real values
        ICP.search([('key', '=like', 'mtbg\\_tours.zoho\\_%')]).unlink()
        ICP.search([('key', '=like', 'zoho\\_connector.%\\_blocked\\_until')]).unlink()
        for key, value in {'zoho_client_id': 'cid', 'zoho_client_secret': 'secret', 'zoho_refresh_token': 'refresh',
                           'zoho_org_id': 'ORG_BOOKS', 'zoho_expense_org_id': 'ORG_EXP', 'zoho_shifts_org_id': 'ORG_SH',
                           }.items():
            ICP.set_param(f'mtbg_tours.{key}', value)
        cls.env['mtbg.zoho.token']._mtbg_set('TOKEN', 9999999999.0)
        zoho_client._calls.clear()

    def setUp(self):
        super().setUp()
        sleep = patch.object(zoho_client, '_sleep')
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        zoho_client._calls.clear()
        zoho_client._blocked.clear()
        self.addCleanup(zoho_client._blocked.clear)

    def switch(self, app, on=True, writes=False):
        ICP = self.env['ir.config_parameter']
        ICP.set_param(f'mtbg_tours.zoho_{app}_enabled', '1' if on else '0')
        ICP.set_param(f'mtbg_tours.zoho_{app}_writes', '1' if writes else '0')


@tagged('post_install', '-at_install', 'mtbg')
class TestZohoClient(ZohoCase):

    def test_switches_and_writes(self):
        books = Zoho(self.env, 'books')
        self.assertFalse(books.enabled, "every app starts off")
        with patch.object(zoho_client.requests, 'request') as req:
            with self.assertRaisesRegex(ZohoError, 'off or not connected'):
                books.request('GET', 'projects')
            self.switch('books')
            with self.assertRaises(ZohoWriteBlocked):
                books.request('POST', 'projects', json={})
            self.assertFalse(req.called, "nothing reaches Zoho while off or with writes off")
            req.return_value = answer(body={'code': 0, 'projects': []})
            books.request('GET', 'projects')
            self.assertEqual(req.call_count, 1)

    def test_organization_and_base_per_app(self):
        for app in ('books', 'expense', 'shifts'):
            self.switch(app)
        with patch.object(zoho_client.requests, 'request', return_value=answer()) as req:
            Zoho(self.env, 'books').request('GET', 'projects')
            Zoho(self.env, 'expense').request('GET', 'expensereports')
            Zoho(self.env, 'shifts').request('GET', 'settings/jobsites')
        (books, expense, shifts) = req.call_args_list
        self.assertEqual(books.args[1], 'https://www.zohoapis.com/books/v3/projects')
        self.assertEqual(books.kwargs['params']['organization_id'], 'ORG_BOOKS')
        self.assertEqual(expense.args[1], 'https://www.zohoapis.com/expense/v1/expensereports')
        self.assertEqual(expense.kwargs['headers']['X-com-zoho-expense-organizationid'], 'ORG_EXP')
        self.assertEqual(shifts.args[1], 'https://shifts.zoho.com/api/v1/ORG_SH/settings/jobsites')
        self.assertEqual(books.kwargs['headers']['Authorization'], 'Zoho-oauthtoken TOKEN',
                         "the access token Invoices & Payments cached is shared")

    def test_probe_sends_no_paging_to_shifts(self):
        """Check access: Zoho Shifts refuses any parameter it does not know ("Extra parameter found in URL")."""
        with patch.object(zoho_client.requests, 'request', return_value=answer()) as req:
            for app in ('books', 'shifts'):
                self.assertTrue(Zoho(self.env, app).probe()['ok'], app)
        (books, shifts) = req.call_args_list
        self.assertEqual(books.kwargs['params'].get('per_page'), 1)
        self.assertFalse(shifts.kwargs.get('params'), "nothing in the Shifts address but its path")

    def test_file_upload(self):
        """A receipt goes up as a multipart form, never as JSON (Payroll's Record payment)."""
        self.switch('books', writes=True)
        receipt = {'receipt': ('voucher.pdf', b'%PDF-1.4', 'application/pdf')}
        with patch.object(zoho_client.requests, 'request', return_value=answer()) as req:
            Zoho(self.env, 'books').request('POST', 'expenses/1/receipt', files=receipt)
        self.assertEqual(req.call_args.kwargs['files'], receipt)
        self.assertIsNone(req.call_args.kwargs['json'])

    def test_retries_and_no_double_write(self):
        self.switch('books', writes=True)
        books = Zoho(self.env, 'books')
        busy, ok = answer(429, {'code': 44, 'message': 'Too many requests'}, {'Retry-After': '2'}), answer()
        with patch.object(zoho_client.requests, 'request', side_effect=[busy, ok]) as req:
            books.request('POST', 'projects', json={'project_name': 'x'})
        self.assertEqual(req.call_count, 2, "too many requests: the same call again")
        self.sleep.assert_any_call(2.0)
        with patch.object(zoho_client.requests, 'request', side_effect=[answer(500, {'code': 1}), ok]) as req:
            books.request('GET', 'projects')
        self.assertEqual(req.call_count, 2, "a read is tried again after a Zoho failure")
        with patch.object(zoho_client.requests, 'request', side_effect=[answer(500, {'code': 1, 'message': 'boom'})]) as req, \
                self.assertRaisesRegex(ZohoError, 'boom'):
            books.request('POST', 'projects', json={})
        self.assertEqual(req.call_count, 1, "a write is never sent twice")

    def test_daily_limit_not_retried(self):
        self.switch('books')
        books = Zoho(self.env, 'books')
        spent = answer(429, {'code': 45, 'message': 'exceeded the maximum call rate limit of 10,000'})
        with patch.object(zoho_client.requests, 'request', side_effect=[spent]) as req, \
                self.assertRaisesRegex(ZohoError, '10,000'):
            books.request('GET', 'bills')
        self.assertEqual(req.call_count, 1, "the day's calls are used up: no retry")

    def test_daily_limit_blocks_the_app(self):
        """The day's calls used up: no call to that app for an hour (none sent, every worker told), then one again."""
        self.switch('books')
        self.switch('expense')
        books = Zoho(self.env, 'books')
        spent = answer(429, {'code': 45, 'message': 'exceeded the maximum call rate limit of 10,000'})
        with patch.object(zoho_client.requests, 'request', side_effect=[spent]) as req:
            try:  # not assertRaises: it rolls back to a savepoint (as a failed sync does; the block has its own cursor)
                books.request('GET', 'expenses')
            except ZohoLimitReached:
                pass
            else:
                self.fail("the day's limit raises")
            self.assertEqual(req.call_count, 1)
            with self.assertRaisesRegex(ZohoLimitReached, 'not sent'):
                Zoho(self.env, 'books').request('GET', 'contacts')
            self.assertIn('used up', Zoho(self.env, 'books').probe()['message'])
            self.assertEqual(req.call_count, 1, "blocked: no call reaches Zoho")
        until = float(self.env['ir.config_parameter'].get_param('zoho_connector.books_blocked_until'))
        self.assertGreater(until, zoho_client.time.time() + 30 * 60, "0.3.13: until the day starts again")
        zoho_client._blocked.clear()  # another worker: the parameter alone blocks it
        with patch.object(zoho_client.requests, 'request') as req, self.assertRaises(ZohoLimitReached):
            books.request('GET', 'contacts')
        self.assertFalse(req.called)
        with patch.object(zoho_client.requests, 'request', return_value=answer()) as req:
            Zoho(self.env, 'expense').request('GET', 'expensereports')
        self.assertEqual(req.call_count, 1, "another app is not blocked")
        self.env['ir.config_parameter'].set_param('zoho_connector.books_blocked_until',
                                                  str(int(zoho_client.time.time()) - 1))  # the block over
        with patch.object(zoho_client.requests, 'request', return_value=answer()) as req:
            books.request('GET', 'contacts')
        self.assertEqual(req.call_count, 1, "the block over: called again")

    def test_daily_limit_on_a_download(self):
        self.switch('books')
        spent = answer(429, {'code': 45, 'message': 'limit'}, {'Content-Type': 'application/json'})
        with patch.object(zoho_client.requests, 'get', return_value=spent) as get:
            with self.assertRaises(ZohoError):
                Zoho(self.env, 'books').download('expenses/1/receipt')
            self.assertEqual(get.call_count, 1, "not retried")
            with self.assertRaises(ZohoLimitReached):
                Zoho(self.env, 'books').download('expenses/2/receipt')
            self.assertEqual(get.call_count, 1)

    def test_block_leaves_the_linked_site_path(self):
        """A site using a linked site's Zoho login: its calls go there; 0.3.12: once that site answered that the day's
        calls are used up (the only way such a site is blocked), its calls stop here too, the link not asked."""
        self.switch('books')
        books = Zoho(self.env, 'books')
        site = MagicMock()
        books._via = site
        with patch.object(Zoho, '_via_request', return_value={'code': 0, 'ok': 1}) as via:
            self.assertEqual(books.request('GET', 'contacts'), {'code': 0, 'ok': 1})
        self.assertEqual(via.call_count, 1)
        zoho_client._blocked[(self.env.cr.dbname, 'books')] = zoho_client.time.time() + 600
        with patch.object(Zoho, '_via_request', return_value={'code': 0, 'ok': 1}) as via, \
                self.assertRaises(ZohoLimitReached):
            books.request('GET', 'contacts')
        self.assertFalse(via.called)

    def test_unavailable_or_refused(self):
        """0.3.12: Zoho not answering (too many calls, down, no network, the day's limit) is ``ZohoUnavailable``, the
        work waits; Zoho refusing the data stays a plain ZohoError."""
        from odoo.addons.zoho_connector.services.client import ZohoUnavailable, unavailable
        self.switch('books', writes=True)
        books = Zoho(self.env, 'books')
        busy = answer(429, {'code': 44, 'message': 'Too many requests'})
        cases = [([busy] * zoho_client.RETRIES, 'GET', True), ([answer(503, {'code': 1, 'message': 'down'})], 'POST', True),
                 ([zoho_client.requests.ConnectionError('no network')], 'POST', True),
                 ([answer(400, {'code': 1039, 'message': 'Invalid account'})], 'POST', False)]
        for side_effect, method, waits in cases:
            with patch.object(zoho_client.requests, 'request', side_effect=side_effect):
                with self.assertRaises(ZohoError) as caught:
                    books.request(method, 'expenses', json={})
            self.assertEqual(isinstance(caught.exception, ZohoUnavailable), waits, caught.exception)
            self.assertEqual(unavailable(caught.exception), waits, caught.exception)
            self.assertEqual(unavailable(str(caught.exception)), waits, "kept as text too")
        self.assertTrue(issubclass(ZohoLimitReached, ZohoUnavailable))
        self.assertTrue(unavailable("Zoho Books daily call limit reached: POST invoices not sent"), "Invoicing's")
        self.assertFalse(unavailable("Zoho Books POST expenses: 400 1039 Invalid account"))
        with patch.object(zoho_client.requests, 'post', side_effect=zoho_client.requests.Timeout('slow')):
            self.env['mtbg.zoho.token']._mtbg_set('OLD', 1.0)
            with self.assertRaises(ZohoUnavailable):
                books.request('GET', 'contacts')

    def test_reference_waits_while_zoho_does_not_answer(self):
        """0.3.12: calls refused for now (the day's limit, a 429) leave the reference waiting, a note says so, no try
        counted; Zoho down or not reachable keeps its growing wait, its note saying it waits for Zoho; a refusal of
        the data is an error as before. The same whether the extension passes the exception or writes its text."""
        from odoo.addons.zoho_connector.services.client import ZohoUnavailable
        Ref = self.env['mtbg.zoho.ref']
        partner = self.env['res.partner'].create({'name': 'Waiting Vendor'})
        ref = Ref._mtbg_set_failed(partner, 'books', 'test_kind', ZohoLimitReached("Zoho Books: the day's calls are "
                                                                                    "used up; POST expenses not sent"))
        self.assertEqual((ref.state, ref.retry_count), ('waiting', 0))
        self.assertIn('Waiting for Zoho Books', ref.error)
        Ref._mtbg_set_failed(partner, 'books', 'test_kind', ZohoUnavailable("through the linked site: no answer"))
        self.assertEqual((ref.state, ref.retry_count), ('error', 1), "down: tried again after a growing wait")
        self.assertTrue(ref.retry_after)
        self.assertIn('Waiting for Zoho Books', ref.error)
        Ref._mtbg_set_failed(partner, 'books', 'test_kind', ZohoError("Zoho Books POST expenses: 400 1039 Invalid"))
        self.assertEqual((ref.state, ref.retry_count, ref.error), ('error', 2, "Zoho Books POST expenses: 400 1039 "
                                                                               "Invalid"))
        # an extension that writes the error text itself (state='error')
        Ref._mtbg_set(partner, 'books', 'test_kind', state='error', error="Zoho Books POST expenses: 429 44 Too many")
        self.assertEqual((ref.state, ref.retry_count), ('waiting', 0))
        self.assertIn('Waiting for Zoho Books', ref.error)
        Ref._mtbg_set(partner, 'books', 'test_kind', state='error', error="Zoho Books POST expenses: 500 1 boom")
        self.assertEqual((ref.state, ref.retry_count), ('error', 1))
        self.assertIn('Waiting for Zoho Books', ref.error)
        self.assertEqual(ref.error.count('Waiting for'), 1)
        Ref._mtbg_set(partner, 'books', 'test_kind', state='error', error="Zoho Books POST expenses: 400 1 Invalid")
        self.assertEqual((ref.state, ref.error), ('error', "Zoho Books POST expenses: 400 1 Invalid"))
        ref._mtbg_failed(ZohoLimitReached("Zoho Books: the day's calls are used up; DELETE expenses/1 not sent"))
        self.assertEqual((ref.state, ref.retry_count), ('waiting', 0))
        ref._mtbg_failed(ZohoUnavailable("Zoho Books DELETE expenses/1 failed: timed out"))
        self.assertEqual((ref.state, ref.retry_count), ('error', 1))
        self.assertIn('Waiting for Zoho Books', ref.error)

    def test_limit_blocks_until_midnight_guatemala(self):
        """0.3.13: the day's limit blocks until the next midnight in the organization's time zone (default Guatemala:
        06:00 UTC), not for an hour; staff read when it will be sent; the Zoho jobs are triggered for that moment."""
        from datetime import datetime, timezone
        ICP = self.env['ir.config_parameter']
        ICP.set_param('zoho_connector.books_day_tz', '')
        zone, name = zoho_client.day_zone(ICP)
        self.assertEqual(name, 'America/Guatemala')

        def utc(*args):
            return datetime(*args, tzinfo=timezone.utc).timestamp()
        # 2026-12-16 21:47 UTC (15:47 in Guatemala): blocked until 2026-12-17 06:01 UTC
        self.assertEqual(zoho_client.next_reset(zone, utc(2026, 12, 16, 21, 47)), utc(2026, 12, 17, 6, 1))
        # 05:30 UTC (23:30 the day before in Guatemala): the reset half an hour away
        self.assertEqual(zoho_client.next_reset(zone, utc(2026, 12, 17, 5, 30)), utc(2026, 12, 17, 6, 1))
        # 06:20 UTC (00:20 in Guatemala): just after midnight, Zoho's day may not have turned: an hour only
        self.assertEqual(zoho_client.next_reset(zone, utc(2026, 12, 17, 6, 20)), utc(2026, 12, 17, 7, 20))
        # 07:30 UTC: the whole day used up already: until the next midnight
        self.assertEqual(zoho_client.next_reset(zone, utc(2026, 12, 17, 7, 30)), utc(2026, 12, 18, 6, 1))
        # another zone, from its parameter; an unknown one falls back to Guatemala
        ICP.set_param('zoho_connector.books_day_tz', 'Europe/Madrid')
        self.assertEqual(zoho_client.next_reset(zoho_client.day_zone(ICP)[0], utc(2026, 12, 16, 21, 47)),
                         utc(2026, 12, 16, 23, 1))
        ICP.set_param('zoho_connector.books_day_tz', 'Not/AZone')
        self.assertEqual(zoho_client.day_zone(ICP)[1], 'America/Guatemala')
        ICP.set_param('zoho_connector.books_day_tz', '')

        self.switch('books', writes=True)
        cron = self.env['ir.cron'].create({
            'name': 'Test: send to Zoho Books', 'model_id': self.env['ir.model']._get_id('res.partner'),
            'state': 'code', 'code': 'model._mtbg_zoho_test_send()', 'interval_number': 1, 'interval_type': 'hours',
            'active': True})
        spent = answer(429, {'code': 45, 'message': 'exceeded the maximum call rate limit of 10,000'})
        now = utc(2026, 12, 16, 21, 47)
        with patch.object(zoho_client.time, 'time', return_value=now), \
                patch.object(zoho_client.requests, 'request', side_effect=[spent]):
            try:
                Zoho(self.env, 'books').request('GET', 'expenses')
            except ZohoLimitReached:
                pass
            until = float(ICP.get_param('zoho_connector.books_blocked_until'))
            self.assertEqual(until, utc(2026, 12, 17, 6, 1), "until a minute after midnight in Guatemala")
            with self.assertRaises(ZohoLimitReached) as caught:
                Zoho(self.env, 'books').request('POST', 'expenses', json={})
        text = str(caught.exception)
        self.assertIn("Zoho Books' daily limit is used up; it will be sent after midnight (Guatemala time)", text)
        self.assertIn("2026-12-17 00:01 (Guatemala time)", text)
        self.assertTrue(zoho_client.limited(text) and zoho_client.unavailable(text), "kept as text: still waits")
        at = datetime(2026, 12, 17, 6, 1, 5)
        self.assertTrue(self.env['ir.cron.trigger'].search([('cron_id', '=', cron.id), ('call_at', '=', at)]),
                        "the Zoho jobs run right after the reset")

    def test_refused_data_backs_off_then_needs_a_person(self):
        """0.3.13: Zoho refusing the data (24016, 3045...) is tried after 1, 2, 4… hours; after RETRY_MAX_TRIES in a
        row it is parked for a person (no automatic retry, a note says so); Retry counts from zero again. Zoho not
        answering is never parked."""
        from odoo.addons.zoho_connector.models.zoho_ref import PARKED_UNTIL, RETRY_MAX_TRIES
        from odoo.addons.zoho_connector.services.client import ZohoUnavailable
        Ref = self.env['mtbg.zoho.ref']
        partner = self.env['res.partner'].create({'name': 'Refused Vendor'})
        refused = "Zoho Books PUT customerpayments/1: 400 24016 The amount entered is more than the balance due"
        ref = Ref.browse()
        for count in range(1, RETRY_MAX_TRIES):
            ref = Ref._mtbg_set_failed(partner, 'books', 'test_kind', ZohoError(refused))
            self.assertEqual((ref.state, ref.retry_count, ref.error), ('error', count, refused))
            self.assertAlmostEqual(ref.retry_after, fields.Datetime.now() + timedelta(hours=min(2 ** (count - 1), 24)),
                                   delta=timedelta(minutes=1))
        ref.retry_after = fields.Datetime.now() - timedelta(seconds=1)
        self.assertEqual(ref._mtbg_retry_due(), ref)
        Ref._mtbg_set_failed(partner, 'books', 'test_kind', ZohoError(refused))
        self.assertEqual((ref.state, ref.retry_count, ref.retry_after), ('error', RETRY_MAX_TRIES, PARKED_UNTIL))
        self.assertTrue(ref.error.startswith('Needs a person'), ref.error)
        self.assertIn('24016', ref.error)
        self.assertFalse(ref._mtbg_retry_due(), "parked: never tried again by itself")
        Ref._mtbg_set(partner, 'books', 'test_kind', state='error', error=ref.error)
        self.assertEqual(ref.error.count('Needs a person'), 1)
        ref.action_mtbg_retry_errors()
        self.assertEqual((ref.retry_count, ref.retry_after), (0, False), "Retry: counted from zero")
        # Zoho not answering keeps its growing wait, never parked
        ref.retry_count = RETRY_MAX_TRIES + 3
        Ref._mtbg_set_failed(partner, 'books', 'test_kind', ZohoUnavailable("Zoho Books GET x failed: timed out"))
        self.assertNotEqual(ref.retry_after, PARKED_UNTIL)
        self.assertLess(ref.retry_after, fields.Datetime.now() + timedelta(hours=25))

    def test_currencies_kept(self):
        """0.3.12: Zoho Books' currencies read once a day, the kept list used when Zoho Books does not answer."""
        from odoo.addons.zoho_connector.models.expense_out import CURRENCIES_PARAM, books_currencies
        self.switch('books')
        books = Zoho(self.env, 'books')
        ICP = self.env['ir.config_parameter']
        ICP.set_param(CURRENCIES_PARAM, '')
        rows = {'code': 0, 'currencies': [{'currency_id': 'C1', 'currency_code': 'GTQ', 'is_base_currency': True}]}
        with patch.object(zoho_client.requests, 'request', return_value=answer(body=rows)) as req:
            self.assertEqual(books_currencies(self.env, books)[0]['currency_id'], 'C1')
            self.assertEqual(books_currencies(self.env, books)[0]['currency_id'], 'C1')
        self.assertEqual(req.call_count, 1, "kept: read once")
        kept = json_loads(ICP.get_param(CURRENCIES_PARAM))
        kept['at'] = 1
        ICP.set_param(CURRENCIES_PARAM, json_dumps(kept))
        with patch.object(zoho_client.requests, 'request', side_effect=[answer(503, {'code': 1})] * 3):
            self.assertEqual(books_currencies(self.env, books)[0]['currency_code'], 'GTQ', "the kept list")
        ICP.set_param(CURRENCIES_PARAM, '')
        with patch.object(zoho_client.requests, 'request', side_effect=[answer(503, {'code': 1})] * 3), \
                self.assertRaises(ZohoError):
            books_currencies(self.env, books)

    def test_vendor_push_stops_when_zoho_does_not_answer(self):
        """The vendors made here: Zoho Books not answering stops the run, every vendor left waiting as it was."""
        self.switch('books', writes=True)
        Ref = self.env['mtbg.zoho.ref'].sudo()
        Ref.search([('kind', '=', 'vendor_out')]).unlink()
        partners = self.env['res.partner'].create([{'name': 'Vendor Uno'}, {'name': 'Vendor Dos'}])
        for partner in partners:
            Ref._mtbg_set(partner, 'books', 'vendor_out', state='waiting')
        with patch.object(zoho_client.requests, 'request',
                          side_effect=[answer(503, {'code': 1})] * zoho_client.RETRIES) as req:
            self.env['res.partner']._mtbg_zoho_push_vendors(Zoho(self.env, 'books'))
        self.assertEqual(req.call_count, zoho_client.RETRIES, "one vendor's read, then the run stopped")
        self.assertEqual(set(Ref.search([('kind', '=', 'vendor_out')]).mapped('state')), {'waiting'})

    def test_pacing(self):
        self.env['ir.config_parameter'].set_param('mtbg_tours.zoho_rate_limit', '2')
        books = Zoho(self.env, 'books')
        clock = [100.0]
        self.sleep.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        with patch.object(zoho_client.time, 'monotonic', side_effect=lambda: clock[0]):
            books._pace()
            books._pace()
            self.assertFalse(self.sleep.called)
            books._pace()
        self.assertTrue(self.sleep.called, "the third call of the minute waits for the minute to pass")
        self.assertGreaterEqual(clock[0], 160)

    def test_log_keeps_writes_and_failures(self):
        self.switch('books', writes=True)
        Log = self.env['mtbg.zoho.log']
        Log.search([]).unlink()
        books = Zoho(self.env, 'books')
        with patch.object(zoho_client.requests, 'request', return_value=answer()):
            books.request('GET', 'projects')
            self.assertFalse(Log.search([]), "a read that worked is not logged")
            books.request('POST', 'projects', json={})
        with patch.object(zoho_client.requests, 'request', return_value=answer(400, {'code': 1001, 'message': 'Bad'})):
            try:  # not assertRaises: it rolls back to a savepoint (as a failed sync does; the log has its own cursor)
                books.request('GET', 'projects')
            except ZohoError:
                pass
            else:
                self.fail("a refusal raises")
        logs = Log.search([], order='id')
        self.assertEqual([(l.method, l.ok) for l in logs], [('POST', True), ('GET', False)])
        self.assertIn('1001 Bad', logs[1].message)

    def test_scope_check(self):
        with patch.object(zoho_client.requests, 'request', side_effect=[
                answer(), answer(401, {'code': 'OAUTH_SCOPE_MISMATCH', 'message': 'scope'}), answer(), answer()]):
            settings = self.env['res.config.settings'].create({})
            settings.action_mtbg_zoho_check_access()
        settings = self.env['res.config.settings'].create({})
        self.assertIn('Zoho Books: ok (off)', settings.mtbg_zoho_access_info, "checked while the app is still off")
        self.assertIn('Zoho Expense: scope missing', settings.mtbg_zoho_access_info)
        self.assertIn('ZohoExpense.project.READ', settings.mtbg_zoho_scopes_needed)
        self.assertFalse(Zoho(self.env, 'books').enabled, "a check does not switch anything on")


@tagged('post_install', '-at_install', 'mtbg')
class TestZohoToken(ZohoCase):
    """The access token is renewed without a system parameter: Odoo's caches (the website's pages) stay warm."""

    def _renewed(self, service):
        self.env['mtbg.zoho.token']._mtbg_set('OLD', 1.0)  # ended
        answer = MagicMock(status_code=200)
        answer.json.return_value = {'access_token': 'NEW', 'expires_in': 3600, 'scope': 'ZohoBooks.fullaccess.all'}
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('mtbg_tours.zoho_granted_scopes', 'ZohoBooks.fullaccess.all')  # (as saved: no change)
        self.env.flush_all()
        self.env.registry.cache_invalidated.clear()
        with patch('requests.post', return_value=answer) as post:
            self.assertEqual(service._access_token(), 'NEW')
            self.assertEqual(service._access_token(), 'NEW', "kept: no second refresh")
        self.assertEqual(post.call_count, 1)
        self.env.flush_all()
        self.assertFalse(self.env.registry.cache_invalidated, "no cache emptied by the renewal")
        token, expires = self.env['mtbg.zoho.token']._mtbg_get()
        self.assertEqual(token, 'NEW')
        self.assertGreater(expires, 1000)
        self.assertFalse(ICP.search([('key', 'in', ('mtbg_tours.zoho_access_token',
                                                    'mtbg_tours.zoho_access_token_expires'))]))

    def test_connector_renewal_keeps_the_caches(self):
        self._renewed(Zoho(self.env, 'books'))


@tagged('post_install', '-at_install', 'mtbg')
class TestConnectorAlone(ZohoCase):
    """The connector on a site with no other Zoho extension: the wizard has no Zoho Books step, the references
    retry nothing on their own, the cards come only from extensions."""

    def test_wizard_without_a_books_step(self):
        start = self.env['mtbg.zoho.setup'].mtbg_setup_start()
        if 'mtbg.invoice.settings.page' in self.env:
            self.skipTest("an extension brings its Zoho Books step here")
        self.assertFalse(start['books_step'])
        self.assertEqual(self.env['mtbg.zoho.setup']._mtbg_books_choices('ORG'), {})
        self.assertIsNone(self.env['mtbg.zoho.setup']._mtbg_books_finish({}))

    def test_references(self):
        Ref = self.env['mtbg.zoho.ref']
        partner = self.env['res.partner'].create({'name': 'Zoho ref test'})
        ref = Ref._mtbg_set(partner, 'books', 'contact', state='error', zoho_id='C1', error='Refused')
        self.assertEqual(Ref._mtbg_set(partner, 'books', 'contact', state='done'), ref, "one per record, app and kind")
        self.assertEqual(Ref._mtbg_records('books', 'contact', 'res.partner', 'C1'), partner)
        self.assertEqual(Ref.browse(ref.id)._mtbg_retry(), ref, "nobody here retries a contact: returned")
        self.assertTrue(Ref._mtbg_zoho_manager(), "administrators")

    def test_takeover_hook(self):
        from odoo.addons.zoho_connector import hooks
        cr = self.env.cr
        cr.execute("""INSERT INTO ir_model_data (module, name, model, res_id, noupdate)
                      VALUES ('mgu_old_zoho', 'model_mtbg_zoho_ref', 'ir.model', 1, false),
                             ('mgu_old_zoho', 'field_mtbg_zoho_ref__zoho_id', 'ir.model.fields', 1, false),
                             ('mgu_old_zoho', 'view_unrelated', 'ir.ui.view', 1, false)""")
        exact, patterns = hooks.moved_names(cr)
        cr.execute("DELETE FROM ir_model_data WHERE module = 'mgu_new_zoho'")
        moved = hooks.move_into(cr, 'mgu_old_zoho', 'mgu_new_zoho', exact, patterns)
        self.assertEqual(moved, 2)
        cr.execute("SELECT module, name FROM ir_model_data WHERE module LIKE 'mgu\\_%zoho' ORDER BY name")
        self.assertEqual(cr.fetchall(), [('mgu_new_zoho', 'field_mtbg_zoho_ref__zoho_id'),
                                         ('mgu_new_zoho', 'model_mtbg_zoho_ref'), ('mgu_old_zoho', 'view_unrelated')])

    def test_settings_section(self):
        view = self.env.ref('zoho_connector.view_zoho_settings')
        self.assertIn('name="zoho_connector"', view.arch, "an app of the main Settings")
        self.assertIn("'module': 'zoho_connector'", self.env.ref('zoho_connector.action_zoho_settings').context)


from odoo.tests import HttpCase  # noqa: E402


@tagged('post_install', '-at_install', 'mtbg')
class TestZohoSettingsPage(HttpCase):
    """Settings › Zoho on a site with the connector alone: the wizard opens, its cards slide, no Zoho Books step of
    another extension's."""

    def test_wizard_opens(self):
        if 'mtbg.invoice.settings.page' in self.env:
            self.skipTest("an extension brings its Zoho Books step here")
        code = """
            const deadline = Date.now() + 20000;
            let clicked = false;
            (function check() {
                const button = [...document.querySelectorAll('button')].find((b) => b.textContent.includes('Set up Zoho'));
                if (button && !clicked) { button.click(); clicked = true; }
                const steps = [...document.querySelectorAll('.mtbg_zs_step')];
                const permissions = steps.find((s) => s.textContent.includes('Permissions'));
                const invoices = steps.find((s) => s.textContent.includes('Invoices'));
                if (steps.length >= 6 && permissions && permissions.disabled && !invoices) {
                    console.log('test successful');
                } else if (Date.now() > deadline) {
                    console.error('test failed: steps ' + steps.length + ' invoices step: ' + !!invoices);
                } else { setTimeout(check, 300); }
            })();
        """
        self.browser_js('/odoo/action-zoho_connector.action_zoho_settings', code,
                        ready="document.readyState === 'complete'", login='admin', timeout=90)
