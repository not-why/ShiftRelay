from __future__ import annotations

import hashlib
import secrets
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone

UTC = timezone.utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','member')),
    key_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES people(id),
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS programs (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, location TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY, program_id INTEGER NOT NULL REFERENCES programs(id), title TEXT NOT NULL,
    starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, capacity INTEGER NOT NULL CHECK(capacity > 0),
    notes TEXT NOT NULL DEFAULT '', cancelled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY, shift_id INTEGER NOT NULL REFERENCES shifts(id),
    person_id INTEGER NOT NULL REFERENCES people(id), state TEXT NOT NULL CHECK(state IN ('confirmed','waiting')),
    attendance TEXT CHECK(attendance IN ('present','absent')),
    UNIQUE (shift_id, person_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, shift_id INTEGER REFERENCES shifts(id),
    actor_id INTEGER REFERENCES people(id), target_id INTEGER REFERENCES people(id),
    kind TEXT NOT NULL, happened_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS shifts_by_start ON shifts(starts_at);
CREATE INDEX IF NOT EXISTS bookings_queue ON bookings(shift_id, state, id);
CREATE INDEX IF NOT EXISTS bookings_by_person ON bookings(person_id, state);
"""


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def iso(value=None):
    return (value or datetime.now(UTC)).astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def field(data, name, limit, required=True):
    value = data.get(name, '')
    if not isinstance(value, str) or len(value.strip()) > limit or (required and not value.strip()):
        raise Problem(f'Invalid value for {name}.')
    return value.strip()


def number(value, low, high, message):
    if type(value) is not int or not low <= value <= high:
        raise Problem(message)
    return value


def read_time(data, name):
    value = field(data, name, 50)
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.tzinfo is None:
            raise ValueError
        return iso(result)
    except (ValueError, OverflowError) as error:
        raise Problem('Enter a valid date and time.') from error


class Store:
    def __init__(self, path, clock=lambda: datetime.now(UTC)):
        self.path = path
        self.clock = clock
        with closing(self.connect()) as con:
            con.executescript(SCHEMA)

    def connect(self):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys = ON')
        return con

    @contextmanager
    def transaction(self, write=False):
        con = self.connect()
        try:
            con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def now(self):
        return iso(self.clock())

    def event(self, con, kind, shift=None, actor=None, target=None):
        con.execute('INSERT INTO events(shift_id, actor_id, target_id, kind, happened_at) VALUES (?, ?, ?, ?, ?)',
                    (shift, actor, target, kind, self.now()))

    def create_admin(self, name='Coordinator'):
        with self.transaction(write=True) as con:
            if con.execute("SELECT 1 FROM people WHERE role = 'admin'").fetchone():
                return None
            return self._create_person(con, name, 'admin')[1]

    @staticmethod
    def _create_person(con, name, role):
        key = secrets.token_urlsafe(24)
        cursor = con.execute('INSERT INTO people(name, role, key_hash) VALUES (?, ?, ?)', (name, role, digest(key)))
        return cursor.lastrowid, key

    @staticmethod
    def admin(person):
        if person['role'] != 'admin':
            raise Problem('Only coordinators can do this.', 403)

    def invite(self, person, data):
        self.admin(person)
        name = field(data, 'name', 80)
        with self.transaction(write=True) as con:
            member, key = self._create_person(con, name, 'member')
            self.event(con, 'invited', actor=person['id'], target=member)
        return {'name': name, 'accessKey': key}

    def login(self, key):
        if not isinstance(key, str) or not 1 <= len(key) <= 100:
            raise Problem('Invalid access code.', 401)
        token = secrets.token_urlsafe(32)
        with self.transaction(write=True) as con:
            con.execute('DELETE FROM sessions WHERE expires_at <= ?', (self.now(),))
            person = con.execute('SELECT id FROM people WHERE key_hash = ?', (digest(key.strip()),)).fetchone()
            if not person:
                raise Problem('Invalid access code.', 401)
            con.execute('INSERT INTO sessions VALUES (?,?,?)',
                        (digest(token), person['id'], iso(self.clock() + timedelta(days=7))))
        return token

    def authorize(self, token):
        if not token or len(token) > 100:
            raise Problem('Sign in to continue.', 401)
        with self.transaction() as con:
            person = con.execute("""
                SELECT p.id, p.name, p.role FROM people p JOIN sessions s ON s.person_id = p.id
                WHERE s.token_hash = ? AND s.expires_at > ?
            """, (digest(token), self.now())).fetchone()
            if person is None:
                raise Problem('Sign in to continue.', 401)
            return dict(person)

    def logout(self, token):
        with self.transaction(write=True) as con:
            con.execute('DELETE FROM sessions WHERE token_hash = ?', (digest(token),))

    def create_program(self, person, data):
        self.admin(person)
        with self.transaction(write=True) as con:
            try:
                cursor = con.execute('INSERT INTO programs(name, location, description) VALUES (?,?,?)', (
                    field(data, 'name', 80), field(data, 'location', 120), field(data, 'description', 500, False),
                ))
            except sqlite3.IntegrityError as error:
                raise Problem('A program with this name already exists.', 409) from error
            self.event(con, 'program_created', actor=person['id'])
            return {'id': cursor.lastrowid}

    def create_shift(self, person, data):
        self.admin(person)
        items = data.get('occurrences', [data])
        if not isinstance(items, list) or not 1 <= len(items) <= 12 or any(not isinstance(x, dict) for x in items):
            raise Problem('You can create up to 12 shifts at a time.')
        dates = [(read_time(item, 'starts_at'), read_time(item, 'ends_at')) for item in items]
        now = self.now()
        if any(ends <= starts or starts <= now for starts, ends in dates):
            raise Problem('Each shift must start in the future and end after it starts.')
        if len({starts for starts, _ in dates}) != len(dates):
            raise Problem('Shifts in a series must have different start times.')
        program = number(data.get('program_id'), 1, 2_147_483_647, 'Select a program.')
        capacity = number(data.get('capacity'), 1, 500, 'Capacity must be between 1 and 500.')
        title = field(data, 'title', 100)
        notes = field(data, 'notes', 600, False)
        ids = []
        with self.transaction(write=True) as con:
            if not con.execute('SELECT 1 FROM programs WHERE id = ?', (program,)).fetchone():
                raise Problem('Program not found.', 404)
            for starts, ends in dates:
                cursor = con.execute("""
                    INSERT INTO shifts(program_id, title, starts_at, ends_at, capacity, notes) VALUES (?,?,?,?,?,?)
                """, (program, title, starts, ends, capacity, notes))
                self.event(con, 'shift_created', cursor.lastrowid, person['id'])
                ids.append(cursor.lastrowid)
        return {'id': ids[0], 'created': len(ids)}

    @staticmethod
    def shift(con, shift_id):
        row = con.execute('SELECT * FROM shifts WHERE id = ?', (shift_id,)).fetchone()
        if row is None:
            raise Problem('Shift not found.', 404)
        return row

    def upcoming(self, shift):
        if shift['cancelled'] or shift['starts_at'] <= self.now():
            raise Problem('This shift can no longer be changed.', 409)

    @staticmethod
    def confirmed(con, shift_id):
        return con.execute("SELECT count(*) FROM bookings WHERE shift_id = ? AND state = 'confirmed'",
                           (shift_id,)).fetchone()[0]

    @staticmethod
    def overlaps(con, person_id, shift):
        return con.execute("""
            SELECT 1 FROM bookings b JOIN shifts s ON s.id = b.shift_id
            WHERE b.person_id = ? AND b.state = 'confirmed' AND s.cancelled = 0 AND s.id != ?
              AND s.starts_at < ? AND s.ends_at > ? LIMIT 1
        """, (person_id, shift['id'], shift['ends_at'], shift['starts_at'])).fetchone() is not None

    def rebalance(self, con):
        shifts = con.execute("""
            SELECT s.* FROM shifts s
            WHERE s.cancelled = 0 AND s.starts_at > ?
              AND EXISTS (SELECT 1 FROM bookings b WHERE b.shift_id = s.id AND b.state = 'waiting')
            ORDER BY s.starts_at, s.id
        """, (self.now(),)).fetchall()
        promoted = []
        for shift in shifts:
            vacancies = shift['capacity'] - self.confirmed(con, shift['id'])
            if vacancies <= 0:
                continue
            queue = con.execute("""
                SELECT id, person_id FROM bookings WHERE shift_id = ? AND state = 'waiting' ORDER BY id
            """, (shift['id'],)).fetchall()
            for entry in queue:
                if self.overlaps(con, entry['person_id'], shift):
                    continue
                con.execute("UPDATE bookings SET state = 'confirmed' WHERE id = ?", (entry['id'],))
                self.event(con, 'promoted', shift['id'], target=entry['person_id'])
                promoted.append(entry['person_id'])
                vacancies -= 1
                if not vacancies:
                    break
        return len(promoted)

    def join(self, person, shift_id):
        if person['role'] != 'member':
            raise Problem('Sign in with a volunteer account to join a shift.', 403)
        person_id = person['id']
        with self.transaction(write=True) as con:
            shift = self.shift(con, shift_id)
            self.upcoming(shift)
            existing = con.execute('SELECT state FROM bookings WHERE shift_id = ? AND person_id = ?',
                                   (shift_id, person_id)).fetchone()
            if existing:
                return {'state': existing['state']}
            if self.overlaps(con, person_id, shift):
                raise Problem('You already have a confirmed shift at this time.', 409)
            state = 'confirmed' if self.confirmed(con, shift_id) < shift['capacity'] else 'waiting'
            con.execute('INSERT INTO bookings(shift_id, person_id, state) VALUES (?,?,?)',
                        (shift_id, person_id, state))
            self.event(con, 'joined' if state == 'confirmed' else 'queued', shift_id, person_id, person_id)
            return {'state': state}

    def leave(self, person, shift_id):
        with self.transaction(write=True) as con:
            shift = self.shift(con, shift_id)
            self.upcoming(shift)
            changed = con.execute('DELETE FROM bookings WHERE shift_id = ? AND person_id = ?',
                                  (shift_id, person['id'])).rowcount
            if changed:
                self.event(con, 'left', shift_id, person['id'], person['id'])
            return {'promoted': self.rebalance(con) if changed else 0}

    def capacity(self, person, shift_id, data):
        self.admin(person)
        capacity = number(data.get('capacity'), 1, 500, 'Capacity must be between 1 and 500.')
        with self.transaction(write=True) as con:
            shift = self.shift(con, shift_id)
            self.upcoming(shift)
            if capacity < self.confirmed(con, shift_id):
                raise Problem('Capacity cannot be lower than the number of confirmed volunteers.', 409)
            con.execute('UPDATE shifts SET capacity = ? WHERE id = ?', (capacity, shift_id))
            self.event(con, 'capacity_changed', shift_id, person['id'])
            return {'promoted': self.rebalance(con)}

    def cancel(self, person, shift_id):
        self.admin(person)
        with self.transaction(write=True) as con:
            shift = self.shift(con, shift_id)
            self.upcoming(shift)
            con.execute('UPDATE shifts SET cancelled = 1 WHERE id = ?', (shift_id,))
            self.event(con, 'cancelled', shift_id, person['id'])
            return {'promoted': self.rebalance(con)}

    def attendance(self, person, shift_id, data):
        self.admin(person)
        member = number(data.get('person_id'), 1, 2_147_483_647, 'Select a volunteer.')
        attendance = data.get('attendance')
        if attendance not in (None, 'present', 'absent'):
            raise Problem('Invalid attendance status.')
        with self.transaction(write=True) as con:
            shift = self.shift(con, shift_id)
            if shift['cancelled'] or shift['starts_at'] > self.now():
                raise Problem('You can record attendance once the shift starts.', 409)
            changed = con.execute("""
                UPDATE bookings SET attendance = ? WHERE shift_id = ? AND person_id = ? AND state = 'confirmed'
            """, (attendance, shift_id, member)).rowcount
            if not changed:
                raise Problem('Confirmed volunteer not found.', 404)
            self.event(con, f'attendance_{attendance or "cleared"}', shift_id, person['id'], member)
        return {'ok': True}

    def dashboard(self, person):
        with self.transaction() as con:
            programs = [dict(row) for row in con.execute('SELECT * FROM programs ORDER BY name')]
            shifts = [dict(row) for row in con.execute("""
                SELECT s.*, p.name AS program, p.location, p.description AS program_description, mine.state AS mine,
                    mine.attendance AS my_attendance,
                    (SELECT count(*) FROM bookings b WHERE b.shift_id = s.id AND b.state = 'confirmed') AS confirmed,
                    (SELECT count(*) FROM bookings b WHERE b.shift_id = s.id AND b.state = 'waiting') AS waiting
                FROM shifts s JOIN programs p ON p.id = s.program_id
                LEFT JOIN bookings mine ON mine.shift_id = s.id AND mine.person_id = ?
                ORDER BY s.starts_at, s.id
            """, (person['id'],))]
            if person['role'] == 'admin':
                roster = {}
                for row in con.execute("""
                    SELECT b.shift_id, p.id AS person_id, p.name, b.state, b.attendance
                    FROM bookings b JOIN people p ON p.id = b.person_id ORDER BY b.id
                """):
                    record = dict(row)
                    roster.setdefault(record.pop('shift_id'), []).append(record)
                for shift in shifts:
                    shift['roster'] = roster.get(shift['id'], [])
            events_sql = """
                SELECT e.kind, e.happened_at, s.title, target.name AS person
                FROM events e LEFT JOIN shifts s ON s.id = e.shift_id
                LEFT JOIN people target ON target.id = e.target_id
            """
            params = () if person['role'] == 'admin' else (person['id'], person['id'])
            if params:
                events_sql += """ WHERE e.target_id = ? OR (e.kind = 'cancelled' AND EXISTS (
                    SELECT 1 FROM bookings b WHERE b.shift_id = e.shift_id AND b.person_id = ?))"""
            events = [dict(row) for row in con.execute(events_sql + ' ORDER BY e.id DESC LIMIT 30', params)]
            return {'person': person, 'programs': programs, 'shifts': shifts, 'events': events, 'now': self.now()}
