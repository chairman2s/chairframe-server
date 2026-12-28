/* Messages on the wall: a few words to the others, above the week, gone by themselves after some days. */
(function (F) {
  "use strict";
  var h = F.h, t = F.t, icon = F.icon, form = F.form, MAX = 280;
  F.words({
    message: ["Message", "Beskjed"], new_message: ["Write a message", "Skriv en beskjed"], messages: ["Messages", "Beskjeder"], msg_help: ["It stands above the week on every screen.", "Den står over uka på alle skjermene."],
    msg_from: ["From", "Fra"], show_until: ["Show until", "Vis til og med"], take_down: ["Take down", "Ta ned"], taken_down: ["Taken down", "Tatt ned"], put_up: ["Put it up", "Heng opp"], change: ["Change", "Endre"], three_days: ["3 days", "3 dager"], a_week: ["A week", "En uke"], a_month: ["A month", "En måned"],
    until_day: ["Until {d}", "Til og med {d}"], chars_left: ["{n} characters left", "{n} tegn igjen"]
  });
  F.icons({ message: "M4 5h16v11.500h-9.500L6 20.500v-4H4zM8.500 9.500h7M8.500 12.500h4.500" });
  function current() { var d = F.view.today; return (F.view.messages || []).filter(function (m) { return m.text && (!m.until || m.until >= d); }); }

  /* On the TV: one line each, to open and read. */
  F.tvBoard = function () {
    var all = current(), some = all.length > 2 ? all.slice(0, 1) : all;
    if (!all.length) return null;
    return h("div.tvmsgs", { role: "region", "aria-label": t("messages") }, some.map(function (m) {
      var p = m.person && F.person(m.person);
      return h("button.tvmsg", { "data-nav": "1", "data-k": "m:" + m.key, onclick: function () { F.openMessage(m); } }, p ? F.tag(p) : icon("message"), h("span", null, m.text));
    }), all.length > some.length ? h("button.tvmsg.few", { "data-nav": "1", "data-k": "messages", onclick: function () { F.allMessages(); } }, t("n_more", { n: all.length - 1 })) : null);
  };

  /* Above the week. Nothing written: nothing there. */
  F.board = function () {
    var all = current(), phone = F.S.screen === "phone", show = phone ? 1 : 3, some = all.length > show ? all.slice(0, phone ? 1 : 2) : all;
    if (!all.length) return null;
    return h("div.board", { role: "region", "aria-label": t("messages") }, some.map(function (m) {
      var p = m.person && F.person(m.person);
      return h("button.msg", { "data-nav": "1", onclick: function () { F.openMessage(m); } }, p ? F.tag(p) : icon("message"), h("span", null, m.text));
    }), all.length > some.length ? h("button.msg.moremsg", { "data-nav": "1", onclick: function () { F.allMessages(); }, "aria-label": t("messages") }, phone ? "+" + (all.length - 1) : t("n_more", { n: all.length - some.length })) : null,
    h("button.round", { "data-nav": "1", "aria-label": t("new_message"), onclick: function () { F.editMessage(null); } }, icon("plus")));
  };
  /* In the header, one tap from the week, while the board is empty. */
  F.messageButton = function () {
    if (current().length) return null;
    return h("button.round.msgbtn", { "data-nav": "1", "aria-label": t("new_message"), title: t("new_message"), onclick: function () { F.editMessage(null); } }, icon("message"));
  };

  F.allMessages = function () {
    var s = F.sheet(t("messages"), current().map(function (m) {
      var p = m.person && F.person(m.person);
      return h("button.row.msgrow", { "data-nav": "1", onclick: function () { s.close(); F.openMessage(m); } }, p ? F.tag(p) : icon("message"), h("span", null, m.text));
    }), F.S.screen === "tv" ? null : [h("button.act.main", { "data-nav": "1", onclick: function () { s.close(); F.editMessage(null); } }, icon("plus"), t("new_message"))]);
  };
  F.openMessage = function (m) {
    var p = m.person && F.person(m.person);
    if (F.S.screen === "tv") return F.sheet(p ? p.name : t("message"), [h("p.msgtext", null, m.text)], [h("button.act.main", { "data-nav": "1", onclick: function () { F.closeTop(); } }, t("close"))], { focus: ".sheetfoot .main" });
    var s = F.sheet(p ? p.name : t("message"), [h("p.msgtext", null, m.text), m.until ? h("p", null, t("until_day", { d: F.lang === "nb" ? F.long(m.until).toLowerCase() : F.long(m.until) })) : null], [
      h("button.act.atleft", { "data-nav": "1", onclick: function () { s.close(); F.editMessage(m); } }, t("change")),
      h("button.act.main", { "data-nav": "1", onclick: function () {
        s.close();
        F.ops([{ coll: "messages", key: m.key, "delete": true }]);
        F.toast(t("taken_down"), function () { F.ops([{ coll: "messages", key: m.key, set: { text: m.text, person: m.person || "", until: m.until || "" } }]); });
      } }, t("take_down"))]);
  };
  F.editMessage = function (m) {
    var today = F.view.today, kept = F.saved("family.me"), who = m ? (m.person ? [m.person] : []) : F.S.screen === "phone" && kept && F.person(kept) ? [kept] : [], box = h("textarea", { rows: 4, "data-nav": "1", maxlength: MAX, id: "message", value: m ? m.text : "" }), left = h("small.hint", { role: "status" });
    var until = form.text(m && m.until || F.add(today, 7), { type: "date", min: today });
    box.oninput = function () { var n = MAX - box.value.length; left.textContent = n < 60 ? t("chars_left", { n: n }) : ""; };
    var s = F.sheet(t(m ? "message" : "new_message"), [m ? null : h("p", null, t("msg_help")), h("div.field", null, box, left), h("div.field", null, h("span", null, t("msg_from")), form.picker(who, false)), form.field(t("show_until"), until),
      h("div.pick", null, [["today", 0], ["three_days", 3], ["a_week", 7], ["a_month", 30]].map(function (x) { return h("button.chip.dayc", { "data-nav": "1", onclick: function () { until.value = F.add(today, x[1]); } }, t(x[0])); }))],
    [h("button.act.main", { "data-nav": "1", onclick: function () {
      var text = box.value.trim(), day = F.view.today;
      if (!text) return box.focus();
      if (F.S.screen === "phone") F.save("family.me", who[0] || "");
      F.ops([{ coll: "messages", key: m ? m.key : F.id(), set: { text: text, person: who[0] || "", until: until.value && until.value >= day ? until.value : F.add(day, 7) } }]);
      s.close();
    } }, t(m ? "save" : "put_up"))], { focus: "#message" });
  };
})(Family);
