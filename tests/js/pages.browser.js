/* The family pages in a real browser, against a real server that goes away and comes back. tests/test_family_pages.py runs it, where there is a browser.
   node pages.browser.js <python> <empty folder> <folder with the built demo> [name of one test] */
'use strict';
const assert = require('node:assert'), { spawn } = require('node:child_process'), fs = require('node:fs'), http = require('node:http'), net = require('node:net'), path = require('node:path');
const { chromium } = require('playwright');
const [PY, HOME, DEMO, ONLY] = process.argv.slice(2), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let port, url, child = null, cookie = '', browser;

const ask = (method, where, body) => new Promise((ok, no) => {
  const text = body ? JSON.stringify(body) : '', r = http.request(url + where, { method, agent: false, headers: { cookie, ...(text ? { 'content-type': 'application/json' } : {}) } }, (a) => { let t = ''; a.on('data', (x) => (t += x)); a.on('end', () => ok({ status: a.statusCode, headers: a.headers, json: /json/.test(a.headers['content-type']) ? JSON.parse(t) : null })); });
  r.on('error', no);
  r.end(text);
});
async function up(status = 200) {
  const log = fs.openSync(path.join(HOME, 'log.txt'), 'a');
  child = spawn(PY, ['-m', 'chairframe'], { env: { ...process.env, DATA_DIR: HOME + '/data', PHOTOS_DIR: HOME + '/photos', PORT: '' + port }, stdio: ['ignore', log, log] });
  for (let i = 0; i < 200; i++) { try { if ((await ask('GET', '/api/family/hello')).status === status) return; } catch { /* not yet */ } await sleep(50); }
  throw new Error('the server does not start: ' + fs.readFileSync(path.join(HOME, 'log.txt'), 'utf8').slice(-800));
}
const down = () => new Promise((r) => { if (!child || child.exitCode !== null || child.signalCode) return r(); child.once('exit', r); child.kill('SIGKILL'); });
let n = 0;
const edit = (...ops) => ask('POST', '/api/family/ops', { client: 'test', ops: ops.map((o) => ({ id: 'test' + ++n, ...o })) }).then((r) => { r.json.results.forEach((x) => assert.ok(!x.error, x.error)); });
const today = () => ask('GET', '/api/family/hello').then((r) => r.json.today);
const add = (d, k) => new Date(Date.parse(d) + k * 864e5).toISOString().slice(0, 10);
const view = async () => { const d = await today(); return (await ask('GET', `/api/family/view?from=${add(d, -7)}&to=${add(d, 14)}`)).json; };
const things = async () => (await view().catch(() => ({ lists: [] }))).lists.flatMap((l) => l.items.map((i) => i.text));
async function until(f, ms = 6000) { const t = Date.now(); for (;;) { const x = await f(); if (x) return Date.now() - t; if (Date.now() - t > ms) return assert.fail('waited in vain for ' + f); await sleep(50); } }

async function context(o = {}) {
  const c = await browser.newContext({ viewport: { width: 400, height: 800 }, timezoneId: 'America/Los_Angeles', locale: 'en-GB', ...o });
  await c.addCookies([{ name: cookie.split('=')[0], value: cookie.split('=')[1], url }]);
  return c;
}
const errors = [];
async function open(c, screen = 'phone') {
  const p = await c.newPage();
  p.on('pageerror', (e) => errors.push(e.message));
  await p.goto(url + '/family?screen=' + screen);
  await p.waitForSelector(screen === 'tv' ? '.tvweek' : 'nav');
  return p;
}
const put = (p, text) => p.evaluate((t) => Family.ops([{ coll: 'items', key: Family.id(), set: { list: Family.view.lists[0].key, text: t, done: false } }]), text);
const kept = (p) => p.evaluate(() => Object.keys(localStorage).filter((k) => k.indexOf('family.op.') === 0).length);

const TESTS = {
  async 'two tabs, both closed while the server is away'() {
    const c = await context(), a = await open(c), b = await open(c);
    await down();
    await put(a, 'tab a');
    await put(b, 'tab b');
    await until(() => a.evaluate(() => JSON.stringify(Family.view.lists).includes('tab b'))); // seen in the other one at once
    assert.equal(await kept(a), 2);
    await a.close(); await b.close();
    await up();
    await open(c);
    await until(async () => { const t = await things(); return t.includes('tab a') && t.includes('tab b'); });
    await c.close();
  },
  async 'a tab closed while it sends: the other sends it'() {
    const c = await context(), a = await open(c), b = await open(c);
    await a.route('**/api/family/ops', () => {}); // never comes out
    await put(a, 'half sent');
    await sleep(200);
    await a.close();
    await until(async () => (await things()).includes('half sent'), 8000);
    await until(async () => !(await kept(b)));
    await c.close();
  },
  async 'other answers than the server\'s own keep every edit, and too much is divided'() {
    const c = await context(), p = await open(c), sizes = [];
    let answer = { status: 404, json: { detail: 'Not Found' } };
    await p.route('**/api/family/ops', (r) => {
      const k = r.request().postDataJSON().ops.length;
      sizes.push(k);
      if (answer) return r.fulfill(answer);
      return k > 3 ? r.fulfill({ status: 413, body: '' }) : r.continue();
    });
    for (let i = 0; i < 8; i++) await put(p, 'stays ' + i);
    for (const a of [{ status: 403, body: 'no' }, { status: 409, body: '' }, { status: 200, contentType: 'text/html', body: '<h1>Hotel</h1>' }, { status: 200, json: { rev: 1, results: [] } }]) { answer = a; await sleep(600); assert.equal(await kept(p), 8); }
    answer = null;
    await until(async () => !(await kept(p)), 9000);
    assert.equal((await things()).filter((x) => x.startsWith('stays')).length, 8);
    assert.ok(sizes.includes(8) && sizes[sizes.length - 1] <= 3);
    await c.close();
  },
  async 'no room to keep an edit: it is said, asked before leaving, and sent'() {
    const c = await context(), p = await open(c), asked = [];
    p.on('dialog', (d) => { asked.push(d.type()); d.dismiss().catch(() => {}); });
    await p.evaluate(() => { Storage.prototype.setItem = () => { throw new DOMException('full', 'QuotaExceededError'); }; });
    await p.click('nav button:nth-child(2)'); // a page asks before it closes only when somebody has touched it
    await down();
    await put(p, 'only in memory');
    await until(async () => /no room to keep/.test(await p.innerText('.banner')));
    p.close({ runBeforeUnload: true });
    await until(() => asked.includes('beforeunload'));
    await up();
    await until(async () => (await things()).includes('only in memory'));
    await until(async () => !(await p.$('.banner')));
    await c.close();
  },
  async 'made while the server is away: seen at once, and a reward taken once'() {
    const c = await context(), p = await open(c), d = await today(), folk = (await view()).people;
    await edit({ coll: 'chores', key: 'cat', set: { title: 'Cat', person: folk[1].key, stars: 5 } }, { coll: 'done', key: 'cat@' + d, set: { person: folk[1].key, stars: 5 } }, { coll: 'rewards', key: 'film', set: { title: 'Film', cost: 5 } });
    await until(() => p.evaluate(() => Family.view.rewards.length === 1));
    await down();
    await p.click('nav .big');
    await p.fill('#ev-title', 'Piano');
    await p.selectOption('.sheet select', 'daily');
    await p.click('.sheetfoot .main');
    assert.match(await p.innerText('main'), /Piano/);
    await p.evaluate(() => Family.tab('chores'));
    await p.click('.foot .act');
    await p.fill('#chore', 'Plants');
    await p.click('.sheetfoot .main');
    assert.match(await p.innerText('main'), /Plants/);
    await p.evaluate(() => { const b = document.querySelector('.reward'); b.click(); b.click(); });
    assert.equal(await p.$('.reward'), null);
    await p.evaluate(() => Family.editPerson(null));
    await p.fill('#person', 'Gran');
    await p.click('.sheetfoot .main');
    assert.ok(await p.evaluate(() => Family.view.people.some((x) => x.name === 'Gran')));
    await sleep(3000);
    await up();
    assert.ok((await until(async () => !(await p.$('.banner')))) < 3500, 'soon after the server is back');
    await until(async () => !(await kept(p)));
    const v = await view();
    assert.equal(v.people.find((x) => x.key === folk[1].key).stars, 0);
    assert.ok(v.people.some((x) => x.name === 'Gran') && v.chores.some((x) => x.title === 'Plants') && v.events.filter((e) => e.title === 'Piano').length > 6);
    await c.close();
  },
  async 'what is too long stays in its sheet, and what the server refuses comes back with its text'() {
    const c = await context(), p = await open(c), d = await today(), long = 'x'.repeat(301);
    await p.evaluate(() => Family.editMeal(Family.view.today));
    await p.fill('#meal', 'Leftovers');
    await p.fill('.sheet textarea', 'Leek\n' + long);
    await p.click('.sheetfoot .main');
    assert.match(await p.innerText('.said'), /To buy: line 2 is too long, at most 300/);
    assert.equal(await p.inputValue('#meal'), 'Leftovers');
    await p.evaluate(() => { while (Family.closeTop()); });
    await p.evaluate(([d, long]) => Family.ops([{ coll: 'meals', key: d, set: { title: 'Goose', notes: 'Early', shopping: ['Salt', long] } }, { coll: 'items', key: Family.id(), set: { list: Family.view.lists[0].key, text: long + long } }]), [d, long]);
    await p.waitForSelector('.refused');
    assert.equal((await p.$$('.refused')).length, 2);
    await p.evaluate(() => { while (Family.closeTop()); });
    await p.reload(); // still there
    await p.click('.banner button');
    const boxes = await p.$$('.refused textarea.bad');
    assert.equal(boxes.length, 2);
    for (const b of boxes) await b.fill((await b.inputValue()).includes('Salt') ? 'Salt\nPepper' : 'Short');
    await p.click('.sheetfoot .main');
    await until(async () => (await things()).includes('Short'));
    const m = (await view()).meals[d];
    assert.deepEqual([m.title, m.notes, m.shopping], ['Goose', 'Early', ['Salt', 'Pepper']]);
    await until(async () => !(await p.$('.banner')));
    await c.close();
  },
  async 'what was written about something that is gone can be saved as something new'() {
    const c = await context(), p = await open(c), d = await today();
    await p.evaluate((d) => Family.ops([{ coll: 'events', key: 'lone', set: { title: 'Club', start: d + 'T18:00', end: d + 'T19:00', tz: Family.view.settings.tz } }]), d);
    await until(async () => (await view()).events.some((e) => e.event === 'lone'));
    await p.evaluate((d) => Family.ops([{ coll: 'overrides', key: 'lone@' + d, set: { notes: 'Bring shoes' } }, { coll: 'overrides', key: 'never@' + d, set: { notes: 'Bring cake' } }, { coll: 'overrides', key: 'never@' + d, set: { start: d + 'T10:00', end: d + 'T11:00' } }]), d);
    await p.waitForSelector('.refused');
    const forms = await p.$$('.refused');
    assert.equal(forms.length, 2, 'a move has nothing to keep');
    assert.match(await p.innerText('.sheet'), /not on this date any more\. Save it as a new event/);
    assert.match(await p.innerText('.sheet'), /not there any more\. Save it as a new event/);
    await p.click('.sheetfoot .main'); // one of them has no name yet
    for (const f of forms) if (/Bring cake/.test(await f.$$eval('textarea', (l) => l.map((x) => x.value).join()))) await (await f.$('input.bad')).fill('Party');
    await p.click('.sheetfoot .main');
    const mine = async () => (await view()).events.filter((e) => /^Bring/.test(e.notes)).map((e) => [e.title, e.start, e.notes].join()).sort();
    await until(async () => (await mine()).length === 2);
    assert.deepEqual(await mine(), ['Club,' + d + 'T18:00,Bring shoes', 'Party,' + d + ',Bring cake']);
    await until(async () => !(await p.$('.banner')));
    await c.close();
  },
  async 'a few seconds of refused requests hold the edits no longer than that'() {
    const c = await context(), p = await open(c), l = (await view()).lists[0].key, codes = [400, 413, 422];
    let n = 0, on = true;
    await p.route('**/api/family/ops', (r) => (on ? r.fulfill({ status: codes[n++ % 3], body: 'no' }) : r.continue()));
    await p.evaluate((l) => { for (let i = 0; i < 30; i++) Family.ops([{ coll: 'items', key: 'held' + i, set: { list: l, text: 'held ' + i } }]); }, l);
    await sleep(5000);
    assert.ok(n < 400, n + ' requests');
    on = false;
    await until(async () => (await things()).filter((x) => /^held/.test(x)).length === 30, 6000);
    await until(async () => !(await p.$('.banner')));
    await c.close();
  },
  async 'a server clock that is put right is followed by a wall that nobody touches'() {
    const c = await context({ viewport: { width: 1280, height: 800 } });
    let off = 26;
    await c.route(/api\/family\/(rev|view|hello)/, async (r) => {
      const a = await r.fetch({ url: r.request().url().replace('wait=25', 'wait=1') }).catch(() => null), j = a && (await a.json().catch(() => null));
      if (!j) return r.abort().catch(() => {});
      const later = (t) => new Date(Date.parse(t + 'Z') + off * 36e5).toISOString().slice(0, 16);
      j.time += off * 3600;
      if (j.now) { j.now = later(j.now); j.today = j.now.slice(0, 10); }
      r.fulfill({ response: a, json: j }).catch(() => {});
    });
    const p = await open(c, 'wall'), d = await today(), says = () => p.evaluate(() => [Family.nowLocal().slice(0, 10), Family.view.today]);
    assert.ok((await says())[0] > d);
    off = 0;
    await until(async () => (await says()).every((x) => x === d), 5000);
    assert.ok((await p.evaluate(() => Family.nowLocal())) >= (await view()).now.slice(0, 15));
    await c.close();
  },
  async 'a clock that is wrong, and put right, moves nothing'() {
    const c = await context({ viewport: { width: 1280, height: 800 } }), now = async () => (await view()).now, d = await today();
    await c.addInitScript(() => { window.off = -9 * 864e5; const real = Date.now.bind(Date); Date.now = () => real() + window.off; });
    const p = await open(c, 'wall'), said = async () => { const a = await now(), b = await p.evaluate(() => Family.nowLocal()), z = await now(); assert.ok(b >= a && b <= z, a + ' ' + b); assert.equal(await p.evaluate(() => Family.view.today), d); };
    await said();
    await p.evaluate(() => { window.off = 5 * 864e5; });
    await said();
    await sleep(10500);
    await said();
    await c.close();
  },
  async 'the TV with the remote alone'() {
    const d = await today(), folk = (await view()).people, c = await context({ viewport: { width: 1920, height: 1080 } });
    await edit({ coll: 'chores', key: 'bins', set: { title: 'Bins', person: '', stars: 1 } }, { coll: 'messages', key: 'hi', set: { text: 'The key is with Berit. ' + 'And more. '.repeat(15) } }, ...Array.from({ length: 16 }, (_, i) => i + 1).map((i) => ({ coll: 'chores', key: 'c' + i, set: { title: 'Chore number ' + i + ' of the day', person: folk[1].key, stars: 1, order: i } })));
    const p = await open(c, 'tv'), press = async (...ks) => { for (const k of ks) await p.keyboard.press(k); await sleep(60); }, at = () => p.evaluate(() => document.activeElement.getAttribute('data-k') || document.activeElement.textContent);
    const go = async (key, want) => { for (let i = 0; i < 25; i++) { if ((await at()) === want) return; await press(key); } assert.fail('not reached: ' + want + ', at ' + (await at())); };
    const done = async (k) => (await view()).chores.find((x) => x.key === k).done[d];
    await go('ArrowUp', 'm:hi');
    await press('Enter');
    assert.match(await p.innerText('.sheet .msgtext'), /with Berit/);
    await press('Escape');
    assert.equal(await at(), 'm:hi');
    await go('ArrowDown', 'c:bins'); // anyone's: who did it?
    await press('Enter');
    assert.equal(await at(), folk[0].name);
    await press('Enter');
    await until(async () => (await done('bins')) === folk[0].key);
    assert.equal(await at(), 'c:bins');
    await press('Enter');
    await until(async () => (await done('bins')) === undefined);
    await go('ArrowDown', 'chores'); // those without room
    await press('Enter');
    await go('ArrowDown', 'c:c16');
    await press('Enter');
    await until(async () => (await done('c16')) === folk[1].key);
    assert.equal(await at(), 'c:c16');
    await press('Escape', 'ArrowRight');
    assert.equal(await p.evaluate(() => Family.S.day), add(d, 1));
    await c.close();
  },
  async 'at least three chores on the TV, and the help under it all'() {
    const c = await context({ viewport: { width: 1280, height: 720 } }), p = await open(c, 'tv');
    for (const chores of [0, 3, 10]) for (const events of [0, 2, 9]) {
      const r = await p.evaluate(([chores, events]) => {
        const v = JSON.parse(JSON.stringify(Family.view)), who = v.people[0].key, make = (n, f) => Array.from({ length: n }, (_, i) => f(i));
        v.chores = make(chores, (i) => ({ key: 'x' + i, title: 'Empty the dishwasher ' + i, person: who, days: [], stars: 1, done: {}, turns: [] }));
        v.events = make(events, (i) => ({ id: 'e' + i, event: 'e' + i, title: 'Event ' + i, start: v.today + 'T1' + i + ':00', end: v.today + 'T1' + i + ':30', people: [who] }));
        v.messages = make(2, (i) => ({ key: 'm' + i, text: 'A message', person: who, until: '' }));
        v.countdowns = make(2, (i) => ({ title: 'Holiday', date: v.today, days: 9 + i, event: 'q' + i }));
        v.meals[v.today] = { title: 'Fish soup', shopping: [] };
        Family.view = v; Family.S.day = v.today; Family.draw();
        const seen = (s) => [...document.querySelectorAll(s)].filter((e) => e.offsetWidth), low = (s) => Math.max(...seen(s).map((e) => e.getBoundingClientRect().bottom));
        return { chores: seen('.tvchore:not(.rest)').length, low: low('.tvchore,.tvcounts li,.tv aside p'), help: seen('.keys')[0].getBoundingClientRect(), more: (document.querySelector('.tvmore') || {}).textContent };
      }, [chores, events]);
      assert.ok(r.chores >= Math.min(3, chores), chores + ' chores, ' + events + ' events: ' + r.chores);
      assert.ok(r.low <= r.help.top + 1 && r.help.bottom <= 720, chores + ' ' + events + JSON.stringify(r));
      assert.equal(!!r.more, events === 9);
    }
    await c.close();
  },
  async 'a damaged calendar: every page says so in its language, and one that was let in goes back'() {
    const FILE = HOME + '/data/family.sqlite3', wreck = async () => { await down(); for (const x of ['-wal', '-shm']) fs.rmSync(FILE + x, { force: true }); fs.writeFileSync(FILE, 'no calendar at all '.repeat(500)); };
    await edit({ coll: 'settings', key: 'family', set: { lang: 'nb' } });
    const c = await context(), p = await open(c), tv = await open(c, 'tv'), stranger = await browser.newContext({ locale: 'nb-NO' }), s = await stranger.newPage();
    await s.goto(url + '/family?screen=wall');
    await until(async () => /^[A-Z0-9]{6}$/.test(await s.innerText('.code').catch(() => '')));
    await until(() => p.evaluate(() => Family.lang === 'nb'));
    await down();
    if (!fs.existsSync(HOME + '/data/family-backups') || !fs.readdirSync(HOME + '/data/family-backups').length) { fs.mkdirSync(HOME + '/data/family-backups', { recursive: true }); }
    require('node:child_process').execFileSync(PY, ['-c', 'import sqlite3,sys; a=sqlite3.connect(sys.argv[1]); b=sqlite3.connect(sys.argv[2]); a.backup(b); b.close()', FILE, HOME + '/data/family-backups/family-2026-12-01.sqlite3']);
    await wreck();
    await up(503);
    for (const x of [p, tv]) await until(async () => /Filen til kalenderen er skadet/.test(await x.innerText('.banner').catch(() => '')), 9000);
    await until(async () => /skadet.*kopi/s.test(await s.innerText('.first')), 9000);
    assert.equal(await s.$('[data-k=goback]'), null); // it cannot choose
    await put(p, 'imens'); // kept meanwhile
    await p.click('[data-k=goback]');
    await p.locator('.sheet .act', { hasText: /(^|\D)1\. desember 2026/ }).click(); // not the 31st
    assert.match(await p.innerText('.sheet:last-child h2 >> nth=-1'), /Gå tilbake til tirsdag 1\. desember 2026\?/);
    await p.click('.danger');
    await until(async () => (await things()).includes('imens'), 9000);
    for (const x of [p, tv]) await until(async () => !(await x.$('.banner')), 9000);
    await until(async () => /^[A-Z0-9]{6}$/.test(await s.innerText('.code')) && !/skadet/.test(await s.innerText('.first')), 15000);
    await stranger.close();
    await c.close();
  },
  async 'somebody else\'s invitation: it is said in the event, when it is deleted and when it is moved'() {
    const d = await today(), at = (title, h) => ({ title, start: `${d}T${h}:00`, end: `${d}T${h}:30`, tz: 'Europe/Oslo' });
    await edit({ coll: 'events', key: 'inv', set: at('School play', 10) }, { coll: 'events', key: 'own', set: at('Own thing', 12) }, { coll: 'events', key: 'run', set: { ...at('Course', 14), rrule: 'FREQ=DAILY;COUNT=3' } });
    let lang = 'en';
    const told = (c) => c.route('**/api/family/view?*', async (r) => { // as from a server with a calendar linked
      try {
        const a = await r.fetch(), v = await a.json();
        v.events.forEach((e) => { if (e.event === 'inv') e.invited = 'outlook'; if (e.event === 'run') e.invited = 'google'; });
        v.settings.lang = lang;
        await r.fulfill({ response: a, json: v });
      } catch { /* the page was closed meanwhile */ }
    });
    for (const [screen, width, height] of [['tv', 1280, 720], ['phone', 400, 800], ['wall', 1280, 800]]) {
      const c = await context({ viewport: { width, height } });
      await told(c);
      const p = await open(c, screen), toast = () => p.innerText('#toast div');
      const look = async (title) => { await p.click(`button:has-text("${title}") >> visible=true`); await p.waitForSelector('.sheet'); };
      await until(() => p.evaluate(() => Family.view.events.some((e) => e.event === 'inv')));
      await look('Own thing');
      assert.equal(await p.$('.invited'), null);
      if (screen !== 'tv') {
        await p.click('.sheet .kill');
        assert.match(await toast(), /^Deleted: Own thing/);
        await p.click('#toast button');
      } else await p.keyboard.press('Escape');
      await p.waitForSelector('.sheet', { state: 'detached' });
      await look('School play');
      assert.match(await p.innerText('.sheet .invited'), /^This is an invitation\. .* not in Outlook\.$/);
      if (screen === 'tv') { assert.equal((await p.$$('.sheet [data-nav]')).length, 2); await c.close(); continue; } // both close it
      await p.click('.sheet .kill');
      assert.match(await toast(), /^Gone from the home's screens: School play\. To decline the invitation, use Outlook\./);
      await until(async () => !(await view()).events.some((e) => e.event === 'inv'));
      await p.click('#toast button');
      await until(async () => (await view()).events.some((e) => e.event === 'inv'));
      lang = 'nb';
      await p.evaluate(() => Family.load());
      await until(() => p.evaluate(() => Family.lang === 'nb' && Family.view.events.some((e) => e.event === 'inv' && e.invited)));
      await look('School play');
      assert.match(await p.innerText('.sheet .invited'), /^Dette er en invitasjon\. .* ikke i Outlook\.$/);
      await p.click('.sheet .kill');
      assert.match(await toast(), /takke nei, må det gjøres i Outlook\./);
      await p.click('#toast button');
      await until(async () => (await view()).events.some((e) => e.event === 'inv'));
      lang = 'en';
      if (screen === 'wall') {
        await p.reload();
        await p.waitForSelector('button:has-text("School play")');
        const from = await p.locator('button:has-text("School play")').first().boundingBox(), to = await p.locator(`[data-drop="${add(d, new Date(d).getUTCDay() === 0 ? -1 : 1)}"]`).first().boundingBox(); // Sunday is the last one
        await p.mouse.move(from.x + 20, from.y + 10);
        await p.mouse.down();
        await sleep(500);
        await p.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 8 });
        await p.mouse.up();
        await p.waitForSelector('#toast div');
        assert.match(await toast(), /^School play moved to .* here, but not in Outlook$/);
      }
      await c.close();
    }
    const c = await context(), p = await open(c);
    await told(c);
    await p.evaluate(() => Family.load());
    await until(() => p.evaluate(() => Family.view.events.some((e) => e.invited === 'google')));
    await p.route('**/api/family/ops', (r) => r.abort());
    await p.evaluate((day) => Family.ops([{ coll: 'events', key: 'run', split: day, to: 'mine', set: { title: 'Ours now' } }]), add(d, 1));
    assert.deepEqual(await p.evaluate(() => Family.view.events.filter((e) => e.event === 'run' || e.event === 'mine').map((e) => [e.event, e.invited || ''])), [['run', 'google'], ...Array(Math.min(2, (7 - new Date(d).getUTCDay()) % 7)).fill(['mine', ''])]); // the phone shows this week, to Sunday
    await c.close();
    await edit(...['inv', 'own', 'run'].map((key) => ({ coll: 'events', key, delete: true })));
  },
  async 'the try-it page on every screen'() {
    const c = await browser.newContext({ viewport: { width: 1500, height: 1000 } }), p = await c.newPage(), said = [];
    p.on('pageerror', (e) => said.push(e.message));
    p.on('console', (m) => { if (m.type() === 'error') said.push(m.text()); });
    await p.goto('file://' + DEMO + '/index.html');
    for (const s of ['wall', 'phone', 'tv', 'eink']) {
      await p.click('#t-' + s);
      const f = await until(() => p.frames().find((x) => x.url().endsWith(s + '.html'))).then(() => p.frames().find((x) => x.url().endsWith(s + '.html')));
      await f.waitForSelector(s === 'tv' ? '.tvev' : s === 'eink' ? '.inktoday' : 'nav');
      if (s === 'eink') continue;
      await f.evaluate(() => Family.ops([{ coll: 'items', key: 'demo' + Family.S.screen, set: { list: 'l1', text: 'Tried' } }]));
      await until(() => f.evaluate(() => !Family.waiting && !Family.offline && JSON.stringify(Family.view.lists).includes('demo' + Family.S.screen)));
      assert.equal(await f.$('.banner'), null);
    }
    assert.deepEqual(said, []);
    await c.close();
  }
};

(async () => {
  port = await new Promise((r) => { const s = net.createServer().listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => r(p)); }); });
  url = 'http://127.0.0.1:' + port;
  fs.mkdirSync(HOME + '/photos', { recursive: true });
  let bad = 0;
  try {
    browser = await chromium.launch();
    await up();
    cookie = (await ask('POST', '/api/family/setup', { name: '', tz: 'Europe/Oslo', lang: 'en', week_start: 0, people: [{ name: 'Ida', color: '#cf3a28' }, { name: 'Per', color: '#1d7848', child: true }], device: 'test' })).headers['set-cookie'][0].split(';')[0];
    for (const k of Object.keys(TESTS)) {
      if (ONLY && !k.includes(ONLY)) continue;
      const t = Date.now();
      try { await TESTS[k](); assert.deepEqual(errors.splice(0), []); console.log('ok - ' + k + ' (' + (Date.now() - t) + ' ms)'); }
      catch (e) { bad++; console.log('not ok - ' + k + '\n' + e.stack); if (child.exitCode !== null || child.signalCode) await up(); }
    }
  } finally { if (browser) await browser.close(); await down(); }
  process.exit(bad ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
