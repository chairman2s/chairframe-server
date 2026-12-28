/* The calendar side of the pretend server: weather, holidays, birthdays, countdowns, reminders, search, and calendars by link.
   All of it invented, but the holidays. docs/family-more.md is the contract. */
Pretend.extend((function (K) {
  "use strict";
  var PLACES = [["Oslo", "Oslo", 59.91, 10.75], ["Oslo", "Minnesota, USA", 48.2, -97.13], ["Bergen", "Vestland", 60.39, 5.32], ["Trondheim", "Trøndelag", 63.43, 10.4], ["Stavanger", "Rogaland", 58.97, 5.73],
    ["Tromsø", "Troms", 69.65, 18.96], ["Stockholm", "Sweden", 59.33, 18.07], ["Copenhagen", "Denmark", 55.68, 12.57], ["London", "England", 51.51, -0.13], ["Lillehammer", "Innlandet", 61.12, 10.47]];
  var SKY = [["snow", -1, -6, 4], ["partly", 1, -5, 0], ["sun", -3, -9, 0], ["cloud", 0, -4, 0], ["sleet", 2, -1, 3], ["rain", 4, 1, 7], ["fog", 1, -2, 0], ["thunder", 5, 2, 12]];
  function nb() { return ((K.coll("settings").family || { f: {} }).f || {}).lang === "nb"; }
  function set() { return (K.coll("settings").family || { f: {} }).f; }
  function easter(y) { var a = y % 19, b = Math.floor(y / 100), c = y % 100, d = Math.floor(b / 4), e = b % 4, g = Math.floor((8 * b + 13) / 25), h = (19 * a + b - d - g + 15) % 30, i = Math.floor(c / 4), k = c % 4, l = (32 + 2 * e + 2 * i - h - k) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451), n = h + l - 7 * m + 114; return y + "-" + ("0" + Math.floor(n / 31)).slice(-2) + "-" + ("0" + (n % 31 + 1)).slice(-2); }
  function holidays(y) { // Norway's; the home server knows five countries
    var e = easter(y), o = {};
    [[y + "-01-01", "New Year's Day", "Første nyttårsdag"], [K.add(e, -3), "Maundy Thursday", "Skjærtorsdag"], [K.add(e, -2), "Good Friday", "Langfredag"], [e, "Easter Sunday", "Første påskedag"], [K.add(e, 1), "Easter Monday", "Andre påskedag"],
      [y + "-05-01", "Labour Day", "Arbeidernes dag"], [y + "-05-17", "Constitution Day", "Grunnlovsdagen"], [K.add(e, 39), "Ascension Day", "Kristi himmelfartsdag"], [K.add(e, 49), "Whit Sunday", "Første pinsedag"], [K.add(e, 50), "Whit Monday", "Andre pinsedag"],
      [y + "-12-25", "Christmas Day", "Første juledag"], [y + "-12-26", "Boxing Day", "Andre juledag"]].forEach(function (x) { (o[x[0]] = o[x[0]] || []).push(x[nb() ? 2 : 1]); });
    return o;
  }
  function byDate(e, o) { return e.repeats ? e.date : e.start.slice(0, 10) || o; }
  function feedEvents(from, to) {
    var out = [];
    K.live("feeds").forEach(function (f) {
      if (!f.read_at) return;
      var m = K.add(from, -K.wd(from)), d, n = 0;
      for (d = m; d < to; d = K.add(d, 7)) [[2, "18:00", "19:15", nb() ? "Håndballtrening" : "Handball practice", nb() ? "Idrettshallen" : "Sports hall"], [5, "14:00", "15:00", nb() ? "Håndballkamp mot Fjellhamar" : "Handball match against Fjellhamar", nb() ? "Idrettshallen, bane 2" : "Sports hall, court 2"]].forEach(function (x) {
        var day = K.add(d, x[0]);
        n++;
        if (day >= from && day < to) out.push({ id: "f:" + f.key + ":" + x[0] + "@" + day, event: "", feed: f.key, date: day, repeats: false, rrule: "", changed: false, title: x[3], start: day + "T" + x[1], end: day + "T" + x[2], all_day: false,
          location: x[4], notes: "", people: f.person ? [f.person] : [] });
      });
    });
    return out;
  }
  function all(from, to) { return K.view(from, to).events; }
  function minutes(t, n) { return new Date(Date.UTC(+t.slice(0, 4), +t.slice(5, 7) - 1, +t.slice(8, 10), +t.slice(11, 13), +t.slice(14, 16)) + n * 60000).toISOString().slice(0, 16); }
  function reminders() { // the last ten minutes too, as on the home server
    var now = K.now(), t = now.slice(0, 10), low = minutes(now, -10), high = minutes(now, 1440), off = new Date().getTimezoneOffset(), out = [];
    all(K.add(t, -1), K.add(t, 30)).forEach(function (e) {
      (e.remind || []).forEach(function (m) {
        var at = minutes(e.all_day ? e.start + "T09:00" : e.start, -m);
        if (at >= low && at <= high) out.push({ at: Date.parse(at + ":00Z") / 1000 + off * 60, id: e.id, title: e.title, start: e.start, people: e.people, minutes: m });
      });
    });
    return out.sort(function (a, b) { return a.at - b.at; });
  }
  function words(s) { return s.toLowerCase().replace(/å/g, "a").split(/\s+/).filter(Boolean); }
  function search(q) {
    var w = words(q), t = K.now().slice(0, 10), best = {}, out = [];
    function hit() { var text = words(Array.prototype.join.call(arguments, " ")).join(" "); return w.length && w.every(function (x) { return text.indexOf(x) >= 0; }); }
    all(K.add(t, -400), K.add(t, 400)).forEach(function (e) {
      if (!hit(e.title, e.location, e.notes)) return;
      var k = e.feed ? e.feed + e.title : e.event, was = best[k];
      if (!was || byDate(was) < t) best[k] = e;
    });
    Object.keys(best).forEach(function (k) { out.push(best[k]); });
    return { events: out.sort(function (a, b) { return a.start < b.start ? -1 : 1; }).slice(0, 30), recipes: K.live("recipes").filter(function (r) { return hit(r.title); }).map(function (r) { return { key: r.key, title: r.title }; }),
      items: K.live("items").filter(function (i) { return hit(i.text); }).map(function (i) { return { key: i.key, text: i.text, done: !!i.done, list: i.list }; }) };
  }
  return {
    name: "cal",
    fill: function () {
      var t = K.now().slice(0, 10), m = K.add(t, -K.wd(t)), y = +t.slice(0, 4), at, hour = +K.now().slice(11, 13);
      function ev(key, day, from, to, title, who, more) {
        K.write("events", key, Object.assign({ title: title, start: from ? K.add(t, day) + "T" + from : K.add(t, day), end: from ? K.add(t, day) + "T" + to : K.add(t, day + to), all_day: !from, tz: from ? "Europe/Oslo" : "", people: who, rrule: "", location: "", notes: "" }, more || {}));
      }
      K.write("settings", "family", { holidays: "NO", place: { name: "Oslo", lat: 59.91, lon: 10.75 }, dark: "off" });
      K.write("people", "emil", { birthday: (y - 9) + K.add(m, K.wd(t) > 3 ? 6 : 4).slice(4) });
      K.write("people", "mia", { birthday: (y - 12) + K.add(t, 47).slice(4) });
      K.write("people", "ida", { birthday: "-" + K.add(t, 130).slice(4) });
      ev("trip", 24, "", 4, "Cabin with the cousins", ["ida", "jonas", "mia", "emil"], { countdown: true });
      ev("concert", 11, "18:00", "19:30", "Mia's school concert", ["mia", "ida", "jonas"], { countdown: true, location: "School hall", remind: [60] });
      if (hour < 22) { // so that the strip can be seen on the first visit
        at = minutes(K.now(), 30);
        ev("call", 0, at.slice(11), minutes(at, 30).slice(11), "Call Grandpa", ["ida"], { remind: [30] });
        if (minutes(at, 30).slice(0, 10) !== t) K.write("events", "call", {}, true);
      }
      K.write("feeds", "f1", { name: "Handball club, girls 12", url: "https://example.org/g12.ics", color: "#0b7080", person: "mia", read_at: Date.now() / 1000 - 300 });
    },
    view: function (v, from, to) {
      var o, y, t = v.today, d, i, w, days = {}, count = [];
      function day(d) { return days[d] || (days[d] = {}); }
      function own(e) { var f = (K.coll("events")[e.event] || { f: {} }).f; e.feed = ""; if (!e.remind) e.remind = f.remind || []; e.countdown = !!f.countdown; }
      v.events.forEach(own);
      v.events = v.events.concat(feedEvents(from, to)).sort(function (a, b) { return a.start < b.start ? -1 : a.start > b.start ? 1 : 0; });
      if (set().holidays) for (y = +from.slice(0, 4); y <= +to.slice(0, 4); y++) { o = holidays(y); for (d in o) if (d >= from && d < to) day(d).holiday = o[d]; }
      v.people.forEach(function (p) {
        if (p.birthday) for (y = +from.slice(0, 4); y <= +to.slice(0, 4); y++) {
          d = y + p.birthday.slice(-6);
          if (d >= from && d < to) (day(d).birthdays = day(d).birthdays || []).push({ person: p.key, name: p.name, age: p.birthday.charAt(0) === "-" ? null : y - +p.birthday.slice(0, 4) });
        }
      });
      if (set().place) for (i = 0; i < 8; i++) { d = K.add(t, i); w = SKY[(i + Math.round(set().place.lat)) % 8]; if (d >= from && d < to) day(d).weather = { icon: w[0], max: w[1], min: w[2], rain: w[3] }; }
      v.days = days;
      K.live("events").forEach(function (e) {
        if (!e.countdown) return;
        d = K.dates(e, t, K.add(t, 400))[0];
        if (d) count.push({ event: e.key, title: e.title, date: d, days: K.gap(t, d), people: e.people || [] });
      });
      v.countdowns = count.sort(function (a, b) { return a.days - b.days; }).slice(0, 5);
      v.feeds = K.live("feeds").map(function (f) { return { key: f.key, name: f.name, color: f.color || "", person: f.person || "", state: f.read_at ? "ok" : "new", read_at: f.read_at || null, problem: "" }; });
    },
    before: function (op) { if (op.coll === "feeds" && op.set && op.set.url) { op.set.read_at = Date.now() / 1000; op.set.name = op.set.name || op.set.url.split("/")[2]; } },
    request: function (method, path, q, body, done) {
      if (path === "/reminders") done(200, reminders());
      else if (path === "/search") done(200, search(q.q || ""));
      else if (path === "/places") done(200, { places: PLACES.filter(function (p) { return p[0].toLowerCase().indexOf((q.q || "").trim().toLowerCase()) === 0; }).map(function (p) { return { name: p[0], region: p[1], lat: p[2], lon: p[3] }; }) });
      else return false;
      return true;
    }
  };
})(Pretend.kit));
