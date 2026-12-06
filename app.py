from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import re
import tempfile
from datetime import timedelta
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from wsgiref.simple_server import make_server

from core import Problem, Store, iso

ROOT = Path(__file__).resolve().parent
STATIC = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/ui.js': ('ui.js', 'text/javascript; charset=utf-8'),
}

def cell(value):
    text = str(value)
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')) else text


def export_csv(dashboard):
    out = io.StringIO(newline='')
    writer = csv.writer(out)
    writer.writerow(['Program', 'Shift', 'Start (UTC)', 'End (UTC)', 'Capacity', 'Shift status', 'Volunteer', 'Booking status', 'Attendance'])
    for shift in dashboard['shifts']:
        base = [shift['program'], shift['title'], shift['starts_at'], shift['ends_at'],
                shift['capacity'], 'Cancelled' if shift['cancelled'] else 'Scheduled']
        for entry in shift['roster'] or [{}]:
            writer.writerow(map(cell, [*base, entry.get('name', ''), entry.get('state', ''), entry.get('attendance') or '']))
    return ('\ufeff' + out.getvalue()).encode()


def ics_text(value):
    return value.replace('\\', '\\\\').replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\\n').replace(',', '\\,').replace(';', '\\;')


def ics_date(value):
    return value.replace('-', '').replace(':', '')


def fold_ical(line):
    chunks = ['']
    size = 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            chunks.append(' ')
            size = 1
        chunks[-1] += char
        size += width
    return '\r\n'.join(chunks)


def export_calendar(dashboard):
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//ShiftRelay//Shifts//EN', 'CALSCALE:GREGORIAN']
    for shift in dashboard['shifts']:
        if shift['cancelled'] or shift['mine'] != 'confirmed':
            continue
        lines += [
            'BEGIN:VEVENT', f"UID:shift-{shift['id']}@nobetagi.local", f"DTSTAMP:{ics_date(dashboard['now'])}",
            f"DTSTART:{ics_date(shift['starts_at'])}", f"DTEND:{ics_date(shift['ends_at'])}",
            f"SUMMARY:{ics_text(shift['title'])}", f"LOCATION:{ics_text(shift['location'])}",
            f"DESCRIPTION:{ics_text(shift['notes'])}", 'END:VEVENT',
        ]
    return ('\r\n'.join(map(fold_ical, lines + ['END:VCALENDAR'])) + '\r\n').encode()


def json_body(environ):
    if environ.get('CONTENT_TYPE', '').split(';')[0] != 'application/json':
        raise Problem('Send a JSON request body.', 415)
    try:
        length = int(environ.get('CONTENT_LENGTH') or 0)
        if not 0 < length <= 32768:
            raise ValueError
        data = json.loads(environ['wsgi.input'].read(length))
    except (ValueError, UnicodeError) as error:
        raise Problem('Invalid request body.') from error
    if not isinstance(data, dict):
        raise Problem('Send a JSON object.')
    return data


def session_token(environ):
    cookie = SimpleCookie()
    try:
        cookie.load(environ.get('HTTP_COOKIE', ''))
    except CookieError:
        return ''
    return cookie['nobet_session'].value if 'nobet_session' in cookie else ''


class App:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def json(data, code=200, headers=None):
        body = json.dumps(data, ensure_ascii=False).encode()
        return code, 'application/json; charset=utf-8', body, headers or []

    def route(self, env):
        path, method = env['PATH_INFO'], env['REQUEST_METHOD']
        if method == 'GET' and path in STATIC:
            name, content_type = STATIC[path]
            return 200, content_type, (ROOT / 'web' / name).read_bytes(), []

        if not path.startswith('/api/'):
            raise Problem('Page not found.', 404)
        token = session_token(env)
        secure = '; Secure' if env['wsgi.url_scheme'] == 'https' else ''
        if method == 'POST':
            origin = env.get('HTTP_ORIGIN')
            if origin and origin != f"{env['wsgi.url_scheme']}://{env.get('HTTP_HOST', '')}":
                raise Problem('Invalid request origin.', 403)
            data = json_body(env)
            if path == '/api/login':
                token = self.store.login(data.get('key'))
                return self.json({'ok': True}, headers=[
                    ('Set-Cookie', f'nobet_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800{secure}'),
                ])
        person = self.store.authorize(token)
        if method == 'GET':
            if path == '/api/dashboard':
                return self.json(self.store.dashboard(person))
            if path == '/api/roster.csv':
                self.store.admin(person)
                return 200, 'text/csv; charset=utf-8', export_csv(self.store.dashboard(person)), [
                    ('Content-Disposition', 'attachment; filename="shiftrelay-attendance.csv"'),
                ]
            if path == '/api/calendar.ics':
                return 200, 'text/calendar; charset=utf-8', export_calendar(self.store.dashboard(person)), [
                    ('Content-Disposition', 'attachment; filename="shiftrelay-shifts.ics"'),
                ]
        if method == 'POST':
            if path == '/api/logout':
                self.store.logout(token)
                return self.json({'ok': True}, headers=[
                    ('Set-Cookie', f'nobet_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{secure}'),
                ])
            actions = {
                '/api/programs': self.store.create_program, '/api/shifts': self.store.create_shift,
                '/api/invites': self.store.invite,
            }
            if path in actions:
                return self.json(actions[path](person, data), 201)
            match = re.fullmatch(r'/api/shifts/([1-9][0-9]{0,9})/(join|leave|capacity|cancel|attendance)', path)
            if match:
                shift_id, action = int(match[1]), match[2]
                if action in ('join', 'leave', 'cancel'):
                    return self.json(getattr(self.store, action)(person, shift_id))
                return self.json(getattr(self.store, action)(person, shift_id, data))
        raise Problem('Endpoint not found.', 404)

    def __call__(self, environ, start_response):
        try:
            code, mime, body, extra = self.route(environ)
        except Problem as error:
            code, mime, body, extra = self.json({'error': str(error)}, error.status)
        except Exception:
            logging.exception('ShiftRelay request failed')
            code, mime, body, extra = self.json({'error': 'The request could not be completed.'}, 500)
        headers = [
            ('Content-Type', mime), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
            ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
            ('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),
            *extra,
        ]
        start_response(f'{code} {HTTPStatus(code).phrase}', headers)
        return [body]


def seed_demo(store, admin):
    day = store.clock().replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    programs = [
        ('Food assistance', 'North Community Center', 'Packing, stockroom work, and distribution prep.'),
        ('Community events', 'City Workshop', 'Neighborhood gatherings and event setup.'),
        ('Book exchange', 'Neighborhood Library', 'Book intake, shelving, and event support.'),
    ]
    program_ids = [store.create_program(admin, dict(zip(('name', 'location', 'description'), p)))['id'] for p in programs]
    shifts = [
        ('Food parcel packing', 0, 0, 2), ('Event setup', 1, 3, 3),
        ('Book sorting', 2, 24, 4), ('Distribution desk', 0, 28, 5),
        ('Workshop check-in', 1, 47, 4), ('Book intake desk', 2, 52, 3),
    ]
    ids = []
    for name, program, offset, capacity in shifts:
        start = day + timedelta(hours=offset)
        ids.append(store.create_shift(admin, {
            'program_id': program_ids[program], 'title': name, 'capacity': capacity,
            'starts_at': iso(start), 'ends_at': iso(start + timedelta(hours=2)),
        })['id'])
    members = [store.invite(admin, {'name': name}) for name in ('Alex', 'Robin', 'Jamie')]
    for member in members:
        person = store.authorize(store.login(member['accessKey']))
        store.join(person, ids[0])
    for member, shift in zip(members, ids[1:]):
        store.join(store.authorize(store.login(member['accessKey'])), shift)
    return members


def main():
    parser = argparse.ArgumentParser(description='ShiftRelay volunteer scheduling dashboard')
    parser.add_argument('--db', type=Path, help='SQLite database. Default: data/shiftrelay.sqlite3')
    parser.add_argument('--demo', action='store_true', help='Open a sample workspace in a temporary database')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    if args.demo and args.db:
        parser.error('--demo and --db cannot be used together.')
    if args.demo:
        with tempfile.TemporaryDirectory(prefix='shiftrelay-demo-') as temp:
            serve(Path(temp) / 'demo.sqlite3', args.port, demo=True)
    else:
        data_dir = ROOT / 'data'
        database = data_dir / 'shiftrelay.sqlite3'
        legacy = data_dir / 'nobetagi.sqlite3'
        if legacy.is_file() and not database.exists():
            database = legacy
        serve(args.db or database, args.port)


def serve(path, port, demo=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(path)
    with make_server('127.0.0.1', port, App(store)) as server:
        admin_key = store.create_admin('Demo coordinator' if demo else 'Coordinator')
        if admin_key:
            print(f'Coordinator access code: {admin_key}', flush=True)
            if demo:
                admin = store.authorize(store.login(admin_key))
                for member in seed_demo(store, admin):
                    print(f"Volunteer: {member['name']} · Access code: {member['accessKey']}", flush=True)
        print(f'ShiftRelay: http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
