/* A pretend home server for the demo page: the same questions and answers as docs/family.md, in the browser's memory.
   It knows simple repeating events only; the real one is src/chairframe/family/. */
var Pretend = (function () {
  "use strict";
  var DAY = 86400000, KEY = "chairframe.demo.2", db = { rev: 1, coll: {} }, waiting = [], seen = {}, parts = [];
  function ms(d) { return Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)); }
  function add(d, n) { return new Date(ms(d) + n * DAY).toISOString().slice(0, 10); }
  function wd(d) { return (new Date(ms(d)).getUTCDay() + 6) % 7; }
  function gap(a, b) { return Math.round((ms(b) - ms(a)) / DAY); }
  function now() { var d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); }
  function coll(c) { return db.coll[c] || (db.coll[c] = {}); }
  function live(c) { var o = coll(c), k, out = []; for (k in o) if (!o[k].gone) out.push(Object.assign({ key: k }, o[k].f)); return out.sort(function (a, b) { return (a.order || 0) - (b.order || 0); }); }
  function write(c, k, set, gone) {
    var r = coll(c)[k] || (coll(c)[k] = { f: {} });
    Object.assign(r.f, set || {});
    r.gone = !!gone;
    r.rev = ++db.rev;
  }
  function rule(s) { var o = {}; (s || "").split(";").forEach(function (p) { var x = p.split("="); if (x[1]) o[x[0]] = x[1]; }); return o; }
  function dates(e, from, to) { // the pattern's dates in [from, to)
    var first = e.start.slice(0, 10), r = rule(e.rrule), out = [], d, n, step = +(r.INTERVAL || 1), stop = r.UNTIL ? r.UNTIL.slice(0, 4) + "-" + r.UNTIL.slice(4, 6) + "-" + r.UNTIL.slice(6, 8) : "9999", count = 0, by = r.BYDAY ? r.BYDAY.split(",") : null, names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
    if (!e.rrule) return first >= from && first < to ? [first] : [];
    for (d = first; d < to && d <= stop; d = add(d, 1)) {
      n = gap(first, d);
      if (r.FREQ === "DAILY" ? n % step : r.FREQ === "WEEKLY" ? (Math.floor((n + wd(first)) / 7) % step || (by ? by.indexOf(names[wd(d)]) < 0 : n % 7)) :
        r.FREQ === "MONTHLY" ? d.slice(8) !== first.slice(8) : d.slice(5) !== first.slice(5)) continue;
      count++;
      if (r.COUNT && count > +r.COUNT) break;
      if (d >= from) out.push(d);
    }
    return out;
  }
  function endOf(e, start, day) { // as long as the series
    if (e.all_day) return add(day, gap(e.start, e.end));
    return add(day, gap(e.start.slice(0, 10), e.end.slice(0, 10))) + e.end.slice(10);
  }
  function view(from, to) {
    var over = coll("overrides"), events = [], k, stars = {};
    live("events").forEach(function (e) {
      dates(e, add(from, -40), add(to, 40)).forEach(function (d) {
        var key = e.key + "@" + d, o = e.rrule && over[key] && !over[key].gone ? over[key].f : null, x;
        if (o && o.cancelled) return;
        x = { id: e.rrule ? key : e.key, event: e.key, date: e.rrule ? d : null, repeats: !!e.rrule, rrule: e.rrule || "", changed: !!o, title: e.title, all_day: !!e.all_day,
          start: e.all_day ? d : d + e.start.slice(10), end: endOf(e, e.start, d), location: e.location || "", notes: e.notes || "", people: e.people || [] };
        if (e.invited) x.invited = e.invited;
        for (k in o || {}) x[k] = o[k];
        if (x.start.slice(0, 10) < to && (x.end.slice(0, 10) > from || x.end.slice(0, 10) === from && x.end.slice(11) > "00:00" || x.start.slice(0, 10) >= from)) events.push(x);
      });
    });
    events.sort(function (a, b) { return a.start < b.start ? -1 : a.start > b.start ? 1 : 0; });
    live("done").forEach(function (d) { stars[d.person] = (stars[d.person] || 0) + (d.stars || 0); });
    live("spent").forEach(function (d) { stars[d.person] = (stars[d.person] || 0) - d.cost; });
    var done = coll("done"), items = live("items"), meals = {};
    live("meals").forEach(function (m) { if (m.key >= from && m.key < to) meals[m.key] = m; });
    var v = {
      rev: db.rev, now: now(), today: now().slice(0, 10), settings: Object.assign({ tz: "Europe/Oslo", lang: "en", week_start: 0 }, (coll("settings").family || { f: {} }).f),
      people: live("people").map(function (p) { return Object.assign({ child: false }, p, { stars: stars[p.key] || 0 }); }), events: events,
      chores: live("chores").map(function (c) { var o = {}, k, d; for (k in done) if (!done[k].gone && k.split("@")[0] === c.key) { d = k.split("@")[1]; if (d >= from && d < to) o[d] = done[k].f.person || "?"; } return Object.assign({ days: [], stars: 0, person: "" }, c, { done: o }); }),
      rewards: live("rewards"), meals: meals, lists: live("lists").map(function (l) { return { key: l.key, title: l.title, items: items.filter(function (i) { return i.list === l.key; }).map(function (i) { return { key: i.key, text: i.text, done: !!i.done }; }) }; }),
      accounts: [{ key: "a1", service: "google", name: "Family", state: "ok", synced_at: Date.now() / 1000 - 40, problem: "" }, { key: "a2", service: "outlook", name: "Work", state: "ok", synced_at: Date.now() / 1000 - 55, problem: "" }, { key: "a3", service: "apple", name: "Home", state: "ok", synced_at: Date.now() / 1000 - 20, problem: "" }]
    };
    parts.forEach(function (x) { if (x.view) x.view(v, from, to); });
    return v;
  }
  function until(e, day) { return e.rrule.replace(/;?(UNTIL|COUNT)=[^;]*/g, "") + ";UNTIL=" + add(day, -1).replace(/-/g, "") + (e.all_day ? "" : "T235959"); }
  function shiftDays(r, n) { var names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]; return (r || "").replace(/BYDAY=([A-Z,]+)/, function (_, l) { return "BYDAY=" + l.split(",").map(function (x) { return names[((names.indexOf(x) + n) % 7 + 7) % 7]; }).join(","); }); }
  function apply(op) {
    var r = coll(op.coll)[op.key], e = r && r.f, s = Object.assign({}, op.set || {}), n, k, o;
    if (op.split && e && op.split > e.start.slice(0, 10)) {
      if (!op["delete"]) {
        var copy = Object.assign({}, e, { start: op.split + e.start.slice(10), end: endOf(e, e.start, op.split), invited: "" }, s);
        write("events", op.to, copy);
        o = coll("overrides");
        for (k in o) if (k.split("@")[0] === op.key && k.split("@")[1] >= op.split && !o[k].gone) { write("overrides", op.to + "@" + k.split("@")[1], o[k].f); write("overrides", k, {}, true); }
      }
      return write("events", op.key, { rrule: until(e, op.split) });
    }
    if (op.occurrence && e && s.start) {
      n = gap(op.occurrence, s.start.slice(0, 10));
      var d1 = add(e.start.slice(0, 10), n), len = gap(s.start.slice(0, 10), (s.end || s.start).slice(0, 10));
      if (n) s.rrule = shiftDays(e.rrule, n);
      s.end = s.end ? add(d1, len) + s.end.slice(10) : undefined;
      s.start = d1 + s.start.slice(10);
      if (!s.end) delete s.end;
    } else if (op.occurrence && e && s.end) s.end = add(e.start.slice(0, 10), gap(op.occurrence, s.end.slice(0, 10))) + s.end.slice(10);
    if (op["delete"]) return write(op.coll, op.key, {}, true);
    write(op.coll, op.key, s);
  }
  function told() { save(); waiting.splice(0).forEach(function (f) { f(); }); }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(db)); } catch (e) { /* only for this visit */ } }

  function request(method, path, body, done) {
    var p = path.split("?")[0], q = {};
    (path.split("?")[1] || "").split("&").forEach(function (x) { var y = x.split("="); q[y[0]] = decodeURIComponent(y[1] || ""); });
    if (p === "/hello") return done(200, { set_up: true, known: true, today: now().slice(0, 10), week_start: 0 });
    if (p === "/view") return done(200, view(q.from, q.to));
    if (p === "/rev") {
      if (db.rev > +q.after) return done(200, { rev: db.rev, page: "demo" });
      var once = false, f = function () { if (once) return; once = true; done(200, { rev: db.rev, page: "demo" }); };
      waiting.push(f);
      return setTimeout(f, 25000);
    }
    if (p === "/ops") {
      var res = body.ops.map(function (op) { if (!seen[op.id]) { parts.forEach(function (x) { if (x.before) x.before(op, body.client); }); apply(op); seen[op.id] = db.rev; } return { id: op.id, rev: seen[op.id] }; });
      done(200, { rev: db.rev, results: res });
      return told();
    }
    if (parts.some(function (x) { return x.request && x.request(method, p, q, body, done); })) return;
    if (p === "/notes") return api.readPhoto(body, done);
    if (p === "/join") return done(200, { url: "http://192.168.1.13:8090/family/join/…", qr: api.qr });
    if (p === "/devices") return done(200, { devices: [{ id: "1", name: "Kitchen wall", me: true }, { id: "2", name: "Ida's phone", me: false }] });
    if (p.indexOf("/accounts") === 0) return done(501, { detail: db.coll.settings.family.lang === "nb" ? "Denne prøvesiden kan ikke koble til en ekte kalender. Det gjør hjemmetjeneren." : "This try-it page cannot connect a real calendar. The home server does that." });
    done(404, { detail: "Not in the demo." });
  }

  /* An invented family, always in this week. */
  function fill() {
    db = { rev: 1, coll: {} };
    var t = now().slice(0, 10), m = add(t, -wd(t)), n = 0;
    function ev(day, from, to, title, who, more) {
      write("events", "e" + ++n, Object.assign({ title: title, start: from ? add(m, day) + "T" + from : add(m, day), end: from ? add(m, day) + "T" + to : add(m, day + (to || 1)), all_day: !from, tz: from ? "Europe/Oslo" : "", people: who, rrule: "", location: "", notes: "" }, more || {}));
    }
    [["ida", "Ida", "#cf3a28", false], ["jonas", "Jonas", "#2461c4", false], ["mia", "Mia", "#1d7848", true], ["emil", "Emil", "#7b46b6", true]].forEach(function (p, i) { write("people", p[0], { name: p[1], color: p[2], child: p[3], order: i }); });
    write("settings", "family", { name: "", tz: "Europe/Oslo", lang: /^(nb|no|nn)/.test(navigator.language || "") ? "nb" : "en", week_start: 0 });
    var W = "FREQ=WEEKLY;BYDAY=";
    ev(0, "08:15", "09:00", "Dentist", ["mia"], { location: "Storgata 4" });
    ev(0, "17:00", "18:30", "Football", ["emil"], { rrule: W + "MO", location: "The green pitch" });
    ev(1, "07:30", "08:00", "Bins out", ["jonas"], { rrule: W + "TU" });
    ev(1, "18:00", "19:00", "Piano", ["mia"], { rrule: W + "TU" });
    ev(1, "19:30", "21:00", "Choir", ["ida"], { rrule: W + "TU" });
    ev(2, "16:15", "17:00", "Swimming", ["emil", "mia"], { rrule: W + "WE", notes: "Goggles are in the red bag" });
    ev(2, "19:00", "20:30", "Parents' evening, 4B", ["ida", "jonas"], { location: "School hall" });
    ev(3, "", 1, "Emil: gym shoes", ["emil"], { rrule: W + "TH" });
    ev(3, "17:00", "18:30", "Football match", ["emil"], { location: "Away" });
    ev(4, "15:30", "16:30", "Haircut", ["jonas"]);
    ev(4, "18:00", "21:00", "Film night", ["ida", "jonas", "mia", "emil"], { rrule: W + "FR" });
    ev(5, "11:00", "13:00", "Nora's birthday party", ["mia"], { location: "Climbing hall", notes: "Buy a present", invited: "google" });
    ev(5, "", 2, "Grandma stays over", ["ida", "jonas", "mia", "emil"]);
    ev(6, "12:00", "15:00", "Ski trip", ["ida", "jonas", "mia", "emil"]);
    [["c1", "Make the bed", "mia", [], 1], ["c2", "Feed the cat", "mia", [], 1], ["c3", "Empty the dishwasher", "emil", [], 2], ["c4", "Homework before screens", "emil", [0, 1, 2, 3], 1], ["c5", "Tidy your room", "mia", [], 2], ["c6", "Set the table", "emil", [], 1], ["c7", "Vacuum downstairs", "jonas", [], 0], ["c8", "Water the plants", "", [], 1]].forEach(function (c, i) { write("chores", c[0], { title: c[1], person: c[2], days: c[3], stars: c[4], order: i }); });
    for (n = 1; n < 6; n++) { write("done", "c1@" + add(t, -n), { person: "mia", stars: 1 }); write("done", "c3@" + add(t, -n), { person: "emil", stars: 2 }); write("done", "c6@" + add(t, -n), { person: "emil", stars: 1 }); }
    write("done", "c2@" + t, { person: "mia", stars: 1 });
    write("rewards", "r1", { title: "Pick the film", cost: 5, person: "" });
    write("rewards", "r2", { title: "Trip to the pool", cost: 20, person: "" });
    ["Fish soup", "Tacos with beans", "Spaghetti bolognese", "Leftovers", "Pizza", "Roast chicken"].forEach(function (x, i) { write("meals", add(m, i), { title: x, notes: "", shopping: i === 5 ? ["Chicken", "Carrots", "Potatoes"] : i === 0 ? ["Salmon", "Leek", "Cream"] : [] }); });
    write("lists", "l1", { title: "Groceries", order: 1 });
    write("lists", "l2", { title: "Hardware shop", order: 2 });
    ["Milk", "Oat bread", "Bananas", "Yoghurt", "Coffee"].forEach(function (x, i) { write("items", "i" + i, { list: "l1", text: x, done: i === 4, order: i }); });
    ["Light bulbs, E14", "Picture hooks"].forEach(function (x, i) { write("items", "j" + i, { list: "l2", text: x, done: false, order: i }); });
  }
  /* The other parts of the pretend server (server-*.js) hang on here: name, fill() for their invented data, view(v, from, to) adds to an answer,
     before(op, client) sees an edit before it is made, and request(method, path, query, body, done) says true when the question was theirs. */
  function extend(part) {
    parts.push(part);
    if (part.fill && !coll("parts")[part.name]) { part.fill(); write("parts", part.name, {}); }
  }
  function refill() { fill(); parts.forEach(function (x) { if (x.fill) { x.fill(); write("parts", x.name, {}); } }); }
  var kit = { add: add, wd: wd, gap: gap, now: now, coll: coll, live: live, write: write, told: told, dates: dates, view: view };
  var api = { extend: extend, kit: kit, request: request, reset: function () { refill(); db.rev += 1e6 + Math.floor(Math.random() * 1e6); told(); }, readPhoto: function (b, done) { done(501, { detail: "" }); }, qr: "" };
  try { db = JSON.parse(localStorage.getItem(KEY)) || db; } catch (e) { /* first visit */ }
  if (!db.coll.people) fill();
  return api;
})();
