/* The wall and the phone: week, chores, dinners, lists, more. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon;
  var S = F.S = { screen: "wall", tab: "week", day: "", filter: "", more: "" };

  function people(keys) {
    var out = [], i, p;
    for (i = 0; i < (keys || []).length; i++) if ((p = F.person(keys[i]))) out.push(p);
    return out;
  }
  F.people = people;
  F.tag = function (p) { return h("i.tag", { style: "background:" + p.color, title: p.name }, F.initial(p)); };

  /* One person: a solid block. Several: a stripe of each colour, so that nobody has to be looked up. */
  F.paint = function (keys) {
    var ps = people(keys), i, step, s = [];
    if (!ps.length) return "background:" + F.NOBODY;
    if (ps.length === 1) return "background:" + ps[0].color;
    step = 100 / ps.length;
    for (i = 0; i < ps.length; i++) s.push(ps[i].color + " " + i * step + "%", ps[i].color + " " + (i + 1) * step + "%");
    return "background:linear-gradient(90deg," + s.join(",") + ")";
  };

  F.occursOn = function (e, d) {
    var first = F.day(e.start), last = e.all_day ? F.add(e.end, -1) : F.day(e.end);
    if (!e.all_day && F.time(e.end) === "00:00" && last > first) last = F.add(last, -1);
    return first <= d && d <= last;
  };
  F.eventsOn = function (d) {
    return F.view.events.filter(function (e) {
      return F.occursOn(e, d) && (!S.filter || !e.people.length || e.people.indexOf(S.filter) >= 0);
    }).sort(function (a, b) { return a.all_day === b.all_day ? (a.start < b.start ? -1 : a.start > b.start ? 1 : 0) : a.all_day ? -1 : 1; });
  };
  F.when = function (e, d) {
    if (e.all_day) return t("all_day");
    var a = F.day(e.start), b = F.day(e.end);
    if (d && a < d) return b > d ? t("all_day") : "– " + F.time(e.end);
    return F.time(e.start) + (e.end > e.start ? "–" + F.time(e.end) : "");
  };
  F.choresOn = function (d) {
    return F.view.chores.filter(function (c) {
      return (!c.days.length || c.days.indexOf(F.weekday(d)) >= 0) && (!c.from || c.from <= d) && (!c.until || d <= c.until);
    });
  };

  function card(e, d) {
    var ps = people(e.people), past = !e.all_day && e.end < F.view.now && F.day(e.end) <= F.view.today;
    return h("button.ev" + (e.all_day ? ".whole" : "") + (past ? ".past" : ""), {
      style: past ? "box-shadow:inset 0 0 0 2px " + (ps[0] ? ps[0].color : F.NOBODY) : F.paint(e.people), "data-nav": "1", "data-ev": e.id, "data-day": d,
      "aria-label": e.title + ", " + F.when(e, d) + (ps.length ? ", " + ps.map(function (p) { return p.name; }).join(", ") : ""),
      onclick: function () { F.editEvent(e); }
    },
    h("span.top", null, h("span.time", null, e.all_day ? null : F.when(e, d)),
      h("span.who", null, ps.length < F.view.people.length ? ps.map(function (p) { return h("i", null, F.initial(p)); }) : null, e.repeats ? icon("loop") : null)),
    h("span.title", null, e.title),
    e.location ? h("span.loc", null, e.location) : null);
  }

  function mealRow(d) {
    var m = F.view.meals[d];
    return h("button.meal" + (m && m.title ? "" : ".none"), { "data-nav": "1", onclick: function () { F.editMeal(d); }, "aria-label": t("dinner") + ", " + F.long(d) },
      icon("dinners"), h("span", null, m && m.title ? m.title : t("dinner")));
  }

  function week() {
    var from = F.window.from, cols = [], i, d, evs;
    function dayHead(d) {
      return h("button.dayhead", { "data-nav": "1", "aria-label": t("new_event") + ", " + F.long(d), onclick: function () { F.editEvent(null, d); } },
        h("b", null, "" + +d.slice(8, 10)), h("span", null, F.dayShort(d)), icon("plus"));
    }
    for (i = 0; i < 7; i++) {
      d = F.add(from, i);
      evs = F.eventsOn(d);
      cols.push(h("section.day" + (d === F.view.today ? ".today" : "") + (F.weekday(d) > 4 ? ".weekend" : ""), { "data-drop": d },
        dayHead(d),
        h("div.evs", { "data-scroll": "d" + d }, evs.map(function (e) { return card(e, d); }), evs.length ? null : h("p.nothing", null, d === F.view.today ? t("nothing") : "")),
        mealRow(d)));
    }
    return h("div.week", { id: "week" }, cols);
  }

  function star(n) { return h("span.stars", null, icon("star"), "" + n); }

  function chores() {
    var d = F.view.today, all = F.choresOn(d), cols, groups = F.view.people.slice(), open = [], out;
    if (S.filter) groups = groups.filter(function (p) { return p.key === S.filter; });
    cols = groups.map(function (p) {
      var mine = all.filter(function (c) { return c.person === p.key; });
      var goal = F.view.rewards.filter(function (r) { return !r.person || r.person === p.key; }).sort(function (a, b) { return a.cost - b.cost; });
      var next = goal.filter(function (r) { return r.cost > p.stars; })[0], can = goal.filter(function (r) { return r.cost <= p.stars; });
      if (!mine.length && !p.child) return null;
      return h("section.lane", { style: "border-color:" + p.color },
        h("h2", null, F.tag(p), p.name, p.child ? star(p.stars) : null),
        h("div.lanebody", { "data-scroll": "c" + p.key },
          mine.length ? mine.map(function (c) { return choreRow(c, d, p); }) : h("p.nothing", null, t("no_chores")),
          p.child ? h("div.goal", null,
            can.map(function (r) { return h("button.reward", { "data-nav": "1", onclick: function () { F.spend(r, p); } }, h("span", null, r.title), h("b", null, t("use_stars"), star(r.cost))); }),
            next ? h("div.toward", null, h("span", null, next.title), h("em", null, t("stars_left", { n: next.cost - p.stars })),
              h("div.bar", null, h("div", { style: "width:" + Math.min(100, 100 * p.stars / next.cost) + "%;background:" + p.color }))) : null) : null));
    });
    open = all.filter(function (c) { return !c.person || !F.person(c.person); });
    out = h("div.lanes", null, cols,
      open.length && !S.filter ? h("section.lane", null, h("h2", null, t("anyone")), h("div.lanebody", null, open.map(function (c) { return choreRow(c, d, null); }))) : null);
    return h("div.page", null, h("div.scroll.lanes-scroll", { "data-scroll": "chores" }, out),
      h("div.foot", null, btn("new_chore", "plus", function () { F.editChore(null); }), btn("new_reward", "star", function () { F.editReward(null); }),
        F.view.rewards.map(function (r) { return h("button.quiet", { "data-nav": "1", onclick: function () { F.editReward(r); } }, r.title); })));
  }
  function choreRow(c, d, p) {
    var by = c.done[d], doer = by && F.person(by);
    return h("div.chore" + (by ? ".done" : ""), null,
      h("button.check", { "data-nav": "1", "aria-pressed": by ? "true" : "false", "aria-label": c.title, onclick: function () { F.tick(c, d, p); },
        style: by ? "background:" + ((doer || p || {}).color || F.NOBODY) : "" }, icon("tick")),
      h("button.choretext", { "data-nav": "1", onclick: function () { F.editChore(c); } }, h("span", null, c.title), by && !p && doer ? h("em", null, doer.name) : null),
      c.stars ? star(c.stars) : null);
  }
  function btn(word, ic, f) { return h("button.act", { "data-nav": "1", onclick: f }, icon(ic), t(word)); }

  function dinners() {
    var i, d, rows = [];
    for (i = 0; i < 7; i++) {
      d = F.add(F.window.from, i);
      rows.push((function (d, m) {
        return h("button.dinner" + (d === F.view.today ? ".today" : ""), { "data-nav": "1", onclick: function () { F.editMeal(d); } },
          h("span.d", null, h("b", null, +d.slice(8, 10) + ""), F.dayShort(d)),
          h("span.m", null, m && m.title ? m.title : h("em", null, t("no_dinner")), m && m.notes ? h("small", null, m.notes) : null));
      })(d, F.view.meals[d]));
    }
    return h("div.page", null, h("div.scroll.dinners", { "data-scroll": "dinners" }, rows));
  }

  function lists() {
    return h("div.page", null, h("div.scroll.lanes-scroll", { "data-scroll": "lists" }, h("div.lanes", null, F.view.lists.map(function (l) {
      var open = l.items.filter(function (i) { return !i.done; }), done = l.items.filter(function (i) { return i.done; });
      return h("section.lane.list", null,
        h("h2", null, h("button.plain", { "data-nav": "1", onclick: function () { F.editList(l); } }, l.title), h("span.count", null, "" + open.length)),
        h("form.additem", { onsubmit: function (ev) {
          ev.preventDefault();
          var box = ev.target.elements[0], v = box.value.trim();
          if (!v) return;
          box.value = "";
          F.typing = "add-" + l.key;
          F.ops([{ coll: "items", key: F.id(), set: { list: l.key, text: v, done: false, order: Date.now() } }]);
        } }, h("input", { id: "add-" + l.key, placeholder: t("add_item"), autocomplete: "off", "data-nav": "1", "aria-label": t("add_item") + ", " + l.title }), h("button.round", { "aria-label": t("add") , type: "submit"}, icon("plus"))),
        h("div.lanebody", { "data-scroll": "l" + l.key }, open.concat(done).map(function (it) {
          return h("button.item" + (it.done ? ".done" : ""), { "data-nav": "1", "aria-pressed": it.done ? "true" : "false", onclick: function () {
            F.ops([{ coll: "items", key: it.key, set: { done: !it.done } }]);
          } }, h("span.box", null, icon("tick")), h("span", null, it.text));
        })),
        done.length ? h("button.quiet", { "data-nav": "1", onclick: function () {
          F.ops(done.map(function (it) { return { coll: "items", key: it.key, "delete": true }; }));
        } }, t("clear_done")) : null);
    }))), h("div.foot", null, btn("new_list", "plus", function () { F.editList(null); })));
  }

  /* The phone's week: a list of days, today first in sight. */
  function agenda() {
    var out = [], i, d;
    for (i = 0; i < 7; i++) {
      d = F.add(F.window.from, i);
      out.push(h("section.aday" + (d === F.view.today ? ".today" : ""), { id: d === F.view.today ? "today" : null },
        h("button.ahead", { "data-nav": "1", onclick: (function (d) { return function () { F.editEvent(null, d); }; })(d), "aria-label": t("new_event") + ", " + F.long(d) },
          h("b", null, +d.slice(8, 10) + ""), h("span", null, d === F.view.today ? t("today") + ", " + (F.lang === "nb" ? F.dayName(d).toLowerCase() : F.dayName(d)) : F.dayName(d)), icon("plus")),
        F.eventsOn(d).map(function (e) { return card(e, d); }), mealRow(d)));
    }
    return h("div.scroll.agenda", { "data-scroll": "agenda", id: "week" }, out);
  }

  function header() {
    var v = F.view, a = F.window.from, b = F.add(a, 6), here = a === F.weekStart(v.today), phone = S.screen === "phone";
    var span = a.slice(5, 7) === b.slice(5, 7) ? +a.slice(8, 10) + "–" + F.date(b) : F.date(a) + " – " + F.date(b);
    var steps = S.tab === "week" || S.tab === "dinners" ? h("div.steps", null,
      h("button.round", { "data-nav": "1", "aria-label": t("back"), onclick: function () { F.go(-7); } }, icon("left")),
      h("button.weekno" + (here ? "" : ".away"), { "data-nav": "1", onclick: function () { F.go(0); } }, here ? t("week") + " " + F.week(b) : t("today")),
      h("button.round", { "data-nav": "1", "aria-label": t("next"), onclick: function () { F.go(7); } }, icon("right"))) : null;
    var chips = v.people.length > 1 && (S.tab === "week" || S.tab === "chores") ? h("div.chips", { role: "group", "aria-label": t("who") }, v.people.map(function (p) {
      var on = S.filter === p.key;
      return h("button.chip" + (S.filter && !on ? ".off" : ""), { "data-nav": "1", "aria-pressed": on ? "true" : "false", style: "background:" + p.color, "aria-label": on ? t("show_everyone") : p.name,
        onclick: function () { S.filter = on ? "" : p.key; F.draw(); } }, p.name);
    })) : null;
    return h("header", null,
      h("h1", null, S.tab === "week" || S.tab === "dinners" ? (here ? (phone ? F.dayShort(v.today) + " " + F.date(v.today) : F.long(v.today)) : span) : t(S.tab), phone ? null : h("span.clock", { id: "clock" }, F.time(v.now))),
      steps, chips);
  }

  function nav() {
    var tabs = ["week", "chores", "dinners", "lists", "more"];
    return h("nav", null, tabs.map(function (k) {
      return h("button" + (S.tab === k ? ".on" : ""), { "data-nav": "1", "aria-current": S.tab === k ? "page" : null, onclick: function () { F.tab(k); } }, icon(k), h("span", null, t(k)));
    }), h("button.big", { "data-nav": "1", "aria-label": t("new_event"), onclick: function () { F.editEvent(null, F.view.today < F.window.from || F.view.today > F.add(F.window.from, 6) ? F.window.from : F.view.today); } }, icon("plus"), h("span", null, t("add"))));
  }

  F.tab = function (k) { S.tab = k; S.more = ""; F.draw(); if (k === "week") F.toToday(); };
  F.go = function (days) {
    var from = days ? F.add(F.window.from, days) : F.weekStart(F.view.today);
    F.load(from, F.add(from, 7));
  };
  F.toToday = function () {
    var e = document.getElementById("today");
    if (e && S.screen === "phone") e.parentNode.scrollTop = e.offsetTop - e.parentNode.offsetTop;
  };

  F.drawMain = function () {
    var body = S.tab === "week" ? (S.screen === "phone" ? agenda() : week()) : S.tab === "chores" ? chores() : S.tab === "dinners" ? dinners() : S.tab === "lists" ? lists() : F.more();
    return [banner(), header(), h("main", null, body), nav()];
  };
  function banner() {
    if (F.offline) return h("div.banner", { role: "status" }, t("offline", { t: F.time(F.view.now) }) + (F.waiting ? " " + t("waiting", { n: F.waiting }) : ""));
    return null;
  }
  F.banner = banner;

  /* When a day is full: tighter cards first, then "+3 more", which opens the day. Nothing is cut off unseen. */
  F.fit = function () {
    if (S.screen !== "wall" || S.tab !== "week") return;
    var days = document.querySelectorAll(".week .day"), wk = document.getElementById("week");
    function over() { return Array.prototype.some.call(days, function (x) { var b = x.querySelector(".evs"), l = b.lastChild; return l && l.offsetTop + l.offsetHeight - b.offsetTop > b.clientHeight * 0.9; }); }
    wk.className = "week roomy"; // a quiet week in larger type
    if (over()) wk.className = "week";
    Array.prototype.forEach.call(days, function (day) {
      var box = day.querySelector(".evs"), cards = box.children, i, hidden = 0, room;
      if (box.scrollHeight <= box.clientHeight + 1) return;
      day.className += " tight";
      if (box.scrollHeight <= box.clientHeight + 1) return;
      var d = day.getAttribute("data-drop"), more = h("button.more", { "data-nav": "1", onclick: function () { F.dayList(d); } });
      box.appendChild(more);
      room = box.clientHeight;
      for (i = cards.length - 2; i > 0 && box.scrollHeight > room + 1; i--) { cards[i].style.display = "none"; hidden++; }
      more.textContent = t("n_more", { n: hidden });
    });
  };
})(Family);
