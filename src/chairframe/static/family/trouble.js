/* What the page says when something is not as it should be: the server away, no room on this device, an edit the server would not take.
   Nothing somebody has written is ever only a short message that goes away. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t;
  F.words({
    no_calendar: ["The home server answers, but not with the calendar ({s}). This is from {t}. Edits are kept here until it is right again.", "Hjemmeserveren svarer, men ikke med kalenderen ({s}). Dette er fra {t}. Endringer blir liggende her til den er i orden igjen."],
    not_taken: ["The home server cannot save just now ({s}). What you wrote is kept here and sent again.", "Hjemmeserveren kan ikke lagre akkurat nå ({s}). Det du skrev, blir liggende her og sendes på nytt."],
    unkept: ["This device has no room to keep what you wrote. Do not close this page until it is sent. Not sent: {n}", "Denne enheten har ikke plass til å ta vare på det du skrev. Ikke lukk siden før det er sendt. Ikke sendt: {n}"],
    kept_here: ["This is from {t}. Edits are kept here until it is right again.", "Dette er fra {t}. Endringer blir liggende her til den er i orden igjen."], away_title: ["The calendar is not here", "Kalenderen er ikke her"], photos_go: ["The photos go on as before.", "Bildene går som før."],
    go_back: ["Choose what to do", "Velg hva du vil gjøre"], ask_other: ["On a phone or a screen that has the calendar you can go back to a copy.", "På en mobil eller skjerm som har kalenderen, kan du gå tilbake til en kopi."], which_copy: ["Go back to the calendar as it was on one of these days. What was changed later is not in it.", "Gå tilbake til kalenderen slik den var en av disse dagene. Det som er endret senere, er ikke med."],
    copy_ask: ["Go back to {d}?", "Gå tilbake til {d}?"], copy_yes: ["Yes, go back", "Ja, gå tilbake"], copy_gone: ["What was changed later goes away, on every screen and phone.", "Det som er endret senere, blir borte på alle skjermer og mobiler."], new_calendar: ["Begin with an empty calendar", "Begynn med en tom kalender"], new_help: ["The copies are kept on the home server.", "Kopiene blir liggende på hjemmeserveren."], new_yes: ["Yes, begin again", "Ja, begynn på nytt"], went_back: ["The calendar is back.", "Kalenderen er tilbake."],
    n_refused: ["Not saved: {n}", "Ikke lagret: {n}"], look_refused: ["See what was written", "Se det som ble skrevet"], not_saved: ["Not saved", "Ikke lagret"], refused_help: ["The home server did not take this. Nothing you wrote is lost: put right what is marked, and save again.", "Hjemmeserveren tok ikke imot dette. Ingenting av det du skrev er borte: rett det som er merket, og lagre på nytt."],
    throw_away: ["Throw away", "Kast"], thrown: ["Thrown away", "Kastet"], see_board: ["Not saved. See the top of the page.", "Ikke lagret. Se øverst på siden."],
e_too_long: ["is too long, at most {max} characters", "er for lang, høyst {max} tegn"], e_line: ["line {l} is too long, at most {max} characters", "linje {l} er for lang, høyst {max} tegn"], e_list: ["has too many lines, at most {max}", "har for mange linjer, høyst {max}"], e_empty: ["is empty", "er tom"], e_missing: ["is missing", "mangler"],
    e_text: ["is not text", "er ikke tekst"], e_flag: ["is not yes or no", "er ikke ja eller nei"], e_number: ["is not a number", "er ikke et tall"], e_date: ["is not a date", "er ikke en dato"], e_time: ["is not a time", "er ikke et klokkeslett"],
    e_key: ["points to nothing", "peker ikke på noe"], e_link: ["is not a link (http or https)", "er ikke en lenke (http eller https)"], e_color: ["is not a colour", "er ikke en farge"], e_place: ["is not a place", "er ikke et sted"], e_object: ["cannot be read", "kan ikke leses"],
    e_whole_number: ["is not a whole number from {min} to {max}", "er ikke et helt tall fra {min} til {max}"], e_range: ["is not from {min} to {max}", "er ikke fra {min} til {max}"], e_one_of: ["is not one of the choices", "er ikke et av valgene"], e_zone: ["is not a time zone we know", "er ikke en tidssone vi kjenner"], e_rule: ["cannot be repeated in this way", "kan ikke gjentas på denne måten"],
    e_end_first: ["is before the start", "er før starten"], e_end_kind: ["must be a day or a time, like the start", "må være en dag eller et klokkeslett, som starten"], e_end_far: ["is more than {max} days after the start", "er mer enn {max} dager etter starten"], e_series_only: ["cannot be changed for one date only", "kan ikke endres for bare én dato"], e_unkept: ["holds a sign that cannot be kept", "har et tegn som ikke kan lagres"],
    e_too_big: ["It is too much to keep in one piece", "Det er for mye til å lagres i ett"], e_gone: ["What this belongs to is not there any more", "Det dette hører til, finnes ikke lenger"], e_no_date: ["The event is not on this date any more", "Avtalen er ikke på denne datoen lenger"], e_day_fixed: ["For all dates only the time can be changed here. Move this one date instead", "For alle datoer kan bare klokkeslettet endres her. Flytt heller bare denne ene datoen"], e_no_repeat: ["The event does not repeat any more", "Avtalen gjentas ikke lenger"], e_no_later: ["The event has no later dates any more", "Avtalen har ingen senere datoer lenger"],
    e_there_already: ["This is there already", "Dette finnes allerede"], e_stars: ["Not enough stars: {have} of {cost}", "Ikke nok stjerner: {have} av {cost}"], e_odd: ["This page and the home server do not understand each other. Reload the page", "Siden og hjemmeserveren forstår ikke hverandre. Last siden på nytt"],
    remade: ["Save it as a new event, or throw it away.", "Lagre det som en ny avtale, eller kast det."], remade_other: ["Save it again as it stands here, or throw it away.", "Lagre det på nytt slik det står her, eller kast det."], not_sure: ["waits for the home server", "venter på hjemmeserveren"], unsure: ["What has a dashed line may turn out otherwise.", "Det med stiplet kant kan bli annerledes."],
    start_at: ["Start", "Start"], end_at: ["End", "Slutt"], servings_: ["Servings", "Porsjoner"]
  });
  var LABEL = { shopping: "shopping_for", notes: "notes", location: "place", start: "start_at", end: "end_at", name: "name", ingredients: "ingredients", steps: "steps", link: "r_link", url: "link", servings: "servings", text: "what", title: "what", cost: "cost", stars: "stars", people: "who", person: "who", due: "due", until: "until", birthday: "birthday", days: "which_days", rrule: "repeat", remind: "remind", color: "colour" };
  function label(field) { return t(LABEL[field] || field).replace(/\s*\(.*\)$/, ""); }

  /* { field, why, n, line, args } from limits.js, in words. */
  var ALONE = ["too_big", "gone", "no_date", "day_fixed", "no_repeat", "no_later", "there_already", "stars"], ODD = ["name", "kind", "revision", "both", "nothing", "events_only"];
  F.says = function (x) {
    var v = { max: x.n, l: x.line }, k;
    for (k in x.args) v[k] = x.args[k];
    if (ODD.indexOf(x.why) >= 0) return t("e_odd");
    if (ALONE.indexOf(x.why) >= 0) return t("e_" + x.why, v);
    k = x.why === "too_long" && x.line ? "e_line" : "e_" + x.why;
    if (!x.why || t(k) === k) return x.text; // a server with other rules than this page
    return (x.field ? label(x.field) + ": " : "") + t(k, v);
  };
  /* Sends the edits of a sheet, unless one holds more than the server takes: then the sheet stays, says which field, and it is false. */
  F.send = function (ops, sheet) {
    var i, x;
    for (i = 0; i < ops.length; i++) if (ops[i].set && (x = Limits.check(ops[i].coll, ops[i].set))) { sheet.say(F.says(x)); return false; }
    F.ops(ops);
    return true;
  };

  function dated(d) { return F.day(d) === F.view.today ? "" : F.mid(F.day(d)) + " "; }
  // ---- the calendar's file is damaged or gone (docs/family.md, When it cannot be opened) ----

  function choices(r) { return r.code !== "unavailable" && r.known && (r.copies || []).length > 0; }
  function recover(title, help, yes, body, then) {
    var state = h("p.wrong", { role: "alert" }), go = h("button.act.danger", { "data-nav": "1", onclick: function () {
      go.disabled = true;
      state.textContent = t("restoring");
      F.request("POST", "/recover", body, function (status, a) {
        go.disabled = false;
        if (status !== 200) { state.textContent = F.said(a, "no_server"); return; }
        while (F.closeTop()) { /* the choice under it too */ }
        then();
      }, 60000);
    } }, t(yes)), s = F.sheet(title, [h("p.plainp", null, t(help)), state], [h("button.act.atleft", { "data-nav": "1", onclick: function () { s.close(); } }, t("cancel")), go], { keep: true, focus: ".sheetfoot .atleft" });
  }
  F.goBack = function () {
    var r = F.trouble;
    if (!r) return;
    F.sheet(t("away_title"), [h("p", null, F.said(r)), h("p", null, t("which_copy")), r.copies.map(function (c) {
      var year = " " + c.day.slice(0, 4), day = F.long(c.day) + year;
      return h("button.act.wide", { "data-nav": "1", onclick: function () { recover(t("copy_ask", { d: F.mid(c.day) + year }), "copy_gone", "copy_yes", { copy: c.name }, function () { F.toast(t("went_back")); F.load(); }); } }, day);
    }), h("button.act.wide.kill", { "data-nav": "1", onclick: function () { recover(t("new_calendar") + "?", "new_help", "new_yes", { "new": true }, function () { location.reload(); }); } }, t("new_calendar"))]);
  };
  function chooser() { return h("button.act", { "data-nav": "1", "data-k": "goback", onclick: F.goBack }, t("go_back")); }
  /* Instead of the pages, when this screen has nothing from before to show. */
  F.nothingYet = function () {
    var r = F.trouble, s = F.saved("family.lang");
    if (!r) return null;
    if (s) F.lang = s;
    return h("div.first", null, h("h1", null, t("away_title")), h("p", null, F.said(r)), h("p", null, t("photos_go")), r.code === "unavailable" ? null : choices(r) ? chooser() : h("p", null, t("ask_other")));
  };
  F.banner = function () {
    var out = [], at = F.view.now, n = F.waiting;
    if (F.offline && F.trouble) out.push(h("p", null, F.said(F.trouble) + " " + t("kept_here", { t: dated(at) + F.time(at) }) + (n ? " " + t("waiting", { n: n }) : "") + (F.trouble.code === "unavailable" || choices(F.trouble) ? "" : " " + t("ask_other"))), choices(F.trouble) ? h("p", null, h("button", { "data-nav": "1", "data-k": "goback", onclick: F.goBack }, t("go_back"))) : null);
    else if (F.offline) out.push(h("p", null, t(F.status ? "no_calendar" : "offline", { s: F.status, t: dated(at) + F.time(at) }) + (F.view.events.some(function (e) { return e.unsure; }) ? " " + t("unsure") : "") + (n ? " " + t("waiting", { n: n }) : "")));
    else if (F.unsent && n) out.push(h("p", null, t("not_taken", { s: F.unsent }) + " " + t("waiting", { n: n })));
    if (F.loose && (F.offline || F.unsent || F.late)) out.push(h("p.unkept", null, t("unkept", { n: F.loose })));
    if (F.refused && F.refused.length) out.push(h("p", null, t("n_refused", { n: F.refused.length }) + " ", F.S.screen === "tv" ? null : h("button", { "data-nav": "1", "data-k": "refused", onclick: F.showRefused }, t("look_refused"))));
    return out.length ? h("div.banner", { role: "status" }, out) : null;
  };

  function writable(op) { // something a person wrote, and can write again
    var k;
    if (["done", "spent", "settings"].indexOf(op.coll) >= 0 || op["delete"]) return false;
    for (k in op.set || {}) if (typeof op.set[k] === "string" && op.set[k] && ["title", "text", "name", "notes", "location", "steps", "link", "url"].indexOf(k) >= 0 || Array.isArray(op.set[k]) && op.set[k].length && (k === "shopping" || k === "ingredients")) return true;
    return false;
  }
  var soon = null;
  F.onfail = function (r) {
    var op = r.op, x = Limits.read(r);
    if (!writable(op)) { // a tick, or a move: there is nothing to keep but the reason
      F.forget(op.id);
      return F.toast(t("refused", { e: (op.set && op.set.title ? op.set.title + ". " : "") + F.says(x) }));
    }
    clearTimeout(soon);
    soon = setTimeout(function () { if (F.busy || F.S.screen === "tv" || F.S.screen === "eink") F.toast(t("see_board")); else F.showRefused(); }, 50); // all of them at once
  };

  F.showRefused = function () {
    var all = F.refused || [], s, forms;
    if (!all.length) return;
    forms = all.map(function (r) {
      var id = r.op.id, anew = Limits.remake(r, F.view, F.id()), op = anew ? anew.op : r.op, need = anew ? anew.need : [], set = op.set || {}, x = Limits.read(r), inputs = {}, wrong = h("p.wrong", { role: "alert" }, F.says(x) + (anew ? ". " + t(op.coll === "events" ? "remade" : "remade_other") : "")), kind = t("k_" + op.coll), day = /(\d{4}-\d\d-\d\d)$/.exec(r.op.key || ""), me = { id: id, gone: false };
      var fields = Object.keys(set).map(function (k) {
        var v = set[k], list = Array.isArray(v), max = (Limits.all[op.coll] || {})[k], bad = need.length ? need.indexOf(k) >= 0 && !v : k === x.field, el;
        if (list ? k !== "shopping" && k !== "ingredients" : typeof max !== "number" && !((bad || need.indexOf(k) >= 0) && (typeof v === "string" || typeof v === "number"))) return null;
        if (!bad && need.indexOf(k) < 0 && !(list ? v.length : v)) return null; // empty
        if (list || k === "notes" || k === "steps" || ("" + v).length > 80) el = h("textarea", { rows: list ? 5 : 3, "data-nav": "1", value: list ? v.join("\n") : v });
        else el = h("input", { "data-nav": "1", autocomplete: "off", type: x.why === "date" || x.why === "time" || k === "start" || k === "end" ? (v.length > 10 ? "datetime-local" : "date") : typeof v === "number" ? "number" : "text", value: v });
        if (bad) el.className = "bad";
        inputs[k] = { el: el, list: list, number: typeof v === "number" };
        return h("label.field", null, h("span", null, label(k)), el);
      });
      me.op = function () { // the same edit again, with what stands there now
        var o = {}, k, v;
        for (k in op) if (k !== "id" && k !== "base") o[k] = op[k];
        o.set = {};
        for (k in set) o.set[k] = set[k];
        for (k in inputs) { v = inputs[k].el.value; o.set[k] = inputs[k].list ? v.split("\n").map(function (y) { return y.trim(); }).filter(Boolean) : inputs[k].number ? +v : v.trim(); }
        if (o.to) o.to = F.id();
        if (anew && op.coll === "events" && o.set.start !== set.start) o.set.end = set.end && !o.set.all_day ? F.plus(o.set.start, F.minutes(set.start, set.end)) : undefined; // as long as it was
        return o;
      };
      me.lacks = function (o) { var k = need.filter(function (k) { return !o.set[k]; })[0]; return k ? { field: k, why: "empty" } : null; };
      me.say = function (y) { wrong.textContent = F.says(y); };
      me.el = h("section.refused", null, h("h3", null, (kind === "k_" + op.coll ? t("not_saved") : kind) + (day ? ", " + F.mid(day[1]) : "")), wrong, fields,
        h("button.act.kill", { "data-nav": "1", onclick: function () {
          me.gone = true;
          me.el.style.display = "none";
          F.forget(id);
          F.toast(t("thrown"), function () { F.refuse(r); F.render(); });
          if (forms.every(function (f) { return f.gone; })) s.close();
        } }, t("throw_away")));
      return me;
    });
    s = F.sheet(t("not_saved"), [h("p", null, t("refused_help")), forms.map(function (f) { return f.el; })], [F.form.save(function () {
      var here = forms.filter(function (f) { return !f.gone; }), fine = true, ops = here.map(function (f) { var o = f.op(), x = Limits.check(o.coll, o.set) || f.lacks(o); if (x) { fine = false; f.say(x); } return o; });
      if (!fine) return;
      F.ops(ops);
      here.forEach(function (f) { F.forget(f.id); });
      s.close();
    })], { keep: true });
    var bad = document.querySelector("#layer .bad");
    if (bad) bad.focus();
  };
})(Family);
