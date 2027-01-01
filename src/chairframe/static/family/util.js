/* Dates as text (never the browser's time zone), making elements, and the words in two languages. */
(function (F) {
  "use strict";
  var DAY = 86400000;
  F.ms = function (d) { return Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)); };
  F.add = function (d, n) { return new Date(F.ms(d) + n * DAY).toISOString().slice(0, 10); };
  F.weekday = function (d) { return (new Date(F.ms(d)).getUTCDay() + 6) % 7; }; // Monday is 0
  F.between = function (a, b) { return Math.round((F.ms(b) - F.ms(a)) / DAY); };
  F.day = function (t) { return t.slice(0, 10); };
  F.time = function (t) { return t.slice(11, 16); };
  F.weekStart = function (d) { return F.add(d, -((F.weekday(d) - (F.weekStartsOn || 0) + 7) % 7)); };
  F.week = function (d) { // ISO week
    var th = F.add(d, 3 - F.weekday(d));
    return 1 + Math.floor(F.between(th.slice(0, 4) + "-01-01", th) / 7);
  };
  F.plus = function (t, minutes) { // a local time, later
    var ms = F.ms(t) + (+t.slice(11, 13) * 60 + +t.slice(14, 16) + minutes) * 60000;
    return new Date(ms).toISOString().slice(0, 16);
  };
  F.minutes = function (a, b) {
    function m(t) { return F.ms(t) / 60000 + +t.slice(11, 13) * 60 + +t.slice(14, 16); }
    return m(b) - m(a);
  };

  var NAMES = {
    en: { d: "Monday Tuesday Wednesday Thursday Friday Saturday Sunday", s: "Mon Tue Wed Thu Fri Sat Sun",
      m: "January February March April May June July August September October November December" },
    nb: { d: "mandag tirsdag onsdag torsdag fredag lørdag søndag", s: "man. tir. ons. tor. fre. lør. søn.",
      m: "januar februar mars april mai juni juli august september oktober november desember" }
  };
  function names(k, i) { return (NAMES[F.lang] || NAMES.en)[k].split(" ")[i]; }
  F.dayName = function (d) { return up(names("d", F.weekday(d))); };
  F.dayShort = function (d) { return up(names("s", F.weekday(d)).replace(".", "")); };
  F.shortOf = function (i) { return up(names("s", i).replace(".", "")); };
  F.month = function (d) { return names("m", +d.slice(5, 7) - 1); };
  F.long = function (d) { return F.dayName(d) + " " + F.date(d); };
  F.mid = function (d) { return F.lang === "nb" ? F.long(d).toLowerCase() : F.long(d); }; // in the middle of a sentence
  F.date = function (d) { return F.lang === "nb" ? +d.slice(8, 10) + ". " + F.month(d) : +d.slice(8, 10) + " " + F.month(d); };
  function up(s) { return s.charAt(0).toUpperCase() + s.slice(1); }

  var WORDS = {
    title: ["Family calendar", "Familiekalender"], week: ["Week", "Uke"], today: ["Today", "I dag"], tomorrow: ["Tomorrow", "I morgen"], chores: ["Chores", "Oppgaver"],
    dinners: ["Dinners", "Middager"], lists: ["Lists", "Lister"], more: ["More", "Mer"], note: ["School note", "Lapp fra skolen"],
    phone: ["Phone", "Mobil"], settings: ["Settings", "Innstillinger"], add: ["Add", "Legg til"], new_event: ["New event", "Ny avtale"],
    edit_event: ["Edit event", "Endre avtale"], what: ["What", "Hva"], who: ["Who", "Hvem"], everyone: ["Everyone", "Alle"],
    all_day: ["All day", "Hele dagen"], day: ["Day", "Dag"], last_day: ["Last day", "Siste dag"], from: ["From", "Fra"], to: ["To", "Til"],
    repeat: ["Repeat", "Gjenta"], never: ["Does not repeat", "Gjentas ikke"], daily: ["Every day", "Hver dag"],
    weekdays: ["Monday to Friday", "Mandag til fredag"], weekly: ["Every week", "Hver uke"], biweekly: ["Every second week", "Annenhver uke"],
    monthly: ["Every month", "Hver måned"], yearly: ["Every year", "Hvert år"], own_rule: ["As it is now", "Som nå"],
    until: ["Until (empty: no end)", "Til (tomt: uten slutt)"], place: ["Where", "Hvor"], notes: ["Notes", "Notater"], save: ["Save", "Lagre"], cancel: ["Cancel", "Avbryt"],
    remove: ["Delete", "Slett"], close: ["Close", "Lukk"], done: ["Done", "Ferdig"], back: ["Back", "Tilbake"],
    which: ["This event repeats. Which dates?", "Avtalen gjentas. Hvilke datoer?"], only_this: ["Only this date", "Bare denne datoen"],
    this_later: ["This and later dates", "Denne og senere"], all_dates: ["All dates", "Alle datoer"],
    dinner: ["Dinner", "Middag"], no_dinner: ["No dinner yet", "Ingen middag ennå"], shopping_for: ["To buy (one per line)", "Å handle (én per linje)"],
    to_list: ["Put on the shopping list", "Legg på handlelista"], on_list: ["{n} put on {list}", "{n} lagt på {list}"],
    new_chore: ["New chore", "Ny oppgave"], edit_chore: ["Edit chore", "Endre oppgave"], stars: ["Stars", "Stjerner"], anyone: ["Anyone", "Hvem som helst"], who_any: ["Who (nobody: anyone)", "Hvem (ingen: hvem som helst)"],
    which_days: ["Which days (none: every day)", "Hvilke dager (ingen: hver dag)"], rewards: ["Rewards", "Belønninger"], new_reward: ["New reward", "Ny belønning"],
    edit_reward: ["Edit reward", "Endre belønning"],
    cost: ["Costs, in stars", "Koster, i stjerner"], use_stars: ["Get it", "Bruk"], stars_left: ["{n} to go", "{n} igjen"], who_did: ["Who did it?", "Hvem gjorde det?"],
    got: ["{name}: {what}", "{name}: {what}"], all_done: ["All done today", "Alt gjort i dag"], no_chores: ["No chores today", "Ingen oppgaver i dag"],
    new_list: ["New list", "Ny liste"], list_name: ["Name of the list", "Navn på lista"], add_item: ["Add to the list", "Legg til på lista"], clear_done: ["Remove ticked", "Fjern avkryssede"],
    nothing: ["Nothing planned", "Ingenting planlagt"], offline: ["The home server does not answer. This is from {t}. Edits are kept here until it is back.", "Hjemmeserveren svarer ikke. Dette er fra {t}. Endringer blir liggende her til den er tilbake."],
    refused: ["Not saved: {e}", "Ikke lagret: {e}"], undo: ["Undo", "Angre"], deleted: ["Deleted: {t}", "Slettet: {t}"], moved: ["{t} moved to {d}", "{t} flyttet til {d}"],
    invited: ["This is an invitation. Changes made here show on the home's screens, but not in {x}.", "Dette er en invitasjon. Endringer som gjøres her, vises på skjermene hjemme, men ikke i {x}."],
    deleted_invited: ["Gone from the home's screens: {t}. To decline the invitation, use {x}.", "Borte fra skjermene hjemme: {t}. Vil dere takke nei, må det gjøres i {x}."],
    moved_invited: ["{t} moved to {d} here, but not in {x}", "{t} flyttet til {d} her, men ikke i {x}"],
    made: ["Made at {t}, {d}", "Laget kl. {t}, {d}"], next_made: ["Next update about {t}", "Neste oppdatering ca. {t}"], n_more: ["+{n} more", "+{n} til"], now: ["Now", "Nå"], next: ["Next", "Neste"], then: ["Later", "Senere"],
    note_help: ["Take a photo of the note. You see every date before anything is saved.", "Ta bilde av lappen. Du ser alle datoene før noe lagres."],
    take_photo: ["Take or choose a photo", "Ta eller velg et bilde"], or_type: ["Or paste the text of the note", "Eller lim inn teksten"], read: ["Find the dates", "Finn datoene"],
    reading: ["Reading the note…", "Leser lappen…"], found: ["{n} found. Check each one against the note.", "{n} funnet. Sjekk hver av dem mot lappen."], found_one: ["1 found. Check it against the note.", "1 funnet. Sjekk den mot lappen."], found_none: ["No dates found. Try a sharper photo, or paste the text.", "Fant ingen datoer. Prøv et skarpere bilde, eller lim inn teksten."],
    from_note: ["From the note", "Fra lappen"], check_this: ["Unsure, check this", "Usikker, sjekk denne"], add_checked: ["Add {n} to the calendar", "Legg {n} i kalenderen"], correct: ["This is right", "Dette stemmer"], added: ["{n} added", "{n} lagt til"], note_failed: ["The photo could not be read.", "Bildet kunne ikke leses."],
    phone_help: ["Scan with the phone's camera. The phone must be on the home network.", "Skann med kameraet på mobilen. Mobilen må være på hjemmenettet."], family: ["Family", "Familien"], calendars: ["Calendars", "Kalendere"], screens: ["Screens and phones", "Skjermer og mobiler"],
    name: ["Name", "Navn"], colour: ["Colour", "Farge"], child: ["A child, who earns stars", "Et barn, som samler stjerner"], new_person: ["Add a person", "Legg til en person"], edit_person: ["Edit person", "Endre person"], language: ["Language", "Språk"],
    welcome: ["Who lives here?", "Hvem bor her?"], welcome_text: ["Each person gets a colour. Everything can be changed later.", "Hver person får en farge. Alt kan endres senere."], start: ["Open the calendar", "Åpne kalenderen"], one_more: ["One more", "En til"],
    locked: ["This screen is not let in yet", "Denne skjermen er ikke sluppet inn ennå"], locked_text: ["On a phone that already has the calendar: More, Screens and phones, Let a screen in. Then type this code.", "På en mobil som allerede har kalenderen: Mer, Skjermer og mobiler, Slipp inn en skjerm. Skriv så denne koden."], let_in: ["Let a screen in", "Slipp inn en skjerm"], code: ["The code it shows", "Koden den viser"], take_out: ["Shut out", "Steng ute"],
    this_one: ["this one", "denne"], connect: ["Connect a calendar", "Koble til en kalender"], none_linked: ["No calendars are connected. The family calendar works without them.", "Ingen kalendere er koblet til. Familiekalenderen virker uten."], synced: ["Up to date", "Oppdatert"], last_sync: ["last synced {t}", "sist synkronisert {t}"], trouble: ["Needs a look", "Må ses på"], login_again: ["Log in again", "Logg inn på nytt"], waiting: ["Waiting to be sent: {n}", "Venter på å bli sendt: {n}"], keys: ["Left and right: day. Up and down: choose. OK: open or tick.", "Venstre og høyre: dag. Opp og ned: velg. OK: åpne eller kryss av."], title_needed: ["Write what it is.", "Skriv hva det er."], bad_year: ["The year must be from 1900 to 2199.", "Året må være fra 1900 til 2199."], too_far: ["An event can last ten years at most.", "En avtale kan vare i høyst ti år."], end_first: ["It ends before it starts.", "Den slutter før den starter."], loading: ["Opening the calendar…", "Åpner kalenderen…"], no_server: ["The home server does not answer. Trying again…", "Hjemmeserveren svarer ikke. Prøver igjen…"], show_everyone: ["Show everyone", "Vis alle"]
  };
  F.words = function (more) { for (var k in more) WORDS[k] = more[k]; };
  /* What the server says, in the home's language: {detail or problem, code, code_args}. Without words of its own: `other`. */
  F.said = function (r, other) {
    var en = r && (r.detail || r.problem), nb = r && F.lang === "nb" ? Says.nb(r) : "";
    if (nb) return nb;
    return typeof en === "string" && en ? up(en) + (/[.!?\/]$/.test(en) ? "" : ".") : other ? F.t(other) : "";
  };
  /* The names that the pages and the server give a screen or a phone. */
  var DEVICE = { wall: ["Wall", "Veggskjerm"], phone: ["Phone", "Mobil"], tv: ["TV", "TV"], eink: ["E-ink frame", "E-blekkramme"], "Android phone": ["Android phone", "Android-mobil"], "Android tablet": ["Android tablet", "Android-nettbrett"], "Windows PC": ["Windows PC", "Windows-PC"], "Linux PC": ["Linux PC", "Linux-PC"], Browser: ["Browser", "Nettleser"] };
  F.device = function (name) { return DEVICE.hasOwnProperty(name) ? DEVICE[name][F.lang === "nb" ? 1 : 0] : name; };
  F.lang = /^(nb|no|nn)/.test(navigator.language || "") ? "nb" : "en";
  F.t = function (k, v) {
    var w = WORDS[k];
    if (!w) return k;
    return w[F.lang === "nb" ? 1 : 0].replace(/\{(\w+)\}/g, function (_, x) { return v && v[x] !== undefined ? v[x] : ""; });
  };

  /* h("button.big", {onclick: f}, "text", [more]) : text is always text, never markup */
  F.h = function (tag, a) {
    var parts = tag.split("."), e = document.createElement(parts[0]), i, k;
    if (parts.length > 1) e.className = parts.slice(1).join(" ");
    if (parts[0] === "button") e.type = "button";
    for (k in a || {}) {
      if (a[k] === null || a[k] === undefined || a[k] === false) continue;
      if (k.slice(0, 2) === "on") e[k] = a[k];
      else if (k === "style") e.style.cssText = a[k];
      else if (k === "value" || k === "checked") e[k] = a[k];
      else e.setAttribute(k, a[k] === true ? "" : a[k]);
    }
    for (i = 2; i < arguments.length; i++) put(arguments[i]);
    function put(c) {
      if (c === null || c === undefined || c === false) return;
      if (Array.isArray(c)) c.forEach(put);
      else e.appendChild(c.nodeType ? c : document.createTextNode(c));
    }
    return e;
  };
  var ICONS = {
    plus: "M12 5v14M5 12h14", left: "M15 5l-7 7 7 7", right: "M9 5l7 7-7 7", tick: "M5 12.5l5 5L19.5 7", x: "M6 6l12 12M18 6L6 18",
    week: "M4 6h16v14H4zM4 10.5h16M8.5 3.5v4M15.5 3.5v4", chores: "M4 7l2 2 3.5-4M4 17l2 2 3.5-4M13 7h7M13 17h7", dinners: "M7 3v7a2.5 2.5 0 005 0V3M9.5 3v18M17 21v-7h-2V7c0-2.500 1-4 2-4z",
    lists: "M5 8h14l-1.300 12H6.300zM9 8V6a3 3 0 016 0v2", note: "M4 8h3.500l1.500-2.500h6L16.500 8H20v11H4zM12 16.500a3.200 3.200 0 100-6.400 3.200 3.200 0 000 6.400z", more: "M5 12h.01M12 12h.01M19 12h.01", phone: "M7.500 3h9v18h-9zM11 18h2",
    star: "M12 3.500l2.600 5.400 5.900.8-4.300 4.100 1 5.900-5.200-2.800-5.200 2.800 1-5.900L3.500 9.700l5.900-.8z", pin: "M12 21s6-5.600 6-10.500a6 6 0 00-12 0C6 15.400 12 21 12 21zM12 12.500a2 2 0 100-4 2 2 0 000 4z", loop: "M5 12a7 7 0 0112-5l2 2M19 5v4h-4M19 12a7 7 0 01-12 5l-2-2M5 19v-4h4"
  };
  F.icons = function (more) { for (var k in more) ICONS[k] = more[k]; };
  F.icon = function (name) {
    var ns = "http://www.w3.org/2000/svg", s = document.createElementNS(ns, "svg"), p = document.createElementNS(ns, "path");
    s.setAttribute("viewBox", "0 0 24 24");
    s.setAttribute("class", "icon i-" + name);
    s.setAttribute("aria-hidden", "true");
    p.setAttribute("d", ICONS[name] || "");
    s.appendChild(p);
    return s;
  };
  var SERVICE = { google: "Google", outlook: "Outlook", apple: "Apple", caldav: "CalDAV" };
  F.service = function (kind) { return SERVICE.hasOwnProperty(kind) ? SERVICE[kind] : kind; };
  F.COLORS = ["#cf3a28", "#2461c4", "#1d7848", "#7b46b6", "#b05600", "#bd2f76", "#0b7080", "#4c5563"];
  F.person = function (key) {
    var p = F.view ? F.view.people : [], i;
    for (i = 0; i < p.length; i++) if (p[i].key === key) return p[i];
    return null;
  };
  F.initial = function (p) { return (p.name || "?").charAt(0).toUpperCase(); };
  F.NOBODY = "#4c5563";
})(Family);
