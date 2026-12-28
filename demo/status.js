/* What the page says about the state of the work. Only what has been run goes under "checks". */
const STATUS = {
  updated: "Updated 28 December 2026. The code is on the branch claude/amazing-babbage-cbj2dj of chairframe-server. No connection to Skylight, Google, Microsoft or Apple.",
  need: [
    ["Must the calendar have a separate home server?", "Few families own one, so it is the biggest risk to 8,000 homes a year. I recommend a version that runs on the Android screen itself, with the server as an option. Your yes decides what I build next."],
    ["May phones and screens be let in with a code?", "The photos have no login today. A calendar shows when a house is empty, so I built it so that each phone scans a code once. Say so if you want it open to everyone on the home network."],
    ["Test accounts at Google, Microsoft and Apple", "One calendar account at each, with no real family in it, and a developer registration at Google and Microsoft in your name. Both are free. Google also wants a web address you own (about $10 a year) with a home page and a privacy page, and a review that can take ten days; before it, only 100 people can connect. Without these, sync with them is only tested against stand-ins."],
    ["Real school notes", "Ten or more in Norwegian and English, with names covered. They go to a separate tester; I only hear pass or fail."],
    ["A touch screen on a wall, and two or three families", "For the one-week run on 1 GB of memory, and for timing a first setup without help."],
    ["Where it is sold", "A seller account that handles the $49 and the tax, such as Paddle, Polar or Google Play. They take about $3 to $7 of each sale."]
  ],
  checks: [
    ["This page on wall, phone, TV and e-ink", true, "Opened and used in a desktop browser at each size."],
    ["The two sample notes", true, "All dates found, and nothing saved before a yes."],
    ["103 hidden school notes, no wrong date shown as certain", false, "Not passed. A separate tester found 12 wrong dates shown as certain in typed text and 4 in photos. The reader is being corrected and will be tested again with new notes. You still confirm every date before it is saved. The notes are made up, 40 of them after published wording, so they do not replace real ones."],
    ["100,000 edits at the same time, identical everywhere", false, "Not passed. A separate tester is running it against stand-ins for the three services and still finds lost and doubled events, which are being fixed."],
    ["A new family set up in under five minutes", false, "The first-start page is written. No family has tried it."],
    ["A week on a real frame with 1 GB of memory", false, "Needs your frame."]
  ],
  pretend: [
    ["The family", "Ida, Jonas, Mia and Emil are invented."],
    ["The home server", "Here it lives in your browser. The three linked calendars in the settings are for show."],
    ["The phone's QR code", "It leads nowhere on this page."]
  ]
};
