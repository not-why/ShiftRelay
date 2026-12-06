'use strict';

const $ = id => document.getElementById(id);
const modal = $('modal');
const modalBody = $('modal-body');
const titles = { schedule: 'Shift board', mine: 'My shifts', activity: 'Activity' };
const events = {
  invited: 'Volunteer added', program_created: 'Program created', shift_created: 'Shift created',
  joined: 'Sign-up confirmed', queued: 'Joined the waitlist', left: 'Sign-up withdrawn',
  promoted: 'Waitlisted volunteer confirmed', capacity_changed: 'Capacity changed', cancelled: 'Shift cancelled',
  attendance_present: 'Present', attendance_absent: 'Absent', attendance_cleared: 'Attendance cleared',
};
const dayFormat = new Intl.DateTimeFormat('en-US', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
const timeFormat = new Intl.DateTimeFormat('en-US', { hour: '2-digit', minute: '2-digit' });
const dateTime = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' });
let state;
let view = 'schedule';
let focusReturn = null;

function el(tag, text = '', css = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  if (css) node.className = css;
  return node;
}

function action(text, fn, css = '') {
  const node = el('button', text, css);
  node.type = 'button';
  node.addEventListener('click', () => perform(node, fn));
  return node;
}

function announce(text, error = false) {
  const status = modal.open ? $('modal-error') : $('message');
  status.textContent = text;
  status.toggleAttribute('data-error', error);
}

async function perform(button, action) {
  if (button.disabled) return;
  button.disabled = true;
  announce('');
  try {
    await action();
  } catch (error) {
    if (error.status === 401 && state) showLogin();
    else announce(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function api(path, payload) {
  const response = await fetch(path, payload === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  });
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(body.error || 'Something went wrong.');
    error.status = response.status;
    throw error;
  }
  return body;
}

function showLogin() {
  if (modal.open) modal.close();
  state = null;
  $('application').hidden = true;
  $('login').hidden = false;
  $('key').focus();
}

async function refresh() {
  state = await api('/api/dashboard');
  $('login').hidden = true;
  $('application').hidden = false;
  const admin = state.person.role === 'admin';
  for (const node of document.querySelectorAll('[data-admin]')) node.hidden = !admin;
  for (const node of document.querySelectorAll('[data-member]')) node.hidden = admin;
  $('account-name').textContent = state.person.name;
  $('account-role').textContent = admin ? 'Coordinator' : 'Volunteer';
  const select = $('program-filter');
  const before = select.value;
  select.replaceChildren(new Option('All programs', ''), ...state.programs.map(p => new Option(p.name, p.id)));
  if (state.programs.some(p => String(p.id) === before)) select.value = before;
  render();
}

function upcoming(shift) {
  return !shift.cancelled && shift.starts_at > state.now;
}

function shiftStatus(shift) {
  if (shift.cancelled) return ['Cancelled', 'inactive'];
  if (!upcoming(shift)) return ['Past', 'inactive'];
  if (shift.mine === 'confirmed') return ['Confirmed', ''];
  if (shift.mine === 'waiting') return ['Waitlisted', 'waiting'];
  if (shift.capacity === shift.confirmed) return ['Full', 'waiting'];
  return [`${shift.capacity - shift.confirmed} available`, ''];
}

function shiftRow(shift) {
  const row = el('article', '', 'shift');
  const info = el('div', '', 'shift-title');
  info.append(el('h3', shift.title), el('small', `${shift.program} · ${shift.location}`));
  const time = el('div', `${timeFormat.format(new Date(shift.starts_at))} – ${timeFormat.format(new Date(shift.ends_at))}`);
  const details = el('div');
  const progress = el('progress');
  progress.max = shift.capacity;
  progress.value = shift.confirmed;
  progress.setAttribute('aria-label', 'Shift capacity filled');
  details.append(progress, el('small', `${shift.confirmed} / ${shift.capacity} confirmed`));
  const controls = el('div', '', 'shift-button');
  const [label, style] = shiftStatus(shift);
  controls.append(el('span', label, `pill ${style}`), el('small'));
  controls.append(action('Details', () => showShift(shift.id)));
  row.append(info, time, details, controls);
  return row;
}

function renderSchedule() {
  const next = state.shifts.filter(upcoming);
  $('shift-count').textContent = next.length;
  $('vacancies').textContent = next.reduce((n, s) => n + s.capacity - s.confirmed, 0);
  $('confirmed').textContent = next.reduce((n, s) => n + s.confirmed, 0);
  $('waiting').textContent = next.reduce((n, s) => n + s.waiting, 0);
  const term = $('search').value.trim().toLocaleLowerCase('en-US');
  const program = $('program-filter').value;
  const status = $('status-filter').value;
  const matches = state.shifts.filter(shift => {
    const text = [shift.title, shift.program, shift.location].join(' ').toLocaleLowerCase('en-US');
    if (!text.includes(term) || (program && String(shift.program_id) !== program)) return false;
    if (view === 'mine' && !shift.mine) return false;
    if (status === 'all') return true;
    if (status === 'past') return !upcoming(shift);
    return upcoming(shift) && (status !== 'vacant' || shift.capacity > shift.confirmed);
  });
  const list = $('shift-list');
  list.replaceChildren();
  let lastDay = '';
  for (const shift of matches) {
    const day = dayFormat.format(new Date(shift.starts_at));
    if (day !== lastDay) list.append(el('h2', day, 'day-title'));
    lastDay = day;
    list.append(shiftRow(shift));
  }
  if (!matches.length) {
    list.append(el('p', 'No shifts match these filters.', 'empty'));
  }
}

function renderActivity() {
  const list = $('event-list');
  list.replaceChildren();
  for (const event of state.events) {
    const row = el('li');
    const label = [events[event.kind], event.title, event.person].filter(Boolean).join(' · ');
    row.append(el('span', label), el('small', dateTime.format(new Date(event.happened_at))));
    list.append(row);
  }
  if (!state.events.length) list.append(el('li', 'No activity yet.'));
}

function render() {
  for (const node of document.querySelectorAll('[data-view]')) {
    if (node.dataset.view === view) node.setAttribute('aria-current', 'page');
    else node.removeAttribute('aria-current');
  }
  $('heading').textContent = titles[view];
  $('context').textContent = view === 'schedule'
    ? `${state.programs.length} programs · Local times`
    : view === 'mine' ? 'Your confirmed and waitlisted shifts.' : 'The 30 most recent changes.';
  $('schedule').hidden = view === 'activity';
  $('activity').hidden = view !== 'activity';
  if (view === 'activity') renderActivity();
  else renderSchedule();
}

function openModal(title) {
  modalBody.replaceChildren();
  $('modal-title').textContent = title;
  $('modal-error').textContent = '';
  if (!modal.open) {
    focusReturn = document.activeElement;
    modal.showModal();
  }
}

modal.addEventListener('close', () => {
  modalBody.replaceChildren();
  if (focusReturn?.isConnected) focusReturn.focus();
  else document.querySelector('[data-view][aria-current]')?.focus();
});
$('close-modal').addEventListener('click', () => modal.close());

function bindForm(form, submit) {
  form.addEventListener('submit', event => {
    event.preventDefault();
    const button = form.querySelector('button[type=submit], button:not([type])');
    perform(button, () => submit(Object.fromEntries(new FormData(form))));
  });
}

function weeklyDate(value, week) {
  const date = new Date(value);
  date.setDate(date.getDate() + 7 * week);
  return date.toISOString();
}

function showCreate(kind) {
  if (kind === 'shift' && !state.programs.length) {
    announce('Create a program before adding shifts.', true);
    showCreate('program');
    return;
  }
  const config = {
    program: ['Add program', '/api/programs', 'Program created.'],
    shift: ['Add shift', '/api/shifts', 'Shift created.'],
    invite: ['Add volunteer', '/api/invites', 'Volunteer added.'],
  }[kind];
  openModal(config[0]);
  const form = $(`${kind}-form`).content.firstElementChild.cloneNode(true);
  if (kind === 'shift') {
    form.elements.program_id.replaceChildren(...state.programs.map(p => new Option(p.name, p.id)));
  }
  modalBody.append(form);
  form.querySelector('input, select')?.focus();
  bindForm(form, async data => {
    if (kind === 'shift') {
      data.program_id = Number(data.program_id);
      data.capacity = Number(data.capacity);
      data.occurrences = Array.from({ length: Number(data.weeks) }, (_, week) => ({
        starts_at: weeklyDate(data.starts_at, week),
        ends_at: weeklyDate(data.ends_at, week),
      }));
      delete data.starts_at;
      delete data.ends_at;
      delete data.weeks;
    }
    const result = await api(config[1], data);
    await refresh();
    if (kind === 'invite') {
      openModal('Volunteer access code');
      const key = el('input');
      key.value = result.accessKey;
      key.readOnly = true;
      key.setAttribute('aria-label', 'Volunteer access code');
      modalBody.append(el('p', `Access code created for ${result.name}. Save it now. It will only be shown once.`), key);
      key.focus();
      key.select();
    } else {
      modal.close();
      announce(kind === 'shift' && result.created > 1 ? `${result.created} weekly shifts created.` : config[2]);
    }
  });
}

function showShift(id) {
  const shift = state.shifts.find(item => item.id === id);
  if (!shift) return;
  const base = `/api/shifts/${id}`;
  openModal(shift.title);
  modalBody.append(el('p', `${shift.program} · ${shift.location}`),
    el('p', `${dateTime.format(new Date(shift.starts_at))} – ${dateTime.format(new Date(shift.ends_at))}`),
    el('p', `${shift.confirmed} / ${shift.capacity} confirmed · ${shift.waiting} waitlisted`));
  if (shift.program_description) modalBody.append(el('small', shift.program_description));
  if (shift.notes) modalBody.append(el('p', shift.notes));
  if (state.person.role === 'member' && shift.my_attendance) {
    modalBody.append(el('p', shift.my_attendance === 'present' ? 'Attendance: Present.' : 'Attendance: Absent.'));
  }
  if (state.person.role === 'member' && upcoming(shift)) {
    const text = shift.mine ? 'Withdraw my sign-up' : shift.capacity === shift.confirmed ? 'Join waitlist' : 'Join shift';
    modalBody.append(action(text, async () => {
      if (shift.mine === 'confirmed' && !window.confirm('Withdraw your sign-up for this shift?')) return;
      const value = await api(`${base}/${shift.mine ? 'leave' : 'join'}`, {});
      await refresh();
      modal.close();
      announce(shift.mine ? 'Your sign-up was withdrawn.' : value.state === 'waiting'
        ? 'You joined the waitlist. If a spot opens, check this board for your updated status.' : 'Your sign-up is confirmed.');
    }, 'primary'));
  }
  if (state.person.role === 'admin') showRoster(shift, base);
}

function showRoster(shift, base) {
  const roster = el('section', '', 'roster');
  roster.append(el('h3', 'Volunteers'));
  if (!shift.roster.length) roster.append(el('p', 'No sign-ups yet.', 'muted'));
  for (const member of shift.roster) {
    const row = el('div', '', 'roster-row');
    const info = el('div');
    info.append(el('strong', member.name), el('small', member.state === 'confirmed' ? ' · Confirmed' : ' · Waitlisted'));
    row.append(info);
    if (!shift.cancelled && !upcoming(shift) && member.state === 'confirmed') {
      const attendance = el('select');
      attendance.setAttribute('aria-label', `${member.name} attendance`);
      attendance.replaceChildren(new Option('Not recorded', ''), new Option('Present', 'present'), new Option('Absent', 'absent'));
      attendance.value = member.attendance || '';
      attendance.addEventListener('change', () => perform(attendance, async () => {
        try {
          await api(`${base}/attendance`, { person_id: member.person_id, attendance: attendance.value || null });
          await refresh();
          showShift(shift.id);
        } catch (error) {
          attendance.value = member.attendance || '';
          throw error;
        }
      }));
      row.append(attendance);
    }
    roster.append(row);
  }
  modalBody.append(roster);
  if (!upcoming(shift)) return;

  const form = el('form', '', 'stack');
  const label = el('label', 'Capacity');
  const input = el('input');
  input.type = 'number';
  input.name = 'capacity';
  input.min = String(Math.max(1, shift.confirmed));
  input.max = '500';
  input.value = shift.capacity;
  input.required = true;
  label.append(input);
  form.append(label, el('button', 'Update capacity'));
  bindForm(form, async data => {
    const result = await api(`${base}/capacity`, { capacity: Number(data.capacity) });
    await refresh();
    showShift(shift.id);
    announce(result.promoted ? `${result.promoted} waitlisted sign-ups confirmed.` : 'Capacity updated.');
  });
  modalBody.append(form, action('Cancel shift', async () => {
    if (!window.confirm('Cancel this shift?')) return;
    await api(`${base}/cancel`, {});
    await refresh();
    modal.close();
    announce('Shift cancelled.');
  }, 'danger'));
}

for (const node of document.querySelectorAll('[data-view]')) {
  node.addEventListener('click', () => {
    view = node.dataset.view;
    $('status-filter').value = view === 'mine' ? 'all' : 'upcoming';
    render();
  });
}
for (const node of document.querySelectorAll('[data-form]')) {
  node.addEventListener('click', () => showCreate(node.dataset.form));
}
for (const id of ['search', 'program-filter', 'status-filter']) {
  $(id).addEventListener('input', renderSchedule);
}
$('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  const submit = event.currentTarget.querySelector('button');
  if (submit.disabled) return;
  submit.disabled = true;
  $('login-error').textContent = '';
  try {
    await api('/api/login', { key: $('key').value });
    $('key').value = '';
    $('search').value = '';
    view = 'schedule';
    await refresh();
  } catch (error) {
    $('login-error').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});
$('logout').addEventListener('click', () => perform($('logout'), async () => {
  await api('/api/logout', {});
  showLogin();
}));
$('refresh').addEventListener('click', () => perform($('refresh'), refresh));

refresh().catch(error => {
  showLogin();
  if (error.status !== 401) $('login-error').textContent = 'Could not connect to ShiftRelay.';
});
