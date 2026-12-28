/* In a screen's frame on the demo page: the server is the page around it. */
var Family = window.Family || {};
(function () {
  var n = 0, asked = {};
  Family.screen = document.documentElement.getAttribute("data-screen");
  Family.request = function (method, path, body, done) { asked[++n] = done; parent.postMessage({ family: n, method: method, path: path, body: body }, "*"); };
  addEventListener("message", function (e) {
    if (e.source !== parent || !e.data || !asked[e.data.family]) return;
    var f = asked[e.data.family];
    delete asked[e.data.family];
    f(e.data.status, e.data.json);
  });
})();
/* "Try this note" on the page around: the screen reads it as if it had been photographed here. */
addEventListener("message", function (e) {
  if (e.source !== parent || !e.data || !e.data.note) return;
  Family.closeTop();
  Family.toast(Family.t("reading"));
  Family.request("POST", "/notes?lang=" + Family.lang, e.data.note, function (status, r) {
    if (status === 200) Family.checkNote(r.text, e.data.note, r.lines);
    else Family.toast(Family.t("note_failed"));
  });
});
