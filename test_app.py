import io
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from app import App, export_calendar, seed_demo
from core import Problem, Store, iso


class FlowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'test.sqlite3'
        self.clock = datetime(2026, 12, 6, 10, tzinfo=timezone.utc)
        self.store = Store(self.db, lambda: self.clock)
        self.app = validator(App(self.store))
        self.admin_key = self.store.create_admin()
        self.admin = self.person(self.admin_key)
        self.program = self.store.create_program(self.admin, {'name': 'Test food program', 'location': 'Community center'})['id']

    def person(self, key):
        return self.store.authorize(self.store.login(key))

    def member(self, name):
        return self.person(self.store.invite(self.admin, {'name': name})['accessKey'])

    def shift(self, offset=2, duration=2, capacity=1, **fields):
        start = self.clock + timedelta(hours=offset)
        return self.store.create_shift(self.admin, {
            'program_id': self.program, 'title': 'Distribution', 'starts_at': iso(start),
            'ends_at': iso(start + timedelta(hours=duration)), 'capacity': capacity, **fields,
        })['id']

    def request(self, path, data=None, cookie='', origin=None, content_type='application/json'):
        env = {}
        setup_testing_defaults(env)
        env['PATH_INFO'] = path
        env['HTTP_HOST'] = '127.0.0.1:8000'
        env['HTTP_COOKIE'] = cookie
        env['QUERY_STRING'] = ''
        if origin is not None:
            env['HTTP_ORIGIN'] = origin
        if data is not None:
            body = json.dumps(data).encode()
            env.update(REQUEST_METHOD='POST', CONTENT_TYPE=content_type, CONTENT_LENGTH=str(len(body)))
            env['wsgi.input'] = io.BytesIO(body)
        result = {}

        def respond(status, headers, exc_info=None):
            result.update(code=int(status.split(' ')[0]), headers=dict(headers))

        response = self.app(env, respond)
        try:
            output = b''.join(response)
        finally:
            response.close()
        return result['code'], result['headers'], output

    def signed_in(self, key):
        code, headers, _ = self.request('/api/login', {'key': key})
        self.assertEqual(code, 200)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';')[0]

    def test_web_routes_and_role_permissions(self):
        for path in ('/', '/style.css', '/ui.js'):
            status, headers, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertTrue(body)
            self.assertIn('Content-Security-Policy', headers)
        self.assertEqual(self.request('/api/dashboard')[0], 401)
        self.assertEqual(self.request('/api/login', {'key': 'invalid'})[0], 401)
        admin_cookie = self.signed_in(self.admin_key)
        code, _, body = self.request('/api/invites', {'name': 'Alex'}, admin_cookie)
        self.assertEqual(code, 201)
        member_cookie = self.signed_in(json.loads(body)['accessKey'])
        self.assertEqual(self.request('/api/roster.csv', cookie=member_cookie)[0], 403)
        self.assertEqual(self.request('/api/programs', {'name': 'X'}, member_cookie)[0], 403)
        self.assertEqual(self.request('/api/logout', {}, member_cookie)[0], 200)
        self.assertEqual(self.request('/api/dashboard', cookie=member_cookie)[0], 401)
        self.assertEqual(self.request('/api/dashboard', cookie=admin_cookie)[0], 200)

    def test_origin_and_data_validation(self):
        cookie = self.signed_in(self.admin_key)
        self.assertEqual(self.request('/api/programs', {'name': 'X'}, cookie, 'https://other.test')[0], 403)
        self.assertEqual(self.request('/api/programs', {}, cookie, content_type='text/plain')[0], 415)
        self.assertEqual(self.request('/api/programs', [], cookie)[0], 400)

    def test_registration_last_spot_cannot_be_taken_twice(self):
        a, b = self.member('A'), self.member('B')
        shift = self.shift()
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda person: self.store.join(person, shift)['state'], [a, b]))
        self.assertEqual(sorted(results), ['confirmed', 'waiting'])
        dashboard = self.store.dashboard(self.admin)
        self.assertEqual((dashboard['shifts'][0]['confirmed'], dashboard['shifts'][0]['waiting']), (1, 1))

    def test_waitlist_reuses_void_slots_in_queue_order(self):
        a, b, c = [self.member(name) for name in ('A', 'B', 'C')]
        shift = self.shift()
        self.assertEqual(self.store.join(a, shift)['state'], 'confirmed')
        self.assertEqual(self.store.join(b, shift)['state'], 'waiting')
        self.assertEqual(self.store.join(c, shift)['state'], 'waiting')
        self.assertEqual(self.store.join(b, shift)['state'], 'waiting')
        self.assertEqual(self.store.leave(a, shift), {'promoted': 1})
        self.assertEqual(self.store.dashboard(b)['shifts'][0]['mine'], 'confirmed')
        self.assertEqual(self.store.dashboard(c)['shifts'][0]['mine'], 'waiting')
        self.assertTrue(any(e['kind'] == 'promoted' for e in self.store.dashboard(b)['events']))

    def test_overlap_is_blocked_and_promotion_skips_conflicts(self):
        a, b, c = [self.member(name) for name in ('A', 'B', 'C')]
        shift, overlapping = self.shift(), self.shift(offset=3)
        self.store.join(a, shift)
        self.store.join(b, shift)
        self.store.join(c, shift)
        self.store.join(b, overlapping)
        with self.assertRaises(Problem) as error:
            self.store.join(a, overlapping)
        self.assertEqual(error.exception.status, 409)
        self.store.leave(a, shift)
        self.assertEqual(self.store.dashboard(c)['shifts'][0]['mine'], 'confirmed')
        self.assertEqual(self.store.dashboard(b)['shifts'][0]['mine'], 'waiting')
        result = self.store.capacity(self.admin, shift, {'capacity': 2})
        self.assertEqual(result['promoted'], 0)
        self.assertEqual(self.store.cancel(self.admin, overlapping)['promoted'], 1)

    def test_batch_is_atomic_and_persists(self):
        start = self.clock + timedelta(hours=2)
        data = {'program_id': self.program, 'title': 'Series', 'capacity': 3,
                'occurrences': [{'starts_at': iso(start + timedelta(days=7 * i)),
                                 'ends_at': iso(start + timedelta(days=7 * i, hours=2))}
                                for i in range(5)]}
        bad = {**data, 'occurrences': [*data['occurrences'], {'starts_at': iso(start), 'ends_at': iso(start)}]}
        with self.assertRaises(Problem):
            self.store.create_shift(self.admin, bad)
        self.assertFalse(self.store.dashboard(self.admin)['shifts'])
        self.assertEqual(self.store.create_shift(self.admin, data)['created'], 5)
        reopened = Store(self.db, lambda: self.clock)
        self.assertEqual(len(reopened.dashboard(self.admin)['shifts']), 5)
        self.assertIsNone(reopened.create_admin())

    def test_attendance_privacy_and_exports(self):
        key = self.store.invite(self.admin, {'name': '=Spreadsheet value'})['accessKey']
        member, other = self.person(key), self.member('Another volunteer')
        shift = self.shift(title='Library, distribution', notes='First line\nSecond line')
        self.store.join(member, shift)
        self.store.join(other, shift)
        self.assertEqual(self.store.dashboard(other)['shifts'][0]['mine'], 'waiting')
        self.assertNotIn('roster', self.store.dashboard(other)['shifts'][0])
        with self.assertRaises(Problem):
            self.store.attendance(self.admin, shift, {'person_id': member['id'], 'attendance': 'present'})
        self.clock += timedelta(hours=2)
        self.store.attendance(self.admin, shift, {'person_id': member['id'], 'attendance': 'present'})
        code, _, csv = self.request('/api/roster.csv', cookie=self.signed_in(self.admin_key))
        self.assertEqual(code, 200)
        self.assertIn("'=Spreadsheet value", csv.decode('utf-8'))
        code, _, ics = self.request('/api/calendar.ics', cookie=self.signed_in(key))
        self.assertEqual(code, 200)
        self.assertIn('SUMMARY:Library\\, distribution', ics.decode())
        self.assertIn(r'DESCRIPTION:First line\nSecond line', ics.decode())
        self.assertNotIn(b'BEGIN:VEVENT', export_calendar(self.store.dashboard(other)))

    def test_demo_populates_programs_and_a_real_queue(self):
        members = seed_demo(self.store, self.admin)
        dashboard = self.store.dashboard(self.admin)
        self.assertEqual(len(members), 3)
        self.assertEqual(len(dashboard['shifts']), 6)
        target = next(s for s in dashboard['shifts'] if s['title'] == 'Food parcel packing')
        self.assertEqual((target['confirmed'], target['waiting']), (2, 1))


if __name__ == '__main__':
    unittest.main()
