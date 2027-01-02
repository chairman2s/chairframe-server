/* How much each field may hold: the same as in family/fields.py (a test compares them), so that nobody writes what the server will not take. */
(function (root) {
  "use strict";
  // text: a number; a list of texts: [how many, how long each]
  var EVENT = { title: 2000, location: 2000, notes: 100000 };
  var LIMITS = {
    people: { name: 100 }, events: EVENT, overrides: EVENT, chores: { title: 300 }, rewards: { title: 300 }, meals: { title: 500, notes: 20000, shopping: [200, 300] },
    recipes: { title: 300, ingredients: [200, 300], steps: 50000, link: 2000 }, lists: { title: 300 }, items: { text: 500 }, messages: { text: 280 }, feeds: { name: 100, url: 2000 }
  };
  function size(s) { return (s.match(/[\uD800-\uDBFF][\uDC00-\uDFFF]|[\s\S]/g) || []).length; } // as the server counts: a smiley is one

  /* What is wrong with the values of an edit: { field, why, n, line }, or null. `line` counts from 1. */
  function check(coll, set) {
    var l = LIMITS[coll] || {}, k, i, v;
    for (k in l) {
      v = (set || {})[k];
      if (typeof v === "string" && typeof l[k] === "number" && size(v) > l[k]) return { field: k, why: "too_long", n: l[k] };
      if (!Array.isArray(v) || typeof l[k] === "number") continue;
      for (i = 0; i < v.length; i++) if (size(v[i]) > l[k][1]) return { field: k, why: "too_long", n: l[k][1], line: i + 1 };
      if (v.length > l[k][0]) return { field: k, why: "list", n: l[k][0] };
    }
    return null;
  }
  /* The same from an answer to an edit, { op, error, code, args }: why is its code (docs/family.md), "" when there is none, and `text` what it says in English. */
  function read(r) {
    var op = r.op || {}, args = r.args || {}, out = { field: ("" + (args.field || "")).split(".")[0], why: r.code || "", text: r.error || "", n: args.max, args: args }, own = check(op.coll, op.set);
    if (own && own.field === out.field && own.why === out.why) out.line = own.line;
    return out;
  }

  var LOST = ["gone", "no_date", "no_repeat", "no_later", "missing", "there_already"];
  function plus(t, days) { return new Date(Date.UTC(+t.slice(0, 4), +t.slice(5, 7) - 1, +t.slice(8, 10) + days)).toISOString().slice(0, 10) + t.slice(10); }
  /* An edit of something that is not there any more, as something new: { op, need: [fields somebody has to look at] }, or null when there is nothing to make.
     v: the view as it is now, id: a key for it. */
  function remake(r, v, id) {
    var op = r.op, s = {}, k, cut = (op.key || "").lastIndexOf("@"), key = op.coll === "overrides" ? op.key.slice(0, cut) : op.key, d = op.coll === "overrides" ? op.key.slice(cut + 1) : op.split || op.occurrence || "", like, shift;
    if (LOST.indexOf(r.code) < 0 || op["delete"] || !op.set) return null;
    for (k in op.set) if (op.set[k] !== null && k !== "cancelled") s[k] = op.set[k];
    if (op.coll === "events" || op.coll === "overrides") {
      like = v.events.filter(function (e) { return e.event === key; });
      like = like.filter(function (e) { return e.date === d; })[0] || like[0];
      if (like) ["title", "location", "notes", "people", "all_day"].forEach(function (k) { if (s[k] === undefined) s[k] = like[k]; });
      if (s.start) s.all_day = s.start.length === 10;
      else if (like) {
        shift = d ? Math.round((Date.parse(d) - Date.parse(like.start.slice(0, 10))) / 86400000) : 0;
        s.start = plus(like.start, shift);
        s.end = s.end || plus(like.end, shift);
      } else { s.start = d || v.today; s.all_day = true; delete s.end; }
      if (s.end && (s.end.length !== s.start.length || s.end < s.start)) delete s.end;
      s.title = s.title || "";
      s.tz = s.all_day ? "" : v.settings.tz;
      if (op.coll === "overrides") delete s.rrule;
      return { op: { coll: "events", key: id, set: s }, need: ["title", "start"] };
    }
    if (op.coll === "meals") {
      delete s.recipe; // it is the recipe that is gone
      s.title = s.title || "";
      return { op: { coll: "meals", key: op.key, set: s }, need: ["title"] };
    }
    if (op.coll === "items" && (s.list || v.lists.length)) {
      s.list = s.list || v.lists[0].key;
      s.text = s.text || "";
      return { op: { coll: "items", key: op.key, set: s }, need: ["text"] };
    }
    k = { people: "name", chores: "title", rewards: "title", recipes: "title", lists: "title", messages: "text" }[op.coll];
    if (!k) return null;
    s[k] = s[k] || "";
    return { op: { coll: op.coll, key: op.key, set: s }, need: [k] };
  }

  var api = { all: LIMITS, check: check, read: read, remake: remake, of: function (coll, field) { var l = LIMITS[coll][field]; return Array.isArray(l) ? l[1] : l; } };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Limits = api;
})(this);
