'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('node:fs');
const G = require('../../src/chairframe/static/family/guess.js');
const copy = (x) => JSON.parse(JSON.stringify(x));

/* What the server made of the same edits (tests/test_family_js.py): only what the pages show. */
const some = (o, ks) => ks.split(' ').reduce((r, k) => { r[k] = o[k]; return r; }, {});
const by = (a, f) => a.map(f).sort((x, y) => (JSON.stringify(x) < JSON.stringify(y) ? -1 : 1));
function shown(v) {
  return {
    events: by(v.events, (e) => some(e, 'id event date repeats changed title start end all_day people location unsure')),
    chores: v.chores.map((c) => some(c, 'key title person days stars who done every turns part')),
    people: v.people.map((p) => some(p, 'key name color child stars birthday')), rewards: by(v.rewards, (r) => some(r, 'key title cost person')),
    lists: v.lists.map((l) => ({ key: l.key, title: l.title, items: l.items.map((i) => some(i, 'key text done person due shelf')) })),
    meals: v.meals, recipes: v.recipes, messages: by(v.messages, (m) => some(m, 'key text person until')), countdowns: by(v.countdowns, (c) => some(c, 'date event title days people unsure')), // two on one date: the page need not know which is first
    birthdays: Object.keys(v.days).filter((d) => v.days[d].birthdays).sort().map((d) => [d, v.days[d].birthdays])
  };
}
/* Who is gone is no one: the server leaves them out, the pages when they draw. */
function here(v) {
  const some = (l) => (l || []).filter((p) => v.people.some((q) => q.key === p)), one = (x) => { if (x.person) x.person = some([x.person])[0] || ''; };
  v.events.concat(v.countdowns).forEach((e) => { e.people = some(e.people); });
  v.chores.forEach((c) => { c.turns = some(c.turns); one(c); });
  [v.rewards, v.messages].concat(v.lists.map((l) => l.items)).forEach((l) => l.forEach(one));
  return shown(v);
}
/* What the page is not sure of is shown so (`unsure`), and never left out: that is not held against it. */
let sure = 0, unsure = 0;
function certain(got, want, name) {
  const out = [Object.assign({}, got), Object.assign({}, want)];
  for (const [k, id] of [['events', 'id'], ['countdowns', 'event']]) {
    const not = got[k].filter((e) => e.unsure).map((e) => e[id]);
    out.forEach((v) => { v[k] = v[k].filter((e) => not.indexOf(e[id]) < 0); });
    sure += out[0][k].length;
    unsure += not.length;
  }
  return out;
}
const cases = process.env.GUESS_CASES ? JSON.parse(fs.readFileSync(process.env.GUESS_CASES, 'utf8')) : [];
for (const c of cases) test('as the server: ' + c.name, () => {
  const v = copy(c.before), memo = {}, few = !c.kind;
  c.ops.forEach((op, i) => { op.id = 'o' + i; });
  for (const op of c.ops) G.apply(v, copy(op), memo);
  const [got, want] = certain(here(copy(v)), here(c.after));
  assert.deepEqual(got, want, JSON.stringify(c.ops));
  if (few) assert.ok(!v.events.some((e) => e.unsure), 'all of this is known');
  const again = copy(c.before); // the whole outbox is laid on each new view
  for (const op of c.ops) G.apply(again, copy(op), memo);
  assert.deepEqual(shown(again), shown(v));
  if (c.ops.slice(0, c.half).some((o) => o.coll === 'people' && o.delete)) return; // the server has left them out by then; should they come back, it knows what was theirs
  const late = copy(c.middle); // the server came back after half of them, and went away again
  for (const op of c.ops.slice(c.half)) G.apply(late, copy(op), memo);
  assert.deepEqual(...certain(here(late), here(c.after)));
});
if (cases.length > 100) test('the page is sure of nearly all of it', () => { console.log('# sure of ' + sure + ', not of ' + unsure); assert.ok(unsure < sure / 10, unsure + ' of ' + (sure + unsure)); });

const view = () => ({ from: '2026-12-28', to: '2027-01-04', today: '2026-12-30', settings: { week_start: 0 }, people: [{ key: 'p', name: 'P', stars: 5 }], events: [], chores: [], rewards: [], meals: {}, lists: [{ key: 'l', title: 'L', items: [] }], days: {} });
test('three taps on a reward for all the stars leave none, not less, once the page asks for them', () => {
  const v = view(), memo = {};
  G.apply(v, { coll: 'spent', key: 's', set: { person: 'p', cost: 5 } }, memo);
  assert.equal(v.people[0].stars, 0);
  const next = view();
  next.people[0].stars = 0; // the server knows of it by now
  G.apply(next, { coll: 'spent', key: 's', delete: true }, memo);
  assert.equal(next.people[0].stars, 5);
});
test('unticking a chore takes back the stars it gave, not those it gives now', () => {
  const v = view();
  v.people[0].stars = 2;
  v.chores = [{ key: 'c', title: 'C', stars: 5, days: [], who: {}, done: { '2026-12-28': 'p' }, gave: { '2026-12-28': 2 } }];
  G.apply(v, { coll: 'done', key: 'c@2026-12-28', delete: true }, {});
  assert.equal(v.people[0].stars, 0);
});
test('a date that a series gave away, had again and lost once more is not that of the other event', () => {
  const v = view(), memo = {};
  const ops = [
    { set: { title: 'Run', start: '2026-12-28T17:00', end: '2026-12-28T18:00', rrule: 'FREQ=DAILY;COUNT=6' } },
    { split: '2026-12-30', to: 'n', set: { title: 'Swim' } }, { set: { rrule: 'FREQ=DAILY;COUNT=5' } }, { set: { rrule: 'FREQ=DAILY;COUNT=2' } }
  ];
  ops.forEach((o, i) => G.apply(v, Object.assign({ id: 'o' + i, coll: 'events', key: 'e' }, o), memo));
  const was = JSON.stringify(v.events);
  assert.match(was, /Swim/);
  G.apply(v, { id: 'p', coll: 'overrides', key: 'e@2026-12-31', set: { title: 'Race' } }, memo);
  assert.doesNotMatch(JSON.stringify(v.events), /Race/);
});
test('an edit the page does not know what to make of does no harm', () => {
  for (const op of [{ coll: 'pets', key: 'x', set: { a: 1 } }, { coll: 'events', key: 'gone', set: { title: 'x' } }, { coll: 'events', key: 'gone', split: '2026-12-30', to: 'y', set: {} }, { coll: 'done', key: 'no@2026-12-30', set: { person: 'p' } }, { coll: 'items', key: 'i', set: { list: 'none', text: 'x' } }, { coll: 'overrides', key: 'e@2026-12-30', set: { title: 'x' } }, { coll: 'chores', key: 'c', delete: true }]) {
    const v = view(), was = JSON.stringify(v.people);
    G.apply(v, op, {});
    assert.equal(v.events.length + v.chores.length, 0);
    assert.equal(JSON.stringify(v.people), was);
  }
});
test('a rule the pages cannot make shows its first date only, and long ago takes no time', () => {
  assert.deepEqual(G.dates('2026-12-30T10:00', 'FREQ=MONTHLY;BYDAY=-1WE', '2026-12-28', '2027-01-04'), ['2026-12-30']);
  assert.deepEqual(G.dates('1950-01-02', 'FREQ=WEEKLY;INTERVAL=2;BYDAY=MO', '2026-12-28', '2027-01-11').length, 1);
  const t = Date.now();
  for (let i = 0; i < 50; i++) G.dates('1900-01-01', 'FREQ=DAILY;INTERVAL=3', '2026-12-28', '2027-01-04');
  assert.ok(Date.now() - t < 500);
});
