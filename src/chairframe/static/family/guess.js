/* What an edit will look like, until the server has said so, or for as long as it is away. The server is right; this only has to be right for
   what the pages can do (tests/test_family_js.py compares the two). No page here, no network.
   Guess.apply(view, op, memo) changes the view, which must be a copy. memo: one object, kept by the caller, for what may have to come back. */
(function (root) {
  "use strict";
  var DAY = 86400000, NAMES = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"], KEEP = 300;
  function ms(d) { return Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)); }
  function add(d, n) { return new Date(ms(d) + n * DAY).toISOString().slice(0, 10); }
  function gap(a, b) { return Math.round((ms(b) - ms(a)) / DAY); }
  function wd(d) { return (new Date(ms(d)).getUTCDay() + 6) % 7; }
  function has(o, k) { return Object.prototype.hasOwnProperty.call(o, k); }
  function copy(o) { return JSON.parse(JSON.stringify(o)); }
  function put(to, s, not) { for (var k in s) if (!not || not.indexOf(k) < 0) to[k] = s[k] === null ? "" : s[k]; return to; }
  function find(list, key) { for (var i = 0; i < (list || []).length; i++) if (list[i].key === key) return i; return -1; }
  function ordered(list) { return list.map(function (x, i) { return { x: x, i: i }; }).sort(function (a, b) { return (a.x.order || 0) - (b.x.order || 0) || a.i - b.i; }).map(function (x) { return x.x; }); }

  // ---- repeating ----

  function parts(rule) { var o = {}; (rule || "").split(";").forEach(function (p) { var x = p.split("="); if (x[1]) o[x[0]] = x[1]; }); return o; }
  /* The dates of a rule in [from, to). A rule the pages cannot make gives its first date only. */
  function dates(start, rule, from, to) {
    var r = parts(rule), first = start.slice(0, 10), out = [], step = +(r.INTERVAL || 1), by = r.BYDAY ? r.BYDAY.split(",") : null, count = 0, d = first, n, stop, week = NAMES.indexOf(r.WKST || "MO"), k;
    if (!rule) return first >= from && first < to ? [first] : [];
    for (k in r) if (["FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "BYMONTH", "UNTIL", "COUNT", "WKST"].indexOf(k) < 0) return dates(start, "", from, to);
    if (by && (r.FREQ !== "WEEKLY" || by.some(function (x) { return NAMES.indexOf(x) < 0; })) || /[,-]/.test((r.BYMONTHDAY || "") + (r.BYMONTH || ""))) return dates(start, "", from, to);
    stop = r.UNTIL ? r.UNTIL.slice(0, 4) + "-" + r.UNTIL.slice(4, 6) + "-" + r.UNTIL.slice(6, 8) : "9999";
    if (!r.COUNT && gap(first, from) > 800) d = add(first, Math.floor((gap(first, from) - 400) / (7 * step)) * 7 * step); // the same place in the weeks; months and years are looked up below
    for (; d < to && d <= stop; d = add(d, 1)) {
      if (r.FREQ === "DAILY") { if (gap(first, d) % step) continue; }
      else if (r.FREQ === "WEEKLY") {
        n = gap(add(first, -((wd(first) - week + 7) % 7)), d);
        if (Math.floor(n / 7) % step || (by ? by.indexOf(NAMES[wd(d)]) < 0 : wd(d) !== wd(first))) continue;
      } else {
        if (+d.slice(8, 10) !== +(r.BYMONTHDAY || first.slice(8, 10))) continue;
        n = (+d.slice(0, 4) - +first.slice(0, 4)) * 12 + +d.slice(5, 7) - +first.slice(5, 7);
        if (r.FREQ === "MONTHLY" ? n % step || r.BYMONTH && +r.BYMONTH !== +d.slice(5, 7) : +d.slice(5, 7) !== +(r.BYMONTH || first.slice(5, 7)) || n / 12 % step) continue;
      }
      if (r.COUNT && ++count > +r.COUNT) break;
      if (d >= from) out.push(d);
    }
    return out;
  }
  function moved(rule, n) { // on other days of the week, or of the month
    return (rule || "").replace(/BYDAY=([A-Z,]+)/, function (_, l) { return "BYDAY=" + l.split(",").map(function (x) { return NAMES[(NAMES.indexOf(x) + n % 7 + 7) % 7]; }).join(","); });
  }
  function rulesDay(rule, day) { return rule.replace(/BYMONTHDAY=\d+/, "BYMONTHDAY=" + +day.slice(8, 10)).replace(/BYMONTH=\d+/, "BYMONTH=" + +day.slice(5, 7)); }

  // ---- events ----

  var EVENT = { title: "", location: "", notes: "", people: [], remind: [], countdown: false, tz: "", rrule: "", feed: "", all_day: false };
  function inside(v, e) {
    var last = e.end.slice(0, 10);
    return !v.from || e.start.slice(0, 10) < v.to && (e.start.slice(0, 10) >= v.from || last > v.from || last === v.from && e.end.length > 10 && e.end.slice(11) > "00:00");
  }
  function sort(v) { v.events.sort(function (a, b) { return a.start < b.start ? -1 : a.start > b.start ? 1 : a.title < b.title ? -1 : a.title > b.title ? 1 : 0; }); }
  function take(v, f) { var out = []; v.events = v.events.filter(function (e) { if (!f(e)) return true; out.push(e); return false; }); return out; }
  function length(e) { return gap(e.start, e.end); }
  function occurrence(T, key, d) {
    var e = put({}, EVENT), o = T.over[d], k;
    put(e, T.f);
    e.id = T.f.rrule ? key + "@" + d : key;
    e.event = key;
    e.date = T.f.rrule ? d : null;
    e.repeats = !!T.f.rrule;
    e.changed = !!o;
    e.guess = true;
    e.start = d + T.f.start.slice(10);
    e.end = add(d, length(T.f)) + T.f.end.slice(10);
    for (k in o || {}) if (o[k] !== null) e[k] = o[k];
    return e;
  }
  /* An event that is known from its first date on: all its dates in the days shown. */
  function place(v, key) {
    var T = v._made[key], long = Math.min(400, length(T.f) + 1), all = {}, d;
    take(v, function (e) { return e.event === key; });
    dates(T.f.start, T.f.rrule, add(v.from, -long), v.to).forEach(function (d) { all[d] = 1; });
    for (d in T.over) if (!all[d] && dates(T.f.start, T.f.rrule, d, add(d, 1)).length) all[d] = 1; // moved here from another week
    Object.keys(all).forEach(function (d) {
      if (T.stop && d >= T.stop || T.over[d] && T.over[d].cancelled) return;
      var e = occurrence(T, key, d);
      if (inside(v, e)) v.events.push(e);
    });
  }
  function template(s, from) {
    var f = put(put({}, EVENT), s);
    if (from) f = put(put(put({}, EVENT), from, ["id", "event", "date", "repeats", "changed", "guess", "cancelled"]), s);
    f.all_day = f.start.length === 10;
    if (!f.end) f.end = f.all_day ? add(f.start, 1) : later(f.start, 60);
    return { f: f, over: {} };
  }
  function later(t, min) { return new Date(ms(t) + (+t.slice(11, 13) * 60 + +t.slice(14, 16) + min) * 60000).toISOString().slice(0, 16); }
  /* "All dates", said from one of them: every date moves as far, and gets its time of day and length. */
  function shift(x, on, s) {
    var n = s.start ? gap(on, s.start) : 0, start = s.start || x.start, len = s.end ? gap(s.start || on, s.end) : null, was = length(x);
    x.start = add(x.start, n) + start.slice(10);
    x.end = add(x.start, len === null ? was : len) + (s.end || x.end).slice(10);
    return n;
  }
  function event(v, op, s, memo) {
    var key = op.key, made = v._made, T = made[key], mine, one, was, n, over;
    function of(e) { return e.event === key; }
    if (op.split) {
      mine = take(v, function (e) { return of(e) && e.date >= op.split; }).sort(function (a, b) { return a.date < b.date ? -1 : 1; });
      if (T) T.stop = op.split;
      if (op["delete"] || !mine.length) return count(v, key);
      one = mine[0];
      made[op.to] = template(s, one);
      mine.slice(1).forEach(function (e) { if (e.changed && (!s.start || s.start.slice(0, 10) === one.date)) made[op.to].over[e.date] = { start: e.start, end: e.end, title: e.title, location: e.location }; });
      place(v, op.to);
      count(v, key);
      return count(v, op.to);
    }
    if (op["delete"]) {
      mine = take(v, of);
      if (mine.length || T) keep(memo, "events/" + key, { list: mine, made: T });
      delete made[key];
      return count(v, key, true);
    }
    mine = v.events.filter(of);
    if (!T && !mine.length && (was = memo.gone["events/" + key])) { // taken away by mistake, and put back
      if (was.made) { T = made[key] = copy(was.made); place(v, key); }
      else was.list.forEach(function (e) { if (inside(v, e)) v.events.push(copy(e)); });
      mine = v.events.filter(of);
    }
    if (!T && !mine.length) {
      if (!s.start) return;
      T = made[key] = template(s);
      place(v, key);
    } else if (T || !mine[0].repeats) {
      if (!T) T = made[key] = template({}, mine[0]);
      if (op.occurrence && (s.start || s.end)) {
        n = s.start ? gap(op.occurrence, s.start) : 0;
        shift(T.f, op.occurrence, s);
        put(T.f, s, ["start", "end"]);
        if (n) {
          T.f.rrule = rulesDay(moved(T.f.rrule, n), T.f.start);
          over = T.over;
          T.over = {};
          Object.keys(over).forEach(function (d) { T.over[add(d, n)] = over[d]; });
        }
      } else {
        was = length(T.f);
        put(T.f, s);
        if (s.start && !s.end) T.f.end = add(T.f.start, was) + T.f.end.slice(10);
      }
      place(v, key);
    } else mine.forEach(function (e) {
      if (e.changed && e.date !== op.occurrence) return;
      if (op.occurrence && (s.start || s.end)) {
        n = shift(e, op.occurrence, s);
        put(e, s, ["start", "end"]);
        if (n) { e.rrule = moved(e.rrule, n); e.date = add(e.date, n); e.id = key + "@" + e.date; }
      } else put(e, s);
      e.guess = true;
    });
    count(v, key);
  }
  function override(v, op, s, memo) {
    var cut = op.key.lastIndexOf("@"), key = op.key.slice(0, cut), d = op.key.slice(cut + 1), T = v._made[key], out;
    if (op["delete"]) s = {};
    if (T) {
      T.over[d] = put(T.over[d] || {}, s);
      place(v, key);
      return count(v, key);
    }
    if (s.cancelled) {
      out = take(v, function (e) { return e.id === op.key; });
      if (out.length) keep(memo, op.key, out[0]);
      return count(v, key);
    }
    if (s.cancelled === false && memo.gone[op.key] && !v.events.some(function (e) { return e.id === op.key; })) v.events.push(copy(memo.gone[op.key]));
    v.events.forEach(function (e) { if (e.id === op.key) { put(e, s, ["cancelled"]); e.changed = e.guess = true; } });
    count(v, key);
  }
  /* The days left to an event, after an edit of it. */
  function count(v, key, gone) {
    var old = null, one;
    sort(v);
    v.countdowns = (v.countdowns || []).filter(function (c) { if (c.event === key) old = c; return c.event !== key; });
    if (gone) return;
    v.events.forEach(function (e) { if (e.event === key && e.countdown && e.start.slice(0, 10) >= v.today && (!one || e.start < one.start)) one = e; });
    if (!one && v._made[key] && v._made[key].f.countdown) one = dates(v._made[key].f.start, v._made[key].f.rrule, v.today, add(v.today, 800)).map(function (d) { return occurrence(v._made[key], key, d); })[0];
    if (one) v.countdowns.push({ event: key, title: one.title, date: one.start.slice(0, 10), days: gap(v.today, one.start), people: one.people });
    else if (old && !v.events.some(function (e) { return e.event === key; })) v.countdowns.push(old); // its date is not among those shown
    v.countdowns.sort(function (a, b) { return a.days - b.days; });
  }

  // ---- chores, stars and people ----

  /* The same as family/chores.py: whose turn it is on each date in the days shown. */
  function who(v, c) {
    var out = {}, first = v.settings && v.settings.week_start || 0, folk = (c.turns || []).filter(function (p) { return find(v.people, p) >= 0; }), begin, d, weeks, every = c.every || 1, alone = !(c.turns || []).length && find(v.people, c.person) >= 0 ? c.person : "";
    function week(d) { return add(d, -((wd(d) - first + 7) % 7)); }
    begin = week(c.from || "2001-01-01");
    for (d = c.from && c.from > v.from ? c.from : v.from; d < v.to && (!c.until || d <= c.until); d = add(d, 1)) {
      weeks = Math.floor(gap(begin, d) / 7);
      if (c.days && c.days.length && c.days.indexOf(wd(d)) < 0 || weeks % every) continue;
      out[d] = folk.length ? folk[(weeks / every % folk.length + folk.length) % folk.length] : alone;
    }
    return out;
  }
  function stars(v, person, n) { var i = find(v.people, person); if (i >= 0) v.people[i].stars = (v.people[i].stars || 0) + n; }
  function done(v, op, s) {
    var cut = op.key.lastIndexOf("@"), i = find(v.chores, op.key.slice(0, cut)), d = op.key.slice(cut + 1), c = v.chores[i], by;
    if (!c) return;
    if (!c.done) c.done = {};
    by = has(c.done, d) ? c.done[d] : null;
    if (op["delete"]) { if (by !== null) stars(v, by, -(c.stars || 0)); delete c.done[d]; return; }
    if (by !== null && by === s.person) return; // the server has it already
    if (by !== null) stars(v, by, -(c.stars || 0));
    c.done[d] = s.person || "";
    stars(v, s.person, s.stars === undefined ? c.stars || 0 : s.stars);
  }
  function spent(v, op, s, memo) {
    var was = memo.spent[op.key];
    if (op["delete"]) { if (was) stars(v, was.person, was.cost); return; }
    if (!was) memo.spent[op.key] = { person: s.person, cost: s.cost || 0 };
    stars(v, s.person, -(s.cost || 0));
  }
  function birthdays(v, p) {
    var d, m = /^(\d{4}|-)-(\d\d-\d\d)$/.exec(p.birthday || ""), day, i, days = v.days || (v.days = {});
    for (d in days) if (days[d].birthdays) {
      days[d].birthdays = days[d].birthdays.filter(function (b) { return b.person !== p.key; });
      if (!days[d].birthdays.length) delete days[d].birthdays;
    }
    if (!m || !v.from) return;
    for (i = +v.from.slice(0, 4); i <= +v.to.slice(0, 4); i++) {
      day = i + "-" + m[2];
      if (m[2] === "02-29" && add(i + "-02-28", 1).slice(5) !== "02-29") day = i + "-02-28";
      if (day < v.from || day >= v.to || m[1] !== "-" && i < +m[1]) continue;
      if (!days[day]) days[day] = {};
      (days[day].birthdays = days[day].birthdays || []).push({ person: p.key, name: p.name, age: m[1] === "-" ? null : i - +m[1] });
    }
  }

  // ---- everything that is a list of records ----

  var NEW = {
    people: { name: "", color: "#868e96", child: false, birthday: "", order: 0, stars: 0 }, chores: { title: "", person: "", days: [], stars: 0, order: 0, from: "", until: "", every: 1, turns: [], part: "" },
    rewards: { title: "", cost: 0, person: "" }, recipes: { title: "" }, lists: { title: "", order: 0 }, messages: { text: "", person: "", until: "" }, feeds: { name: "", color: "", person: "", state: "new", read_at: null, problem: "" }
  };
  var SHOWN = { people: "name", chores: "title", rewards: "title", recipes: "title", lists: "title", messages: "text", feeds: "url" }; // without it there is no new record
  function keep(memo, k, x) { var all = Object.keys(memo.gone); if (all.length > KEEP) delete memo.gone[all[0]]; memo.gone[k] = copy(x); }
  function record(v, op, s, memo) {
    var c = op.coll, list = v[c] || (v[c] = []), i = find(list, op.key), x, not = c === "feeds" ? ["url"] : c === "recipes" ? ["ingredients", "steps", "link", "servings"] : null;
    if (op["delete"]) { if (i >= 0) keep(memo, c + "/" + op.key, list.splice(i, 1)[0]); }
    else {
      if (i < 0) {
        x = memo.gone[c + "/" + op.key];
        if (!x && !s[SHOWN[c]]) return;
        x = x ? copy(x) : copy(NEW[c]);
        x.key = op.key;
        if (c === "lists") x.items = x.items || [];
        if (c === "chores") x.done = x.done || {};
        if (c === "messages") list.unshift(x); else list.push(x);
      } else x = list[i];
      put(x, s, not);
    }
    if (c === "people") { if (x) birthdays(v, x); else birthdays(v, { key: op.key }); }
    if (c === "chores" && x) x.who = who(v, x);
    if (c === "people") (v.chores || []).forEach(function (y) { y.who = who(v, y); });
    if (c === "recipes") list.sort(function (a, b) { return a.title.toLowerCase() < b.title.toLowerCase() ? -1 : 1; });
    else if (c !== "messages") v[c] = ordered(list);
  }
  function item(v, op, s, memo) {
    var i, j, x = null, from = null, to;
    for (i = 0; i < v.lists.length; i++) if ((j = find(v.lists[i].items, op.key)) >= 0) { from = v.lists[i]; x = from.items[j]; break; }
    if (op["delete"]) { if (x) { from.items.splice(j, 1); x.list = from.key; keep(memo, "items/" + op.key, x); } return; }
    if (!x) {
      x = memo.gone["items/" + op.key];
      if (!x && !s.text) return;
      x = put(x ? copy(x) : { key: op.key, text: "", done: false, order: 0, person: "", due: "", shelf: "" }, s);
    } else put(x, s);
    to = s.list || !from && x.list ? v.lists[find(v.lists, s.list || x.list)] : from;
    delete x.list;
    if (to === from) return;
    if (from) from.items.splice(j, 1);
    if (to) to.items = ordered(to.items.concat(x));
  }

  function apply(v, op, memo) {
    var s = op.set || {}, c = op.coll, x;
    if (!v._made) Object.defineProperty(v, "_made", { value: {} }); // the events that are known whole; not part of the view
    if (!memo.gone) { memo.gone = {}; memo.spent = {}; }
    if (c === "events") event(v, op, s, memo);
    else if (c === "overrides") override(v, op, s, memo);
    else if (c === "done") done(v, op, s);
    else if (c === "spent") spent(v, op, s, memo);
    else if (c === "items") item(v, op, s, memo);
    else if (c === "meals") {
      if (op["delete"]) delete v.meals[op.key];
      else {
        x = v.meals[op.key] || { title: "", notes: "", shopping: [], recipe: "" };
        put(x, s);
        if (!v.from || op.key >= v.from && op.key < v.to) v.meals[op.key] = x;
      }
    } else if (c === "settings") {
      for (x in s) v.settings[x] = s[x];
      if (s.week_start !== undefined) (v.chores || []).forEach(function (y) { y.who = who(v, y); });
    } else if (NEW[c]) record(v, op, s, memo);
  }

  var api = { apply: apply, dates: dates, who: who };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Guess = api;
})(this);
