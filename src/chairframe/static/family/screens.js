/* The TV page, for a remote; and the e-ink page, which nobody touches. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, S = F.S;

  F.drawTv = function () {
    var v = F.view, d = S.day, i, days = [], evs = F.eventsOn(d), meal = v.meals[d], x, chores = F.choresOn(d);
    for (i = 0; i < 7; i++) {
      x = F.add(F.window.from, i);
      days.push(h("div.tvday" + (x === d ? ".on" : "") + (x === v.today ? ".today" : ""), null, h("span", null, F.dayShort(x)), h("b", null, "" + +x.slice(8, 10)),
        h("div.dots", null, F.eventsOn(x).slice(0, 6).map(function (e) { return h("i", { style: F.paintEvent(e) }); })), F.weather(x)));
    }
    return [F.banner(), h("div.tvweek", null, days), F.tvBoard ? F.tvBoard() : null, h("main.tv", null,
      h("div.tvmain", null, h("h1", null, d === v.today ? t("today") + ", " + (F.lang === "nb" ? F.long(d).toLowerCase() : F.long(d)) : F.long(d)), F.holiday(d), F.birthdays(d),
        h("div.tvevs", { "data-scroll": "tv" }, evs.length ? evs.map(function (e) {
          return h("button.tvev" + (F.isPast(e) ? ".gone" : ""), { "data-nav": "1", "data-tv": e.id, "data-k": "e:" + e.id, onclick: function () { detail(e); } }, h("i.mark", { style: F.paintEvent(e) }), h("span.time", null, F.when(e, d)), h("span.title", null, e.title),
            h("span.names", null, F.people(F.owners(e)).map(function (p) { return p.name; }).join(", ")));
        }) : h("p.nothing", null, F.knows(d) ? t("nothing") : t("not_known")))),
      h("aside", null, h("div.tvclock", { id: "clock" }, F.time(F.nowLocal())),
        h("h2", null, t("dinner")), h("p", null, meal && meal.title ? meal.title : t("no_dinner")),
        chores.length ? h("h2", null, t("chores")) : null, h("ul", null, chores.map(function (c) { return h("li", null, choreRow(c, d)); })), (v.countdowns || []).length ? h("ul.tvcounts", null, v.countdowns.slice(0, 2).map(function (c) { return h("li", null, h("b", null, F.daysLeft(c.days)), h("span", null, c.title)); })) : null, h("p.keys", null, t("keys"))))];
  };
  /* OK ticks it, and once more takes the tick away. */
  function choreRow(c, d) {
    var p = F.person(c.person), by = c.done[d], doer = by && F.person(by) || p;
    return h("button.tvchore" + (by ? ".done" : ""), { "data-nav": "1", "data-k": "c:" + c.key, "aria-pressed": by ? "true" : "false", onclick: function () { F.tick(c, d, p); } },
      h("i.check", { style: by ? "background:" + (doer ? doer.color : F.NOBODY) : "" }, icon("tick")), h("span", null, c.title), p ? F.tag(p) : null);
  }
  function allChores(d) {
    var box = h("div.tvall");
    function draw() {
      var act = document.activeElement, at = act && box.contains(act) && act.getAttribute("data-k");
      box.innerHTML = "";
      F.choresOn(d).forEach(function (c) {
        var b = box.appendChild(choreRow(c, d));
        if (at === "c:" + c.key) b.focus();
      });
    }
    draw();
    F.sheet(t("chores") + ", " + (d === F.view.today ? t("today").toLowerCase() : F.long(d)), [box], [h("button.act.main", { "data-nav": "1", onclick: function () { F.closeTop(); } }, t("close"))], { redraw: draw });
  }
  F.fitTv = function () { // chores without room are counted, and opened from there
    var ul = document.querySelector(".tv aside ul:not(.tvcounts)"), li = ul && ul.children, i, hidden = 0, more;
    if (!ul || ul.scrollHeight <= ul.clientHeight + 1) return;
    more = h("button.tvchore.rest", { "data-nav": "1", "data-k": "chores", onclick: function () { allChores(S.day); } }, t("n_more", { n: 1 }));
    ul.appendChild(h("li", null, more));
    for (i = li.length - 2; i >= 0 && ul.scrollHeight > ul.clientHeight + 1; i--) { li[i].style.display = "none"; hidden++; }
    more.textContent = t("n_more", { n: hidden });
  };
  function detail(e) {
    var names = F.people(F.owners(e)).map(function (p) { return p.name; }).join(", ");
    F.sheet(e.title, [h("p.tvbig", null, F.long(F.day(e.start)) + ", " + F.when(e).toLowerCase()), names ? h("p.tvbig", null, names) : null, e.location ? h("p.tvbig", null, e.location) : null, e.notes ? h("p.tvbig", null, e.notes) : null, e.feed ? h("p.tvbig.source", null, icon("link"), t("from_feed", { name: (F.feed(e.feed) || { name: t("by_link") }).name })) : null],
      [h("button.act.main", { "data-nav": "1", onclick: function () { F.closeTop(); } }, t("close"))]);
  }
  F.tvKey = function (code) { // left and right move the day; true: taken
    if (F.busy) return false;
    if (code === 38 || code === 40) { // everything in one line, from the top: what is due, messages, events, chores
      var all = Array.prototype.filter.call(document.querySelectorAll("#due [data-nav], #app [data-nav]"), function (e) { return e.offsetWidth; }), i = all.indexOf(document.activeElement), to = i < 0 ? document.querySelector(".tvev") || all[0] : all[i + (code === 40 ? 1 : -1)];
      if (to) { to.focus(); if (to.scrollIntoView) to.scrollIntoView({ block: "nearest" }); }
      return true;
    }
    if (code !== 37 && code !== 39) return false;
    S.day = F.add(S.day, code === 39 ? 1 : -1);
    F.seek();
    return true;
  };

  /* Today and the days after it, in black and white. A person is an initial in a ring, never only a colour. */
  F.drawEink = function () {
    var v = F.view, d = v.today, evs = F.eventsOn(d), rest = [], i, x, meal = v.meals[d], chores = F.choresOn(d).filter(function (c) { return !c.done[d]; }); // events have the first right to the room
    function who(e) { return e.people.length > 1 && e.people.length === v.people.length ? null : F.people(e.people).map(function (p) { return h("i.ring", null, F.initial(p)); }); }
    function line(e, x) { return h("li", null, h("span.time", null, x === d ? F.when(e, x) : e.all_day ? "" : F.time(e.start)), h("span", null, e.title), who(e)); }
    for (i = 1; i < 7; i++) {
      x = F.add(d, i);
      rest.push(h("section", null, h("h3", null, F.dayShort(x) + " " + +x.slice(8, 10)), h("ul", null, F.eventsOn(x).map(function (e) { return line(e, x); }))));
    }
    return [h("div.ink", null,
      h("div.inkhead", null, h("b", null, "" + +d.slice(8, 10)), h("div", null, h("h1", null, F.dayName(d)), h("p", null, F.month(d) + ", " + t("week").toLowerCase() + " " + F.week(d)))),
      h("ul.inktoday", null, evs.length ? evs.map(function (e) { return line(e, d); }) : h("li", null, t("nothing"))),
      h("div.inkrow", null, h("p", null, h("strong", null, t("dinner")), meal && meal.title ? meal.title : "–"),
        chores.length ? h("p", null, h("strong", null, t("chores")), chores.slice(0, 4).map(function (c) { var p = F.person(c.person); return c.title + (p ? " (" + p.name + ")" : ""); }).join(", ") + (chores.length > 4 ? ", " + t("n_more", { n: chores.length - 4 }) : "")) : null),
      h("div.inkweek", null, rest),
      h("div.inkfoot", null, h("strong", null, t("made", { t: F.time(v.now), d: F.long(d) }))))];
  };
  F.fitInk = function () { // no scrolling: what has no room is counted
    Array.prototype.forEach.call(document.querySelectorAll(".inktoday, .inkweek ul"), function (ul) {
      var li = ul.children, i, hidden = 0, more;
      if (ul.scrollHeight <= ul.clientHeight + 1) return;
      more = h("li.inkmore");
      ul.appendChild(more);
      more.textContent = t("n_more", { n: 1 });
      for (i = li.length - 2; i >= 0 && ul.scrollHeight > ul.clientHeight + 1; i--) { li[i].style.display = "none"; hidden++; }
      more.textContent = t("n_more", { n: hidden });
    });
  };
})(Family);
