/* The family itself: people, calendars, screens and phones, and the first start. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, S = F.S;

  F.more = function () {
    var v = F.view, set = v.settings;
    return h("div.scroll", { "data-scroll": "more" }, h("div.settings", null, // the columns are as high as they need: only the outside scrolls
      h("section", null, h("h2", null, t("note")), h("p", null, t("note_help")), h("button.act.main", { "data-nav": "1", onclick: F.note }, icon("note"), t("take_photo"))),
      h("section", null, h("h2", null, t("phone")), h("p", null, t("phone_help")), h("button.act", { "data-nav": "1", onclick: F.phoneCode }, icon("phone"), t("phone"))),
      S.screen === "phone" && F.editMessage ? h("section", null, h("h2", null, t("messages")), h("p", null, t("msg_help")), h("button.act", { "data-nav": "1", onclick: function () { F.editMessage(null); } }, icon("message"), t("new_message"))) : null,
      h("section", null, h("h2", null, t("family")), v.people.map(function (p) {
        return h("button.row", { "data-nav": "1", onclick: function () { F.editPerson(p); } }, F.tag(p), h("span", null, p.name));
      }), h("button.act", { "data-nav": "1", onclick: function () { F.editPerson(null); } }, icon("plus"), t("new_person"))),
      h("section", null, h("h2", null, t("calendars")), v.accounts.length ? v.accounts.map(account) : h("p", null, t("none_linked")), F.feedRows(),
        F.connect ? h("button.act", { "data-nav": "1", onclick: function () { F.connect(); } }, icon("plus"), t("connect")) : null, h("button.act", { "data-nav": "1", onclick: function () { F.editFeed(null); } }, icon("link"), t("add_feed"))),
      F.daySettings(),
      h("section", null, h("h2", null, t("screens")), h("button.act", { "data-nav": "1", onclick: letIn }, icon("plus"), t("let_in")), h("button.act", { "data-nav": "1", onclick: devices }, t("screens"))),
      F.safety ? F.safety() : null,
      h("section", null, h("h2", null, t("language")), h("div.pick", null, [["en", "English"], ["nb", "Norsk"]].map(function (l) {
        return h("button.chip.dayc", { "data-nav": "1", "aria-pressed": set.lang === l[0] ? "true" : "false", onclick: function () {
          F.lang = l[0];
          F.view.settings.lang = l[0];
          F.ops([{ coll: "settings", key: "family", set: { lang: l[0] } }]);
        } }, l[1]);
      })))));
  };
  var SERVICE = { google: "Google", outlook: "Outlook", apple: "Apple", caldav: "CalDAV" };
  function clock(at) { return F.time(F.localOf(at * 1000)); }
  function account(a) {
    return h("button.row.account", { "data-nav": "1", onclick: function () { if (F.account) F.account(a); } },
      h("i.dot." + (a.state === "ok" ? "ok" : "bad")), h("span", null, a.name, h("small", null, (SERVICE[a.service] || a.service) + " · " + (a.state === "ok" ? t("synced") : a.state === "login" ? t("login_again") : t("trouble")) +
        (a.synced_at ? " · " + t("last_sync", { t: clock(a.synced_at) }) : "")), a.problem ? h("small.wrong", null, F.said(a)) : null));
  }
  F.phoneCode = function () {
    var box = h("div.qr");
    F.sheet(t("phone"), [h("p", null, t("phone_help")), box]);
    F.request("POST", "/join", { host: location.host }, function (status, r) {
      if (status !== 200 || !r) { box.textContent = t("no_server"); return; }
      var img = h("img", { alt: r.url || "" });
      img.src = r.qr; // a data: URI
      box.appendChild(img);
      if (r.url) box.appendChild(h("p.url", null, r.url));
    });
  };
  function letIn() {
    var code = h("input", { id: "code", "data-nav": "1", autocomplete: "off", autocapitalize: "characters", maxlength: 12 }), state = h("p.wrong", { role: "alert" });
    var s = F.sheet(t("let_in"), [h("label.field", null, h("span", null, t("code")), code), state], [h("button.act.main", { "data-nav": "1", onclick: function () {
      F.request("POST", "/let-in", { code: code.value.trim() }, function (status, r) { if (status === 200) { s.close(); F.toast(t("done")); } else state.textContent = F.said(r, "no_server"); });
    } }, t("let_in"))], { focus: "#code" });
  }
  function devices() {
    var box = h("div", null, t("loading")), s = F.sheet(t("screens"), [box]);
    F.request("GET", "/devices", null, function (status, r) {
      box.innerHTML = "";
      (r && r.devices || []).forEach(function (d) {
        box.appendChild(h("div.row", null, h("span", null, d.name ? F.device(d.name) : "?", d.me ? h("small", null, t("this_one")) : null), d.me ? null : h("button.act.kill", { "data-nav": "1", onclick: function () {
          F.request("DELETE", "/devices/" + encodeURIComponent(d.id), null, function () { s.close(); devices(); });
        } }, t("take_out"))));
      });
    });
  }

  // ---- the first start: names and colours, nothing else ----
  F.setup = function () {
    var app = document.getElementById("app"), rows = [], list = h("div.newpeople"), wrong = h("p.wrong", { role: "alert" }), go;
    function row(name) {
      var r = { color: F.COLORS[rows.length % F.COLORS.length], child: rows.length > 1 }, dot;
      r.input = h("input", { "data-nav": "1", placeholder: t("name"), "aria-label": t("name"), maxlength: 60, value: name || "", autocomplete: "off", id: "new" + rows.length });
      r.input.onkeydown = function (e) { if (e.keyCode === 13) { var i = rows.indexOf(r); if (i === rows.length - 1 && r.input.value.trim()) row().input.focus(); else if (rows[i + 1]) rows[i + 1].input.focus(); } };
      dot = h("button.swatch", { "data-nav": "1", style: "background:" + r.color, "aria-label": t("colour"), onclick: function () {
        r.color = F.COLORS[(F.COLORS.indexOf(r.color) + 1) % F.COLORS.length];
        dot.style.background = r.color;
      } });
      var kid = h("button.chip.dayc", { "data-nav": "1", "aria-pressed": r.child ? "true" : "false", "aria-label": t("child"), onclick: function () { r.child = !r.child; kid.setAttribute("aria-pressed", r.child ? "true" : "false"); } }, icon("star"));
      list.appendChild(h("div.newperson", null, dot, r.input, kid));
      rows.push(r);
      return r;
    }
    row(); row(); row();
    go = h("button.act.main", { "data-nav": "1", onclick: function () {
      var folk = rows.filter(function (r) { return r.input.value.trim(); }).map(function (r) { return { name: r.input.value.trim(), color: r.color, child: r.child }; });
      if (!folk.length) { rows[0].input.focus(); return; }
      go.disabled = true;
      var tz = "UTC";
      try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || tz; } catch (e) { /* the server has its own */ }
      F.request("POST", "/setup", { name: "", tz: tz, lang: F.lang, week_start: /^en-US/.test(navigator.language) ? 6 : 0, people: folk, device: S.screen }, function (status, r) {
        go.disabled = false;
        if (status === 200) F.boot();
        else wrong.textContent = F.said(r, "no_server");
      });
    } }, t("start"));
    app.className = "welcome";
    app.innerHTML = "";
    app.appendChild(h("div.first", null, h("h1", null, t("welcome")), h("p", null, t("welcome_text")), h("p.small", null, icon("star"), t("child")), list,
      h("button.act", { "data-nav": "1", onclick: function () { row().input.focus(); } }, icon("plus"), t("one_more")), wrong, go));
    rows[0].input.focus();
  };
  F.locked = function () {
    var app = document.getElementById("app"), code = h("strong.code", null, "·····"), state = h("p", { role: "status" });
    app.className = "welcome";
    app.innerHTML = "";
    app.appendChild(h("div.first", null, h("h1", null, t("locked")), h("p", null, t("locked_text")), code, state));
    function said(status, r) { state.textContent = status === 0 ? t("no_server") : status >= 400 && status !== 404 ? F.said(r, "no_server") + (status === 503 && r && (r.code === "damaged" || r.code === "empty") ? " " + t("ask_other") : "") : ""; }
    function ask() {
      F.request("POST", "/ask", { name: S.screen }, function (status, r) {
        said(status, r);
        if (status === 409) return F.boot(); // nobody has set the calendar up any more
        if (status !== 200 || !r) { code.textContent = "·····"; return setTimeout(ask, 10000); }
        code.textContent = r.ask;
        (function poll() {
          setTimeout(function () {
            F.request("GET", "/ask/" + r.ask, null, function (status, a) {
              said(status, a);
              if (status === 200 && a && a.known) return F.boot();
              if (status === 404 || status === 410 || status === 503) return ask(); // the code is worth nothing any more
              poll();
            });
          }, 3000);
        })();
      });
    }
    ask();
  };
})(Family);
