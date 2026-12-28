'use strict';
const test = require('node:test'), assert = require('node:assert');
const S = require('../../src/chairframe/static/family/says.js');
test('codes, with their numbers', () => {
  assert.equal(S.nb({ code: 'damaged', detail: 'x' }), S.codes.damaged);
  assert.equal(S.nb({ code: 'deleted_there', code_args: { n: 21, of: 40 }, problem: 'x' }), '21 av 40 avtaler er slettet i den kalenderen. Stemmer det?');
  assert.equal(S.nb({ code: 'events', code_args: { n: 1 }, problem: '1 event is not up to date there. It has no date.' }), '1 avtale er ikke oppdatert der. Avtalen har ingen dato.');
  assert.equal(S.nb({ code: 'events', code_args: { n: 3 }, problem: '3 events are not up to date there. Something new; Outlook repeats at most 999 times; and more.' }), '3 avtaler er ikke oppdatert der. Something new. Outlook gjentar høyst 999 ganger. Og mer.');
});
test('the words say more than the code, when they are known', () => {
  assert.equal(S.nb({ code: 'login', problem: 'The calendar did not accept the user name and password.' }), 'Kalenderen godtok ikke brukernavnet og passordet.');
  assert.equal(S.nb({ code: 'away', problem: 'Google did not answer (503) Trying again by itself.' }), 'Google svarte ikke. Prøver igjen av seg selv.');
  assert.equal(S.nb({ code: 'login', problem: 'Something new.' }), 'Du må logge inn på nytt.');
});
test('what is unknown is left to the page', () => {
  for (const r of [{ detail: 'Something new' }, { code: 'constructor', detail: 'x' }, { code: 'nothing', problem: '' }, { detail: [{ msg: 'x' }] }, {}]) assert.equal(S.nb(r), '');
});
