// Front Burner app: screen, storage and sync. The rules live in core.js.
import * as fb from './core.js';

const DEFAULT_REPO = 'creekdawg12/front-burner-data';
const DEFAULT_PATH = 'tasks.json';
const API = 'https://api.github.com';
// GitHub fills in the token form from this link: name, one year, and Contents: Read and write.
const TOKEN_LINK =
  'https://github.com/settings/personal-access-tokens/new?name=Front+Burner&description=Front+Burner+app%3A+read+and+write+the+task+list&expires_in=365&contents=write';
const KEY = { state: 'fb.state', cfg: 'fb.cfg', meta: 'fb.meta', ui: 'fb.ui', notices: 'fb.notices' };
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const ZONES = [
  ['America/New_York', 'Eastern'],
  ['America/Chicago', 'Central'],
  ['America/Denver', 'Mountain'],
  ['America/Phoenix', 'Arizona'],
  ['America/Los_Angeles', 'Pacific'],
  ['America/Anchorage', 'Alaska'],
  ['Pacific/Honolulu', 'Hawaii'],
];

// ---------- storage ----------

function load(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}
function save(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage is full or blocked. Keep running from memory.
  }
}

let state = fb.normalize(load(KEY.state, null));
const cfg = { repo: DEFAULT_REPO, path: DEFAULT_PATH, branch: 'main', token: '', ...load(KEY.cfg, {}) };
const meta = { dirty: false, lastSyncAt: null, problem: '', problemKind: '', ...load(KEY.meta, {}) };
const ui = { coming: false, queue: false, done: false, ...load(KEY.ui, {}) };
let notices = load(KEY.notices, {});
let syncing = false;
let syncAgain = false;
let syncTimer = 0;
let firstPaint = true;
const seenLit = new Set();

function persist() {
  save(KEY.state, state);
  meta.dirty = true;
  save(KEY.meta, meta);
}
function changed() {
  persist();
  render();
  queueSync();
}
const find = (id) => state.tasks.find((t) => t.id === id);

// ---------- small DOM helpers ----------

const SVG_NS = 'http://www.w3.org/2000/svg';
const SVG_TAGS = new Set(['svg', 'path', 'circle']);
function el(tag, props, ...kids) {
  const svg = SVG_TAGS.has(tag);
  const node = svg ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) node.addEventListener(k.slice(2), v);
    else if (k === 'value' && !svg) node.value = v;
    else node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false || kid === '') continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}
const icon = (d, size = 22, width = 2.4) =>
  el(
    'svg',
    { viewBox: '0 0 24 24', width: size, height: size, 'aria-hidden': 'true' },
    el('path', { d, fill: 'none', stroke: 'currentColor', 'stroke-width': width, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }),
  );
const iconCheck = () => icon('M5 12.5l4.5 4.5L19 7.5');
const chevron = () => icon('M9 6l6 6-6 6', 18, 2.2);

function burnerSvg(heat, ignite) {
  return el(
    'svg',
    { class: `burner ${heat}${ignite ? ' ignite' : ''}`, viewBox: '0 0 48 48', width: 46, height: 46, 'aria-hidden': 'true' },
    el('circle', { class: 'grate', cx: 24, cy: 24, r: 21 }),
    el('circle', { class: 'jets', cx: 24, cy: 24, r: 13.5 }),
    el('circle', { class: 'cap', cx: 24, cy: 24, r: 6.5 }),
  );
}

function shortDay(dueIso, now) {
  const d = new Date(dueIso);
  const base = `${MONTHS[d.getMonth()]} ${d.getDate()}`;
  return d.getFullYear() === now.getFullYear() ? base : `${base}, ${d.getFullYear()}`;
}
function noticeCount(t) {
  const n = notices && notices[t.id];
  return n && n.due === t.due ? Number(n.count) || 0 : 0;
}
function dueLine(t, now) {
  return `${fb.fmtDue(t.due, now)} (${fb.fmtRel(t.due, now)})`;
}

// ---------- toasts ----------

const toasts = document.getElementById('toasts');
function toast(message, action = null, ms = 6000) {
  const node = el('div', { class: 'toast' }, el('span', {}, message));
  const gone = () => {
    node.remove();
    if (!toasts.childElementCount && toasts.hidePopover && toasts.matches(':popover-open')) toasts.hidePopover();
  };
  if (action) {
    node.append(
      el(
        'button',
        {
          type: 'button',
          onclick: () => {
            gone();
            action.run();
          },
        },
        action.label,
      ),
    );
  }
  toasts.replaceChildren(node);
  // The popover layer keeps a toast above any open sheet.
  if (toasts.showPopover) {
    try {
      if (!toasts.hasAttribute('popover')) toasts.setAttribute('popover', 'manual');
      if (toasts.matches(':popover-open')) toasts.hidePopover();
      toasts.showPopover();
    } catch {
      // Older browsers: the plain fixed position still works when no sheet is open.
    }
  }
  if (ms) setTimeout(gone, ms);
}
function undoable(message, snaps, createdIds = []) {
  toast(message, {
    label: 'Undo',
    run: () => {
      fb.restore(state, snaps, createdIds, new Date());
      changed();
    },
  });
}

const ERR = {
  title: 'Give it a name first.',
  due: 'A Must needs a date and a time.',
  past: 'That time has already passed. Pick one that is still ahead.',
  who: 'Say who has it.',
  date: 'Pick a later day to check back.',
  blocker: 'Say what is in the way first.',
  missing: 'That item is no longer open.',
};

// ---------- sheets ----------

function openSheet(build, { top = false, label = '' } = {}) {
  const body = el('div', { class: 'sheet-body', tabindex: '-1' });
  const dlg = el('dialog', { class: `sheet${top ? ' top' : ''}`, 'aria-label': label }, body);
  const close = () => {
    if (dlg.open) dlg.close();
  };
  const fill = () => body.replaceChildren(el('div', { class: 'grab' }), ...[build(close, fill)].flat(Infinity).filter(Boolean));
  dlg.addEventListener('close', () => dlg.remove());
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) close();
  });
  fill();
  document.body.append(dlg);
  dlg.showModal();
  if (!top) body.focus({ preventScroll: true });
  return { dlg, close, fill };
}
const field = (label, control, hint) => el('label', { class: 'field' }, label, control, hint ? el('span', { class: 'hint' }, hint) : null);
const btn = (label, onclick, { small = '', kind = '' } = {}) =>
  el('button', { class: `btn ${kind}`.trim(), type: 'button', onclick }, label, small ? el('small', {}, small) : null);
const link = (label, onclick, kind = '') => el('button', { class: `link ${kind}`.trim(), type: 'button', onclick }, label);
const pick = (label, onclick) => el('button', { class: 'pick', type: 'button', onclick }, label);

function segmented(name, options, value, onChange) {
  return el(
    'div',
    { class: 'seg', role: 'radiogroup' },
    options.map(([val, label]) => {
      const input = el('input', { type: 'radio', name, value: val });
      input.checked = val === value;
      input.addEventListener('change', () => onChange(val));
      return el('label', {}, input, el('span', {}, label));
    }),
  );
}

// Shortcut times under a due field. With `onPick`, tapping one also finishes the sheet.
function timePicks(input, now, due = null, onPick = null) {
  const at = (d, h, m = 0) => new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, m);
  const short = (d) => fb.fmtTime(d).replace(':00', '');
  const tomorrow = fb.addDays(now, 1);
  const options = [];
  const close = at(now, state.settings.defaultDueHour);
  if (close.getTime() - now.getTime() > 30 * 60000) options.push([`Today ${short(close)}`, close]);
  options.push(['Tomorrow 9 am', at(tomorrow, 9)]);
  if (due) {
    const d = new Date(due);
    const same = at(tomorrow, d.getHours(), d.getMinutes());
    if (d.getHours() !== 9 || d.getMinutes() !== 0) options.push([`Tomorrow ${short(same)}`, same]);
  }
  // The next Friday and the next Monday that are at least two days out.
  for (let i = 2; i <= 8 && options.length < 5; i++) {
    const d = fb.addDays(now, i);
    if (d.getDay() === 5) options.push(['Friday 5 pm', at(d, 17)]);
    if (d.getDay() === 1) options.push(['Monday 9 am', at(d, 9)]);
  }
  return el(
    'div',
    { class: 'picks' },
    options.map(([label, d]) =>
      pick(label, () => {
        input.value = fb.toLocalInput(d);
        input.dispatchEvent(new Event('input'));
        if (onPick) onPick();
      }),
    ),
  );
}
function dayPicks(input, now) {
  const options = [
    ['Tomorrow', 1],
    ['In 3 days', 3],
    ['In a week', 7],
    ['In 2 weeks', 14],
  ];
  return el(
    'div',
    { class: 'picks' },
    options.map(([label, n]) => pick(label, () => (input.value = fb.ymd(fb.addDays(now, n))))),
  );
}

// ---------- actions ----------

function doDone(id) {
  const snaps = fb.snapshot(state, [id]);
  const r = fb.completeTask(state, id, new Date());
  if (!r.ok) return;
  changed();
  undoable(r.next ? `Done. Next one is due ${fb.fmtDue(r.next.due, new Date())}.` : `Done: ${r.task.title}`, snaps, r.next ? [r.next.id] : []);
}
function doDrop(id) {
  const t = find(id);
  if (!t) return;
  const from = t.level;
  const snaps = fb.snapshot(state, [id]);
  const r = fb.dropLevel(state, id, new Date());
  if (!r.ok) return;
  changed();
  undoable(from === 'must' ? 'Dropped to This week' : from === 'week' ? 'Back in the queue, on top' : `Removed: ${t.title}`, snaps);
}
function doKill(id) {
  const t = find(id);
  const snaps = fb.snapshot(state, [id]);
  const r = fb.killTask(state, id, new Date());
  if (!r.ok) return;
  changed();
  undoable(`Removed: ${t.title}`, snaps);
}
function doPlace(id, level, message) {
  const snaps = fb.snapshot(state, [id]);
  const r = fb.placeTask(state, id, level, {}, new Date());
  if (!r.ok) return;
  changed();
  undoable(message, snaps);
}
function doKeep(id) {
  const snaps = fb.snapshot(state, [id]);
  if (!fb.keepTask(state, id, new Date()).ok) return;
  changed();
  undoable(`Kept for another ${state.settings.staleDays} days`, snaps);
}
function doRerank(id, where) {
  if (fb.rerank(state, id, where, new Date()).ok) changed();
}
async function sendToReminders(t) {
  const text = `${t.title} (due ${fb.fmtDue(t.due, new Date())})`;
  if (navigator.share) {
    try {
      await navigator.share({ text });
    } catch {
      // Share sheet closed without picking anything.
    }
  } else if (navigator.clipboard) {
    await navigator.clipboard.writeText(text);
    toast('Copied. Paste it into Reminders and turn on Urgent.');
  }
}

// ---------- task sheets ----------

function openTask(id) {
  const t = find(id);
  if (!t || t.status !== 'open') return;
  const now = new Date();
  const s = state.settings;
  openSheet(
    (close) => {
      const then = (fn) => () => {
        close();
        fn();
      };
      const out = [el('h2', { class: 'sh-title' }, t.title)];
      const facts = [];
      if (t.project) facts.push(`Project ${t.project}`);

      if (t.level === 'must') {
        const over = fb.heat(t, now, s) === 'over';
        out.push(el('p', { class: `sh-meta${over ? ' hot' : ''}` }, dueLine(t, now)));
        if (t.repeat) facts.push(fb.repeatLabel(t.repeat));
        if (t.moves) facts.push(`Moved ${fb.times(t.moves)}`);
        const pings = noticeCount(t);
        if (pings) facts.push(`Pinged ${fb.times(pings)}`);
        if (facts.length) out.push(el('p', { class: 'sh-meta' }, facts.join(', ')));
        if (t.blocker) out.push(el('p', { class: 'note' }, `In the way: ${t.blocker}`));
        if (t.notes) out.push(el('p', { class: 'note' }, t.notes));
        out.push(
          el('div', { class: 'sh-gap' }),
          el(
            'div',
            { class: 'grid2' },
            btn('Done', then(() => doDone(id)), { kind: 'primary', small: t.repeat ? 'Sets up the next one' : 'Finished' }),
            btn('Move', then(() => openMove(id)), { small: 'To a specific time' }),
            btn('Hand off', then(() => openHandOff(id)), { small: 'Someone else has it' }),
            btn('Drop a level', then(() => doDrop(id)), { small: 'To This week' }),
          ),
          el(
            'div',
            { class: 'links' },
            link('Edit', then(() => openEdit(id))),
            link('Send to Reminders', then(() => sendToReminders(t))),
            link('Remove', then(() => doKill(id)), 'danger'),
          ),
          el('p', { class: 'sh-meta' }, 'Hard clock time? Send it to Reminders, set the time there and turn on Urgent. That alarm sounds even on silent.'),
        );
      } else if (t.level === 'week') {
        const rolls = fb.rollCount(t, now);
        if (facts.length) out.push(el('p', { class: 'sh-meta' }, facts.join(', ')));
        if (t.notes) out.push(el('p', { class: 'note' }, t.notes));
        if (rolls >= s.rollLimit) {
          out.push(el('p', { class: 'nudge-note' }, `Rolled over ${fb.times(rolls)}. Make it a Must, shrink it to a first step, hand it off, or send it back.`));
        }
        out.push(
          el('div', { class: 'sh-gap' }),
          el(
            'div',
            { class: 'grid2' },
            btn('Done', then(() => doDone(id)), { kind: 'primary', small: 'Finished' }),
            btn('Make it a Must', then(() => openMakeMust(id)), { small: 'Needs a date and time' }),
            btn('Hand off', then(() => openHandOff(id)), { small: 'Someone else has it' }),
            btn('Back to the queue', then(() => doDrop(id)), { small: 'Lands on top' }),
            rolls >= 1 ? btn('Shrink it', then(() => openShrink(id)), { small: 'Rewrite it as a first step' }) : null,
          ),
          el('div', { class: 'links' }, link('Edit', then(() => openEdit(id))), link('Remove', then(() => doKill(id)), 'danger')),
        );
      } else if (t.level === 'waiting') {
        const late = t.checkBack && t.checkBack <= fb.ymd(now);
        out.push(el('p', { class: `sh-meta${late ? ' hot' : ''}` }, `${t.who || 'Someone'} has it.${t.checkBack ? ` Check back ${fb.fmtYmd(t.checkBack, now).toLowerCase()}.` : ''}`));
        if (t.nudges) facts.push(`Nudged ${fb.times(t.nudges)}`);
        if (facts.length) out.push(el('p', { class: 'sh-meta' }, facts.join(', ')));
        if (t.notes) out.push(el('p', { class: 'note' }, t.notes));
        out.push(
          el('div', { class: 'sh-gap' }),
          el(
            'div',
            { class: 'grid2' },
            btn('Got it back', then(() => openTakeBack(id)), { kind: 'primary', small: 'Done, or back on my list' }),
            btn('Nudged', then(() => openNudge(id)), { small: 'Check again later' }),
          ),
          el('div', { class: 'links' }, link('Edit', then(() => openEdit(id))), link('Remove', then(() => doKill(id)), 'danger')),
        );
      } else {
        const age = fb.ageDays(t, now);
        const stale = age >= s.staleDays;
        facts.push(age < 1 ? 'Added today' : `In the queue ${age} ${age === 1 ? 'day' : 'days'}`);
        out.push(el('p', { class: 'sh-meta' }, facts.join(', ')));
        if (t.notes) out.push(el('p', { class: 'note' }, t.notes));
        out.push(
          el('div', { class: 'sh-gap' }),
          el(
            'div',
            { class: 'grid2' },
            btn('This week', then(() => doPlace(id, 'week', 'Moved to This week')), { kind: 'primary', small: 'Commit to it' }),
            btn('Make it a Must', then(() => openMakeMust(id)), { small: 'Needs a date and time' }),
            btn('Done', then(() => doDone(id)), { small: 'Finished' }),
            stale
              ? btn('Keep', then(() => doKeep(id)), { small: `Another ${s.staleDays} days` })
              : btn('Hand off', then(() => openHandOff(id)), { small: 'Someone else has it' }),
          ),
          el('div', { class: 'sh-gap' }),
          el(
            'div',
            { class: 'picks' },
            pick('To the top', then(() => doRerank(id, 'top'))),
            pick('Up one', then(() => doRerank(id, 'up'))),
            pick('Down one', then(() => doRerank(id, 'down'))),
          ),
          el('div', { class: 'links' }, link('Edit', then(() => openEdit(id))), link('Kill it', then(() => doKill(id)), 'danger')),
        );
      }
      return out;
    },
    { label: t.title },
  );
}

function openMove(id) {
  const t = find(id);
  if (!t) return;
  const now = new Date();
  const needsWhy = t.moves >= fb.MOVE_LIMIT;
  openSheet(
    (close) => {
      const input = el('input', { type: 'datetime-local', min: fb.toLocalInput(now) });
      const why = needsWhy ? el('textarea', { rows: 2, placeholder: 'What is in the way' }) : null;
      const msg = el('p', { class: 'msg', role: 'alert' });
      const go = () => {
        const due = fb.fromLocalInput(input.value);
        if (!due) {
          msg.className = 'msg err';
          msg.textContent = 'Pick the new date and time.';
          return;
        }
        const snaps = fb.snapshot(state, [id]);
        const r = fb.moveMust(state, id, due, { blocker: why ? why.value : '' }, new Date());
        if (!r.ok) {
          if (r.error === 'cap') {
            close();
            openCapacity(() => openMove(id));
            return;
          }
          msg.className = 'msg err';
          msg.textContent = ERR[r.error] || 'That did not work.';
          return;
        }
        close();
        changed();
        undoable(`Moved to ${fb.fmtDue(r.task.due, new Date())}`, snaps);
      };
      const then = (fn) => () => {
        close();
        fn();
      };
      return [
        el('h2', { class: 'sh-title' }, 'Move it to when?'),
        el('p', { class: 'sh-meta' }, t.title),
        needsWhy ? el('p', { class: 'nudge-note' }, `Moved ${fb.times(t.moves)} already. Say what is in the way, or pick a different ending below.`) : null,
        el('div', { class: 'sh-gap' }),
        field('New date and time', input),
        // A shortcut time moves it right away, unless this move has to say what is in the way first.
        timePicks(input, now, t.due, why ? () => why.focus() : go),
        why ? field('What is in the way', why) : null,
        msg,
        el('div', { class: 'bar' }, btn('Move it', go, { kind: 'primary center' }), btn('Cancel', close, { kind: 'center narrow' })),
        needsWhy
          ? el(
              'div',
              { class: 'links' },
              link('Hand it off', then(() => openHandOff(id))),
              link('Shrink it', then(() => openShrink(id))),
              link('Drop a level', then(() => doDrop(id))),
            )
          : null,
      ];
    },
    { label: 'Move' },
  );
}

function openMakeMust(id) {
  const t = find(id);
  if (!t) return;
  const now = new Date();
  openSheet(
    (close) => {
      const input = el('input', { type: 'datetime-local', min: fb.toLocalInput(now) });
      const msg = el('p', { class: 'msg', role: 'alert' });
      const go = () => {
        const snaps = fb.snapshot(state, [id]);
        const r = fb.placeTask(state, id, 'must', { due: fb.fromLocalInput(input.value) }, new Date());
        if (!r.ok) {
          if (r.error === 'cap') {
            close();
            openCapacity(() => openMakeMust(id));
            return;
          }
          msg.className = 'msg err';
          msg.textContent = ERR[r.error] || 'That did not work.';
          return;
        }
        close();
        changed();
        undoable(`Must, due ${fb.fmtDue(r.task.due, new Date())}`, snaps);
      };
      return [
        el('h2', { class: 'sh-title' }, 'When is it due?'),
        el('p', { class: 'sh-meta' }, t.title),
        el('div', { class: 'sh-gap' }),
        field('Date and time', input),
        timePicks(input, now, null, go),
        msg,
        el('div', { class: 'bar' }, btn('Make it a Must', go, { kind: 'primary center' }), btn('Cancel', close, { kind: 'center narrow' })),
      ];
    },
    { label: 'Make it a Must' },
  );
}

function knownPeople() {
  return [...new Set(state.tasks.map((t) => t.who).filter(Boolean))].slice(-12);
}

function openHandOff(id) {
  const t = find(id);
  if (!t) return;
  const now = new Date();
  openSheet(
    (close) => {
      const who = el('input', { type: 'text', autocapitalize: 'words', autocomplete: 'off', placeholder: 'Name or agency' });
      const check = el('input', { type: 'date', min: fb.ymd(fb.addDays(now, 1)), value: fb.ymd(fb.addDays(now, 3)) });
      const msg = el('p', { class: 'msg', role: 'alert' });
      const people = knownPeople();
      const go = () => {
        const snaps = fb.snapshot(state, [id]);
        const r = fb.handOff(state, id, who.value, check.value || null, new Date());
        if (!r.ok) {
          msg.className = 'msg err';
          msg.textContent = ERR[r.error] || 'That did not work.';
          return;
        }
        close();
        changed();
        undoable(`Waiting on ${r.task.who}. Check back ${fb.fmtYmd(r.task.checkBack, new Date()).toLowerCase()}.`, snaps);
      };
      return [
        el('h2', { class: 'sh-title' }, 'Who has it now?'),
        el('p', { class: 'sh-meta' }, t.title),
        el('div', { class: 'sh-gap' }),
        field('Who', who),
        people.length ? el('div', { class: 'picks' }, people.map((p) => pick(p, () => (who.value = p)))) : null,
        field('Check back on', check),
        dayPicks(check, now),
        msg,
        el('div', { class: 'bar' }, btn('Hand it off', go, { kind: 'primary center' }), btn('Cancel', close, { kind: 'center narrow' })),
      ];
    },
    { label: 'Hand off' },
  );
}

function openNudge(id) {
  const t = find(id);
  if (!t) return;
  const now = new Date();
  openSheet(
    (close) => {
      const check = el('input', { type: 'date', min: fb.ymd(fb.addDays(now, 1)), value: fb.ymd(fb.addDays(now, 3)) });
      const msg = el('p', { class: 'msg', role: 'alert' });
      const go = () => {
        const snaps = fb.snapshot(state, [id]);
        const r = fb.nudge(state, id, check.value, new Date());
        if (!r.ok) {
          msg.className = 'msg err';
          msg.textContent = ERR[r.error] || 'That did not work.';
          return;
        }
        close();
        changed();
        undoable(`Check back ${fb.fmtYmd(r.task.checkBack, new Date()).toLowerCase()}`, snaps);
      };
      return [
        el('h2', { class: 'sh-title' }, 'Check again when?'),
        el('p', { class: 'sh-meta' }, `${t.who}: ${t.title}`),
        el('div', { class: 'sh-gap' }),
        field('Check back on', check),
        dayPicks(check, now),
        msg,
        el('div', { class: 'bar' }, btn('Save', go, { kind: 'primary center' }), btn('Cancel', close, { kind: 'center narrow' })),
      ];
    },
    { label: 'Nudged' },
  );
}

function openTakeBack(id) {
  const t = find(id);
  if (!t) return;
  openSheet(
    (close) => {
      const then = (fn) => () => {
        close();
        fn();
      };
      return [
        el('h2', { class: 'sh-title' }, 'Got it back. Now what?'),
        el('p', { class: 'sh-meta' }, t.title),
        el('div', { class: 'sh-gap' }),
        el(
          'div',
          { class: 'grid2' },
          btn('Done', then(() => doDone(id)), { kind: 'primary', small: 'Nothing left to do' }),
          btn('This week', then(() => doPlace(id, 'week', 'Back on This week')), { small: 'I will finish it' }),
          btn('Make it a Must', then(() => openMakeMust(id)), { small: 'Needs a date and time' }),
          btn('Queue', then(() => doPlace(id, 'queue', 'Back in the queue, on top')), { small: 'No rush' }),
        ),
      ];
    },
    { label: 'Got it back' },
  );
}

function openShrink(id) {
  const t = find(id);
  if (!t) return;
  openSheet(
    (close) => {
      const input = el('input', { class: 'bigin', type: 'text', value: t.title, autocomplete: 'off', 'aria-label': 'Smaller first step' });
      const msg = el('p', { class: 'msg', role: 'alert' });
      const go = () => {
        const snaps = fb.snapshot(state, [id]);
        const r = fb.shrinkTask(state, id, input.value, new Date());
        if (!r.ok) {
          msg.className = 'msg err';
          msg.textContent = ERR[r.error] || 'That did not work.';
          return;
        }
        close();
        changed();
        undoable('Shrunk to a first step', snaps);
      };
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') go();
      });
      return [
        el('h2', { class: 'sh-title' }, 'What is the smallest first step?'),
        el('p', { class: 'sh-meta' }, 'Rewrite it as something you could finish in one sitting.'),
        el('div', { class: 'sh-gap' }),
        input,
        msg,
        el('div', { class: 'bar' }, btn('Save', go, { kind: 'primary center' }), btn('Cancel', close, { kind: 'center narrow' })),
      ];
    },
    { label: 'Shrink it' },
  );
}

function openEdit(id) {
  const t = find(id);
  if (!t) return;
  openSheet(
    (close) => {
      const tz = state.settings.tz;
      const title = el('input', { type: 'text', value: t.title, autocomplete: 'off' });
      const project = el('input', { type: 'text', value: t.project, autocomplete: 'off', autocapitalize: 'characters', placeholder: 'Project number' });
      const notes = el('textarea', { rows: 3 });
      notes.value = t.notes;
      // A repeat none of the choices describes (set some other way) stays on offer as it is.
      const odd = Boolean(t.repeat) && !fb.repeatKey(t.repeat);
      const repeat = el(
        'select',
        {},
        fb.REPEAT_CHOICES.map((c) => el('option', { value: c.key }, c.label)),
        odd ? el('option', { value: 'as-is' }, fb.repeatLabel(t.repeat) || 'As it is now') : null,
      );
      repeat.value = odd ? 'as-is' : fb.repeatKey(t.repeat);
      const who = el('input', { type: 'text', value: t.who, autocomplete: 'off', autocapitalize: 'words' });
      const msg = el('p', { class: 'msg', role: 'alert' });
      const say = (words) => {
        msg.className = 'msg err';
        msg.textContent = words;
      };

      // A Must's time can be fixed here too. It goes through the same rules as Move.
      const isMust = t.level === 'must' && Boolean(t.due);
      const dueWas = isMust ? fb.toLocalInput(new Date(t.due)) : '';
      const due = el('input', { type: 'datetime-local', value: dueWas });
      const dueHint = el('span', { class: 'hint' });
      const why = el('textarea', { rows: 2, placeholder: 'What is in the way' });
      const whyBox = el('div', { hidden: true }, field('What is in the way', why));
      const newDue = () => (isMust && due.value !== dueWas ? fb.fromLocalInput(due.value) : null);
      const dueNow = () => newDue() || new Date(t.due);

      // A monthly or yearly repeat follows a day of the month. It keeps that day through edits,
      // unless the item was only just added or the link under Repeats is used.
      let followDue = false;
      const repeatHint = el('p', { class: 'under' });
      const rule = () => {
        const fixing = Boolean(newDue()) && fb.fixesRepeat(state, t, new Date());
        const kept = t.repeat && t.repeat.day && !followDue && !fixing ? t.repeat.day : null;
        if (repeat.value !== 'as-is') return fb.repeatRule(repeat.value, dueNow(), tz, kept);
        return t.repeat.day ? { ...t.repeat, day: kept || fb.zoneDay(dueNow(), tz) } : { ...t.repeat };
      };
      const refresh = () => {
        if (!isMust) return;
        const now = new Date();
        const when = newDue();
        const c = fb.moveCost(t, when || t.due, now);
        whyBox.hidden = !(when && c.needsReason);
        if (!when) dueHint.textContent = c.fresh ? 'Just added, so fixing the time is free.' : 'A later time counts as a move. An earlier one does not.';
        else if (!c.counts) dueHint.textContent = 'This change does not count as a move.';
        else dueHint.textContent = c.needsReason ? `This will be move ${t.moves + 1}. Say what is in the way.` : `This will be move ${t.moves + 1}.`;

        const r = rule();
        if (!r) {
          repeatHint.replaceChildren('When you mark it done, the next one is set up for you.');
          return;
        }
        const next = fb.nextAfter(fb.iso(dueNow()), r, tz, now);
        const day = fb.zoneDay(dueNow(), tz);
        const swap =
          r.day && r.day !== day
            ? el(
                'button',
                {
                  type: 'button',
                  onclick: () => {
                    followDue = true;
                    refresh();
                  },
                },
                `Repeat on the ${fb.ordinal(day)} instead`,
              )
            : null;
        repeatHint.replaceChildren(`After this one: ${fb.fmtDue(next, now)}.`, ...(swap ? [' ', swap] : []));
      };
      due.addEventListener('input', refresh);
      repeat.addEventListener('change', refresh);
      refresh();

      const go = () => {
        const patch = { title: title.value, project: project.value, notes: notes.value };
        if (t.level === 'waiting') patch.who = who.value;
        const nextRule = isMust ? rule() : null;
        const snaps = fb.snapshot(state, [id]);
        let moved = null;
        if (isMust && due.value !== dueWas) {
          // Check the name first, so a refused save leaves the item exactly as it was.
          if (!title.value.trim()) return say(ERR.title);
          const when = newDue();
          if (!when) return say(ERR.due);
          moved = fb.moveMust(state, id, when, { blocker: why.value }, new Date());
          if (!moved.ok) {
            if (moved.error === 'blocker') {
              whyBox.hidden = false;
              why.focus();
            }
            return say(moved.error === 'cap' ? `All ${state.settings.mustCap} burners are in use then. Take one off first, or pick another time.` : ERR[moved.error] || 'That did not work.');
          }
        }
        // The repeat is only written when it really changed, so fixing a typo never moves its day.
        if (isMust && !fb.sameRepeat(nextRule, t.repeat)) patch.repeat = nextRule;
        const r = fb.editTask(state, id, patch, new Date());
        if (!r.ok) {
          fb.restore(state, snaps, [], new Date());
          return say(ERR[r.error] || 'That did not work.');
        }
        close();
        changed();
        if (moved) {
          const when = fb.fmtDue(r.task.due, new Date());
          undoable(moved.counted ? `Moved to ${when}` : `Time set to ${when}`, snaps); // Undo takes back the whole save
        }
      };
      return [
        el('h2', { class: 'sh-title' }, 'Edit'),
        el('div', { class: 'sh-gap' }),
        field('Name', title),
        isMust ? el('label', { class: 'field' }, 'Due', due, dueHint) : null,
        isMust ? whyBox : null,
        t.level === 'waiting' ? field('Who has it', who) : null,
        field('Project', project),
        isMust ? field('Repeats', repeat) : null,
        isMust ? repeatHint : null,
        field('Notes', notes),
        msg,
        el('div', { class: 'bar' }, btn('Save', go, { kind: 'primary center' }), btn('Cancel', close, { kind: 'center narrow' })),
      ];
    },
    { label: 'Edit' },
  );
}

function openCapacity(retry) {
  openSheet(
    (close) => {
      const now = new Date();
      const s = state.settings;
      const list = fb.burners(state, now);
      return [
        el('h2', { class: 'sh-title' }, `All ${s.mustCap} burners are in use`),
        el('p', { class: 'sh-meta' }, `A Must due in the next ${s.windowDays} days needs a free burner. Take one off to make room. It stays on your list under This week.`),
        list.map((t) =>
          el(
            'div',
            { class: 'rv-item' },
            el('div', { class: 't' }, t.title),
            el('div', { class: 'sub' }, dueLine(t, now)),
            el(
              'div',
              { class: 'picks' },
              pick('Drop to This week', () => {
                fb.dropLevel(state, t.id, new Date());
                changed();
                close();
                retry();
              }),
            ),
          ),
        ),
        el('div', { class: 'sh-gap' }),
        btn('Never mind', close, { kind: 'center wide' }),
      ];
    },
    { label: 'Burners are full' },
  );
}

function openReview() {
  openSheet(
    (close, fill) => {
      const now = new Date();
      const s = state.settings;
      const v = fb.buildView(state, now);
      const a = v.attention;
      if (!a.count) {
        setTimeout(close, 0);
        return [el('h2', { class: 'sh-title' }, 'All decided')];
      }
      const here = (fn) => () => {
        fn();
        fill();
      };
      const away = (fn) => () => {
        close();
        fn();
      };
      const groups = [];
      if (a.overCap) {
        groups.push(
          el(
            'div',
            { class: 'rv-group' },
            el('h3', {}, `${v.burners.length} Musts in the next ${s.windowDays} days, the cap is ${s.mustCap}`),
            el('p', { class: 'sh-meta' }, `Move or drop ${a.overCap} of them.`),
            v.burners.map((t) =>
              el(
                'div',
                { class: 'rv-item' },
                el('div', { class: 't' }, t.title),
                el('div', { class: 'sub' }, dueLine(t, now)),
                el('div', { class: 'picks' }, pick('Move', away(() => openMove(t.id))), pick('Drop to This week', here(() => doDrop(t.id)))),
              ),
            ),
          ),
        );
      }
      if (a.rolled.length) {
        groups.push(
          el(
            'div',
            { class: 'rv-group' },
            el('h3', {}, 'Rolled over twice'),
            a.rolled.map((t) =>
              el(
                'div',
                { class: 'rv-item' },
                el('div', { class: 't' }, t.title),
                el('div', { class: 'sub' }, `On This week since ${fb.fmtYmd(t.weekStart, now)}`),
                el(
                  'div',
                  { class: 'picks' },
                  pick('Make it a Must', away(() => openMakeMust(t.id))),
                  pick('Shrink it', away(() => openShrink(t.id))),
                  pick('Hand off', away(() => openHandOff(t.id))),
                  pick('Back to the queue', here(() => doDrop(t.id))),
                  pick('Remove', here(() => doKill(t.id))),
                ),
              ),
            ),
          ),
        );
      }
      if (a.checkBacks.length) {
        groups.push(
          el(
            'div',
            { class: 'rv-group' },
            el('h3', {}, 'Time to check back'),
            a.checkBacks.map((t) =>
              el(
                'div',
                { class: 'rv-item' },
                el('div', { class: 't' }, `${t.who}: ${t.title}`),
                el('div', { class: 'sub' }, `Check back was ${fb.fmtYmd(t.checkBack, now).toLowerCase()}`),
                el('div', { class: 'picks' }, pick('Got it back', away(() => openTakeBack(t.id))), pick('Nudged', away(() => openNudge(t.id)))),
              ),
            ),
          ),
        );
      }
      if (a.reviewDay && a.stale.length) {
        groups.push(
          el(
            'div',
            { class: 'rv-group' },
            el('h3', {}, `In the queue over ${s.staleDays} days`),
            a.stale.map((t) =>
              el(
                'div',
                { class: 'rv-item' },
                el('div', { class: 't' }, t.title),
                el('div', { class: 'sub' }, `${fb.ageDays(t, now)} days`),
                el(
                  'div',
                  { class: 'picks' },
                  pick('Keep', here(() => doKeep(t.id))),
                  pick('This week', here(() => doPlace(t.id, 'week', 'Moved to This week'))),
                  pick('Kill', here(() => doKill(t.id))),
                ),
              ),
            ),
          ),
        );
      }
      return [el('h2', { class: 'sh-title' }, 'Decide'), groups, el('div', { class: 'sh-gap' }), btn('Close', close, { kind: 'center wide' })];
    },
    { label: 'Decide' },
  );
}

// ---------- add ----------

const LEVEL_WORDS = { queue: 'the queue', week: 'This week', must: 'Musts', waiting: 'Waiting on' };

// Type it, then tap where it goes. The level buttons do the adding, and the sheet closes.
// A Must asks for its time first, and Waiting on asks who has it.
function openCapture(startStep = 'pick') {
  let step = 'pick';
  let dueTouched = false;
  let ignoreDate = false;
  let hadBang = false;
  openSheet(
    (close) => {
      const now = new Date();
      const text = el('input', {
        class: 'bigin',
        type: 'text',
        placeholder: 'What needs doing?',
        enterkeyhint: 'done',
        autocomplete: 'off',
        autocapitalize: 'sentences',
        'aria-label': 'What needs doing',
      });
      const due = el('input', { type: 'datetime-local', min: fb.toLocalInput(now) });
      const repeat = el(
        'select',
        { 'aria-label': 'Repeats' },
        fb.REPEAT_CHOICES.map((c) => el('option', { value: c.key }, c.label)),
      );
      const who = el('input', { type: 'text', autocapitalize: 'words', autocomplete: 'off', placeholder: 'Name or agency' });
      const check = el('input', { type: 'date', min: fb.ymd(fb.addDays(now, 1)), value: fb.ymd(fb.addDays(now, 3)) });
      const read = el('p', { class: 'read', hidden: true });
      // Two places for one message: beside Cancel on the first step, above the buttons on the others.
      const msg = el('p', { class: 'msg', role: 'status', hidden: true });
      const pickMsg = el('p', { class: 'msg', role: 'status' });
      const say = (words, bad = false) => {
        for (const m of [msg, pickMsg]) {
          m.className = bad ? 'msg err' : 'msg';
          m.textContent = words;
        }
      };
      const parsed = () => fb.parseQuickAdd(text.value, new Date(), state.settings);

      function add(level) {
        const p = parsed();
        const dated = p.due && !ignoreDate;
        const input = {
          title: level === 'must' && dated ? p.title : p.base,
          level,
          project: p.project,
          due: level === 'must' ? fb.fromLocalInput(due.value) : null,
          repeat: level === 'must' ? fb.REPEAT_CHOICES.find((c) => c.key === repeat.value).repeat : null,
          who: who.value,
          checkBack: check.value || null,
        };
        const r = fb.addTask(state, input, new Date());
        if (!r.ok) {
          if (r.error === 'cap') {
            openCapacity(() => add(level));
            return;
          }
          say(ERR[r.error] || 'That did not work.', true);
          if (r.error === 'title') text.focus();
          return;
        }
        close();
        changed();
        undoable(level === 'must' ? `Added a Must, due ${fb.fmtDue(r.task.due, new Date())}: ${r.task.title}` : `Added to ${LEVEL_WORDS[level]}: ${r.task.title}`, [], [r.task.id]);
      }

      // Step one: where it goes.
      const mustNote = el('small', {}, 'Needs a date and time');
      const levels = el(
        'div',
        { class: 'grid2 levels' },
        el('button', { class: 'btn iron', type: 'button', onclick: () => show('must') }, 'Must', mustNote),
        btn('This week', () => add('week'), { small: 'Commit to it' }),
        btn('Queue', () => add('queue'), { small: 'No rush' }),
        btn('Waiting on', () => show('waiting'), { small: 'Someone else has it' }),
      );
      const pickFoot = el('div', { class: 'pick-foot' }, pickMsg, link('Cancel', close));

      // A Must: a shortcut time adds it right away. Any other time goes in the box, then Add Must.
      const mustBox = el(
        'div',
        { class: 'step', tabindex: '-1', hidden: true },
        el('div', { class: 'due-head' }, el('span', {}, 'Due'), el('span', { class: 'pillsel' }, repeat)),
        timePicks(due, now, null, () => add('must')),
        field('Or set the date and time', due),
      );
      const mustFoot = el('div', { class: 'bar', hidden: true }, btn('Add Must', () => add('must'), { kind: 'primary center' }), btn('Back', () => show('pick'), { kind: 'center narrow' }));

      // Waiting on: who has it, and when to check back.
      const people = knownPeople();
      const waitBox = el(
        'div',
        { class: 'step', hidden: true },
        field('Who has it', who),
        people.length ? el('div', { class: 'picks' }, people.map((name) => pick(name, () => (who.value = name)))) : null,
        field('Check back on', check),
        dayPicks(check, now),
      );
      const waitFoot = el('div', { class: 'bar', hidden: true }, btn('Add to Waiting on', () => add('waiting'), { kind: 'primary center' }), btn('Back', () => show('pick'), { kind: 'center narrow' }));

      function refresh() {
        const p = parsed();
        const dated = p.due && !ignoreDate;
        // Typing "!" asks for a Must. Only the first time, so Back still works.
        const bang = p.level === 'must';
        if (bang && !hadBang && step === 'pick') {
          hadBang = true;
          show('must', true);
          return;
        }
        hadBang = bang;
        // Until the time box is set by hand, it follows what the words say.
        if (!dueTouched) due.value = dated ? fb.toLocalInput(p.due) : '';
        const reading = dated ? fb.fmtDue(fb.iso(p.due), new Date()) : '';
        mustNote.textContent = reading || 'Needs a date and time';
        read.hidden = !(dated && step === 'must');
        if (!read.hidden) {
          read.replaceChildren(
            el('span', {}, 'Reads as ', el('b', {}, reading)),
            el(
              'button',
              {
                type: 'button',
                onclick: () => {
                  ignoreDate = true;
                  refresh();
                },
              },
              'Not a date',
            ),
          );
        }
      }

      function show(next, typing = false) {
        step = next;
        levels.hidden = pickFoot.hidden = step !== 'pick';
        mustBox.hidden = mustFoot.hidden = step !== 'must';
        waitBox.hidden = waitFoot.hidden = step !== 'waiting';
        msg.hidden = step === 'pick';
        say('');
        refresh();
        if (typing) return;
        if (step === 'must') mustBox.focus({ preventScroll: true }); // puts the keyboard away so the times show
        else if (step === 'waiting') who.focus();
        else text.focus();
      }

      text.addEventListener('input', () => {
        say('');
        refresh();
      });
      text.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' || e.isComposing) return;
        e.preventDefault();
        if (step === 'waiting') return who.focus();
        if (!text.value.trim()) return say(ERR.title, true);
        if (step === 'must' && due.value) return add('must');
        // Return never picks a level by itself. It puts the keyboard away so the choices show.
        if (step === 'must') mustBox.focus({ preventScroll: true });
        else text.blur();
        say(step === 'must' ? 'Pick when it is due.' : 'Choose where it goes.');
      });
      due.addEventListener('input', () => {
        dueTouched = Boolean(due.value);
        if (!dueTouched) refresh();
      });
      who.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.isComposing) {
          e.preventDefault();
          add('waiting');
        }
      });

      if (startStep !== 'pick') show(startStep, true);
      else refresh();
      setTimeout(() => text.focus(), 0);
      return [text, read, levels, mustBox, waitBox, msg, pickFoot, mustFoot, waitFoot];
    },
    { top: true, label: 'Add' },
  ).dlg
    .querySelector('.bigin')
    .focus();
}

// ---------- settings ----------

const PROBLEMS = {
  auth: 'GitHub rejected the token. It may have expired. Paste a new one.',
  forbidden: 'The token cannot change this repo. It needs Contents: Read and write.',
  repo: 'Cannot find the list repo. Check the name, and that the token covers it.',
  rate: 'GitHub is rate limiting. It will try again on its own.',
  corrupt: 'The list file in the repo is not valid JSON. Nothing was overwritten.',
};
function statusLong() {
  if (!cfg.token) return 'Not connected. The list lives on this device only.';
  if (syncing) return 'Syncing.';
  if (meta.problemKind === 'offline') return 'Offline. Changes are saved here and will sync later.';
  if (meta.problem) return meta.problem;
  if (meta.dirty) return 'Changes are waiting to sync.';
  return meta.lastSyncAt ? `Connected. Last synced ${fb.fmtDue(meta.lastSyncAt, new Date())}.` : 'Connected.';
}

function openSettings() {
  openSheet(
    (close, fill) => {
      const s = state.settings;
      const repo = el('input', { type: 'text', value: cfg.repo, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false' });
      const token = el('input', {
        type: 'password',
        autocomplete: 'off',
        autocapitalize: 'none',
        spellcheck: 'false',
        placeholder: cfg.token ? 'Saved on this device' : 'Paste the token',
      });
      const out = el('p', { class: `msg${meta.problem && meta.problemKind !== 'offline' ? ' err' : ''}`, role: 'status' }, statusLong());
      const connect = async () => {
        const name = repo.value.trim();
        if (!/^[\w.-]+\/[\w.-]+$/.test(name)) {
          out.className = 'msg err';
          out.textContent = 'Write the repo as owner/name.';
          return;
        }
        cfg.repo = name;
        if (token.value.trim()) cfg.token = token.value.trim();
        save(KEY.cfg, cfg);
        if (!cfg.token) {
          out.className = 'msg err';
          out.textContent = 'Paste the token first.';
          return;
        }
        out.className = 'msg';
        out.textContent = 'Syncing.';
        await sync();
        fill();
      };
      const num = (key, min, max) => {
        const input = el('input', { type: 'number', inputmode: 'numeric', min, max, value: s[key] });
        input.addEventListener('change', () => {
          fb.setSettings(state, { [key]: input.value }, new Date());
          changed();
          fill();
        });
        return input;
      };
      const zone = el(
        'select',
        {},
        (ZONES.some(([z]) => z === s.tz) ? ZONES : [[s.tz, s.tz], ...ZONES]).map(([z, label]) => el('option', { value: z }, label)),
      );
      zone.value = s.tz;
      zone.addEventListener('change', () => {
        fb.setSettings(state, { tz: zone.value }, new Date());
        changed();
      });
      return [
        el('h2', { class: 'sh-title' }, 'Settings'),

        el('h3', { class: 'set-h' }, 'Your list'),
        out,
        field('List repo', repo),
        field('Access token', token, 'Stays on this device. It should reach this one repo and nothing else.'),
        el('div', { class: 'bar' }, btn(cfg.token ? 'Save and sync' : 'Connect', connect, { kind: 'primary center' })),
        el(
          'div',
          { class: 'links' },
          el('a', { class: 'link', href: TOKEN_LINK, target: '_blank', rel: 'noopener' }, 'Create the token on GitHub'),
          cfg.token
            ? link(
                'Forget the token',
                () => {
                  cfg.token = '';
                  save(KEY.cfg, cfg);
                  meta.problem = '';
                  meta.problemKind = '';
                  save(KEY.meta, meta);
                  render();
                  fill();
                },
                'danger',
              )
            : null,
        ),
        el(
          'ol',
          { class: 'steps' },
          el('li', {}, 'The link opens GitHub with the name, a one year expiration and the one permission it needs (Contents: Read and write) already filled in.'),
          el('li', {}, `Under Repository access choose Only select repositories, then pick ${cfg.repo.split('/')[1] || 'the list repo'}.`),
          el('li', {}, 'Generate the token, copy it, and paste it above. Each phone or computer needs it pasted once.'),
        ),

        el('h3', { class: 'set-h' }, 'Rules'),
        el('p', { class: 'sh-meta rules' }, `At most ${s.mustCap} Musts in the next ${s.windowDays} days. Queue items come up for a keep or kill after ${s.staleDays} days.`),
        el('div', { class: 'three' }, field('Musts', num('mustCap', 1, 9)), field('Days', num('windowDays', 1, 30)), field('Queue days', num('staleDays', 7, 365))),
        field('Home time zone', zone, 'Reminders use this zone for their times.'),

        el('h3', { class: 'set-h' }, 'This device'),
        el(
          'div',
          { class: 'links' },
          link('Sync now', async () => {
            out.className = 'msg';
            out.textContent = 'Syncing.';
            await sync();
            fill();
          }),
          link('Copy the list as JSON', async () => {
            try {
              await navigator.clipboard.writeText(fb.serialize(state));
              toast('Copied the whole list.');
            } catch {
              toast('Copying is blocked in this browser.');
            }
          }),
          link('Reload to update', () => location.reload()),
        ),
        el('p', { class: 'sh-meta' }, `Front Burner ${fb.VERSION}`),
        el('div', { class: 'sh-gap' }),
        btn('Close', close, { kind: 'center wide' }),
      ];
    },
    { label: 'Settings' },
  );
}

// ---------- main screen ----------

function attentionStrip(v) {
  const n = v.attention.count;
  if (!n) return null;
  return el(
    'button',
    { class: 'attn', type: 'button', onclick: openReview },
    el('span', {}, n === 1 ? '1 thing needs a decision' : `${n} things need a decision`),
    el('span', { class: 'go' }, 'Decide'),
  );
}

function cooktop(v, now) {
  const s = state.settings;
  const slots = [];
  for (let i = 0; i < s.mustCap; i++) {
    const t = v.burners[i];
    if (t) {
      const ignite = !firstPaint && !seenLit.has(t.id);
      slots.push(
        el('button', { type: 'button', 'aria-label': `${t.title}. ${dueLine(t, now)}`, onclick: () => openTask(t.id) }, burnerSvg(fb.heat(t, now, s), ignite)),
      );
    } else {
      slots.push(el('button', { type: 'button', 'aria-label': 'Add a Must', onclick: () => openCapture('must') }, burnerSvg('off', false)));
    }
  }
  for (const t of v.burners) seenLit.add(t.id);

  const rows = v.burners.map((t) => {
    const chips = [];
    if (t.project) chips.push(t.project);
    if (t.repeat) chips.push(fb.repeatLabel(t.repeat));
    if (t.moves) chips.push(`Moved ${fb.times(t.moves)}`);
    const pings = noticeCount(t);
    if (pings) chips.push(`Pinged ${fb.times(pings)}`);
    return el(
      'div',
      { class: `must ${fb.heat(t, now, s)}` },
      el(
        'button',
        { class: 'open', type: 'button', onclick: () => openTask(t.id) },
        el('span', { class: 't' }, t.title),
        el('span', { class: 'when' }, el('span', {}, fb.fmtDue(t.due, now)), el('span', { class: 'rel' }, fb.fmtRel(t.due, now))),
        chips.length ? el('span', { class: 'chips' }, chips.map((c) => el('span', { class: 'chip' }, c))) : null,
      ),
      el('button', { class: 'tick', type: 'button', 'aria-label': `Done: ${t.title}`, onclick: () => doDone(t.id) }, iconCheck()),
    );
  });

  const coming = v.coming.length
    ? [
        el(
          'button',
          {
            class: 'fold',
            type: 'button',
            'aria-expanded': String(ui.coming),
            onclick: () => {
              ui.coming = !ui.coming;
              save(KEY.ui, ui);
              render();
            },
          },
          `Coming up, ${v.coming.length}`,
          chevron(),
        ),
        ui.coming
          ? v.coming.map((t) =>
              el('button', { class: 'later', type: 'button', onclick: () => openTask(t.id) }, el('span', { class: 'd' }, shortDay(t.due, now)), el('span', { class: 't' }, t.title)),
            )
          : null,
      ]
    : null;

  return el(
    'section',
    { class: 'cooktop', 'aria-label': 'Musts' },
    el(
      'div',
      { class: 'hob' },
      slots,
      el('div', { class: `tally${v.burners.length > s.mustCap ? ' over' : ''}`, 'aria-label': `${v.burners.length} of ${s.mustCap} burners in use` }, String(v.burners.length), el('span', {}, ` of ${s.mustCap}`)),
    ),
    rows.length
      ? rows
      : el('div', { class: 'blank' }, el('b', {}, 'Nothing on the front burner'), el('span', {}, 'A Must is a real deadline or a promise, with a date and a time.')),
    coming,
  );
}

function weekSection(v, now) {
  const limit = state.settings.rollLimit;
  const rows = v.week.map((t) => {
    const rolls = fb.rollCount(t, now);
    const bits = [];
    if (t.project) bits.push(t.project);
    if (rolls >= limit) bits.push(`rolled over ${fb.times(rolls)}, decide`);
    else if (rolls === 1) bits.push('rolled over once');
    return el(
      'div',
      { class: 'row' },
      el('button', { class: 'check', type: 'button', 'aria-label': `Done: ${t.title}`, onclick: () => doDone(t.id) }, el('i')),
      el(
        'button',
        { class: 'open', type: 'button', onclick: () => openTask(t.id) },
        el('span', { class: 't' }, t.title),
        bits.length ? el('span', { class: `sub${rolls >= limit ? ' warm' : ''}` }, bits.join(', ')) : null,
      ),
    );
  });
  return el(
    'section',
    { class: 'sec' },
    el('div', { class: 'sec-head' }, el('h2', {}, 'This week'), v.week.length ? el('span', { class: 'n' }, String(v.week.length)) : null),
    rows.length ? rows : el('p', { class: 'empty' }, 'Nothing committed yet. Pull a few from the queue.'),
  );
}

function waitingSection(v, now) {
  if (!v.waiting.length) return null;
  const today = fb.ymd(now);
  const rows = v.waiting.map((t) => {
    const late = t.checkBack && t.checkBack <= today;
    return el(
      'div',
      { class: 'row two' },
      el('button', { class: 'open', type: 'button', onclick: () => openTask(t.id) }, el('span', { class: 't' }, el('b', {}, t.who || 'Someone'), `: ${t.title}`), t.project ? el('span', { class: 'sub' }, t.project) : null),
      el('span', { class: `aside${late ? ' warm' : ''}` }, late ? 'Check back' : t.checkBack ? fb.fmtYmd(t.checkBack, now) : ''),
    );
  });
  return el('section', { class: 'sec wait' }, el('div', { class: 'sec-head' }, el('h2', {}, 'Waiting on'), el('span', { class: 'n' }, String(v.waiting.length))), rows);
}

function queueSection(v, now) {
  const s = state.settings;
  const all = v.queue;
  const shown = ui.queue ? all : all.slice(0, 5);
  const rows = shown.map((t, i) => {
    const age = fb.ageDays(t, now);
    return el(
      'div',
      { class: 'row' },
      el('span', { class: 'rank', 'aria-hidden': 'true' }, String(i + 1)),
      el('button', { class: 'open', type: 'button', onclick: () => openTask(t.id) }, el('span', { class: 't' }, t.title), t.project ? el('span', { class: 'sub' }, t.project) : null),
      age >= s.staleDays ? el('span', { class: 'aside warm' }, `${age} d`) : null,
    );
  });
  return el(
    'section',
    { class: 'sec' },
    el('div', { class: 'sec-head' }, el('h2', {}, 'Queue'), all.length ? el('span', { class: 'n' }, String(all.length)) : null),
    rows.length ? rows : el('p', { class: 'empty' }, 'Empty. Add anything. It waits here and never pings you.'),
    all.length > 5
      ? el(
          'button',
          {
            class: 'fold',
            type: 'button',
            'aria-expanded': String(ui.queue),
            onclick: () => {
              ui.queue = !ui.queue;
              save(KEY.ui, ui);
              render();
            },
          },
          ui.queue ? 'Show the top 5' : `Show all ${all.length}`,
          chevron(),
        )
      : null,
  );
}

function doneSection(v) {
  if (!v.done.length) return null;
  return el(
    'section',
    { class: 'sec' },
    el(
      'button',
      {
        class: 'fold head',
        type: 'button',
        'aria-expanded': String(ui.done),
        onclick: () => {
          ui.done = !ui.done;
          save(KEY.ui, ui);
          render();
        },
      },
      el('span', {}, el('span', { class: 'h' }, 'Done'), el('span', { class: 'n' }, `${v.done.length} in the last 7 days`)),
      chevron(),
    ),
    ui.done
      ? v.done.map((t) =>
          el(
            'div',
            { class: 'row two done' },
            el('span', { class: 'open t' }, t.title),
            el(
              'button',
              {
                class: 'linkish',
                type: 'button',
                onclick: () => {
                  fb.reopenTask(state, t.id, new Date());
                  changed();
                },
              },
              'Undo',
            ),
          ),
        )
      : null,
  );
}

function setupCard() {
  if (cfg.token) return null;
  return el(
    'div',
    { class: 'setup' },
    el('p', {}, 'This list lives on this device only. Connect your private list repo to sync it and get reminders.'),
    btn('Connect', openSettings, { kind: 'primary center' }),
  );
}

function renderPilot() {
  const pilot = document.getElementById('pilot');
  const text = document.getElementById('pilot-text');
  let cls = '';
  let label;
  if (!cfg.token) label = 'This device only';
  else if (syncing) {
    cls = 'syncing';
    label = 'Syncing';
  } else if (meta.problemKind === 'offline') {
    cls = meta.dirty ? 'pending' : '';
    label = 'Offline';
  } else if (meta.problem) {
    cls = 'problem';
    label = { auth: 'Token rejected', forbidden: 'Token cannot write', repo: 'Repo not found', rate: 'Rate limited', corrupt: 'List file damaged' }[meta.problemKind] || 'Sync problem';
  } else if (meta.dirty) {
    cls = 'pending';
    label = 'Waiting to sync';
  } else {
    cls = 'synced';
    label = meta.lastSyncAt ? `Synced ${fb.fmtTime(new Date(meta.lastSyncAt))}` : 'Synced';
  }
  pilot.className = `pilot ${cls}`.trim();
  text.textContent = label;
}

function render() {
  const now = new Date();
  const v = fb.buildView(state, now);
  document.getElementById('app').replaceChildren(
    ...[setupCard(), attentionStrip(v), cooktop(v, now), weekSection(v, now), waitingSection(v, now), queueSection(v, now), doneSection(v)].filter(Boolean),
  );
  renderPilot();
  firstPaint = false;
}

// ---------- sync with the private list repo ----------

class SyncError extends Error {
  constructor(kind, message) {
    super(message);
    this.kind = kind;
  }
}
function encode(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
function decode(b64) {
  const bin = atob(String(b64).replace(/\s/g, ''));
  return new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)));
}
function device() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return 'iPhone';
  if (/iPad/.test(ua)) return 'iPad';
  if (/Android/.test(ua)) return 'Android';
  if (/Windows/.test(ua)) return 'Windows';
  if (/Mac/.test(ua)) return 'Mac';
  return 'a browser';
}
async function gh(pathname, init = {}) {
  let res;
  try {
    res = await fetch(API + pathname, {
      ...init,
      cache: 'no-store',
      headers: { Accept: 'application/vnd.github+json', Authorization: `Bearer ${cfg.token}`, ...(init.body ? { 'Content-Type': 'application/json' } : {}) },
    });
  } catch {
    throw new SyncError('offline', 'No connection');
  }
  if (res.status === 401) throw new SyncError('auth', PROBLEMS.auth);
  if (res.status === 403 || res.status === 429) {
    const limited = res.status === 429 || res.headers.get('x-ratelimit-remaining') === '0';
    throw new SyncError(limited ? 'rate' : 'forbidden', limited ? PROBLEMS.rate : PROBLEMS.forbidden);
  }
  return res;
}
const filePath = (path) => `/repos/${cfg.repo}/contents/${path.split('/').map(encodeURIComponent).join('/')}`;

async function readFile(path) {
  const res = await gh(`${filePath(path)}?ref=${encodeURIComponent(cfg.branch)}`);
  if (res.status === 404) return null;
  if (!res.ok) throw new SyncError('http', `GitHub answered ${res.status}.`);
  const j = await res.json();
  let b64 = j.content;
  if (!b64 && j.sha) {
    const blob = await gh(`/repos/${cfg.repo}/git/blobs/${j.sha}`);
    if (!blob.ok) throw new SyncError('http', `GitHub answered ${blob.status}.`);
    b64 = (await blob.json()).content;
  }
  return { text: decode(b64 || ''), sha: j.sha };
}
async function readRemote() {
  const file = await readFile(cfg.path);
  if (!file) {
    const repo = await gh(`/repos/${cfg.repo}`);
    if (repo.status === 404) throw new SyncError('repo', PROBLEMS.repo);
    if (!repo.ok) throw new SyncError('http', `GitHub answered ${repo.status}.`);
    return { state: null, sha: null };
  }
  let parsed;
  try {
    parsed = JSON.parse(file.text);
  } catch {
    throw new SyncError('corrupt', PROBLEMS.corrupt);
  }
  return { state: fb.normalize(parsed), sha: file.sha };
}
async function writeRemote(next, sha) {
  const res = await gh(filePath(cfg.path), {
    method: 'PUT',
    body: JSON.stringify({ message: `Front Burner app: sync from ${device()}`, content: encode(fb.serialize(next)), branch: cfg.branch, ...(sha ? { sha } : {}) }),
  });
  if (res.status === 409 || res.status === 422) return false; // someone else wrote first: read again
  if (res.status === 404) throw new SyncError('forbidden', PROBLEMS.forbidden);
  if (!res.ok) throw new SyncError('http', `GitHub answered ${res.status}.`);
  return true;
}
async function pullNotices() {
  const now = new Date();
  const hot = fb.burners(state, now).some((t) => fb.heat(t, now, state.settings) !== 'lit');
  if (!hot) return;
  try {
    const file = await readFile('notices.json');
    if (file) {
      notices = JSON.parse(file.text) || {};
      save(KEY.notices, notices);
    }
  } catch {
    // The ping counts are a nicety. The list itself is already synced.
  }
}

async function sync() {
  if (!cfg.token) {
    renderPilot();
    return;
  }
  if (syncing) {
    syncAgain = true;
    return;
  }
  clearTimeout(syncTimer);
  syncing = true;
  renderPilot();
  try {
    let settled = false;
    for (let attempt = 0; attempt < 4 && !settled; attempt++) {
      const remote = await readRemote();
      const m = fb.merge(state, remote.state);
      if (m.pullChanged) {
        state = m.state;
        save(KEY.state, state);
        render();
      }
      if (!m.pushNeeded) {
        meta.dirty = false;
        settled = true;
      } else if (await writeRemote(m.state, remote.sha)) {
        // Anything edited while the write was in flight is newer and survives this merge.
        const after = fb.merge(state, m.state);
        state = after.state;
        save(KEY.state, state);
        meta.dirty = after.pushNeeded;
        if (after.pushNeeded) syncAgain = true;
        settled = true;
      }
    }
    if (!settled) throw new SyncError('http', 'The list kept changing while syncing. It will try again.');
    meta.lastSyncAt = new Date().toISOString();
    meta.problem = '';
    meta.problemKind = '';
    await pullNotices();
  } catch (err) {
    meta.problemKind = err.kind || 'http';
    meta.problem = err.kind === 'offline' ? '' : err.message || 'Sync did not work.';
  } finally {
    syncing = false;
    save(KEY.meta, meta);
    render();
    if (syncAgain) {
      syncAgain = false;
      queueSync(400);
    }
  }
}
function queueSync(ms = 1500) {
  clearTimeout(syncTimer);
  if (!cfg.token) return;
  syncTimer = setTimeout(sync, ms);
}

// ---------- start ----------

if (window.visualViewport) {
  const fit = () => document.documentElement.style.setProperty('--vvh', `${Math.round(window.visualViewport.height)}px`);
  window.visualViewport.addEventListener('resize', fit);
  fit();
}

document.getElementById('capture').addEventListener('click', () => openCapture());
document.getElementById('open-settings').addEventListener('click', openSettings);
document.getElementById('pilot').addEventListener('click', () => (cfg.token ? sync() : openSettings()));
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible') return;
  render();
  const last = meta.lastSyncAt ? Date.parse(meta.lastSyncAt) : 0;
  if (Date.now() - last > 15000 || meta.dirty) sync();
});
window.addEventListener('online', () => sync());
window.addEventListener('offline', () => {
  meta.problemKind = 'offline';
  renderPilot();
});
setInterval(() => {
  if (document.visibilityState === 'visible') render();
}, 60000);

if ('serviceWorker' in navigator) {
  const had = Boolean(navigator.serviceWorker.controller);
  navigator.serviceWorker.register('sw.js').catch(() => {});
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (had) toast('Front Burner was updated.', { label: 'Reload', run: () => location.reload() }, 0);
  });
}

render();
sync();
