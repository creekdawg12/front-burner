// Run with: node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import * as fb from '../core.js';

// Sunday Nov 29 2026, 2:00 pm local time.
const SUN = new Date(2026, 10, 29, 14, 0);
const MON = new Date(2026, 10, 30, 9, 0);
const at = (y, m, d, hh = 0, mm = 0) => new Date(y, m - 1, d, hh, mm);
// Tests build their dates in the machine's own zone, so the list's home zone follows it.
const HERE = Intl.DateTimeFormat().resolvedOptions().timeZone;
const fresh = () => {
  const s = fb.emptyState();
  s.settings.tz = HERE;
  return s;
};
const mustAt = (state, title, due, now = MON) => {
  const r = fb.addTask(state, { title, level: 'must', due }, now);
  assert.ok(r.ok, `add ${title}: ${r.error}`);
  return r.task;
};

test('quick add: plain text goes in untouched', () => {
  const p = fb.parseQuickAdd('Clean up the drawing templates', SUN);
  assert.equal(p.title, 'Clean up the drawing templates');
  assert.equal(p.due, null);
  assert.equal(p.level, null);
});

test('quick add: date, time, project tag and Must hint', () => {
  const p = fb.parseQuickAdd('Call the county about the plats tomorrow 2pm #24-117 !', SUN);
  assert.equal(p.title, 'Call the county about the plats');
  assert.equal(p.project, '24-117');
  assert.equal(p.level, 'must');
  assert.deepEqual(p.due, at(2026, 11, 30, 14, 0));
});

test('quick add: common date and time shapes', () => {
  const cases = [
    ['Send drawings fri 10am', at(2026, 12, 4, 10, 0), 'Send drawings'],
    ['Send drawings by Friday at 3', at(2026, 12, 4, 15, 0), 'Send drawings'],
    ['Send drawings next fri', at(2026, 12, 4, 17, 0), 'Send drawings'],
    ['Pay invoice 12/3', at(2026, 12, 3, 17, 0), 'Pay invoice'],
    ['Pay invoice 1/5', at(2027, 1, 5, 17, 0), 'Pay invoice'],
    ['Pay invoice dec 3rd 9:30am', at(2026, 12, 3, 9, 30), 'Pay invoice'],
    ['Pay invoice December 3, 2027', at(2027, 12, 3, 17, 0), 'Pay invoice'],
    ['Bid opening today at noon', at(2026, 11, 29, 12, 0), 'Bid opening'],
    ['Lunch 12:30', at(2026, 11, 30, 12, 30), 'Lunch'],
    ['Call back 4:15', at(2026, 11, 29, 16, 15), 'Call back'],
    ['Call back 2pm tomorrow', at(2026, 11, 30, 14, 0), 'Call back'],
    ['Water plants tonight', at(2026, 11, 29, 20, 0), 'Water plants'],
    ['Report due sunday 6pm', at(2026, 11, 29, 18, 0), 'Report'],
    ['Report sunday 9am', at(2026, 12, 6, 9, 0), 'Report'],
  ];
  for (const [text, due, title] of cases) {
    const p = fb.parseQuickAdd(text, SUN);
    assert.deepEqual(p.due, due, text);
    assert.equal(p.title, title, text);
  }
  // On a Monday, "next fri" is the Friday of the following week.
  assert.deepEqual(fb.parseQuickAdd('x next fri', MON).due, at(2026, 12, 11, 17, 0));
});

test('quick add: things that only look like dates stay in the title', () => {
  for (const text of [
    'Review sheet 3a',
    'Update section 2',
    'Email mayor 2',
    'Order decking 5',
    'Check ratio 3:1',
    'Talk to Mon Valley crew',
    'Version 12',
  ]) {
    const p = fb.parseQuickAdd(text, SUN);
    assert.equal(p.due, null, text);
    assert.equal(p.title, text, text);
  }
  // A date with nothing in front of it is not a task.
  assert.equal(fb.parseQuickAdd('tomorrow 2pm', SUN).due, null);
});

test('a Must needs a time in the future', () => {
  const s = fresh();
  assert.equal(fb.addTask(s, { title: 'x', level: 'must' }, MON).error, 'due');
  assert.equal(fb.addTask(s, { title: 'x', level: 'must', due: at(2026, 11, 29, 9) }, MON).error, 'past');
  assert.equal(fb.addTask(s, { title: '  ', level: 'queue' }, MON).error, 'title');
  assert.ok(fb.addTask(s, { title: 'x', level: 'must', due: at(2026, 12, 1, 9) }, MON).ok);
});

test('five burners: a sixth Must inside the window is refused, later ones are not', () => {
  const s = fresh();
  for (let i = 1; i <= 5; i++) mustAt(s, `m${i}`, at(2026, 12, i, 10));
  const sixth = fb.addTask(s, { title: 'm6', level: 'must', due: at(2026, 12, 3, 10) }, MON);
  assert.equal(sixth.error, 'cap');
  assert.equal(sixth.burners.length, 5);
  assert.ok(fb.addTask(s, { title: 'far', level: 'must', due: at(2026, 12, 31, 17) }, MON).ok);
  const v = fb.buildView(s, MON);
  assert.equal(v.burners.length, 5);
  assert.equal(v.coming.length, 1);
  // Free a burner and the sixth fits.
  assert.ok(fb.dropLevel(s, v.burners[0].id, MON).ok);
  assert.ok(fb.addTask(s, { title: 'm6', level: 'must', due: at(2026, 12, 3, 10) }, MON).ok);
  // Time passing can still overfill the burners; that shows up as attention.
  const later = at(2026, 12, 25, 9);
  for (const t of s.tasks) if (t.level === 'must') t.due = fb.iso(at(2026, 12, 26, 10));
  assert.equal(fb.buildView(s, later).attention.overCap, 1);
});

test('heat follows the clock', () => {
  const s = fresh();
  const t = mustAt(s, 'x', at(2026, 12, 2, 14));
  assert.equal(fb.heat(t, MON, s.settings), 'lit');
  assert.equal(fb.heat(t, at(2026, 12, 2, 8), s.settings), 'today');
  assert.equal(fb.heat(t, at(2026, 12, 2, 14, 1), s.settings), 'over');
  assert.equal(fb.heat(t, at(2026, 11, 20, 8), s.settings), 'far');
});

test('no blind snooze: moves are counted and the third needs a reason', () => {
  const s = fresh();
  const t = mustAt(s, 'x', at(2026, 12, 1, 10));
  // Fixing the time right after creating it is free.
  assert.equal(fb.moveMust(s, t.id, at(2026, 12, 1, 11), {}, new Date(MON.getTime() + 60000)).counted, false);
  assert.equal(t.moves, 0);
  const later = at(2026, 11, 30, 12);
  assert.equal(fb.moveMust(s, t.id, at(2026, 11, 30, 8), {}, later).error, 'past');
  assert.ok(fb.moveMust(s, t.id, at(2026, 12, 2, 10), {}, later).counted);
  assert.ok(fb.moveMust(s, t.id, at(2026, 12, 3, 10), {}, later).counted);
  assert.equal(t.moves, 2);
  assert.equal(fb.moveMust(s, t.id, at(2026, 12, 4, 10), {}, later).error, 'blocker');
  assert.ok(fb.moveMust(s, t.id, at(2026, 12, 4, 10), { blocker: 'Waiting on the field crew' }, later).ok);
  assert.equal(t.moves, 3);
  assert.equal(t.blocker, 'Waiting on the field crew');
  // Pulling it earlier is never a snooze.
  assert.equal(fb.moveMust(s, t.id, at(2026, 12, 3, 10), {}, later).counted, false);
  assert.equal(t.moves, 3);
});

test('recurring Musts: done makes the next one, on the right day', () => {
  const s = fresh();
  const now = at(2026, 12, 1, 9);
  const q = fb.addTask(s, { title: 'Quarterly request', level: 'must', due: at(2026, 12, 31, 17), repeat: { n: 3, unit: 'month' } }, now).task;
  assert.equal(q.repeat.day, 31);
  let cur = q;
  const seen = [];
  for (let i = 0; i < 5; i++) {
    const r = fb.completeTask(s, cur.id, new Date(new Date(cur.due).getTime() - 3600000));
    assert.ok(r.ok && r.next);
    seen.push(fb.ymd(new Date(r.next.due)));
    cur = r.next;
  }
  assert.deepEqual(seen, ['2027-03-31', '2027-06-30', '2027-09-30', '2027-12-31', '2028-03-31']);

  const m = fb.addTask(s, { title: 'Monthly progress report', level: 'must', due: at(2027, 1, 30, 17), repeat: { n: 1, unit: 'month' } }, now).task;
  const r1 = fb.completeTask(s, m.id, at(2027, 1, 29, 9));
  assert.equal(fb.ymd(new Date(r1.next.due)), '2027-02-28');
  const r2 = fb.completeTask(s, r1.next.id, at(2027, 2, 27, 9));
  assert.equal(fb.ymd(new Date(r2.next.due)), '2027-03-30');
  assert.equal(new Date(r2.next.due).getHours(), 17);

  const w = fb.addTask(s, { title: 'Weekly report', level: 'must', due: at(2026, 12, 4, 15), repeat: { n: 1, unit: 'week' } }, now).task;
  // Finished two weeks late: the next one is the first that is still ahead.
  const r3 = fb.completeTask(s, w.id, at(2026, 12, 19, 9));
  assert.deepEqual(new Date(r3.next.due), at(2026, 12, 25, 15));
});

test('undo of a recurring done removes the untouched next one', () => {
  const s = fresh();
  const t = fb.addTask(s, { title: 'r', level: 'must', due: at(2026, 12, 4, 15), repeat: { n: 1, unit: 'week' } }, MON).task;
  const r = fb.completeTask(s, t.id, MON);
  assert.equal(fb.buildView(s, MON).done.length, 1);
  assert.ok(fb.reopenTask(s, t.id, new Date(MON.getTime() + 1000)).ok);
  assert.equal(s.tasks.find((x) => x.id === r.next.id).status, 'dropped');
  assert.equal(t.status, 'open');
  assert.equal(fb.buildView(s, MON).burners.length, 1);
});

test('This week: weekend adds belong to the coming week, two rollovers force a decision', () => {
  const s = fresh();
  const a = fb.addTask(s, { title: 'weekend add', level: 'week' }, SUN).task;
  assert.equal(a.weekStart, '2026-11-30');
  const b = fb.addTask(s, { title: 'weekday add', level: 'week' }, at(2026, 12, 2, 9)).task;
  assert.equal(b.weekStart, '2026-11-30');
  assert.equal(fb.rollCount(a, at(2026, 12, 6, 23)), 0);
  assert.equal(fb.rollCount(a, at(2026, 12, 7, 6)), 1);
  assert.equal(fb.buildView(s, at(2026, 12, 9, 9)).attention.rolled.length, 0);
  const v = fb.buildView(s, at(2026, 12, 14, 9));
  assert.equal(v.attention.rolled.length, 2);
  // Shrinking it to a smaller step buys a fresh week.
  assert.ok(fb.shrinkTask(s, a.id, 'first step only', at(2026, 12, 14, 9)).ok);
  assert.equal(fb.buildView(s, at(2026, 12, 14, 10)).attention.rolled.length, 1);
});

test('queue: new items go to the bottom, stale ones surface on Friday, keep resets the clock', () => {
  const s = fresh();
  const start = at(2026, 10, 1, 9);
  const a = fb.addTask(s, { title: 'a' }, start).task;
  const b = fb.addTask(s, { title: 'b' }, start).task;
  const c = fb.addTask(s, { title: 'c' }, start).task;
  assert.deepEqual(fb.buildView(s, start).queue.map((t) => t.title), ['a', 'b', 'c']);
  fb.rerank(s, c.id, 'top', start);
  fb.rerank(s, a.id, 'down', start);
  assert.deepEqual(fb.buildView(s, start).queue.map((t) => t.title), ['c', 'b', 'a']);
  fb.rerank(s, a.id, 'up', start);
  fb.rerank(s, c.id, 'bottom', start);
  assert.deepEqual(fb.buildView(s, start).queue.map((t) => t.title), ['a', 'b', 'c']);

  const thu = at(2026, 11, 5, 9);
  const fri = at(2026, 11, 6, 9);
  assert.equal(fb.buildView(s, thu).attention.stale.length, 3);
  assert.equal(fb.buildView(s, thu).attention.count, 0, 'the queue stays silent until Friday');
  assert.equal(fb.buildView(s, fri).attention.count, 3);
  fb.keepTask(s, a.id, fri);
  fb.killTask(s, b.id, fri);
  const v = fb.buildView(s, fri);
  assert.equal(v.attention.stale.length, 1);
  assert.deepEqual(v.queue.map((t) => t.title), ['a', 'c']);
});

test('hand off, nudge, take back', () => {
  const s = fresh();
  const t = mustAt(s, 'Permit', at(2026, 12, 2, 10));
  assert.equal(fb.handOff(s, t.id, ' ', null, MON).error, 'who');
  assert.ok(fb.handOff(s, t.id, 'State DOT', null, MON).ok);
  assert.equal(t.level, 'waiting');
  assert.equal(t.from, 'must');
  assert.equal(t.checkBack, '2026-12-03');
  let v = fb.buildView(s, MON);
  assert.equal(v.burners.length, 0);
  assert.equal(v.attention.checkBacks.length, 0);
  v = fb.buildView(s, at(2026, 12, 3, 8));
  assert.equal(v.attention.checkBacks.length, 1);
  assert.equal(fb.nudge(s, t.id, '2026-12-03', at(2026, 12, 3, 8)).error, 'date');
  assert.ok(fb.nudge(s, t.id, '2026-12-08', at(2026, 12, 3, 8)).ok);
  assert.equal(t.nudges, 1);
  assert.equal(fb.placeTask(s, t.id, 'must', { due: at(2026, 12, 1, 8) }, at(2026, 12, 3, 8)).error, 'past');
  assert.ok(fb.placeTask(s, t.id, 'must', { due: at(2026, 12, 9, 8) }, at(2026, 12, 3, 8)).ok);
  assert.equal(t.who, '');
  assert.equal(fb.buildView(s, at(2026, 12, 3, 8)).burners.length, 1);
});

test('drop a level walks Must, This week, Queue, gone', () => {
  const s = fresh();
  fb.addTask(s, { title: 'existing' }, MON);
  const t = mustAt(s, 'x', at(2026, 12, 2, 10));
  fb.dropLevel(s, t.id, MON);
  assert.equal(t.level, 'week');
  assert.equal(t.weekStart, '2026-11-30');
  fb.dropLevel(s, t.id, MON);
  assert.equal(t.level, 'queue');
  assert.equal(fb.buildView(s, MON).queue[0].id, t.id, 'a demoted item lands on top of the queue');
  fb.dropLevel(s, t.id, MON);
  assert.equal(t.status, 'dropped');
});

test('merge: newest edit of each task wins, in both directions', () => {
  const base = fresh();
  const a = fb.addTask(base, { title: 'a' }, MON).task;
  const b = fb.addTask(base, { title: 'b' }, MON).task;
  const clone = () => fb.normalize(JSON.parse(fb.serialize(base)));
  const phone = clone();
  const cloud = clone();
  const t1 = new Date(MON.getTime() + 60000);
  const t2 = new Date(MON.getTime() + 120000);
  fb.editTask(phone, a.id, { title: 'a from phone' }, t2);
  fb.editTask(cloud, a.id, { title: 'a from cloud' }, t1);
  fb.completeTask(cloud, b.id, t2);
  fb.addTask(phone, { title: 'new on phone' }, t1);
  fb.addTask(cloud, { title: 'new in cloud' }, t1);
  fb.setSettings(cloud, { mustCap: 4 }, t1);

  const m = fb.merge(phone, cloud);
  assert.ok(m.pushNeeded && m.pullChanged);
  const title = (id) => m.state.tasks.find((t) => t.id === id);
  assert.equal(title(a.id).title, 'a from phone');
  assert.equal(title(b.id).status, 'done');
  assert.equal(m.state.tasks.length, 4);
  assert.equal(m.state.settings.mustCap, 4);

  const again = fb.merge(m.state, m.state);
  assert.equal(again.pushNeeded, false);
  assert.equal(again.pullChanged, false);
  assert.equal(fb.merge(phone, null).pushNeeded, true);
});

test('the file format round trips and keeps one task per line', () => {
  const s = fresh();
  mustAt(s, 'Quote "this" and that’s it', at(2026, 12, 2, 10));
  fb.addTask(s, { title: 'b', project: 'BR-12(3)' }, MON);
  const text = fb.serialize(s);
  const back = fb.normalize(JSON.parse(text));
  assert.deepEqual(back, s);
  assert.equal(text.split('\n').filter((l) => l.startsWith('{"id"')).length, 2);
  assert.equal(fb.serialize(back), text);
  assert.deepEqual(fb.normalize(JSON.parse(fb.serialize(fb.emptyState()))), fb.emptyState());
  // Junk in, safe defaults out.
  const odd = fb.normalize({ tasks: [{ id: 'x', title: 'k', level: 'nope' }, null, { title: 'no id' }, { id: 'x' }] });
  assert.equal(odd.tasks.length, 1);
  assert.equal(odd.tasks[0].level, 'queue');
});

test('undo puts things back the way they were', () => {
  const s = fresh();
  const t = mustAt(s, 'x', at(2026, 12, 2, 10));
  const snap = fb.snapshot(s, [t.id]);
  fb.dropLevel(s, t.id, MON);
  fb.restore(s, snap, [], new Date(MON.getTime() + 5000));
  const back = s.tasks.find((x) => x.id === t.id);
  assert.equal(back.level, 'must');
  assert.equal(back.updatedAt, fb.iso(new Date(MON.getTime() + 5000)), 'the restored copy is the newest edit, so it wins the next sync');
  assert.equal(fb.buildView(s, MON).burners.length, 1);
});

test('wording helpers', () => {
  assert.equal(fb.fmtDue(fb.iso(at(2026, 11, 30, 14, 30)), MON), 'Today 2:30 pm');
  assert.equal(fb.fmtDue(fb.iso(at(2026, 12, 1, 0, 5)), MON), 'Tomorrow 12:05 am');
  assert.equal(fb.fmtDue(fb.iso(at(2026, 12, 4, 12, 0)), MON), 'Fri 12:00 pm');
  assert.equal(fb.fmtDue(fb.iso(at(2026, 12, 31, 17, 0)), MON), 'Thu Dec 31 5:00 pm');
  assert.equal(fb.fmtDue(fb.iso(at(2027, 1, 30, 17, 0)), MON), 'Sat Jan 30, 2027 5:00 pm');
  assert.equal(fb.fmtRel(fb.iso(at(2026, 11, 30, 9, 40)), MON), 'in 40 min');
  assert.equal(fb.fmtRel(fb.iso(at(2026, 11, 30, 12, 0)), MON), 'in 3 h');
  assert.equal(fb.fmtRel(fb.iso(at(2026, 12, 3, 9, 0)), MON), 'in 3 d');
  assert.equal(fb.fmtRel(fb.iso(at(2026, 11, 30, 7, 0)), MON), '2 h overdue');
  assert.equal(fb.repeatLabel({ n: 3, unit: 'month' }), 'Quarterly');
  assert.equal(fb.times(1), 'once');
  assert.equal(fb.times(3), '3 times');
});

test('recurrence is worked out in the home time zone, wherever the device is', () => {
  // 5:00 pm Central on Dec 31, quarterly, anchored to the 31st. Daylight time shifts the UTC hour.
  const tz = 'America/Chicago';
  const repeat = { n: 3, unit: 'month', day: 31 };
  const chain = ['2026-12-31T23:00:00.000Z'];
  for (let i = 0; i < 4; i++) chain.push(fb.nextDue(chain[chain.length - 1], repeat, tz));
  assert.deepEqual(chain.slice(1), ['2027-03-31T22:00:00.000Z', '2027-06-30T22:00:00.000Z', '2027-09-30T22:00:00.000Z', '2027-12-31T23:00:00.000Z']);
  assert.equal(fb.nextDue('2027-01-10T23:00:00.000Z', { n: 1, unit: 'month', day: 10 }, tz), '2027-02-10T23:00:00.000Z');
  assert.equal(fb.nextDue('2027-03-12T23:00:00.000Z', { n: 1, unit: 'week' }, tz), '2027-03-19T22:00:00.000Z');
  assert.deepEqual(fb.zoneParts(new Date('2026-12-31T23:00:00.000Z'), tz), { y: 2026, m: 12, d: 31, hh: 17, mm: 0 });
  assert.equal(fb.zoneToDate(2027, 3, 14, 2, 30, tz).toISOString(), '2027-03-14T08:30:00.000Z', 'a time skipped by daylight saving still lands on a real instant');
  // A Must created through the app gets its anchor day in the home zone.
  const s = fb.emptyState();
  const now = new Date('2026-12-01T15:00:00.000Z');
  const t = fb.addTask(s, { title: 'x', level: 'must', due: '2026-12-31T23:00:00.000Z', repeat: { n: 3, unit: 'month' } }, now).task;
  assert.equal(t.repeat.day, 31);
  assert.equal(fb.completeTask(s, t.id, now).next.due, '2027-03-31T22:00:00.000Z');
});

test('what a new time would cost is known before it is saved', () => {
  const s = fresh();
  const t = mustAt(s, 'x', at(2026, 12, 1, 10));
  const soon = new Date(MON.getTime() + 60000);
  const later = at(2026, 11, 30, 12);
  assert.deepEqual(fb.moveCost(t, at(2026, 12, 1, 11), soon), { counts: false, fresh: true, needsReason: false });
  assert.deepEqual(fb.moveCost(t, at(2026, 12, 1, 11), later), { counts: true, fresh: false, needsReason: false });
  assert.deepEqual(fb.moveCost(t, at(2026, 12, 1, 9), later), { counts: false, fresh: false, needsReason: false });
  assert.deepEqual(fb.moveCost(t, t.due, later), { counts: false, fresh: false, needsReason: false }, 'the same time costs nothing');
  t.moves = fb.MOVE_LIMIT;
  assert.equal(fb.moveCost(t, at(2026, 12, 2, 10), later).needsReason, true);
  assert.equal(fb.moveCost(t, at(2026, 12, 1, 9), later).needsReason, false);
  // The move itself goes by the same answer.
  assert.equal(fb.moveMust(s, t.id, at(2026, 12, 2, 10), {}, later).error, 'blocker');
  assert.equal(fb.moveMust(s, t.id, at(2026, 12, 1, 9), {}, later).counted, false);
});

test('a monthly repeat keeps its day through moves and edits, and follows a fix', () => {
  const s = fresh();
  const now = at(2026, 12, 1, 9);
  const add = (title) => fb.addTask(s, { title, level: 'must', due: at(2026, 12, 10, 17), repeat: fb.REPEAT_CHOICES.find((c) => c.key === 'month').repeat }, now).task;
  // Fixing the date in the first minutes moves the day the repeat follows.
  const a = add('Fixed right away');
  assert.equal(a.repeat.day, 10);
  assert.ok(fb.moveMust(s, a.id, at(2026, 12, 12, 17), {}, new Date(now.getTime() + 60000)).ok);
  assert.deepEqual(a.repeat, { n: 1, unit: 'month', day: 12 });
  assert.equal(a.moves, 0);
  // A later move is a postponement: this one runs late, the series stays put.
  const b = add('Pushed back once');
  const later = at(2026, 12, 2, 9);
  assert.ok(fb.moveMust(s, b.id, at(2026, 12, 12, 17), {}, later).counted);
  assert.equal(b.repeat.day, 10);
  assert.deepEqual(new Date(fb.completeTask(s, b.id, at(2026, 12, 12, 9)).next.due), at(2027, 1, 10, 17));
  // An edit that does not mention the repeat leaves it alone.
  const c = add('Edited later');
  fb.moveMust(s, c.id, at(2026, 12, 12, 17), {}, later);
  fb.editTask(s, c.id, { title: 'Edited later, typo fixed', notes: 'n' }, later);
  assert.equal(c.repeat.day, 10);
  // An edit can name the day, or leave it out so the repeat follows the due date.
  fb.editTask(s, c.id, { repeat: { n: 3, unit: 'month', day: 10 } }, later);
  assert.deepEqual(c.repeat, { n: 3, unit: 'month', day: 10 });
  fb.editTask(s, c.id, { repeat: { n: 1, unit: 'month' } }, later);
  assert.deepEqual(c.repeat, { n: 1, unit: 'month', day: 12 });
  fb.editTask(s, c.id, { repeat: { n: 1, unit: 'week' } }, later);
  assert.deepEqual(c.repeat, { n: 1, unit: 'week' });
  fb.editTask(s, c.id, { repeat: null }, later);
  assert.equal(c.repeat, null);
  // Building rules from the choices never changes the choices.
  assert.deepEqual(fb.REPEAT_CHOICES.find((x) => x.key === 'month').repeat, { n: 1, unit: 'month' });
  // The next one of a series is brand new as well, but its day belongs to the series: moving it
  // in its first minutes is free and leaves the day alone.
  const d = add('Series');
  const doneAt = at(2026, 12, 9, 9);
  const next = fb.completeTask(s, d.id, doneAt).next;
  assert.deepEqual(new Date(next.due), at(2027, 1, 10, 17));
  const soon = new Date(doneAt.getTime() + 60000);
  assert.equal(fb.fixesRepeat(s, next, soon), false);
  const r = fb.moveMust(s, next.id, at(2027, 1, 12, 17), {}, soon);
  assert.ok(r.ok && !r.counted);
  assert.equal(next.repeat.day, 10);
  assert.equal(fb.fixesRepeat(s, a, new Date(now.getTime() + 60000)), true);
  assert.equal(fb.fixesRepeat(s, a, later), false);
});

test('repeat rules for the choices, and the next occurrence that is still ahead', () => {
  const tz = 'America/Chicago';
  assert.equal(fb.repeatRule('', '2026-12-31T23:00:00.000Z', tz), null);
  assert.deepEqual(fb.repeatRule('week', '2026-12-31T23:00:00.000Z', tz), { n: 1, unit: 'week' });
  assert.deepEqual(fb.repeatRule('quarter', '2026-12-31T23:00:00.000Z', tz), { n: 3, unit: 'month', day: 31 });
  // 11:30 pm Central on the 10th is already the 11th in UTC: the day is read in the home zone.
  assert.deepEqual(fb.repeatRule('month', '2027-01-11T05:30:00.000Z', tz), { n: 1, unit: 'month', day: 10 });
  assert.deepEqual(fb.repeatRule('month', '2027-01-12T23:00:00.000Z', tz, 10), { n: 1, unit: 'month', day: 10 });
  assert.equal(fb.zoneDay('2027-01-11T05:30:00.000Z', tz), 10);
  assert.ok(fb.sameRepeat(null, null) && fb.sameRepeat({ n: 1, unit: 'month', day: 10 }, { unit: 'month', day: 10 }));
  assert.ok(!fb.sameRepeat({ n: 1, unit: 'month', day: 10 }, { n: 1, unit: 'month', day: 12 }) && !fb.sameRepeat(null, { n: 1, unit: 'week' }));
  // The next occurrence skips the ones already missed.
  assert.equal(fb.nextAfter('2026-12-04T21:00:00.000Z', { n: 1, unit: 'week' }, tz, new Date('2026-12-19T15:00:00.000Z')), '2026-12-25T21:00:00.000Z');
  assert.equal(fb.nextAfter('2027-01-12T23:00:00.000Z', { n: 3, unit: 'month', day: 10 }, tz, new Date('2026-12-09T15:00:00.000Z')), '2027-04-10T22:00:00.000Z');
  assert.deepEqual([1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 30, 31].map(fb.ordinal), ['1st', '2nd', '3rd', '4th', '11th', '12th', '13th', '21st', '22nd', '23rd', '30th', '31st']);
});

test('the offline worker and the app agree on the version', async () => {
  const { readFile } = await import('node:fs/promises');
  const sw = await readFile(new URL('../sw.js', import.meta.url), 'utf8');
  assert.equal(/const VERSION = '([^']+)'/.exec(sw)[1], fb.VERSION);
  // Every file the worker saves for offline use really exists.
  const shell = [...sw.matchAll(/^\s+'([^']+)',$/gm)].map((m) => m[1]).filter((p) => p !== './');
  assert.ok(shell.length >= 12);
  for (const path of shell) await readFile(new URL(`../${path}`, import.meta.url));
});
