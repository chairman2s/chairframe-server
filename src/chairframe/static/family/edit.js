/* Everything that changes something: the sheets, ticking off, dragging, the school note. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, stack = [];

  F.sheet = function (title, body, foot, opts) {
    var before = document.activeElement, el, said = h("p.wrong.said", { role: "alert" }), me = { close: close, say: function (text) { said.textContent = text; }, redraw: opts && opts.redraw };
    el = h("div.shade", { onclick: function (e) { if (e.target === el && !(opts && opts.keep)) close(); } },
      h("div.sheet" + (opts && opts.full ? ".full" : opts && opts.wide ? ".wide" : ""), { role: "dialog", "aria-modal": "true", "aria-label": title },
        h("div.sheethead", null, h("h2", null, title), h("button.round", { "data-nav": "1", "aria-label": t("close"), onclick: close }, icon("x"))),
        h("div.sheetbody", null, body), said, foot ? h("div.sheetfoot", null, foot) : null));
    document.getElementById("layer").appendChild(el);
    stack.push(me);
    F.busy = true;
    var first = el.querySelector(opts && opts.focus ? opts.focus : ".sheetbody [data-nav]");
    if (first && (F.S.screen !== "phone" || (opts && opts.focus))) first.focus();
    function close() {
      var i = stack.indexOf(me);
      if (i < 0) return;
      stack.splice(i, 1);
      el.parentNode.removeChild(el);
      F.busy = stack.length > 0;
      if (opts && opts.onclose) opts.onclose();
      if (before && before !== document.body && document.contains(before) && (F.busy || before.tagName !== "INPUT")) before.focus(); // first, so that the page knows where it was
      if (!F.busy) F.draw();
    }
    return me;
  };
  F.redrawSheets = function () { stack.slice().forEach(function (s) { if (s.redraw) s.redraw(); }); };
  F.closeTop = function () { if (!stack.length) return false; stack[stack.length - 1].close(); return true; };

  var toastTimer;
  F.toast = function (text, undo, long) {
    var box = document.getElementById("toast");
    clearTimeout(toastTimer);
    box.innerHTML = "";
    box.appendChild(h("div", { role: "status" }, h("span", null, text), undo ? h("button", { "data-nav": "1", onclick: function () { box.innerHTML = ""; undo(); } }, t("undo")) : null));
    toastTimer = setTimeout(function () { box.innerHTML = ""; }, undo || long ? 8000 : 4000);
  };

  function field(label, input) { return h("label.field", null, h("span", null, label), input); }
  function text(v, attrs) { attrs = attrs || {}; attrs.value = v || ""; attrs["data-nav"] = "1"; attrs.autocomplete = "off"; return h("input", attrs); }
  function sw(label, on, f) {
    var b = h("button.switch", { "data-nav": "1", role: "switch", "aria-checked": on ? "true" : "false", onclick: function () {
      on = !on; b.setAttribute("aria-checked", on ? "true" : "false"); f(on);
    } }, h("span", null, label), h("i"));
    return b;
  }
  function save(f) { return h("button.act.main", { "data-nav": "1", onclick: f }, t("save")); }
  function kill(f) { return h("button.act.kill", { "data-nav": "1", onclick: f }, t("remove")); }
  function pick(chosen, multi, f) { // people
    return h("div.pick", { role: "group", "aria-label": t("who") }, F.view.people.map(function (p) {
      var b = h("button.chip", { "data-nav": "1", "aria-pressed": "false", onclick: function () {
        var i = chosen.indexOf(p.key);
        if (i >= 0) chosen.splice(i, 1);
        else { if (!multi) chosen.length = 0; chosen.push(p.key); }
        paint();
        if (f) f();
      } }, p.name);
      return b;
    }));
    function paint() { }
  }
  F.picker = picker;
  function picker(chosen, multi, f) {
    var box = pick(chosen, multi, function () { paint(); if (f) f(); });
    function paint() {
      Array.prototype.forEach.call(box.children, function (b, i) {
        var p = F.view.people[i], on = chosen.indexOf(p.key) >= 0;
        b.setAttribute("aria-pressed", on ? "true" : "false");
        b.className = "chip" + (on ? "" : " hollow");
        b.style.cssText = on ? "background:" + p.color : "border-color:" + p.color;
      });
    }
    paint();
    return box;
  }

  F.form = { field: field, text: text, sw: sw, save: save, kill: kill, picker: picker }; // for the sheets in the other files

  // ---- events ----

  var DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
  F.rule = function (kind, d) {
    var w = "BYDAY=" + DAYS[F.weekday(d)];
    return { "": "", daily: "FREQ=DAILY", weekdays: "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", weekly: "FREQ=WEEKLY;" + w, biweekly: "FREQ=WEEKLY;INTERVAL=2;" + w,
      monthly: "FREQ=MONTHLY;BYMONTHDAY=" + +d.slice(8, 10), yearly: "FREQ=YEARLY;BYMONTH=" + +d.slice(5, 7) + ";BYMONTHDAY=" + +d.slice(8, 10) }[kind];
  };
  function kindOf(rule, d) {
    var bare = (rule || "").replace(/;?UNTIL=[^;]*/, "").replace(/;?WKST=[^;]*/, ""), k, all = ["", "daily", "weekdays", "weekly", "biweekly", "monthly", "yearly"];
    for (k = 0; k < all.length; k++) if (F.rule(all[k], d) === bare) return all[k];
    return { "FREQ=WEEKLY": "weekly", "FREQ=MONTHLY": "monthly", "FREQ=YEARLY": "yearly", "FREQ=WEEKLY;INTERVAL=2": "biweekly" }[bare] || "own";
  }
  function until(rule) { var m = /UNTIL=(\d{4})(\d\d)(\d\d)/.exec(rule || ""); return m ? m[1] + "-" + m[2] + "-" + m[3] : ""; }

  /* Somebody else's invitation: only its own service can change or answer it. */
  F.invitation = function (e) { return e && e.invited ? h("p.source.invited", null, icon("link"), h("span", null, t("invited", { x: F.service(e.invited) }))) : null; };
  /* old: an occurrence from the view, or null for a new event on day d. seed: fields to begin with. */
  F.editEvent = function (old, d, seed) {
    if (old && old.feed) return F.feedEvent(old);
    var hour = F.time(F.nowLocal()).slice(0, 2), e = old || seed || {}, day = old ? F.day(old.start) : (seed && seed.start ? F.day(seed.start) : d), chosen = (e.people || []).slice();
    var allDay = !!e.all_day, begin = !allDay && e.start ? F.time(e.start) : (d === F.view.today && +hour < 22 ? ("0" + (+hour + 1)).slice(-2) + ":00" : "17:00");
    var lastDay = e.end ? (allDay ? F.add(e.end, -1) : F.day(e.end)) : day, finish = !allDay && e.end ? F.time(e.end) : F.time(F.plus(day + "T" + begin, 60));
    var title = text(e.title, { id: "ev-title", maxlength: Limits.of("events", "title") }), day1 = text(day, { type: "date", min: "1900-01-01", max: "2199-12-31" }), day2 = text(lastDay, { type: "date", min: "1900-01-01", max: "2199-12-31" }), from = text(begin, { type: "time" }), to = text(finish, { type: "time" }), place = text(e.location, { maxlength: Limits.of("events", "location") }), notes = h("textarea", { rows: 3, "data-nav": "1", maxlength: Limits.of("events", "notes"), value: e.notes || "" });
    var kind0 = old && old.repeats ? kindOf(old.rrule, day) : "", options = ["", "daily", "weekdays", "weekly", "biweekly", "monthly", "yearly"].concat(kind0 === "own" ? ["own"] : []);
    var rep = h("select", { "data-nav": "1" }, options.map(function (k) { return h("option", { value: k, selected: k === kind0 }, t(k === "" ? "never" : k === "own" ? "own_rule" : k)); }));
    var stop = text(old ? until(old.rrule) : "", { type: "date" }), wrong = h("p.wrong", { role: "alert" });
    var minutes = (e.remind || []).slice(), bells = F.reminders(minutes, allDay), counting = !!e.countdown;
    var stopRow = field(t("until"), stop), day2Row = field(t("last_day"), day2), times = h("div.two", null, field(t("from"), from), field(t("to"), to));
    function layout() {
      times.style.display = allDay ? "none" : "";
      day2Row.style.display = allDay || day2.value !== day1.value ? "" : "none";
      stopRow.style.display = rep.value ? "" : "none";
    }
    var wasDay = day, wasFrom = begin;
    day1.onchange = function () { if (day1.value) { if (day2.value) day2.value = F.add(day2.value, F.between(wasDay, day1.value)); wasDay = day1.value; } layout(); };
    from.onchange = function () { // the length stays
      if (!from.value || !to.value) return;
      to.value = F.time(F.plus(day + "T" + from.value, (F.minutes(day + "T" + wasFrom, day + "T" + to.value) + 1440) % 1440));
      wasFrom = from.value;
    };
    rep.onchange = layout;
    layout();

    function fields() {
      var s = { title: title.value.trim(), all_day: allDay, location: place.value.trim(), notes: notes.value.trim(), people: chosen, remind: minutes, countdown: counting };
      if (!s.title) return bad("title_needed");
      if (!day1.value) return bad("day");
      if (allDay) { s.start = day1.value; s.end = F.add(day2.value || day1.value, 1); }
      else {
        s.start = day1.value + "T" + (from.value || "00:00");
        s.end = (day2.value && day2.value > day1.value ? day2.value : day1.value) + "T" + (to.value || from.value || "00:00");
        if (s.end < s.start && day2.value === day1.value) s.end = F.add(day1.value, 1) + s.end.slice(10); // past midnight
      }
      if (s.end < s.start || (allDay && s.end <= s.start)) return bad("end_first");
      if (day1.value < "1900" || day1.value > "2199-12-31") return bad("bad_year");
      if (F.between(F.day(s.start), F.day(s.end)) > 3699) return bad("too_far");
      s.rrule = rep.value === "own" ? (old.rrule || "").replace(/;?UNTIL=[^;]*/, "") : F.rule(rep.value, day1.value);
      if (s.rrule && stop.value) {
        if (stop.value < day1.value) return bad("end_first");
        s.rrule = s.rrule.replace(/;?COUNT=\d+/, "") + ";UNTIL=" + stop.value.replace(/-/g, "") + (allDay ? "" : "T235959");
      }
      return s;
    }
    function bad(k) { wrong.textContent = t(k); if (k === "title_needed") title.focus(); return null; }
    function store() {
      var s = fields(), diff, k, x;
      if (!s) return;
      if ((x = Limits.check("events", s))) return sheet.say(F.says(x));
      if (!old) {
        s.tz = allDay ? "" : F.view.settings.tz;
        F.ops([{ coll: "events", key: F.id(), set: s }]);
        sheet.close();
        F.showDay(day1.value);
        return;
      }
      diff = {};
      old.remind = old.remind || [];
      old.countdown = !!old.countdown;
      for (k in s) if (JSON.stringify(s[k]) !== JSON.stringify(k === "rrule" ? old.rrule || "" : old[k])) diff[k] = s[k];
      if (diff.rrule !== undefined && kindOf(old.rrule, F.day(old.start)) === rep.value && until(old.rrule) === stop.value && day1.value === F.day(old.start)) delete diff.rrule;
      if (diff.all_day !== undefined) { diff.start = s.start; diff.end = s.end; diff.tz = allDay ? "" : F.view.settings.tz; }
      if (diff.countdown !== undefined && old.repeats) { // for the event as a whole: no need to ask which dates
        F.ops([{ coll: "events", key: old.event, set: { countdown: counting } }]);
        delete diff.countdown;
      }
      if (!Object.keys(diff).length) return sheet.close();
      F.change(old, diff, function () { sheet.close(); });
    }
    var sheet = F.sheet(old ? t("edit_event") : t("new_event"), [
      F.invitation(old), field(t("what"), title), h("div.field", null, h("span", null, t("who")), picker(chosen, true)),
      sw(t("all_day"), allDay, function (on) { allDay = on; bells.redo(on); layout(); }),
      field(t("day"), day1), times, day2Row, h("div.two", null, field(t("repeat"), rep), stopRow), h("div.field", null, h("span", null, t("remind")), bells), field(t("place"), place), field(t("notes"), notes), sw(t("countdown"), counting, function (on) { counting = on; }), wrong
    ], [old ? kill(function () { F.removeEvent(old, function () { sheet.close(); }); }) : null, save(store)], { focus: old ? null : "#ev-title" });
    title.onkeydown = function (ev) { if (ev.keyCode === 13) store(); };
  };

  function scope(done) {
    var s = F.sheet(t("which"), ["only_this", "this_later", "all_dates"].map(function (k) {
      return h("button.act.wide", { "data-nav": "1", onclick: function () { s.close(); done(k); } }, t(k));
    }));
  }

  /* Changes an occurrence: at once, or, when it repeats, after asking which dates. */
  F.change = function (e, set, done) {
    var delta = set.start ? F.between(F.day(e.start), F.day(set.start)) : 0;
    if (!e.repeats) { F.ops([{ coll: "events", key: e.event, set: set }]); return done && done(); }
    function whole(set) { // the same change for the series: its own first date, moved as far
      var s = {}, k;
      for (k in set) s[k] = set[k];
      return s;
    }
    if (set.rrule !== undefined || set.all_day !== undefined) return finish("this_later"); // cannot be for one date
    scope(finish);
    function finish(which) {
      var s = whole(set);
      if (which === "only_this") {
        if (s.start && !s.end) s.end = e.end;
        if (s.end && !s.start) s.start = e.start;
        F.ops([{ coll: "overrides", key: e.event + "@" + e.date, set: s }]);
      } else if (which === "this_later") {
        if (!s.start) { s.start = e.start; s.end = s.end || e.end; }
        s.end = s.end || e.end;
        if (delta && s.rrule === undefined) {
          s.rrule = Guess.move(e.rrule, F.day(e.start), F.day(s.start));
          if (s.rrule === undefined) delete s.rrule; // one that the page cannot move: the server does
        }
        F.ops([{ coll: "events", key: e.event, split: e.date, to: F.id(), set: s }]);
      } else F.ops([{ coll: "events", key: e.event, occurrence: e.date, set: s }]); // the server moves the first date as far as this one moved
      if (done) done();
    }
  };
  F.removeEvent = function (e, done) {
    function gone() { if (done) done(); F.toast(t(e.invited ? "deleted_invited" : "deleted", { t: e.title, x: F.service(e.invited) }), F.undoDelete ? undo : null, !!e.invited); }
    var undo;
    if (!e.repeats) {
      F.ops([{ coll: "events", key: e.event, "delete": true }]);
      undo = function () { F.ops([{ coll: "events", key: e.event, set: {} }]); };
      F.undoDelete = true;
      return gone();
    }
    scope(function (which) {
      if (which === "only_this") {
        F.ops([{ coll: "overrides", key: e.event + "@" + e.date, set: { cancelled: true } }]);
        undo = function () { F.ops([{ coll: "overrides", key: e.event + "@" + e.date, set: { cancelled: false } }]); };
      } else if (which === "this_later") {
        F.ops([{ coll: "events", key: e.event, split: e.date, "delete": true }]);
        undo = null;
      } else {
        F.ops([{ coll: "events", key: e.event, "delete": true }]);
        undo = function () { F.ops([{ coll: "events", key: e.event, set: {} }]); };
      }
      F.undoDelete = !!undo;
      gone();
    });
  };

  F.showDay = function (d) { if (d < F.window.from || d >= F.window.to || F.S.view !== "week") F.goDay(d); };
  F.dayList = function (d) {
    var s = F.sheet(F.long(d), F.eventsOn(d).map(function (e) {
      return h("button.row", { "data-nav": "1", onclick: function () { s.close(); F.editEvent(e); } }, h("i.mark", { style: F.paintEvent(e) }), h("span.time", null, F.when(e, d)), h("span", null, e.title));
    }), h("button.act.main", { "data-nav": "1", onclick: function () { s.close(); F.editEvent(null, d); } }, icon("plus"), t("new_event")));
  };

  // ---- lists and chores (dinners: recipes.js) ----

  F.editList = function (l) {
    var name = text(l && l.title, { id: "list", maxlength: Limits.of("lists", "title") }), s = F.sheet(l ? l.title : t("new_list"), [field(t("list_name"), name)], [
      l ? kill(function () {
        F.ops([{ coll: "lists", key: l.key, "delete": true }].concat(l.items.map(function (i) { return { coll: "items", key: i.key, "delete": true }; })));
        s.close();
        F.toast(t("deleted", { t: l.title }), function () { F.ops([{ coll: "lists", key: l.key, set: { title: l.title } }].concat(l.items.map(function (i) { return { coll: "items", key: i.key, set: { text: i.text } }; }))); });
      }) : null,
      save(function () { if (name.value.trim()) { F.ops([{ coll: "lists", key: l ? l.key : F.id(), set: l ? { title: name.value.trim() } : { title: name.value.trim(), order: F.epoch() } }]); s.close(); } })], { focus: "#list" });
  };

  /* One thing on a list: whose it is, by when, and on which shelf it stands. */
  F.editItem = function (it, l) {
    var what = text(it.text, { maxlength: Limits.of("items", "text") }), who = it.person ? [it.person] : [], due = text(it.due, { type: "date" }), lists = F.view.lists || [], guess = window.Shelves ? Shelves.of(it.text) : "", nb = F.lang === "nb" ? 1 : 0;
    var where = lists.length > 1 ? h("select", { "data-nav": "1" }, lists.map(function (x) { return h("option", { value: x.key, selected: x.key === l.key }, x.title); })) : null;
    var shelf = window.Shelves && (it.shelf || guess) ? h("select", { "data-nav": "1" }, [h("option", { value: "" }, guess ? Shelves.names[guess][nb] : t("other_shelf"))].concat(Shelves.order.filter(function (k) { return k !== guess; }).map(function (k) {
      return h("option", { value: k, selected: k === it.shelf }, Shelves.names[k][nb]);
    }))) : null;
    var s = F.sheet(t("edit_item"), [field(t("what"), what), h("div.field", null, h("span", null, t("who")), picker(who, false)), field(t("due"), due),
      h("div.pick", null, [["today", 0], ["tomorrow", 1], ["in_a_week", 7]].map(function (x) { return h("button.chip.dayc", { "data-nav": "1", onclick: function () { due.value = F.add(F.view.today, x[1]); } }, t(x[0])); }),
        h("button.chip.dayc", { "data-nav": "1", onclick: function () { due.value = ""; } }, t("no_due"))),
      h("div.two.narrow", null, shelf ? field(t("shelf"), shelf) : null, where ? field(t("on_which"), where) : null)], [
      kill(function () { F.ops([{ coll: "items", key: it.key, "delete": true }]); s.close(); F.toast(t("deleted", { t: it.text }), function () { F.ops([{ coll: "items", key: it.key, set: { list: l.key, text: it.text } }]); }); }),
      save(store)]);
    function store() {
      var now = { text: what.value.trim(), person: who[0] || "", due: due.value, shelf: shelf ? shelf.value : it.shelf || "", list: where ? where.value : l.key }, set = {}, k;
      if (!now.text) return what.focus();
      for (k in now) if (now[k] !== (k === "list" ? l.key : it[k] || "")) set[k] = now[k];
      if (Object.keys(set).length) F.ops([{ coll: "items", key: it.key, set: set }]);
      s.close();
    }
    what.onkeydown = function (e) { if (e.keyCode === 13) store(); };
  };

  F.words({
    due: ["By when", "Innen"], in_a_week: ["In a week", "Om en uke"], no_due: ["No date", "Ingen dato"], shelf: ["Shelf in the shop", "Hylle i butikken"], on_which: ["List", "Liste"],
    take_turns: ["Take turns", "På omgang"], turns_help: ["Choose in the order they take their turn.", "Velg i den rekkefølgen de har tur."], how_often: ["Which weeks", "Hvilke uker"], every_1: ["Every week", "Hver uke"], every_2: ["Every second week", "Annenhver uke"], every_n: ["Every {n} weeks", "Hver {n}. uke"],
    first_week: ["Counted from the week of", "Regnet fra uka med"], part_of_day: ["Part of the day", "Når på dagen"]
  });
  F.editChore = function (c) {
    c = c || null;
    var today = F.view.today, name = text(c && c.title, { id: "chore", maxlength: Limits.of("chores", "title") }), old = c && c.turns || [], turning = old.length > 0, who = turning ? old.filter(F.person) : c && c.person ? [c.person] : [], days = c && c.days ? c.days.slice() : [], stars = c ? c.stars || 0 : 1, part = c && c.part || "", every = c && c.every || 1;
    var starBox = h("b", null, "" + stars), whoBox = h("div"), plan = h("p.plan"), first = text(c && c.from || today, { type: "date" }), firstRow = field(t("first_week"), first);
    var weeks = h("select", { "data-nav": "1" }, [1, 2, 3, 4, 5, 6, 7, 8].map(function (n) { return h("option", { value: n, selected: n === every }, t(n < 3 ? "every_" + n : "every_n", { n: n })); }));
    function step(n) { stars = Math.max(0, Math.min(50, stars + n)); starBox.textContent = stars; }
    function people() {
      whoBox.innerHTML = "";
      if (!turning && who.length > 1) who.length = 1;
      whoBox.appendChild(picker(who, turning, layout));
      if (turning) whoBox.appendChild(h("small.hint", null, t("turns_help")));
      layout();
    }
    function layout() { // what the choices mean, in names and dates
      var n = +weeks.value, counted = turning || n > 1, w, i, lines = [], start = first.value || today, at, p;
      firstRow.style.display = counted ? "" : "none";
      plan.innerHTML = "";
      if (!counted || turning && who.length < 2) return;
      for (i = 0; i < 8 && lines.length < 4; i++) {
        at = F.add(F.weekStart(today), i * 7);
        w = F.between(F.weekStart(start), at) / 7;
        p = w < 0 || w % n ? null : turning ? F.person(who[w / n % who.length]) : who.length ? F.person(who[0]) : { name: t("anyone") };
        if (p || !i) lines.push(h("span", null, i ? h("b", null, t("week") + " " + F.week(F.add(at, 3 - F.weekday(at)))) : h("b", null, t("week") + " " + F.week(F.add(at, 3 - F.weekday(at))) + " (" + t("now").toLowerCase() + ")"), p ? p.name : "–"));
      }
      lines.forEach(function (x) { plan.appendChild(x); });
    }
    weeks.onchange = first.onchange = layout;
    var dayBox = h("div.pick", { role: "group", "aria-label": t("which_days") }, [0, 1, 2, 3, 4, 5, 6].map(function (i) {
      var b = h("button.chip.dayc", { "data-nav": "1", "aria-pressed": days.indexOf(i) >= 0 ? "true" : "false", onclick: function () {
        var at = days.indexOf(i);
        if (at >= 0) days.splice(at, 1); else days.push(i);
        b.setAttribute("aria-pressed", at >= 0 ? "false" : "true");
      } }, F.shortOf(i));
      return b;
    }));
    var partBox = h("div.pick", { role: "group", "aria-label": t("part_of_day") }, ["", "morning", "afternoon", "evening"].map(function (k) {
      return h("button.chip.dayc", { "data-nav": "1", "aria-pressed": k === part ? "true" : "false", onclick: function (ev) {
        part = k;
        Array.prototype.forEach.call(partBox.children, function (b) { b.setAttribute("aria-pressed", b === ev.currentTarget ? "true" : "false"); });
      } }, t(k || "any_time"));
    }));
    people();
    var s = F.sheet(t(c ? "edit_chore" : "new_chore"), [field(t("what"), name), h("div.field", null, h("span", null, t("who_any")), whoBox),
      F.view.people.length > 1 ? sw(t("take_turns"), turning, function (on) { turning = on; people(); }) : null,
      h("div.field", null, h("span", null, t("which_days")), dayBox), h("div.field", null, h("span", null, t("part_of_day")), partBox),
      h("div.two.narrow", null, field(t("how_often"), weeks), firstRow), plan,
      h("div.field", null, h("span", null, t("stars")), h("div.stepper", null, h("button.round", { "data-nav": "1", "aria-label": "−", onclick: function () { step(-1); } }, "−"), starBox, h("button.round", { "data-nav": "1", "aria-label": "+", onclick: function () { step(1); } }, icon("plus"))))],
    [c ? kill(function () { F.ops([{ coll: "chores", key: c.key, "delete": true }]); s.close(); F.toast(t("deleted", { t: c.title }), function () { F.ops([{ coll: "chores", key: c.key, set: { title: c.title } }]); }); }) : null,
      save(function () {
        if (!name.value.trim()) return name.focus();
        var n = +weeks.value, inTurn = turning && who.length > 1, set = { title: name.value.trim(), person: inTurn ? "" : who[0] || "", days: days.length === 7 ? [] : days.sort(), stars: stars };
        if (n !== (c && c.every || 1)) set.every = n;
        if (inTurn || old.length) set.turns = inTurn ? who : [];
        if (part !== (c && c.part || "")) set.part = part;
        if (!c) { set.order = F.epoch(); set.from = today; }
        if ((n > 1 || inTurn) && first.value && first.value !== (c && c.from)) set.from = first.value;
        F.ops([{ coll: "chores", key: c ? c.key : F.id(), set: set }]);
        s.close();
      })], { focus: c ? null : "#chore" });
  };

  F.tick = function (c, d, p) {
    var key = c.key + "@" + d;
    if (c.done[d]) return F.ops([{ coll: "done", key: key, "delete": true }]);
    function by(who) {
      F.finished = F.choresOn(d).every(function (x) { return x.person !== who || x.key === c.key || x.done[d]; }) ? who : ""; // the last one of the day is worth a jump
      F.ops([{ coll: "done", key: key, set: { person: who, stars: c.stars, at: F.epoch() / 1000 } }]);
    }
    if (p) return by(p.key);
    var s = F.sheet(t("who_did"), F.view.people.map(function (q) { return h("button.act.wide", { "data-nav": "1", style: "background:" + q.color + ";color:#fff", onclick: function () { s.close(); by(q.key); } }, q.name); }));
  };

  F.editReward = function (r) {
    var name = text(r && r.title, { id: "reward", maxlength: Limits.of("rewards", "title") }), cost = text(r ? r.cost : 10, { type: "number", min: 1, max: 1000000 }), who = r && r.person ? [r.person] : [];
    var s = F.sheet(t(r ? "edit_reward" : "new_reward"), [field(t("what"), name), field(t("cost"), cost), h("div.field", null, h("span", null, t("who_any")), picker(who, false))],
      [r ? kill(function () { F.ops([{ coll: "rewards", key: r.key, "delete": true }]); s.close(); }) : null, save(function () {
        if (!name.value.trim()) return name.focus();
        var set = { title: name.value.trim(), cost: Math.max(1, Math.min(1000000, Math.round(+cost.value || 1))), person: who[0] || "" };
        if (!r) set.order = F.epoch(); // so that they stay in this order in a backup too
        F.ops([{ coll: "rewards", key: r ? r.key : F.id(), set: set }]);
        s.close();
      })], { focus: r ? null : "#reward" });
  };
  /* The stars go at once, also while the server is away, so that a reward is not taken twice for the same stars; two quick taps are one. */
  var took = { what: "", at: 0 };
  F.spend = function (r, p) {
    var key = F.id(), now = F.person(p.key), what = r.key + "/" + p.key;
    if (!now || (now.stars || 0) < r.cost || took.what === what && F.mono() - took.at < 1500) return;
    took = { what: what, at: F.mono() };
    F.ops([{ coll: "spent", key: key, set: { reward: r.key, title: r.title, cost: r.cost, person: p.key, at: F.epoch() / 1000 } }]);
    F.toast(t("got", { name: p.name, what: r.title }), function () { F.ops([{ coll: "spent", key: key, "delete": true }]); });
  };

  F.editPerson = function (p) {
    var name = text(p && p.name, { id: "person", maxlength: Limits.of("people", "name") }), used = F.view.people.map(function (x) { return x.color; }), color = p ? p.color : F.COLORS.filter(function (c) { return used.indexOf(c) < 0; })[0] || F.COLORS[0], child = !!(p && p.child), born = F.birthday(p && p.birthday);
    var s = F.sheet(p ? t("edit_person") : t("new_person"), [field(t("name"), name), h("div.field", null, h("span", null, t("colour")), F.swatches(color, function (c) { color = c; })), born.el, sw(t("child"), child, function (on) { child = on; })],
      [p ? kill(function () { F.ops([{ coll: "people", key: p.key, "delete": true }]); s.close(); F.toast(t("deleted", { t: p.name }), function () { F.ops([{ coll: "people", key: p.key, set: { name: p.name } }]); }); }) : null,
        save(function () { if (!name.value.trim()) return name.focus(); var set = { name: name.value.trim(), color: color, child: child }; if (born.value() !== (p && p.birthday || "")) set.birthday = born.value(); if (!p) set.order = F.view.people.length; F.ops([{ coll: "people", key: p ? p.key : F.id(), set: set }]); s.close(); })], { focus: p ? null : "#person" });
  };
  F.swatches = function (now, f) {
    var box = h("div.pick.swatches", null, F.COLORS.map(function (c) {
      return h("button.swatch", { "data-nav": "1", "aria-label": c, "aria-pressed": c === now ? "true" : "false", style: "background:" + c, onclick: function (ev) {
        Array.prototype.forEach.call(box.children, function (b) { b.setAttribute("aria-pressed", b === ev.currentTarget ? "true" : "false"); });
        f(c);
      } }, icon("tick"));
    }));
    return box;
  };

  // ---- the school note ----

  F.note = function () {
    var file = h("input", { type: "file", accept: "image/*", id: "notefile", "class": "hide" }), box = h("textarea", { rows: 6, "data-nav": "1", id: "notetext" }), state = h("div.notestate", { role: "status" });
    file.onchange = function () {
      if (!file.files[0]) return;
      state.textContent = t("reading");
      shrink(file.files[0], function (blob) {
        F.request("POST", "/notes?lang=" + F.lang, blob, function (status, r) {
          state.textContent = "";
          if (status !== 200 || !r) { state.textContent = F.said(r, "note_failed"); return; }
          check(r.text, blob, r.lines, r.warning);
        });
      });
      file.value = "";
    };
    var s = F.sheet(t("note"), [h("p", null, t("note_help")), file,
      h("button.act.main", { "data-nav": "1", onclick: function () { file.click(); } }, icon("note"), t("take_photo")), state, field(t("or_type"), box),
      h("button.act", { "data-nav": "1", onclick: function () { if (box.value.trim()) check(box.value, null, null); } }, t("read"))]);
    function check(textRead, blob, boxes, warning) { s.close(); F.checkNote(textRead, blob, boxes, warning); }
  };
  function shrink(file, done) { // a phone's photo is many megabytes; 2200 px is enough to read
    var img = new Image(), url = URL.createObjectURL(file);
    img.onload = function () {
      var k = Math.min(1, 2200 / Math.max(img.naturalWidth, img.naturalHeight)), c = h("canvas");
      URL.revokeObjectURL(url);
      c.width = Math.round(img.naturalWidth * k);
      c.height = Math.round(img.naturalHeight * k);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      c.toBlob(function (b) { done(b || file); }, "image/jpeg", 0.88);
    };
    img.onerror = function () { URL.revokeObjectURL(url); done(file); }; // HEIC in a browser that cannot show it: the server can
    img.src = url;
  }

  /* Every date beside the line it came from. Nothing is saved that nobody has said yes to. */
  F.checkNote = function (raw, photo, boxes, warning) {
    document.getElementById("toast").innerHTML = "";
    var land = F.view.settings.holidays, order = land === "US" ? "mdy" : land ? "dmy" : ""; // 3/12 in English
    var found = window.Notes ? Notes.read(raw, { today: F.view.today, lang: F.lang === "nb" ? "nb" : "", dateOrder: order, lines: boxes || null }) : [], url = photo && URL.createObjectURL(photo);
    var add = h("button.act.main", { "data-nav": "1", disabled: true }), rows, chosen = [];
    function count() {
      var n = rows.filter(function (r) { return r.yes; }).length;
      add.textContent = t("add_checked", { n: n });
      add.disabled = !n;
    }
    rows = found.map(function (f) {
      var r = { yes: false }, doubt = f.sure < 0.75;
      r.title = text(f.title, { maxlength: Limits.of("events", "title"), "aria-label": t("what") });
      r.day = text(F.day(f.start), { type: "date", "aria-label": t("day") });
      r.last = f.all_day ? F.between(f.start, f.end) : 0;
      r.from = text(f.all_day ? "" : F.time(f.start), { type: "time", "aria-label": t("from") });
      r.to = text(f.all_day ? "" : F.time(f.end), { type: "time", "aria-label": t("to") });
      r.ok = h("button.confirm", { "data-nav": "1", "aria-pressed": "false", onclick: function () { set(!r.yes); } }, icon("tick"), t("correct"));
      function set(on) { r.yes = on; r.ok.setAttribute("aria-pressed", on ? "true" : "false"); r.el.className = "found" + (doubt ? " doubt" : "") + (on ? " yes" : ""); count(); }
      [r.day, r.from, r.to].forEach(function (i) { i.onchange = function () { label(); if (r.yes) set(false); }; }); // changed: say yes again
      var says = h("strong");
      function label() { says.textContent = r.day.value ? F.long(r.day.value) + " " + r.day.value.slice(0, 4) + (r.last > 1 ? " – " + F.date(F.add(r.day.value, r.last - 1)) : "") : ""; }
      label();
      r.el = h("div.found" + (doubt ? ".doubt" : ""), null, h("q", null, f.line), says,
        doubt ? h("p.why", null, t("check_this") + (f.why && f.why.length ? ": " + f.why.join(" ") : "")) : null,
        r.title, h("div.three", null, r.day, r.from, r.to), f.location ? h("p", null, f.location) : null, r.ok);
      r.place = f.location || "";
      r.notes = f.notes || "";
      return r;
    });
    add.onclick = function () {
      var ops = rows.filter(function (r) { return r.yes && r.day.value; }).map(function (r) {
        var all = !r.from.value, set = { title: r.title.value.trim() || t("note"), people: chosen.slice(), notes: r.notes, location: r.place, rrule: "", all_day: all };
        if (all) { set.start = r.day.value; set.end = F.add(r.day.value, r.last || 1); set.tz = ""; }
        else { set.start = r.day.value + "T" + r.from.value; set.end = r.to.value ? (r.to.value < r.from.value ? F.add(r.day.value, 1) : r.day.value) + "T" + r.to.value : F.plus(set.start, 60); set.tz = F.view.settings.tz; }
        return { coll: "events", key: F.id(), set: set };
      });
      if (!ops.length) return;
      F.ops(ops);
      s.close();
      F.showDay(F.day(ops[0].set.start));
      F.toast(t("added", { n: ops.length }), function () { F.ops(ops.map(function (o) { return { coll: "events", key: o.key, "delete": true }; })); });
    };
    count();
    var s = F.sheet(t("note"), [warning ? h("p.wrong", { role: "alert" }, warning) : null, h("p", null, found.length === 1 ? t("found_one") : found.length ? t("found", { n: found.length }) : t("found_none")),
      found.length ? h("div.field", null, h("span", null, t("who")), picker(chosen, true)) : null,
      h("div.noteboard" + (url ? "" : ".notext"), null, url ? h("img", { src: url, alt: t("from_note") }) : null, h("div", null, rows.map(function (r) { return r.el; }), found.length ? null : h("pre", null, raw)))],
    found.length ? [add] : null, { wide: true, keep: true, onclose: function () { if (url) URL.revokeObjectURL(url); } });
  };

  // ---- drag an event to another day ----

  var drag = null;
  function at(ev) { var p = ev.touches && ev.touches[0] || ev.changedTouches && ev.changedTouches[0] || ev; return { x: p.clientX, y: p.clientY }; }
  function find(el, attr) { while (el && el.getAttribute) { if (el.getAttribute(attr) !== null) return el; el = el.parentNode; } return null; }
  function begin(ev) {
    var el = find(ev.target, "data-ev"), p = at(ev);
    if (!el || F.busy || F.S.screen !== "wall" || ev.button) return;
    var e = F.view.events.filter(function (x) { return x.id === el.getAttribute("data-ev"); })[0];
    drag = { el: el, e: e, day: el.getAttribute("data-day"), x: p.x, y: p.y, on: false, timer: setTimeout(function () { if (drag) lift(); }, 350) };
  }
  function lift() {
    var r = drag.el.getBoundingClientRect();
    drag.on = true;
    F.busy = true;
    drag.ghost = drag.el.cloneNode(true);
    drag.ghost.className += " ghost";
    drag.ghost.style.width = r.width + "px";
    drag.dx = r.left - drag.x;
    drag.dy = r.top - drag.y;
    document.body.appendChild(drag.ghost);
    drag.el.style.opacity = 0.25;
    put(drag);
  }
  function put(p) { drag.ghost.style.left = p.x + drag.dx + "px"; drag.ghost.style.top = p.y + drag.dy + "px"; }
  function move(ev) {
    if (!drag) return;
    var p = at(ev), far = Math.abs(p.x - drag.x) + Math.abs(p.y - drag.y);
    if (!drag.on) { if (far > 10) { clearTimeout(drag.timer); if (ev.type === "mousemove") lift(); else drag = null; } return; }
    ev.preventDefault();
    put(p);
    drag.ghost.style.display = "none";
    var over = find(document.elementFromPoint(p.x, p.y), "data-drop");
    drag.ghost.style.display = "";
    if (drag.over && drag.over !== over) drag.over.classList.remove("over");
    if (over) over.classList.add("over");
    drag.over = over;
  }
  function end(ev) {
    if (!drag) return;
    clearTimeout(drag.timer);
    var g = drag;
    drag = null;
    if (!g.on) return;
    if (ev.cancelable) ev.preventDefault();
    document.addEventListener("click", eat, true);
    setTimeout(function () { document.removeEventListener("click", eat, true); }, 50);
    g.ghost.parentNode.removeChild(g.ghost);
    g.el.style.opacity = "";
    F.busy = false;
    var to = g.over && g.over.getAttribute("data-drop"), n = to ? F.between(g.day, to) : 0;
    if (g.over) g.over.classList.remove("over");
    if (n && ev.type !== "touchcancel") {
      var len = g.e.all_day ? 10 : 16;
      F.change(g.e, { start: (F.add(F.day(g.e.start), n) + g.e.start.slice(10)).slice(0, len), end: (F.add(F.day(g.e.end), n) + g.e.end.slice(10)).slice(0, len) }, function () {
        F.toast(t(g.e.invited ? "moved_invited" : "moved", { t: g.e.title, d: F.mid(to), x: F.service(g.e.invited) }));
      });
    } else F.draw();
  }
  function eat(e) { e.stopPropagation(); e.preventDefault(); }
  document.addEventListener("touchstart", begin, { passive: true });
  document.addEventListener("touchmove", move, { passive: false });
  document.addEventListener("touchend", end);
  document.addEventListener("touchcancel", end);
  document.addEventListener("mousedown", function (e) { if (!("ontouchstart" in window) || e.detail) begin(e); });
  document.addEventListener("mousemove", move);
  document.addEventListener("mouseup", end);

  // a swipe over the week turns the page
  var sx = 0, sy = 0, st = 0;
  document.addEventListener("touchstart", function (e) { sx = e.touches[0].clientX; sy = e.touches[0].clientY; st = find(e.target, "id") && !F.busy ? F.mono() : 0; }, { passive: true });
  document.addEventListener("touchend", function (e) {
    var dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy, w = document.getElementById("week");
    if (st && !drag && !F.busy && w && w.contains(e.target) && F.mono() - st < 600 && Math.abs(dx) > 70 && Math.abs(dy) < 50) F.step(dx < 0 ? 1 : -1);
  });
})(Family);
