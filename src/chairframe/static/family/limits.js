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
      if (typeof v === "string" && typeof l[k] === "number" && size(v) > l[k]) return { field: k, why: "long", n: l[k] };
      if (!Array.isArray(v) || typeof l[k] === "number") continue;
      for (i = 0; i < v.length; i++) if (size(v[i]) > l[k][1]) return { field: k, why: "long", n: l[k][1], line: i + 1 };
      if (v.length > l[k][0]) return { field: k, why: "many", n: l[k][0] };
    }
    return null;
  }
  var WHY = [[/^is too long$/, "long"], [/^is (empty|missing)$/, "empty"], [/^is not a (date|time)/, "date"], [/^is not a link/, "link"], [/^is before the start/, "before"], [/^is too long after the start/, "lasts"], [/^is not a list of at most (\d+)/, "many"], [/^is not a whole number from (\d+) to (\d+)/, "number"]];
  /* The same from the server's own words, "shopping: is too long". The field is "" when they name none that is in the edit. */
  function parse(coll, set, error) {
    var m = /^([\w-]+): ([\s\S]*)$/.exec(error || ""), out = { field: "", why: "", text: error || "" }, i, x, own;
    if (!m || !set || !(m[1] in set) && !/^is (missing|empty)$/.test(m[2])) return out;
    out.field = m[1];
    for (i = 0; i < WHY.length; i++) if ((x = WHY[i][0].exec(m[2]))) {
      out.why = WHY[i][1];
      if (out.why === "many" || out.why === "number") { out.n = +x[1]; out.to = +x[2]; }
      own = check(coll, set);
      if (out.why === "long" && own && own.field === out.field) return own;
      if (out.why === "long") out.n = (LIMITS[coll] || {})[out.field];
      if (Array.isArray(out.n)) out.n = out.n[1];
      break;
    }
    return out;
  }

  var api = { all: LIMITS, check: check, parse: parse, of: function (coll, field) { var l = LIMITS[coll][field]; return Array.isArray(l) ? l[1] : l; } };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Limits = api;
})(this);
