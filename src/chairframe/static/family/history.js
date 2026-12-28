/* In the settings: who changed what, putting it back, and a copy of everything to keep somewhere else. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon;
  F.words({
    history: ["History", "Historikk"], history_help: ["Who changed what the last 90 days. Anything can be put back.", "Hvem som endret hva de siste 90 dagene. Alt kan legges tilbake."], see_history: ["See the changes", "Se endringene"], put_back: ["Put back", "Legg tilbake"], take_away: ["Remove", "Fjern"], is_back: ["Put back as it was", "Lagt tilbake som det var"],
    older: ["Older", "Eldre"], h_all: ["Everything", "Alt"], no_history: ["Nothing has been changed yet.", "Ingenting er endret ennå."], yesterday: ["Yesterday", "I går"], someone: ["Somebody", "Noen"], history_failed: ["The history could not be read.", "Historikken kunne ikke leses."],
    h_new: ["new", "ny"], h_change: ["changed", "endret"], h_delete: ["deleted", "slettet"], h_ticked: ["ticked off", "krysset av"], h_tick: ["ticked or unticked", "krysset av eller på"], h_unticked: ["tick taken away", "avkryssing fjernet"],
    k_events: ["Event", "Avtale"], k_overrides: ["One date of an event", "Én dato av en avtale"], k_chores: ["Chore", "Oppgave"], k_done: ["Chore", "Oppgave"], k_rewards: ["Reward", "Belønning"], k_spent: ["Reward used", "Brukt belønning"], k_meals: ["Dinner", "Middag"], k_recipes: ["Recipe", "Oppskrift"], k_lists: ["List", "Liste"], k_items: ["On a list", "På en liste"],
    k_people: ["Person", "Person"], k_messages: ["Message", "Beskjed"], k_feeds: ["Calendar by link", "Kalender fra lenke"], k_settings: ["Settings", "Innstillinger"], k_backup: ["A backup was put back", "En sikkerhetskopi ble lagt inn"],
    f_time: ["time", "tid"], f_name: ["name", "navn"], f_people: ["who", "hvem"], f_place: ["place", "sted"], f_notes: ["notes", "notater"], f_repeat: ["how it repeats", "gjentakelse"],
    backup: ["Backup", "Sikkerhetskopi"], backup_help: ["The whole calendar in one file. Keep it somewhere other than the home server. Passwords are not in it.", "Hele kalenderen i én fil. Ta vare på den et annet sted enn på hjemmeserveren. Passord er ikke med."], download: ["Download a copy", "Last ned en kopi"], restore: ["Restore from a file", "Gjenopprett fra en fil"],
    restore_title: ["Replace everything?", "Erstatte alt?"], restore_1: ["Everything in the family calendar becomes as it is in this file:", "Alt i familiekalenderen blir slik det er i denne filen:"], restore_2: ["What was added or changed after the file was made goes away, on every screen and phone.", "Det som er lagt til eller endret etter at filen ble laget, blir borte på alle skjermer og mobiler."],
    restore_3: ["A copy of how it is now is made on the server first. Linked calendars are not emptied: you are asked about them afterwards.", "Først lages det en kopi på serveren av hvordan det er nå. Tilkoblede kalendere tømmes ikke: du blir spurt om dem etterpå."], restore_yes: ["Yes, replace everything", "Ja, erstatt alt"], restore_done: ["Restored", "Gjenopprettet"], restoring: ["Restoring…", "Gjenoppretter…"], restored: ["Restored. Everything is as in the file.", "Gjenopprettet. Alt er som i filen."],
    not_backup: ["This file is not a backup of the family calendar.", "Denne filen er ikke en sikkerhetskopi av familiekalenderen."], restore_failed: ["Nothing was changed.", "Ingenting ble endret."], file_from: ["last changed {d}", "sist endret {d}"],
    feeds_out: ["These calendars by link must be added again, since a backup never holds their links: {n}.", "Disse kalenderne fra lenke må legges til på nytt, for lenkene er aldri med i en sikkerhetskopi: {n}."], look_at: ["These linked calendars wait for an answer from you under Calendars: {n}.", "Disse tilkoblede kalenderne venter på svar fra deg under Kalendere: {n}."]
  });
  function two(n) { return ("0" + n).slice(-2); }
  function local(at) { var d = new Date(at * 1000); return { day: d.getFullYear() + "-" + two(d.getMonth() + 1) + "-" + two(d.getDate()), time: two(d.getHours()) + ":" + two(d.getMinutes()) }; }
  var FIELD = { start: "f_time", end: "f_time", all_day: "f_time", title: "f_name", text: "f_name", name: "f_name", people: "f_people", person: "f_people", turns: "f_people", location: "f_place", notes: "f_notes", rrule: "f_repeat" };
  function changed(e) { // "time, place"; nothing when it is something there is no word for
    var out = [];
    (e.fields || []).forEach(function (f) { var w = FIELD[f] && t(FIELD[f]); if (w && out.indexOf(w) < 0) out.push(w); });
    return out.length ? " (" + out.join(", ") + ")" : "";
  }
  function dayWord(d) { var n = F.between(d, F.view.today); return n === 0 ? t("today") : n === 1 ? t("yesterday") : F.long(d); }

  F.safety = function () {
    var file = h("input", { type: "file", accept: ".json,application/json", "class": "hide" });
    file.onchange = function () { if (file.files[0]) chosen(file.files[0]); file.value = ""; };
    return [
      h("section", null, h("h2", null, t("history")), h("p", null, t("history_help")), h("button.act", { "data-nav": "1", onclick: F.history }, icon("loop"), t("see_history"))),
      h("section", null, h("h2", null, t("backup")), h("p", null, t("backup_help")), file,
        h("a.act", { "data-nav": "1", href: "/api/family/backup", download: "family-calendar-" + F.view.today + ".json", onclick: function () {
          if (!F.screen) return true; // the try-it page has no server to fetch it from
          F.request("GET", "/backup", null, function (status, r) { F.toast(r && r.detail || t("no_server")); });
          return false;
        } }, t("download")),
        h("button.act", { "data-nav": "1", onclick: function () { file.click(); } }, t("restore")))];
  };

  F.history = function () {
    var box = h("div.history"), more = h("button.act.wide", { "data-nav": "1", onclick: function () { read(last); } }, t("older")), last = null, day = "", SIZE = 50, only = "";
    var groups = { all: "", calendar: "events overrides feeds", chores: "chores done rewards spent", dinners: "meals recipes", lists: "lists items" };
    var pick = h("div.pick", { role: "group", "aria-label": t("history") }, Object.keys(groups).map(function (k) {
      return h("button.chip.dayc", { "data-nav": "1", "aria-pressed": k === "all" ? "true" : "false", onclick: function (ev) {
        only = groups[k];
        Array.prototype.forEach.call(pick.children, function (b) { b.setAttribute("aria-pressed", b === ev.currentTarget ? "true" : "false"); });
        read(null);
      } }, t(k === "all" ? "h_all" : k));
    }));
    F.sheet(t("history"), [pick, box, more], null, { wide: true });
    function read(before, turn) { // a week of ticks may hide the one event that is looked for: up to six pages are gone through for it
      var asked = only, found = 0;
      more.style.display = "none";
      F.request("GET", "/history?limit=" + SIZE + (before ? "&before=" + before : ""), null, function (status, r) {
        if (asked !== only) return;
        if (!before) { box.innerHTML = ""; day = ""; }
        if (status !== 200 || !r) { box.appendChild(h("p.nothing", null, r && r.detail || t("history_failed"))); return; }
        var list = r.entries || [];
        list.forEach(function (e) {
          var at = local(e.at);
          last = e.rev;
          if (only && only.split(" ").indexOf(e.coll) < 0) return;
          found++;
          if (at.day !== day) box.appendChild(h("h3", null, dayWord((day = at.day))));
          box.appendChild(entry(e, at.time));
        });
        if (only && list.length === SIZE && found < 10 && (turn || 0) < 5) return read(last, (turn || 0) + 1);
        if (list.length < SIZE && !box.children.length) box.appendChild(h("p.nothing", null, t("no_history")));
        more.style.display = list.length === SIZE ? "" : "none";
        if (!before && F.keys && !only && box.querySelector("[data-nav]")) box.querySelector("[data-nav]").focus();
      });
    }
    function entry(e, time) {
      var what = e.coll === "done" ? t(e.what === "delete" ? "h_unticked" : "h_ticked") : e.coll === "items" && "" + (e.fields || "") === "done" ? t("h_tick") : t("h_" + e.what) + changed(e), kind = t("k_" + e.coll), date = /(\d{4}-\d\d-\d\d)$/.exec(e.key || "");
      if (kind === "k_" + e.coll) kind = "";
      return h("div.row.change", null, h("span.time", null, time),
        h("span", null, h("b" + (e.what === "delete" ? ".gone" : ""), null, e.title || kind || "–"), h("small", null, (kind && e.title ? kind + (date && e.coll !== "done" ? ", " + F.date(date[1]) : "") + ", " : "") + what + " · " + (e.by || t("someone")))),
        h("button.act", { "data-nav": "1", "aria-label": t(e.what === "new" ? "take_away" : "put_back") + ": " + (e.title || kind), onclick: function (ev) {
          var b = ev.currentTarget;
          b.disabled = true;
          F.request("POST", "/history/restore", { rev: e.rev }, function (status, r) {
            b.disabled = false;
            if (status !== 200) return F.toast(r && r.detail || t("no_server"));
            F.toast(t("is_back"));
            read(null);
            F.load();
          });
        } }, t(e.what === "new" ? "take_away" : "put_back")));
    }
    read(null);
  };

  /* Nothing is sent before a person has seen which file it is and what it does. */
  function chosen(f) {
    var r = new FileReader();
    r.onerror = function () { F.toast(t("not_backup")); };
    r.onload = function () {
      var j = null;
      try { j = JSON.parse(r.result); } catch (e) { /* not ours */ }
      if (!j || typeof j !== "object" || Array.isArray(j)) return F.toast(t("not_backup"));
      ask(f, r.result);
    };
    r.readAsText(f);
  }
  function ask(f, text) {
    var state = h("p.wrong", { role: "alert" }), when = f.lastModified ? local(f.lastModified / 1000) : null, busy = false;
    var yes = h("button.act.danger", { "data-nav": "1", onclick: function () {
      if (busy) return;
      busy = yes.disabled = true;
      state.textContent = t("restoring");
      F.request("POST", "/backup", new Blob([text], { type: "application/json" }), function (status, r) {
        busy = yes.disabled = false;
        if (status !== 200) { state.textContent = status ? t("restore_failed") + (r && r.detail ? " (" + r.detail + ")" : "") : t("no_server"); return; }
        s.close();
        F.load();
        var out = r && r.feeds_left_out || [], look = r && r.accounts || [];
        if (!out.length && !look.length) return F.toast(t("restored"));
        F.sheet(t("restore_done"), [h("p.plainp", null, t("restored")), look.length ? h("p.warning", null, t("look_at", { n: look.join(", ") })) : null, out.length ? h("p.warning", null, t("feeds_out", { n: out.join(", ") })) : null]);
      });
    } }, t("restore_yes"));
    var s = F.sheet(t("restore_title"), [h("p.plainp", null, t("restore_1")), h("p.filename", null, h("b", null, f.name), when ? h("small", null, t("file_from", { d: F.long(when.day) + " " + when.day.slice(0, 4) + ", " + when.time })) : null), h("p.warning", null, t("restore_2")), h("p", null, t("restore_3")), state],
      [h("button.act.atleft", { "data-nav": "1", onclick: function () { s.close(); } }, t("cancel")), yes], { keep: true, focus: ".sheetfoot .atleft" });
  }
})(Family);
