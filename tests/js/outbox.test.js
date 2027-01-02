'use strict';
const test = require('node:test'), assert = require('node:assert');
const O = require('../../src/chairframe/static/family/outbox.js');
let n = 0;
const id = () => 'id' + ++n;
function disk(room = Infinity) { // localStorage, with so many characters of room
  const m = new Map(), used = () => [...m].reduce((s, [k, v]) => s + k.length + v.length, 0);
  return { m, room, get length() { return m.size; }, key: (i) => [...m.keys()][i] ?? null, getItem: (k) => (m.has(k) ? m.get(k) : null), removeItem: (k) => { m.delete(k); },
    setItem(k, v) { const was = m.has(k) ? k.length + m.get(k).length : 0; if (used() - was + k.length + v.length > this.room) throw new Error('QuotaExceededError'); m.set(k, '' + v); } };
}
const op = (text, more) => ({ coll: 'items', key: 'k-' + text, set: { text }, ...more });
const texts = (ops) => ops.map((o) => o.set.text);

test('two tabs: both edits stay, in order, and either tab sends them all', () => {
  const d = disk(), a = O.make(d, id), b = O.make(d, id);
  a.add(op('1')); b.add(op('2')); a.add(op('3'));
  assert.deepEqual(texts(a.all()), ['1', '2', '3']);
  assert.deepEqual(texts(b.all()), ['1', '2', '3']);
  b.settle(b.batch(2), b.batch(2).map((o) => ({ id: o.id, rev: 5 })));
  assert.deepEqual(texts(a.all()), ['3']);
  assert.deepEqual(texts(O.make(d, id).all()), ['3']); // both closed, and opened again
});
test('an edit leaves only with an answer for that very edit', () => {
  const b = O.make(disk(), id);
  ['1', '2', '3', '4'].forEach((t) => b.add(op(t)));
  const x = b.all(), r = b.settle(x, [{ id: x[0].id, rev: 3 }, { id: 'other', rev: 3 }, { id: x[2].id, error: 'text: is too long' }, null, { id: x[3].id }]);
  assert.deepEqual([texts(r.done), r.refused.map((y) => [y.op.set.text, y.error])], [['1'], [['3', 'text: is too long']]]);
  assert.deepEqual(texts(b.all()), ['2', '4']);
  assert.equal(b.refused()[0].op.set.text, '3');
  b.forget(x[2].id);
  assert.deepEqual(b.refused(), []);
});
test('what an answer means', () => {
  const v = (s, r) => O.verdict(s, r);
  assert.equal(v(200, { results: [] }), 'answers');
  assert.equal(v(401), 'door');
  for (const s of [400, 413, 422]) assert.equal(v(s, { detail: '' }), 'split');
  for (const s of [0, 200, 204, 302, 403, 404, 405, 408, 409, 429, 500, 502, 503]) assert.equal(v(s, null), 'wait', s); // 200 from a hotel's login page too
});
test('no room: the edit is in memory, counted, and written down when there is room again', () => {
  const d = disk(200);
  d.setItem('photos', 'x'.repeat(190));
  const b = O.make(d, id, null);
  b.add(op('kept'));
  assert.equal(b.loose(), 1);
  assert.deepEqual(texts(b.all()), ['kept']);
  d.room = 1000;
  assert.equal(b.loose(), 0);
  assert.deepEqual(texts(O.make(d, id).all()), ['kept']);
});
test('no room, but something that can be fetched again: that goes first', () => {
  const d = disk(300);
  d.setItem('family.view', 'x'.repeat(280));
  const b = O.make(d, id, () => d.removeItem('family.view'));
  b.add(op('kept'));
  assert.equal(b.loose(), 0);
});
test('storage blocked altogether', () => {
  const b = O.make(null, id);
  b.add(op('1')); b.add(op('2'));
  assert.deepEqual([texts(b.all()), b.loose()], [['1', '2'], 2]);
  const x = b.all();
  b.settle(x, [{ id: x[0].id, rev: 1 }]);
  assert.deepEqual([texts(b.all()), b.loose()], [['2'], 1]);
});
test('edits from the version before are taken over', () => {
  const d = disk();
  d.setItem('family.outbox', JSON.stringify([op('a', { id: 'A' }), op('b', { id: 'B' })]));
  const b = O.make(d, id);
  assert.deepEqual(b.all().map((o) => o.id), ['A', 'B']);
  assert.equal(d.getItem('family.outbox'), null);
  O.make(d, id);
  assert.equal(b.all().length, 2);
});
test('one that is set aside holds back what touches the same record, and nothing else', () => {
  const b = O.make(disk(), id);
  b.add(op('big')); b.add(op('x')); b.add({ coll: 'items', key: 'k-big', set: { text: 'after' } });
  const big = b.all()[0].id;
  assert.deepEqual(texts(b.batch(50, (o) => o.id === big)), ['x']);
  assert.equal(b.batch(2).length, 2);
});
test('rubbish under our names does not stop the others', () => {
  const d = disk();
  d.setItem('family.op.000000000009.zz', '{"half');
  d.setItem('family.op.x', '3');
  const b = O.make(d, id);
  b.add(op('fine'));
  assert.deepEqual(texts(b.all()), ['fine']);
});
