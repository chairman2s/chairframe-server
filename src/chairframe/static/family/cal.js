/* The calendar beside the week: a month, a day with its hours, going to a date, and searching. Also where in time the page is:
   S.day is the day looked at, S.view how much is shown around it, and F.window the days asked for. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, S = F.S, HOUR = 44; // an hour is never lower than a finger
  F.words({
    calendar: ["Calendar", "Kalender"], month: ["Month", "Måned"], how_much: ["Day, week or month", "Dag, uke eller måned"], search: ["Search", "Søk"], go_to: ["Go to a date", "Gå til en dato"], date: ["Date", "Dato"], go: ["Go", "Gå"],
    search_help: ["Events, places, notes, recipes and lists", "Avtaler, steder, notater, oppskrifter og lister"], nothing_found: ["Nothing found.", "Fant ingenting."], not_known: ["Not fetched yet", "Ikke hentet ennå"], bought: ["ticked", "krysset av"],
    n_events: ["{n} events", "{n} avtaler"], one_event: ["1 event", "1 avtale"], events: ["Events", "Avtaler"], recipes: ["Recipes", "Oppskrifter"], only_here: ["No answer from the home server. This is only from the days shown.", "Hjemmeserveren svarer ikke. Dette er bare fra dagene som vises."], month_back: ["The month before", "Måneden før"], month_next: ["The month after", "Måneden etter"]
  });
  F.icons({ search: "M10.500 17a6.500 6.500 0 100-13 6.500 6.500 0 000 13zM15.300 15.300L20.500 20.500", down: "M6 9.500l6 6 6-6" });

  // ---- where in time ----

  function up(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  F.monthYear = function (d) { return up(F.month(d)) + " " + d.slice(0, 4); };
  function first(d) { return d.slice(0, 8) + "01"; }
  function nextMonth(d, n) { var m = +d.slice(0, 4) * 12 + +d.slice(5, 7) - 1 + n; return Math.floor(m / 12) + "-" + ("0" + (m % 12 + 1)).slice(-2) + "-01"; }
  function weeksOf(d) { return { from: F.weekStart(first(d)), to: F.add(F.weekStart(F.add(nextMonth(d, 1), -1)), 7) }; }
  /* The days to ask for. */
  F.range = function (d, today) {
    today = today || F.view.today;
    if (S.screen === "eink") return { from: today, to: F.add(today, 7) };
    if (S.screen !== "tv" && S.tab === "week" && S.view === "month") return weeksOf(d);
    var w = F.weekStart(S.tab === "chores" ? today : d);
    return { from: w, to: F.add(w, 7) };
  };
  F.knows = function (d) { return !F.view.from || d >= F.view.from && d < F.view.to; };
  /* Shows S.day, S.view and S.tab: at once when the days are here, else when they come; a slow server does not hold the page. */
  F.seek = function (then) {
    var r = F.range(S.day), was = F.view;
    F.arrived = then || null;
    if (r.from === F.window.from && r.to === F.window.to && F.knows(r.from) && F.knows(F.add(r.to, -1))) { F.draw(); return arrive(); }
    F.load(r.from, r.to);
    setTimeout(function () { if (F.view === was) F.draw(); }, 300);
  };
  function arrive() { var f = F.arrived; F.arrived = null; if (f) f(); }
  F.arrive = arrive;
  F.goDay = function (d, then) { S.day = d; F.seek(then); };
  F.go = function (days) { F.goDay(days ? F.add(S.day, days) : F.view.today, days ? null : F.toToday); };
  F.step = function (n) {
    var d;
    if (S.tab !== "week" || S.view === "week") return F.go(7 * n);
    if (S.view === "day") return F.go(n);
    d = nextMonth(S.day, n);
    F.goDay(first(F.view.today) === d ? F.view.today : d);
  };
  F.look = function (view, d) { S.view = view; F.save("family.look", view); S.tab = "week"; if (d) S.day = d; F.seek(F.toToday); };
  F.newDay = function () { // where "Add" begins
    var today = F.view.today, r = F.range(S.day);
    if (S.view === "day" || S.view === "month" && S.day !== first(S.day)) return S.day;
    return today >= r.from && today < r.to ? today : S.view === "month" ? S.day : r.from;
  };
  F.lookSwitch = function () {
    return h("div.look", { role: "group", "aria-label": t("how_much") }, ["day", "week", "month"].map(function (k) {
      return h("button", { "data-nav": "1", "aria-pressed": S.view === k ? "true" : "false", onclick: function () { F.look(k); } }, t(k));
    }));
  };
  /* To an event, which is ringed until somebody touches the screen. */
  F.find = function (d, id) {
    S.tab = "week";
    if (S.view === "month") S.view = "day"; // there it can be read; the choice for this screen stays
    S.filter = "";
    F.goDay(d, function () {
      S.hit = id || "";
      F.draw();
      var e = document.querySelector("#app .hit") || document.getElementById("d-" + d);
      if (e && e.scrollIntoView) e.scrollIntoView({ block: "center" });
    });
  };

  // ---- the month ----

  function dayNames() { var i, out = [], w = F.weekStart(S.day); for (i = 0; i < 7; i++) out.push(F.add(w, i)); return out; }
  function said(d, n) { return F.long(d) + (n ? ", " + (n === 1 ? t("one_event") : t("n_events", { n: n })) : ""); }
  function line(e, d, more) {
    var past = F.isPast(e) || d < F.view.today;
    return h("span.mev" + (e.all_day ? ".whole" : "") + (past ? ".past" : "") + (e.unsure ? ".unsure" : "") + (more || ""), { style: past ? "border-color:" + F.colour(e) : F.paintEvent(e) }, more && more.indexOf("on") > 0 ? "\u00a0" : [e.all_day || F.day(e.start) !== d ? null : h("i", null, F.time(e.start)), e.title]);
  }
  /* What lasts several days keeps the same line in the whole week, so that it is seen as one. */
  function monthWeek(from) {
    var i, d, lanes = [], days = [], month = S.day.slice(0, 7);
    for (i = 0; i < 7; i++) days.push(F.eventsOn(F.add(from, i)));
    function lasting(e) { return (F.occursOn(e, F.add(F.day(e.start), 1)) && F.day(e.end) > F.day(e.start)); }
    days.forEach(function (evs, i) {
      evs.filter(lasting).forEach(function (e) {
        var l;
        if (lanes.some(function (x) { return x[i] === e; })) return;
        for (l = 0; lanes[l] && lanes[l][i]; l++) { /* taken */ }
        lanes[l] = lanes[l] || [];
        for (d = i; d < 7 && days[d].indexOf(e) >= 0; d++) lanes[l][d] = e;
      });
    });
    return h("div.mweek", null, h("button.wk", { "data-nav": "1", "aria-label": t("week") + " " + F.week(F.add(from, 3)), onclick: function () { F.look("week", month > from.slice(0, 7) ? F.add(from, 6) : from); } }, "" + F.week(F.add(from, 3))), days.map(function (evs, i) {
      var d = F.add(from, i), rows = [], l, e, top = 0;
      for (l = 0; l < lanes.length; l++) if (lanes[l][i]) top = l + 1;
      for (l = 0; l < top; l++) {
        e = lanes[l][i];
        rows.push(e ? line(e, d, (i && lanes[l][i - 1] === e ? ".on" : ".begins") + (i < 6 && lanes[l][i + 1] === e ? "" : ".ends")) : h("span.mev.gap", null, "\u00a0"));
      }
      return h("button.mday" + (d === F.view.today ? ".today" : "") + (F.weekday(d) > 4 ? ".weekend" : "") + (d.slice(0, 7) !== month ? ".other" : ""), { "data-nav": "1", "aria-label": said(d, evs.length), onclick: function () { F.look("day", d); } },
        h("span.mhead", null, h("b", null, "" + +d.slice(8, 10)), F.holiday(d), F.weather(d)),
        h("span.mbody", null, rows, F.birthdays(d), evs.filter(function (e) { return !lasting(e); }).map(function (e) { return line(e, d); })));
    }));
  }
  function month() {
    var r = F.range(S.day), out = [], d;
    for (d = r.from; d < r.to; d = F.add(d, 7)) out.push(monthWeek(d));
    return h("div.month", { id: "week" }, h("div.mnames", null, h("span.wk"), dayNames().map(function (d) { return h("span", null, F.dayShort(d)); })), out);
  }

  /* On a phone: the month with a dot for each event, and the chosen day under it. */
  function phoneMonth() {
    var r = F.range(S.day), rows = [], d;
    function cell(d) {
      var evs = F.eventsOn(d);
      return h("button.pday" + (d === F.view.today ? ".today" : "") + (d === S.day ? ".chosen" : "") + (d.slice(0, 7) !== S.day.slice(0, 7) ? ".other" : "") + (F.dayInfo(d).holiday || F.weekday(d) === 6 ? ".free" : ""), { "data-nav": "1", "aria-pressed": d === S.day ? "true" : "false", "aria-label": said(d, evs.length), onclick: function () { F.goDay(d); } },
        h("b", null, "" + +d.slice(8, 10)), h("span.pdots", null, (F.dayInfo(d).birthdays || []).length ? icon("cake") : null, evs.slice(0, 4).map(function (e) { return h("i", { style: F.paintEvent(e) }); })));
    }
    for (d = r.from; d < r.to; d = F.add(d, 7)) rows.push(h("div.prow", null, [0, 1, 2, 3, 4, 5, 6].map(function (i) { return cell(F.add(d, i)); })));
    return h("div.scroll.agenda", { "data-scroll": "month", id: "week" }, h("div.pmonth", null, h("div.pnames", null, dayNames().map(function (d) { return h("span", null, F.dayShort(d)); })), rows), oneDay(S.day));
  }

  // ---- the day ----

  function name(d) { return (d === F.view.today ? t("today") + ", " : d === F.add(F.view.today, 1) ? t("tomorrow") + ", " : "") + (F.lang === "nb" && d >= F.view.today && d <= F.add(F.view.today, 1) ? F.dayName(d).toLowerCase() : F.dayName(d)); }
  function oneDay(d) {
    var evs = F.eventsOn(d);
    return h("section.aday" + (d === F.view.today ? ".today" : ""), { id: "d-" + d }, F.dayHead(d, name(d)), F.weather(d), F.holiday(d), F.birthdays(d), evs.map(function (e) { return F.card(e, d); }), evs.length ? null : h("p.nothing", null, F.knows(d) ? t("nothing") : t("not_known")), d === F.view.today ? F.countdowns() : null, F.mealRow(d), S.view === "day" && F.dayInfo(d).weather ? F.weatherBy() : null);
  }
  function chores(d) {
    var all = F.choresOn(d).filter(function (c) { return !S.filter || !c.person || c.person === S.filter; });
    if (!all.length) return null;
    return h("section.sidechores", null, h("h2", null, t("chores")), all.map(function (c) {
      var p = F.person(c.person), by = c.done && c.done[d], doer = by && F.person(by) || p;
      return h("button.sidechore" + (by ? ".done" : ""), { "data-nav": "1", "aria-pressed": by ? "true" : "false", onclick: function () { F.tick(c, d, p); } },
        h("i.check", { style: by ? "background:" + (doer ? doer.color : F.NOBODY) : p ? "border-color:" + p.color : "" }, icon("tick")), h("span", null, c.title));
    }));
  }
  function phoneDay() {
    var d = S.day, w = F.weekStart(d);
    return h("div.scroll.agenda", { "data-scroll": "day", id: "week" }, h("div.pmonth", null, h("div.pnames", null, dayNames().map(function (x) { return h("span", null, F.dayShort(x)); })), h("div.prow", null, [0, 1, 2, 3, 4, 5, 6].map(function (i) {
      var x = F.add(w, i);
      return h("button.pday" + (x === F.view.today ? ".today" : "") + (x === d ? ".chosen" : "") + (F.dayInfo(x).holiday || F.weekday(x) === 6 ? ".free" : ""), { "data-nav": "1", "aria-pressed": x === d ? "true" : "false", "aria-label": F.long(x), onclick: function () { F.goDay(x); } }, h("b", null, "" + +x.slice(8, 10)));
    }))), oneDay(d), h("section.aday", null, chores(d)));
  }

  function clockOf(d, x) { return F.day(x) < d ? 0 : F.day(x) > d ? 1440 : +x.slice(11, 13) * 60 + +x.slice(14, 16); } // minutes into the day
  function hhmm(m) { return ("0" + Math.floor(m / 60)).slice(-2) + ":" + ("0" + m % 60).slice(-2); }
  /* A column for each person. What several share lies across their columns, unless something else of theirs is at the same time. */
  function wallDay() {
    var d = S.day, folk = F.view.people.filter(function (p) { return !S.filter || p.key === S.filter; }), n = Math.max(1, folk.length), evs = F.eventsOn(d), whole = [], timed = [], from = 8, to = 18, span, tall, i;
    evs.forEach(function (e) {
      var a = clockOf(d, e.start), b = clockOf(d, e.end), cols = [], mine = F.owners(e);
      folk.forEach(function (p, i) { if (mine.indexOf(p.key) >= 0) cols.push(i); });
      if (!cols.length) for (i = 0; i < n; i++) cols.push(i);
      if (e.all_day || a === 0 && b === 1440) { whole.push({ e: e, cols: cols }); return; }
      from = Math.min(from, Math.floor(a / 60));
      to = Math.max(to, Math.ceil(Math.max(a + 45, b) / 60));
      timed.push({ e: e, a: a, b: Math.max(a, b), cols: cols });
    });
    if (d === F.view.today) { i = +F.time(F.nowLocal()).slice(0, 2); from = Math.min(from, i); to = Math.max(to, i + 1); }
    to = Math.min(24, to);
    span = (to - from) * 60;
    tall = Math.max(HOUR, (window.innerHeight - 400) / (to - from)); // about: only for which cards would touch
    function runs(cols) { var out = []; cols.forEach(function (c) { var l = out[out.length - 1]; if (l && l[1] === c - 1) l[1] = c; else out.push([c, c]); }); return out; }
    function share(x, y) { return x.cols.some(function (c) { return y.cols.indexOf(c) >= 0; }); }
    timed.forEach(function (x) { // a card is at least a finger high, and a late one ends at the bottom
      x.low = Math.min(x.a, to * 60 - HOUR / tall * 60);
      x.high = Math.max(x.b, x.low + HOUR / tall * 60);
    });
    function meet(x, y) { return x.low < y.high && y.low < x.high; }
    var parts = [];
    timed.forEach(function (x) {
      var free = !timed.some(function (y) { return y !== x && meet(x, y) && share(x, y); });
      (free ? runs(x.cols) : x.cols.map(function (c) { return [c, c]; })).forEach(function (r) { parts.push({ x: x, r: r, lane: 0, of: 1 }); });
    });
    for (i = 0; i < n; i++) (function (mine) { // side by side in a column
      var group = [], end = -1;
      function close() { var most = 0; group.forEach(function (p) { most = Math.max(most, p.lane + 1); }); group.forEach(function (p) { p.of = most; }); group = []; }
      mine.sort(function (p, q) { return p.x.low - q.x.low || q.x.high - p.x.high; }).forEach(function (p) {
        if (p.x.low >= end) { close(); end = -1; }
        while (group.some(function (q) { return q.lane === p.lane && q.x.high > p.x.low; })) p.lane++;
        group.push(p);
        end = Math.max(end, p.x.high);
      });
      close();
    })(parts.filter(function (p) { return p.r[0] === i && p.r[1] === i; }));
    function pc(x) { return Math.round(x * 10000) / 100 + "%"; }
    function card(p) {
      var el = F.card(p.x.e, d), wide = (p.r[1] - p.r[0] + 1) / p.of;
      el.style.cssText += ";top:" + pc((p.x.low - from * 60) / span) + ";height:calc(" + pc((p.x.high - p.x.low) / span) + " - 3px);left:" + pc((p.r[0] + p.lane * wide) / n) + ";width:calc(" + pc(wide / n) + " - 6px)";
      return el;
    }
    var rows = []; // all day: each in the first row with room
    whole.forEach(function (x) { runs(x.cols).forEach(function (r) {
      for (i = 0; rows[i] && rows[i].some(function (q) { return q.r[0] <= r[1] && r[0] <= q.r[1]; }); i++) { /* taken */ }
      (rows[i] = rows[i] || []).push({ e: x.e, r: r });
    }); });
    var hours = [], lines = [], meal = F.mealRow(d), work = chores(d), marks = [F.weather(d), F.holiday(d), F.birthdays(d)];
    for (i = from; i < to; i++) { hours.push(h("span", { style: "top:" + pc((i - from) * 60 / span) }, i === from ? "" : hhmm(i * 60))); lines.push(h("i", { style: "top:" + pc((i - from) * 60 / span) })); }
    return h("div.dayview", { id: "week", "data-from": from, "data-to": to },
      h("div.hoursside", null,
        n > 1 || S.filter ? h("div.folk", null, h("span.gutter"), folk.map(function (p) {
          return h("div", null, h("button.chip", { "data-nav": "1", style: "background:" + p.color, "aria-pressed": S.filter ? "true" : "false", "aria-label": S.filter ? t("show_everyone") : p.name, onclick: function () { S.filter = S.filter ? "" : p.key; F.draw(); } }, h("span", null, p.name), S.filter ? icon("x") : null));
        })) : null,
        rows.length ? h("div.wholes", null, h("span.gutter", null, t("all_day")), h("div", null, rows.map(function (row) {
          return h("div.wrow", null, row.map(function (x) { var el = F.card(x.e, d); el.style.cssText += ";left:" + pc(x.r[0] / n) + ";width:calc(" + pc((x.r[1] - x.r[0] + 1) / n) + " - 6px)"; return el; }));
        }))) : null,
        h("div.hours", { "data-scroll": "h" + d }, h("div.grid", { style: "min-height:" + (to - from) * HOUR + "px" }, h("div.gutter", null, hours),
          h("div.cols", { onclick: function (ev) { // an empty hour
            var b = ev.currentTarget.getBoundingClientRect(), m, at, who;
            if (ev.target.closest(".ev")) return;
            m = from * 60 + Math.floor((ev.clientY - b.top) / b.height * span / 30) * 30;
            at = Math.max(0, Math.min(23 * 60 + 30, m));
            who = folk[Math.min(n - 1, Math.max(0, Math.floor((ev.clientX - b.left) / b.width * n)))];
            F.editEvent(null, d, { start: d + "T" + hhmm(at), end: F.plus(d + "T" + hhmm(at), 60), people: who ? [who.key] : [] });
          } }, lines, folk.slice(1).map(function (p, i) { return h("u", { style: "left:" + pc((i + 1) / n) }); }), parts.map(card), d === F.view.today ? h("div.nowline", { id: "now" }, h("b", null, "")) : null)))),
      h("aside" + (d === F.view.today ? ".today" : ""), null, marks[0] || marks[1] || marks[2].length ? h("div.marks", null, marks) : null, F.knows(d) ? null : h("p.nothing", null, t("not_known")), meal, work, marks[0] ? F.weatherBy() : null));
  }
  F.nowLine = function (now) {
    var e = document.getElementById("now"), v = document.querySelector(".dayview"), a, b;
    if (!e || !v) return;
    a = +v.getAttribute("data-from") * 60;
    b = +v.getAttribute("data-to") * 60;
    e.style.top = 100 * (clockOf(F.day(now), now) - a) / (b - a) + "%";
    e.firstChild.textContent = F.time(now);
  };

  F.drawCal = function () { return S.view === "month" ? (S.screen === "phone" ? phoneMonth() : month()) : S.screen === "phone" ? phoneDay() : wallDay(); };

  // ---- making it fit ----

  F.fitHead = function () { // names in the chips while there is room, then initials, then a shorter date
    var e = document.getElementById("head"), title = e && e.querySelector("[data-short]");
    function over() { var c = e.querySelector(".chips"); return e.scrollWidth > e.clientWidth + 1 || !!c && c.scrollWidth > c.clientWidth + 1; }
    if (e && S.screen === "phone") { title = e.querySelector(".chips"); if (title && title.scrollWidth > title.clientWidth + 1) title.className += " faded"; return; } // there are more: swipe
    if (!e) return;
    if (over()) e.className += " slim";
    if (over() && title) title.textContent = title.getAttribute("data-short");
  };
  var placed = "";
  F.fitCal = function () {
    if (S.view === "day") {
      F.nowLine(F.nowLocal());
      Array.prototype.forEach.call(document.querySelectorAll(".cols .ev"), function (e) { // a low card says less, on one line
        var high = e.offsetHeight, time = e.querySelector(".time"), title = e.querySelector(".title"), wide = e.offsetWidth, room;
        e.className += high < 62 ? " slim" : high < 90 ? " low" : "";
        if (wide < 150) e.className += " thin";
        if (wide < (high < 62 ? 320 : 120)) time.textContent = time.textContent.replace(/(\d)–.*/, "$1");
        if (high < 62) return;
        room = Math.floor((high - 14 - time.offsetHeight - (high < 90 || !e.querySelector(".loc") ? 0 : 20)) / parseFloat(getComputedStyle(title).lineHeight)); // whole lines only
        title.style.cssText = "display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden;-webkit-line-clamp:" + Math.max(1, room);
      });
      var box = document.querySelector(".hours"), now = document.getElementById("now"), ev = box.querySelector(".ev"), mark = S.day + S.filter;
      if (placed !== mark) box.scrollTop = Math.max(0, (now ? now.offsetTop : ev ? ev.offsetTop + 60 : 0) - 120);
      placed = mark;
      return;
    }
    Array.prototype.forEach.call(document.querySelectorAll(".mbody"), function (b) {
      var rows = b.children, i, hidden = 0, more;
      function over() { return b.scrollHeight > b.clientHeight + 1; }
      if (!over()) return;
      more = h("span.mmore");
      b.appendChild(more);
      for (i = rows.length - 2; i >= 0 && (!hidden || over()); i--) { rows[i].style.display = "none"; if (rows[i].className.indexOf("gap") < 0) hidden++; more.textContent = t("n_more", { n: hidden }); }
    });
  };

  // ---- going to a date ----

  F.jump = function () {
    var at = first(S.day), box = h("div"), typed = h("input", { type: "date", "data-nav": "1", value: S.day, id: "goto" });
    function go(d) { s.close(); F.goDay(d); }
    function draw(focus) {
      var r = weeksOf(at), d, rows = [], b;
      function cell(d) { return h("button.pday" + (d === F.view.today ? ".today" : "") + (d === S.day ? ".chosen" : "") + (d.slice(0, 7) !== at.slice(0, 7) ? ".other" : "") + (F.weekday(d) === 6 ? ".free" : ""), { "data-nav": "1", "aria-label": F.long(d), onclick: function () { go(d); } }, h("b", null, "" + +d.slice(8, 10))); }
      for (d = r.from; d < r.to; d = F.add(d, 7)) rows.push(h("div.prow", null, [0, 1, 2, 3, 4, 5, 6].map(function (i) { return cell(F.add(d, i)); })));
      box.innerHTML = "";
      box.appendChild(h("div.pmonth", null, h("div.pick-month", null, h("button.round", { "data-nav": "1", "aria-label": t("month_back"), onclick: function () { at = nextMonth(at, -1); draw(0); } }, icon("left")), h("h3", null, F.monthYear(at)),
        h("button.round", { "data-nav": "1", "aria-label": t("month_next"), onclick: function () { at = nextMonth(at, 1); draw(1); } }, icon("right"))),
      h("div.pnames", null, dayNames().map(function (d) { return h("span", null, F.dayShort(d)); })), rows));
      if (focus !== undefined && F.keys) { b = box.querySelectorAll(".round")[focus]; b.focus(); }
    }
    draw();
    var s = F.sheet(t("go_to"), [box, h("form.additem.goto", { onsubmit: function (ev) { ev.preventDefault(); if (/^\d{4}-\d\d-\d\d$/.test(typed.value)) go(typed.value); } }, typed, h("button.act.main", { "data-nav": "1", type: "submit" }, t("go")))],
      [h("button.act", { "data-nav": "1", onclick: function () { s.close(); F.go(0); } }, t("today"))], { focus: ".pday.chosen" });
  };

  // ---- searching ----

  F.search = function () {
    var q = h("input", { id: "search", type: "search", "data-nav": "1", autocomplete: "off", maxlength: 100, placeholder: t("search_help"), "aria-label": t("search") }), out = h("div.results", { role: "status" }), timer, asked = 0;
    var s = F.sheet(t("search"), [q, out], null, { focus: "#search" });
    q.oninput = function () { clearTimeout(timer); timer = setTimeout(ask, 250); };
    q.onkeydown = function (e) { if (e.keyCode === 13) { clearTimeout(timer); ask(); } };
    function when(e) {
      var d = F.day(e.start), y = d.slice(0, 4) === F.view.today.slice(0, 4) ? "" : " " + d.slice(0, 4);
      return (d === F.view.today ? t("today") : F.dayShort(d) + " " + F.date(d) + y) + (e.all_day ? "" : ", " + F.time(e.start)) + (e.location ? " · " + e.location : "");
    }
    function row(mark, title, small, f) { return h("button.row", { "data-nav": "1", onclick: function () { s.close(); f(); } }, mark, h("span", null, title, small ? h("small", null, small) : null)); }
    function show(r, note) {
      var evs = r.events || [], rec = r.recipes || [], items = r.items || [];
      out.innerHTML = "";
      function add(k, rows) { if (rows.length) { if (rec.length || items.length) out.appendChild(h("h3", null, t(k))); rows.forEach(function (x) { out.appendChild(x); }); } }
      if (note) out.appendChild(h("p.wrong", null, note));
      add("events", evs.map(function (e) { return row(h("i.mark", { style: F.paintEvent(e) }), e.title, when(e), function () { F.find(F.day(e.start), e.id); }); }));
      add("recipes", rec.map(function (x) { return row(icon("dinners"), x.title, "", function () { if (F.openRecipe) F.openRecipe(x.key); }); }));
      add("lists", items.map(function (x) { return row(icon("lists"), x.text, x.done ? t("bought") : "", function () { F.tab("lists"); }); }));
      if (!evs.length && !rec.length && !items.length) out.appendChild(h("p.nothing", null, t("nothing_found")));
    }
    function ask() {
      var text = q.value.trim(), mine = ++asked, words = text.toLowerCase().split(/\s+/);
      if (!text) { out.innerHTML = ""; return; }
      F.request("GET", "/search?q=" + encodeURIComponent(text), null, function (status, r) {
        if (mine !== asked) return;
        if (status === 200 && r) return show(r);
        show({ events: F.view.events.filter(function (e) { var all = (e.title + " " + (e.location || "") + " " + (e.notes || "")).toLowerCase(); return words.every(function (w) { return all.indexOf(w) >= 0; }); }).slice(0, 30) }, t("only_here"));
      });
    }
  };
})(Family);
