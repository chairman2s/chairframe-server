/* What time it is in the family's home. The device's own clock is not believed: an old tablet may be days wrong, and somebody may put
   it right. The server says what time it is; from then on the time that has passed is counted (docs/family.md, The pages). */
(function (root) {
  "use strict";
  var NEAR = 5000;
  function two(n) { return ("0" + n).slice(-2); }

  /* The wall clock of a zone at a moment, "2027-03-28T11:20"; right on both sides of a change to summer time. "" when the browser has no such zone. */
  var made = {};
  function local(ms, tz) {
    var m;
    try {
      if (!made[tz]) made[tz] = new Intl.DateTimeFormat("en-US", { timeZone: tz || undefined, hour12: false, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
      m = /(\d+)\D+(\d+)\D+(\d+)\D+(\d+)\D+(\d+)/.exec(made[tz].format(new Date(ms)));
      return m[3] + "-" + two(m[1]) + "-" + two(m[2]) + "T" + two(m[4] % 24) + ":" + two(m[5]);
    } catch (e) { return ""; }
  }

  /* mono(): milliseconds that only go forward. wall(): the device's own clock. */
  function make(mono, wall) {
    var at = wall(), m0 = mono(), w0 = at, told = false, slept = false;
    function epoch() { return at + mono() - m0; }
    function set(ms) { at = ms; m0 = mono(); w0 = wall(); }
    return {
      epoch: epoch,
      told: function () { return told; },
      /* The server says it is now this. */
      note: function (ms) { if (!(ms > 0)) return; set(ms); told = true; slept = false; },
      /* The page was not seen for a while: the device may have slept, and then the counting stood still. */
      away: function () { slept = true; },
      /* Whether the device's clock has gone another way than the time that was counted: it was put right, or the device slept. Then ask the server. */
      jumped: function () {
        var now = epoch(), off = wall() - w0 - (mono() - m0);
        if (Math.abs(off) < NEAR) return false;
        set(slept && off > 0 ? now + off : now);
        slept = false;
        return true;
      }
    };
  }

  var api = { make: make, local: local };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Clock = api;
})(this);
