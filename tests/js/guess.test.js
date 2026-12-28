'use strict';
const test = require('node:test'), assert = require('node:assert'), fs = require('node:fs');
const G = require('../../src/chairframe/static/family/guess.js');
const copy = (x) => JSON.parse(JSON.stringify(x));

/* What the server made of the same edits (tests/test_family_js.py): only what the pages show. */
const some = (o, ks) => ks.split(' ').reduce((r, k) => { r[k] = o[k]; return r; }, {});
const by = (a, f) => a.map(f).sort((x, y) => (JSON.stringify(x) < JSON.stringify(y) ? -1 : 1));
function shown(v) {
  return {
    events: by(v.events, (e) => some(e, 'id event date repeats title start end all_day people location')),
    chores: v.chores.map((c) => some(c, 'key title person days stars who done every turns part')),
    people: v.people.map((p) => some(p, 'key name color child stars birthday')), rewards: by(v.rewards, (r) => some(r, 'key title cost person')),
    lists: v.lists.map((l) => ({ key: l.key, title: l.title, items: l.items.map((i) => some(i, 'key text done person due shelf')) })),
    meals: v.meals, recipes: v.recipes, messages: by(v.messages, (m) => some(m, 'key text person until')), countdowns: v.countdowns,
    birthdays: Object.keys(v.days).filter((d) => v.days[d].birthdays).sort().map((d) => [d, v.days[d].birthdays])
  };
}
const cases = process.env.GUESS_CASES ? JSON.parse(fs.readFileSync(process.env.GUESS_CASES, 'utf8')) : [];
for (const c of cases) test('as the server: ' + c.name, () => {
  const v = copy(c.before);
  for (const op of c.ops) G.apply(v, copy(op), c.memo || (c.memo = {}));
  const got = shown(v), want = shown(c.after);
  if (c.ops.some((o) => o.coll === 'people' && o.delete)) for (const x of [got, want]) { x.chores.forEach((y) => { delete y.turns; delete y.person; }); x.events.forEach((e) => { delete e.people; }); } // the pages leave out who is gone
  assert.deepEqual(got, want, JSON.stringify(c.ops));
  const again = copy(c.before); // the whole outbox is laid on each new view
  for (const op of c.ops) G.apply(again, copy(op), c.memo);
  assert.deepEqual(shown(again), shown(v));
});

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
