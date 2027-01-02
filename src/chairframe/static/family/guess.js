/* What an edit will look like, until the server has said so, or for as long as it is away. The server is right; this only has to be right for
   what the pages can do (tests/test_family_js.py compares the two). No page here, no network.
   Guess.apply(view, op, memo) changes the view, which must be a copy. memo: one object, kept by the caller, for what may have to come back. */
(function (root) {
  "use strict";
  var DAY = 86400000, NAMES = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"], KEEP = 600;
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
  /* A rule the pages can make, and follow; others come from linked calendars. */
  function plain(r) {
    var k, by = r.BYDAY ? r.BYDAY.split(",") : null;
    for (k in r) if (["FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "BYMONTH", "UNTIL", "COUNT", "WKST"].indexOf(k) < 0) return false;
    if (by && r.FREQ === "MONTHLY" && !r.BYMONTHDAY && !r.BYMONTH) return /^[+-]?[1-5][A-Z][A-Z]$/.test(r.BYDAY); // "the second Tuesday"
    if (by && (r.FREQ !== "WEEKLY" || by.some(function (x) { return NAMES.indexOf(x) < 0; }))) return false;
    if (r.FREQ !== "MONTHLY" && r.FREQ !== "YEARLY" && (r.BYMONTHDAY || r.BYMONTH) || r.FREQ === "MONTHLY" && r.BYMONTH) return false;
    return !/[,-]/.test((r.BYMONTHDAY || "") + (r.BYMONTH || ""));
  }
  function last(r) { return r.UNTIL ? r.UNTIL.slice(0, 4) + "-" + r.UNTIL.slice(4, 6) + "-" + r.UNTIL.slice(6, 8) : "9999"; }
  function months(a, b) { return (+b.slice(0, 4) - +a.slice(0, 4)) * 12 + +b.slice(5, 7) - +a.slice(5, 7); }
  function size(month) { return new Date(Date.UTC(+month.slice(0, 4), +month.slice(5, 7), 0)).getUTCDate(); }
  /* The date of "2TU" or "-1FR" in a month, or null. */
  function numbered(by, month) {
    var n = parseInt(by, 10), days = size(month), first = month.slice(0, 7) + "-01", d = 1 + (NAMES.indexOf(by.slice(-2)) - wd(first) + 7) % 7 + 7 * (n - 1);
    if (n < 0) d = days - (wd(month.slice(0, 8) + days) - NAMES.indexOf(by.slice(-2)) + 7) % 7 + 7 * (n + 1);
    return d > 0 && d <= days ? add(first, d - 1) : null;
  }
  /* Whether the rule itself has this date, counted from another of its dates, `one`, before or after it. */
  function match(r, one, d) {
    var step = +(r.INTERVAL || 1), n, week;
    if (r.FREQ === "DAILY") return gap(one, d) % step === 0;
    if (r.FREQ === "WEEKLY") {
      week = NAMES.indexOf(r.WKST || "MO");
      n = Math.floor(gap(add(one, -((wd(one) - week + 7) % 7)), d) / 7);
      return n % step === 0 && (r.BYDAY ? r.BYDAY.split(",").indexOf(NAMES[wd(d)]) >= 0 : wd(d) === wd(one));
    }
    if (r.BYDAY ? numbered(r.BYDAY, d) !== d : +d.slice(8, 10) !== +(r.BYMONTHDAY || one.slice(8, 10))) return false;
    n = months(one, d);
    if (r.FREQ === "MONTHLY") return n % step === 0;
    return +d.slice(5, 7) === +(r.BYMONTH || one.slice(5, 7)) && (+d.slice(0, 4) - +one.slice(0, 4)) % step === 0;
  }
  /* The dates of a rule in [from, to). The first date always counts, also when the rule would leave it out. Of a rule the pages cannot follow only that. */
  function dates(start, rule, from, to) {
    var r = parts(rule), first = start.slice(0, 10), out = [], count = 1, d, stop;
    if (first >= from && first < to) out.push(first);
    if (!rule || !plain(r)) return out;
    stop = last(r);
    d = add(first, 1);
    if (!r.COUNT && from > d) d = from;
    for (; d < to && d <= stop; d = add(d, 1)) {
      if (!match(r, first, d)) continue;
      if (r.COUNT && ++count > +r.COUNT) break;
      if (d >= from) out.push(d);
    }
    return out;
  }
  function until(rule, day) { return rule.replace(/(UNTIL=)\d{8}/, "$1" + day.replace(/-/g, "")); }
  /* The series after its date `on` went to `day`: { rule, where(date) → its new date, or null, odd: not known }. As recur.moved in the server. */
  function move(rule, on, day) {
    var n = gap(on, day), r = parts(rule), far, dom, was, by;
    function later(d) { return add(d, n); }
    function near(d) { // the first date, where the rule has none: in the same month (or year) as before, as that counts
      var x = add(d, n), year = r.FREQ === "YEARLY", m = 12 * +d.slice(0, 4) + +d.slice(5, 7) - 1 + months(on, day), y = +d.slice(0, 4) + +day.slice(0, 4) - +on.slice(0, 4);
      var a = year ? y + "-01-01" : Math.floor(m / 12) + "-" + ("0" + (m % 12 + 1)).slice(-2) + "-01", b = year ? y + "-12-31" : a.slice(0, 8) + size(a);
      return x < a ? a : x > b ? b : x;
    }
    if (!n || !rule) return { rule: rule, where: later };
    was = +(r.BYMONTHDAY || on.slice(8, 10));
    if (plain(r) && !r.BYDAY && (r.FREQ === "MONTHLY" || r.FREQ === "YEARLY") && (was !== +on.slice(8, 10) || r.BYMONTH && +r.BYMONTH !== +on.slice(5, 7))) return { rule: rule, where: function (d) { return d; } }; // the first date, which is none of the rule's
    if (r.UNTIL) rule = until(rule, add(last(r), n));
    if (!plain(r)) return { rule: rule, where: later, odd: true };
    if (r.FREQ === "DAILY" || r.FREQ === "WEEKLY") {
      if (r.BYDAY) rule = rule.replace(/BYDAY=[A-Z,]+/, "BYDAY=" + r.BYDAY.split(",").map(function (x) { return NAMES[(NAMES.indexOf(x) + n % 7 + 7) % 7]; }).join(","));
      if (r.BYDAY && r.INTERVAL > 1) rule = rule.replace(/;?WKST=[A-Z]+/, "") + ";WKST=" + NAMES[(NAMES.indexOf(r.WKST || "MO") + n % 7 + 7) % 7]; // which week a day belongs to stays
      return { rule: rule, where: later };
    }
    if (r.BYDAY) {
      if (numbered(r.BYDAY, on) !== on) return { rule: rule, where: later, odd: true };
      by = Math.floor((+day.slice(8, 10) - size(day) - 1) / 7);
      dom = Math.ceil(+day.slice(8, 10) / 7);
      by = (parseInt(r.BYDAY, 10) === by || dom === 5 ? by : dom) + NAMES[wd(day)];
      return { rule: rule.replace(/BYDAY=[^;]+/, "BYDAY=" + by), where: function (d) {
        var m = 12 * +d.slice(0, 4) + +d.slice(5, 7) - 1 + months(on, day);
        return numbered(r.BYDAY, d) === d ? numbered(by, Math.floor(m / 12) + "-" + ("0" + (m % 12 + 1)).slice(-2) + "-01") : near(d);
      } };
    }
    dom = day.slice(8, 10);
    far = r.FREQ === "MONTHLY" ? months(on, day) : 12 * (+day.slice(0, 4) - +on.slice(0, 4));
    if (r.BYMONTHDAY) rule = rule.replace(/BYMONTHDAY=\d+/, "BYMONTHDAY=" + +dom);
    if (r.BYMONTH) rule = rule.replace(/BYMONTH=\d+/, "BYMONTH=" + +day.slice(5, 7));
    return { rule: rule, where: function (d) {
      var m, to;
      if (+d.slice(8, 10) !== was) return near(d);
      m = +d.slice(0, 4) * 12 + (r.FREQ === "MONTHLY" ? +d.slice(5, 7) : +day.slice(5, 7)) - 1 + far;
      to = Math.floor(m / 12) + "-" + ("0" + (m % 12 + 1)).slice(-2) + "-" + dom;
      return add(to, 0) === to ? to : null; // the 31st in a month without one
    } };
  }

  // ---- events ----

  /* What is known of an event that was edited, by its key in v._made:
     f: its fields; over: what is different on single dates; gone: deleted; split: what of it became another event, by date.
     all: it is known whole. Else it is read from the days shown: `first`, whether f.start is its first date (it is one of its dates in any case);
     sure: dates that are there; absent: dates of the rule that are not (taken away, or before the first); any other may be either.
     ended: those that are absent because the rule has had its COUNT, as far as can be seen;
     vague: dates with something of their own that cannot be seen; unsure: all of it. Such an event is shown with `unsure`: it waits for the server. */
  var EVENT = { title: "", location: "", notes: "", people: [], remind: [], countdown: false, tz: "", rrule: "", feed: "", all_day: false };
  var OWN = ["id", "event", "date", "repeats", "changed", "guess", "unsure", "cancelled", "minutes"], WIDE = 70, FAR = 800;
  function day(t) { return t.slice(0, 10); }
  function instant(t) { return ms(t) + (t.length > 10 ? (+t.slice(11, 13) * 60 + +t.slice(14, 16)) * 60000 : 0); }
  function plus(t, by) { return new Date(instant(t) + by).toISOString().slice(0, t.length > 10 ? 16 : 10); }
  function kind(t, all, end) { return all && t.length > 10 ? add(t, end && t.slice(11) !== "00:00" ? 1 : 0) : all || t.length > 10 ? t : t + "T00:00"; }
  function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
  function inside(v, e) {
    var end = day(e.end);
    return !v.from || day(e.start) < v.to && (day(e.start) >= v.from || end > v.from || end === v.from && e.end.length > 10 && e.end.slice(11) > "00:00");
  }
  function sort(v) { v.events.sort(function (a, b) { return a.start < b.start ? -1 : a.start > b.start ? 1 : a.title < b.title ? -1 : a.title > b.title ? 1 : a.id < b.id ? -1 : 1; }); }
  function take(v, key) { v.events = v.events.filter(function (e) { return e.event !== key; }); }

  /* The dates its pattern has in [from, to), also those that were taken away. */
  function pattern(T, from, to) {
    var r = parts(T.f.rrule), first = day(T.f.start), out, d, stop;
    if (T.all) return dates(T.f.start, T.f.rrule, from, to);
    if (!T.f.rrule || !plain(r)) return Object.keys(T.sure).filter(function (d) { return d >= from && d < to && d <= last(r); }).sort();
    out = [];
    stop = last(r);
    for (d = T.first && first > from ? first : from; d < to; d = add(d, 1)) if (T.first && d === first || d <= stop && match(r, first, d)) out.push(d);
    return out;
  }
  function has1(T, d) { return pattern(T, d, add(d, 1)).length > 0; }
  function known(T, d) { return !T.unsure && !T.vague[d] && !!(T.all || T.sure[d] || T.over[d]); }
  function own(T, d) { return Object.keys(T.over[d] || {}).filter(function (k) { return k !== "cancelled"; }); }
  function occurrence(T, key, d) {
    var e = {}, o = T.f.rrule && T.over[d] || {}, k, start = d ? add(d, T.lag || 0) + T.f.start.slice(10) : T.f.start, long = instant(T.f.end) - instant(T.f.start);
    put(e, T.f);
    e.id = T.f.rrule ? key + "@" + d : key;
    e.event = key;
    e.date = T.f.rrule ? d : null;
    e.repeats = !!T.f.rrule;
    e.changed = e.repeats && (own(T, d).length > 0 || !!T.vague[d]);
    e.guess = true;
    if (e.repeats ? !known(T, d) : T.unsure) e.unsure = true;
    for (k in o) if (k !== "cancelled") e[k] = o[k];
    e.start = o.start || start;
    e.all_day = o.start ? o.start.length === 10 : T.f.all_day;
    e.end = o.end || plus(e.start, long);
    if (e.end < e.start) e.end = e.start;
    return e;
  }
  function place(v, key) {
    var T = v._made[key], wide, all = {}, d;
    take(v, key);
    if (T.gone) return;
    if (!T.f.rrule) { d = occurrence(T, key); if (inside(v, d)) v.events.push(d); return; }
    wide = Math.min(400, gap(T.f.start, T.f.end) + 2);
    pattern(T, add(v.from, -wide), add(v.to, 2)).forEach(function (d) { all[d] = 1; });
    for (d in T.over) if (!all[d] && has1(T, d)) all[d] = 1; // moved here from another week
    Object.keys(all).forEach(function (d) {
      var e;
      if (T.absent[d] || T.over[d] && T.over[d].cancelled) return;
      e = occurrence(T, key, d);
      if (inside(v, e)) v.events.push(e);
    });
  }
  function made(f, all) { return { f: f, over: {}, sure: {}, absent: {}, ended: {}, vague: {}, split: {}, all: all, first: all, gone: false }; }
  function only(f, keep) { var out = {}, d; for (d in f) if (keep(d)) out[d] = f[d]; return out; }

  /* What the days shown tell of an event that is in them. */
  function learn(v, key) {
    var mine = v.events.filter(function (e) { return e.event === key; }), base, T, r, fit, odd, old, k;
    if (!mine.length) return null;
    base = mine.filter(function (e) { return !e.changed; })[0] || mine[0];
    T = made(put(put({}, EVENT), copy(base), OWN), !base.repeats);
    if (T.all) return T;
    T.lag = base.changed ? 0 : gap(base.date, base.start);
    T.bare = base.changed; // no date has the fields of the series itself
    r = parts(T.f.rrule);
    odd = !plain(r);
    fit = mine.filter(function (e) { return odd || match(r, e.date, e.date); })[0] || mine[0];
    mine.forEach(function (e) { if (!odd && (!match(r, fit.date, e.date) || e.date > last(r))) { fit = e; T.first = true; } }); // only a first date can be one that its rule does not have
    T.first = T.first || !odd && !match(r, fit.date, fit.date);
    T.f.start = fit.date + base.start.slice(10);
    T.f.end = plus(T.f.start, instant(base.end) - instant(base.start));
    mine.forEach(function (e) {
      var x, k, o = {};
      T.sure[e.date] = 1;
      if (!e.changed) return;
      x = occurrence(T, key, e.date);
      ["title", "location", "notes", "people", "remind", "countdown"].forEach(function (k) { if (e[k] !== undefined && !same(e[k], x[k])) o[k] = e[k]; });
      if (e.start !== x.start || e.end !== x.end) { o.start = e.start; o.end = e.end; }
      T.over[e.date] = o;
      for (k in o) return;
      T.vague[e.date] = 1;
    });
    if (odd) return T;
    pattern(T, add(v.from, -3), add(v.to, 3)).forEach(function (d) { if (!T.sure[d] && inside(v, occurrence(T, key, d))) T.absent[d] = 1; });
    if (r.COUNT) for (k in T.absent) if (Object.keys(T.sure).every(function (d) { return d < k; })) T.ended[k] = 1;
    old = (v.countdowns || []).filter(function (c) { return c.event === key; })[0];
    if (old && T.f.countdown && !T.lag) { // the next one, and none before it
      pattern(T, v.today, old.date).forEach(function (d) { if (!T.sure[d]) T.absent[d] = 1; });
      if (has1(T, old.date) && !T.absent[old.date]) T.sure[old.date] = 1;
    }
    return T;
  }
  /* The event as it is known now; from an earlier look at it, when it is not in the days shown. */
  function get(v, key, memo, op) {
    var T = v._made[key], was;
    if (T) return T;
    if ((T = learn(v, key))) { v._made[key] = T; keep(memo, "seen/" + key, T); return T; }
    if ((was = lost(memo, "events/" + key, op))) return (v._made[key] = copy(was));
    if (!(was = lost(memo, "seen/" + key, op))) return null;
    T = v._made[key] = copy(was);
    if (!T.f.rrule) { T.unsure = true; return T; }
    T.all = false;
    T.sure = {};
    T.over = {};
    pattern(T, add(v.from, -3), add(v.to, 3)).forEach(function (d) { if (inside(v, occurrence(T, key, d))) T.absent[d] = 1; }); // else it would have been there
    return T;
  }
  /* A date, or a whole event, that a split has given to another event since. */
  function follow(v, key, d) {
    var i, T, days;
    for (i = 0; i < 100; i++) {
      T = v._made[key];
      if (!T || d === undefined && !T.gone) break;
      if (d === undefined) d = day(T.f.start);
      days = Object.keys(T.split).filter(function (x) { return x <= d; }).sort();
      if (!days.length || !T.gone && has1(T, d) || v._made[T.split[days[days.length - 1]]].gone) break;
      key = T.split[days[days.length - 1]];
    }
    return key;
  }

  /* Puts `s` on a series, said of its date `on`: every date goes as far as this one, and gets its time of day and length. As _Work.shift in the server. */
  function shift(v, T, on, s) {
    var to, n, m, sure = {}, absent = {}, ended = {}, more = false, vague = {}, maybe = {}, over = {}, start, was = T.f, span = v.from || v.today, i;
    if (T.bare) T.unsure = true;
    if (s.start) {
      to = add(s.start, -(T.lag || 0));
      n = gap(on, to);
      m = move(was.rrule, on, to);
      more = !!s.rrule && parts(s.rrule).COUNT !== parts(was.rrule).COUNT; // it goes on after what was the end
      if (n || s.rrule !== undefined) {
        pattern(T, add(span, -WIDE), add(v.to || v.today, WIDE)).concat(Object.keys(T.sure)).forEach(function (d) {
          var x = m.where(d);
          if (!x) return;
          if (T.ended[d] && !more) ended[x] = 1;
          if (T.absent[d] && !(T.ended[d] && more)) absent[x] = 1;
          else if (known(T, d)) sure[x] = 1;
          else maybe[x] = 1;
        });
        Object.keys(T.over).forEach(function (d) {
          var x = m.where(d), o = T.over[d], by = x ? gap(d, x) : 0;
          if (!x) return;
          over[x] = o;
          if (o.start) o.start = add(o.start, by) + o.start.slice(10);
          if (o.end) o.end = add(o.end, by) + o.end.slice(10);
          if (T.vague[d]) vague[x] = 1;
        });
        T.sure = sure;
        T.absent = absent;
        T.ended = ended;
        T.vague = vague;
        T.over = over;
      }
      if (m.odd || T.lag) T.unsure = true; // a rule we cannot follow, or a time zone of its own
      if (n && /FREQ=(MONTHLY|YEARLY).*(UNTIL|COUNT)=/.test(was.rrule) && (months(on, to) || Math.max(+on.slice(8, 10), +to.slice(8, 10)) > 28)) T.unsure = true; // it ends in the same month: how many dates that is, the server says
      start = on === day(was.start) || !T.first ? to : m.where(day(was.start));
      T.f = put(copy(was), s, ["start", "end", "rrule"]);
      T.f.rrule = s.rrule === undefined || s.rrule === null ? m.rule : s.rrule;
      if (!start) for (i = 1; !start && i < 100; i++) start = dates(to, T.f.rrule.replace(/;?(UNTIL|COUNT)=[^;]*/g, ""), add(m.where(on), 1), add(to, 400 * i)).filter(function (d) { return d > day(was.start); })[0]; // the 31st, in a month without one
      T.f.start = start + s.start.slice(10);
      T.f.end = plus(T.f.start, s.end ? instant(s.end) - instant(s.start) : instant(was.end) - instant(was.start));
      T.f.all_day = s.start.length === 10;
      if (T.first && (n || s.rrule !== undefined)) pattern(T, add(span, -WIDE), add(v.to || v.today, WIDE)).forEach(function (d) { if (!maybe[d] && !T.absent[d]) T.sure[d] = 1; }); // no date of before went there
    } else put(T.f, s, ["start", "end"]);
  }

  /* `set` on the event itself. As fields._event in the server. */
  function merge(f, s) {
    var all = s.all_day !== undefined && s.all_day !== null ? s.all_day : s.start || !f.start ? (s.start || "").length === 10 : f.all_day, was = f.start && f.end && f.all_day === all ? instant(f.end) - instant(f.start) : all ? DAY : 3600000;
    var from = f.start && day(f.start), end = s.end || f.end;
    put(f, s);
    f.all_day = all;
    f.start = kind(f.start, all);
    f.end = end ? kind(end, all, true) : plus(f.start, was);
    if (f.end < f.start || all && f.end === f.start) f.end = plus(f.start, Math.max(was, all ? DAY : 0));
    if (f.rrule && from && !s.rrule && from !== day(f.start) && !match(parts(f.rrule), day(f.start), day(f.start))) f.rrule = until(move(f.rrule, from, day(f.start)).rule, last(parts(f.rrule)));
  }

  function event(v, op, s, memo) {
    var key = op.split || op.occurrence ? op.key : follow(v, op.key), T, U, on, first, one, k, x;
    get(v, op.key, memo, op);
    if (op.split || op.occurrence) key = follow(v, op.key, op.split || op.occurrence);
    T = get(v, key, memo, op);
    if (!T) {
      if (op.split || op.occurrence || op["delete"] || !s.start || s.title === undefined) return aside(v, op, s);
      T = v._made[key] = made(put({}, EVENT), true);
      T.f.start = T.f.end = "";
      merge(T.f, s);
      memo.made["events/" + key] = memo.made["seen/" + key] = op.id;
      if (!plain(parts(T.f.rrule)) && T.f.rrule) T.unsure = true;
    } else if (op["delete"] && !op.split) {
      if (T.gone) return;
      T.gone = true;
      keep(memo, "events/" + key, T);
    } else if (op.split) {
      if (T.gone && op["delete"] || !T.f.rrule) return;
      T.gone = false;
      first = pattern(T, op.split, add(op.split, FAR))[0];
      if (!first) return;
      one = T.first && first === day(T.f.start);
      if (op["delete"] && one) return event(v, { key: key, "delete": true }, {}, memo);
      x = known(T, first);
      U = copy(T);
      U.first = true;
      delete U.f.invited; // what is split off is the home's own
      U.split = {};
      ["over", "sure", "absent", "ended", "vague"].forEach(function (k) {
        U[k] = only(U[k], function (d) { return d >= first; });
        if (!one) T[k] = only(T[k], function (d) { return d < first; });
      });
      if (!x) { U.unsure = true; U.absent = {}; } // said of a date that may not be there: then the server begins at the next
      x = parts(T.f.rrule).COUNT;
      if (x && (T.all || Object.keys(U.ended).length)) {
        x = Math.max(1, T.all ? x - pattern(T, day(T.f.start), first).length : pattern(U, first, Object.keys(U.ended).sort()[0]).length);
        if (s.rrule && parts(s.rrule).COUNT === parts(T.f.rrule).COUNT) s = put(copy(s), { rrule: s.rrule.replace(/COUNT=\d+/, "COUNT=" + x) });
        U.f.rrule = U.f.rrule.replace(/COUNT=\d+/, "COUNT=" + x);
      }
      U.f.start = first + T.f.start.slice(10);
      U.f.end = plus(U.f.start, instant(T.f.end) - instant(T.f.start));
      if (one) T.gone = true;
      else {
        x = add(first, -1);
        if (x > last(parts(T.f.rrule))) x = last(parts(T.f.rrule));
        T.f.rrule = T.f.rrule.replace(/;?(UNTIL|COUNT)=[^;]*/g, "") + ";UNTIL=" + x.replace(/-/g, "") + (T.f.all_day ? "" : "T235959");
      }
      if (!op["delete"]) {
        T.split[first] = op.to;
        v._made[op.to] = U;
        shift(v, U, first, s);
        place(v, op.to);
        count(v, op.to);
      }
    } else if (op.occurrence && T.f.rrule) {
      T.gone = false;
      on = op.occurrence;
      if (!known(T, on)) T.unsure = true;
      x = T.over[on] || {};
      one = occurrence({ f: T.f, over: {}, vague: {}, sure: {}, lag: T.lag }, key, on);
      if (s.start || s.end) {
        s = copy(s);
        one.end = x.end || plus(x.start || one.start, instant(one.end) - instant(one.start));
        one.start = x.start || one.start;
        if (!s.start) s.start = one.start;
        else if (!s.end) s.end = plus(s.start, instant(one.end) - instant(one.start));
      }
      for (k in s) delete x[k];
      shift(v, T, on, s);
      for (k in T.over) if (!Object.keys(T.over[k]).length && !T.vague[k]) delete T.over[k];
    } else {
      T.gone = false;
      if (T.all) merge(T.f, s);
      else { put(T.f, s); if (T.bare) T.unsure = true; }
    }
    // Dates there of its own again: from now on they are what is meant, not those it once gave away
    if (!T.gone) for (x in T.split) if (T.f.rrule ? pattern(T, x, add(x, FAR)).length : day(T.f.start) >= x) delete T.split[x];
    place(v, key);
    count(v, key);
  }
  function aside(v, op, s) { // an event that is not in the days shown, but may be among those that are counted down to
    v.countdowns = (v.countdowns || []).filter(function (c) {
      if (c.event !== op.key) return true;
      if (s.title && !op.split) c.title = s.title;
      return !(op["delete"] && (!op.split || op.split <= c.date)) && s.countdown !== false;
    });
  }
  function override(v, op, s, memo) {
    var cut = op.key.lastIndexOf("@"), key = op.key.slice(0, cut), d = op.key.slice(cut + 1), T, o, k, was;
    get(v, key, memo, op);
    key = follow(v, key, d);
    T = get(v, key, memo, op);
    if (!T) { if (s.cancelled) v.countdowns = (v.countdowns || []).filter(function (c) { return c.event !== key || c.date !== d; }); return; }
    if (T.gone || !T.f.rrule) return;
    if (!known(T, d) && !T.absent[d]) T.vague[d] = 1; // shown without knowing
    o = T.over[d] || (T.over[d] = {});
    if (op["delete"]) { delete T.over[d]; delete T.vague[d]; }
    else {
      if (s.cancelled && !T.absent[d]) keep(memo, op.key, { over: o, sure: known(T, d) });
      if (s.cancelled === false && (T.absent[d] || !has1(T, d))) { // taken away by mistake, and put back
        delete T.absent[d];
        if ((was = memo.gone[op.key])) put(o, copy(was.over));
        if (!was || !was.sure) T.vague[d] = 1;
        if (!plain(parts(T.f.rrule))) T.sure[d] = T.vague[d] = 1;
      }
      for (k in s) if (s[k] === null || k === "cancelled" && !s[k]) delete o[k]; else o[k] = s[k];
      if (!Object.keys(o).length && !T.all && !T.sure[d] && !T.vague[d]) T.sure[d] = 1;
    }
    place(v, key);
    count(v, key);
  }
  /* The days left to the next date of an event, after an edit of it. */
  function count(v, key) {
    var T = v._made[key], one = null, i, all;
    function better(d) {
      var e;
      if (T.absent[d] || T.over[d] && T.over[d].cancelled) return false;
      e = occurrence(T, key, d);
      if (!e.countdown || day(e.start) < v.today) return false;
      if (!one || e.start < one.start) one = e;
      return true;
    }
    sort(v);
    v.countdowns = (v.countdowns || []).filter(function (c) { return c.event !== key; });
    if (T.gone) return;
    if (!T.f.rrule) better();
    else {
      Object.keys(T.over).forEach(function (d) { if (has1(T, d)) better(d); });
      if (T.f.countdown) for (all = pattern(T, add(v.today, -1), add(v.today, FAR)), i = 0; i < all.length; i++) if (!(T.over[all[i]] || {}).start && better(all[i])) break;
    }
    if (!one) return;
    v.countdowns.push({ event: key, title: one.title, date: day(one.start), days: gap(v.today, one.start), people: one.people });
    i = v.countdowns[v.countdowns.length - 1];
    if (one.unsure) i.unsure = true;
    Object.defineProperty(i, "at", { value: one.start });
    function at(c) { return kind(c.at || v.events.filter(function (e) { return e.event === c.event && day(e.start) === c.date; }).map(function (e) { return e.start; })[0] || c.date, false); }
    v.countdowns.sort(function (a, b) { var x = at(a) + a.title, y = at(b) + b.title; return a.days - b.days || (x < y ? -1 : x > y ? 1 : a.event < b.event ? -1 : 1); });
    v.countdowns = v.countdowns.slice(0, 5); // as many as the server shows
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
  function stars(v, person, n) { var i = find(v.people, person); if (i >= 0) v.people[i].stars = (v.people[i].stars || 0) + n; else v._owed[person] = (v._owed[person] || 0) + n; }
  /* v._paid: the stars a tick gave, where they are not those of the chore now. */
  function done(v, op, s) {
    var cut = op.key.lastIndexOf("@"), c = v.chores[find(v.chores, op.key.slice(0, cut))], d = op.key.slice(cut + 1), by, paid, now;
    if (!c) return;
    if (!c.done) c.done = {};
    by = has(c.done, d) ? c.done[d] : null;
    paid = by === null ? 0 : has(v._paid, op.key) ? v._paid[op.key] : c.gave && has(c.gave, d) ? c.gave[d] : c.stars || 0;
    if (by !== null) stars(v, by, -paid);
    if (op["delete"]) { delete c.done[d]; delete v._paid[op.key]; return; }
    now = typeof s.stars === "number" ? s.stars : by === null ? c.stars || 0 : paid;
    c.done[d] = s.person !== undefined ? s.person || "" : by === null ? (c.who || {})[d] || "" : by;
    v._paid[op.key] = now;
    stars(v, c.done[d], now);
  }
  function spent(v, op, s, memo) {
    var now = v._spent[op.key], was = now === undefined ? memo.spent[op.key] : now, i, r;
    if (op["delete"]) { if (was) stars(v, was.person, was.cost); v._spent[op.key] = null; return; }
    if (now) return;
    r = v.rewards[find(v.rewards, s.reward)] || {};
    if (was && s.cost === undefined) s = was;
    was = { person: s.person, cost: (s.cost === undefined ? r.cost : s.cost) || 0 };
    i = find(v.people, was.person);
    if (i < 0 || (v.people[i].stars || 0) < was.cost) return; // it will be refused
    memo.spent[op.key] = v._spent[op.key] = was;
    stars(v, was.person, -was.cost);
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
    for (d in days) if (days[d].birthdays) days[d].birthdays.sort(function (a, b) { return find(v.people, a.person) - find(v.people, b.person); });
  }

  // ---- everything that is a list of records ----

  var NEW = {
    people: { name: "", color: "#868e96", child: false, birthday: "", order: 0, stars: 0 }, chores: { title: "", person: "", days: [], stars: 0, order: 0, from: "", until: "", every: 1, turns: [], part: "" },
    rewards: { title: "", cost: 0, person: "" }, recipes: { title: "" }, lists: { title: "", order: 0 }, messages: { text: "", person: "", until: "" }, feeds: { name: "", color: "", person: "", state: "new", read_at: null, problem: "" }
  };
  var SHOWN = { people: "name", chores: "title", rewards: "title", recipes: "title", lists: "title", messages: "text", feeds: "url" }; // without it there is no new record
  function keep(memo, k, x) { var all = Object.keys(memo.gone); if (all.length > KEEP) delete memo.gone[all[0]]; memo.gone[k] = copy(x); }
  /* Back to its place among those with the same order: `at` is where it was. */
  function back(list, x, at) { list.splice(at === undefined ? list.length : at, 0, x); }
  /* What is remembered of a record that is not there. Not for the edit that made it: that one begins anew each time the outbox is laid on a view. */
  function lost(memo, id, op) { return op.id !== undefined && memo.made[id] === op.id ? null : memo.gone[id]; }
  function record(v, op, s, memo) {
    var c = op.coll, id = c + "/" + op.key, list = v[c] || (v[c] = []), i = find(list, op.key), x, was, d, not = c === "feeds" ? ["url"] : c === "recipes" ? ["ingredients", "steps", "link", "servings"] : null;
    if (op["delete"]) {
      if (i >= 0) { keep(memo, id, { x: list[i], at: i }); list.splice(i, 1); }
      if (c === "recipes") Object.keys(v.meals || {}).forEach(function (m) { if (v.meals[m].recipe === op.key) { v.meals[m].recipe = ""; memo.recipe[m] = op.key; } });
    } else {
      if (i < 0) {
        was = lost(memo, id, op);
        if (!was && !s[SHOWN[c]]) return;
        x = was ? copy(was.x) : copy(NEW[c]);
        if (!was) memo.made[id] = op.id;
        x.key = op.key;
        if (c === "lists") x.items = x.items || [];
        if (c === "chores") x.done = x.done || {};
        back(list, x, was ? was.at : c === "messages" ? 0 : undefined);
        if (c === "people" && v._owed[op.key]) { x.stars += v._owed[op.key]; delete v._owed[op.key]; } // what went on while they were away
        if (c === "recipes") for (d in memo.recipe) if (memo.recipe[d] === op.key && v.meals[d] && !v.meals[d].recipe) v.meals[d].recipe = op.key;
      } else x = list[i];
      if (c === "chores" && s.stars !== undefined) for (d in x.done) if (!has(v._paid, op.key + "@" + d) && !(x.gave && has(x.gave, d))) v._paid[op.key + "@" + d] = x.stars || 0; // what is ticked keeps what it gave
      if (c === "messages" && i > 0 && s.text !== undefined && s.text !== x.text) { list.splice(i, 1); list.unshift(x); } // written now: the newest
      put(x, s, not);
    }
    if (c === "people") { if (x) birthdays(v, x); else birthdays(v, { key: op.key }); }
    if (c === "chores" && x) {
      if (x.from && x.until && x.until < x.from) x[s.from !== undefined && s.until === undefined ? "until" : "from"] = "";
      x.who = who(v, x);
      if (v.from && ((x.from || v.from) >= v.to || (x.until || v.from) < v.from)) { keep(memo, id, { x: x, at: find(list, op.key) }); list.splice(find(list, op.key), 1); } // not in these days
    }
    if (c === "messages" && x) {
      if (!x.until) x.until = add(v.today, 7);
      if (x.until < v.today) list.splice(find(list, op.key), 1);
    }
    if (c === "people") (v.chores || []).forEach(function (y) { y.who = who(v, y); });
    if (c === "recipes") list.sort(function (a, b) { var x = a.title.toLowerCase(), y = b.title.toLowerCase(); return x < y ? -1 : x > y ? 1 : a.key < b.key ? -1 : 1; });
    else if (c !== "messages") v[c] = ordered(list);
  }
  function item(v, op, s, memo) {
    var i, j, x = null, from = null, to, was, at;
    for (i = 0; i < v.lists.length; i++) if ((j = find(v.lists[i].items, op.key)) >= 0) { from = v.lists[i]; x = from.items[j]; break; }
    if (op["delete"]) { if (x) { from.items.splice(j, 1); keep(memo, "items/" + op.key, { x: x, list: from.key, at: j }); } return; }
    if (!x) {
      was = lost(memo, "items/" + op.key, op);
      if (!was && !s.text) return;
      if (!was) memo.made["items/" + op.key] = op.id;
      x = put(was ? copy(was.x) : { key: op.key, text: "", done: false, order: 0, person: "", due: "", shelf: "" }, s, ["list"]);
    } else put(x, s, ["list"]);
    at = s.list || !from && was && was.list;
    to = at ? v.lists[find(v.lists, at)] : from;
    if (to !== from) {
      if (from) from.items.splice(j, 1);
      if (to) back(to.items, x, was && was.list === to.key ? was.at : undefined);
    }
    if (to) to.items = ordered(to.items);
  }

  function apply(v, op, memo) {
    var s = op.set || {}, c = op.coll, x;
    if (!v._made) Object.defineProperty(v, "_made", { value: {} }); // see EVENT; not part of the view
    ["_paid", "_spent", "_owed"].forEach(function (k) { if (!v[k]) Object.defineProperty(v, k, { value: {} }); });
    if (!memo.gone) { memo.gone = {}; memo.spent = {}; memo.made = {}; memo.recipe = {}; }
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
        if (s.recipe !== undefined) delete memo.recipe[op.key];
        if (!v.from || op.key >= v.from && op.key < v.to) v.meals[op.key] = x;
      }
    } else if (c === "settings") {
      for (x in s) v.settings[x] = s[x];
      if (s.week_start !== undefined) (v.chores || []).forEach(function (y) { y.who = who(v, y); });
    } else if (NEW[c]) record(v, op, s, memo);
  }

  var api = { apply: apply, dates: dates, who: who, move: function (rule, on, day) { var m = move(rule, on, day); return m.odd ? undefined : m.rule; } };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Guess = api;
})(this);
