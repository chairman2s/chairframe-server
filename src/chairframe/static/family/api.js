/* The family pages' only way to the server (docs/family.md). Plain ES5: old frames have old browsers.
   The demo page replaces Family.request and nothing else. */
var Family = window.Family || {};
(function (F) {
  "use strict";
  var CACHE = "family.view", RETRY = 2500, timer = null, sending = false, tries = 0, probes = 0, locked = false;
  F.view = null;
  F.offline = false; // no answer from the calendar; F.status is what came instead, 0: nothing
  F.status = 0;
  F.trouble = null; // what the server says is wrong with the calendar itself: { code, detail, known, copies }
  F.unsent = 0; // the server answers, but did not take the edits: its status
  F.onview = function () {};
  F.onfail = function () {}; // an edit the server refused: { op, error, code, args }
  F.onlocked = function () {};

  var disk = null;
  try { disk = window.localStorage; disk.getItem("x"); } catch (e) { disk = null; /* blocked: only memory */ }
  function get(k) { try { return JSON.parse(disk.getItem(k)); } catch (e) { return null; } }
  function put(k, v) { try { disk.setItem(k, JSON.stringify(v)); } catch (e) { /* full or blocked: what is worth a word goes through the outbox */ } }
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
  var box = Outbox.make(disk, F.id, function () { try { disk.removeItem(CACHE); } catch (e) { /* nothing to win */ } });

  // ---- the time: the server's, and the household's zone ----

  function mono() { return window.performance && performance.now ? performance.now() : Date.now(); }
  var clock = F.clock = Clock.make(mono, function () { return Date.now(); }), skew = 0; // skew: minutes, when this browser does not know the zone as the server does
  F.mono = mono;
  F.epoch = clock.epoch;
  F.localOf = function (ms) { // a moment on the wall clock at home
    var tz = raw ? raw.settings.tz : "", s = Clock.local(ms, tz) || Clock.local(ms, "");
    return skew ? F.plus(s, skew) : s;
  };
  F.nowLocal = function () { return F.localOf(clock.epoch()); };

  if (!F.request) F.request = function (method, path, body, done, patience) {
    var r = new XMLHttpRequest(), raw = body && window.Blob && body instanceof Blob, began = mono();
    r.open(method, "/api/family" + path);
    r.timeout = patience || (raw ? 90000 : path.indexOf("wait=") > 0 ? 40000 : 10000);
    if (body && !raw) r.setRequestHeader("Content-Type", "application/json");
    if (raw) r.setRequestHeader("Content-Type", body.type || "image/jpeg");
    r.onload = function () {
      var j = null;
      try { j = JSON.parse(r.responseText); } catch (e) { /* not ours */ }
      if (r.status === 200 && j && mono() - began < 3000) clock.note(Date.parse(r.getResponseHeader("Date")) + 500); // an answer that was long under way is no clock
      done(r.status, j);
    };
    r.onerror = r.ontimeout = function () { done(0, null); };
    r.send(body ? (raw ? body : JSON.stringify(body)) : null);
  };

  // ---- what is shown: the server's last answer, with the edits on top that it does not know of ----

  var raw = null, text = "", landed = [], memo = {}, asked = 0; // landed: taken by the server, but not in an answer yet
  F.window = { from: "", to: "" };
  function render() {
    var v, now, loose;
    if (!raw) return;
    v = JSON.parse(text);
    now = F.day(F.nowLocal());
    if (now) v.today = now; // the server may be away at midnight
    landed.map(function (l) { return l.op; }).concat(box.all()).forEach(function (op) { try { Guess.apply(v, op, memo); } catch (e) { /* only a guess */ } });
    loose = box.loose();
    F.waiting = box.all().length;
    F.loose = loose;
    F.refused = box.refused();
    F.view = v;
    F.onview(v);
  }
  F.render = render;
  /* What an edit on its way will make of a record that is read by itself (a recipe). */
  F.pending = function (coll, key) {
    var out = null, k;
    landed.map(function (l) { return l.op; }).concat(box.all()).forEach(function (op) {
      if (op.coll !== coll || op.key !== key) return;
      if (op["delete"]) out = null;
      else { out = out || {}; for (k in op.set) out[k] = op.set[k]; }
    });
    return out;
  };

  function wrong(status, r) { return status === 503 && r && typeof r.code === "string" && r.code ? r : null; }
  function away(status, r) {
    var now = wrong(status, r), news = !F.offline || F.status !== status || JSON.stringify(now) !== JSON.stringify(F.trouble);
    F.trouble = now;
    F.offline = true;
    F.status = status;
    if (news) render();
  }
  function lock() { locked = true; clearTimeout(timer); clearTimeout(retry); F.onlocked(); }

  /* then(): when there is an answer, or none. */
  F.load = function (from, to, then) {
    if (from) F.window = { from: from, to: to };
    var mine = ++asked, w = F.window;
    if (!w.from) return then && then();
    F.request("GET", "/view?from=" + w.from + "&to=" + w.to, null, function (status, v) {
      var old, off, was = F.offline;
      if (mine !== asked) return then && then();
      if (status === 401) return lock();
      if (status !== 200 || !v || !v.settings) {
        if (!raw && (old = get(CACHE)) && old.settings) { raw = old; text = JSON.stringify(old); }
        if (raw) { away(status, v); if (was) render(); } // the days asked for may be others
        else { F.offline = true; F.trouble = wrong(status, v); F.onview(null); }
        if (!was) look(1000);
        return then && then();
      }
      raw = v;
      v.from = w.from; // which days this knows about
      v.to = w.to;
      off = F.minutes(Clock.local(clock.epoch(), v.settings.tz) || Clock.local(clock.epoch(), ""), v.now);
      skew = 0;
      if (Math.abs(off) > 1) { // this browser has other rules for the zone, or does not know it; else the server's clock was just put right
        if (Math.abs(off) <= 1440 && Math.abs(off - 15 * Math.round(off / 15)) < 2) skew = 15 * Math.round(off / 15);
        else clock.note(clock.epoch() + off * 60000);
      }
      text = JSON.stringify(v);
      if (v.today >= w.from && v.today < w.to) put(CACHE, v); // after a power cut with the server away: today, not some week in March
      landed = landed.filter(function (l) { return l.asked >= mine; });
      F.offline = false;
      F.trouble = null;
      if (was) { tries = probes = 0; flush(); }
      render();
      if (then) then();
    });
  };

  // ---- sending ----

  var retry = null, most = 50, aside = {};
  function held(op) { return aside[op.id] > mono(); }
  function flush() {
    clearTimeout(retry);
    if (sending || locked) return;
    box.loose();
    var batch = box.batch(most, held);
    if (!batch.length) return;
    sending = true;
    F.request("POST", "/ops", { client: F.client, ops: batch }, function (status, r) {
      var what = Outbox.verdict(status, r), a = { done: [], refused: [] };
      sending = false;
      if (what === "door") return lock();
      if (what === "answers") a = box.settle(batch, r.results);
      if (a.done.length + a.refused.length) {
        tries = F.unsent = 0;
        most = Math.min(50, most * 2);
        a.done.forEach(function (op) { landed.push({ op: op, asked: asked }); });
        F.refused = box.refused();
        a.refused.forEach(function (x) { F.onfail(x); });
        if (box.batch(1, held).length) flush();
        else F.load();
        return;
      }
      if (what === "split" && batch.length > 1) { most = Math.ceil(batch.length / 2); return flush(); }
      if (what === "split") { // this one alone is too much: it stays here, and the others go on
        aside[batch[0].id] = mono() + 600000;
        F.unsent = status;
        retry = setTimeout(flush, 600000);
        render();
        if (box.batch(1, held).length) flush();
        return;
      }
      if (status === 200) status = 502; // an answer, but not from the calendar
      if (wrong(status, r)) { away(status, r); look(1000); }
      else if (status) { F.unsent = status; render(); }
      else if (!F.offline) { away(0); look(1000); }
      retry = setTimeout(flush, Math.min(5000, 1000 * Math.pow(2, tries++)));
    });
  }

  F.ops = function (ops) {
    for (var i = 0; i < ops.length; i++) {
      ops[i].id = F.id();
      ops[i].base = F.view ? F.view.rev : 0;
      box.add(ops[i]);
    }
    render();
    flush();
    if (F.loose) setTimeout(function () { if (box.loose()) { F.late = true; render(); F.late = false; } }, 2000); // only worth a word when it is not sent at once
  };
  F.refuse = box.refuse;
  F.forget = function (id) { box.forget(id); render(); };

  // ---- hearing of news ----

  var page = null, turn = 0;
  function look(ms) { clearTimeout(timer); timer = setTimeout(watch, ms); }
  function typing() { var e = document.activeElement; return e && /INPUT|TEXTAREA/.test(e.tagName) && !!e.value; }
  function watch() {
    var mine = ++turn, lost = F.offline || !raw; // a question that hangs, from before, is not listened to any more
    clearTimeout(timer);
    if (locked) return;
    if (document.hidden) return look(5000);
    F.request("GET", lost ? "/rev?after=-1" : "/rev?after=" + raw.rev + "&wait=25", null, function (status, r) {
      if (mine !== turn) return;
      if (status === 401) return lock();
      if (status === 200 && r && r.rev !== undefined) {
        if (page && r.page && r.page !== page && !F.busy && !typing() && !box.loose()) { location.reload(); return; }
        page = page || r.page;
        if (lost || F.offline || r.rev !== raw.rev) return F.load(null, null, function () { look(F.offline ? RETRY : 500); });
        look(500);
      } else {
        if (raw) away(status, r);
        look(RETRY);
      }
    }, lost ? (++probes % 4 ? 3000 : 10000) : 0); // briefly, so that it is seen soon that the server is back; now and then with more patience
  }
  /* Also after this device has been let in again. */
  F.start = function () { locked = false; tries = 0; flush(); watch(); };

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) return clock.away();
    clock.jumped();
    if (locked || !raw) return;
    F.load();
    flush();
    if (F.offline) look(0);
  });
  window.addEventListener("storage", function (e) { // another tab has made an edit, or sent one
    if (!box.ours(e.key)) return;
    clearTimeout(soon);
    soon = setTimeout(render, 50);
    if (e.newValue && !sending) { clearTimeout(retry); retry = setTimeout(flush, 4000); } // should that tab be closed before it is sent
  });
  var soon = null;
  window.addEventListener("beforeunload", function (e) {
    if (!box.loose()) return;
    e.preventDefault();
    return (e.returnValue = F.t("unkept", { n: box.loose() }));
  });
})(Family);
