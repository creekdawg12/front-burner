// Front Burner core: pure logic shared by the app and its tests.
// No DOM, no storage, no network. Everything here takes `now` so it can be tested.

export const VERSION = '1.0.2';
export const SCHEMA = 1;

export const DEFAULT_SETTINGS = Object.freeze({
  mustCap: 5, // most Musts allowed on the burners at once
  windowDays: 7, // a Must is on a burner when it is due within this many days
  staleDays: 30, // queue items older than this get a keep or kill
  rollLimit: 2, // This week items that roll over this many times need a decision
  defaultDueHour: 17, // time used when a Must gets a date but no time
  tz: 'America/Chicago', // home time zone, used by the scheduled reminders
  updatedAt: '1970-01-01T00:00:00.000Z',
});

export const MOVE_LIMIT = 2; // after this many counted moves, the next one needs a reason
const GRACE_MS = 5 * 60000; // fixing a brand new Must does not count as a move
const DAY = 86400000;
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const TASK_DEFAULTS = Object.freeze({
  id: '',
  title: '',
  level: 'queue', // must | week | queue | waiting
  status: 'open', // open | done | dropped
  project: '',
  due: null, // UTC ISO string; required for a Must
  repeat: null, // { n, unit: 'week' | 'month' | 'year', day? }
  who: '', // waiting: who has the ball
  checkBack: null, // waiting: YYYY-MM-DD
  from: null, // waiting: the level it came from
  notes: '',
  moves: 0,
  blocker: '',
  nudges: 0,
  weekStart: null, // week: YYYY-MM-DD of the Monday it was committed to
  queuedAt: null,
  keptAt: null,
  rank: 0,
  spawnedId: null, // done recurring task: id of the next occurrence
  src: 'app',
  createdAt: null,
  updatedAt: null,
  doneAt: null,
});
const TASK_KEYS = Object.keys(TASK_DEFAULTS);
const SETTINGS_KEYS = Object.keys(DEFAULT_SETTINGS);

// ---------- dates ----------

export const pad2 = (n) => String(n).padStart(2, '0');
export const iso = (d) => new Date(d).toISOString();
export const ymd = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
export function parseYmd(s) {
  const [y, m, d] = String(s).split('-').map(Number);
  return new Date(y, m - 1, d);
}
export const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
export const addDays = (d, n) =>
  new Date(d.getFullYear(), d.getMonth(), d.getDate() + n, d.getHours(), d.getMinutes(), d.getSeconds(), d.getMilliseconds());

export function toLocalInput(d) {
  d = new Date(d);
  return `${ymd(d)}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}
export function fromLocalInput(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(s || '');
  if (!m) return null;
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function mondayOf(d) {
  const s = startOfDay(d);
  return addDays(s, -((s.getDay() + 6) % 7));
}
// Things committed on a weekend belong to the week that is about to start.
export function weekStartFor(now) {
  const dow = now.getDay();
  const mon = mondayOf(now);
  return ymd(dow === 6 || dow === 0 ? addDays(mon, 7) : mon);
}
export function rollCount(task, now) {
  if (!task.weekStart) return 0;
  const weeks = Math.round((mondayOf(now) - parseYmd(task.weekStart)) / DAY / 7);
  return Math.max(0, weeks);
}
export function ageDays(task, now) {
  const since = task.keptAt || task.queuedAt || task.createdAt;
  if (!since) return 0;
  return Math.floor((now.getTime() - new Date(since).getTime()) / DAY);
}

// Wall-clock arithmetic in the home time zone, so "the 10th at 5 pm Central" stays
// the 10th at 5 pm Central no matter where the phone is or what daylight time does.
const zoneFormats = new Map();
export function zoneParts(date, tz) {
  let f = zoneFormats.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric' });
    zoneFormats.set(tz, f);
  }
  const p = {};
  for (const { type, value } of f.formatToParts(date)) p[type] = Number(value);
  return { y: p.year, m: p.month, d: p.day, hh: p.hour % 24, mm: p.minute };
}
export function zoneToDate(y, m, d, hh, mm, tz) {
  const want = Date.UTC(y, m - 1, d, hh, mm);
  let guess = want;
  for (let i = 0; i < 3; i++) {
    const p = zoneParts(new Date(guess), tz);
    const diff = want - Date.UTC(p.y, p.m - 1, p.d, p.hh, p.mm);
    if (!diff) break;
    guess += diff;
  }
  return new Date(guess);
}
function safeZone(tz) {
  try {
    zoneParts(new Date(0), tz);
    return tz;
  } catch {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  }
}

export function nextDue(dueIso, repeat, tz = DEFAULT_SETTINGS.tz) {
  if (!repeat || !dueIso) return null;
  const zone = safeZone(tz);
  const p = zoneParts(new Date(dueIso), zone);
  const n = repeat.n || 1;
  if (repeat.unit === 'day' || repeat.unit === 'week') {
    const t = new Date(Date.UTC(p.y, p.m - 1, p.d + (repeat.unit === 'week' ? 7 * n : n)));
    return iso(zoneToDate(t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate(), p.hh, p.mm, zone));
  }
  const index = p.y * 12 + (p.m - 1) + (repeat.unit === 'year' ? 12 * n : n);
  const year = Math.floor(index / 12);
  const month = (index % 12) + 1;
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return iso(zoneToDate(year, month, Math.min(repeat.day || p.d, last), p.hh, p.mm, zone));
}
export function repeatLabel(repeat) {
  if (!repeat) return '';
  const n = repeat.n || 1;
  if (repeat.unit === 'week') return n === 1 ? 'Weekly' : `Every ${n} weeks`;
  if (repeat.unit === 'month') return n === 1 ? 'Monthly' : n === 3 ? 'Quarterly' : `Every ${n} months`;
  if (repeat.unit === 'year') return n === 1 ? 'Yearly' : `Every ${n} years`;
  if (repeat.unit === 'day') return n === 1 ? 'Daily' : `Every ${n} days`;
  return '';
}
export const REPEAT_CHOICES = Object.freeze([
  { key: '', label: 'Does not repeat', repeat: null },
  { key: 'week', label: 'Weekly', repeat: { n: 1, unit: 'week' } },
  { key: '2week', label: 'Every 2 weeks', repeat: { n: 2, unit: 'week' } },
  { key: 'month', label: 'Monthly', repeat: { n: 1, unit: 'month' } },
  { key: 'quarter', label: 'Quarterly', repeat: { n: 3, unit: 'month' } },
  { key: 'year', label: 'Yearly', repeat: { n: 1, unit: 'year' } },
]);
export function repeatKey(repeat) {
  if (!repeat) return '';
  const hit = REPEAT_CHOICES.find((c) => c.repeat && c.repeat.unit === repeat.unit && c.repeat.n === (repeat.n || 1));
  return hit ? hit.key : '';
}
// The day of the month a date falls on in the home zone.
export const zoneDay = (date, tz) => zoneParts(new Date(date), safeZone(tz)).d;
// The repeat rule for a choice. A monthly or yearly rule follows a day of the month:
// `day` when one is given, otherwise the day the due date itself falls on.
export function repeatRule(key, due, tz, day = null) {
  const choice = REPEAT_CHOICES.find((c) => c.key === key);
  if (!choice || !choice.repeat) return null;
  const rule = { ...choice.repeat };
  if (rule.unit === 'month' || rule.unit === 'year') rule.day = day || zoneDay(due, tz);
  return rule;
}
export const sameRepeat = (a, b) => (!a && !b) || Boolean(a && b && a.unit === b.unit && (a.n || 1) === (b.n || 1) && (a.day || null) === (b.day || null));
// The first occurrence after `dueIso` that is still ahead of `now`.
export function nextAfter(dueIso, repeat, tz, now = new Date()) {
  let due = nextDue(dueIso, repeat, tz);
  for (let i = 0; due && i < 120 && new Date(due).getTime() <= now.getTime(); i++) due = nextDue(due, repeat, tz);
  return due;
}

// ---------- formatting ----------

export function fmtTime(d) {
  let h = d.getHours();
  const ap = h >= 12 ? 'pm' : 'am';
  h = h % 12 || 12;
  return `${h}:${pad2(d.getMinutes())} ${ap}`;
}
export function fmtDayName(d, now) {
  const days = Math.round((startOfDay(d) - startOfDay(now)) / DAY);
  if (days === 0) return 'Today';
  if (days === 1) return 'Tomorrow';
  if (days === -1) return 'Yesterday';
  if (days > 1 && days < 7) return WEEKDAYS[d.getDay()];
  const base = `${WEEKDAYS[d.getDay()]} ${MONTHS[d.getMonth()]} ${d.getDate()}`;
  return d.getFullYear() === now.getFullYear() ? base : `${base}, ${d.getFullYear()}`;
}
export function fmtDue(dueIso, now) {
  const d = new Date(dueIso);
  return `${fmtDayName(d, now)} ${fmtTime(d)}`;
}
export function fmtRel(dueIso, now) {
  const ms = new Date(dueIso).getTime() - now.getTime();
  const a = Math.abs(ms);
  let txt;
  if (a < 3600000) txt = `${Math.max(1, Math.round(a / 60000))} min`;
  else if (a < DAY) txt = `${Math.round(a / 3600000)} h`;
  else txt = `${Math.round(a / DAY)} d`;
  return ms >= 0 ? `in ${txt}` : `${txt} overdue`;
}
export function fmtYmd(s, now) {
  return fmtDayName(parseYmd(s), now);
}
export function ordinal(n) {
  const v = n % 100;
  return `${n}${v >= 11 && v <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th'}`;
}
export function times(n) {
  return n === 1 ? 'once' : n === 2 ? 'twice' : `${n} times`;
}

// ---------- state ----------

let idCounter = 0;
export function newId(now = new Date()) {
  idCounter = (idCounter + 1) % 1296;
  const rand = Math.floor(Math.random() * 1296)
    .toString(36)
    .padStart(2, '0');
  return `t${now.getTime().toString(36)}${idCounter.toString(36).padStart(2, '0')}${rand}`;
}

export function emptyState() {
  return { schema: SCHEMA, settings: { ...DEFAULT_SETTINGS }, tasks: [] };
}

function normalizeTask(raw) {
  const t = { ...TASK_DEFAULTS, ...raw };
  t.title = String(t.title || '');
  if (!['must', 'week', 'queue', 'waiting'].includes(t.level)) t.level = 'queue';
  if (!['open', 'done', 'dropped'].includes(t.status)) t.status = 'open';
  t.moves = Number(t.moves) || 0;
  t.nudges = Number(t.nudges) || 0;
  t.rank = Number(t.rank) || 0;
  if (!t.createdAt) t.createdAt = t.updatedAt || iso(0);
  if (!t.updatedAt) t.updatedAt = t.createdAt;
  return t;
}

export function normalize(raw) {
  const state = emptyState();
  if (!raw || typeof raw !== 'object') return state;
  state.settings = { ...DEFAULT_SETTINGS, ...(raw.settings || {}) };
  const seen = new Set();
  for (const r of Array.isArray(raw.tasks) ? raw.tasks : []) {
    if (!r || typeof r !== 'object' || !r.id || seen.has(r.id)) continue;
    seen.add(r.id);
    state.tasks.push(normalizeTask(r));
  }
  return state;
}

function orderKeys(obj, keys) {
  const out = {};
  for (const k of keys) if (k in obj) out[k] = obj[k];
  for (const k of Object.keys(obj).sort()) if (!(k in out)) out[k] = obj[k];
  return out;
}
const byCreated = (a, b) => (a.createdAt < b.createdAt ? -1 : a.createdAt > b.createdAt ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0);

// One task per line, so the file diffs and merges cleanly in git.
export function serialize(state) {
  const tasks = [...state.tasks].sort(byCreated).map((t) => JSON.stringify(orderKeys(t, TASK_KEYS)));
  return (
    '{\n' +
    `"schema": ${SCHEMA},\n` +
    `"settings": ${JSON.stringify(orderKeys(state.settings, SETTINGS_KEYS))},\n` +
    '"tasks": [\n' +
    tasks.join(',\n') +
    (tasks.length ? '\n' : '') +
    ']\n}\n'
  );
}

// Last writer wins, one task at a time. Nothing is ever deleted from the file,
// so a task missing on one side is simply new on the other.
export function merge(local, remote) {
  if (!remote) return { state: local, pushNeeded: true, pullChanged: false };
  const stamp = (x) => Date.parse(x && x.updatedAt) || 0;
  let pushNeeded = false;
  let pullChanged = false;
  const pairs = new Map();
  for (const t of remote.tasks) pairs.set(t.id, { r: t });
  for (const t of local.tasks) pairs.set(t.id, { ...(pairs.get(t.id) || {}), l: t });
  const tasks = [];
  for (const { l, r } of pairs.values()) {
    if (l && !r) {
      tasks.push(l);
      pushNeeded = true;
    } else if (r && !l) {
      tasks.push(r);
      pullChanged = true;
    } else if (stamp(l) > stamp(r)) {
      tasks.push(l);
      pushNeeded = true;
    } else {
      tasks.push(r);
      if (stamp(r) > stamp(l)) pullChanged = true;
    }
  }
  let settings = remote.settings;
  if (stamp(local.settings) > stamp(remote.settings)) {
    settings = local.settings;
    pushNeeded = true;
  } else if (stamp(remote.settings) > stamp(local.settings)) {
    pullChanged = true;
  }
  tasks.sort(byCreated);
  return { state: { schema: SCHEMA, settings: { ...settings }, tasks }, pushNeeded, pullChanged };
}

// ---------- views ----------

export function heat(task, now, settings) {
  const due = new Date(task.due).getTime();
  const t = now.getTime();
  if (t > due) return 'over';
  if (ymd(new Date(due)) === ymd(now)) return 'today';
  if (due - t <= settings.windowDays * DAY) return 'lit';
  return 'far';
}
const byDue = (a, b) => new Date(a.due) - new Date(b.due);
const isOpenMust = (t) => t.status === 'open' && t.level === 'must' && t.due;

export function burners(state, now, excludeId = null) {
  return state.tasks
    .filter((t) => isOpenMust(t) && t.id !== excludeId && heat(t, now, state.settings) !== 'far')
    .sort(byDue);
}
function inWindow(state, due, now) {
  return due.getTime() - now.getTime() <= state.settings.windowDays * DAY;
}
export function canPlaceMust(state, due, now, excludeId = null) {
  if (!inWindow(state, due, now)) return true;
  return burners(state, now, excludeId).length < state.settings.mustCap;
}

export function buildView(state, now) {
  const s = state.settings;
  const open = state.tasks.filter((t) => t.status === 'open');
  const onBurners = burners(state, now);
  const coming = open.filter((t) => isOpenMust(t) && heat(t, now, s) === 'far').sort(byDue);
  const week = open
    .filter((t) => t.level === 'week')
    .sort((a, b) => rollCount(b, now) - rollCount(a, now) || byCreated(a, b));
  const waiting = open
    .filter((t) => t.level === 'waiting')
    .sort((a, b) => String(a.checkBack || '9999').localeCompare(String(b.checkBack || '9999')) || byCreated(a, b));
  const queue = open.filter((t) => t.level === 'queue').sort((a, b) => a.rank - b.rank || byCreated(a, b));
  const weekAgo = now.getTime() - 7 * DAY;
  const done = state.tasks
    .filter((t) => t.status === 'done' && t.doneAt && new Date(t.doneAt).getTime() >= weekAgo)
    .sort((a, b) => new Date(b.doneAt) - new Date(a.doneAt));

  const today = ymd(now);
  const rolled = week.filter((t) => rollCount(t, now) >= s.rollLimit);
  const checkBacks = waiting.filter((t) => t.checkBack && t.checkBack <= today);
  const stale = queue.filter((t) => ageDays(t, now) >= s.staleDays);
  const dow = now.getDay();
  const reviewDay = dow === 5 || dow === 6 || dow === 0;
  const overCap = Math.max(0, onBurners.length - s.mustCap);
  const count = (overCap ? 1 : 0) + rolled.length + checkBacks.length + (reviewDay ? stale.length : 0);

  return {
    burners: onBurners,
    coming,
    week,
    waiting,
    queue,
    done,
    attention: { overCap, rolled, checkBacks, stale, reviewDay, count },
  };
}

// ---------- operations (they change `state` in place) ----------

const ok = (extra = {}) => ({ ok: true, ...extra });
const fail = (error, extra = {}) => ({ ok: false, error, ...extra });
const get = (state, id) => state.tasks.find((t) => t.id === id);
function touch(t, now) {
  t.updatedAt = iso(now);
}
function topRank(state) {
  const ranks = state.tasks.filter((t) => t.status === 'open' && t.level === 'queue').map((t) => t.rank);
  return ranks.length ? Math.min(...ranks) - 1000 : 1000;
}
function bottomRank(state) {
  const ranks = state.tasks.filter((t) => t.status === 'open' && t.level === 'queue').map((t) => t.rank);
  return ranks.length ? Math.max(...ranks) + 1000 : 1000;
}
function withAnchor(repeat, due, tz) {
  if (!repeat) return null;
  if ((repeat.unit === 'month' || repeat.unit === 'year') && !repeat.day) return { ...repeat, day: zoneParts(due, safeZone(tz)).d };
  return { ...repeat };
}
function checkMustDue(state, dueInput, now, excludeId) {
  const due = dueInput ? new Date(dueInput) : null;
  if (!due || Number.isNaN(due.getTime())) return fail('due');
  if (due.getTime() <= now.getTime()) return fail('past');
  if (!canPlaceMust(state, due, now, excludeId)) return fail('cap', { burners: burners(state, now, excludeId) });
  return ok({ due });
}

export function addTask(state, input, now = new Date()) {
  const title = String(input.title || '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!title) return fail('title');
  const level = input.level || 'queue';
  const t = {
    ...TASK_DEFAULTS,
    id: newId(now),
    title,
    level,
    project: String(input.project || '').trim(),
    notes: String(input.notes || '').trim(),
    src: input.src || 'app',
    createdAt: iso(now),
    updatedAt: iso(now),
  };
  if (level === 'must') {
    const chk = checkMustDue(state, input.due, now, null);
    if (!chk.ok) return chk;
    t.due = iso(chk.due);
    t.repeat = withAnchor(input.repeat, chk.due, state.settings.tz);
  } else if (level === 'week') {
    t.weekStart = weekStartFor(now);
  } else if (level === 'waiting') {
    t.who = String(input.who || '').trim();
    if (!t.who) return fail('who');
    t.checkBack = input.checkBack || ymd(addDays(now, 3));
    t.from = input.from || 'week';
  } else {
    t.queuedAt = iso(now);
    t.rank = bottomRank(state);
  }
  state.tasks.push(t);
  return ok({ task: t });
}

export function completeTask(state, id, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  t.status = 'done';
  t.doneAt = iso(now);
  touch(t, now);
  let next = null;
  if (t.repeat && t.due) {
    const due = nextAfter(t.due, t.repeat, state.settings.tz, now);
    next = {
      ...TASK_DEFAULTS,
      id: newId(now),
      title: t.title,
      level: 'must',
      project: t.project,
      notes: t.notes,
      repeat: { ...t.repeat },
      due,
      src: t.src,
      createdAt: iso(now),
      updatedAt: iso(now),
    };
    state.tasks.push(next);
    t.spawnedId = next.id;
  }
  return ok({ task: t, next });
}

export function reopenTask(state, id, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status === 'open') return fail('missing');
  if (t.spawnedId) {
    const n = get(state, t.spawnedId);
    if (n && n.status === 'open' && n.updatedAt === n.createdAt) {
      n.status = 'dropped';
      touch(n, now);
    }
    t.spawnedId = null;
  }
  t.status = 'open';
  t.doneAt = null;
  if (t.level === 'queue' && !t.queuedAt) t.queuedAt = iso(now);
  touch(t, now);
  return ok({ task: t });
}

// What a new time would cost a Must: only a later time counts as a move, and not in the
// first minutes after it was added. Past the limit, a counted move needs a reason.
export function moveCost(task, newDue, now = new Date()) {
  const later = new Date(newDue).getTime() > new Date(task.due).getTime();
  const fresh = now.getTime() - new Date(task.createdAt).getTime() <= GRACE_MS;
  const counts = later && !fresh;
  return { counts, fresh, needsReason: counts && task.moves >= MOVE_LIMIT };
}

// A move in the first minutes is a fix when the Must was typed in by hand: its repeat should
// follow the corrected date. The next one of a repeating series is brand new too, but its day
// belongs to the series, so it is left alone.
export function fixesRepeat(state, task, now = new Date()) {
  if (!task.repeat || !task.repeat.day) return false;
  if (now.getTime() - new Date(task.createdAt).getTime() > GRACE_MS) return false;
  return !state.tasks.some((x) => x.spawnedId === task.id);
}

export function moveMust(state, id, newDue, opts = {}, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open' || t.level !== 'must') return fail('missing');
  const due = new Date(newDue);
  if (Number.isNaN(due.getTime())) return fail('due');
  if (due.getTime() <= now.getTime()) return fail('past');
  const { counts, needsReason } = moveCost(t, due, now);
  const blocker = String(opts.blocker || '').trim();
  if (needsReason && !blocker) return fail('blocker');
  const wasFar = heat(t, now, state.settings) === 'far';
  if (wasFar && !canPlaceMust(state, due, now, id)) return fail('cap', { burners: burners(state, now, id) });
  // Fixing a brand new Must also fixes the day its repeat follows. A later move leaves that day alone.
  if (fixesRepeat(state, t, now)) t.repeat = { ...t.repeat, day: zoneDay(due, state.settings.tz) };
  t.due = iso(due);
  if (counts) {
    t.moves += 1;
    if (blocker) t.blocker = blocker;
  }
  touch(t, now);
  return ok({ task: t, counted: counts });
}

export function handOff(state, id, who, checkBack, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  const name = String(who || '').trim();
  if (!name) return fail('who');
  if (t.level !== 'waiting') t.from = t.level;
  t.level = 'waiting';
  t.who = name;
  t.checkBack = checkBack || ymd(addDays(now, 3));
  t.nudges = 0;
  touch(t, now);
  return ok({ task: t });
}

export function nudge(state, id, checkBack, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open' || t.level !== 'waiting') return fail('missing');
  if (!checkBack || checkBack <= ymd(now)) return fail('date');
  t.checkBack = checkBack;
  t.nudges += 1;
  touch(t, now);
  return ok({ task: t });
}

// Put an item on a level: used for promote, take back from waiting, and demote.
export function placeTask(state, id, level, opts = {}, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  if (level === 'must') {
    const chk = checkMustDue(state, opts.due, now, id);
    if (!chk.ok) return chk;
    t.due = iso(chk.due);
    t.repeat = withAnchor(t.repeat, chk.due, state.settings.tz);
    t.moves = 0;
    t.blocker = '';
  } else if (level === 'week') {
    t.weekStart = weekStartFor(now);
  } else if (level === 'queue') {
    t.queuedAt = iso(now);
    t.keptAt = null;
    t.rank = opts.bottom ? bottomRank(state) : topRank(state);
  } else {
    return fail('level');
  }
  t.level = level;
  t.who = '';
  t.checkBack = null;
  t.from = null;
  touch(t, now);
  return ok({ task: t });
}

// One level down: Must to This week, This week to Queue, Queue or Waiting to dropped.
export function dropLevel(state, id, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  if (t.level === 'must') return placeTask(state, id, 'week', {}, now);
  if (t.level === 'week') return placeTask(state, id, 'queue', {}, now);
  return killTask(state, id, now);
}

export function killTask(state, id, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  t.status = 'dropped';
  touch(t, now);
  return ok({ task: t });
}

export function keepTask(state, id, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  t.keptAt = iso(now);
  touch(t, now);
  return ok({ task: t });
}

// A smaller first step: new wording, and a This week item gets a fresh week.
export function shrinkTask(state, id, title, now = new Date()) {
  const t = get(state, id);
  if (!t || t.status !== 'open') return fail('missing');
  const clean = String(title || '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!clean) return fail('title');
  t.title = clean;
  if (t.level === 'week') t.weekStart = weekStartFor(now);
  touch(t, now);
  return ok({ task: t });
}

export function editTask(state, id, patch, now = new Date()) {
  const t = get(state, id);
  if (!t) return fail('missing');
  if ('title' in patch) {
    const clean = String(patch.title || '')
      .replace(/\s+/g, ' ')
      .trim();
    if (!clean) return fail('title');
    t.title = clean;
  }
  if ('project' in patch) t.project = String(patch.project || '').trim();
  if ('notes' in patch) t.notes = String(patch.notes || '').trim();
  if ('who' in patch && t.level === 'waiting') {
    const name = String(patch.who || '').trim();
    if (!name) return fail('who');
    t.who = name;
  }
  if ('checkBack' in patch && t.level === 'waiting' && patch.checkBack) t.checkBack = patch.checkBack;
  if ('repeat' in patch) {
    const r = patch.repeat;
    // A rule that names its day keeps it; one without is tied to the day the due date falls on.
    t.repeat = r && t.due ? withAnchor({ n: r.n, unit: r.unit, ...(r.day ? { day: r.day } : {}) }, new Date(t.due), state.settings.tz) : null;
  }
  touch(t, now);
  return ok({ task: t });
}

export function rerank(state, id, where, now = new Date()) {
  const q = state.tasks
    .filter((t) => t.status === 'open' && t.level === 'queue')
    .sort((a, b) => a.rank - b.rank || byCreated(a, b));
  const i = q.findIndex((t) => t.id === id);
  if (i < 0) return fail('missing');
  const t = q[i];
  if (where === 'top') {
    if (i === 0) return ok({ task: t });
    t.rank = q[0].rank - 1000;
  } else if (where === 'bottom') {
    if (i === q.length - 1) return ok({ task: t });
    t.rank = q[q.length - 1].rank + 1000;
  } else {
    const j = where === 'up' ? i - 1 : i + 1;
    if (j < 0 || j >= q.length) return ok({ task: t });
    const other = q[j];
    if (other.rank === t.rank) other.rank += where === 'up' ? 1 : -1;
    [t.rank, other.rank] = [other.rank, t.rank];
    touch(other, now);
  }
  touch(t, now);
  return ok({ task: t });
}

export function setSettings(state, patch, now = new Date()) {
  const s = state.settings;
  const int = (v, lo, hi, fallback) => {
    const n = Math.round(Number(v));
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : fallback;
  };
  if ('mustCap' in patch) s.mustCap = int(patch.mustCap, 1, 9, s.mustCap);
  if ('windowDays' in patch) s.windowDays = int(patch.windowDays, 1, 30, s.windowDays);
  if ('staleDays' in patch) s.staleDays = int(patch.staleDays, 7, 365, s.staleDays);
  if ('tz' in patch && patch.tz) s.tz = String(patch.tz);
  s.updatedAt = iso(now);
  return ok({ settings: s });
}

// Undo support: copy tasks before an operation, put them back afterwards.
export function snapshot(state, ids) {
  return ids.map((id) => get(state, id)).filter(Boolean).map((t) => JSON.parse(JSON.stringify(t)));
}
export function restore(state, snaps, createdIds = [], now = new Date()) {
  for (const snap of snaps) {
    const i = state.tasks.findIndex((t) => t.id === snap.id);
    const back = { ...snap, updatedAt: iso(now) };
    if (i >= 0) state.tasks[i] = back;
    else state.tasks.push(back);
  }
  for (const id of createdIds) {
    const t = get(state, id);
    if (t) {
      t.status = 'dropped';
      touch(t, now);
    }
  }
}

// ---------- quick add ----------

const WD = { sun: 0, mon: 1, tue: 2, wed: 3, thu: 4, fri: 5, sat: 6 };
const MO = { jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11 };
const TIME_RE = /(?:^|\s)(?:(at|@)\s*)?(noon|midnight|(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|a|p)?)$/i;
const DATE_RE = new RegExp(
  '(?:^|\\s)(?:(?:by|on|due|before)\\s+)?(?:' +
    '(today|tonight|tomorrow|tmrw|tmw)' +
    '|(?:(next|this)\\s+)?(sun|mon|tue|wed|thu|fri|sat)(?:day|sday|nesday|rsday|urday|s|r|rs)?' +
    '|(\\d{1,2})/(\\d{1,2})(?:/(\\d{2}|\\d{4}))?' +
    '|(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\\.?\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+(\\d{4}))?' +
    ')$',
  'i',
);

function parseTrailingTime(s) {
  const m = TIME_RE.exec(s);
  if (!m) return null;
  const word = m[2].toLowerCase();
  let hh;
  let mm = 0;
  if (word === 'noon') hh = 12;
  else if (word === 'midnight') hh = 0;
  else {
    hh = +m[3];
    mm = m[4] ? +m[4] : 0;
    const ap = (m[5] || '').toLowerCase().replace(/\./g, '');
    const hasAt = Boolean(m[1]);
    const hasColon = m[4] !== undefined;
    if (ap) {
      if ((ap === 'a' || ap === 'p') && !hasAt && !hasColon) return null; // "sheet 3a" is not a time
      if (hh < 1 || hh > 12) return null;
      if (ap[0] === 'p' && hh < 12) hh += 12;
      if (ap[0] === 'a' && hh === 12) hh = 0;
    } else if (hasColon || hasAt) {
      if (hh > 23 || (!hasColon && (hh < 1 || hh > 12))) return null;
      if (hh >= 1 && hh <= 6) hh += 12; // a bare 2:30 means the afternoon
    } else {
      return null; // a bare number is not a time
    }
  }
  if (mm > 59) return null;
  return { hh, mm, rest: s.slice(0, m.index).trim() };
}

function parseTrailingDate(s, now) {
  const m = DATE_RE.exec(s);
  if (!m) return null;
  const today = startOfDay(now);
  let date = null;
  let tonight = false;
  let weekdayToday = false;
  if (m[1]) {
    const w = m[1].toLowerCase();
    tonight = w === 'tonight';
    date = w === 'today' || tonight ? today : addDays(today, 1);
  } else if (m[3]) {
    const dow = WD[m[3].toLowerCase()];
    if ((m[2] || '').toLowerCase() === 'next') {
      date = addDays(mondayOf(now), 7 + ((dow + 6) % 7));
    } else {
      const delta = (dow - now.getDay() + 7) % 7;
      date = addDays(today, delta);
      weekdayToday = delta === 0;
    }
  } else if (m[4]) {
    const mon = +m[4] - 1;
    const day = +m[5];
    let year = m[6] ? +m[6] : now.getFullYear();
    if (year < 100) year += 2000;
    date = new Date(year, mon, day);
    if (date.getMonth() !== mon || date.getDate() !== day) return null;
    if (!m[6] && date < today) date = new Date(year + 1, mon, day);
  } else if (m[7]) {
    const mon = MO[m[7].toLowerCase().slice(0, 3)];
    const day = +m[8];
    const year = m[9] ? +m[9] : now.getFullYear();
    date = new Date(year, mon, day);
    if (date.getMonth() !== mon || date.getDate() !== day) return null;
    if (!m[9] && date < today) date = new Date(year + 1, mon, day);
  }
  if (!date) return null;
  return { date, tonight, weekdayToday, rest: s.slice(0, m.index).trim() };
}

// "Call the county about the plats tomorrow 2pm #24-117 !" becomes a title, a due time,
// a project tag and a level hint. Dates are only read from the end of the line.
export function parseQuickAdd(text, now = new Date(), settings = DEFAULT_SETTINGS) {
  let s = String(text || '')
    .replace(/\s+/g, ' ')
    .trim();
  // `base` is the title with the date words left in, for when the reading is wrong.
  const out = { title: s, base: s, due: null, project: '', level: null };
  if (!s) return out;

  const tag = /(?:^|\s)#([A-Za-z0-9][A-Za-z0-9()_./-]*)/.exec(s);
  if (tag) {
    out.project = tag[1];
    s = `${s.slice(0, tag.index)} ${s.slice(tag.index + tag[0].length)}`.replace(/\s+/g, ' ').trim();
  }
  if (/^!\s*\S/.test(s) || /\S\s*!$/.test(s)) {
    out.level = 'must';
    s = s
      .replace(/^!\s*/, '')
      .replace(/\s*!$/, '')
      .trim();
  }
  out.title = s;
  out.base = s;
  const base = s;

  // "tomorrow 2pm" and "2pm tomorrow" both work.
  let time = parseTrailingTime(s);
  if (time) s = time.rest;
  const date = parseTrailingDate(s, now);
  if (date) s = date.rest;
  if (date && !time) {
    time = parseTrailingTime(s);
    if (time) s = time.rest;
  }
  if (!time && !date) return out;

  let due;
  if (date) {
    const hh = time ? time.hh : date.tonight ? 20 : settings.defaultDueHour;
    due = new Date(date.date.getFullYear(), date.date.getMonth(), date.date.getDate(), hh, time ? time.mm : 0);
    if (date.weekdayToday && due.getTime() <= now.getTime()) due = addDays(due, 7);
  } else {
    due = new Date(now.getFullYear(), now.getMonth(), now.getDate(), time.hh, time.mm);
    if (due.getTime() <= now.getTime()) due = addDays(due, 1);
  }
  const title = s
    .replace(/[\s,;:-]+$/, '')
    .replace(/\s+(by|on|due|before|at|@)$/i, '')
    .trim();
  if (!title) return { ...out, title: base };
  out.title = title;
  out.due = due;
  return out;
}
