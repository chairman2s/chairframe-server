/* Dinners and recipes: the week's dinners, writing a recipe, cooking from it, and what is to be bought. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, form = F.form;
  F.words({
    recipes: ["Recipes", "Oppskrifter"], recipe: ["Recipe", "Oppskrift"], new_recipe: ["New recipe", "Ny oppskrift"], edit_recipe: ["Edit recipe", "Endre oppskrift"], cook: ["Cook", "Lag maten"],
    ingredients: ["Ingredients", "Ingredienser"], ingredients_help: ["Ingredients (one per line, the amount first)", "Ingredienser (én per linje, mengden først)"], steps: ["What to do", "Slik gjør du"], steps_help: ["What to do (one step per line)", "Slik gjør du (ett steg per linje)"],
    servings: ["Servings", "Porsjoner"], fewer: ["Fewer servings", "Færre porsjoner"], more_servings: ["More servings", "Flere porsjoner"], r_link: ["Link", "Lenke"], open_link: ["Open the page", "Åpne siden"], bad_link: ["A link begins with http:// or https://", "En lenke begynner med http:// eller https://"],
    no_recipes: ["No recipes yet. Write the first one, and choose it for a dinner with one tap.", "Ingen oppskrifter ennå. Skriv den første, så velger du den til middag med ett trykk."], find_recipe: ["Find a recipe", "Finn en oppskrift"], none_found: ["None found", "Fant ingen"],
    for_dinner: ["For a dinner", "Til middag"], which_evening: ["Which evening?", "Hvilken kveld?"], chosen_for: ["{t}: {d}", "{t}: {d}"], to_buy: ["Put on a list", "Legg på en liste"], need_what: ["What do you need?", "Hva trenger du?"], put_n: ["Put {n} on the list", "Legg {n} på lista"],
    already: ["already on the list", "står på lista"], eaten: ["last {d}", "sist {d}"], earlier: ["Earlier dinners", "Tidligere middager"], copy_week: ["Copy last week", "Kopier forrige uke"], copied_one: ["1 dinner copied", "1 middag kopiert"], copied_n: ["{n} dinners copied", "{n} middager kopiert"], none_last: ["No dinners to copy from last week", "Ingen middager å kopiere fra forrige uke"],
    without: ["Without the recipe", "Uten oppskriften"], no_steps: ["Nothing is written about how to do it.", "Det står ikke noe om hvordan."], recipe_gone: ["The recipe could not be opened.", "Oppskriften kunne ikke åpnes."]
  });
  F.icons({ book: "M12 6.500C10 5 7 4.500 3.500 5v13c3.500-.5 6.500 0 8.500 1.500 2-1.500 5-2 8.500-1.500V5C17 4.500 14 5 12 6.500zM12 6.500v13", pot: "M5 10h14v7a3 3 0 01-3 3H8a3 3 0 01-3-3zM2.500 12H5M19 12h2.500M9 7c0-1.500 1-1.500 1-3M14 7c0-1.500 1-1.500 1-3", copy: "M8.500 8.500H20V20H8.500zM15.500 8.500V4H4v11.500h4.500" });
  function lines(v) { return (v || "").split("\n").map(function (x) { return x.trim(); }).filter(Boolean); }
  function low(s) { return (s || "").toLowerCase().trim(); }

  // ---- amounts: "2 dl milk" for more or fewer people ----

  var PARTS = { "¼": 0.25, "½": 0.5, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3 }, NUM = "(?:\\d+\\s+\\d+\\/\\d+|\\d+\\s*[¼½¾⅓⅔]|\\d+\\/\\d+|\\d+(?:[.,]\\d+)?|[¼½¾⅓⅔])";
  var FIRST = new RegExp("^((?:ca\\.?|about|approx\\.?|omtrent)\\s+)?(" + NUM + ")(?:(\\s*[-–]\\s*)(" + NUM + "))?(?![\\d%.,\\/])(?!\\s*%)", "i");
  function value(s) {
    var m;
    if ((m = /^(\d+)\s+(\d+)\/(\d+)$/.exec(s))) return +m[1] + (+m[3] ? m[2] / m[3] : 0);
    if ((m = /^(\d+)\s*([¼½¾⅓⅔])$/.exec(s))) return +m[1] + PARTS[m[2]];
    if ((m = /^(\d+)\/(\d+)$/.exec(s))) return +m[2] ? m[1] / m[2] : 0;
    return PARTS[s] || +s.replace(",", ".");
  }
  function written(x) { // as a cook would say it: ½, 1 ¾, 12, 350
    var n = Math.floor(x), best = "", off = 1, k;
    if (x >= 100) return "" + Math.round(x / 5) * 5;
    if (x >= 20) return "" + Math.round(x);
    if (x < 0.2) return ("" + +x.toPrecision(1)).replace(".", F.lang === "nb" ? "," : ".");
    for (k in PARTS) if (Math.abs(x - n - PARTS[k]) < off) { off = Math.abs(x - n - PARTS[k]); best = k; }
    if (x - n < off) { off = x - n; best = ""; }
    if (n + 1 - x < off) { n++; best = ""; }
    return best ? (n ? n + " " : "") + best : "" + n;
  }
  F.scale = function (text, by) {
    if (!(by > 0) || Math.abs(by - 1) < 0.001) return text;
    var m = FIRST.exec(text);
    if (!m || !value(m[2])) return text;
    return (m[1] || "") + written(value(m[2]) * by) + (m[4] ? m[3] + written(value(m[4]) * by) : "") + text.slice(m[0].length);
  };

  // ---- what was before: offered while somebody types, kept on this screen, nothing to set up ----

  F.before = (function () {
    var KEY = "family.bought", got = F.saved(KEY) || {}, seeded = false, dinners = null, asked = "";
    function note(text, key, list) {
      var k = low(text), r = got[k];
      if (!k || k.length > 60) return false;
      if (r && r.i === key) return false;
      got[k] = { t: text, n: (r ? r.n : 0) + 1, i: key, l: list || (r && r.l) || "", at: F.view.today };
      return true;
    }
    function keep() {
      var ks = Object.keys(got);
      if (ks.length > 400) ks.sort(function (a, b) { return got[a].at < got[b].at ? -1 : 1; }).slice(0, ks.length - 400).forEach(function (k) { delete got[k]; });
      F.save(KEY, got);
    }
    function learn(lists) {
      var changed = false;
      lists.forEach(function (l) { (l.items || []).forEach(function (it) { if (note(it.text, it.key, l.key)) changed = true; }); });
      if (changed) keep();
    }
    function seed(done) { // a new phone knows nothing yet: the history does
      if (seeded) return;
      seeded = true;
      F.request("GET", "/history?limit=200", null, function (status, r) {
        if (status !== 200 || !r || !r.entries) return;
        var new_ = false;
        r.entries.forEach(function (e) { if (e.coll === "items" && e.title && window.Shelves && Shelves.of(e.title) && !got[low(e.title)] && note(e.title, e.key, "")) new_ = true; });
        if (new_) { keep(); done(); }
      });
    }
    /* Under the box: what begins like this; with nothing typed yet, what is bought most. */
    function offer(box, input, l, put) {
      if (document.activeElement !== input) return;
      seed(function () { offer(box, input, l, put); });
      var v = low(input.value), here = {}, hits;
      (l.items || []).forEach(function (it) { if (!it.done) here[low(it.text)] = 1; });
      hits = Object.keys(got).filter(function (k) {
        var r = got[k];
        return !here[k] && k !== v && (r.l === l.key || !r.l) && (v ? k.indexOf(v) === 0 || k.indexOf(" " + v) > 0 : r.n > 1);
      }).sort(function (a, b) { return (v ? (b.indexOf(v) === 0) - (a.indexOf(v) === 0) : 0) || got[b].n - got[a].n || (a < b ? -1 : 1); }).slice(0, 6);
      box.innerHTML = "";
      hits.forEach(function (k) {
        box.appendChild(h("button.chip.dayc", { "data-nav": "1", onmousedown: function (e) { e.preventDefault(); }, onclick: function () { put(got[k].t); } }, got[k].t));
      });
    }
    function meals(done) { // two months back, once a day
      if (dinners && asked === F.view.today) return done(dinners);
      var to = F.view.today, day = to;
      F.request("GET", "/view?from=" + F.add(to, -61) + "&to=" + to, null, function (status, v) {
        if (status !== 200 || !v) return done(dinners || {});
        var by = {}, d;
        for (d in v.meals || {}) if (v.meals[d].title) {
          var m = v.meals[d], k = low(m.title), was = by[k];
          if (!was) by[k] = { title: m.title, n: 1, last: d, shopping: m.shopping || [], recipe: m.recipe || "" };
          else { was.n++; if (d > was.last) { was.last = d; was.title = m.title; if (m.recipe) was.recipe = m.recipe; if ((m.shopping || []).length) was.shopping = m.shopping; } }
        }
        dinners = by;
        asked = day;
        done(by);
      });
    }
    return { learn: learn, offer: offer, meals: meals };
  })();

  // ---- the week's dinners ----

  F.dinners = function () {
    var i, d, rows = [], from = F.window.from, empty = false, known = F.offline || !F.knows || F.knows(from) && F.knows(F.add(from, 6)), meals = F.view.meals || {}, today = F.view.today;
    for (i = 0; i < 7; i++) {
      d = F.add(from, i);
      if (known && d >= today && !(meals[d] && meals[d].title)) empty = true;
      rows.push(row(d, meals[d]));
    }
    function row(d, m) {
      return h("div.dinner" + (d === today ? ".today" : ""), null,
        h("button.dinnermain", { "data-nav": "1", onclick: function () { F.editMeal(d); } },
          h("span.d", null, h("b", null, +d.slice(8, 10) + ""), F.dayShort(d)),
          h("span.m", null, m && m.title ? m.title : h("em", null, known ? t("no_dinner") : ""), m && m.notes ? h("small", null, m.notes) : null)),
        m && m.recipe ? h("button.act.cookit", { "data-nav": "1", "aria-label": t("cook") + ": " + m.title, onclick: function () { F.openRecipe(m.recipe); } }, icon("pot"), h("span", null, t("cook"))) : null);
    }
    return h("div.page", null, h("div.scroll.dinners", { "data-scroll": "dinners" }, rows), h("div.foot", null, F.btn("recipes", "book", function () { F.recipes(); }), empty ? F.btn("copy_week", "copy", copyWeek) : null));
  };
  function copyWeek() {
    var from = F.window.from;
    F.request("GET", "/view?from=" + F.add(from, -7) + "&to=" + from, null, function (status, v) {
      if (status !== 200 || !v) return F.toast(t("no_server"));
      var ops = [], i, d, m, now = F.view.meals || {};
      for (i = 0; i < 7; i++) {
        d = F.add(from, i);
        m = (v.meals || {})[F.add(d, -7)];
        if (m && m.title && d >= F.view.today && !(now[d] && now[d].title)) ops.push({ coll: "meals", key: d, set: { title: m.title, notes: m.notes || "", shopping: m.shopping || [], recipe: m.recipe || "" } });
      }
      if (!ops.length) return F.toast(t("none_last"));
      F.ops(ops);
      F.toast(ops.length === 1 ? t("copied_one") : t("copied_n", { n: ops.length }), function () { F.ops(ops.map(function (o) { return { coll: "meals", key: o.key, "delete": true }; })); });
    });
  }

  F.editMeal = function (d, seed) {
    var m = seed || (F.view.meals || {})[d] || {}, recipe = m.recipe || "", known = F.view.recipes || [];
    var title = form.text(m.title, { id: "meal", maxlength: Limits.of("meals", "title") }), notes = form.text(m.notes, { maxlength: Limits.of("meals", "notes") }), shop = h("textarea", { rows: 4, "data-nav": "1", value: (m.shopping || []).join("\n") }), offers = h("div.offers.tall"), linked = h("div.linked"), earlier = null;
    function name(k) { var r = known.filter(function (x) { return x.key === k; })[0]; return r && r.title; }
    function link() {
      linked.innerHTML = "";
      if (!recipe) return;
      linked.appendChild(h("button.act.main", { "data-nav": "1", onclick: function () { F.openRecipe(recipe); } }, icon("pot"), t("cook")));
      linked.appendChild(h("button.act", { "data-nav": "1", onclick: function () { recipe = ""; link(); } }, icon("x"), t("without")));
    }
    function use(x) {
      title.value = x.title;
      recipe = x.recipe || "";
      if (x.shopping && x.shopping.length) shop.value = x.shopping.join("\n");
      else if (recipe) F.request("GET", "/recipes/" + recipe, null, function (status, r) { if (status === 200 && r && !lines(shop.value).length) shop.value = (r.ingredients || []).join("\n"); });
      offers.innerHTML = "";
      link();
      title.focus();
    }
    function offer() {
      var v = low(title.value), hits = [], k, seen = {}, was = earlier || {}, soon = F.add(F.view.today, -8);
      offers.innerHTML = "";
      if (v && v === low(m.title)) return;
      known.forEach(function (r) { var o = was[low(r.title)]; if (v ? fits(low(r.title), v) : false) { hits.push({ title: r.title, recipe: r.key, last: o && o.last, n: 99 }); seen[low(r.title)] = 1; } });
      for (k in was) if (!seen[k] && (v ? fits(k, v) && k !== v : was[k].last < soon)) hits.push(was[k]);
      hits.sort(function (a, b) { return b.n - a.n || ((a.last || "") < (b.last || "") ? -1 : 1); });
      if (!v && hits.length) offers.appendChild(h("small.hint", null, t("earlier")));
      hits.slice(0, 5).forEach(function (x) {
        offers.appendChild(h("button.row.offer", { "data-nav": "1", onmousedown: function (e) { e.preventDefault(); }, onclick: function () { use(x); } }, icon(x.recipe ? "book" : "dinners"), h("span", null, x.title), x.last ? h("small", null, t("eaten", { d: F.dueWord(x.last) })) : null));
      });
    }
    function fits(k, v) { return k.indexOf(v) === 0 || k.indexOf(" " + v) > 0; }
    function store() {
      var empty = !title.value.trim() && !lines(shop.value).length && !notes.value.trim(), set = { title: title.value.trim(), notes: notes.value.trim(), shopping: lines(shop.value) };
      if (recipe || m.recipe) set.recipe = title.value.trim() ? recipe : "";
      if (F.send([empty ? { coll: "meals", key: d, "delete": true } : { coll: "meals", key: d, set: set }], s)) s.close();
    }
    var fresh = !m.title, s = F.sheet(t("dinner") + ", " + F.long(d), [form.field(t("what"), title), offers, linked, form.field(t("shopping_for"), shop),
      (F.view.lists || []).length ? h("button.act.flat", { "data-nav": "1", onclick: function () { F.toBuy(lines(shop.value)); } }, icon("lists"), t("to_buy")) : null, form.field(t("notes"), notes)],
    [m.title && !seed ? form.kill(function () {
      F.ops([{ coll: "meals", key: d, "delete": true }]);
      s.close();
      F.toast(t("deleted", { t: m.title }), function () { F.ops([{ coll: "meals", key: d, set: { title: m.title, notes: m.notes || "", shopping: m.shopping || [], recipe: m.recipe || "" } }]); });
    }) : null, form.save(store)], { focus: fresh || F.S.screen !== "phone" ? "#meal" : null });
    if (recipe && !name(recipe) && known.length) recipe = ""; // the recipe is gone
    link();
    title.oninput = offer;
    title.onkeydown = function (e) { if (e.keyCode === 13) store(); };
    F.before.meals(function (by) { earlier = by; if (fresh && !title.value) offer(); });
  };

  // ---- on the shopping list: what is in the cupboard already can be left out ----

  var STAPLE = /^(salt|pepper|vann|water|salt (og|and) pepper|litt salt|a pinch of salt)$/i;
  F.toBuy = function (texts) {
    var all = F.view.lists || [], kept = F.saved("family.tobuy"), l = all.filter(function (x) { return x.key === kept; })[0] || all[0], on, rows, box = h("div"), go;
    if (!l || !texts.length) return;
    on = texts.map(function (x) { return !STAPLE.test(x.trim()); });
    go = h("button.act.main", { "data-nav": "1", onclick: function () {
      var have = here(), add = texts.filter(function (x, i) { return on[i] && !have[low(x)]; }), ops = add.map(function (x, i) { return { coll: "items", key: F.id(), set: { list: l.key, text: x, done: false, order: F.epoch() + i } }; });
      F.save("family.tobuy", l.key);
      if (ops.length) F.ops(ops);
      s.close();
      F.toast(t("on_list", { n: add.length, list: l.title }), ops.length ? function () { F.ops(ops.map(function (o) { return { coll: "items", key: o.key, "delete": true }; })); } : null);
    } });
    function here() { var o = {}; (l.items || []).forEach(function (i) { if (!i.done) o[low(i.text)] = 1; }); return o; }
    function draw() {
      var have = here(), n = 0;
      rows = texts.map(function (x, i) {
        var there = have[low(x)], yes = on[i] && !there;
        if (yes) n++;
        return h("button.item" + (yes ? "" : ".leave"), { "data-nav": "1", disabled: !!there, "aria-pressed": yes ? "true" : "false", onclick: function () { on[i] = !on[i]; draw(); box.querySelectorAll("button.item")[i].focus(); } }, h("span.box", null, icon("tick")), h("span", null, x, there ? h("small", null, t("already")) : null));
      });
      box.innerHTML = "";
      if (all.length > 1) box.appendChild(h("div.pick", null, all.map(function (x) { return h("button.chip.dayc", { "data-nav": "1", "aria-pressed": x === l ? "true" : "false", onclick: function () { l = x; draw(); } }, x.title); })));
      rows.forEach(function (r) { box.appendChild(r); });
      go.textContent = t("put_n", { n: n });
      go.disabled = !n;
    }
    draw();
    var s = F.sheet(t("need_what"), [h("div.tobuy", null, box)], [go]);
  };

  // ---- the recipes ----

  F.recipes = function () {
    var all = (F.view.recipes || []).slice().sort(function (a, b) { return low(a.title) < low(b.title) ? -1 : 1; }), box = h("div.recipes"), find = form.text("", { placeholder: t("find_recipe"), "aria-label": t("find_recipe") });
    function draw() {
      var v = low(find.value), some = all.filter(function (r) { return low(r.title).indexOf(v) >= 0; });
      box.innerHTML = "";
      some.forEach(function (r) { box.appendChild(h("button.row", { "data-nav": "1", onclick: function () { s.close(); F.openRecipe(r.key); } }, icon("book"), h("span", null, r.title), icon("right"))); });
      if (!some.length) box.appendChild(h("p.nothing", null, t(all.length ? "none_found" : "no_recipes")));
    }
    find.oninput = draw;
    draw();
    var s = F.sheet(t("recipes"), [all.length > 7 ? find : null, box], [h("button.act.main", { "data-nav": "1", onclick: function () { s.close(); F.editRecipe(null); } }, icon("plus"), t("new_recipe"))]);
  };

  F.editRecipe = function (r, seed) {
    var x = r || seed || {}, name = form.text(x.title, { id: "recipe", maxlength: Limits.of("recipes", "title") }), n = form.text(x.servings || 4, { type: "number", min: 1, max: 1000 }), what = h("textarea", { rows: 7, "data-nav": "1", value: (x.ingredients || []).join("\n") }), how = h("textarea", { rows: 8, "data-nav": "1", value: x.steps || "" }), link = form.text(x.link, { type: "url", maxlength: Limits.of("recipes", "link"), placeholder: "https://" }), wrong = h("p.wrong", { role: "alert" });
    var s = F.sheet(t(r ? "edit_recipe" : "new_recipe"), [h("div.two.first3", null, form.field(t("what"), name), form.field(t("servings"), n)), h("div.two.stackable", null, form.field(t("ingredients_help"), what), form.field(t("steps_help"), how)), form.field(t("r_link"), link), wrong], [
      r ? form.kill(function () {
        F.ops([{ coll: "recipes", key: r.key, "delete": true }]);
        s.close();
        F.toast(t("deleted", { t: r.title }), function () { F.ops([{ coll: "recipes", key: r.key, set: { title: r.title } }]); });
      }) : null,
      form.save(function () {
        var url = link.value.trim(), key = r ? r.key : F.id(), set;
        if (!name.value.trim()) { wrong.textContent = t("title_needed"); return name.focus(); }
        if (url && !/^https?:\/\/[^\s]+$/i.test(url)) { wrong.textContent = t("bad_link"); return link.focus(); }
        set = { title: name.value.trim(), servings: Math.max(1, Math.min(1000, Math.round(+n.value) || 4)), ingredients: lines(what.value), steps: how.value.trim(), link: url };
        if (!F.send([{ coll: "recipes", key: key, set: set }], s)) return;
        s.close();
        set.key = key;
        F.save("family.recipe", keepLast(set)); // to cook from while the server is away
        cook(set, set.servings);
      })], { wide: true, focus: r ? null : "#recipe" });
  };

  /* A phone or a wall that goes dark with dough on one's hands is no use. A page from a home server may not ask for the screen to stay on
     (that needs https), but a picture that moves over the whole page does the same. */
  function awake() {
    var lock = null, v = null, c, timer, over = false;
    if (navigator.wakeLock && window.isSecureContext) {
      var ask = function () { if (!over && !document.hidden) navigator.wakeLock.request("screen").then(function (l) { if (over) l.release(); else lock = l; })["catch"](function () { /* low battery */ }); };
      ask();
      document.addEventListener("visibilitychange", ask);
      return function () { over = true; document.removeEventListener("visibilitychange", ask); if (lock) lock.release(); };
    }
    c = h("canvas", { width: 16, height: 16 });
    if (!c.captureStream) return function () {};
    v = h("video.awake", { muted: true, playsinline: true, "aria-hidden": "true" });
    v.muted = true;
    timer = setInterval(function () { var g = c.getContext("2d"); g.fillStyle = Date.now() % 2 ? "#000" : "#111"; g.fillRect(0, 0, 16, 16); }, 1000);
    c.getContext("2d").fillRect(0, 0, 16, 16);
    v.srcObject = c.captureStream(1);
    document.body.appendChild(v);
    var p = v.play();
    if (p && p["catch"]) p["catch"](function () { /* the screen goes dark as it always did */ });
    return function () { clearInterval(timer); v.srcObject = null; if (v.parentNode) v.parentNode.removeChild(v); };
  }

  F.openRecipe = function (key) {
    F.request("GET", "/recipes/" + encodeURIComponent(key), null, function (status, r) {
      var own = F.pending("recipes", key), k;
      if (status !== 200 || !r) r = (F.saved("family.recipe") || []).filter(function (x) { return x.key === key; })[0] || (own && own.title ? {} : null); // the server is away: the last ones are here
      if (status === 404 && !own) r = null;
      if (r) for (k in own) r[k] = own[k];
      if (r && status === 200) { r.key = r.key || key; F.save("family.recipe", keepLast(r)); }
      if (r) r.key = key;
      if (r) cook(r, r.servings || 0);
      else F.toast(t(status === 404 ? "recipe_gone" : "no_server"));
    });
  };
  function keepLast(r) { return [r].concat((F.saved("family.recipe") || []).filter(function (x) { return x.key !== r.key; })).slice(0, 20); }

  /* Large, for a phone against the flour bag or the wall across the kitchen. A tap strikes off what is done. */
  function cook(r, n) {
    var base = r.servings || 0, now = n || base, by = 1, list = h("ul.need"), count = h("b", null, "" + now), sleep = awake(), steps = lines(r.steps);
    function draw() {
      by = base ? now / base : 1;
      count.textContent = now;
      var was = Array.prototype.map.call(list.children, function (li) { return li.firstChild.getAttribute("aria-pressed"); });
      list.innerHTML = "";
      (r.ingredients || []).forEach(function (x, i) { list.appendChild(h("li", null, strike("button", F.scale(x, by), was[i]))); });
    }
    function strike(tag, content, on) {
      var b = h(tag, { "data-nav": "1", "aria-pressed": on || "false", onclick: function () { b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") === "true" ? "false" : "true"); } }, content);
      return b;
    }
    function step(by) { now = Math.max(1, Math.min(1000, now + by)); draw(); }
    draw();
    var s = F.sheet(r.title, [h("div.cook", null,
      h("section.cookneed", null, h("h3", null, t("ingredients")),
        base ? h("div.stepper", null, h("button.round", { "data-nav": "1", "aria-label": t("fewer"), onclick: function () { step(-1); } }, "−"), h("span", null, count, " " + t("servings").toLowerCase()), h("button.round", { "data-nav": "1", "aria-label": t("more_servings"), onclick: function () { step(1); } }, icon("plus"))) : null,
        list),
      h("section.cooksteps", null, h("h3", null, t("steps")), steps.length ? h("ol", null, steps.map(function (x, i) { return h("li", null, strike("button.cookstep", [h("i", null, "" + (i + 1)), h("span", null, x.replace(/^\d+[.)]\s+/, ""))])); })) : h("p.nothing", null, t("no_steps")),
        r.link && /^https?:/i.test(r.link) ? h("a.act", { "data-nav": "1", href: r.link, target: "_blank", rel: "noopener noreferrer" }, t("open_link")) : null))],
    [h("button.act", { "data-nav": "1", onclick: function () { s.close(); F.editRecipe(r); }, "aria-label": t("edit_recipe") }, t("edit_item")),
      (F.view.lists || []).length && (r.ingredients || []).length ? h("button.act", { "data-nav": "1", onclick: function () { F.toBuy(r.ingredients.map(function (x) { return F.scale(x, by); })); } }, icon("lists"), t("to_buy")) : null,
      h("button.act.main", { "data-nav": "1", onclick: function () { evening(r, by, s); } }, icon("dinners"), t("for_dinner"))], { full: true, onclose: sleep });
  }

  function evening(r, by, cooking) {
    var from = F.view.today, box = h("div"), s;
    function draw(meals) {
      var i, d;
      box.innerHTML = "";
      for (i = 0; i < 8; i++) {
        d = F.add(from, i);
        box.appendChild((function (d, m) {
          return h("button.row", { "data-nav": "1", onclick: function () {
            F.ops([{ coll: "meals", key: d, set: { title: r.title, recipe: r.key, shopping: (r.ingredients || []).map(function (x) { return F.scale(x, by).slice(0, Limits.of("meals", "shopping")); }) } }]);
            s.close();
            cooking.close();
            F.toast(t("chosen_for", { t: r.title, d: F.long(d) }), function () { F.ops([m ? { coll: "meals", key: d, set: { title: m.title || "", recipe: m.recipe || "", shopping: m.shopping || [], notes: m.notes || "" } } : { coll: "meals", key: d, "delete": true }]); });
          } }, h("span", null, i === 0 ? t("today") : F.long(d)), m && m.title ? h("small", null, m.title) : null);
        })(d, meals[d]));
      }
    }
    draw(F.view.meals || {});
    s = F.sheet(t("which_evening"), [box]);
    F.request("GET", "/view?from=" + from + "&to=" + F.add(from, 8), null, function (status, v) { if (status === 200 && v) { draw(v.meals || {}); var b = box.querySelector("button"); if (b && F.keys) b.focus(); } });
  }
})(Family);
