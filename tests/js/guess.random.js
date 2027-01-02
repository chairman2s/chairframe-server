'use strict';
/* Edits as somebody could make them on a page while the server is away: each is one the pages offer for what they show by then (edit.js, views.js).
   tests/test_family_js.py runs this, lets the server make the same edits, and compares (guess.test.js).
   node guess.random.js < [{ seed, kind: "events" or "home", before: view }]   writes [ops] for each */
const fs = require('node:fs'), G = require('../../src/chairframe/static/family/guess.js');
const DAYS = ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'];
const copy = (x) => JSON.parse(JSON.stringify(x)), two = (n) => ('0' + n).slice(-2);
const add = (d, n) => new Date(Date.parse(d.slice(0, 10)) + n * 864e5).toISOString().slice(0, 10), wd = (d) => (new Date(d.slice(0, 10)).getUTCDay() + 6) % 7;

function edits(c) {
  let x = c.seed * 7919 + 17, made = 0;
  const rnd = (n) => { x = (x * 1103515245 + 12345) % 2147483648; return Math.floor(x / 65536) % n; }, pick = (a) => a[rnd(a.length)];
  const key = () => 'k' + c.seed + 'x' + ++made, name = (s) => s + ++made; // a name of its own: the same words twice cannot be told apart in a view
  const v = copy(c.before), memo = {}, out = [], undo = [], who = () => (v.people.length && rnd(3) ? pick(v.people).key : '');
  const rule = (k, d) => ({ '': '', daily: 'FREQ=DAILY', weekdays: 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR', weekly: 'FREQ=WEEKLY;BYDAY=' + DAYS[wd(d)], biweekly: 'FREQ=WEEKLY;INTERVAL=2;BYDAY=' + DAYS[wd(d)], monthly: 'FREQ=MONTHLY;BYMONTHDAY=' + +d.slice(8, 10), yearly: 'FREQ=YEARLY;BYMONTH=' + +d.slice(5, 7) + ';BYMONTHDAY=' + +d.slice(8, 10) })[k];
  const kinds = ['', '', 'daily', 'weekdays', 'weekly', 'biweekly', 'monthly', 'yearly'];

  function repeating(d, all) {
    let r = rule(pick(kinds), d);
    if (r && !rnd(3)) r += ';UNTIL=' + add(d, rnd(12)).replace(/-/g, '') + (all ? '' : 'T235959');
    return r;
  }
  function anEvent() {
    const d = add(v.from, rnd(9) - (rnd(3) ? 0 : 14)), all = rnd(3) === 0, h = 8 + rnd(10), long = rnd(3) ? 0 : rnd(3);
    return { coll: 'events', key: key(), set: { title: name('T'), all_day: all, location: '', notes: '', people: rnd(2) && v.people.length ? [pick(v.people).key] : [], remind: [], countdown: !rnd(3), start: all ? d : d + 'T' + two(h) + ':00', end: all ? add(d, 1 + long) : add(d, long) + 'T' + two(h + 1) + ':30', rrule: repeating(d, all), tz: all ? '' : 'Europe/Oslo' } };
  }
  function events() {
    const what = rnd(10);
    if (what < 2 || !v.events.length) return [anEvent()];
    if (what === 2 && undo.length) return undo.pop();
    const e = pick(v.events), which = pick(['only', 'later', 'all']), day = e.start.slice(0, 10);
    if (!rnd(4)) {
      if (!e.repeats || which === 'all') { undo.push([{ coll: 'events', key: e.event, set: {} }]); return [{ coll: 'events', key: e.event, delete: true }]; }
      if (which === 'later') return [{ coll: 'events', key: e.event, split: e.date, delete: true }];
      undo.push([{ coll: 'overrides', key: e.event + '@' + e.date, set: { cancelled: false } }]);
      return [{ coll: 'overrides', key: e.event + '@' + e.date, set: { cancelled: true } }];
    }
    if (!rnd(8)) return [{ coll: 'events', key: e.event, set: { countdown: !e.countdown } }];
    const set = {}, kind = rnd(6);
    let to = day;
    if (kind === 0 || kind === 4) set.title = name('N');
    if (kind === 1 || kind === 4) { const n = pick([-2, -1, 1, 1, 2, 3, 7]); to = add(day, n); set.start = to + e.start.slice(10); set.end = add(e.end, n) + e.end.slice(10); }
    if (kind === 2) {
      const h = 7 + rnd(8);
      if (e.all_day) set.end = add(e.end, 1);
      else { set.start = day + 'T' + two(h) + ':15'; set.end = e.end.slice(0, 10) > day ? e.end : day + 'T' + two(h + 2) + ':15'; }
    }
    if (kind === 3) { const p = v.people.filter((q) => e.people.indexOf(q.key) < 0); if (p.length) set.people = [pick(p).key]; else set.title = name('N'); }
    if (kind === 5) { set.rrule = repeating(day, e.all_day); if (set.rrule === e.rrule) set.title = name('N'); }
    if (!e.repeats) return [{ coll: 'events', key: e.event, set }];
    const both = Object.assign({ start: e.start, end: e.end }, set);
    if (kind === 5 || which === 'later') {
      const r = set.start && set.rrule === undefined ? G.move(e.rrule, day, to) : undefined;
      if (r !== undefined && to !== day) both.rrule = r;
      return [{ coll: 'events', key: e.event, split: e.date, to: key(), set: both }];
    }
    if (which === 'only') return [{ coll: 'overrides', key: e.event + '@' + e.date, set: set.start || set.end ? both : set }];
    return [{ coll: 'events', key: e.event, occurrence: e.date, set }];
  }

  const day = () => add(v.from, rnd(7));
  function gone(coll, r, back) { undo.push([{ coll, key: r.key, set: back }]); return [{ coll, key: r.key, delete: true }]; }
  const home = {
    chore() {
      const c = v.chores.length && rnd(3) ? pick(v.chores) : null, turns = v.people.length > 1 && !rnd(3) ? v.people.map((p) => p.key).slice(rnd(2)) : [], every = 1 + rnd(3);
      const set = { title: name('C'), person: turns.length > 1 ? '' : who(), days: rnd(2) ? [] : [0, 1, 2, 3, 4, 5, 6].filter(() => rnd(2)), stars: rnd(4) };
      if (every !== (c && c.every || 1)) set.every = every;
      if (turns.length > 1 || c && c.turns.length) set.turns = turns.length > 1 ? turns : [];
      if (!rnd(3)) set.part = 'morning';
      if (!c) { set.order = 1e6 + ++made; set.from = v.today; }
      if ((every > 1 || turns.length > 1) && !rnd(2)) set.from = add(v.today, rnd(30) - 20);
      return [{ coll: 'chores', key: c ? c.key : key(), set }];
    },
    chore_gone() { return v.chores.length ? ((c) => gone('chores', c, { title: c.title }))(pick(v.chores)) : home.chore(); },
    tick() {
      const all = [];
      v.chores.forEach((c) => Object.keys(c.who).forEach((d) => all.push([c, d])));
      if (!all.length || !v.people.length) return home.chore();
      const [c, d] = pick(all), k = c.key + '@' + d;
      if (c.done[d] !== undefined) return [{ coll: 'done', key: k, delete: true }];
      return [{ coll: 'done', key: k, set: { person: pick(v.people).key, stars: c.stars, at: 1 } }];
    },
    reward() { const r = v.rewards.length && rnd(2) ? pick(v.rewards) : null; return [{ coll: 'rewards', key: r ? r.key : key(), set: { title: name('R'), cost: 1 + rnd(5), person: who() } }]; },
    spend() {
      const all = [];
      v.rewards.forEach((r) => v.people.forEach((p) => { if (p.stars >= r.cost) all.push([r, p]); }));
      if (!all.length) return home.tick();
      const [r, p] = pick(all), k = key();
      undo.push([{ coll: 'spent', key: k, delete: true }]);
      return [{ coll: 'spent', key: k, set: { reward: r.key, title: r.title, cost: r.cost, person: p.key, at: 1 } }];
    },
    person() {
      const p = v.people.length && rnd(2) ? pick(v.people) : null, set = { name: name('P'), color: '#1d784' + rnd(10), child: !rnd(2) };
      if (!rnd(2)) set.birthday = pick(['', '--', '2016-', '2031-']);
      if (set.birthday) set.birthday += day().slice(5);
      if (!p) set.order = v.people.length;
      return [{ coll: 'people', key: p ? p.key : key(), set }];
    },
    person_gone() { return v.people.length > 1 ? ((p) => gone('people', p, { name: p.name }))(pick(v.people)) : home.person(); },
    list() { const l = v.lists.length && rnd(2) ? pick(v.lists) : null; return [{ coll: 'lists', key: l ? l.key : key(), set: l ? { title: name('L') } : { title: name('L'), order: 1e6 + ++made } }]; },
    list_gone() {
      if (!v.lists.length) return home.list();
      const l = pick(v.lists), items = l.items.slice();
      undo.push([{ coll: 'lists', key: l.key, set: { title: l.title } }].concat(items.map((i) => ({ coll: 'items', key: i.key, set: { text: i.text } }))));
      return [{ coll: 'lists', key: l.key, delete: true }].concat(items.map((i) => ({ coll: 'items', key: i.key, delete: true })));
    },
    item() { return v.lists.length ? [{ coll: 'items', key: key(), set: { list: pick(v.lists).key, text: name('I'), done: false, order: 1e6 + ++made } }] : home.list(); },
    item_edit() {
      const all = [];
      v.lists.forEach((l) => l.items.forEach((i) => all.push([l, i])));
      if (!all.length) return home.item();
      const [l, i] = pick(all), k = rnd(5);
      if (k === 0) return [{ coll: 'items', key: i.key, set: { done: !i.done } }];
      if (k === 1) return gone('items', i, { list: l.key, text: i.text });
      if (k === 2) return [{ coll: 'items', key: i.key, set: { list: pick(v.lists).key } }];
      return [{ coll: 'items', key: i.key, set: k === 3 ? { text: name('I'), person: who() } : { due: day(), shelf: 'dairy' } }];
    },
    done_gone() {
      const l = v.lists.filter((x) => x.items.some((i) => i.done))[0], items = l ? l.items.filter((i) => i.done) : [];
      if (!l) return home.item_edit();
      undo.push(items.map((i) => ({ coll: 'items', key: i.key, set: { list: l.key, text: i.text, done: true } })));
      return items.map((i) => ({ coll: 'items', key: i.key, delete: true }));
    },
    meal() {
      const d = day(), m = v.meals[d];
      if (m && !rnd(3)) { undo.push([{ coll: 'meals', key: d, set: { title: m.title, notes: m.notes, shopping: m.shopping, recipe: m.recipe } }]); return [{ coll: 'meals', key: d, delete: true }]; }
      return [{ coll: 'meals', key: d, set: { title: name('M'), notes: '', shopping: ['x'], recipe: v.recipes.length && rnd(2) ? pick(v.recipes).key : '' } }];
    },
    recipe() { const r = v.recipes.length && rnd(2) ? pick(v.recipes) : null; return r && rnd(2) ? gone('recipes', r, { title: r.title }) : [{ coll: 'recipes', key: r ? r.key : key(), set: { title: name('Q') } }]; },
    message() {
      const m = v.messages.length && rnd(3) ? pick(v.messages) : null;
      if (m && !rnd(3)) return gone('messages', m, { text: m.text, person: m.person, until: m.until });
      return [{ coll: 'messages', key: m ? m.key : key(), set: { text: rnd(4) || !m ? name('S') : m.text, person: who(), until: add(v.today, rnd(7)) } }];
    },
    week() { return [{ coll: 'settings', key: 'family', set: { week_start: rnd(2) ? 6 : 0 } }]; }
  };
  for (let n = c.kind === 'events' ? 1 + rnd(6) : 4 + rnd(10); n > 0; n--) {
    const ops = c.kind === 'events' ? events() : undo.length && !rnd(5) ? undo.pop() : home[pick(Object.keys(home))]();
    ops.forEach((op) => { out.push(copy(op)); G.apply(v, copy(op), memo); });
  }
  return out;
}
if (require.main === module) process.stdout.write(JSON.stringify(JSON.parse(fs.readFileSync(0, 'utf8')).map(edits)));
module.exports = { edits };
