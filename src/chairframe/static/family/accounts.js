/* Connecting a calendar: pick the service, log in there, pick the calendar and whose it is. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon;
  F.words({
    c_apple: ["Apple (iCloud)", "Apple (iCloud)"], c_google: ["Google", "Google"], c_outlook: ["Outlook", "Outlook"], c_caldav: ["Another calendar server", "En annen kalendertjener"],
    not_ready: ["Not set up on this server yet", "Ikke satt opp på denne serveren ennå"],
    apple_1: ["Apple needs a password made for this calendar, not your usual one. Your usual password never goes in here.", "Apple krever et eget passord for denne kalenderen, ikke det vanlige. Det vanlige passordet skal aldri inn her."],
    apple_2: ["Open account.apple.com, choose Sign-In and Security, then App-Specific Passwords, and make one.", "Åpne account.apple.com, velg Pålogging og sikkerhet, så App-spesifikke passord, og lag ett."],
    apple_id: ["Apple Account (e-mail)", "Apple-konto (e-post)"], app_pass: ["The password you made there", "Passordet du laget der"], user: ["User name", "Brukernavn"], pass: ["Password", "Passord"], address: ["Address", "Adresse"],
    login: ["Log in", "Logg inn"], open_google: ["Log in at Google", "Logg inn hos Google"], google_1: ["You log in at Google. Then you come back here by yourself.", "Du logger inn hos Google, og kommer tilbake hit av deg selv."],
    google_paste: ["When the page says it cannot be reached, copy its address and paste it here.", "Når siden sier at den ikke kan nås, kopier adressen og lim den inn her."], ms_1: ["Open this page, and type the code:", "Åpne denne siden, og skriv koden:"], ms_wait: ["This page goes on by itself when you are done there.", "Denne siden går videre av seg selv når du er ferdig der."],
    copy: ["Copy the code", "Kopier koden"], copied: ["Copied", "Kopiert"], which_cal: ["Which calendar?", "Hvilken kalender?"], make_family: ["A new calendar called Family", "En ny kalender som heter Family"], read_only: ["can only be read", "kan bare leses"], whose: ["Whose is it? (nobody: the whole family's)", "Hvem sin er den? (ingen: hele familiens)"],
    mirror: ["Show the whole family calendar there too", "Vis hele familiekalenderen der også"], mirror_help: ["Then everything on the wall is in this calendar on the phone.", "Da er alt på veggen også i denne kalenderen på mobilen."], connect_it: ["Connect", "Koble til"], connected: ["Connected. The events are on their way.", "Koblet til. Avtalene er på vei."], disconnect: ["Disconnect", "Koble fra"], disconnect_help: ["The events stay in both places.", "Avtalene blir værende begge steder."],
    sync_now: ["Sync now", "Synkroniser nå"], asked: ["Asked for new events", "Spurte etter nye avtaler"], check_del: ["Delete them in both places", "Slett dem begge steder"], check_back: ["Keep them: put them back in both places", "Behold dem: legg dem tilbake begge steder"], failed: ["That did not work. Try again.", "Det virket ikke. Prøv igjen."], wait: ["One moment…", "Et øyeblikk…"]
  });
  function why(r) { return r && typeof r.detail === "string" ? r.detail : t("failed"); }
  function input(attrs) { attrs["data-nav"] = "1"; attrs.autocapitalize = "none"; attrs.spellcheck = "false"; return h("input", attrs); }
  function field(k, el) { return h("label.field", null, h("span", null, t(k)), el); }
  function main(k, f) { return h("button.act.main", { "data-nav": "1", onclick: f }, t(k)); }

  F.connect = function () {
    F.request("GET", "/accounts", null, function (status, r) {
      if (status !== 200 || !r) return F.toast(why(r));
      var s = F.sheet(t("connect"), ["google", "outlook", "apple", "caldav"].map(function (k) {
        var ready = r.services[k] && r.services[k].ready;
        return h("button.act.wide" + (ready ? "" : ".notyet"), { "data-nav": "1", disabled: !ready, onclick: function () { s.close(); open[k](r.services[k]); } }, h("span", null, t("c_" + k), ready ? null : h("small", null, t("not_ready"))));
      }));
    });
  };

  var open = {
    apple: function () { password("apple"); },
    caldav: function () { password("caldav"); },
    google: function (service) {
      var state = h("p.wrong", { role: "alert" }), back = input({ id: "pasted" }), go = h("a.act.main", { "data-nav": "1", rel: "noreferrer" }, t("wait")), s;
      s = F.sheet(t("c_google"), [h("p", null, t(service.paste ? "google_paste" : "google_1")), go, service.paste ? field("address", back) : null, state], service.paste ? [main("login", function () {
        F.request("POST", "/accounts/google/finish", { url: back.value }, function (status, r) { if (status === 200) { s.close(); choose(r); } else state.textContent = why(r); });
      })] : null);
      F.request("POST", "/accounts/google/start", { address: location.origin }, function (status, r) {
        if (status !== 200 || !/^https:\/\/accounts\.google\.com\//.test(r && r.url || "")) { state.textContent = why(r); return; }
        go.href = r.url;
        if (r.paste) go.target = "_blank";
        go.textContent = t("open_google");
      });
    },
    outlook: function () {
      var state = h("p.wrong", { role: "alert" }), code = h("strong.code", null, "·····"), link = h("a.act.main", { "data-nav": "1", target: "_blank", rel: "noreferrer" }, t("wait")), gone = false;
      var s = F.sheet(t("c_outlook"), [h("p", null, t("ms_1")), code, h("p", null, h("button.act", { "data-nav": "1", onclick: function () {
        if (navigator.clipboard) navigator.clipboard.writeText(code.textContent).then(function () { F.toast(t("copied")); }, function () { /* it can be typed */ });
      } }, t("copy")), link), h("p", null, t("ms_wait")), state], null, { keep: true, onclose: function () { gone = true; } });
      F.request("POST", "/accounts/outlook/start", {}, function (status, r) {
        if (status !== 200) { state.textContent = why(r); return; }
        code.textContent = r.code;
        if (/^https:\/\//.test(r.url)) { link.href = r.url; link.textContent = r.url.replace("https://", ""); }
        ask(r.interval);
        function ask(seconds) {
          setTimeout(function () {
            if (gone) return;
            F.request("POST", "/accounts/outlook/poll", { id: r.id }, function (status, a) {
              if (gone) return;
              if (status === 200 && a.wait) return ask(a.wait);
              if (status === 200) { s.close(); return choose(a); }
              if (status === 0 || status === 503) return ask(seconds);
              state.textContent = why(a);
            });
          }, seconds * 1000);
        }
      });
    }
  };

  function password(k) {
    var apple = k === "apple", url = input({ type: "url", value: "https://" }), user = input({ type: apple ? "email" : "text", autocomplete: "username", id: "dav-user" }), pass = input({ type: "password", autocomplete: "off" }), state = h("p.wrong", { role: "alert" }), go;
    go = main("login", function () {
      go.disabled = true;
      state.textContent = t("wait");
      var body = { user: user.value.trim(), password: pass.value.trim() };
      if (!apple) body.url = url.value.trim();
      F.request("POST", "/accounts/" + k, body, function (status, r) {
        go.disabled = false;
        if (status === 200) { pass.value = ""; s.close(); choose(r); } else state.textContent = why(r);
      });
    });
    var s = F.sheet(t("c_" + k), [apple ? h("p", null, t("apple_1")) : null, apple ? h("p", null, t("apple_2")) : field("address", url), field(apple ? "apple_id" : "user", user), field(apple ? "app_pass" : "pass", pass), state], [go], { keep: true, focus: apple ? "#dav-user" : null });
  }

  /* a: {login, calendars: [{id, name, color, writable}]} */
  function choose(a) {
    var id = "", who = "", mirror = true, state = h("p.wrong", { role: "alert" }), dav = /^(apple|caldav):/.test(a.login), own = a.calendars.filter(function (c) { return c.writable; })[0];
    id = own && !dav ? own.id : "";
    var list = h("div.choice", { role: "radiogroup", "aria-label": t("which_cal") }), people = h("div.pick"), sw;
    function draw() {
      list.innerHTML = "";
      (dav ? [{ id: "", name: t("make_family"), writable: true }] : []).concat(a.calendars).forEach(function (c) {
        list.appendChild(h("button.row", { "data-nav": "1", role: "radio", "aria-checked": c.id === id ? "true" : "false", onclick: function () { id = c.id; if (!c.writable) mirror = false; draw(); } }, h("i.radio"), h("span", null, c.name, c.writable ? null : h("small", null, t("read_only")))));
      });
      people.innerHTML = "";
      F.view.people.forEach(function (p) {
        people.appendChild(h("button.chip" + (who === p.key ? "" : ".hollow"), { "data-nav": "1", "aria-pressed": who === p.key ? "true" : "false", style: who === p.key ? "background:" + p.color : "border-color:" + p.color, onclick: function () { who = who === p.key ? "" : p.key; draw(); } }, p.name));
      });
      sw.setAttribute("aria-checked", mirror ? "true" : "false");
    }
    sw = h("button.switch", { "data-nav": "1", role: "switch", onclick: function () { mirror = !mirror; draw(); } }, h("span", null, t("mirror"), h("small", null, t("mirror_help"))), h("i"));
    draw();
    var go = main("connect_it", function () {
      go.disabled = true;
      F.request("POST", "/accounts/link", { login: a.login, calendar: id, person: who, mirror: mirror }, function (status, r) {
        go.disabled = false;
        if (status !== 200) { state.textContent = why(r); return; }
        s.close();
        F.toast(t("connected"));
        F.load();
      });
    });
    var s = F.sheet(t("which_cal"), [list, h("div.field", null, h("span", null, t("whose")), people), sw, state], [go], { keep: true });
  }

  F.account = function (a) {
    function send(method, path, body, said) { F.request(method, "/accounts/" + a.key + path, body, function (status, r) { s.close(); F.toast(status === 200 ? said : why(r)); F.load(); }); }
    var s = F.sheet(a.name, [a.problem ? h("p", null, a.problem) : null,
      a.state === "check" ? [h("button.act.wide", { "data-nav": "1", onclick: function () { send("POST", "/check", { answer: "restore" }, t("done")); } }, t("check_back")), h("button.act.wide.kill", { "data-nav": "1", onclick: function () { send("POST", "/check", { answer: "accept" }, t("done")); } }, t("check_del"))] : null,
      a.state === "login" ? h("button.act.wide", { "data-nav": "1", onclick: function () { s.close(); F.connect(); } }, t("login_again")) : null,
      h("button.act.wide", { "data-nav": "1", onclick: function () { send("POST", "/sync-now", {}, t("asked")); } }, icon("loop"), t("sync_now")),
      h("button.act.wide.kill", { "data-nav": "1", onclick: function () { send("DELETE", "", null, t("done")); } }, t("disconnect")), h("p", null, t("disconnect_help"))]);
  };

  /* Back from Google: /family#login=… */
  F.returned = function () {
    var m = /^#login(-failed)?=(.+)$/.exec(location.hash);
    if (!m) return;
    if (window.history.replaceState) history.replaceState(null, "", location.pathname + location.search);
    if (m[1]) return F.toast(decodeURIComponent(m[2]));
    F.request("POST", "/accounts/calendars", { login: decodeURIComponent(m[2]) }, function (status, r) { if (status === 200) choose(r); else F.toast(why(r)); });
  };
})(Family);
