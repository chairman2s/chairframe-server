/* What the page says about the state of the work. Only what has been run goes under "checks". */
const STATUS = {
  updated: "Updated 28 December 2026. The code is on the branch claude/amazing-babbage-cbj2dj of chairframe-server. No connection to Skylight, Google, Microsoft or Apple.",
  need: [
    ["May phones and screens be let in with a code?", "The photos have no login today. A calendar shows when a house is empty, so I built it so that each phone scans a code once. Say so if you want it open to everyone on the home network."],
    ["Test accounts at Google, Microsoft and Apple", "One calendar account at each, with no real family in it, and a free developer registration at Google and Microsoft in your name. Without them, sync with them is only tested against stand-ins."],
    ["Real school notes", "Ten or more in Norwegian and English, with names covered. They go to a separate tester; I only hear pass or fail."],
    ["A touch screen on a wall, and two or three families", "For the one-week run on 1 GB of memory, and for timing a first setup without help."]
  ],
  next: [
    "The 13 faults from the tester who tries to break it",
    "Ticking chores on the TV with the remote",
    "Sync that never loses or doubles an event",
    "School notes with a month grid"
  ],
  checks: [
    ["This page on wall, phone, TV and e-ink", true, "Opened and used in a desktop browser at each size. Not yet on a real frame, TV or e-ink panel."],
    ["The two sample notes", true, "All dates found, and nothing saved before a yes."],
    ["268 hidden school notes, no wrong date shown as certain", false, "Nearly. In the third round one wrong date was shown as certain: the date a letter was written. The first round had 16. In 103 new notes the reader found 132 of 134 dates in typed text, and 81 of 85 in the photos that could be read. It now marks too many correct dates for checking, which is being improved. You confirm every date before it is saved. The notes are made up, so they do not replace real ones."],
    ["100,000 edits at the same time, identical everywhere", false, "Not passed. A separate tester is running it against stand-ins for the three services and still finds lost and doubled events, which are being fixed."],
    ["Trying to break it: crashes, no internet, damaged data, visitors without a code", false, "13 faults found, and they are being fixed. The worst: a phone could throw away waiting edits, two tabs on one phone could lose one, and a guest on the network could get a picture of the week meant for an e-ink frame. What held: 78 of 78 edits survived a server crash, and the calendar's own pages and addresses were closed to visitors."],
    ["A new family set up in under five minutes", false, "On a phone it takes 4 taps and 3 fields to a family with its first event. Installing the server is not timed, and no family has tried it."],
    ["A week on a real frame with 1 GB of memory", false, "Needs your frame."]
  ],
  pretend: [
    ["The family", "Ida, Jonas, Mia and Emil are invented."],
    ["The home server", "Here it lives in your browser. The three linked calendars in the settings are for show."],
    ["The weather", "Invented here. The home server asks Open-Meteo once you choose a place."],
    ["The phone's QR code", "It leads nowhere on this page."]
  ]
};
