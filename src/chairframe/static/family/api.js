/* The family pages' only way to the server (docs/family.md). Plain ES5: old frames have old browsers.
   The demo page replaces Family.request and nothing else. */
var Family = window.Family || {};
(function (F) {
  "use strict";
  var KEY = "family.outbox", CACHE = "family.view", timer = null, sending = false, tries = 0;
  F.view = null;
  F.offline = false;
  F.onview = function () {};
  F.onfail = function () {}; // an edit the server refused
  F.onlocked = function () {};

  function get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } }
  function put(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* private mode: only memory */ } }
  F.saved = get;
  F.save = put;

  F.id = function () {
    var a = "abcdefghijklmnopqrstuvwxyz0123456789", s = "", i, r = new Uint8Array(16);
    (window.crypto || window.msCrypto).getRandomValues(r);
    for (i = 0; i < 16; i++) s += a.charAt(r[i] % 36);
    return s;
  };
  F.client = get("family.client") || F.id();
  put("family.client", F.client);
  var outbox = get(KEY) || [];

  if (!F.request) F.request = function (method, path, body, done) {
    var r = new XMLHttpRequest(), raw = body && window.Blob && body instanceof Blob;
    r.open(method, "/api/family" + path);
    r.timeout = raw ? 90000 : path.indexOf("wait=") > 0 ? 40000 : 10000;
    if (body && !raw) r.setRequestHeader("Content-Type", "application/json");
    if (raw) r.setRequestHeader("Content-Type", body.type || "image/jpeg");
    r.onload = function () {
      var j = null;
      try { j = JSON.parse(r.responseText); } catch (e) { /* not ours */ }
      done(r.status, j);
    };
    r.onerror = r.ontimeout = function () { done(0, null); };
    r.send(body ? (raw ? body : JSON.stringify(body)) : null);
  };

  /* What an edit will look like, for the moment until the server says so, or for as long as it is away. */
  function guess(v, op) {
    var i, list, x, s = op.set || {}, at = op.key.split("@");
    if (op.coll === "done") {
      for (i = 0; i < v.chores.length; i++) if (v.chores[i].key === at[0]) {
        if (op["delete"]) delete v.chores[i].done[at[1]];
        else v.chores[i].done[at[1]] = s.person || v.chores[i].person || "?";
      }
    } else if (op.coll === "items") {
      for (i = 0; i < v.lists.length; i++) {
        list = v.lists[i].items;
        for (x = 0; x < list.length; x++) if (list[x].key === op.key) {
          if (op["delete"]) list.splice(x, 1);
          else for (i in s) if (i !== "list") list[x][i] = s[i];
          return;
        }
        if (!op["delete"] && v.lists[i].key === s.list) list.push({ key: op.key, text: s.text || "", done: !!s.done, person: s.person || "", due: s.due || "", shelf: s.shelf || "" });
      }
    } else if (op.coll === "meals") {
      if (op["delete"]) delete v.meals[op.key];
      else {
        x = v.meals[op.key] || { title: "", notes: "", shopping: [] };
        for (i in s) x[i] = s[i];
        v.meals[op.key] = x;
      }
    } else if (op.coll === "events" && !op.split) {
      for (i = v.events.length - 1; i >= 0; i--) if (v.events[i].event === op.key) {
        if (op["delete"]) { v.events.splice(i, 1); continue; }
        if (v.events[i].repeats) continue;
        for (x in s) v.events[i][x] = s[x];
        at = null;
      }
      if (at && !op["delete"] && s.title && s.start && !s.rrule)
        v.events.push({ id: op.key, event: op.key, date: null, repeats: false, changed: false, title: s.title, start: s.start,
          end: s.end, all_day: !!s.all_day, location: s.location || "", notes: s.notes || "", people: s.people || [] });
      v.events.sort(function (a, b) { return a.start < b.start ? -1 : a.start > b.start ? 1 : 0; });
    } else if (op.coll === "overrides") {
      for (i = v.events.length - 1; i >= 0; i--) if (v.events[i].id === op.key) {
        if (s.cancelled) v.events.splice(i, 1);
        else for (x in s) v.events[i][x] = s[x];
      }
    } else if (op.coll === "messages" || op.coll === "recipes" || op.coll === "lists") {
      list = v[op.coll] || (v[op.coll] = []);
      for (i = 0; i < list.length; i++) if (list[i].key === op.key) {
        if (op["delete"]) list.splice(i, 1);
        else for (x in s) list[i][x] = s[x];
        return;
      }
      if (op["delete"]) return;
      x = { key: op.key, items: [] };
      for (i in s) x[i] = s[i];
      if (x.title || x.text) list.push(x);
    } else if (op.coll === "settings") {
      for (x in s) v.settings[x] = s[x];
    } else if (op.coll === "feeds" || op.coll === "people") {
      list = v[op.coll] || (v[op.coll] = []);
      for (i = 0; i < list.length; i++) if (list[i].key === op.key) {
        if (op["delete"]) list.splice(i, 1);
        else for (x in s) if (x !== "url") list[i][x] = s[x]; // a feed's address never comes back
        return;
      }
      if (op.coll === "feeds" && s.url) list.push({ key: op.key, name: s.name || "", color: s.color || "", person: s.person || "", state: "new", read_at: null, problem: "" });
    }
  }

  function show(v) {
    F.view = v;
    for (var i = 0; i < outbox.length; i++) try { guess(v, outbox[i]); } catch (e) { /* only a guess */ }
    F.waiting = outbox.length;
    F.onview(v);
  }

  F.window = { from: "", to: "" };
  var asked = 0;
  F.load = function (from, to) {
    if (from) F.window = { from: from, to: to };
    var mine = ++asked, w = F.window;
    if (!w.from) return;
    F.request("GET", "/view?from=" + w.from + "&to=" + w.to, null, function (status, v) {
      if (mine !== asked) return;
      if (status === 401) return F.onlocked();
      if (status !== 200 || !v) {
        F.offline = true;
        var old = F.view || get(CACHE);
        if (old) show(old);
        else F.onview(null);
        return;
      }
      F.offline = false;
      v.from = w.from; // which days this knows about
      v.to = w.to;
      v.at = Date.now();
      if (v.today >= w.from && v.today < w.to) put(CACHE, v); // after a power cut with the server away: today, not some week in March
      show(v);
    });
  };

  function flush() {
    if (sending || !outbox.length) return;
    sending = true;
    var batch = outbox.slice(0, 50);
    F.request("POST", "/ops", { client: F.client, ops: batch }, function (status, r) {
      sending = false;
      if (status === 401) return F.onlocked();
      if (status === 200 && r) {
        tries = 0;
        outbox = outbox.slice(batch.length);
        put(KEY, outbox);
        for (var i = 0; i < r.results.length; i++) if (r.results[i].error) F.onfail(r.results[i].error);
        if (outbox.length) flush();
        else F.load();
        return;
      }
      if (status >= 400 && status < 500 && status !== 429 && status !== 408) { // it will never take them: say so, do not block the rest
        outbox = outbox.slice(batch.length);
        put(KEY, outbox);
        F.onfail((r && r.detail) || "" + status);
        F.load();
        return;
      }
      F.offline = true;
      setTimeout(flush, Math.min(30000, 1000 * Math.pow(2, tries++)));
    });
  }

  F.ops = function (ops) {
    for (var i = 0; i < ops.length; i++) {
      ops[i].id = F.id();
      ops[i].base = F.view ? F.view.rev : 0;
      outbox.push(ops[i]);
    }
    put(KEY, outbox);
    if (F.view) { for (i = 0; i < ops.length; i++) try { guess(F.view, ops[i]); } catch (e) { /* a guess */ } F.waiting = outbox.length; F.onview(F.view); }
    flush();
  };

  var page = null;
  function watch() {
    clearTimeout(timer);
    var rev = F.view ? F.view.rev : 0;
    if (document.hidden) { timer = setTimeout(watch, 5000); return; }
    F.request("GET", "/rev?after=" + rev + "&wait=25", null, function (status, r) {
      if (status === 401) return F.onlocked();
      if (status === 200 && r) {
        if (page && r.page && r.page !== page && !F.busy) { location.reload(); return; }
        page = page || r.page;
        if (F.offline) { F.offline = false; tries = 0; flush(); F.load(); }
        else if (!F.view || r.rev !== F.view.rev) F.load();
        timer = setTimeout(watch, 500);
      } else {
        if (!F.offline) { F.offline = true; if (F.view) F.onview(F.view); }
        timer = setTimeout(watch, 5000);
      }
    });
  }
  F.start = function () { flush(); watch(); };
  document.addEventListener("visibilitychange", function () { if (!document.hidden && F.view) { F.load(); } });
})(Family);
