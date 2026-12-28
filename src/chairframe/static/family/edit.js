/* Everything that changes something: the sheets, ticking off, dragging, the school note. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, stack = [];

  F.sheet = function (title, body, foot, opts) {
    var before = document.activeElement, el, me = { close: close };
    el = h("div.shade", { onclick: function (e) { if (e.target === el && !(opts && opts.keep)) close(); } },
      h("div.sheet" + (opts && opts.wide ? ".wide" : ""), { role: "dialog", "aria-modal": "true", "aria-label": title },
        h("div.sheethead", null, h("h2", null, title), h("button.round", { "data-nav": "1", "aria-label": t("close"), onclick: close }, icon("x"))),
        h("div.sheetbody", null, body), foot ? h("div.sheetfoot", null, foot) : null));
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
      if (!F.busy) F.draw();
      if (before && document.contains(before)) before.focus();
    }
    return me;
  };
  F.closeTop = function () { if (!stack.length) return false; stack[stack.length - 1].close(); return true; };

  var toastTimer;
  F.toast = function (text, undo) {
    var box = document.getElementById("toast");
    clearTimeout(toastTimer);
    box.innerHTML = "";
    box.appendChild(h("div", { role: "status" }, h("span", null, text), undo ? h("button", { "data-nav": "1", onclick: function () { box.innerHTML = ""; undo(); } }, t("undo")) : null));
    toastTimer = setTimeout(function () { box.innerHTML = ""; }, undo ? 8000 : 4000);
  };
  F.onfail = function (e) { F.toast(t("refused", { e: e })); };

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

  /* old: an occurrence from the view, or null for a new event on day d. seed: fields to begin with. */
  F.editEvent = function (old, d, seed) {
    var hour = F.time(F.view.now).slice(0, 2), e = old || seed || {}, day = old ? F.day(old.start) : (seed && seed.start ? F.day(seed.start) : d), chosen = (e.people || []).slice();
    var allDay = !!e.all_day, begin = !allDay && e.start ? F.time(e.start) : (d === F.view.today && +hour < 22 ? ("0" + (+hour + 1)).slice(-2) + ":00" : "17:00");
    var lastDay = e.end ? (allDay ? F.add(e.end, -1) : F.day(e.end)) : day, finish = !allDay && e.end ? F.time(e.end) : F.time(F.plus(day + "T" + begin, 60));
    var title = text(e.title, { id: "ev-title", maxlength: 200 }), day1 = text(day, { type: "date" }), day2 = text(lastDay, { type: "date" }), from = text(begin, { type: "time" }), to = text(finish, { type: "time" }), place = text(e.location, { maxlength: 300 }), notes = h("textarea", { rows: 3, "data-nav": "1", value: e.notes || "" });
    var kind0 = old && old.repeats ? kindOf(old.rrule, day) : "", options = ["", "daily", "weekdays", "weekly", "biweekly", "monthly", "yearly"].concat(kind0 === "own" ? ["own"] : []);
    var rep = h("select", { "data-nav": "1" }, options.map(function (k) { return h("option", { value: k, selected: k === kind0 }, t(k === "" ? "never" : k === "own" ? "own_rule" : k)); }));
    var stop = text(old ? until(old.rrule) : "", { type: "date" }), wrong = h("p.wrong", { role: "alert" });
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
      var s = { title: title.value.trim(), all_day: allDay, location: place.value.trim(), notes: notes.value.trim(), people: chosen };
      if (!s.title) return bad("title_needed");
      if (!day1.value) return bad("day");
      if (allDay) { s.start = day1.value; s.end = F.add(day2.value || day1.value, 1); }
      else {
        s.start = day1.value + "T" + (from.value || "00:00");
        s.end = (day2.value && day2.value > day1.value ? day2.value : day1.value) + "T" + (to.value || from.value || "00:00");
        if (s.end < s.start && day2.value === day1.value) s.end = F.add(day1.value, 1) + s.end.slice(10); // past midnight
      }
      if (s.end < s.start || (allDay && s.end <= s.start)) return bad("end_first");
      s.rrule = rep.value === "own" ? (old.rrule || "").replace(/;?UNTIL=[^;]*/, "") : F.rule(rep.value, day1.value);
      if (s.rrule && stop.value) {
        if (stop.value < day1.value) return bad("end_first");
        s.rrule = s.rrule.replace(/;?COUNT=\d+/, "") + ";UNTIL=" + stop.value.replace(/-/g, "") + (allDay ? "" : "T235959");
      }
      return s;
    }
    function bad(k) { wrong.textContent = t(k); if (k === "title_needed") title.focus(); return null; }
    function store() {
      var s = fields(), diff, k;
      if (!s) return;
      if (!old) {
        s.tz = allDay ? "" : F.view.settings.tz;
        F.ops([{ coll: "events", key: F.id(), set: s }]);
        sheet.close();
        F.showDay(day1.value);
        return;
      }
      diff = {};
      for (k in s) if (JSON.stringify(s[k]) !== JSON.stringify(k === "rrule" ? old.rrule || "" : old[k])) diff[k] = s[k];
      if (diff.rrule !== undefined && kindOf(old.rrule, F.day(old.start)) === rep.value && until(old.rrule) === stop.value && day1.value === F.day(old.start)) delete diff.rrule;
      if (diff.all_day !== undefined) { diff.start = s.start; diff.end = s.end; diff.tz = allDay ? "" : F.view.settings.tz; }
      if (!Object.keys(diff).length) return sheet.close();
      F.change(old, diff, function () { sheet.close(); });
    }
    var sheet = F.sheet(old ? t("edit_event") : t("new_event"), [
      field(t("what"), title), h("div.field", null, h("span", null, t("who")), picker(chosen, true)),
      sw(t("all_day"), allDay, function (on) { allDay = on; layout(); }),
      field(t("day"), day1), times, day2Row, h("div.two", null, field(t("repeat"), rep), stopRow), field(t("place"), place), field(t("notes"), notes), wrong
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
        if (delta && s.rrule === undefined) s.rrule = moveRule(e.rrule, delta);
        F.ops([{ coll: "events", key: e.event, split: e.date, to: F.id(), set: s }]);
      } else F.ops([{ coll: "events", key: e.event, occurrence: e.date, set: s }]); // the server moves the first date as far as this one moved
      if (done) done();
    }
  };
  function moveRule(rule, delta) { // weekly on other days of the week
    return (rule || "").replace(/BYDAY=([A-Z,]+)/, function (_, l) {
      return "BYDAY=" + l.split(",").map(function (x) { return DAYS[(DAYS.indexOf(x) + delta % 7 + 7) % 7]; }).join(",");
    });
  }
  F.moveRule = moveRule;

  F.removeEvent = function (e, done) {
    function gone() { if (done) done(); F.toast(t("deleted", { t: e.title }), F.undoDelete ? undo : null); }
    var undo;
    if (!e.repeats) {
      F.ops([{ coll: "events", key: e.event, "delete": true }]);
      undo = function () { F.ops([{ coll: "events", key: e.event, set: { title: e.title } }]); };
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
        undo = function () { F.ops([{ coll: "events", key: e.event, set: { title: e.title } }]); };
      }
      F.undoDelete = !!undo;
      gone();
    });
  };

  F.showDay = function (d) { if (d < F.window.from || d >= F.window.to) { var w = F.weekStart(d); F.load(w, F.add(w, 7)); } };
  F.dayList = function (d) {
    var s = F.sheet(F.long(d), F.eventsOn(d).map(function (e) {
      return h("button.row", { "data-nav": "1", onclick: function () { s.close(); F.editEvent(e); } }, h("i.mark", { style: F.paint(e.people) }), h("span.time", null, F.when(e, d)), h("span", null, e.title));
    }), h("button.act.main", { "data-nav": "1", onclick: function () { s.close(); F.editEvent(null, d); } }, icon("plus"), t("new_event")));
  };

  // ---- dinners, lists, chores ----

  F.editMeal = function (d) {
    var m = F.view.meals[d] || {}, title = text(m.title, { id: "meal", maxlength: 200 }), notes = text(m.notes), shop = h("textarea", { rows: 4, "data-nav": "1", value: (m.shopping || []).join("\n") });
    function lines() { return shop.value.split("\n").map(function (x) { return x.trim(); }).filter(Boolean); }
    function store() {
      var empty = !title.value.trim() && !lines().length && !notes.value.trim();
      F.ops([empty ? { coll: "meals", key: d, "delete": true } : { coll: "meals", key: d, set: { title: title.value.trim(), notes: notes.value.trim(), shopping: lines() } }]);
      s.close();
    }
    var s = F.sheet(t("dinner") + ", " + F.long(d), [field(t("what"), title), field(t("shopping_for"), shop),
      F.view.lists.length ? h("button.act", { "data-nav": "1", onclick: function () {
        var l = F.view.lists[0], have = {}, add;
        l.items.forEach(function (i) { if (!i.done) have[i.text.toLowerCase()] = 1; });
        add = lines().filter(function (x) { return !have[x.toLowerCase()]; });
        F.ops(add.map(function (x, i) { return { coll: "items", key: F.id(), set: { list: l.key, text: x, done: false, order: Date.now() + i } }; }));
        F.toast(t("on_list", { n: add.length, list: l.title }));
      } }, icon("lists"), t("to_list")) : null, field(t("notes"), notes)], [save(store)], { focus: "#meal" });
    title.onkeydown = function (e) { if (e.keyCode === 13) store(); };
  };

  F.editList = function (l) {
    var name = text(l && l.title, { id: "list", maxlength: 100 }), s = F.sheet(l ? l.title : t("new_list"), [field(t("list_name"), name)], [
      l ? kill(function () {
        F.ops([{ coll: "lists", key: l.key, "delete": true }].concat(l.items.map(function (i) { return { coll: "items", key: i.key, "delete": true }; })));
        s.close();
        F.toast(t("deleted", { t: l.title }), function () { F.ops([{ coll: "lists", key: l.key, set: { title: l.title } }].concat(l.items.map(function (i) { return { coll: "items", key: i.key, set: { text: i.text } }; }))); });
      }) : null,
      save(function () { if (name.value.trim()) { F.ops([{ coll: "lists", key: l ? l.key : F.id(), set: l ? { title: name.value.trim() } : { title: name.value.trim(), order: Date.now() } }]); s.close(); } })], { focus: "#list" });
  };

  F.editChore = function (c) {
    c = c || null;
    var name = text(c && c.title, { id: "chore", maxlength: 200 }), who = c && c.person ? [c.person] : [], days = c ? c.days.slice() : [], stars = c ? c.stars : 1;
    var starBox = h("b", null, "" + stars);
    function step(n) { stars = Math.max(0, Math.min(50, stars + n)); starBox.textContent = stars; }
    var dayBox = h("div.pick", { role: "group", "aria-label": t("which_days") }, [0, 1, 2, 3, 4, 5, 6].map(function (i) {
      var b = h("button.chip.dayc", { "data-nav": "1", "aria-pressed": days.indexOf(i) >= 0 ? "true" : "false", onclick: function () {
        var at = days.indexOf(i);
        if (at >= 0) days.splice(at, 1); else days.push(i);
        b.setAttribute("aria-pressed", at >= 0 ? "false" : "true");
      } }, F.shortOf(i));
      return b;
    }));
    var s = F.sheet(t(c ? "edit_chore" : "new_chore"), [field(t("what"), name), h("div.field", null, h("span", null, t("who") + " (" + t("anyone").toLowerCase() + ")"), picker(who, false)),
      h("div.field", null, h("span", null, t("which_days")), dayBox),
      h("div.field", null, h("span", null, t("stars")), h("div.stepper", null, h("button.round", { "data-nav": "1", "aria-label": "−", onclick: function () { step(-1); } }, "−"), starBox, h("button.round", { "data-nav": "1", "aria-label": "+", onclick: function () { step(1); } }, icon("plus"))))],
    [c ? kill(function () { F.ops([{ coll: "chores", key: c.key, "delete": true }]); s.close(); F.toast(t("deleted", { t: c.title }), function () { F.ops([{ coll: "chores", key: c.key, set: { title: c.title } }]); }); }) : null,
      save(function () {
        if (!name.value.trim()) return name.focus();
        var set = { title: name.value.trim(), person: who[0] || "", days: days.length === 7 ? [] : days.sort(), stars: stars };
        if (!c) { set.order = Date.now(); set.from = F.view.today; }
        F.ops([{ coll: "chores", key: c ? c.key : F.id(), set: set }]);
        s.close();
      })], { focus: c ? null : "#chore" });
  };

  F.tick = function (c, d, p) {
    var key = c.key + "@" + d;
    if (c.done[d]) return F.ops([{ coll: "done", key: key, "delete": true }]);
    function by(who) { F.ops([{ coll: "done", key: key, set: { person: who, stars: c.stars, at: Date.now() / 1000 } }]); }
    if (p) return by(p.key);
    var s = F.sheet(t("who_did"), F.view.people.map(function (q) { return h("button.act.wide", { "data-nav": "1", style: "background:" + q.color + ";color:#fff", onclick: function () { s.close(); by(q.key); } }, q.name); }));
  };

  F.editReward = function (r) {
    var name = text(r && r.title, { id: "reward", maxlength: 100 }), cost = text(r ? r.cost : 10, { type: "number", min: 1, max: 1000 }), who = r && r.person ? [r.person] : [];
    var s = F.sheet(t(r ? "edit_reward" : "new_reward"), [field(t("what"), name), field(t("cost"), cost), h("div.field", null, h("span", null, t("who") + " (" + t("anyone").toLowerCase() + ")"), picker(who, false))],
      [r ? kill(function () { F.ops([{ coll: "rewards", key: r.key, "delete": true }]); s.close(); }) : null, save(function () {
        if (!name.value.trim()) return name.focus();
        F.ops([{ coll: "rewards", key: r ? r.key : F.id(), set: { title: name.value.trim(), cost: Math.max(1, Math.round(+cost.value || 1)), person: who[0] || "" } }]);
        s.close();
      })], { focus: r ? null : "#reward" });
  };
  F.spend = function (r, p) {
    var key = F.id();
    F.ops([{ coll: "spent", key: key, set: { reward: r.key, title: r.title, cost: r.cost, person: p.key, at: Date.now() / 1000 } }]);
    F.toast(t("got", { name: p.name, what: r.title }), function () { F.ops([{ coll: "spent", key: key, "delete": true }]); });
  };

  F.editPerson = function (p) {
    var name = text(p && p.name, { id: "person", maxlength: 60 }), used = F.view.people.map(function (x) { return x.color; }), color = p ? p.color : F.COLORS.filter(function (c) { return used.indexOf(c) < 0; })[0] || F.COLORS[0], child = !!(p && p.child);
    var s = F.sheet(p ? t("edit_person") : t("new_person"), [field(t("name"), name), h("div.field", null, h("span", null, t("colour")), F.swatches(color, function (c) { color = c; })), sw(t("child"), child, function (on) { child = on; })],
      [p ? kill(function () { F.ops([{ coll: "people", key: p.key, "delete": true }]); s.close(); F.toast(t("deleted", { t: p.name }), function () { F.ops([{ coll: "people", key: p.key, set: { name: p.name } }]); }); }) : null,
        save(function () { if (!name.value.trim()) return name.focus(); var set = { name: name.value.trim(), color: color, child: child }; if (!p) set.order = F.view.people.length; F.ops([{ coll: "people", key: p ? p.key : F.id(), set: set }]); s.close(); })], { focus: p ? null : "#person" });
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
          if (status !== 200 || !r) { state.textContent = t("note_failed") + (r && r.detail ? " " + r.detail : ""); return; }
          check(r.text, blob, r.lines);
        });
      });
      file.value = "";
    };
    var s = F.sheet(t("note"), [h("p", null, t("note_help")), file,
      h("button.act.main", { "data-nav": "1", onclick: function () { file.click(); } }, icon("note"), t("take_photo")), state, field(t("or_type"), box),
      h("button.act", { "data-nav": "1", onclick: function () { if (box.value.trim()) check(box.value, null, null); } }, t("read"))]);
    function check(textRead, blob, boxes) { s.close(); F.checkNote(textRead, blob, boxes); }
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
  F.checkNote = function (raw, photo, boxes) {
    document.getElementById("toast").innerHTML = "";
    var found = window.Notes ? Notes.read(raw, { today: F.view.today, lang: F.lang === "nb" ? "nb" : "", lines: boxes || null }) : [], url = photo && URL.createObjectURL(photo);
    var add = h("button.act.main", { "data-nav": "1", disabled: true }), rows, chosen = [];
    function count() {
      var n = rows.filter(function (r) { return r.yes; }).length;
      add.textContent = t("add_checked", { n: n });
      add.disabled = !n;
    }
    rows = found.map(function (f) {
      var r = { yes: false }, doubt = f.sure < 0.75;
      r.title = text(f.title, { maxlength: 200, "aria-label": t("what") });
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
        doubt ? h("p.why", null, t("check_this") + (f.why && f.why.length ? ": " + f.why.join(". ") : "")) : null,
        r.title, h("div.three", null, r.day, r.from, r.to), r.ok);
      r.notes = f.notes || "";
      return r;
    });
    add.onclick = function () {
      var ops = rows.filter(function (r) { return r.yes && r.day.value; }).map(function (r) {
        var all = !r.from.value, set = { title: r.title.value.trim() || t("note"), people: chosen.slice(), notes: r.notes, location: "", rrule: "", all_day: all };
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
    var s = F.sheet(t("note"), [h("p", null, found.length ? t("found", { n: found.length }) : t("found_none")),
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
        F.toast(t("moved", { t: g.e.title, d: F.long(to) }));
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
  document.addEventListener("touchstart", function (e) { sx = e.touches[0].clientX; sy = e.touches[0].clientY; st = find(e.target, "id") && !F.busy ? Date.now() : 0; }, { passive: true });
  document.addEventListener("touchend", function (e) {
    var dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy, w = document.getElementById("week");
    if (st && !drag && !F.busy && w && w.contains(e.target) && Date.now() - st < 600 && Math.abs(dx) > 70 && Math.abs(dy) < 50) F.go(dx < 0 ? 7 : -7);
  });
})(Family);
