/* The home side of the pretend server: chores in turn, recipes, to-dos, messages and history. All of it invented. docs/family-more.md is the contract. */
Pretend.extend((function (K) {
  "use strict";
  var KEPT = ["people", "events", "overrides", "chores", "done", "rewards", "spent", "meals", "recipes", "lists", "items", "messages", "feeds", "settings"];
  function monday(d) { return K.add(d, -K.wd(d)); }
  function today() { return K.now().slice(0, 10); }
  function nb() { return ((K.coll("settings").family || { f: {} }).f || {}).lang === "nb"; }
  function has(key) { var p = K.coll("people")[key]; return p && !p.gone; }
  function who(c, d) { // the person whose turn it is; "" anyone; null: not that day
    if (c.from && d < c.from || c.until && d > c.until || c.days && c.days.length && c.days.indexOf(K.wd(d)) < 0) return null;
    var w = K.gap(monday(c.from || "2024-01-01"), monday(d)) / 7, n = c.every || 1, turns = (c.turns || []).filter(has);
    if (w % n) return null;
    return turns.length ? turns[Math.floor(w / n) % turns.length] : has(c.person) ? c.person : "";
  }
  function title(coll, key, f) {
    var c = coll === "done" && K.coll("chores")[key.split("@")[0]], e = coll === "overrides" && K.coll("events")[key.split("@")[0]];
    return (c ? c.f.title : f.title || f.text || f.name || (e ? e.f.title : "")) || "";
  }
  function log(coll, key, what, by, old, name, at) {
    var o = K.coll("log"), n = Object.keys(o).length + 1;
    o["h" + n] = { gone: false, rev: 0, f: { rev: n, at: at || Date.now() / 1000, by: by, coll: coll, key: key, what: what, title: name, old: old } };
  }
  function note(op, by) {
    if (KEPT.indexOf(op.coll) < 0) return;
    var r = K.coll(op.coll)[op.key], was = r && !r.gone ? JSON.parse(JSON.stringify(r.f)) : null;
    if (op["delete"] && !op.split && !was) return;
    log(op.coll, op.key, op["delete"] && !op.split ? "delete" : was ? "change" : "new", by, was, title(op.coll, op.key, Object.assign({}, was || (r && r.f) || {}, op.set || {})));
  }
  return {
    name: "home",
    fill: function () {
      var t = today(), m = monday(t), old = K.add(m, -14), past = ["Lasagne", "Pancakes", "Chicken curry", "Fish cakes", "Tomato soup", "Pizza", "Roast chicken", "Salmon with rice", "Tacos with beans", "Meatballs", "Leftovers", "Pizza", "Lamb stew", "Fish soup"], i, now = Date.now() / 1000;
      function more(coll, key, f) { K.write(coll, key, f); }
      [["c1", "morning"], ["c2", "morning"], ["c3", "afternoon"], ["c4", "afternoon"], ["c5", "evening"], ["c6", "evening"]].forEach(function (x) { more("chores", x[0], { part: x[1], from: old }); });
      more("chores", "c4", { days: [] });
      more("chores", "c7", { every: 2, from: old });
      more("chores", "c9", { title: "Take out the bins", person: "", turns: ["emil", "mia"], days: [], stars: 1, part: "evening", from: m, order: 9 });
      more("chores", "c10", { title: "Brush teeth", person: "emil", days: [], stars: 0, part: "evening", from: old, order: 10 });
      for (i = 1; i < 5; i++) { more("done", "c2@" + K.add(t, -i), { person: "mia", stars: 1 }); more("done", "c5@" + K.add(t, -i), { person: "mia", stars: 2 }); }
      more("done", "c3@" + t, { person: "emil", stars: 2 });
      more("rewards", "r2", { title: "Trip to the pool", cost: 25 });
      more("recipes", "fishsoup", { title: "Fish soup", servings: 4, link: "", ingredients: ["600 g salmon", "1 leek", "3 carrots", "4 potatoes", "1 l fish stock", "2 dl cream", "1/2 lemon", "Chives", "Salt and pepper"],
        steps: "Cut the vegetables into small pieces.\nBring the stock to the boil. Let the carrots and potatoes simmer for 8 minutes.\nAdd the leek and the cream, and let it simmer for 3 minutes more.\nCut the salmon into cubes. Take the pot off the heat, put the fish in and let it rest for 5 minutes.\nTaste with lemon, salt and pepper. Chives on top." });
      more("recipes", "tacos", { title: "Tacos with beans", servings: 4, link: "https://example.org/tacos", ingredients: ["2 tins black beans", "1 onion", "2 tbsp taco spice", "12 tortillas", "200 g cheese", "1 cucumber", "3 tomatoes", "2 dl sour cream"],
        steps: "Fry the onion until soft.\nAdd the beans and the spice with a splash of water. Let it simmer for 10 minutes.\nCut the vegetables, grate the cheese, warm the tortillas." });
      more("recipes", "bolognese", { title: "Spaghetti bolognese", servings: 6, link: "", ingredients: ["600 g minced beef", "2 onions", "3 cloves garlic", "2 tins chopped tomatoes", "2 tbsp tomato paste", "1.5 dl milk", "600 g spaghetti", "100 g parmesan"],
        steps: "Brown the meat in a large pot.\nAdd onion and garlic, and let them go soft.\nTomatoes, tomato paste and milk in. Let it simmer for at least 40 minutes.\nBoil the spaghetti. Parmesan on top." });
      more("recipes", "pancakes", { title: "Pancakes", servings: 4, link: "", ingredients: ["3 dl flour", "6 dl milk", "4 eggs", "1/2 tsp salt", "Butter for the pan", "Jam"], steps: "Whisk flour, salt and half the milk until smooth. Then the rest of the milk, and the eggs.\nLet it rest for 20 minutes.\nFry thin pancakes in butter." });
      [["fishsoup", 0], ["tacos", 1], ["bolognese", 2]].forEach(function (x) { more("meals", K.add(m, x[1]), { recipe: x[0], shopping: K.coll("recipes")[x[0]].f.ingredients }); });
      past.forEach(function (x, i) { more("meals", K.add(m, i - 14), { title: x, notes: "", shopping: [] }); });
      [["Minced beef, 400 g", 5], ["Bananas", 6], ["Carrots", 7], ["Cheese", 8], ["Pasta", 9], ["Toilet paper", 10], ["Frozen peas", 11], ["Birthday candles", 12]].forEach(function (x) { more("items", "i" + x[1], { list: "l1", text: x[0], done: x[1] === 6, order: x[1] }); });
      more("lists", "l3", { title: "To do", order: 3 });
      more("items", "k1", { list: "l3", text: "Call the plumber about the kitchen tap", done: false, person: "ida", due: K.add(t, 1), order: 1 });
      more("items", "k2", { list: "l3", text: "Buy a present for Nora", done: false, person: "jonas", due: K.add(m, 4), order: 2 });
      more("items", "k3", { list: "l3", text: "Book the ski lessons", done: false, person: "", due: "", order: 3 });
      more("messages", "m1", { text: "The spare key is with Berit next door.", person: "jonas", until: K.add(t, 6) });
      more("messages", "m2", { text: "Good luck with the maths test, Mia!", person: "ida", until: K.add(t, 3) });
      K.coll("log");
      log("items", "k3", "new", "Ida's phone", null, "Book the ski lessons", now - 93000);
      log("events", "e4", "change", "Jonas's phone", Object.assign({}, K.coll("events").e4.f, { start: K.add(m, 1) + "T17:30", end: K.add(m, 1) + "T18:30" }), "Piano", now - 88000);
      log("meals", K.add(m, 4), "change", "Kitchen wall", { title: "Tomato soup", notes: "", shopping: [] }, "Pizza", now - 8000);
      log("events", "e9", "change", "Google: Family", Object.assign({}, K.coll("events").e9.f, { location: "Home ground" }), "Football match", now - 5200);
      log("done", "c2@" + t, "new", "Kitchen wall", null, "Feed the cat", now - 3000);
    },
    view: function (v, from, to) {
      var t = v.today;
      v.chores.forEach(function (c) { var d, w; c.who = {}; for (d = from; d < to; d = K.add(d, 1)) if ((w = who(c, d)) !== null) c.who[d] = w; });
      v.recipes = K.live("recipes").map(function (r) { return { key: r.key, title: r.title }; }).sort(function (a, b) { return a.title < b.title ? -1 : 1; });
      v.messages = K.live("messages").filter(function (x) { return !x.until || x.until >= t; });
      var items = K.live("items");
      v.lists.forEach(function (l) { l.items = items.filter(function (i) { return i.list === l.key; }).map(function (i) { return { key: i.key, text: i.text, done: !!i.done, person: i.person || "", due: i.due || "", shelf: i.shelf || "", order: i.order }; }); });
    },
    before: function (op) { note(op, nb() ? "Denne skjermen" : "This screen"); },
    request: function (method, path, q, body, done) {
      var r, o = K.coll("log"), all;
      if (method === "GET" && path.indexOf("/recipes/") === 0) {
        r = K.coll("recipes")[decodeURIComponent(path.slice(9))];
        if (r && !r.gone) done(200, Object.assign({ key: path.slice(9) }, r.f)); else done(404, { detail: nb() ? "Oppskriften finnes ikke lenger." : "This recipe is gone." });
      } else if (path === "/history") {
        all = Object.keys(o).map(function (k) { return o[k].f; }).filter(function (e) { return !q.before || e.rev < +q.before; }).sort(function (a, b) { return b.rev - a.rev; }).slice(0, +(q.limit || 50));
        done(200, { entries: all.map(function (e) { return { rev: e.rev, at: e.at, by: e.by, coll: e.coll, key: e.key, what: e.what, title: e.title }; }) });
      } else if (path === "/history/restore") {
        r = (o["h" + body.rev] || {}).f;
        if (!r) { done(404, { detail: nb() ? "Finnes ikke lenger." : "Not there any more." }); return true; }
        note({ coll: r.coll, key: r.key, "delete": !r.old, set: r.old || {} }, nb() ? "Denne skjermen" : "This screen");
        if (K.coll(r.coll)[r.key]) K.coll(r.coll)[r.key].f = {}; // as it was, without what came later
        K.write(r.coll, r.key, r.old || {}, !r.old);
        done(200, { ok: true });
        K.told();
      } else if (path === "/backup") done(501, { detail: nb() ? "Prøvesiden har ingen sikkerhetskopi. Det har hjemmeserveren." : "This try-it page has no backup. The home server does." });
      else return false;
      return true;
    }
  };
})(Pretend.kit));
