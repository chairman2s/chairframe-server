/* Which screen this is, drawing it, and moving about with arrow keys. */
(function (F) {
  "use strict";
  var S = F.S, app = document.getElementById("app"), served = false, hidden = false, touched = F.mono(), today = "", again = null;

  function choose() {
    var m = /[?&]screen=(wall|phone|tv|eink)/.exec(location.search), kept = F.saved("family.screen"), ua = navigator.userAgent;
    if (m) { F.save("family.screen", m[1]); return m[1]; }
    if (kept) return kept;
    if (/\bTV\b|BRAVIA|AFT[A-Z]|Web0S|Tizen.*TV|CrKey/.test(ua)) return "tv";
    return Math.min(window.innerWidth, window.innerHeight) < 560 && window.innerWidth < 960 ? "phone" : "wall";
  }

  F.draw = function () {
    var v = F.view, scroll = {}, focus, at, act = document.activeElement, kids, i, typing = F.typing, val;
    if (v && F.busy) F.redrawSheets();
    if (!v || F.busy || hidden) return;
    F.typing = null;
    if (v.settings.lang && F.lang !== v.settings.lang || !F.saved("family.lang")) { F.lang = v.settings.lang || F.lang; F.save("family.lang", F.lang); }
    document.title = F.t("title");
    F.weekStartsOn = v.settings.week_start || 0;
    document.documentElement.lang = F.lang;
    if (!S.day) S.day = v.today;
    Array.prototype.forEach.call(app.querySelectorAll("[data-scroll]"), function (e) { scroll[e.getAttribute("data-scroll")] = e.scrollTop; });
    if (act && app.contains(act)) { at = act.getAttribute("data-k"); focus = Array.prototype.indexOf.call(app.querySelectorAll("[data-nav]"), act); if (act.tagName === "INPUT") { typing = typing || act.id; val = act.value; } }
    F.shade();
    kids = S.screen === "tv" ? F.drawTv() : S.screen === "eink" ? F.drawEink() : F.drawMain();
    app.className = S.screen + " tab-" + S.tab;
    app.innerHTML = "";
    for (i = 0; i < kids.length; i++) if (kids[i]) app.appendChild(kids[i]);
    Array.prototype.forEach.call(app.querySelectorAll("[data-scroll]"), function (e) { var y = scroll[e.getAttribute("data-scroll")]; if (y) e.scrollTop = y; });
    if (S.screen !== "tv" && S.screen !== "eink") F.fit();
    if (S.screen === "eink") F.fitInk();
    if (S.screen === "tv") F.fitTv();
    if (typing && (act = document.getElementById(typing))) { act.focus(); if (val && !act.value) act.value = val; }
    else if (at && (act = known(at))) act.focus();
    else if (S.screen !== "tv" && focus >= 0 && F.keys) { act = app.querySelectorAll("[data-nav]")[focus]; if (act) act.focus(); }
    else if (S.screen === "tv" && !(act && act.id !== "due" && act.parentNode && act.parentNode.className === "duerow")) { act = app.querySelector(".tvev:not(.gone)") || app.querySelector(".tvev") || app.querySelector("[data-nav]"); if (act) act.focus(); }
  };
  function known(k) { // the same thing after it was drawn again
    return Array.prototype.filter.call(app.querySelectorAll("[data-k]"), function (e) { return e.getAttribute("data-k") === k && e.offsetWidth; })[0];
  }

  F.onview = function (v) {
    if (!v) {
      if (F.view) return;
      var none = F.nothingYet(), said = none ? none.textContent : F.t("no_server");
      if (app.textContent !== said) { // else whoever is choosing there would lose the place
        app.className = none ? "welcome none" : "loading";
        app.innerHTML = "";
        app.appendChild(none || document.createTextNode(said));
      }
      clearTimeout(again);
      again = setTimeout(F.boot, 3000);
      return;
    }
    var first = !served;
    served = true;
    if (first) today = v.today;
    F.draw();
    F.arrive();
    F.dueTick();
    if (first) { F.toToday(); F.returned(); }
  };
  F.onlocked = function () { if (app.className !== "welcome") F.locked(); };

  F.boot = function () {
    F.request("GET", "/hello", null, function (status, r) {
      if (status === 200 && r && !r.set_up) return F.setup();
      if (status === 200 && r && !r.known) return F.locked();
      var today = r && r.today || F.day(F.nowLocal()), w;
      F.told(r, F.mono());
      if (r && r.week_start !== undefined) F.weekStartsOn = r.week_start;
      if (!S.day) S.day = today;
      w = F.range(S.day, today);
      F.load(w.from, w.to);
      F.start();
    });
  };

  // the clock between answers from the server; a new day turns the page by itself
  function tick() {
    if (!F.view || !served || hidden) return;
    var now = F.nowLocal(), e = document.getElementById("clock"), was = today, w;
    if (F.clock.jumped()) F.load(); // the device's clock was put right, or it slept: the server knows what time it is
    if (e) e.textContent = F.time(now);
    F.shade();
    F.dueTick();
    if (F.nowLine) F.nowLine(now);
    if (F.day(now) !== was && !F.busy) {
      today = F.day(now);
      if (S.day === was) S.day = today;
      F.render(); // the server may be away
      w = F.range(S.day, today);
      F.load(w.from, w.to);
    } else if (S.screen === "wall" && F.mono() - touched > 300000) { touched = F.mono(); home(); } // whoever looks up at the wall wants today
  }
  setInterval(tick, 10000);

  /* Back to today, and away with what is half open: but never with something somebody has written in. */
  function home() {
    var layer = document.getElementById("layer"), i;
    for (i = 0; i < layer.children.length; i++) if (layer.children[i].written) return;
    while (F.closeTop()) { /* the next one */ }
    if (!F.view || S.screen === "eink") return;
    if (S.filter || S.hit || S.tab !== "week" || S.day !== F.day(F.nowLocal()) || F.window.from > F.view.today || F.window.to <= F.view.today) {
      S.tab = "week";
      S.filter = S.hit = "";
      F.go(0);
    }
  }
  function writing(e) { // in a sheet: a field, or a choice between people, days or switches
    var x = e.target, chose = e.type !== "click";
    while (x && x.getAttribute && x.parentNode && x.parentNode.id !== "layer") { chose = chose || x.getAttribute("aria-pressed") || x.getAttribute("role") === "switch"; x = x.parentNode; }
    if (chose && x && x.parentNode && e.target.id !== "search" && e.target.id !== "place") x.written = true;
  }
  ["input", "change", "click"].forEach(function (k) { document.getElementById("layer").addEventListener(k, writing, true); });
  ["keydown", "mousedown", "touchstart"].forEach(function (k) { document.addEventListener(k, function () { touched = F.mono(); if (S.hit) S.hit = ""; }, true); });

  /* The player page has the calendar in a frame, and says when the photos cover it (docs/family-screens.md). */
  window.addEventListener("message", function (e) {
    if (e.origin !== location.origin || !e.data) return;
    if (e.data.chairframe === "hidden") hidden = true;
    else if (e.data.chairframe === "shown") {
      hidden = false;
      home();
      F.draw();
      tick();
    }
  });

  // ---- arrow keys and remotes: to the nearest thing in that direction ----
  function box(e) { return e.getBoundingClientRect(); }
  function nearest(code) {
    var root = document.getElementById("layer").lastChild || document.body, all = root.querySelectorAll("[data-nav]"), now = document.activeElement, a, i, b, best = null, low = 1e9, dx, dy, along, across, cost;
    if (!now || !root.contains(now)) return all[0];
    a = box(now);
    for (i = 0; i < all.length; i++) {
      if (all[i] === now || all[i].disabled) continue;
      b = box(all[i]);
      if (!b.width || !b.height) continue;
      dx = b.left > a.right - 2 ? b.left - a.right : b.right < a.left + 2 ? b.right - a.left : 0;
      dy = b.top > a.bottom - 2 ? b.top - a.bottom : b.bottom < a.top + 2 ? b.bottom - a.top : 0;
      along = code === 37 ? -dx : code === 39 ? dx : code === 38 ? -dy : dy;
      if (along <= 0 && !(along === 0 && beyond(code, a, b))) continue;
      across = code === 37 || code === 39 ? Math.abs(dy) + Math.abs((b.top + b.bottom) - (a.top + a.bottom)) / 20 : Math.abs(dx) + Math.abs(b.left - a.left) / 20;
      cost = along + across * 3;
      if (cost < low) { low = cost; best = all[i]; }
    }
    return best;
  }
  function beyond(code, a, b) { return code === 37 ? b.right <= a.left + 2 : code === 39 ? b.left >= a.right - 2 : code === 38 ? b.bottom <= a.top + 2 : b.top >= a.bottom - 2; }
  document.addEventListener("keydown", function (e) {
    var c = e.keyCode, tag = (e.target.tagName || ""), type = e.target.type, to;
    if (c === 27 || c === 461 || c === 10009 || (c === 8 && tag !== "INPUT" && tag !== "TEXTAREA")) { // Escape, or Back on a TV
      if (F.closeTop()) e.preventDefault();
      else if (S.screen !== "tv" && S.tab !== "week") { e.preventDefault(); F.tab("week"); }
      else if (S.screen !== "tv" && S.day !== F.view.today) { e.preventDefault(); F.go(0); }
      return;
    }
    if (c === 13 && e.repeat && tag === "BUTTON") return e.preventDefault(); // OK held down is one press
    if (c < 37 || c > 40) return;
    if (tag === "SELECT" || tag === "TEXTAREA") return;
    if (tag === "INPUT" && (type === "date" || type === "time" || type === "number" || c === 37 || c === 39)) return;
    F.keys = true;
    document.body.className = "keys";
    if (S.screen === "tv" && F.tvKey(c)) { e.preventDefault(); return; }
    to = nearest(c);
    if (to) { e.preventDefault(); to.focus(); if (to.scrollIntoView) to.scrollIntoView({ block: "nearest", inline: "nearest" }); }
  });
  document.addEventListener("touchstart", function () { F.keys = false; document.body.className = ""; }, { passive: true });
  document.addEventListener("mousedown", function () { F.keys = false; document.body.className = ""; });
  var wide = 0;
  window.addEventListener("resize", function () { clearTimeout(wide); wide = setTimeout(F.draw, 150); });

  S.screen = F.screen || choose();
  document.documentElement.classList.add("on-" + S.screen);
  S.view = F.saved("family.look") || "week";
  F.shade();
  app.className = "loading";
  app.textContent = F.t("loading");
  F.boot();
})(Family);
