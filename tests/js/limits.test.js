'use strict';
const test = require('node:test'), assert = require('node:assert');
const L = require('../../src/chairframe/static/family/limits.js');
const x = (n) => 'x'.repeat(n);
test('the field and the line that is too long', () => {
  assert.equal(L.check('meals', { title: 'Soup', shopping: ['Leek', x(300)] }), null);
  assert.deepEqual(L.check('meals', { title: 'Soup', shopping: ['Leek', x(301)] }), { field: 'shopping', why: 'long', n: 300, line: 2 });
  assert.deepEqual(L.check('meals', { shopping: Array(201).fill('a') }), { field: 'shopping', why: 'many', n: 200 });
  assert.deepEqual(L.check('messages', { text: x(281) }), { field: 'text', why: 'long', n: 280 });
  assert.equal(L.check('messages', { text: '😀'.repeat(280) }), null); // the server counts a smiley as one
  assert.equal(L.check('done', { person: 'p' }), null);
});
test("the server's words", () => {
  assert.deepEqual(L.parse('meals', { shopping: ['a', x(301)] }, 'shopping: is too long'), { field: 'shopping', why: 'long', n: 300, line: 2 });
  const p = (c, s, e) => { const r = L.parse(c, s, e); return [r.field, r.why]; };
  assert.deepEqual(p('events', { end: 'x' }, 'end: is before the start'), ['end', 'before']);
  assert.deepEqual(p('events', { start: 'x' }, 'start: is not a date'), ['start', 'date']);
  assert.deepEqual(p('events', { title: 'x' }, 'start: is missing'), ['start', 'empty']);
  assert.deepEqual(p('items', { text: 'x' }, 'key: not a key'), ['', '']);
  assert.equal(L.parse('items', { text: 'x' }, 'key: not a key').text, 'key: not a key');
  assert.deepEqual([L.parse('recipes', { servings: 0 }, 'servings: is not a whole number from 1 to 1000').n], [1]);
  assert.deepEqual(p('items', undefined, undefined), ['', '']);
});
