'use strict';

/* ---------- helpers ---------- */

const $ = (sel) => document.querySelector(sel);

// Build DOM without innerHTML: names and descriptions come from the filesystem
// and must never be interpreted as markup.
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

function append(parent, ...kids) {
  parent.append(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

// Display settings. The app saves them (see saveSettings); localStorage is the cache and the fallback.
const SETTING_DEFAULTS = { theme: 'auto', size: 'normal', units: 'binary', clock: '24', motion: 'on', tab: 'overview' };
const SETTING_VALUES = {
  theme: ['auto', 'light', 'dark'],
  size: ['small', 'normal', 'large'],
  units: ['binary', 'decimal'],
  clock: ['24', '12', 'auto'],
  motion: ['on', 'off'],
  tab: ['overview', 'subvolumes', 'snapper', 'schedules', 'maintenance'],
};

function loadSettings() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('settings')); } catch (e) { /* unavailable or damaged: use defaults */ }
  const out = { ...SETTING_DEFAULTS };
  for (const [key, allowed] of Object.entries(SETTING_VALUES)) {
    if (saved && allowed.includes(saved[key])) out[key] = saved[key];
  }
  return out;
}

function storeSettings() {
  try { localStorage.setItem('settings', JSON.stringify(state.settings)); } catch (e) { /* ignore */ }
}

// Settings are saved in the app (the /data volume) so every browser uses them. The browser copy
// stays as a cache, which is what lets theme.js get the theme right before the page paints, and
// it is all there is when the app has nowhere to save them.
function adoptSavedSettings() {
  const saved = state.session.preferences;
  if (!saved) return;   // nothing saved in the app yet: keep this browser's copy
  for (const [key, allowed] of Object.entries(SETTING_VALUES)) {
    if (allowed.includes(saved[key])) state.settings[key] = saved[key];
  }
  storeSettings();
  applySettings();
}

function saveSettings() {
  storeSettings();
  applySettings();
  if (state.session.preferencesReason) return;
  api('PUT', '/api/preferences', { settings: state.settings })
    .then((r) => { state.session.preferences = r.settings; })
    .catch((e) => flash(e.message, true));
}

// theme.js applies the same attributes before the page paints; this keeps them current.
function applySettings() {
  const root = document.documentElement;
  if (state.settings.theme === 'auto') delete root.dataset.theme; else root.dataset.theme = state.settings.theme;
  if (state.settings.size === 'normal') delete root.dataset.size; else root.dataset.size = state.settings.size;
  if (state.settings.motion === 'on') delete root.dataset.motion; else root.dataset.motion = state.settings.motion;
}

function fmtBytes(n) {
  if (n == null) return '–';
  const decimal = state.settings.units === 'decimal';
  const base = decimal ? 1000 : 1024;
  const units = decimal ? ['B', 'kB', 'MB', 'GB', 'TB', 'PB'] : ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
  let i = 0, v = n;
  while (v >= base && i < units.length - 1) { v /= base; i++; }
  return (i === 0 ? v : v.toFixed(v >= 100 ? 0 : v >= 10 ? 1 : 2)) + ' ' + units[i];
}

function use12Hour() {
  const choice = state.settings.clock;
  if (choice !== 'auto') return choice === '12';
  return !!new Intl.DateTimeFormat(undefined, { hour: 'numeric' }).resolvedOptions().hour12;
}

// hour 0-23, minute and optional second to '16:05' or '4:05 PM'
function fmtClock(hour, minute, second) {
  const pad = (n) => String(n).padStart(2, '0');
  const rest = pad(minute) + (second == null ? '' : ':' + pad(second));
  if (!use12Hour()) return `${pad(hour)}:${rest}`;
  return `${hour % 12 || 12}:${rest} ${hour < 12 ? 'AM' : 'PM'}`;
}

// Times arrive as 'YYYY-MM-DD HH:MM' (seconds optional) in the server's time zone, the
// same clock snapper and btrfs use. Anything that does not look like that is shown as it came.
function fmtTime(text) {
  const m = /^(\d{4}-\d\d-\d\d)[ T](\d\d):(\d\d)(?::(\d\d))?/.exec(text || '');
  return m ? `${m[1]} ${fmtClock(Number(m[2]), Number(m[3]), m[4] == null ? null : Number(m[4]))}` : (text || '');
}

const DOCS = 'https://btrfs.readthedocs.io/en/latest/';

function docsLink(page, text) {
  return h('a', {
    class: 'docs', href: DOCS + page, target: '_blank', rel: 'noopener noreferrer',
    title: 'Open the btrfs documentation in a new tab',
  }, text);
}

// The little (i) beside a heading. `about` says what the page is about, for the tooltip.
function infoLink(page, about) {
  return h('a', {
    class: 'info', href: DOCS + page, target: '_blank', rel: 'noopener noreferrer',
    title: `About ${about} (btrfs docs, opens in a new tab)`,
    'aria-label': `About ${about} in the btrfs documentation, opens in a new tab`,
  });
}

function bar(pct, extra) {
  const p = Math.max(0, Math.min(100, pct || 0));
  const span = h('span');
  span.style.width = p + '%';
  return h('div', { class: 'bar' + (p >= 95 ? ' full' : p >= 85 ? ' warn' : '') + (extra ? ' ' + extra : '') }, span);
}

// A bar and its percentage, for a scrub or balance that is under way.
// seconds -> "2h 14m", "1m 35s", "42s"
function fmtLeft(sec) {
  if (sec == null || sec <= 0) return null;
  const hr = Math.floor(sec / 3600), min = Math.floor(sec % 3600 / 60);
  if (hr) return `${hr}h ${min}m`;
  return min ? `${min}m ${sec % 60}s` : `${sec}s`;
}

// A scrub, a balance ...: its name (if given) and its state on one line, and when it reports
// progress a bar with "NN% Complete" and "Time Left: ..." under it. It is built once and then
// updated in place, so the stripes keep moving instead of starting over at every refresh.
function taskBlock(title) {
  const stateEl = h('span', { class: 'state' });
  const fill = h('span');
  const track = h('div', { class: 'bar busy-bar' }, fill);
  const doneEl = h('span');
  const leftEl = h('span');
  const progress = h('div', { class: 'task-progress' }, track, h('div', { class: 'task-foot' }, doneEl, leftEl));
  progress.hidden = true;
  const head = title == null ? null
    : h('div', { class: 'task-head' }, h('span', { class: 'task-title' }, title), stateEl);
  return {
    el: h('div', { class: title == null ? 'task bare' : 'task' }, head, progress),
    head,
    stateEl,   // with no title, the caller puts this where it likes
    set({ state, progress: pct = null, moving = false, left = null }) {
      stateEl.hidden = state == null;
      stateEl.textContent = state == null ? '' : stateLabel(state);
      stateEl.className = 'state ' + stateKind(state);
      progress.hidden = pct == null;
      if (pct == null) return;
      const p = Math.max(0, Math.min(100, pct));
      fill.style.width = p + '%';
      track.classList.toggle('moving', moving);
      doneEl.textContent = Math.floor(p) + '% Complete';
      const t = fmtLeft(left);
      leftEl.textContent = t ? 'Time Left: ' + t : '';
    },
  };
}

// the state of a job as plain text: Running, Finished ...
function stateText(word) {
  return h('span', { class: 'state ' + stateKind(word) }, stateLabel(word));
}

// the word shown for a state: Running, Idle, Finished ...
function stateLabel(word) {
  if (word === 'none' || word === 'not running') return 'Idle';
  return word ? word[0].toUpperCase() + word.slice(1) : word;
}

function badge(text, kind) {
  return h('span', { class: 'badge' + (kind ? ' ' + kind : '') }, text);
}

// colour for a scrub / job state word
function stateKind(word) {
  if (['finished', 'done'].includes(word)) return 'ok';
  if (['running', 'paused'].includes(word)) return 'busy';
  if (['failed', 'aborted', 'interrupted'].includes(word)) return 'err';
  if (word === 'never run') return 'warn';
  return '';
}

const state = { session: null, filesystems: [], fsId: null, tab: 'overview', timer: null, polls: 0, settings: loadSettings() };

// Look again `ms` after the last look has finished, not on a fixed beat, so a slow disk never
// gets a pile of requests. Nothing is asked while the tab is hidden.
function poll(look, ms) {
  const mine = ++state.polls;
  const tick = async () => {
    if (!document.hidden) {
      try { await look(); } catch (e) { /* the next look will try again */ }
    }
    if (state.polls === mine) state.timer = setTimeout(tick, ms);
  };
  state.timer = setTimeout(tick, ms);
}

function stopPolling() {
  state.polls++;
  clearTimeout(state.timer);
}

async function api(method, url, body) {
  const opts = { method, credentials: 'same-origin', headers: { 'X-Requested-With': 'btrfs-ui' } };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  let data = null;
  try { data = await res.json(); } catch (e) { /* not json */ }
  if (res.status === 401 && url !== '/api/login') {
    showLogin();
    throw new Error('Sign in required');
  }
  if (!res.ok) throw new Error((data && data.error) || res.statusText);
  return data;
}

let noticeTimer = null;
function flash(message, isError) {
  const n = $('#notice');
  const wrap = $('#notice-wrap');
  n.textContent = message;
  n.className = isError ? 'error' : '';
  wrap.classList.add('open');   // slides open and pushes the page down; see .notice-wrap
  clearTimeout(noticeTimer);
  if (!isError) noticeTimer = setTimeout(() => wrap.classList.remove('open'), 5000);
}

// Run an action, report the result, refresh the view.
async function perform(fn, okMessage) {
  try {
    const result = await fn();
    if (okMessage) flash(okMessage);
    await render();
    return result;
  } catch (e) {
    flash(e.message, true);
  }
}

/* ---------- dialogs ---------- */

// `extra` adds a button at the left of the footer ({ label, confirm }). It resolves { extra: true } once
// confirm() (a promise of true or false) says yes; saying no leaves the form open.
function ask({ title, message, fields = [], submit = 'OK', danger = false, extra = null }) {
  return new Promise((resolve) => {
    const form = h('form', { method: 'dialog' });
    const dlg = h('dialog', null, form);
    const wrappers = [];
    form.append(h('h3', null, title));
    if (message) form.append(h('p', null, message));
    for (const f of fields) {
      let input;
      if (f.type === 'select') {
        input = h('select', { name: f.name },
          f.options.map(([v, l]) => h('option', { value: v, selected: v === f.value }, l)));
      } else if (f.type === 'checkbox') {
        input = h('input', { type: 'checkbox', name: f.name, checked: !!f.value });
      } else {
        input = h('input', {
          type: f.type || 'text', name: f.name, value: f.value ?? '',
          placeholder: f.placeholder, required: !!f.required, autocomplete: 'off',
        });
      }
      // `bare` leaves out the visible label and sits the box under the checkbox above it
      if (f.bare) input.setAttribute('aria-label', f.label);
      const label = f.type === 'checkbox'
        ? h('label', { class: 'check' }, input, f.label)
        : (f.bare ? null : h('label', null, f.label));
      const wrap = h('div', { class: f.bare ? 'field under' : 'field' },
        label, f.type === 'checkbox' ? null : input,
        f.hint ? h('span', { class: 'hint' }, f.hint) : null);
      form.append(wrap);
      wrappers.push([f, wrap, input]);
    }
    // showIf: { name, is: [values] } shows a field only while another field has one of those values
    // (a checkbox is 'true' or 'false'). A list of these needs every one to hold.
    // Hidden fields are disabled so they neither block submitting nor appear in the result.
    const valueOf = (el) => (el.type === 'checkbox' ? String(el.checked) : el.value);
    const syncFields = () => {
      for (const [f, wrap, input] of wrappers) {
        if (!f.showIf) continue;
        const show = [].concat(f.showIf).every((c) => c.is.includes(valueOf(form.elements[c.name])));
        wrap.hidden = !show;
        input.disabled = !show;
      }
    };
    form.addEventListener('change', syncFields);
    syncFields();
    const buttons = h('div', { class: 'buttons' },
      h('button', { class: danger ? 'danger' : 'primary', value: 'ok' }, submit),
      h('button', { value: 'cancel', formnovalidate: true }, 'Cancel'));
    if (extra) {
      buttons.append(h('button', {
        type: 'button', class: 'danger ghost far',
        onclick: async () => { if (await extra.confirm()) dlg.close('extra'); },
      }, extra.label));
    }
    form.append(buttons);
    dlg.addEventListener('close', () => {
      let result = null;
      if (dlg.returnValue === 'extra') {
        result = { extra: true };
      } else if (dlg.returnValue === 'ok') {
        result = {};
        for (const f of fields) {
          const el = form.elements[f.name];
          if (el.disabled) continue;
          result[f.name] = f.type === 'checkbox' ? el.checked : el.value;
        }
      }
      dlg.remove();
      resolve(result);
    });
    document.body.append(dlg);
    dlg.showModal();
    const first = form.querySelector('input:not([type=checkbox]), select');
    if (first) first.focus();
  });
}

/* ---------- views ---------- */

const TABS = [
  ['overview', 'Overview'],
  ['subvolumes', 'Subvolumes'],
  ['snapper', 'Snapper'],
  ['schedules', 'Schedules'],
  ['maintenance', 'Maintenance'],
  ['settings', 'Settings'],
];

// The Snapper tab only appears when /etc/snapper is mounted into the container.
const visibleTabs = () => TABS.filter(([id]) => id !== 'snapper' || state.session.snapper);

function panel(...kids) {
  return h('section', { class: 'panel' }, ...kids);
}

function section(title, ...kids) {
  return panel(h('h2', null, title), ...kids);
}

const SCRUB_HINT = 'No scrub history found. If scrubs have run on the host, share its ' +
  '/var/lib/btrfs directory with this container (see the README).';

// A pair may end in `true` when its value is short (a select, a tick box, a small number):
// on a phone that row keeps the label and the value side by side instead of stacked.
function kv(pairs) {
  return h('dl', { class: 'kv' },
    pairs.filter(Boolean).flatMap(([k, v, short]) => {
      const props = short ? { class: 'short' } : null;
      return [h('dt', props, k), h('dd', props, v)];
    }));
}

function noFilesystems() {
  return h('div', { class: 'panel empty' },
    h('p', null, 'No btrfs filesystems are mounted inside this container.'),
    h('p', null, 'Bind-mount your btrfs mount points into the container, for example ',
      h('span', { class: 'mono' }, '/mnt/pool:/mnt/pool'), ', and restart it.'));
}

/* Overview */

async function viewOverview(root) {
  const id = state.fsId;
  // Space, Allocation and Devices need the slow commands, so ask for them right away but do
  // not wait: Status only needs the two quick ones and is shown as soon as they are back.
  const slow = api('GET', `/api/fs/${id}/overview`);
  slow.catch(() => {});   // handled below, once there is somewhere to show it
  const [scrub0, balance0] = await Promise.all([
    api('GET', `/api/fs/${id}/scrub`), api('GET', `/api/fs/${id}/balance`)]);

  // Status comes first, and shows a scrub or balance that is under way
  const scrubT = taskBlock('Scrub');
  const balT = taskBlock('Balance');
  let latest = [scrub0, balance0];
  let showDetails = false;
  const toggle = h('button', {
    class: 'link status-toggle',
    onclick: () => { showDetails = !showDetails; drawStatus(...latest); },
  });
  scrubT.head.insertBefore(toggle, scrubT.stateEl);
  const hint = h('p', { class: 'muted' }, SCRUB_HINT);
  const details = h('div', { class: 'status-details' });
  scrubT.el.append(hint, details);
  const status = panel(h('h2', null, 'Status'), scrubT.el, balT.el);
  function drawStatus(scrub, balance) {
    latest = [scrub, balance];
    const rows = scrub.pairs.filter(([k]) => k !== 'Status').map(([k, v]) => [k, fmtScrubValue(v)]);
    status.classList.toggle('busy',
      scrub.running || ['running', 'paused', 'cancelling'].includes(balance.state));
    scrubT.set({ state: scrub.status, progress: scrub.running ? scrub.progress : null, left: scrub.time_left, moving: true });
    toggle.hidden = !rows.length;
    toggle.textContent = showDetails ? 'hide details' : 'details';
    toggle.setAttribute('aria-expanded', String(showDetails));
    hint.hidden = scrub.status !== 'never run';
    details.hidden = !(showDetails && rows.length);
    if (!details.hidden) details.replaceChildren(kv(rows));
    balT.set({ state: balance.state, progress: balance.progress, moving: balance.state === 'running' });
  }
  drawStatus(scrub0, balance0);

  // Space, Allocation and Devices go in below Status. A "Loading…" box only appears if that takes
  // a moment, so a quick load does not flicker. The server keeps its last answer, so after the
  // first visit they show at once; a copy that was out of date is swapped for a current one a
  // few seconds later, and they are looked at again every so often while the page is open.
  const waiting = panel(h('p', { class: 'muted' }, 'Loading…'));
  const later = setTimeout(() => status.after(waiting), 400);
  status.classList.add('pending');
  append(root, status);
  let mine = 0;            // the poll that belongs to this page; another page replaces it
  let shown = [];          // the panels below Status
  let shownKey = '';       // what they were drawn from, so an unchanged answer touches nothing
  let busy = true;         // an answer is on its way
  let nextLook = 0;
  const draw = (nodes, key) => {
    clearTimeout(later);
    waiting.remove();
    status.classList.remove('pending');
    if (key === shownKey) return;
    shownKey = key;
    const raw = nodes.map((n) => n.querySelector('details')).find(Boolean);
    if (raw && shown.some((n) => n.querySelector('details')?.open)) raw.open = true;
    if (shown[0]?.isConnected) {
      shown[0].before(...nodes);
      shown.forEach((n) => n.remove());
    } else {
      status.after(...nodes);
    }
    shown = nodes;
  };
  const arrived = (d) => {
    // scrub and balance are shown in Status and change all the time, so they do not count here
    draw(overviewPanels(d).filter(Boolean), JSON.stringify({ ...d, stale: 0, scrub: 0, balance: 0 }));
    nextLook = Date.now() + (d.stale ? 0 : 15000);
  };
  const failed = (e) => {
    draw(e.message === 'Sign in required' ? [] : [panel(h('p', { class: 'err' }, e.message))], 'error ' + e.message);
    nextLook = Date.now() + 15000;
  };
  slow.then(arrived, failed).finally(() => { busy = false; });
  const lookAgain = async () => {
    if (busy) return;
    busy = true;
    try {
      const d = await api('GET', `/api/fs/${id}/overview`);
      if (state.polls === mine) arrived(d);
    } catch (e) {
      if (state.polls === mine) failed(e);
    } finally {
      busy = false;
    }
  };

  poll(async () => {
    if (Date.now() >= nextLook) lookAgain();   // not waited for: it can be slow
    const [scrub, balance] = await Promise.all([
      api('GET', `/api/fs/${id}/scrub`), api('GET', `/api/fs/${id}/balance`)]);
    drawStatus(scrub, balance);
  }, 5000);
  mine = state.polls;
}

function overviewPanels(d) {
  const u = d.usage || {};
  const pct = u.device_size ? (u.used / u.device_size) * 100 : 0;
  return [
    section('Space',
      kv([
        ['Label', d.label || h('span', { class: 'muted' }, '(none)')],
        ['UUID', h('span', { class: 'mono' }, d.uuid)],
        ['Raw Size', fmtBytes(u.device_size)],
        ['Allocated', fmtBytes(u.device_allocated)],
        ['Used', `${fmtBytes(u.used)} (${pct.toFixed(1)}%)`],
        ['Free (estimated)', u.free_estimated != null
          ? fmtBytes(u.free_estimated) + (u.free_estimated_min != null && u.free_estimated_min !== u.free_estimated
            ? ` (min ${fmtBytes(u.free_estimated_min)})` : '')
          : '–'],
      ]),
      bar(pct, 'space-bar')),

    section('Allocation',
      h('table', { class: 'cards' },
        h('thead', null, h('tr', null,
          h('th', null, 'Type'), h('th', null, 'Profile'),
          h('th', { class: 'num' }, 'Allocated'), h('th', { class: 'num' }, 'Used'), h('th', null, ''))),
        h('tbody', null, d.allocation.map((a) => h('tr', null,
          h('td', { class: 'title' }, a.type), h('td', { 'data-label': 'Profile' }, a.profile),
          h('td', { class: 'num', 'data-label': 'Allocated' }, fmtBytes(a.total)),
          h('td', { class: 'num', 'data-label': 'Used' }, fmtBytes(a.used)),
          h('td', { class: 'wide' }, a.total ? bar((a.used / a.total) * 100) : null)))))),

    section('Devices',
      h('table', { class: 'cards' },
        h('thead', null, h('tr', null,
          h('th', null, 'ID'), h('th', null, 'Device'),
          h('th', { class: 'num' }, 'Size'), h('th', { class: 'num' }, 'Allocated'), h('th', null, 'Errors'))),
        h('tbody', null, d.devices.map((dev) => h('tr', null,
          h('td', { 'data-label': 'ID' }, dev.devid),
          h('td', { class: 'mono title' }, dev.path, dev.missing ? [' ', badge('missing', 'err')] : null),
          h('td', { class: 'num', 'data-label': 'Size' }, fmtBytes(dev.size)),
          h('td', { class: 'num', 'data-label': 'Allocated' }, fmtBytes(dev.used)),
          h('td', { 'data-label': 'Errors' }, errorCell(dev))))))),

    d.warnings.length ? section('Warnings', d.warnings.map((w) => h('p', { class: 'warn' }, w))) : null,

    panel(h('details', null,
      h('summary', null, 'Raw filesystem usage'),
      h('pre', null, d.usage_text || '(unavailable)')))
  ];
}

function errorCell(dev) {
  if (!dev.error_total) return badge('none');
  const labels = [['write_io_errs', 'write'], ['read_io_errs', 'read'], ['flush_io_errs', 'flush'],
    ['corruption_errs', 'corruption'], ['generation_errs', 'generation']];
  return badge(labels.filter(([k]) => dev.errors[k]).map(([k, l]) => `${l} ${dev.errors[k]}`).join(', '), 'err');
}

/* Subvolumes */

const SNAPPER_PATH = /(^|\/)\.snapshots\/\d+\/snapshot$/;

async function viewSubvolumes(root) {
  const d = await api('GET', `/api/fs/${state.fsId}/subvolumes`);
  const subvols = d.subvolumes.filter((s) => !s.snapshot);
  const snaps = d.subvolumes.filter((s) => s.snapshot);
  const pathOf = new Map(d.subvolumes.filter((s) => s.uuid).map((s) => [s.uuid, s.path]));
  // keep the filter across refreshes (every action re-renders the view)
  const hideSnapper = h('input', { type: 'checkbox', checked: state.svHide !== false });
  const filter = h('input', { type: 'search', placeholder: 'Filter by path', value: state.svFilter || '' });
  const tbody = h('tbody');
  const count = h('span', { class: 'muted' });

  function drawRows() {
    const q = filter.value.trim().toLowerCase();
    const rows = snaps.filter((s) =>
      (!hideSnapper.checked || !SNAPPER_PATH.test(s.path)) && (!q || s.path.toLowerCase().includes(q)));
    count.textContent = `${rows.length} of ${snaps.length}`;
    tbody.replaceChildren(...rows.map(snapshotRow));
    if (!rows.length) {
      tbody.append(h('tr', null, h('td', { colspan: 7, class: 'muted wide' },
        snaps.length ? 'No snapshots match.' : 'No snapshots.')));
    }
  }

  const sizeCell = (s) => (!d.quotas ? null : h('td', { class: 'num', 'data-label': 'Size' }, s.referenced != null
    ? h('span', null, fmtBytes(s.referenced), h('div', { class: 'muted' }, fmtBytes(s.exclusive) + ' excl.')) : ''));

  const flagsCell = (s) => {
    const flags = [];
    if (s.snapshot ? !s.readonly : s.readonly) flags.push(badge(s.snapshot ? 'writable' : 'read-only'));
    if (s.default) flags.push(badge('default', 'accent'));
    if (s.mounted) flags.push(badge('mounted', 'ok'));
    return h('td', { class: 'wide' }, flags);
  };

  const actionsCell = (s) => h('td', { class: 'actions wide' },
    h('button', { class: 'link', disabled: !s.abs, onclick: () => snapshotDialog(s) }, 'Snapshot'),
    h('button', { class: 'link', disabled: !s.abs, onclick: () => toggleReadonly(s) },
      s.readonly ? 'Make writable' : 'Make read-only'),
    h('button', { class: 'link danger', disabled: s.default || s.mounted, onclick: () => deleteSubvol(s) }, 'Delete'));

  const subvolRow = (s) => h('tr', null,
    h('td', { class: 'mono title' }, s.path),
    h('td', { 'data-label': 'ID' }, s.id),
    sizeCell(s), flagsCell(s), actionsCell(s));

  const snapshotRow = (s) => h('tr', null,
    h('td', { class: 'mono title' }, s.path),
    h('td', { 'data-label': 'ID' }, s.id),
    h('td', { class: 'nowrap', 'data-label': 'Created' }, s.created ? fmtTime(s.created) : ''),
    h('td', { class: 'mono', 'data-label': 'Source' }, pathOf.get(s.parent_uuid) || '—'),
    sizeCell(s), flagsCell(s), actionsCell(s));

  async function snapshotDialog(s) {
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const stamp = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}`;
    const r = await ask({
      title: 'Create snapshot',
      message: `Snapshot of ${s.path}`,
      fields: [
        { name: 'dest', label: 'Destination path', value: `${s.path}-${stamp}`, required: true,
          hint: 'Relative to the filesystem top level. Must not exist yet.' },
        { name: 'readonly', label: 'Read-only', type: 'checkbox', value: true },
      ],
      submit: 'Create snapshot',
    });
    if (r) perform(() => api('POST', `/api/fs/${state.fsId}/subvolumes/snapshot`,
      { id: s.id, dest: r.dest, readonly: r.readonly }), 'Snapshot Created');
  }

  async function toggleReadonly(s) {
    const r = await ask({
      title: s.readonly ? 'Make writable?' : 'Make read-only?',
      message: s.readonly
        ? `${s.path} will become writable. If it was received with btrfs receive, this breaks incremental sends.`
        : `${s.path} will become read-only.`,
      submit: 'Confirm',
    });
    if (r) perform(() => api('POST', `/api/fs/${state.fsId}/subvolumes/readonly`,
      { id: s.id, readonly: !s.readonly }), 'Updated');
  }

  async function deleteSubvol(s) {
    const r = await ask({
      title: 'Delete Subvolume?',
      message: `${s.path} (ID ${s.id}) and everything in it will be deleted. This cannot be undone.`,
      submit: 'Delete', danger: true,
    });
    if (r) perform(() => api('POST', `/api/fs/${state.fsId}/subvolumes/delete`, { id: s.id }), 'Deleted');
  }

  async function createDialog() {
    const r = await ask({
      title: 'Create Subvolume',
      fields: [{ name: 'path', label: 'Path', required: true, placeholder: '@data/photos',
        hint: 'Relative to the filesystem top level. The parent directory must exist.' }],
      submit: 'Create',
    });
    if (r) perform(() => api('POST', `/api/fs/${state.fsId}/subvolumes/create`, { path: r.path }), 'Subvolume Created');
  }

  filter.addEventListener('input', () => { state.svFilter = filter.value; drawRows(); });
  hideSnapper.addEventListener('change', () => { state.svHide = hideSnapper.checked; drawRows(); });

  const sizeHead = () => (d.quotas ? h('th', { class: 'num' }, 'Size') : null);
  append(root,
    d.top_level_mounted ? null : h('div', { class: 'panel warn' },
      'The filesystem top level (subvolid=5) is not mounted in this container, so some subvolumes are not reachable.'),
    panel(
      h('div', { class: 'panel-head' }, h('h2', null, 'Subvolumes'),
        h('div', { class: 'head-actions' },
          infoLink('Subvolumes.html', 'subvolumes'),
          h('button', { class: 'primary', onclick: createDialog }, 'Create Subvolume'))),
      h('table', { class: 'cards' },
        h('thead', null, h('tr', null,
          h('th', null, 'Path'), h('th', null, 'ID'), sizeHead(), h('th', null, ''), h('th', null, ''))),
        h('tbody', null, subvols.length ? subvols.map(subvolRow)
          : h('tr', null, h('td', { colspan: 5, class: 'muted wide' }, 'No subvolumes.')))),
      d.quotas ? null : h('p', { class: 'muted' },
        'Sizes appear here when quotas are enabled (btrfs quota enable). ', infoLink('Qgroups.html', 'quotas'))),
    panel(
      h('div', { class: 'panel-head' }, h('h2', null, 'Snapshots'), count),
      h('div', { class: 'toolbar snap-tools' },
        filter, h('label', { class: 'check' }, hideSnapper, 'hide snapper snapshots')),
      h('table', { class: 'cards' },
        h('thead', null, h('tr', null,
          h('th', null, 'Path'), h('th', null, 'ID'), h('th', null, 'Created'), h('th', null, 'Source'),
          sizeHead(), h('th', null, ''), h('th', null, ''))),
        tbody)));
  drawRows();
}

/* Snapper */

async function viewSnapper(root) {
  const cfgs = await api('GET', '/api/snapper/configs');
  if (!cfgs.available) {
    append(root, h('div', { class: 'panel empty' }, 'snapper is not installed in this container.'));
    return;
  }
  if (!cfgs.configs.length) {
    append(root, h('div', { class: 'panel empty' },
      h('p', null, 'No snapper configurations found.'),
      h('p', null, 'Mount ', h('span', { class: 'mono' }, '/etc/snapper'),
        ' from the host into the container, and mount the snapshotted directories at the same paths as on the host.')));
    return;
  }

  const current = sessionStorage.getItem('snapperConfig');
  let name = cfgs.configs.some((c) => c.config === current) ? current : cfgs.configs[0].config;
  const picker = h('select', null, cfgs.configs.map((c) =>
    h('option', { value: c.config, selected: c.config === name }, `${c.config}  —  ${c.subvolume}`)));
  const body = h('div', { class: 'stack' });
  picker.addEventListener('change', () => {
    name = picker.value;
    sessionStorage.setItem('snapperConfig', name);
    loadConfig();
  });
  append(root, h('div', { class: 'toolbar' }, picker), body);

  async function loadConfig() {
    body.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    let snaps, settings;
    try {
      [snaps, settings] = await Promise.all([
        api('GET', `/api/snapper/${name}/snapshots`),
        api('GET', `/api/snapper/${name}/settings`)]);
    } catch (e) {
      body.replaceChildren(panel(h('p', { class: 'err' }, e.message)));
      return;
    }
    drawConfig(snaps, settings);
  }

  function drawConfig(snaps, settings) {
    const selected = new Set();
    const compareBtn = h('button', { disabled: true }, 'Show changes');
    const deleteBtn = h('button', { class: 'danger', disabled: true }, 'Delete selected');
    const changes = h('div', { class: 'stack' });

    function syncButtons() {
      deleteBtn.disabled = selected.size === 0;
      compareBtn.disabled = selected.size !== 2;
    }

    const rows = [...snaps].reverse().map((s) => {
      const box = h('input', { type: 'checkbox' });
      box.addEventListener('change', () => {
        if (box.checked) selected.add(s.number); else selected.delete(s.number);
        syncButtons();
      });
      return h('tr', null,
        h('td', { class: 'pick' }, box), h('td', { class: 'title' }, s.number),
        h('td', { 'data-label': 'Type' }, s.type + (s.pre_number ? ` (of ${s.pre_number})` : '')),
        h('td', { 'data-label': 'Date' }, fmtTime(s.date)), h('td', { 'data-label': 'User' }, s.user),
        h('td', { class: 'muted', 'data-label': 'Cleanup' }, s.cleanup),
        h('td', { class: 'wide' }, s.description, s.userdata ? h('div', { class: 'muted' }, s.userdata) : null));
    });

    deleteBtn.addEventListener('click', async () => {
      const nums = [...selected].sort((a, b) => a - b);
      const r = await ask({
        title: 'Delete snapshots?',
        message: `Snapshot${nums.length > 1 ? 's' : ''} ${nums.join(', ')} will be deleted.`,
        submit: 'Delete', danger: true,
      });
      if (r) perform(() => api('POST', `/api/snapper/${name}/delete`, { numbers: nums }), 'Deleted');
    });

    compareBtn.addEventListener('click', async () => {
      const [a, b] = [...selected].sort((x, y) => x - y);
      changes.replaceChildren(panel(h('p', { class: 'muted' }, 'Comparing…')));
      try {
        const d = await api('GET', `/api/snapper/${name}/status?from=${a}&to=${b}`);
        changes.replaceChildren(panel(
          h('h2', null, `Changes from #${a} to #${b}`, h('small', null, `${d.changes.length}${d.truncated ? '+' : ''} files`)),
          d.changes.length
            ? h('table', null, h('tbody', null, d.changes.map((c) => h('tr', null,
              h('td', { class: 'mono' }, c.flags), h('td', { class: 'mono' }, c.path)))))
            : h('p', { class: 'muted' }, 'No differences.'),
          d.truncated ? h('p', { class: 'muted' }, 'List truncated.') : null));
      } catch (e) {
        changes.replaceChildren(panel(h('p', { class: 'err' }, e.message)));
      }
    });

    async function createSnapshot() {
      const r = await ask({
        title: 'Create Snapshot',
        fields: [
          { name: 'description', label: 'Description', value: 'manual' },
          { name: 'cleanup', label: 'Cleanup algorithm', type: 'select', value: '',
            options: [['', 'None (keep until deleted)'], ['number', 'number'], ['timeline', 'timeline']] },
        ],
        submit: 'Create Snapshot',
      });
      if (r) perform(() => api('POST', `/api/snapper/${name}/snapshots`, r), 'Snapshot Created');
    }

    async function runCleanup() {
      const r = await ask({
        title: 'Run Cleanup',
        message: 'Deletes snapshots that exceed the limits in the settings below.',
        fields: [{ name: 'algorithm', label: 'Algorithm', type: 'select', value: 'number',
          options: [['number', 'number'], ['timeline', 'timeline'], ['empty-pre-post', 'empty-pre-post']] }],
        submit: 'Run Cleanup',
      });
      if (r) perform(() => api('POST', `/api/snapper/${name}/cleanup`, r), 'Cleanup started (see Maintenance → Jobs)');
    }

    const SETTING_LABELS = [
      ['TIMELINE_CREATE', 'Create timeline snapshots', 'bool'],
      ['TIMELINE_CLEANUP', 'Clean up timeline snapshots', 'bool'],
      ['TIMELINE_LIMIT_HOURLY', 'Keep hourly', 'text'],
      ['TIMELINE_LIMIT_DAILY', 'Keep daily', 'text'],
      ['TIMELINE_LIMIT_WEEKLY', 'Keep weekly', 'text'],
      ['TIMELINE_LIMIT_MONTHLY', 'Keep monthly', 'text'],
      ['TIMELINE_LIMIT_YEARLY', 'Keep yearly', 'text'],
      ['TIMELINE_MIN_AGE', 'Timeline minimum age (seconds)', 'text'],
      ['NUMBER_CLEANUP', 'Clean up numbered snapshots', 'bool'],
      ['NUMBER_LIMIT', 'Keep numbered', 'text'],
      ['NUMBER_LIMIT_IMPORTANT', 'Keep numbered (important)', 'text'],
      ['NUMBER_MIN_AGE', 'Number minimum age (seconds)', 'text'],
      ['EMPTY_PRE_POST_CLEANUP', 'Clean up empty pre/post pairs', 'bool'],
      ['EMPTY_PRE_POST_MIN_AGE', 'Empty pair minimum age (seconds)', 'text'],
    ];
    const inputs = {};
    const grid = h('div', { class: 'form-grid' }, SETTING_LABELS.flatMap(([key, label, kind]) => {
      const val = settings.values[key] ?? '';
      inputs[key] = kind === 'bool'
        ? h('select', null, ['yes', 'no'].map((o) => h('option', { value: o, selected: o === val }, o)))
        : h('input', { type: 'text', value: val, size: 8 });
      return [h('label', null, label), inputs[key]];
    }));
    const saveBtn = h('button', { onclick: () => {
      const values = {};
      for (const [key] of SETTING_LABELS) values[key] = inputs[key].value;
      perform(() => api('POST', `/api/snapper/${name}/settings`, { values }), 'Settings saved');
    } }, 'Save settings');

    body.replaceChildren(
      h('div', { class: 'toolbar' },
        h('button', { class: 'primary', onclick: createSnapshot }, 'Create Snapshot'),
        compareBtn, deleteBtn,
        h('span', { class: 'spacer' }),
        h('button', { onclick: runCleanup }, 'Run cleanup…')),
      panel(snaps.length
        ? h('table', { class: 'cards snaps' },
          h('thead', null, h('tr', null,
            h('th', null, ''), h('th', null, '#'), h('th', null, 'Type'), h('th', null, 'Date'),
            h('th', null, 'User'), h('th', null, 'Cleanup'), h('th', null, 'Description'))),
          h('tbody', null, rows))
        : h('p', { class: 'empty' }, 'No snapshots yet.'),
        snaps.length ? h('p', { class: 'muted' }, 'Tick two snapshots to compare them.') : null),
      changes,
      panel(h('details', null, h('summary', null, 'Settings for ' + name),
        h('p', { class: 'muted' }, settings.subvolume), grid, h('div', { class: 'row' }, saveBtn))));
  }

  await loadConfig();
}

/* Schedules */

const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

function whenText(r) {
  const [hour, minute] = r.time.split(':').map(Number);
  const at = fmtClock(hour, minute);
  if (r.frequency === 'hourly') return `Every hour at :${r.time.slice(3)}`;
  if (r.frequency === 'daily') return `Daily at ${at}`;
  if (r.frequency === 'weekly') return `Every ${WEEKDAYS[r.weekday]} at ${at}`;
  return `Monthly on day ${r.monthday} at ${at}`;
}

function ruleName(r) {
  return r.type === 'snapshot' ? 'Snapshot of ' + r.source : { scrub: 'Scrub', balance: 'Balance', trim: 'Trim' }[r.type];
}

// The grey line under a task's name.
function ruleDetail(r) {
  if (r.type === 'snapshot') return h('span', { class: 'mono' }, r.source);
  if (r.type !== 'balance') return null;
  const parts = [];
  if (r.data_usage != null) parts.push(`data chunks under ${r.data_usage}% full`);
  if (r.metadata_usage != null) parts.push(`metadata chunks under ${r.metadata_usage}% full`);
  return parts.join(', ');
}

function resultKind(status) {
  return { ok: 'ok', error: 'err', skipped: 'warn' }[status] || '';
}

async function viewSchedules(root) {
  const id = state.fsId;
  const box = h('div', { class: 'stack' });
  let sig = '';

  function ruleRow(r) {
    return h('tr', null,
      h('td', { class: 'title' },
        r.type === 'snapshot' ? 'Snapshot' : ruleName(r),
        ruleDetail(r) ? h('div', { class: 'muted' }, ruleDetail(r)) : null),
      h('td', { 'data-label': 'Frequency' }, whenText(r)),
      h('td', { class: 'nowrap', 'data-label': 'Last Run' },
        r.last_text ? fmtTime(r.last_text) : h('span', { class: 'muted' }, 'not yet')),
      h('td', { class: 'nowrap', 'data-label': 'Next Run' }, r.enabled ? fmtTime(r.next_text) : badge('paused', 'warn')),
      h('td', { class: 'actions wide' },
        h('button', { class: 'link', disabled: ro, onclick: () => runNow(r) }, 'Run'),
        h('button', { class: 'link', disabled: ro, onclick: () => setEnabled(r, !r.enabled) },
          r.enabled ? 'Pause' : 'Resume'),
        h('button', { class: 'link', disabled: ro, onclick: () => scheduleDialog(r) }, 'Edit')));
  }

  let ro = false;

  function draw(o) {
    ro = o.readonly;
    const mine = o.rules.filter((r) => r.fs === id);
    const log = o.history.filter((e) => e.fs === id);
    newBtn.disabled = !o.enabled || o.readonly;
    const parts = [];
    if (!o.enabled) {
      parts.push(h('div', { class: 'panel warn' },
        o.missing
          ? h('p', null, 'Schedules are off because this container has nowhere to keep them. Mount a folder at ',
            h('span', { class: 'mono' }, o.dataDir), ' and restart, for example ',
            h('span', { class: 'mono' }, `- ./data:${o.dataDir}`), ' under volumes in your compose file.')
          : h('p', null, o.reason)));
    } else if (o.readonly) {
      parts.push(h('div', { class: 'panel warn' }, 'Read-only mode is on, so schedules are shown but will not run.'));
    }
    if (o.enabled) {
      parts.push(section('Schedules', mine.length
        ? h('table', { class: 'cards' },
          h('thead', null, h('tr', null, ['Task', 'Frequency', 'Last Run', 'Next Run', ''].map((t) => h('th', null, t)))),
          h('tbody', null, mine.map(ruleRow)))
        : h('p', { class: 'muted' }, 'No schedules yet for this filesystem.')));
      const clearBtn = h('button', { class: 'link', disabled: o.readonly || !log.length, onclick: clearHistory }, 'Clear');
      parts.push(panel(h('div', { class: 'panel-head' }, h('h2', null, 'History'), clearBtn), log.length
        ? h('table', { class: 'cards' }, h('tbody', null, log.map((e) => h('tr', null,
          h('td', { class: 'nowrap' }, fmtTime(e.time_text)),
          h('td', { class: 'title' }, e.what),
          h('td', null, badge(e.status, resultKind(e.status))),
          h('td', { class: 'wide' }, e.message, e.trigger === 'manual' ? h('span', { class: 'muted' }, ' (run by hand)') : null)))))
        : h('p', { class: 'muted' }, 'Nothing has run yet.')));
    }
    box.replaceChildren(...parts);
  }

  async function refresh(force) {
    const o = await api('GET', '/api/schedules');
    const next = JSON.stringify([o, id]);
    if (force || next !== sig) { sig = next; draw(o); }
  }

  async function runNow(r) {
    await perform(async () => {
      const res = (await api('POST', `/api/schedules/${r.id}/run`, {})).result;
      flash(res.message, res.status === 'error');
    });
  }

  function setEnabled(r, enabled) {
    perform(() => api('POST', `/api/schedules/${r.id}/enabled`, { enabled }), enabled ? 'Resumed' : 'Paused');
  }

  const confirmDelete = (r) => ask({
    title: 'Delete schedule?',
    message: `${ruleName(r)} (${whenText(r)}). ` +
      'Snapshots it already made are kept.',
    submit: 'Delete', danger: true,
  });

  async function clearHistory() {
    const ok = await ask({
      title: 'Clear history?',
      message: 'This removes every run listed under History. Your schedules are not affected.',
      submit: 'Clear', danger: true,
    });
    if (ok) perform(() => api('POST', '/api/schedules/history/clear', { fs: id }), 'History cleared');
  }

  // One form for a new schedule and for changing one; `rule` fills it in with what the schedule has now.
  async function scheduleDialog(rule) {
    const subs = (await api('GET', `/api/fs/${id}/subvolumes`)).subvolumes
      .filter((s) => s.abs && !SNAPPER_PATH.test(s.path));
    const snap = { name: 'type', is: ['snapshot'] };
    const bal = { name: 'type', is: ['balance'] };
    const had = (type, key, fallback) => (rule && rule.type === type ? rule[key] ?? '' : fallback);
    const minute = rule ? Number(rule.time.slice(3)) : 0;
    const r = await ask({
      title: rule ? 'Edit Schedule' : 'Create Schedule',
      fields: [
        { name: 'type', label: 'Task', type: 'select', value: rule ? rule.type : 'snapshot',
          options: [['snapshot', 'Snapshot'], ['scrub', 'Scrub'],
            ['balance', 'Balance'], ['trim', 'Trim (SSDs)']] },
        { name: 'source', label: 'Subvolume', type: 'select', showIf: snap, value: rule?.source,
          options: subs.map((s) => [s.path, s.path]) },
        { name: 'prefix', label: 'Name prefix', placeholder: 'defaults to the subvolume name', showIf: snap,
          value: had('snapshot', 'prefix', ''),
          hint: 'Snapshots are saved in the top-level snapshots folder, named prefix-YYYY-MM-DD_HHMM. Only snapshots with this name pattern are ever cleaned up.' },
        { name: 'limit', label: 'Limit number of backups', type: 'checkbox', showIf: snap,
          value: rule && rule.type === 'snapshot' ? rule.keep != null : true },
        { name: 'keep', label: 'Number of backups to keep', type: 'number', bare: true, required: true,
          value: rule?.keep ?? 7, showIf: [snap, { name: 'limit', is: ['true'] }],
          hint: 'Keeps newest' },
        { name: 'data_usage', label: 'Data chunks under (% full)', type: 'number', value: had('balance', 'data_usage', 10), showIf: bal,
          hint: 'Only chunks less full than this are rewritten, so it stays gentle. Leave it empty to skip data.' },
        { name: 'metadata_usage', label: 'Metadata chunks under (% full)', type: 'number', value: had('balance', 'metadata_usage', 5), showIf: bal,
          hint: 'Fill in at least one of the two.' },
        { name: 'frequency', label: 'How often', type: 'select', value: rule ? rule.frequency : 'daily',
          options: [['hourly', 'Hourly'], ['daily', 'Daily'], ['weekly', 'Weekly'], ['monthly', 'Monthly']] },
        { name: 'minute', label: 'Minute past the hour', type: 'number', value: rule?.frequency === 'hourly' ? minute : 0, required: true,
          showIf: { name: 'frequency', is: ['hourly'] } },
        { name: 'weekday', label: 'Day of the week', type: 'select', value: rule?.frequency === 'weekly' ? String(rule.weekday) : '6',
          options: WEEKDAYS.map((d, i) => [String(i), d]), showIf: { name: 'frequency', is: ['weekly'] } },
        { name: 'monthday', label: 'Day of the month', type: 'number', value: rule?.frequency === 'monthly' ? rule.monthday : 1, required: true,
          hint: '1 to 28.', showIf: { name: 'frequency', is: ['monthly'] } },
        { name: 'time', label: 'At', type: 'time', value: rule && rule.frequency !== 'hourly' ? rule.time : '03:00', required: true,
          showIf: { name: 'frequency', is: ['daily', 'weekly', 'monthly'] } },
      ],
      submit: rule ? 'Save' : 'Create',
      extra: rule ? { label: 'Delete', confirm: () => confirmDelete(rule) } : null,
    });
    if (!r) return;
    if (r.extra) perform(() => api('POST', `/api/schedules/${rule.id}/delete`, {}), 'Schedule deleted');
    else if (rule) perform(() => api('POST', `/api/schedules/${rule.id}/edit`, { ...r, fs: id }), 'Schedule Saved');
    else perform(() => api('POST', '/api/schedules', { ...r, fs: id }), 'Schedule Created');
  }

  const newBtn = h('button', { class: 'primary', onclick: () => scheduleDialog() }, 'Create Schedule');
  append(root, h('div', { class: 'toolbar' }, h('span', { class: 'spacer' }), newBtn), box);
  await refresh(true);
  poll(() => refresh(), 15000);
}

/* Maintenance */

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const BINARY = { '': 1, Ki: 1024, Mi: 1024 ** 2, Gi: 1024 ** 3, Ti: 1024 ** 4, Pi: 1024 ** 5, Ei: 1024 ** 6 };

// `btrfs scrub status` prints times like 'Sat Nov 14 11:34:19 2026' and sizes like
// '80.72MiB' or '80.75MiB/s (some device limits set)'. Show those in the chosen
// formats and leave any other line exactly as printed.
function fmtScrubValue(text) {
  const t = /^[A-Z][a-z]{2} ([A-Z][a-z]{2}) +(\d{1,2}) (\d\d:\d\d:\d\d) (\d{4})$/.exec(text);
  if (t && MONTHS.includes(t[1])) {
    const month = String(MONTHS.indexOf(t[1]) + 1).padStart(2, '0');
    return fmtTime(`${t[4]}-${month}-${t[2].padStart(2, '0')} ${t[3]}`);
  }
  const n = /^(\d+(?:\.\d+)?)(Ki|Mi|Gi|Ti|Pi|Ei)?B(\/s)?(.*)$/.exec(text);
  if (n) return fmtBytes(Number(n[1]) * BINARY[n[2] || '']) + (n[3] || '') + n[4];
  return text;
}

async function viewMaintenance(root) {
  const id = state.fsId;

  // scrub
  const scrubT = taskBlock(null);
  const scrubHint = h('p', { class: 'muted' }, SCRUB_HINT);
  const scrubRows = h('div');
  const scrubStatus = h('div', null, scrubT.el, scrubHint, scrubRows);
  const scrubRO = h('input', { type: 'checkbox' });
  const scrubStart = h('button', { class: 'primary' }, 'Run');
  const scrubCancel = h('button', { class: 'cancel' }, 'Cancel');
  const scrubResume = h('button', null, 'Resume');
  const scrubAct = (action) => perform(
    () => api('POST', `/api/fs/${id}/scrub`, { action, readonly: scrubRO.checked }), 'Done');
  scrubStart.onclick = () => scrubAct('start');
  scrubCancel.onclick = () => scrubAct('cancel');
  scrubResume.onclick = () => scrubAct('resume');

  // balance
  const balT = taskBlock(null);
  const balText = h('p');
  const balStatus = h('div', null, balT.el, balText);
  const dUsage = h('input', { type: 'number', min: 0, max: 100, value: 50, size: 4 });
  const mUsage = h('input', { type: 'number', min: 0, max: 100, value: 50, size: 4 });
  const balStart = h('button', { class: 'primary' }, 'Run');
  const balCancel = h('button', { class: 'cancel' }, 'Cancel');
  balStart.onclick = async () => {
    const r = await ask({
      title: 'Balance',
      message: 'Balance rewrites chunks and can take a long time and add load. ' +
        'Only chunks less than the given percent full are rewritten.',
      submit: 'Start',
    });
    if (!r) return;
    perform(() => api('POST', `/api/fs/${id}/balance`, {
      action: 'start',
      data_usage: dUsage.value === '' ? null : dUsage.value,
      metadata_usage: mUsage.value === '' ? null : mUsage.value,
    }), 'Balance Started');
  };
  balCancel.onclick = () => perform(() => api('POST', `/api/fs/${id}/balance`, { action: 'cancel' }), 'Cancel requested');

  // defrag
  const defragPath = h('input', { type: 'text', placeholder: '@data/photos', size: 28 });
  const defragComp = h('select', null, [['', 'No recompression'], ['zstd', 'zstd'], ['zlib', 'zlib'], ['lzo', 'lzo']]
    .map(([v, l]) => h('option', { value: v }, l)));
  const defragSize = h('input', { type: 'text', placeholder: '32M', size: 6 });
  const defragBtn = h('button', null, 'Run');
  defragBtn.onclick = async () => {
    if (!defragPath.value.trim()) { flash('Enter a path to defragment', true); return; }
    const r = await ask({
      title: 'Defragment',
      message: 'Defragmenting breaks the sharing between snapshots and the original data, ' +
        'so space usage can grow a lot if the path has snapshots.',
      submit: 'Start',
    });
    if (!r) return;
    perform(() => api('POST', `/api/fs/${id}/defrag`, {
      path: defragPath.value, recursive: true,
      compression: defragComp.value, target_size: defragSize.value,
    }), 'Defragment started');
  };

  const trimBtn = h('button', null, 'Run');
  trimBtn.onclick = () => perform(() => api('POST', `/api/fs/${id}/trim`, {}), 'Trim Started');

  const jobsBox = h('div');

  const scrubPanel = section(['Scrub', infoLink('Scrub.html', 'scrub'), scrubT.stateEl],
      scrubStatus,
      h('div', { class: 'row' }, scrubStart, scrubResume, scrubCancel,
        h('label', { class: 'check' }, scrubRO, 'Check only, do not repair')));
  const balPanel = section(['Balance', infoLink('Balance.html', 'balance'), balT.stateEl],
      balStatus,
      h('div', { class: 'row' },
        h('label', { class: 'check' }, 'Data chunks under', dUsage, '% full'),
        h('label', { class: 'check' }, 'Metadata chunks under', mUsage, '% full')),
      h('div', { class: 'row' }, balStart, balCancel));

  append(root,
    scrubPanel,
    balPanel,
    section(['Defragment', infoLink('Defragmentation.html', 'defragmenting')],
      h('div', { class: 'row first' },
        h('label', { class: 'check grow' }, 'Folder', defragPath), defragComp,
        h('label', { class: 'check' }, 'Target extent size', defragSize), defragBtn)),
    section(['Trim', infoLink('Trim.html', 'trim')],
      h('p', null, 'Discard unused blocks on SSDs.'), h('div', { class: 'row' }, trimBtn)),
    section('Jobs', jobsBox));

  function drawScrub(s) {
    // the status word is already shown at the top, so drop it from the detail rows
    const rows = s.pairs.filter(([k]) => k !== 'Status').map(([k, v]) => [k, fmtScrubValue(v)]);
    scrubPanel.classList.toggle('busy', s.running);
    scrubT.set({ state: s.status, progress: s.running ? s.progress : null, left: s.time_left, moving: true });
    scrubHint.hidden = s.status !== 'never run';
    scrubRows.replaceChildren(...(rows.length ? [kv(rows)]
      : s.status === 'never run' ? [] : [h('pre', null, s.text || 'No status')]));
    scrubStart.disabled = s.running;
    scrubCancel.disabled = !s.running;
    scrubResume.disabled = s.running || !['aborted', 'interrupted'].includes(s.status);
  }

  function drawBalance(b) {
    balPanel.classList.toggle('busy', ['running', 'paused', 'cancelling'].includes(b.state));
    balT.set({ state: b.state === 'unknown' ? null : b.state, progress: b.progress, moving: b.state === 'running' });
    balText.textContent = b.text || 'No status';
    balStart.disabled = b.state !== 'none';
    balCancel.disabled = !['running', 'paused'].includes(b.state);
  }

  let jobsSig = '';
  function drawJobs(list) {
    const sig = JSON.stringify(list);
    if (sig === jobsSig) return;
    jobsSig = sig;
    const open = new Set([...jobsBox.querySelectorAll('details[open]')].map((d) => d.dataset.id));
    if (!list.length) { jobsBox.replaceChildren(h('p', { class: 'muted' }, 'No jobs yet.')); return; }
    jobsBox.replaceChildren(h('table', { class: 'cards' }, h('tbody', null, list.map((j) => {
      const det = h('details', { 'data-id': j.id },
        h('summary', null, 'output'),
        h('pre', null, j.output.join('\n') || '(no output)'));
      if (open.has(j.id)) det.open = true;
      return h('tr', null,
        h('td', { class: 'title' }, j.title, h('div', { class: 'muted' }, fmtTime(j.started_text)), det),
        h('td', null, stateText(j.state)),
        h('td', { class: 'actions' }, j.state === 'running'
          ? h('button', { class: 'link', onclick: () => perform(() => api('POST', `/api/jobs/${j.id}/cancel`, {})) }, 'Cancel')
          : null));
    }))));
  }

  async function refresh() {
    const [s, b, j] = await Promise.all([
      api('GET', `/api/fs/${id}/scrub`), api('GET', `/api/fs/${id}/balance`), api('GET', '/api/jobs')]);
    drawScrub(s); drawBalance(b); drawJobs(j);
  }
  await refresh();
  poll(refresh, 3000);
}

/* Settings */

async function viewSettings(root) {
  const sess = state.session;
  function choice(label, key, options) {
    const sel = h('select', null, options.map(([v, l]) => h('option', { value: v, selected: v === state.settings[key] }, l)));
    sel.addEventListener('change', () => {
      state.settings[key] = sel.value;
      saveSettings();
    });
    return [label, h('div', null, sel), true];
  }

  const tabOptions = visibleTabs().filter(([id]) => id !== 'settings');
  const display = kv([
    choice('Default View', 'tab', tabOptions.map(([id, label]) => [id, label])),
    choice('Theme', 'theme', [['auto', 'Auto'], ['light', 'Light'], ['dark', 'Dark']]),
    choice('Font Size', 'size', [['small', 'Small'], ['normal', 'Medium'], ['large', 'Large']]),
    choice('Unit Type', 'units', [['binary', 'Binary (TiB)'], ['decimal', 'Decimal (TB)']]),
    choice('Time Format', 'clock', [['24', '24-hour'], ['12', '12-hour']]),
    choice('Animations', 'motion', [['on', 'On'], ['off', 'Off']]),
  ]);

  const reset = h('button', { onclick: () => {
    state.settings = { ...SETTING_DEFAULTS };
    saveSettings();
    render();
  } }, 'Reset to defaults');

  const test = h('button', { onclick: async () => {
    test.disabled = true;
    try {
      await api('POST', '/api/notify/test');
      flash('Test message sent');
    } catch (e) {
      flash(e.message, true);
    }
    test.disabled = false;
  } }, 'Test');

  // What can be switched on or off. The ids are the "event" field of the message.
  const messages = [
    ['scrub_started', 'Scrub Started', 'When a scrub starts'],
    ['scrub_errors', 'Scrub Errors', 'When a scrub finishes with errors'],
    ['scrub_ok', 'Clean Scrubs', 'When a scrub finishes with no errors'],
    ['schedule_failed', 'Schedule Failures', 'When a scheduled snapshot, scrub, balance or trim fails'],
  ];
  const lockedWhy = sess.readonly ? 'These cannot be changed in read-only mode.' : sess.webhookReason;

  const wanted = kv(messages.map(([id, label, text]) => {
    const box = h('input', { type: 'checkbox', checked: !!(sess.webhookEvents || {})[id], disabled: !!lockedWhy });
    box.addEventListener('change', async () => {
      box.disabled = true;
      try {
        const saved = await api('PUT', '/api/notifications', { events: { [id]: box.checked } });
        sess.webhookEvents = saved.events;
        flash('Saved');
      } catch (e) {
        box.checked = !box.checked;
        flash(e.message, true);
      }
      box.disabled = false;
    });
    return [label, h('label', { class: 'check' }, box, text)];
  }));

  const notifications = sess.webhook
    ? [
      wanted,
      lockedWhy ? h('p', { class: 'muted' }, lockedWhy) : null,
      h('div', { class: 'row' }, test),
    ]
    : [h('p', null, 'Not set up. Set ', h('span', { class: 'mono' }, 'BTRFS_UI_WEBHOOK_URL'),
      ' in the compose file to get a message when a scrub finds errors or a schedule fails.')];

  append(root,
    section('Display',
      display,
      h('p', { class: 'muted' }, sess.preferencesReason
        ? 'These settings are saved in this browser only. ' + sess.preferencesReason
        : 'These settings are saved in the app.'),
      h('div', { class: 'row' }, reset)),
    section('Notifications', ...notifications),
    await mqttSection(sess),
    section('About',
      kv([
        ['btrfs-ui', sess.version, true],
        sess.btrfsProgs ? ['btrfs-progs', sess.btrfsProgs, true] : null,
        ['Permission Mode', sess.readonly ? 'Read-Only' : 'Read-Write', true],
        ['Schedules', sess.schedules ? 'Enabled' : 'Disabled', true],
        ['Server Timezone', sess.timezone, true]
      ])));
}

// Settings → MQTT: the broker to publish to, and a live line saying whether it is connected.
async function mqttSection(sess) {
  let info;
  try {
    info = await api('GET', '/api/mqtt');
  } catch (e) {
    if (e.message === 'Sign in required') throw e;
    return section('MQTT', h('p', { class: 'err' }, e.message));
  }
  const s = info.settings;
  const lockedWhy = sess.readonly ? 'These cannot be changed in read-only mode.' : info.reason;
  const off = !!lockedWhy;

  const on = h('input', { type: 'checkbox', checked: s.enabled, disabled: off });
  const host = h('input', { type: 'text', value: s.host, size: 28, placeholder: '192.168.1.10', disabled: off });
  const port = h('input', { type: 'number', min: 1, max: 65535, value: s.port, disabled: off });
  const user = h('input', { type: 'text', value: s.username, size: 20, autocomplete: 'off', disabled: off });
  const pass = h('input', { type: 'password', size: 20, autocomplete: 'new-password', disabled: off,
    placeholder: s.password_set ? 'Saved' : '' });
  const tls = h('input', { type: 'checkbox', checked: s.tls, disabled: off });
  const prefix = h('input', { type: 'text', value: s.prefix, size: 20, disabled: off });
  const name = h('input', { type: 'text', value: s.device_name, size: 28, disabled: off });
  const every = h('input', { type: 'number', min: 10, max: 3600, value: s.interval, disabled: off });

  const status = h('span');
  function drawStatus(st) {
    const kind = { connected: 'ok', error: 'err', connecting: 'busy' }[st.state] || '';
    status.className = 'state ' + kind;
    status.textContent = {
      off: 'Off',
      connecting: `Connecting to ${st.broker}`,
      connected: `Connected`,
      error: st.error,
    }[st.state];
  }
  drawStatus(info.status);
  async function look() {
    if (!status.isConnected) return;
    drawStatus((await api('GET', '/api/mqtt')).status);
  }

  // A blank password keeps the saved one, unless there is no username any more.
  const form = () => ({
    enabled: on.checked, host: host.value.trim(), port: Number(port.value),
    username: user.value.trim(), password: pass.value || (user.value.trim() ? null : ''),
    tls: tls.checked, prefix: prefix.value.trim(), device_name: name.value.trim(),
    interval: Number(every.value),
  });

  const save = h('button', { class: 'primary', disabled: off, onclick: async () => {
    save.disabled = true;
    try {
      const saved = await api('PUT', '/api/mqtt', form());
      pass.value = '';
      pass.placeholder = saved.settings.password_set ? 'Saved' : '';
      drawStatus(saved.status);
      flash('Saved');
      setTimeout(() => look().catch(() => {}), 1500);
    } catch (e) {
      flash(e.message, true);
    }
    save.disabled = off;
  } }, 'Save');

  const test = h('button', { onclick: async () => {
    test.disabled = true;
    try {
      await api('POST', '/api/mqtt/test', form());
      flash('Connected to the broker');
    } catch (e) {
      flash(e.message, true);
    }
    test.disabled = false;
  } }, 'Test');

  poll(look, 3000);
  return section('MQTT',
    h('p', { class: 'muted' }, 'Exposes btrfs info as Home Assistant entities.'),
    kv([
      ['Status', status],
      ['Enabled', h('label', { class: 'check' }, on), true],
      ['TLS', h('label', { class: 'check' }, tls), true],
      ['Broker', host],
      ['Port', port, true],
      ['Username', user],
      ['Password', pass],
      ['Discovery Prefix', prefix],
      ['Device Name', name],
      ['Update Frequency', h('span', null, every, ' seconds'), true],
    ]),
    lockedWhy ? h('p', { class: 'muted' }, lockedWhy) : null,
    h('div', { class: 'row' }, save, test));
}

/* ---------- shell ---------- */

const VIEWS = {
  overview: viewOverview, subvolumes: viewSubvolumes, snapper: viewSnapper,
  schedules: viewSchedules, maintenance: viewMaintenance, settings: viewSettings,
};

async function render() {
  stopPolling();
  const root = $('#view');
  const needsFs = !['snapper', 'settings'].includes(state.tab);
  $('#fs').hidden = !state.filesystems.length;   // always shown, so the header does not jump between tabs
  document.querySelectorAll('#tabs a').forEach((a) => a.classList.toggle('active', a.dataset.tab === state.tab));
  const holder = h('div');
  if (needsFs && !state.fsId) { root.replaceChildren(noFilesystems()); return; }
  try {
    await VIEWS[state.tab](holder);
    root.replaceChildren(...holder.childNodes);
  } catch (e) {
    if (e.message !== 'Sign in required') root.replaceChildren(panel(h('p', { class: 'err' }, e.message)));
  }
}

// The tab row scrolls sideways on a narrow screen: fade the edge that is cut off, and keep
// the tab you are on in view.
function tabEdges() {
  const row = $('#tabs');
  const nav = row.parentElement;
  nav.classList.toggle('more-left', row.scrollLeft > 1);
  nav.classList.toggle('more-right', row.scrollLeft + row.clientWidth < row.scrollWidth - 1);
}

const calm = matchMedia('(prefers-reduced-motion: reduce)');

function showActiveTab() {
  const row = $('#tabs');
  const here = row.querySelector('a.active');
  if (here) {
    const left = here.offsetLeft - (row.clientWidth - here.offsetWidth) / 2;
    row.scrollTo({ left, behavior: state.routed && !calm.matches && state.settings.motion === 'on' ? 'smooth' : 'auto' });
  }
  state.routed = true;
  tabEdges();
}

function route() {
  const shown = visibleTabs().map(([id]) => id);
  const t = location.hash.slice(1);
  state.tab = shown.includes(t) ? t : shown.includes(state.settings.tab) ? state.settings.tab : 'overview';
  const done = render();
  showActiveTab();
  return done;
}

// The page stays invisible until its first view is ready (or 0.7 s have passed), then fades
// in, so it does not build up piece by piece in front of you.
function reveal() {
  const app = $('#app');
  if (!app.classList.contains('booting')) return;
  app.classList.remove('booting');
  app.classList.add('revealed');
}

function showLogin() {
  stopPolling();
  $('#app').hidden = true;
  $('#login').hidden = false;
  $('#password').focus();
}

async function startApp() {
  adoptSavedSettings();
  $('#login').hidden = true;
  $('#app').hidden = false;
  $('#ro-badge').hidden = !state.session.readonly;
  $('#logout').hidden = !state.session.authRequired;
  const parts = ['btrfs-ui ' + state.session.version];
  if (state.session.btrfsProgs) parts.push('btrfs-progs ' + state.session.btrfsProgs);
  $('#footer').textContent = parts.join(' · ');

  $('#tabs').replaceChildren(...visibleTabs().map(([id, label]) =>
    h('a', { href: '#' + id, 'data-tab': id }, label)));
  $('#tabs').addEventListener('scroll', tabEdges, { passive: true });
  window.addEventListener('resize', tabEdges);

  state.filesystems = await api('GET', '/api/filesystems');
  const fsSel = $('#fs');
  fsSel.replaceChildren(...state.filesystems.map((f) =>
    h('option', { value: f.id }, `${f.label || f.uuid.slice(0, 8)}  (${f.primary})`)));
  let saved = null;
  try { saved = localStorage.getItem('fsId'); } catch (e) { /* storage unavailable */ }
  const pick = state.filesystems.find((f) => f.id === saved) || state.filesystems[0];
  state.fsId = pick ? pick.id : null;
  if (pick) fsSel.value = pick.id;
  const safety = setTimeout(reveal, 700);
  await route();
  clearTimeout(safety);
  reveal();
}

async function boot() {
  state.session = await api('GET', '/api/session');
  if (state.session.authenticated) await startApp(); else showLogin();
}

$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const err = $('#login-error');
  err.hidden = true;
  try {
    await api('POST', '/api/login', { password: $('#password').value, remember: $('#remember').checked });
    $('#password').value = '';
    await boot();
  } catch (ex) {
    err.textContent = ex.message;
    err.hidden = false;
  }
});

$('#logout').addEventListener('click', async () => {
  await api('POST', '/api/logout', {});
  location.hash = '';
  await boot();
});

$('#fs').addEventListener('change', (e) => {
  state.fsId = e.target.value;
  try { localStorage.setItem('fsId', state.fsId); } catch (err) { /* ignore */ }
  render();
});
window.addEventListener('hashchange', route);

boot().catch((e) => { document.body.textContent = 'Failed to load: ' + e.message; });
