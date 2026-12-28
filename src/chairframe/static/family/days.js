/* What a day is, beside its events: weather, holidays, birthdays, the days left to something, what is due now, day or night,
   calendars by link, and their settings (docs/family-more.md). Whatever is not turned on, or not in the answer, takes no room. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, S = F.S;
  F.words({
    turns: ["{name} turns {n}", "{name} fyller {n}"], has_birthday: ["{name}'s birthday", "{name} har bursdag"], birthday: ["Birthday", "Bursdag"], birth_year: ["Year, if you like", "År, om du vil"], month_word: ["Month", "Måned"], no_date: ["Not set", "Ikke valgt"],
    days_left: ["{n} days", "{n} dager"], countdown: ["Count down the days to it", "Tell ned dagene til den"],
    remind: ["Remind us", "Minn oss på det"], at_start: ["When it starts", "Når den starter"], min_before: ["{n} min before", "{n} min før"], hour_before: ["1 hour before", "1 time før"], hours_before: ["{n} hours before", "{n} timer før"],
    day_before: ["1 day before", "1 dag før"], days_before: ["{n} days before", "{n} dager før"], week_before: ["1 week before", "1 uke før"], same_day: ["{t} that day", "{t} samme dag"], eve: ["{t} the day before", "{t} dagen før"], at_days: ["{t}, {n} days before", "{t}, {n} dager før"],
    five_most: ["Five reminders are the most.", "Fem påminnelser er det meste."], seen: ["Got it", "Sett"], in_min: ["in {n} min", "om {n} min"], in_hour: ["in 1 hour", "om 1 time"], in_hours: ["in {n} hours", "om {n} timer"], started: ["now", "nå"],
    w_sun: ["Sun", "Sol"], w_partly: ["Partly cloudy", "Delvis skyet"], w_cloud: ["Cloudy", "Skyet"], w_fog: ["Fog", "Tåke"], w_rain: ["Rain", "Regn"], w_sleet: ["Sleet", "Sludd"], w_snow: ["Snow", "Snø"], w_thunder: ["Thunder", "Torden"], wx_says: ["{w}, {a} to {b} degrees", "{w}, {a} til {b} grader"],
    feed_name: ["Name (empty: the calendar's own)", "Navn (tomt: kalenderens eget)"],
    from_feed: ["From {name}", "Fra {name}"], feed_fixed: ["It is read from there, so it cannot be changed here.", "Den leses derfra, og kan ikke endres her."],
    add_feed: ["Add a calendar by link", "Legg til kalender med lenke"], edit_feed: ["Calendar by link", "Kalender med lenke"], feed_help: ["For a school, a club or a team. Their events show here, and cannot be changed.", "For skolen, laget eller klubben. Avtalene deres vises her, og kan ikke endres."],
    link: ["Link to the calendar (iCal)", "Lenke til kalenderen (iCal)"], new_link: ["New link (empty: as it is)", "Ny lenke (tomt: som nå)"], link_wrong: ["The link must begin with https://, http:// or webcal://", "Lenken må begynne med https://, http:// eller webcal://"], reading_feed: ["Being read for the first time", "Leses for første gang"], read_at: ["Read {t}", "Lest {t}"], stop_feed: ["Remove", "Fjern"], feed_gone: ["Removed: {t}", "Fjernet: {t}"], by_link: ["By link", "Med lenke"],
    the_days: ["Weather and holidays", "Vær og helligdager"], holidays: ["Public holidays", "Helligdager"], none: ["None", "Ingen"], weather: ["Weather", "Vær"], weather_help: ["Only the place, rounded to about a kilometre, is sent, to Open-Meteo.", "Bare stedet, avrundet til omtrent en kilometer, sendes, til Open-Meteo."],
    choose_place: ["Choose a place", "Velg et sted"], other_place: ["Another place", "Et annet sted"], no_weather: ["No weather", "Ikke vis vær"], place_name: ["Name of the town or place", "Navn på byen eller stedet"], no_place: ["No place by that name.", "Fant ikke noe sted med det navnet."], no_answer: ["No answer. Try again in a little while.", "Fikk ikke svar. Prøv igjen om litt."],
    look: ["Light or dark", "Lys eller mørk"], look_auto: ["Dark at night", "Mørk om natten"], look_off: ["Always light", "Alltid lys"], look_on: ["Always dark", "Alltid mørk"],
    country_NO: ["Norway", "Norge"], country_SE: ["Sweden", "Sverige"], country_DK: ["Denmark", "Danmark"], country_GB: ["United Kingdom", "Storbritannia"], country_US: ["United States", "USA"]
  });
  F.icons({
    "w-sun": "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2.500V5M12 19v2.500M2.500 12H5M19 12h2.500M5.300 5.300L7 7M17 17l1.700 1.700M5.300 18.700L7 17M17 7l1.700-1.700",
    "w-partly": "M9 20a3.600 3.600 0 01-.3-7.200 5 5 0 019.500 1.100A3.100 3.100 0 0118 20zM5.300 13.200A4 4 0 1112 8.800M8.300 2v1.200M2.800 4.300l.9.900M.8 9.800H2M13.900 4.300l-.9.900",
    "w-cloud": "M7 18.500a4.200 4.200 0 01-.4-8.400 5.800 5.800 0 0111.100 1.300A3.600 3.600 0 0117.500 18.500z", "w-fog": "M4 9.500h16M4 13.500h16M7 17.500h10M8 5.500h8",
    "w-rain": "M7 14a3.900 3.900 0 01-.4-7.800 5.400 5.400 0 0110.400 1.200A3.300 3.300 0 0117 14zM8.500 17l-1.200 3.500M12.800 17l-1.200 3.500M17 17l-1.200 3.500", "w-sleet": "M7 14a3.900 3.900 0 01-.4-7.800 5.400 5.400 0 0110.400 1.200A3.300 3.300 0 0117 14zM8.500 17l-1.200 3.500M12.300 18.500h.01M17 17l-1.200 3.500",
    "w-snow": "M7 14a3.900 3.900 0 01-.4-7.800 5.400 5.400 0 0110.400 1.200A3.300 3.300 0 0117 14zM8 17.500h.01M12 17.500h.01M16 17.500h.01M10 21h.01M14 21h.01", "w-thunder": "M7 14a3.900 3.900 0 01-.4-7.800 5.400 5.400 0 0110.400 1.200A3.300 3.300 0 0117 14M12.500 11.500l-2.500 5h4L11.500 21.500",
    cake: "M4 20.500v-7.500h16v7.500zM4 16.500c1.300 1.200 2.700 1.200 4 0s2.700-1.200 4 0 2.700 1.200 4 0 2.700-1.200 4 0M12 13V9M12 5.500v.5", bell: "M6 16v-5a6 6 0 0112 0v5l2 2.500H4zM10 21.500h4",
    link: "M10 14a4 4 0 005.700 0l3-3A4 4 0 0013 5.300l-1 1M14 10a4 4 0 00-5.700 0l-3 3a4 4 0 005.700 5.700l1-1"
  });

  F.dayInfo = function (d) { return (F.view.days || {})[d] || {}; };
  function degrees(n) { n = Math.round(n); return (n < 0 ? "−" + -n : "" + n) + "°"; }
  function known(n) { return n !== null && n !== undefined && !isNaN(n); }
  F.weather = function (d) { // icon, highest, lowest; rain only when it is worth a coat
    var w = F.dayInfo(d).weather;
    if (!w || !known(w.max)) return null;
    return h("span.wx", { role: "img", "aria-label": t("wx_says", { w: t("w_" + w.icon), a: known(w.min) ? Math.round(w.min) : "–", b: Math.round(w.max) }) }, icon("w-" + w.icon), h("b", null, degrees(w.max)),
      known(w.min) ? h("i.low", null, degrees(w.min)) : null, w.rain >= 1 ? h("i.mm", null, Math.round(w.rain) + " mm") : null);
  };
  /* What the source asks for (CC BY 4.0), where a place is chosen and where the weather is shown large. */
  F.weatherBy = function () { return h("a.by", { href: "https://open-meteo.com/", target: "_blank", rel: "noopener noreferrer", onclick: function (e) { // a wall has no way back from another site
    if (S.screen === "phone") return;
    e.preventDefault();
    F.sheet("Open-Meteo.com", [h("p.readonly", null, "https://open-meteo.com/"), h("p", null, "CC BY 4.0")]);
  } }, "Weather data by Open-Meteo.com"); };
  F.holiday = function (d) { var x = F.dayInfo(d).holiday; return x && x.length ? h("p.holiday", null, [].concat(x).join(", ")) : null; };
  F.birthdays = function (d) {
    return (F.dayInfo(d).birthdays || []).map(function (b) {
      var p = F.person(b.person);
      return h("p.bday", null, h("i.tag", { style: "background:" + (p ? p.color : F.NOBODY) }, icon("cake")), h("span", null, known(b.age) && b.age > 0 ? t("turns", { name: b.name, n: b.age }) : t("has_birthday", { name: b.name })));
    });
  };

  F.daysLeft = function (n) { return n <= 0 ? t("today") : n === 1 ? t("tomorrow") : t("days_left", { n: n }); };
  F.countdowns = function () {
    var list = F.view.countdowns || [];
    if (!list.length) return null;
    return h("div.counts", null, list.map(function (c) {
      return h("button.count", { "data-nav": "1", onclick: function () { F.find(c.date, c.event); } }, h("b", null, F.daysLeft(c.days)), h("span", null, c.title));
    }));
  };

  // ---- calendars by link ----

  F.feed = function (key) { var all = F.view.feeds || [], i; for (i = 0; i < all.length; i++) if (all[i].key === key) return all[i]; return null; };
  F.owners = function (e) { var f; return e.people && e.people.length ? e.people : e.feed && (f = F.feed(e.feed)) && f.person ? [f.person] : []; };
  /* The colour of an event: its people's, else that of the calendar it is read from. */
  F.colour = function (e) { var ps = F.people(F.owners(e)), f = e.feed && F.feed(e.feed); return ps[0] ? ps[0].color : f && f.color || F.NOBODY; };
  F.paintEvent = function (e) { var who = F.owners(e); return F.people(who).length > 1 ? F.paint(who) : "background:" + F.colour(e); };
  F.feedEvent = function (e) {
    var f = F.feed(e.feed), names = F.people(F.owners(e)).map(function (p) { return p.name; }).join(", "), last = e.all_day ? F.add(e.end, -1) : F.day(e.end);
    F.sheet(e.title, [h("p.readonly", null, F.long(F.day(e.start)) + (last > F.day(e.start) ? " – " + F.long(last) : "")), h("p.readonly", null, F.when(e)), names ? h("p.readonly", null, names) : null, e.location ? h("p.readonly", null, e.location) : null, e.notes ? h("p.readonly", null, e.notes) : null,
      h("p.source", null, icon("link"), h("span", null, t("from_feed", { name: f && f.name || t("by_link").toLowerCase() }) + ". " + t("feed_fixed")))],
    [h("button.act.main", { "data-nav": "1", onclick: function () { F.closeTop(); } }, t("close"))]);
  };
  function box(attrs) { attrs["data-nav"] = "1"; attrs.autocomplete = "off"; return h("input", attrs); }
  function field(label, el) { return h("label.field", null, h("span", null, label), el); }
  F.editFeed = function (f) {
    var name = box({ id: "feed", maxlength: Limits.of("feeds", "name"), value: f ? f.name : "" }), url = box({ type: "url", autocapitalize: "none", spellcheck: "false", maxlength: 2000, placeholder: "https://" }), who = f && f.person ? [f.person] : [], color = f && f.color || F.COLORS[6], wrong = h("p.wrong", { role: "alert" });
    var colours = h("div.field", null, h("span", null, t("colour")), F.swatches(color, function (c) { color = c; }));
    function layout() { colours.style.display = who.length ? "none" : ""; } // somebody's: in that person's colour
    layout();
    var s = F.sheet(t(f ? "edit_feed" : "add_feed"), [f ? null : h("p", null, t("feed_help")), f && f.problem ? h("p.wrong", null, f.problem) : null, field(t("feed_name"), name), field(t(f ? "new_link" : "link"), url),
      h("div.field", null, h("span", null, t("whose")), F.picker(who, false, layout)), colours, wrong],
    [f ? h("button.act.kill", { "data-nav": "1", onclick: function () {
      F.ops([{ coll: "feeds", key: f.key, "delete": true }]);
      s.close();
      F.toast(t("feed_gone", { t: f.name }), function () { F.ops([{ coll: "feeds", key: f.key, set: { name: f.name } }]); });
    } }, t("stop_feed")) : null, h("button.act.main", { "data-nav": "1", onclick: function () {
      var link = url.value.trim().replace(/^webcals?:\/\//i, "https://"), set = { name: name.value.trim(), color: color, person: who[0] || "" };
      if (link ? !/^https?:\/\/[^\s\/]+/i.test(link) : !f) { wrong.textContent = t("link_wrong"); return url.focus(); }
      if (link) set.url = link;
      if (F.send([{ coll: "feeds", key: f ? f.key : F.id(), set: set }], s)) s.close();
    } }, t("save"))], { focus: f ? null : "#feed" });
  };
  F.feedRows = function () {
    return (F.view.feeds || []).map(function (f) {
      var at = f.read_at ? atLocal(f.read_at) : "";
      return h("button.row.account", { "data-nav": "1", onclick: function () { F.editFeed(f); } }, h("i.mark", { style: "background:" + F.colour({ feed: f.key, people: [] }) }),
        h("span", null, f.name || t("by_link"), h("small", null, t("by_link") + " · " + (at ? t("read_at", { t: (F.day(at) === F.view.today ? "" : F.date(F.day(at)) + " ") + F.time(at) }) : f.problem ? t("trouble") : t("reading_feed"))), f.problem ? h("small.wrong", null, f.problem) : null));
    });
  };

  // ---- settings ----

  function set(o) { F.ops([{ coll: "settings", key: "family", set: o }]); }
  function chips(label, all, now, f) {
    return h("div.pick", { role: "group", "aria-label": label }, all.map(function (x) { return h("button.chip.dayc", { "data-nav": "1", "aria-pressed": x[0] === now ? "true" : "false", onclick: function () { f(x[0]); } }, x[1]); }));
  }
  F.daySettings = function () {
    var s = F.view.settings, place = s.place && s.place.name;
    return [h("section", null, h("h2", null, t("the_days")), h("p", null, t("holidays")), chips(t("holidays"), [["", t("none")]].concat(["NO", "SE", "DK", "GB", "US"].map(function (c) { return [c, t("country_" + c)]; })), s.holidays || "", function (c) { set({ holidays: c }); }),
      h("p", null, t("weather") + (place ? ": " + place : "")), h("button.act", { "data-nav": "1", onclick: choosePlace }, icon("pin"), t(place ? "other_place" : "choose_place")), place ? h("button.act", { "data-nav": "1", onclick: function () { set({ place: null }); } }, t("no_weather")) : null, place ? h("div", null, F.weatherBy()) : null),
    h("section", null, h("h2", null, t("look")), h("p"), chips(t("look"), [["auto", t("look_auto")], ["off", t("look_off")], ["on", t("look_on")]], s.dark || "auto", function (d) { set({ dark: d }); }))];
  };
  function choosePlace() {
    var q = box({ id: "place", maxlength: 80 }), out = h("div.results", { role: "status" }), timer, asked = 0;
    var s = F.sheet(t("choose_place"), [h("p", null, t("weather_help")), field(t("place_name"), q), out, F.weatherBy()], null, { focus: "#place" });
    q.oninput = function () { clearTimeout(timer); timer = setTimeout(ask, 400); };
    function ask() {
      var text = q.value.trim(), mine = ++asked;
      if (text.length < 2) { out.innerHTML = ""; return; }
      F.request("GET", "/places?q=" + encodeURIComponent(text), null, function (status, r) {
        if (mine !== asked) return;
        out.innerHTML = "";
        if (status !== 200 || !r) { out.appendChild(h("p.wrong", null, r && typeof r.detail === "string" ? r.detail : t("no_answer"))); return; }
        if (!(r.places || []).length) out.appendChild(h("p.nothing", null, t("no_place")));
        (r.places || []).forEach(function (p) {
          out.appendChild(h("button.row", { "data-nav": "1", onclick: function () { s.close(); set({ place: { name: p.name, lat: p.lat, lon: p.lon } }); } }, h("span", null, p.name, p.region ? h("small", null, p.region) : null)));
        });
      });
    }
  }

  // ---- in the sheets of an event and a person ----

  function ahead(m, allDay) { // minutes before, in words
    var n, x;
    if (allDay) { x = F.plus("2000-01-31T09:00", -m); n = F.between(F.day(x), "2000-01-31"); return n === 7 && F.time(x) === "09:00" ? t("week_before") : t(n === 0 ? "same_day" : n === 1 ? "eve" : "at_days", { t: F.time(x), n: n }); }
    if (!m) return t("at_start");
    if (m === 10080) return t("week_before");
    if (m % 1440 === 0) return m === 1440 ? t("day_before") : t("days_before", { n: m / 1440 });
    if (m % 60 === 0) return m === 60 ? t("hour_before") : t("hours_before", { n: m / 60 });
    return t("min_before", { n: m });
  }
  /* chosen: the list of minutes, changed in place. The box has redo(allDay), for when that changes. */
  F.reminders = function (chosen, allDay) {
    var el = h("div.pick", { role: "group", "aria-label": t("remind") });
    el.redo = function (whole) {
      var all = whole ? [0, 900, 10080] : [0, 10, 30, 60, 1440];
      chosen.forEach(function (m) { if (all.indexOf(m) < 0) all.push(m); });
      all.sort(function (a, b) { return a - b; });
      el.innerHTML = "";
      all.forEach(function (m) {
        var b = h("button.chip.dayc", { "data-nav": "1", "aria-pressed": chosen.indexOf(m) >= 0 ? "true" : "false", onclick: function () {
          var i = chosen.indexOf(m);
          if (i < 0 && chosen.length >= 5) return F.toast(t("five_most"));
          if (i >= 0) chosen.splice(i, 1); else chosen.push(m);
          chosen.sort(function (a, b) { return a - b; });
          b.setAttribute("aria-pressed", i < 0 ? "true" : "false");
        } }, ahead(m, whole));
        el.appendChild(b);
      });
    };
    el.redo(allDay);
    return el;
  };
  /* Day and month, and the year if it is known: a date field cannot leave the year out. */
  F.birthday = function (was) {
    var m = /^(\d{4}|-)-(\d\d)-(\d\d)$/.exec(was || ""), i, days = [["", "–"]], months = [["", t("no_date")]];
    for (i = 1; i < 32; i++) days.push([("0" + i).slice(-2), "" + i]);
    for (i = 1; i < 13; i++) months.push([("0" + i).slice(-2), F.month("2000-" + ("0" + i).slice(-2) + "-01")]);
    function choose(all, now, label) { return h("select", { "data-nav": "1", "aria-label": label }, all.map(function (x) { return h("option", { value: x[0], selected: x[0] === now }, x[1]); })); }
    var day = choose(days, m ? m[3] : "", t("day")), month = choose(months, m ? m[2] : "", t("month_word")), year = box({ type: "number", min: 1900, max: 2100, placeholder: t("birth_year"), "aria-label": t("birth_year"), value: m && m[1] !== "-" ? m[1] : "" });
    return { el: h("div.field", null, h("span", null, t("birthday")), h("div.two.born", null, day, month), year), value: function () {
      if (!day.value || !month.value) return "";
      var full = /^(19|20)\d\d$/.test(year.value), last = new Date(Date.UTC(full ? +year.value : 2000, +month.value, 0)).getUTCDate();
      return (full ? year.value : "-") + "-" + month.value + "-" + ("0" + Math.min(+day.value, last)).slice(-2);
    } };
  };

  // ---- what is due: a strip over everything, until it is touched or the event has begun ----

  var due = F.saved("family.due") || [], seen = F.saved("family.seen") || [], askedAt = 0, askedRev = -1, strip = null, shown = "[]";
  var nowLocal = F.nowLocal;
  function atLocal(at) { return typeof at === "number" ? F.localOf(at * 1000) : ("" + at).slice(0, 16); } // Unix seconds, or the wall's own time
  function dueAt(r) { return typeof r.minutes === "number" ? F.plus(r.start.length > 10 ? r.start : r.start + "T09:00", -r.minutes) : atLocal(r.at); } // rather than trust the clock of an old tablet
  function mark(r) { return r.id + "|" + r.start + "|" + r.minutes; }
  function over(r, now) { return r.start.length > 10 ? now > F.plus(r.start, 10) : now >= r.start + "T21:00"; }
  function askDue() {
    askedAt = F.mono();
    askedRev = F.view.rev;
    F.request("GET", "/reminders", null, function (status, list) {
      if (status !== 200 || !F.view) return;
      list = Array.isArray(list) ? list : list && list.reminders || [];
      var have = {}, now = nowLocal();
      list = list.filter(function (r) { have[mark(r)] = 1; return r.id && r.start; });
      due.forEach(function (r) { // the server tells of what is coming; what has come is kept here, unless the event was moved or deleted
        if (have[mark(r)] || dueAt(r) > now || over(r, now)) return;
        var d = F.day(r.start), there = F.view.events.filter(function (e) { return e.id === r.id; })[0];
        if (d >= F.view.from && d < F.view.to ? there && there.start === r.start : true) list.push(r);
      });
      due = list;
      F.save("family.due", due);
      tick();
    });
  }
  /* What the server has not told of yet: events made or moved while it is away. */
  function untold() {
    var out = [];
    F.view.events.forEach(function (e) { if (e.guess) (e.remind || []).forEach(function (m) { out.push({ id: e.id, title: e.title, start: e.start, people: e.people || [], minutes: m }); }); });
    return out;
  }
  function there(r) { // not one that was moved or deleted since
    var d = F.day(r.start);
    return !(d >= F.view.from && d < F.view.to) || F.view.events.some(function (e) { return e.id === r.id && e.start === r.start; });
  }
  function soon(r, now) {
    var n;
    if (r.start.length <= 10) { n = F.between(F.day(now), r.start); return n <= 0 ? t("today") : n === 1 ? t("tomorrow") : F.long(r.start); }
    n = F.minutes(now, r.start);
    if (n <= 0) return F.time(r.start) + ", " + t("started");
    if (F.day(r.start) !== F.day(now)) return (F.between(F.day(now), F.day(r.start)) === 1 ? t("tomorrow") : F.long(F.day(r.start))) + " " + F.time(r.start);
    return F.time(r.start) + ", " + (n < 60 ? t("in_min", { n: n }) : n < 90 ? t("in_hour") : t("in_hours", { n: Math.round(n / 60) }));
  }
  function tick() {
    if (!F.view || S.screen === "eink") return;
    if (F.view.rev !== askedRev || F.mono() - askedAt > 300000) askDue();
    var now = nowLocal(), said = {}, before = strip ? strip.children.length : 0, text, on = due.concat(untold()).filter(function (r) {
      if (!there(r) || dueAt(r) > now || over(r, now) || seen.indexOf(mark(r)) >= 0 || said[r.id]) return false;
      return (said[r.id] = true); // an hour before and ten minutes before: said once
    }).slice(0, 3);
    text = JSON.stringify(on.map(function (r) { return [F.lang, r.id, r.title, soon(r, now), r.people]; }));
    if (text === shown) return;
    shown = text;
    if (!strip) { strip = h("div", { id: "due", role: "alert" }); document.body.insertBefore(strip, document.body.firstChild); }
    strip.className = S.screen;
    strip.innerHTML = "";
    on.forEach(function (r) {
      strip.appendChild(h("div.duerow", null, icon("bell"), h("p", null, h("b", null, r.title), h("span", null, soon(r, now))), h("span.tags", null, F.people(r.people).map(F.tag)),
        h("button.act.main", { "data-nav": "1", "aria-label": t("seen") + ", " + r.title, onclick: function () {
          due.concat(untold()).forEach(function (x) { if (x.id === r.id && dueAt(x) <= nowLocal()) seen.push(mark(x)); });
          seen = seen.slice(-60);
          F.save("family.seen", seen);
          tick();
        } }, t("seen"))));
    });
    document.documentElement.style.setProperty("--due", strip.offsetHeight + "px"); // a sheet begins under the strip
    if (before !== on.length) F.draw(); // the page has another height now
  }
  F.dueTick = tick;

  // ---- dark ----

  function sunDown(place) { // the sun's height now, from the date and the place alone; 4 degrees under is dusk
    var R = Math.PI / 180, n = F.epoch() / 86400000 - 10957.5, g = (357.528 + 0.9856003 * n) * R, l = (280.46 + 0.9856474 * n + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * R, e = 23.439 * R;
    var ra = Math.atan2(Math.cos(e) * Math.sin(l), Math.cos(l)), dec = Math.asin(Math.sin(e) * Math.sin(l)), hour = ((18.697374558 + 24.06570982441908 * n) % 24 * 15 + place.lon) * R - ra;
    return Math.asin(Math.sin(place.lat * R) * Math.sin(dec) + Math.cos(place.lat * R) * Math.cos(dec) * Math.cos(hour)) / R < -4;
  }
  F.isDark = function () {
    var s = F.view ? F.view.settings : { dark: F.saved("family.dark") ? "on" : "off" }, how = s.dark || "auto", hour;
    if (S.screen === "tv") return true;
    if (S.screen === "eink") return false;
    if (how !== "auto") return how === "on";
    if (s.place && known(s.place.lat) && known(s.place.lon)) return sunDown(s.place);
    hour = +F.time(nowLocal()).slice(0, 2);
    return hour >= 21 || hour < 7;
  };
  F.shade = function () {
    var dark = F.isDark(), root = document.documentElement, meta = document.querySelector("meta[name=theme-color]");
    root.classList[dark ? "add" : "remove"]("dark");
    if (meta) meta.content = dark ? "#16181a" : "#ffdf5d";
    if (F.view) F.save("family.dark", dark);
  };
})(Family);
