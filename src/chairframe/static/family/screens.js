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
    return [F.banner(), h("div.tvweek", null, days), h("main.tv", null,
      h("div.tvmain", null, h("h1", null, d === v.today ? t("today") + ", " + (F.lang === "nb" ? F.long(d).toLowerCase() : F.long(d)) : F.long(d)), F.holiday(d), F.birthdays(d),
        h("div.tvevs", { "data-scroll": "tv" }, evs.length ? evs.map(function (e) {
          return h("button.tvev" + (F.isPast(e) ? ".gone" : ""), { "data-nav": "1", "data-tv": e.id, onclick: function () { detail(e); } }, h("i.mark", { style: F.paintEvent(e) }), h("span.time", null, F.when(e, d)), h("span.title", null, e.title),
            h("span.names", null, F.people(F.owners(e)).map(function (p) { return p.name; }).join(", ")));
        }) : h("p.nothing", null, F.knows(d) ? t("nothing") : t("not_known")))),
      h("aside", null, h("div.tvclock", { id: "clock" }, F.time(F.nowLocal())),
        h("h2", null, t("dinner")), h("p", null, meal && meal.title ? meal.title : t("no_dinner")),
        chores.length ? h("h2", null, t("chores")) : null, h("ul", null, chores.map(function (c) {
          var p = F.person(c.person);
          return h("li" + (c.done[d] ? ".done" : ""), null, p ? F.tag(p) : null, c.title);
        })), (v.countdowns || []).length ? h("ul.tvcounts", null, v.countdowns.slice(0, 2).map(function (c) { return h("li", null, h("b", null, F.daysLeft(c.days)), h("span", null, c.title)); })) : null, h("p.keys", null, t("keys"))))];
  };
  F.fitTv = function () { // chores without room are counted
    var ul = document.querySelector(".tv aside ul:not(.tvcounts)"), li = ul && ul.children, i, hidden = 0, more;
    if (!ul || ul.scrollHeight <= ul.clientHeight + 1) return;
    more = ul.appendChild(h("li", null, t("n_more", { n: 1 })));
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
