'use strict';
const test = require('node:test'), assert = require('node:assert');
const C = require('../../src/chairframe/static/family/clock.js');
const at = (s) => Date.parse(s), OSLO = 'Europe/Oslo', H = 3600000;
function device(wall) { const d = { mono: 1000, wall: at(wall) }; d.c = C.make(() => d.mono, () => d.wall); d.pass = (ms) => { d.mono += ms; d.wall += ms; }; return d; }

test('right on both sides of summer time, without an answer in between', () => {
  const d = device('2020-01-01T00:00:00Z'); // the tablet's own clock is years wrong
  d.c.note(at('2027-03-28T00:50:00Z'));
  assert.equal(C.local(d.c.epoch(), OSLO), '2027-03-28T01:50');
  d.pass(8.5 * H);
  assert.equal(C.local(d.c.epoch(), OSLO), '2027-03-28T11:20');
  d.c.note(at('2027-10-31T00:50:00Z'));
  assert.equal(C.local(d.c.epoch(), OSLO), '2027-10-31T02:50');
  d.pass(8.5 * H);
  assert.equal(C.local(d.c.epoch(), OSLO), '2027-10-31T10:20');
  assert.equal(d.c.jumped(), false);
});
test('a clock put right, either way, changes nothing here, but is a reason to ask', () => {
  for (const off of [-9 * 24 * H, 9 * 24 * H]) {
    const d = device('2026-12-28T12:00:00Z');
    d.c.note(at('2026-12-28T12:00:00Z'));
    d.wall += off;
    d.pass(60000);
    assert.equal(d.c.jumped(), true);
    assert.equal(d.c.jumped(), false);
    assert.equal(d.c.epoch(), at('2026-12-28T12:01:00Z'));
  }
});
test('a phone that slept goes by its own clock until it hears from the server', () => {
  const d = device('2026-12-28T12:00:00Z');
  d.c.note(at('2026-12-28T12:00:00Z'));
  d.c.away();
  d.wall += 5 * H; // the counting stood still
  assert.equal(d.c.jumped(), true);
  assert.equal(d.c.epoch(), at('2026-12-28T17:00:00Z'));
  d.c.away();
  d.wall -= 5 * H; // nobody sleeps backwards
  d.c.jumped();
  assert.equal(d.c.epoch(), at('2026-12-28T17:00:00Z'));
});
test('midnight, new year and zones', () => {
  assert.equal(C.local(at('2026-12-31T23:00:00Z'), OSLO), '2027-01-01T00:00');
  assert.equal(C.local(at('2026-12-31T23:00:00Z'), 'America/New_York'), '2026-12-31T18:00');
  assert.equal(C.local(0, 'No/Such'), '');
  const d = device('2026-12-28T12:00:00Z');
  d.c.note(NaN); // an answer without a date
  assert.equal(d.c.epoch(), at('2026-12-28T12:00:00Z'));
});
