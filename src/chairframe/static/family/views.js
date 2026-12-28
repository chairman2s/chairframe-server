/* The wall and the phone: week, chores, dinners, lists, more. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon;
  var S = F.S = { screen: "wall", tab: "week", view: "week", day: "", filter: "", more: "", hit: "" }; // view: day, week or month; day: the one looked at;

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
      return F.occursOn(e, d) && (!S.filter || !F.owners(e).length || F.owners(e).indexOf(S.filter) >= 0);
    }).sort(function (a, b) { return a.all_day === b.all_day ? (a.start < b.start ? -1 : a.start > b.start ? 1 : 0) : a.all_day ? -1 : 1; });
  };
  F.when = function (e, d) {
    if (e.all_day) return t("all_day");
    var a = F.day(e.start), b = F.day(e.end);
    if (d && a < d) return b > d ? t("all_day") : "– " + F.time(e.end);
    return F.time(e.start) + (e.end > e.start ? "–" + F.time(e.end) : "");
  };
  /* The chores of a date, each with the person whose turn it is then; `chore` is the record itself. */
  F.choresOn = function (d) {
    return (F.view.chores || []).filter(function (c) {
      if (c.who) return c.who[d] !== undefined && c.who[d] !== null;
      return (!c.days || !c.days.length || c.days.indexOf(F.weekday(d)) >= 0) && (!c.from || c.from <= d) && (!c.until || d <= c.until);
    }).map(function (c) {
      var o = Object.create(c);
      o.chore = c;
      o.done = c.done || (c.done = {});
      if (c.who) o.person = c.who[d];
      return o;
    });
  };

  function card(e, d) {
    var ps = people(F.owners(e)), past = F.isPast(e);
    return h("button.ev" + (e.all_day ? ".whole" : "") + (past ? ".past" : "") + (F.isHit(e) ? ".hit" : ""), {
      style: past ? "box-shadow:inset 0 0 0 2px " + F.colour(e) : F.paintEvent(e), "data-nav": "1", "data-ev": e.feed ? null : e.id, "data-day": d,
      "aria-label": e.title + ", " + F.when(e, d) + (ps.length ? ", " + ps.map(function (p) { return p.name; }).join(", ") : ""),
      onclick: function () { F.editEvent(e); }
    },
    h("span.top", null, h("span.time", null, e.all_day ? null : F.when(e, d)),
      h("span.who", null, ps.length < F.view.people.length ? ps.map(function (p) { return h("i", null, F.initial(p)); }) : null, e.feed ? icon("link") : e.repeats ? icon("loop") : null)),
    h("span.title", null, e.title),
    e.location ? h("span.loc", null, e.location) : null);
  }

  F.card = card;
  F.isPast = function (e) { return !e.all_day && e.end < F.view.now && F.day(e.end) <= F.view.today; };
  F.isHit = function (e) { return !!S.hit && (S.hit === e.id || S.hit === e.event && !!e.event); }; // just found by a search

  function mealRow(d) {
    var m = F.view.meals[d];
    return h("button.meal" + (m && m.title ? "" : ".none"), { "data-nav": "1", onclick: function () { F.editMeal(d); }, "aria-label": t("dinner") + ", " + F.long(d) },
      icon("dinners"), h("span", null, m && m.title ? m.title : t("dinner")));
  }

  F.mealRow = mealRow;

  /* The number and the name open the day; the plus beside them adds to it. */
  F.dayHead = function (d, name) {
    return h("div.dayhead", null, h("button.today-of", { "data-nav": "1", "aria-label": F.long(d), onclick: function () { F.look("day", d); } }, h("b", null, "" + +d.slice(8, 10)), h("span", null, name)),
      h("button.plus", { "data-nav": "1", "aria-label": t("new_event") + ", " + F.long(d), onclick: function () { F.editEvent(null, d); } }, icon("plus")));
  };
  F.empty = function (d) { return F.knows(d) ? d === F.view.today ? t("nothing") : "" : t("not_known"); };

  function week() {
    var from = F.window.from, cols = [], i, d, evs;
    for (i = 0; i < 7; i++) {
      d = F.add(from, i);
      evs = F.eventsOn(d);
      cols.push(h("section.day" + (d === F.view.today ? ".today" : "") + (F.weekday(d) > 4 ? ".weekend" : ""), { "data-drop": d },
        h("div.dayside", null, F.dayHead(d, F.dayShort(d)), F.weather(d), F.holiday(d), F.birthdays(d)),
        h("div.evs", { "data-scroll": "d" + d }, evs.map(function (e) { return card(e, d); }), evs.length ? null : h("p.nothing", null, F.empty(d))),
        mealRow(d)));
    }
    return h("div.week", { id: "week" }, cols);
  }

  function star(n) { return h("span.stars", null, icon("star"), "" + n); }

  F.words({
    morning: ["Morning", "Morgen"], afternoon: ["Afternoon", "Ettermiddag"], evening: ["Evening", "Kveld"], any_time: ["Any time", "Når som helst"], then_turn: ["Next: {name}", "Neste: {name}"],
    chores_empty: ["Chores for each person, with stars for the children. Begin with a new chore.", "Oppgaver til hver person, med stjerner til barna. Begynn med en ny oppgave."],
    edit_item: ["Change", "Endre"], ticked: ["Ticked ({n})", "Avkrysset ({n})"], cleared: ["{n} removed", "{n} fjernet"], other_shelf: ["Other", "Annet"], list_empty: ["Nothing on the list", "Ingenting på lista"],
    lists_empty: ["No lists yet. One for the shop, one for what has to be done?", "Ingen lister ennå. En til butikken, en til det som må gjøres?"]
  });
  F.icons({
    morning: "M3 18h18M6.500 18a5.500 5.500 0 0111 0M12 5v4M4.500 10l1.800 1.800M19.500 10l-1.800 1.800", evening: "M19.500 14.500A8 8 0 019.500 4.500a8 8 0 1010 10z",
    afternoon: "M12 16.500a4.500 4.500 0 100-9 4.500 4.500 0 000 9zM12 2.500v2M12 19.500v2M2.500 12h2M19.500 12h2M5.300 5.300l1.400 1.400M17.300 17.300l1.400 1.400M5.300 18.700l1.400-1.400M17.300 6.700l1.400-1.400",
    smile: "M12 3.500l2.600 5.400 5.900.8-4.300 4.100 1 5.900-5.200-2.800-5.200 2.800 1-5.900L3.500 9.700l5.900-.8zM10.300 11.300h.01M13.700 11.300h.01M10 13.700c1.200 1.100 2.800 1.100 4 0",
    // a child who cannot read finds the chore by its picture (shelves.js says which)
    "c-bed": "M3 6v13M3 16h18v3M21 16v-3a3 3 0 00-3-3h-8v6M6.500 12.800a1.600 1.600 0 100-3.200 1.600 1.600 0 000 3.200z", "c-pet": "M5 4l3.500 3h7L19 4v8.500a7 7 0 01-14 0zM9.500 11.500h.01M14.500 11.500h.01M12 14.500v1.500",
    "c-dishes": "M12 20.500a8.500 8.500 0 100-17 8.500 8.500 0 000 17zM12 16a4 4 0 100-8 4 4 0 000 8z", "c-table": "M3 4v4a1.700 1.700 0 003.400 0V4M4.700 9.700V20M12.500 16a4 4 0 100-8 4 4 0 000 8zM21 20V4c-1.700 1.500-2.300 4-2.300 8H21",
    "c-plant": "M7 15h10l-1.500 6h-7zM12 15V9M12 11C12 7 9 5 5.500 5c0 4 2.500 6 6.500 6zM12 8.500c0-3.500 2.500-5 6-5 0 3.500-2.500 5-6 5z", "c-broom": "M20 3l-8.500 9M8 10.500l5.500 5L11 21H4c2-2 2.500-6 4-10.500zM7.500 21l1.500-3",
    "c-teeth": "M7.500 3.500C5 3.500 4 5.500 4 8c0 3 1.500 4 2 7 .5 3 1 5.500 2.500 5.500 2 0 1.500-5.500 3.500-5.500s1.500 5.500 3.500 5.500c1.500 0 2-2.500 2.500-5.500.5-3 2-4 2-7 0-2.500-1-4.500-3.500-4.500-2 0-3 1-4.500 1s-2.500-1-4.500-1z",
    "c-book": "M12 6.500C10 5 7 4.500 3.500 5v13c3.500-.5 6.500 0 8.500 1.500 2-1.500 5-2 8.500-1.500V5C17 4.500 14 5 12 6.500zM12 6.500v13", "c-music": "M9 18V6l11-2v12M9 18a2.500 2.500 0 11-5 0 2.500 2.500 0 015 0zM20 16a2.500 2.500 0 11-5 0 2.500 2.500 0 015 0z",
    "c-clothes": "M8.500 4L3 7l2 4 2-1v10h10V10l2 1 2-4-5.500-3a3.500 3.500 0 01-7 0z", "c-bin": "M5 7h14M9 7V4h6v3M6.500 7l1 13h9l1-13M10 11v5M14 11v5", "c-toys": "M4 13h7v7H4zM13 13h7v7h-7zM8.500 4h7v7h-7z",
    "c-bag": "M6 9.500a6 6 0 0112 0V20H6zM9.500 4V2.800h5V4M8.500 20v-6h7v6M9.500 9.500h5", "c-shower": "M12 3.500c4 5 6 7.500 6 10.500a6 6 0 01-12 0c0-3 2-5.500 6-10.500z", "c-food": "M5 10h14v7a3 3 0 01-3 3H8a3 3 0 01-3-3zM2.500 12H5M19 12h2.500M9 7c0-1.500 1-1.500 1-3M14 7c0-1.500 1-1.500 1-3",
    "c-snow": "M12 3v18M4.200 7.500l15.600 9M19.800 7.500l-15.600 9M9.500 4.500L12 7l2.500-2.500M9.500 19.500L12 17l2.500 2.500", "c-post": "M3.500 6h17v12h-17zM3.500 7l8.500 6.500L20.500 7"
  });
  var PARTS = ["morning", "afternoon", "evening", ""];
  F.partNow = function () { var hour = +F.time(F.nowLocal ? F.nowLocal() : F.view.now).slice(0, 2); return hour < 12 ? "morning" : hour < 17 ? "afternoon" : "evening"; };

  function chores() {
    var v = F.view, d = v.today, all = F.choresOn(d), cols, groups = v.people.slice(), open, out;
    if (!F.offline && v.from && (d < v.from || d >= v.to)) return h("p.nothing.pad", null, t("loading")); // another week was open: this one is on its way
    if (S.filter) groups = groups.filter(function (p) { return p.key === S.filter; });
    cols = groups.map(function (p) {
      var mine = all.filter(function (c) { return c.person === p.key; }), rewards = v.rewards || [], stars = p.stars || 0;
      var goal = rewards.filter(function (r) { return !r.person || r.person === p.key; }).sort(function (a, b) { return a.cost - b.cost; });
      var next = goal.filter(function (r) { return r.cost > stars; })[0], can = goal.filter(function (r) { return r.cost <= stars; });
      var finished = mine.length && mine.every(function (c) { return c.done[d]; }), just = finished && F.finished === p.key;
      if (!mine.length && !p.child) return null;
      if (just) F.finished = "";
      return h("section.lane" + (p.child ? ".kid" : ""), { style: "border-color:" + p.color },
        h("h2", null, F.tag(p), h("span.name", null, p.name), p.child ? star(stars) : null),
        h("div.lanebody", { "data-scroll": "c" + p.key },
          finished ? h("p.alldone" + (just ? ".just" : ""), null, icon("smile"), t("all_done")) : null,
          mine.length ? byPart(mine, d, p) : h("p.nothing", null, t("no_chores")),
          p.child ? h("div.goal", null,
            can.map(function (r) { return h("button.reward", { "data-nav": "1", onclick: function () { F.spend(r, p); } }, h("span", null, r.title), h("b", null, t("use_stars"), star(r.cost))); }),
            next ? h("div.toward", null, h("span", null, next.title), h("em", null, t("stars_left", { n: next.cost - stars })), slots(stars, next.cost, p)) : null) : null));
    });
    open = all.filter(function (c) { return !c.person || !F.person(c.person); });
    out = h("div.lanes", null, cols,
      open.length && !S.filter ? h("section.lane", null, h("h2", null, t("anyone")), h("div.lanebody", null, byPart(open, d, null))) : null);
    return h("div.page", null, h("div.scroll.lanes-scroll", { "data-scroll": "chores" }, all.length || (v.chores || []).length || groups.some(function (p) { return p.child; }) ? out : h("p.nothing.pad", null, t("chores_empty"))),
      h("div.foot", null, btn("new_chore", "plus", function () { F.editChore(null); }), btn("new_reward", "star", function () { F.editReward(null); }),
        (v.rewards || []).map(function (r) { return h("button.quiet", { "data-nav": "1", onclick: function () { F.editReward(r); } }, r.title); })));
  }
  /* Morning, afternoon and evening have headings only when somebody uses them. The part it is now is yellow. */
  function byPart(list, d, p) {
    var used = list.some(function (c) { return c.part; }), now = F.partNow();
    if (!used) return list.map(function (c) { return choreRow(c, d, p); });
    return PARTS.map(function (k) {
      var some = list.filter(function (c) { return PARTS.indexOf(c.part || "") === PARTS.indexOf(k) || (k === "" && PARTS.indexOf(c.part) < 0); });
      return some.length ? [h("h3.part" + (k === now ? ".now" : ""), null, icon(k || "chores"), t(k || "any_time")), some.map(function (c) { return choreRow(c, d, p); })] : null;
    });
  }
  /* One star for each that is needed, so that a child sees how far it is without reading or counting. */
  function slots(have, need, p) {
    var i, out = [];
    if (need > 30) return h("div.bar", null, h("div", { style: "width:" + Math.min(100, 100 * have / need) + "%;background:" + p.color }));
    for (i = 0; i < need; i++) out.push(h("i" + (i < have ? ".got" : ""), null, icon("star")));
    return h("div.slots", { role: "img", "aria-label": have + " / " + need }, out);
  }
  function choreRow(c, d, p) {
    var by = c.done[d], doer = by && F.person(by), pic = p && p.child && window.Shelves ? Shelves.picture(c.title) : "", turns = (c.turns || []).filter(F.person), then = turns.length > 1 ? F.person(turns[(turns.indexOf(c.person) + 1) % turns.length]) : null;
    return h("div.chore" + (by ? ".done" : ""), null,
      h("button.check", { "data-nav": "1", "aria-pressed": by ? "true" : "false", "aria-label": c.title, onclick: function () { F.tick(c, d, p); },
        style: by ? "background:" + ((doer || p || {}).color || F.NOBODY) : "" }, icon(by || !pic ? "tick" : "c-" + pic)),
      h("button.choretext", { "data-nav": "1", onclick: function () { F.editChore(c.chore); } }, h("span", null, c.title), by && doer && (!p || doer.key !== p.key) ? h("em", null, doer.name) : then ? h("em", null, t("then_turn", { name: then.name })) : null),
      c.stars ? (p && p.child && c.stars < 4 ? h("span.stars.few", { "aria-label": "" + c.stars }, [1, 2, 3].slice(0, c.stars).map(function () { return icon("star"); })) : star(c.stars)) : null);
  }
  F.btn = btn;
  function btn(word, ic, f) { return h("button.act", { "data-nav": "1", onclick: f }, icon(ic), t(word)); }

  /* A shopping list is in the order of the shop's shelves; a list of other things is as it was written, with the earliest dates first. */
  function shelved(open) {
    var by = {}, known = 0, kinds = 0;
    if (!window.Shelves) return null;
    open.forEach(function (it) {
      var s = it.shelf || Shelves.of(it.text);
      if (Shelves.order.indexOf(s) < 0) s = "";
      if (s) known++;
      if (!by[s]) { by[s] = []; kinds++; }
      by[s].push(it);
    });
    return kinds > 1 && known >= 3 && known * 2 >= open.length ? by : null;
  }
  function dueWord(d) {
    var n = F.between(F.view.today, d);
    return n === 0 ? t("today") : n === 1 ? t("tomorrow") : n > 1 && n < 7 ? F.dayShort(d) : F.lang === "nb" ? +d.slice(8, 10) + ". " + F.month(d).slice(0, 3) : +d.slice(8, 10) + " " + F.month(d).slice(0, 3);
  }
  F.dueWord = dueWord;
  function itemRow(it, l) {
    var p = it.person && F.person(it.person), late = it.due && !it.done && it.due <= F.view.today;
    return h("div.itemrow", null,
      h("button.item" + (it.done ? ".done" : ""), { "data-nav": "1", "aria-pressed": it.done ? "true" : "false", onclick: function () {
        F.ops([{ coll: "items", key: it.key, set: { done: !it.done } }]);
      } }, h("span.box", null, icon("tick")), h("span", null, it.text, it.due && !it.done ? h("small" + (late ? ".late" : ""), null, dueWord(it.due)) : null)),
      h("button.itemmore", { "data-nav": "1", "aria-label": t("edit_item") + ": " + it.text + (p ? ", " + p.name : "") + (it.due ? ", " + F.date(it.due) : ""), onclick: function () { F.editItem(it, l); } },
        p ? F.tag(p) : icon("more")));
  }
  function lists() {
    var all = F.view.lists || [];
    if (F.before) F.before.learn(all);
    return h("div.page", null, h("div.scroll.lanes-scroll", { "data-scroll": "lists" }, all.length ? h("div.lanes", null, all.map(function (l) {
      var items = l.items || [], open = items.filter(function (i) { return !i.done; }), done = items.filter(function (i) { return i.done; }), by = shelved(open), offers = h("div.offers"), box, form;
      function put(v) {
        box.value = "";
        F.typing = "add-" + l.key;
        F.ops([{ coll: "items", key: F.id(), set: { list: l.key, text: v, done: false, order: Date.now() } }]);
      }
      function offer() { if (F.before) F.before.offer(offers, box, l, put); }
      if (!by) open = open.map(function (it, i) { return { it: it, i: i }; }).sort(function (a, b) { return (a.it.due || "9") < (b.it.due || "9") ? -1 : (a.it.due || "9") > (b.it.due || "9") ? 1 : a.i - b.i; }).map(function (x) { return x.it; });
      box = h("input", { id: "add-" + l.key, placeholder: t("add_item"), autocomplete: "off", maxlength: 300, "data-nav": "1", "aria-label": t("add_item") + ", " + l.title, oninput: offer, onfocus: function () { setTimeout(offer, 0); },
        onblur: function () { setTimeout(function () { if (!form.contains(document.activeElement)) offers.innerHTML = ""; }, 250); } });
      form = h("form.additem", { onsubmit: function (ev) {
        ev.preventDefault();
        if (box.value.trim()) put(box.value.trim());
      } }, box, h("button.round", { "aria-label": t("add"), type: "submit", "data-nav": "1" }, icon("plus")), offers);
      return h("section.lane.list" + (by && open.length > 7 ? ".long" : ""), null,
        h("h2", null, h("button.plain", { "data-nav": "1", onclick: function () { F.editList(l); } }, l.title), h("span.count", null, "" + open.length)), form,
        h("div.lanebody", { "data-scroll": "l" + l.key },
          by ? h("div.shelves", null, Shelves.order.concat("").map(function (k) {
            return by[k] ? h("div.shelf", null, h("h3.part", null, k ? Shelves.names[k][F.lang === "nb" ? 1 : 0] : t("other_shelf")), by[k].map(function (it) { return itemRow(it, l); })) : null;
          })) : open.map(function (it) { return itemRow(it, l); }),
          !items.length ? h("p.nothing", null, t("list_empty")) : null,
          done.length ? [h("div.donehead", null, h("h3.part", null, t("ticked", { n: done.length })), h("button.quiet", { "data-nav": "1", onclick: function () {
            F.ops(done.map(function (it) { return { coll: "items", key: it.key, "delete": true }; }));
            F.toast(t("cleared", { n: done.length }), function () { F.ops(done.map(function (it) { return { coll: "items", key: it.key, set: { list: l.key, text: it.text, done: true } }; })); });
          } }, t("clear_done"))), done.map(function (it) { return itemRow(it, l); })] : null));
    })) : h("p.nothing.pad", null, t("lists_empty"))), h("div.foot", null, btn("new_list", "plus", function () { F.editList(null); })));
  }

  /* The phone's week: a list of days, today first in sight. */
  function agenda() {
    var out = [], i, d;
    for (i = 0; i < 7; i++) {
      d = F.add(F.window.from, i);
      out.push(h("section.aday" + (d === F.view.today ? ".today" : ""), { id: d === F.view.today ? "today" : null },
        F.dayHead(d, d === F.view.today ? t("today") + ", " + (F.lang === "nb" ? F.dayName(d).toLowerCase() : F.dayName(d)) : F.dayName(d)), F.weather(d), F.holiday(d), F.birthdays(d), F.knows(d) ? null : h("p.nothing", null, F.empty(d)),
        F.eventsOn(d).map(function (e) { return card(e, d); }), d === F.view.today ? F.countdowns() : null, mealRow(d)));
    }
    return h("div.scroll.agenda", { "data-scroll": "agenda", id: "week" }, out);
  }

  function header() {
    var v = F.view, phone = S.screen === "phone", cal = S.tab === "week", look = cal ? S.view : "week", a = F.window.from, b = F.add(a, 6), here, title, steps, chips;
    here = look === "day" ? S.day === v.today : look === "month" ? S.day.slice(0, 7) === v.today.slice(0, 7) : a === F.weekStart(v.today);
    function short(d) { return F.dayShort(d) + " " + F.date(d); }
    title = !cal && S.tab !== "dinners" ? t(S.tab) : look === "month" ? F.monthYear(S.day) : look === "day" ? (phone ? short(S.day) : F.long(S.day)) : here ? (phone ? short(v.today) : F.long(v.today)) : a.slice(5, 7) === b.slice(5, 7) ? +a.slice(8, 10) + "–" + F.date(b) : F.date(a) + " – " + F.date(b);
    steps = cal || S.tab === "dinners" ? h("div.steps", null,
      h("button.round", { "data-nav": "1", "aria-label": t("back"), onclick: function () { F.step(-1); } }, icon("left")),
      phone && here ? null : h("button.weekno" + (here ? "" : ".away"), { "data-nav": "1", onclick: function () { F.go(0); } }, here && look === "week" ? t("week") + " " + F.week(b) : t("today")),
      h("button.round", { "data-nav": "1", "aria-label": t("next"), onclick: function () { F.step(1); } }, icon("right"))) : null;
    chips = v.people.length > 1 && (cal && !(look === "day" && !phone) || S.tab === "chores") ? h("div.chips", { role: "group", "aria-label": t("who") }, v.people.map(function (p) {
      var on = S.filter === p.key, off = S.filter && !on;
      return h("button.chip" + (off ? ".hollow" : ""), { "data-nav": "1", "aria-pressed": on ? "true" : "false", style: (off ? "border-color:" : "background:") + p.color, "aria-label": on ? t("show_everyone") : p.name,
        onclick: function () { S.filter = on ? "" : p.key; F.draw(); } }, h("span.all", null, p.name), h("span.ini", null, F.initial(p)));
    })) : null;
    return h("header" + (cal ? ".cal" : ""), { id: "head" },
      h("h1", null, cal ? h("button.jump", { "data-nav": "1", onclick: F.jump }, h("span", { "data-short": look === "day" ? short(S.day) : look === "week" && here ? short(v.today) : null }, title), phone && look === "week" ? h("small", null, t("week") + " " + F.week(b)) : null) : h("span", null, title), phone ? null : h("span.clock", { id: "clock" }, F.time(F.nowLocal()))),
      steps, chips, cal ? F.lookSwitch() : null, cal ? h("button.round.find", { "data-nav": "1", "aria-label": t("search"), onclick: F.search }, icon("search")) : null, cal && F.messageButton ? F.messageButton() : null);
  }

  function nav() {
    var tabs = ["week", "chores", "dinners", "lists", "more"];
    return h("nav", null, tabs.map(function (k) {
      return h("button" + (S.tab === k ? ".on" : ""), { "data-nav": "1", "aria-current": S.tab === k ? "page" : null, onclick: function () { F.tab(k); } }, icon(k), h("span", null, t(k === "week" ? "calendar" : k)));
    }), h("button.big", { "data-nav": "1", "aria-label": t("new_event"), onclick: function () { F.editEvent(null, F.newDay()); } }, icon("plus"), h("span", null, t("add"))));
  }

  F.tab = function (k) {
    var again = S.tab === k;
    S.tab = k;
    S.more = "";
    if (k === "week" && again) return F.go(0);
    if (k === "dinners" && F.window.from <= F.view.today && F.view.today < F.window.to) S.day = F.view.today;
    F.seek(F.toToday);
  };
  F.toToday = function () {
    var e = document.getElementById("today");
    if (e && S.screen === "phone") e.parentNode.scrollTop = e.offsetTop - e.parentNode.offsetTop;
  };

  F.drawMain = function () {
    var cal = S.tab === "week", counts = cal && F.window.from <= F.view.today && F.view.today < F.window.to && S.screen !== "phone" ? F.countdowns() : null;
    var body = cal ? (S.view === "week" ? (S.screen === "phone" ? agenda() : week()) : F.drawCal()) : S.tab === "chores" ? chores() : S.tab === "dinners" ? F.dinners() : S.tab === "lists" ? lists() : F.more();
    return [banner(), header(), S.tab === "week" && F.board ? F.board() : null, counts, h("main", null, body), nav()];
  };
  function banner() {
    if (F.offline) return h("div.banner", { role: "status" }, t("offline", { t: F.time(F.view.now) }) + (F.waiting ? " " + t("waiting", { n: F.waiting }) : ""));
    return null;
  }
  F.banner = banner;

  /* When a day is full: tighter cards first, then "+3 more", which opens the day. Nothing is cut off unseen. */
  F.fit = function () {
    F.fitHead();
    if (S.screen !== "wall" || S.tab !== "week") return;
    if (S.view !== "week") return F.fitCal();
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
      for (i = cards.length - 2; i >= 0 && box.scrollHeight > room + 1; i--) { cards[i].style.display = "none"; hidden++; }
      more.textContent = t("n_more", { n: hidden });
    });
  };
})(Family);
