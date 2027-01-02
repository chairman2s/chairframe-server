'use strict';
const test = require('node:test'), assert = require('node:assert');
const L = require('../../src/chairframe/static/family/limits.js');
const x = (n) => 'x'.repeat(n);
test('the field and the line that is too long', () => {
  assert.equal(L.check('meals', { title: 'Soup', shopping: ['Leek', x(300)] }), null);
  assert.deepEqual(L.check('meals', { title: 'Soup', shopping: ['Leek', x(301)] }), { field: 'shopping', why: 'too_long', n: 300, line: 2 });
  assert.deepEqual(L.check('meals', { shopping: Array(201).fill('a') }), { field: 'shopping', why: 'list', n: 200 });
  assert.deepEqual(L.check('messages', { text: x(281) }), { field: 'text', why: 'too_long', n: 280 });
  assert.equal(L.check('messages', { text: '😀'.repeat(280) }), null); // the server counts a smiley as one
  assert.equal(L.check('done', { person: 'p' }), null);
});
const read = (coll, set, code, args, error) => L.read({ op: { coll, set }, code, args, error });
test('why the server refused, by its code', () => {
  const r = read('meals', { shopping: ['a', x(301)] }, 'too_long', { field: 'shopping', max: 300 }, 'shopping: is too long');
  assert.deepEqual([r.field, r.why, r.n, r.line], ['shopping', 'too_long', 300, 2]);
  assert.deepEqual([read('settings', {}, 'range', { field: 'place.lat', min: -90, max: 90 }).field], ['place']);
  const old = read('items', { text: 'x' }, '', {}, 'key: not a key'); // kept from before there were codes
  assert.deepEqual([old.field, old.why, old.text], ['', '', 'key: not a key']);
  assert.equal(L.read({}).why, '');
});
const v = { today: '2026-12-30', settings: { tz: 'Europe/Oslo' }, lists: [{ key: 'l' }], events: [{ event: 'e', date: '2026-12-28', title: 'Club', start: '2026-12-28T18:00', end: '2026-12-28T19:30', all_day: false, people: ['p'], location: 'Hall', notes: '' }] };
const anew = (code, op) => L.remake({ code, op }, v, 'new');
test('what was written about something that is gone can be saved as something new', () => {
  let r = anew('no_date', { coll: 'overrides', key: 'e@2026-12-30', set: { notes: 'Bring shoes' } }).op; // the event is there, on other days
  assert.deepEqual([r.coll, r.key, r.set.title, r.set.start, r.set.end, r.set.notes, r.set.tz], ['events', 'new', 'Club', '2026-12-30T18:00', '2026-12-30T19:30', 'Bring shoes', 'Europe/Oslo']);
  r = anew('gone', { coll: 'overrides', key: 'no@2026-12-31', set: { notes: 'Bring shoes' } });
  assert.deepEqual([r.op.set.title, r.op.set.start, r.op.set.all_day, r.need], ['', '2026-12-31', true, ['title', 'start']]);
  r = anew('gone', { coll: 'events', key: 'no', split: '2027-01-02', to: 'z', set: { title: 'Choir', start: '2027-01-02T10:00', end: '2027-01-02T11:00', rrule: 'FREQ=DAILY' } }).op;
  assert.deepEqual([r.split, r.to, r.set.rrule, r.set.start], [undefined, undefined, 'FREQ=DAILY', '2027-01-02T10:00']);
  r = anew('gone', { coll: 'meals', key: '2026-12-30', set: { recipe: 'soup', shopping: ['Leek'] } });
  assert.deepEqual([r.op.set, r.op.key, r.need], [{ shopping: ['Leek'], title: '' }, '2026-12-30', ['title']]);
  assert.equal(anew('missing', { coll: 'items', key: 'i', set: { text: 'Milk' } }).op.set.list, 'l');
  for (const [c, o] of [['too_long', { coll: 'events', key: 'e', set: { title: 'x' } }], ['gone', { coll: 'done', key: 'c@2026-12-30', set: { person: 'p' } }], ['gone', { coll: 'events', key: 'e', delete: true }]]) assert.equal(anew(c, o), null);
});
