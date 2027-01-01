// ChairFrame on a Samsung TV: the server's player page (/play) full screen, as a device of its own (docs/tv.md).
(function () {
  "use strict";
  var S = CHAIRFRAME, play = document.getElementById("play"), away = document.getElementById("away");
  var who = "device=" + encodeURIComponent(S.device) + "&name=" + encodeURIComponent(S.name);
  var CHECK_MS = 30000;
  document.getElementById("where").textContent = S.server;

  // the TV's own screensaver would cover the pictures. Once is not enough: it comes back after a while
  function noSaver() {
    try {
      webapis.appcommon.setScreenSaver(webapis.appcommon.AppCommonScreenSaverState.SCREEN_SAVER_OFF);
    } catch (e) { /* not a Samsung TV: a browser while testing */ }
  }
  noSaver();
  setInterval(noSaver, 60000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) noSaver(); });

  // a still picture for minutes is what an OLED panel guards against: the whole page drifts, too slowly to see
  var DRIFT_MS = 120000, at = 0, spots = [[0, 0], [-12, -8], [10, -12], [12, 9], [-9, 11]];
  function drift() {
    at = (at + 1) % spots.length;
    play.style.transform = "scale(1.02) translate(" + spots[at][0] + "px," + spots[at][1] + "px)";
  }
  drift();
  setInterval(drift, DRIFT_MS);
  try {
    tizen.tvinputdevice.registerKeyBatch(["MediaPlayPause", "MediaFastForward", "MediaRewind",
      "MediaTrackNext", "MediaTrackPrevious", "ColorF0Red"]);
  } catch (e) { /* likewise */ }

  function send(path) {
    var r = new XMLHttpRequest(); // no answer to read: the server knows no other origins, but it does what is asked
    r.open("POST", S.server + path + "?" + who);
    r.send();
  }
  function tell(what) { try { play.contentWindow.postMessage("chairframe:" + what, "*"); } catch (e) {} }
  function step(way) { send("/api/now/" + way); setTimeout(function () { tell("poll"); }, 300); }

  function check() { // until the page is there: once it is, it keeps going by itself, also when the server is away
    var r = new XMLHttpRequest();
    r.open("GET", S.server + "/healthz");
    r.timeout = 8000;
    r.onload = function () { if (r.status === 200) arrive(); else leave(); };
    r.onerror = r.ontimeout = leave;
    r.send();
  }
  function arrive() { play.src = S.server + "/play?" + who; away.className = ""; }
  function leave() { away.className = "on"; setTimeout(check, CHECK_MS); }

  // keys go to this page, not the one inside: it must never take the focus
  play.addEventListener("load", function () { window.focus(); });
  document.addEventListener("keydown", function (e) {
    switch (e.keyCode) {
      case 39: case 417: case 10233: step("next"); break;         // right, fast forward, next track
      case 37: case 412: case 10232: step("prev"); break;         // left, rewind, previous track
      case 13: case 10252: tell("tap"); break;                    // OK, play/pause: like a tap on a frame
      case 10009: case 403:                                        // back, red: leave
        try { tizen.application.getCurrentApplication().exit(); } catch (x) { window.close(); }
        break;
      default: return;
    }
    e.preventDefault();
  });
  check();
})();
