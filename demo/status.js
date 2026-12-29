/* What the page says about the state of the work. Only what has been run goes under "checks". */
const STATUS = {
  updated: "Updated 29 December 2026. The code is on the branch claude/amazing-babbage-cbj2dj of chairframe-server. No connection to Skylight, Google, Microsoft or Apple.",
  need: [
    ["May phones and screens be let in with a code?", "The photos have no login today. A calendar shows when a house is empty, so I built it so that each phone scans a code once. Say so if you want it open to everyone on the home network."],
    ["Test accounts at Google, Microsoft and Apple", "One calendar account at each, with no real family in it, and a free developer registration at Google and Microsoft in your name. Without them, sync with them is only tested against stand-ins."],
    ["Real school notes", "Ten or more in Norwegian and English, with names covered. They go to a separate tester; I only hear pass or fail."],
    ["A touch screen on a wall, and two or three families", "For the one-week run on 1 GB of memory, and for timing a first setup without help."]
  ],
  next: [
    "Sync that never loses or doubles an event",
    "Fewer needless marks on dates in school notes"
  ],
  checks: [
    ["This page on wall, phone, TV and e-ink", true, "Opened and used in a desktop browser at each size. Not yet on a real frame, TV or e-ink panel."],
    ["The two sample notes", true, "All dates found, and nothing saved before a yes."],
    ["484 hidden school notes, no wrong date shown as certain", false, "Nearly. In the fifth and last round none of the 105 new notes gave a wrong date shown as certain, but one older note still does: the date a news text was published. In the new notes the reader found all 123 dates in typed text outside month grids, and 138 of 145 in photos. Month grids pasted as text are mostly not read: 8 of 66. Titles and times can be wrong, so look at them too before you say yes. The notes are made up, so real ones are the next step."],
    ["100,000 edits at the same time, identical everywhere", false, "Failed three times, last on 29 December. Then 16 of 20 new made-up households ended correct on the wall and in stand-ins for Google, Outlook and Apple. Four did not: a delete in Apple was not noticed, one event appeared twice, and two deleted events came back. The runs also showed that an edit could land in the wrong event. All of these are being fixed, and at least 100 other households must pass before the next final run. Apart from that, some repeating events on the two nights a year when the clocks change can end at another time on the wall than in a calendar app; only real accounts can show which is right."],
    ["Trying to break it: crashes, no internet, damaged data, visitors without a code", true, "Three rounds. In the last one two phones, a wall and a TV made 3,317 random edits in ten minutes while the server was killed 13 times: none was lost, and all four screens matched the server. The faults found are fixed. One small one is left: while the server is away, a countdown can show a wrong date until it is back. Real screens have not been tried."],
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
