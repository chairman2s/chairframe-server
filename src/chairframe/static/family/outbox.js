/* Edits on their way to the server. Each has a key of its own in localStorage, so that two tabs never write over each other's; whoever is
   there sends them all, and the server knows a repeated one by its id. An edit leaves only when the server has answered for that very edit. */
(function (root) {
  "use strict";
  var OP = "family.op.", NO = "family.no.", OLD = "family.outbox";

  /* What an answer to a batch means: "answers", "door" (this device is not let in), "split" (too much, or one of them spoils it), "wait" (not now). */
  function verdict(status, r) {
    if (status === 200 && r && Array.isArray(r.results)) return "answers";
    if (status === 401) return "door";
    return status === 400 || status === 413 || status === 422 ? "split" : "wait";
  }

  /* store: localStorage, or null when it is blocked. id(): a new id. room(): may throw away what can be fetched again. */
  function make(store, id, room) {
    var loose = {}, parsed = {}, last = 0; // loose: what the storage would not take, by key
    function set(k, v) { try { store.setItem(k, v); return store.getItem(k) === v; } catch (e) { return false; } }
    function write(k, o) {
      var v = JSON.stringify(o);
      if (set(k, v) || room && (room(), set(k, v))) { delete loose[k]; return true; }
      loose[k] = o;
      return false;
    }
    function remove(k) { delete loose[k]; delete parsed[k]; try { store.removeItem(k); } catch (e) { /* blocked: it was only in memory */ } }
    function keys(kind) {
      var out = [], k, i, n = 0;
      try { n = store.length; } catch (e) { /* blocked */ }
      for (i = 0; i < n; i++) { k = store.key(i); if (k && k.slice(0, kind.length) === kind) out.push(k); }
      for (k in loose) if (k.slice(0, kind.length) === kind && out.indexOf(k) < 0) out.push(k);
      return out.sort();
    }
    function read(k) {
      var v, o;
      if (loose[k]) return loose[k];
      try { v = store.getItem(k); if (parsed[k] && parsed[k].v === v) return parsed[k].o; o = JSON.parse(v); } catch (e) { return null; }
      if (!o || typeof o !== "object") return null;
      parsed[k] = { v: v, o: o };
      return o;
    }
    function next() { // after all that are here, whichever tab made them
      keys(OP).forEach(function (k) { last = Math.max(last, parseInt(k.slice(OP.length), 10) || 0); });
      return ("00000000000" + ++last).slice(-12);
    }
    function add(op) { return write(OP + next() + "." + op.id, op); }
    function idOf(k) { return k.slice(k.lastIndexOf(".") + 1); }
    function all() {
      var out = [], seen = {};
      keys(OP).forEach(function (k) {
        var op = read(k);
        if (!op || !op.coll) return;
        if (!op.id) op.id = idOf(k);
        if (!seen[op.id]) out.push(op);
        seen[op.id] = 1;
      });
      return out;
    }
    function drop(ids) { keys(OP).forEach(function (k) { if (ids.indexOf(idOf(k)) >= 0) remove(k); }); }
    (function old() { // as they were kept before: all in one list
      var list = null, kept = true;
      try { list = JSON.parse(store.getItem(OLD)); } catch (e) { return; }
      if (!Array.isArray(list)) return;
      list.forEach(function (op) { if (op && op.coll) { op.id = op.id || id(); if (!add(op)) kept = false; } });
      if (kept) remove(OLD);
    })();
    return {
      add: function (op) { op.id = op.id || id(); return add(op); },
      all: all,
      drop: drop,
      /* The next ones to send, in order. held(op): is set aside, and what touches the same record waits for it. */
      batch: function (n, held) {
        var stop = {}, out = [];
        all().forEach(function (op) {
          var k = op.coll + "/" + op.key;
          if (held && held(op)) stop[k] = 1;
          if (!stop[k] && out.length < n) out.push(op);
        });
        return out;
      },
      /* The server's answers for a batch: { done: [op], refused: [{ op, error, code, args }] }. What has no answer stays. */
      settle: function (batch, results) {
        var by = {}, out = { done: [], refused: [] }, ids = [];
        results.forEach(function (r) { if (r && r.id) by[r.id] = r; });
        batch.forEach(function (op) {
          var x, r = Object.prototype.hasOwnProperty.call(by, op.id) && by[op.id];
          if (!r || r.error === undefined && r.rev === undefined) return;
          ids.push(op.id);
          if (r.error !== undefined) { x = { op: op, error: "" + r.error, code: r.code || "", args: r.code_args || {} }; out.refused.push(x); write(NO + op.id, x); } // kept first, then taken out
          else out.done.push(op);
        });
        drop(ids);
        return out;
      },
      refused: function () { return keys(NO).map(read).filter(function (x) { return x && x.op; }); },
      refuse: function (x) { write(NO + x.op.id, x); },
      forget: function (i) { remove(NO + i); },
      /* How many are only in memory, after trying once more to write them down. */
      loose: function () {
        var k;
        for (k in loose) if (set(k, JSON.stringify(loose[k]))) delete loose[k];
        return Object.keys(loose).length;
      },
      ours: function (k) { return !k || k.slice(0, OP.length) === OP || k.slice(0, NO.length) === NO; }
    };
  }

  var api = { make: make, verdict: verdict };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Outbox = api;
})(this);
