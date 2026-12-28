/* Reads a note from school or kindergarten and finds the dates in it, in Norwegian (both forms) and English.
 *
 *   Notes.read(text, {today: "2026-12-28", lang: "nb"|"en"|"", dateOrder: "dmy"|"mdy", lines: the lines from the server})
 *     → [{title, start, end, all_day, line, lines, sure, why, flags, notes, location}]
 *
 * A person confirms every date, so a guess is allowed but must look like one: `sure` falls for each thing that was
 * guessed, and `why` says it in words (`flags` says it for programs). Plain ES5, for Chrome 58: no lookbehind.
 *
 * The order of work: hide what only looks like dates → clock times → dates, over tokens → what each line inherits from
 * a heading (month, week) → the year → the time, the title and the things to bring for each date.
 */
var Notes = (function () {
  'use strict';

  var LET = 'A-Za-z\\u00c0-\\u00d6\\u00d8-\\u00f6\\u00f8-\\u00ff';
  var IS_WORD = new RegExp('[' + LET + '0-9]');
  var DASH = '[-\\u2010-\\u2015\\u2212~]';

  // ---------------------------------------------------------------------------------------------- days as numbers

  function dayOf(y, m, d) { return Math.round(Date.UTC(y, m - 1, d) / 864e5); }
  function parts(n) {
    var t = new Date(n * 864e5);
    return { y: t.getUTCFullYear(), m: t.getUTCMonth() + 1, d: t.getUTCDate() };
  }
  function two(n) { return (n < 10 ? '0' : '') + n; }
  function iso(n) { var p = parts(n); return p.y + '-' + two(p.m) + '-' + two(p.d); }
  function weekday(n) { return (((n + 3) % 7) + 7) % 7; } // Monday is 0
  function valid(y, m, d) { return m >= 1 && m <= 12 && d >= 1 && d <= new Date(Date.UTC(y, m, 0)).getUTCDate(); }
  function mondayOf(n) { return n - weekday(n); }
  function weekStart(year, week) { return mondayOf(dayOf(year, 1, 4)) + (week - 1) * 7; }
  function isoYear(n) { return parts(mondayOf(n) + 3).y; }
  function weeksIn(year) { return Math.round((weekStart(year + 1, 1) - weekStart(year, 1)) / 7); }

  // ---------------------------------------------------------------------------------------------------- the words

  var MONTHS = {};
  var FULL_MONTHS = [];
  (function () {
    var rows = [
      ['januar', 'january', 'jan'], ['februar', 'february', 'feb', 'febr'], ['mars', 'march', 'mar'], ['april', 'apr'],
      ['mai', 'may'], ['juni', 'june', 'jun'], ['juli', 'july', 'jul'], ['august', 'aug'],
      ['september', 'sep', 'sept'], ['oktober', 'october', 'okt', 'oct'], ['november', 'nov'],
      ['desember', 'december', 'des', 'dec']
    ];
    for (var i = 0; i < rows.length; i++) {
      for (var j = 0; j < rows[i].length; j++) {
        MONTHS[rows[i][j]] = i + 1;
        if (rows[i][j].length > 4) { FULL_MONTHS.push(rows[i][j]); }
      }
    }
  })();
  var MONTH_NB = ['januar', 'februar', 'mars', 'april', 'mai', 'juni', 'juli', 'august', 'september', 'oktober',
    'november', 'desember'];
  var MONTH_EN = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
    'November', 'December'];
  var DAY_NB = ['mandag', 'tirsdag', 'onsdag', 'torsdag', 'fredag', 'lørdag', 'søndag'];
  var DAY_EN = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

  var DAYS = {
    mandag: 0, 'måndag': 0, monday: 0, tirsdag: 1, tysdag: 1, tuesday: 1, onsdag: 2, wednesday: 2, torsdag: 3,
    thursday: 3, fredag: 4, friday: 4, 'lørdag': 5, laurdag: 5, lordag: 5, saturday: 5, 'søndag': 6, sundag: 6,
    sondag: 6, sunday: 6
  };
  var SHORT_NB = {
    man: 0, 'mån': 0, ma: 0, 'må': 0, tir: 1, tirs: 1, tys: 1, ti: 1, ty: 1, ons: 2, on: 2, tor: 3, tors: 3, to: 3,
    fre: 4, fr: 4, 'lør': 5, lau: 5, 'lø': 5, la: 5, 'søn': 6, sun: 6, 'sø': 6
  };
  var SHORT_EN = {
    mon: 0, tue: 1, tues: 1, wed: 2, weds: 2, thu: 3, thur: 3, thurs: 3, fri: 4, sat: 5, sun: 6
  };
  var NUMBERS = {
    en: 1, ett: 1, eitt: 1, ein: 1, to: 2, tre: 3, fire: 4, fem: 5, seks: 6, sju: 7, syv: 7, 'åtte': 8, ni: 9, ti: 10,
    elleve: 11, tolv: 12, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
    eleven: 11, twelve: 12
  };

  // l, I and | are read for 1, O for 0: the usual faults of a machine reading a photo
  function sameLook(s) {
    return s.toLowerCase().replace(/[1l|!í]/g, 'i').replace(/0/g, 'o').replace(/5/g, 's').replace(/rn/g, 'm')
      .replace(/vv/g, 'w').replace(/[øö]/g, 'o').replace(/å/g, 'a');
  }
  function oneOff(a, b) { // at most one letter wrong, missing or too many
    if (a === b) { return true; }
    var la = a.length, lb = b.length, i = 0;
    if (Math.abs(la - lb) > 1) { return false; }
    while (i < la && i < lb && a.charAt(i) === b.charAt(i)) { i++; }
    if (la === lb) { return a.slice(i + 1) === b.slice(i + 1); }
    return la > lb ? a.slice(i + 1) === b.slice(i) : a.slice(i) === b.slice(i + 1);
  }

  function monthWord(s) { // → {m, fixed} or null
    var low = s.toLowerCase(), k, i, found = null;
    if (MONTHS.hasOwnProperty(low)) { return { m: MONTHS[low], fixed: false }; }
    if (s.length < 3) { return null; }
    var look = sameLook(s);
    if (/\d/.test(s) || low.length > 3 || low === 'mal') {
      for (k in MONTHS) {
        if (MONTHS.hasOwnProperty(k) && k.length > 2 && sameLook(k) === look) { return { m: MONTHS[k], fixed: true }; }
      }
    }
    if (s.length < 4) { return null; }
    for (i = 0; i < FULL_MONTHS.length; i++) {
      k = FULL_MONTHS[i];
      if (low.length > k.length && low.indexOf(k) === 0) { continue; } // Augusta
      if (oneOff(sameLook(k), look)) {
        if (found && found.m !== MONTHS[k]) { return null; }
        found = { m: MONTHS[k], fixed: true };
      }
    }
    return found;
  }

  var COUNT_WORDS = {};
  ('første,andre,tredje,fjerde,femte,sjette,sjuende,åttende,niende,tiende,ellevte,tolvte,trettende,fjortende,femtende,sekstende,syttende,attende,nittende,tjuende,' +
   'tjueførste,tjueandre,tjuetredje,tjuefjerde,tjuefemte,tjuesjette,tjuesjuende,tjueåttende,tjueniende,trettiende,trettiførste|' +
   'fyrste,annen,tredje,fjerde,femte,sjette,sjuande,åttande,niande,tiande,ellevte,tolvte,trettande,fjortande,femtande,sekstande,syttande,attande,nittande,tjuande|' +
   'first,second,third,fourth,fifth,sixth,seventh,eighth,ninth,tenth,eleventh,twelfth,thirteenth,fourteenth,fifteenth,sixteenth,seventeenth,eighteenth,nineteenth,twentieth,' +
   'twenty-first,twenty-second,twenty-third,twenty-fourth,twenty-fifth,twenty-sixth,twenty-seventh,twenty-eighth,twenty-ninth,thirtieth,thirty-first')
    .split('|').forEach(function (row) { row.split(',').forEach(function (word, i) { COUNT_WORDS[word] = i + 1; }); });

  function dayWord(s, lang, short) { // → {wd, plural, fixed, short} or null; wd -1: a weekday, but which?
    var low = s.toLowerCase(), k, m;
    if (DAYS.hasOwnProperty(low)) { return { wd: DAYS[low], plural: false, fixed: false, short: false }; }
    if (short) {
      var table = lang === 'en' ? SHORT_EN : SHORT_NB;
      if (table.hasOwnProperty(low)) { return { wd: table[low], plural: false, fixed: false, short: true }; }
    }
    if (low.length < 5) { return null; }
    m = /^(.+?dag)(en|er|ar|ane|ene|s?kveld|s?morgen|s?morgon|s?ettermiddag|s?formiddag|s)$/.exec(low) ||
      /^(.+day)(s)$/.exec(low);
    if (m && DAYS.hasOwnProperty(m[1])) {
      return { wd: DAYS[m[1]], plural: /^(er|ar|ane|ene|s)$/.test(m[2]), fixed: false, short: false };
    }
    if (low.length > 9 || !/[dcb0o][aeo][gyq9]$/.test(low)) { return null; }
    var found = null;
    for (k in DAYS) {
      if (DAYS.hasOwnProperty(k) && (sameLook(k) === sameLook(low) || oneOff(sameLook(k), sameLook(low)))) {
        if (found && found.wd !== DAYS[k]) { return { wd: -1, plural: false, fixed: true, short: false }; }
        found = { wd: DAYS[k], plural: false, fixed: true, short: false };
      }
    }
    return found;
  }

  function number(s) { // → {n, fixed, bare} ; bare: not one real digit in it
    if (/^\d{1,4}$/.test(s)) { return { n: +s, fixed: false, bare: false }; }
    if (!/^[0-9lI|OoS]{1,2}$/.test(s) || /^[oO]/.test(s)) { return null; }
    return { n: +s.replace(/[lI|]/g, '1').replace(/[oO]/g, '0').replace(/S/g, '5'), fixed: true, bare: !/\d/.test(s) };
  }

  // -------------------------------------------------------------------------------------------- which language

  function language(text, hint) {
    var words = (' ' + text.toLowerCase() + ' ').replace(/[^a-zæøåöéò]+/g, '  ');
    function count(re) { var m = words.match(re); return m ? m.length : 0; }
    var nb = count(/ (og|er|det|vi|på|til|med|som|har|ikke|ikkje|av|den|kl|uke|veke|frist|husk|hugs|frå|fra|skal|barna|elevene|elevane|foreldre|mandag|måndag|tirsdag|tysdag|onsdag|torsdag|fredag|lørdag|laurdag|søndag|stengt|skole|skule|skolen|barnehagen|januar|februar|mars|mai|juni|juli|oktober|desember|dato|tid|sted|stad|klasse|trinn|fre|ons|tors|tir|inngang|påmelding|kveld|møte|foreldremøte|planleggingsdag|vinterferie|påskeferie|eller|ein|eit|dag|sfo|ingen|innen|innan) /g);
    var en = count(/ (the|and|is|are|we|of|for|with|our|your|will|be|you|this|school|please|no|by|at|on|monday|tuesday|wednesday|thursday|friday|saturday|sunday|january|february|march|may|june|july|october|december|week|pm|am|parents|children|trip|day|due|bring|class|grade|holiday|mon|tue|wed|thu|fri|closed|event|date|time) /g);
    if (/[æøåÆØÅ]/.test(text)) { nb += 2; }
    if (/\d\s?[ap]\.?m\b/i.test(text)) { en += 2; }
    if (nb === en) { return hint === 'en' ? 'en' : (hint ? 'nb' : (nb ? 'nb' : 'en')); }
    return nb > en ? 'nb' : 'en';
  }

  // --------------------------------------------------------------------------- numbers that only look like dates

  var HIDE = [
    // numbers of cases, rules and paragraphs
    /(?:saksnr|sakene|saker|sak|cases?|§+|pkt|punkt|ref|referanse|sections?|paragraphs?|rules?|regel|jnr|journalnr)(?:\.? ?(?:nr|no))?[.: ]{1,2}\d+[.\/-]\d+(?:[.\/-]\d+)?(?:(?:,| og| and|,? eller| or) \d+[.\/-]\d+)*(?!\d)/gi,
    /(?:https?:\/\/|www\.)\S+/gi,
    /\S+@\S+\.\w+/g,
    /\b[a-z0-9-]+\.(?:no|com|org|net|uk|eu|school)\b(?:\/\S*)?/gi,
    /(?:tlf|tel|telefon|telefonnummer|mob|mobil|phone|vipps|sms|fax|org|konto|kontonr|kontonummer|account)\.?\s*(?:nr|no|number|nummer)?\s*[.:]*\s*(?:til\s+|to\s+)?[+(]?\d[\d ().\-\/]{3,}\d/gi,
    /\+\d{2}[\d ]{6,}\d/g,
    /\b\d{2} \d{2} \d{2} \d{2}\b/g, /\b\d{3} \d{2} \d{3}\b/g, /\b\d{3} \d{3} \d{3}\b/g, /\b\d{7,}\b/g,
    /\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b/g, /\b\d{3}-\d{4}\b/g, /\b\d{4}[ .]\d{2}[ .]\d{5}\b/g,
    /(?:kr|nok)\.?:?\s*\d[\d ]*(?:[.,]\d{1,2}|,-)?(?:\s*(?:-|–|til)\s*\d+(?:[.,]\d\d)?)?(?!\s*\.?\s*(?:jan|feb|mar|apr|mai|jun|jul|aug|sep|okt|nov|des))/gi,
    /\d+(?:[.,]\d{1,2})?\s?(?:kr|kroner|nok|euro|pounds|dollars|pence)\b(?!\.?\s*\d)/gi,
    /\d+(?:[.,]\d{1,2})?\s?(?:,-|:-|€|£)/g,
    /[$£€]\s?\d+(?:[.,]\d{1,2})?(?:\s*[-–]\s*[$£€]?\d+(?:[.,]\d{1,2})?)?/g,
    /\d+(?:[.,]\d+)?\s?(?:%|prosent\b|percent\b)/gi,
    /#\s?\d[\d\/.-]*/g,
    /§+\s?\d+(?:\s?[-–.]\s?\d+)*/g,
    /(?:^|[ (,])s\.? ?\d+(?:(?: ?[-–\/,] ?|\.| og )\d+)*/g,
    /\b(?:side|sidene|sider|page|pages|pp|pg|kap|kapittel|chapter|ch|oppg|oppgave|oppgåve|oppgaver|exercise|versjon|version|vers|ver|rev|figur|figure|rom|room|rm|klasserom|classroom|avsnitt|section|punkt|pkt|vedlegg|appendix|nr|gruppe|group|unit|leksjon|lesson|str|size|buss|bus|bane|court|gate)\b\.?:?\s?#?\d+(?:(?:[.\/]|\s?[-–]\s?|\s(?:og|and|til|to)\s)\d+)*(?![\d.\/]*\d)(?!\.?\s?(?:jan|feb|mars|apr|mai|jun|jul|aug|sep|okt|nov|des|march|may\s\d))/gi,
    /\bv\.?\d+(?:\.\d+)+/gi, /\b\d+\.\d+\.\d+\.\d+\b/g,
    /\b(?:klasse|trinn|trinnet|grade|grades|year|years|kull|age|ages|alder|aldersgruppe)\s\d{1,2}(?:\s?(?:[-–\/,&]|og|and|to|til)\s?\d{1,2})*(?![\d.\/])/gi,
    /\b\d{1,2}\.?(?:\s?(?:[-–\/,&]|og|and|to|til)\s?\d{1,2}\.?)*\s?(?:trinn|trinnet|klasse|klassen|klassane|klassene|klassingene|klassingar|åringer|åringar|årstrinn|steget)(?![a-zæøå])/gi,
    /\b\d{1,2}(?:st|nd|rd|th)?(?:\s?(?:[-–\/,&]|and|to)\s?\d{1,2}(?:st|nd|rd|th)?)*[ -](?:grade|graders|grader|year olds|year-olds|years old|period)\b/gi,
    /\b24\s?\/\s?7\b/g,
    /\b\d\/\d(?=\s?-?\s?(?:av|of|liter|l|dl|kg|pakke|time|times|hour|hours|day|days|dag|cup|cups|page|lang|langt|lange|length|sleeve|pint|pint|inch|mile|full|stk|parts)\b)/gi,
    /\b\d+(?:[.,]\d+)?\s?(?:km|kg|cm|mm|m|g|dl|cl|liter|litres|liters|timer|timar|hours|hrs|minutter|minutt|min|mins|minutes|grader|degrees|poeng|points|stk|personer|elever|elevar|barn|voksne|vaksne|children|pupils|students|adults|miles|år|plasser|places|dager|dagar|days|uker|veker|weeks|måneder|months|lapper|bilder)(?![a-zæøå])/gi,
    /\b\d{4}(?= (?!Januar|Februar|Mars|April|Mai|Juni|Juli|August|September|Oktober|November|Desember|Kl|KL)[A-ZÆØÅ]{1}[a-zæøå]+\s*(?:$|\n))/g
  ];

  function hide(text) {
    return HIDE.reduce(function (t, re) {
      return t.replace(re, function (m) {
        if (IS_WORD.test(m.charAt(0)) && /[æøåäöü]/i.test(t.charAt(arguments[arguments.length - 2] - 1))) { return m; } // "Prøver: 20.01" is not "ver 20"
        if (m.indexOf('\n') >= 0 && !/tlf/.test(re.source)) { return m; }
        // in "12.01 - 2. trinn" only the "2. trinn" is about a class
        var at = arguments[arguments.length - 2], keep = at && /[.\/]/.test(t.charAt(at - 1)) && /\d/.test(t.charAt(at - 2)) && /^\d+\s?[-–,]\s?(?=\d+\.? ?[a-zæøå])/i.exec(m);
        keep = keep ? keep[0] : '';
        return keep + m.slice(keep.length).replace(/[^\n]/g, '\u0001');
      });
    }, text);
  }

  // --------------------------------------------------------------------------------------------------- clock times

  var CLOCK = '([0-9lI|O]{1,2})(?:\\s?[.:,]\\s?([0-9O]{2})|([0-5]\\d)|\\s(00|15|30|45))?(?![0-9])';
  var TO = '(?: ?' + DASH + ' ?|\\s?(?:til ca\\.?|til|to|until|till|and|og)\\s?)(?:k[lI1i|]\\.?\\s?|ca\\.?\\s?|about\\s)?';
  var HALF = '(?:(halv|half past|kvart over|kvart på|quarter past|quarter to)\\s+)?' +
    '(en|ett|eitt|to|tre|fire|fem|seks|sju|syv|åtte|ni|ti|elleve|tolv|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)(?![a-zæøå])';

  function clock(h, m) {
    h = +String(h).replace(/[lI|]/g, '1').replace(/O/g, '0');
    m = m ? +String(m).replace(/O/g, '0') : 0;
    return h <= 24 && m < 60 ? (h % 24) * 60 + m : -1;
  }

  function wordClock(how, word) {
    var t = NUMBERS[word.toLowerCase()] * 60;
    how = (how || '').toLowerCase();
    if (how === 'halv') { t -= 30; }
    if (how === 'half past') { t += 30; }
    if (/^kvart over|^quarter past/.test(how)) { t += 15; }
    if (/^kvart på|^quarter to/.test(how)) { t -= 15; }
    return t;
  }

  function findTimes(text) { // → [{i, e, from, to, guess, weak}] in minutes
    var out = [];
    function scan(re, make) {
      var m, t;
      re.lastIndex = 0;
      while ((m = re.exec(text))) {
        var before = m.index ? text.charAt(m.index - 1) : '';
        var after = text.charAt(m.index + m[0].length);
        t = null;
        if (!IS_WORD.test(before) && !(IS_WORD.test(after) && IS_WORD.test(m[0].slice(-1)))) { t = make(m, before, after); }
        // "kl. 16 og 18" is two times, "mellom kl. 16 og 18" is one from – to
        if (t && t.to !== null && /\s(?:og|and)\s/i.test(m[0]) && !/(?:mellom|between)\s*$/i.test(text.slice(Math.max(0, m.index - 12), m.index))) {
          t.again = t.to;
          t.to = null;
          t.several = true;
        }
        if (t && !out.some(function (o) { return o.i < m.index + m[0].length && m.index < o.e; })) {
          t.i = m.index;
          t.e = m.index + m[0].length;
          out.push(t);
        } else {
          re.lastIndex = m.index + 1;
        }
      }
    }
    function fixed(s) { return /[lI|O]/.test(s); }
    function guess(t, s) { // "3:30" and "kl. 6" at a school are after noon
      return t >= 60 && t < 7 * 60 && !/^0/.test(s);
    }
    function plain(m, o) {
      var a = clock(m[o], m[o + 1] || m[o + 2] || m[o + 3]), b = -1;
      if (a < 0) { return null; }
      if (m[o + 4]) { b = clock(m[o + 4], m[o + 5] || m[o + 6] || m[o + 7]); }
      var g = guess(a, m[o]);
      if (g) { a += 720; }
      if (b >= 0 && (guess(b, m[o + 4]) || (g && b < 720))) { b += 720; }
      return { from: a, to: b >= 0 ? b : null, guess: g, fixed: fixed(m[o]) };
    }
    // 3:30pm, 3-4 pm, 9am to noon
    var AP = '(\\d{1,2})(?:[:.](\\d\\d))?\\s?([ap])\\.?\\s?m\\b\\.?';
    function half(h, m, ap) {
      if (+h > 12) { return -1; }
      return (+h % 12) * 60 + (m ? +m : 0) + (ap.toLowerCase() === 'p' ? 720 : 0);
    }
    scan(new RegExp('(?:at |from )?(?:(\\d{1,2})(?:[:.](\\d\\d))?\\s?(?:([ap])\\.?\\s?m\\b\\.?)?' + TO + ')?' + AP, 'gi'), function (m) {
      var end = half(m[4], m[5], m[6]), a;
      if (end < 0) { return null; }
      if (!m[1]) { return { from: end, to: null }; }
      a = half(m[1], m[2], m[3] || m[6]);
      if (!m[3] && a > end) { a -= 720; }
      return a < 0 ? null : { from: a, to: end };
    });
    scan(new RegExp('(?:at |from )?' + AP + TO + '(noon|midday|midnight)', 'gi'), function (m) {
      return { from: half(m[1], m[2], m[3]), to: /night/i.test(m[4]) ? 1440 : 720 };
    });
    scan(new RegExp('(?:at |from )?(\\d{1,2})(?:[:.](\\d\\d))?\\s?' + '(?: ?' + DASH + ' ?|\\s?(?:to|until|till)\\s?)(?:12 )?(noon|midday|midnight)', 'gi'), function (m) {
      var a = clock(m[1], m[2]), night = /night/i.test(m[3]);
      return a < 0 ? null : { from: night && a < 720 ? a + 720 : a, to: night ? 1440 : 720 };
    });
    scan(/(?:at |kl\.? )?(?:12 )?(?:noon|midday)/gi, function () { return { from: 720, to: null }; });
    var KL = '(?:k[lI1i|](?:okk[ae]n?)?\\s?[.:,]?\\s*)(?:ca\\.?\\s*)?';
    // the hour after "kl." must not be the day of a date: "5. kl. 14. januar"
    scan(new RegExp(KL + CLOCK + '(?:' + TO + CLOCK + ')?', 'gi'), function (m) {
      var rest = text.slice(m.index + m[0].length);
      var r = /^\s?\.?\s*([A-Za-z]+)/.exec(rest);
      if (!m[2] && !m[3] && !m[4] && r && MONTHS.hasOwnProperty(r[1].toLowerCase())) { return null; }
      if (/^[.\/]\d/.test(rest)) { return null; }
      return plain(m, 1);
    });
    scan(new RegExp('at (?:(\\d{1,2})[.:]([0-5]\\d)|(\\d{1,2}))(?!\\d|[.:\\/]\\d| ?[-–] ?\\d|\\w)', 'g'), function (m) {
      var h = +(m[1] || m[3]), a = clock(h, m[2]);
      return a < 60 || h > 12 && !m[2] ? null : { from: h < 7 ? a + 720 : a, to: null, guess: h < 7 || !m[2] };
    });
    scan(new RegExp('(?:' + KL + '|at |rundt |ca\\.? )' + HALF + '(?:' + TO + '(?:' + HALF + ')(?! ?\\d))?', 'gi'), word);
    scan(new RegExp('(halv|half past|kvart over|kvart på|quarter past|quarter to)\\s+(' + HALF.split(')?(')[1] +
      '(?:' + TO + '(?:' + HALF + '))?', 'gi'), word);
    function word(m) {
      if (!m[2]) { return null; }
      var a = wordClock(m[1], m[2]), b = m[4] ? wordClock(m[3], m[4]) : null, g = a < 7.5 * 60;
      if (/^(to|en)$/i.test(m[2]) && !/^k/i.test(m[0]) && !m[1]) { return null; }
      if (g) { a += 720; }
      if (b !== null && b < a) { b += 720; }
      return { from: a, to: b, guess: true };
    }
    scan(new RegExp('(\\d{1,2})\\s?o.?clock', 'gi'), function (m) {
      var a = clock(m[1]);
      return a < 0 ? null : { from: a < 420 ? a + 720 : a, to: null, guess: true };
    });
    // 17.30–19.00 and 17.30-19; not 3.3–7.3, and 10.10–11.10 only when nothing better is found (weak)
    scan(new RegExp('([0-9lI|O]{1,2})(?:([.:])([0-5][0-9O])|()())' + '(?: ?' + DASH + ' ?|\\s?(?:til|to|until)\\s?)(\\d{1,2})(?:([.:])([0-5]\\d))?(?![0-9]|[.:\\/]\\d|\\. ?[a-zæøå]{3})', 'gi'), function (m, before, after) {
      if (!m[3] && !m[8]) { return null; }
      if (/[.\/:]/.test(before) || after === '/') { return null; }
      if (!m[3] && m[7] === '.' && +m[8] <= 12) { return null; } // 3-7.03
      var a = clock(m[1], m[3]), b = clock(m[6], m[8]);
      if (a < 0 || b < 0) { return null; }
      var g = guess(a, m[1]);
      if (g) { a += 720; if (b < 720) { b += 720; } } else if (guess(b, m[6]) && b < a) { b += 720; }
      var weak = m[2] !== ':' && m[7] !== ':' && (!m[3] || (+m[3] <= 12 && +m[3] > 0)) && (!m[8] || (+m[8] <= 12 && +m[8] > 0));
      return { from: a, to: b, guess: g, weak: weak };
    });
    scan(/([01]\d|2[0-3])([0-5]\d)\s?[-–—]\s?([01]\d|2[0-3])([0-5]\d)/g, function (m) {
      if (m[1] === '20' && m[3] === '20') { return null; }
      return { from: clock(m[1], m[2]), to: clock(m[3], m[4]) };
    });
    scan(/([0-9lI|]{1,2}):([0-5][0-9O])/g, function (m, before, after) {
      var a = clock(m[1], m[2]), g = guess(a, m[1]);
      return a < 0 || after === ':' ? null : { from: g ? a + 720 : a, to: null, guess: g, fixed: fixed(m[1]) };
    });
    scan(/([0-9lI|]{1,2})[.]([0-5][0-9O])/g, function (m, before, after) {
      if (/[.\/-]/.test(before) || /[.\/]/.test(after) && /\d/.test(text.charAt(m.index + m[0].length + 1))) { return null; }
      var a = clock(m[1], m[2]), g = guess(a, m[1]);
      if (a < 0) { return null; }
      return { from: g ? a + 720 : a, to: null, guess: g, weak: +m[2] > 0 && +m[2] <= 12, lone: true };
    });
    // "Thu 14 Jan  9-11  Coffee", "14.01.2027 | 18-20 | …": bare hours right after a date
    var BARE = new RegExp('((?:\\d{1,2}\\.? ?[a-z]{3,9}\\.?|\\d{1,2}[./]\\d{1,2}(?:[./]20\\d\\d|\\.)?)(?:,? 20\\d\\d)?(?: *[|,:] *| +))(\\d{1,2}) ?' + DASH + ' ?(\\d{1,2})(?!\\d|[.:/]\\d|\\. ?[a-zæøå]|,? ?(?:år|years?|yrs?|trinn|klasse|grades?|[a-z]{3,9}\\.? 20\\d\\d))', 'gi'), q, a0, b0, i0;
    while ((q = BARE.exec(text))) {
      a0 = +q[2]; b0 = +q[3]; i0 = q.index + q[1].length;
      var word0 = /[a-z]{3,9}/i.exec(q[1]), late = a0 < 7;
      if (word0 && !MONTHS.hasOwnProperty(word0[0].toLowerCase()) || word0 && /[-–—]/.test(text.charAt(q.index - 1)) || a0 < 1 || a0 > 22 || b0 > 24 || b0 === a0) { continue; }
      if (late) { a0 += 12; }
      if (b0 <= a0 && b0 <= 12) { b0 += 12; }
      if (b0 <= a0 || b0 - a0 > 12 || out.some(function (o) { return o.i < q.index + q[0].length && i0 < o.e; })) { continue; }
      out.push({ i: i0, e: q.index + q[0].length, from: a0 * 60, to: b0 * 60, guess: late, bare: true });
    }
    out.sort(function (a, b) { return a.i - b.i; });
    return out;
  }

  // ------------------------------------------------------------------------------------------------------- tokens

  function tokenize(text) {
    var re = new RegExp('[0-9|' + LET + '\\u0001]+|\\S', 'g'), m, out = [], end = 0;
    while ((m = re.exec(text))) {
      var s = m[0], at = m.index, gap = text.slice(end, at);
      end = at + s.length;
      // 14th, 14januar, januar14
      var p = /^(\d{1,2})(st|nd|rd|th|de|dje)$/i.exec(s), q = /^(\d{1,2})([A-Za-z]{3,})$/.exec(s);
      var t = { s: s, i: at, e: end, nl: gap.indexOf('\n') >= 0, blank: /\n\s*\n/.test(gap), sp: gap.length > 0, ord: false };
      if (p) {
        t.s = p[1];
        t.ord = true;
      } else if (q && MONTHS.hasOwnProperty(q[2].toLowerCase())) {
        out.push({ s: q[1], i: at, e: at + q[1].length, nl: t.nl, blank: t.blank, sp: t.sp, ord: false });
        t = { s: q[2], i: at + q[1].length, e: end, nl: false, blank: false, sp: false, ord: false };
      }
      q = /^([A-Za-z\u00c0-\u00ff]{3,})(\d{1,4})$/.exec(s); // Februar2027, torsdag14
      if (q && (MONTHS.hasOwnProperty(q[1].toLowerCase()) || DAYS.hasOwnProperty(q[1].toLowerCase()))) {
        out.push({ s: q[1], i: at, e: at + q[1].length, nl: t.nl, blank: t.blank, sp: t.sp, ord: false });
        t = { s: q[2], i: at + q[1].length, e: end, nl: false, blank: false, sp: false, ord: false };
      }
      out.push(t);
    }
    return out;
  }

  // -------------------------------------------------------------------------------------------------------- dates

  var RANGE_WORDS = /^(til|to|through|thru|until|till|tom|–|—|-|‐|‑|−|~)$/;
  var LIST_WORDS = /^(og|and|&|,|samt|\+|eller|or)$/;

  function Finder(text, lang, times) {
    this.text = text;
    this.lang = lang;
    this.tokens = tokenize(text).filter(function (t) { return t.s.indexOf('\u0001') < 0 || (t.hidden = true); });
    this.tokens.forEach(function (t) {
      t.time = times.some(function (c) { return !c.weak && !c.lone && c.i < t.e && t.i < c.e; });
    });
  }

  Finder.prototype.tok = function (p) { return this.tokens[p] || { s: '', i: -1, e: -1, nl: true, blank: true, sp: true, end: true }; };

  Finder.prototype.low = function (p) { return this.tok(p).s.toLowerCase(); };

  Finder.prototype.month = function (p) { // → {m, fixed, spaced, next}
    var a = this.tok(p), b = this.tok(p + 1), c = this.tok(p + 2), joined;
    if (a.end || !/^[A-Za-z0-9|]+$/.test(a.s) || /^\d+$/.test(a.s)) { return null; }
    if (!b.nl && b.sp && /^[A-Za-z]+$/.test(b.s)) {
      joined = (a.s + b.s).toLowerCase();
      if (MONTHS.hasOwnProperty(joined) && joined.length > 4) { return { m: MONTHS[joined], fixed: false, spaced: true, next: p + 2 }; }
    }
    if (b.s === '-' && c.nl) {
      joined = (a.s + c.s).toLowerCase();
      if (MONTHS.hasOwnProperty(joined) && joined.length > 4) { return { m: MONTHS[joined], fixed: false, spaced: true, next: p + 3 }; }
    }
    var m = monthWord(a.s);
    if (!m) { return null; }
    return { m: m.m, fixed: m.fixed, spaced: false, next: p + 1 };
  };

  Finder.prototype.year = function (p) { // after a date: 2027, '27, or -27 → {y, next}
    var a = this.tok(p), b = this.tok(p + 1);
    if (a.nl) { return null; }
    if (/^(?:19\d\d|20[0-4]\d)$/.test(a.s) && !a.time && !(/^[.:]$/.test(b.s) && /^\d\d$/.test(this.tok(p + 2).s) && !b.sp)) { return { y: +a.s, next: p + 1 }; }
    if (/^['’`´]$/.test(a.s) && /^[2-4]\d$/.test(b.s)) { return { y: 2000 + +b.s, next: p + 2 }; }
    return null;
  };

  // One date: [weekday] [den] (14. januar | January 14 | 14.1 | 14/1-27 | 2027-01-14 | 14.) → {.., next}
  Finder.prototype.date = function (p) {
    var from = p, d = { wd: null, fixed: 0, broken: false }, t = this.tok(p), w, n, m, y, a, b, c;
    if (t.time || t.hidden) { return null; }
    w = dayWord(t.s, this.lang, true);
    if (w && !w.plural) {
      d.wd = w.wd;
      d.wdFixed = w.fixed;
      d.wdShort = w.short;
      p++;
      if (/^(kveld|morgen|morgon|ettermiddag|formiddag|evening|morning|afternoon)$/.test(this.low(p))) { p++; }
      while (/^[.,(]$/.test(this.tok(p).s) && !this.tok(p).nl) { p++; }
      if (this.tok(p).nl) { d.broken = true; if (w.short) { return null; } }
      if (this.tok(p).blank) { return null; }
    }
    if (/^(den|the|d)$/.test(this.low(p))) {
      d.the = true;
      p++;
      if (this.low(p - 1) === 'd' && this.tok(p).s === '.') { p++; }
      if (this.tok(p).nl) { d.broken = true; }
    }
    t = this.tok(p);
    if (t.time || t.hidden || t.end) { return null; }
    d.i = this.tok(from).i;

    // January 14(th), 2027
    if (!/^\d+$/.test(t.s) && (m = this.month(p)) && !(m.fixed && w === null)) {
      a = m.next;
      if (this.tok(a).s === '.') { a++; }
      if (/^the$/.test(this.low(a))) { a++; }
      n = !this.tok(a).nl && !this.tok(a).time && number(this.tok(a).s);
      if (n && !n.bare && n.n >= 1 && n.n <= 31 && (this.lang === 'en' || this.tok(a).ord) &&
          !(/^[.:]$/.test(this.tok(a + 1).s) && !this.tok(a + 1).sp && /^\d/.test(this.tok(a + 2).s) && !this.tok(a + 2).sp)) {
        d.d = n.n;
        d.m = m.m;
        d.monthFirst = true;
        d.fixed += (n.fixed ? 1 : 0);
        d.monthFixed = m.fixed;
        d.spaced = m.spaced;
        a++;
        d.next = a;
        if (this.tok(a).s === ',') { a++; }
        if ((y = this.year(a))) { d.y = y.y; d.next = y.next; }
        return d;
      }
      return null;
    }

    // 2027-01-14
    if (/^20\d\d$/.test(t.s) && /^[-.\/]$/.test(this.tok(p + 1).s) && this.tok(p + 3).s === this.tok(p + 1).s &&
        /^\d\d?$/.test(this.tok(p + 2).s) && /^\d\d?$/.test(this.tok(p + 4).s) && !this.tok(p + 1).sp) {
      d.y = +t.s;
      d.m = +this.tok(p + 2).s;
      d.d = +this.tok(p + 4).s;
      d.next = p + 5;
      return d.m <= 12 && d.d <= 31 ? d : null;
    }

    // the fourteenth of January
    a = this.tok(p + 1).s === '-' && !this.tok(p + 1).sp ? 3 : 1;
    b = this.low(p) + (a === 3 ? '-' + this.low(p + 2) : '');
    if (COUNT_WORDS.hasOwnProperty(b) && (m = this.month(p + a + (this.low(p + a) === 'of' ? 1 : 0))) && !m.fixed) {
      d.d = COUNT_WORDS[b];
      d.m = m.m;
      d.next = m.next;
      if ((y = this.year(d.next + (this.tok(d.next).s === ',' ? 1 : 0)))) { d.y = y.y; d.next = y.next; }
      return d;
    }

    n = number(t.s);
    if (!n || n.n > 31 || t.s.length > 2) { return null; }
    d.fixed += n.fixed ? 1 : 0;
    a = this.tok(p + 1);
    b = this.tok(p + 2);
    c = this.tok(p + 3);

    // 14/1, 14.01, 14.1.2027, 14/1-27, 1/14
    if (/^[.\/]$/.test(a.s) && !a.nl && !b.nl && !b.end && !n.bare) {
      var close = !a.sp && !b.sp, n2 = number(b.s);
      if (n2 && b.s.length <= 2 && n2.n >= 1 && n.n >= 1 && (n2.n <= 12 || (n.n <= 12 && a.s === '/')) && !b.time) {
        var sep2 = !c.sp && /^[.\/-]$/.test(c.s), e = this.tok(p + 4), yy = null;
        if (sep2 && !e.sp && /^(20\d\d|[2-4]\d)$/.test(e.s) && !(c.s === '-' && a.s === '.')) { yy = +e.s < 100 ? 2000 + +e.s : +e.s; }
        var dotEnd = c.s === '.' && !c.sp;
        var tail = this.tok(p + 5);
        var longer = sep2 && yy === null && !e.sp && /^\d/.test(e.s) && c.s !== '-';
        if (yy !== null && !tail.sp && /^[.:\/]$/.test(tail.s) && /^\d/.test(this.tok(p + 6).s) && !this.tok(p + 6).sp) { yy = null; }
        if (!longer && (close || (a.s === '.' && !a.sp && (dotEnd || yy !== null || d.wd !== null)))) {
          if (!(n2.bare && (n2.n > 12 || (!d.wd && d.wd !== 0 && b.s !== 'l' && b.s !== 'I')))) {
            d.a = n.n;
            d.b = n2.n;
            d.sep = a.s;
            d.padded = b.s.length === 2;
            d.fixed += n2.fixed ? 1 : 0;
            d.next = p + 3;
            if (yy !== null) {
              d.y = yy;
              d.next = p + 5;
            } else if (dotEnd) {
              d.next = p + 4;
              d.dotEnd = true;
              if ((y = this.year(p + 4))) { d.y = y.y; d.next = y.next; }
            } else if ((y = this.year(p + 3))) {
              d.y = y.y;
              d.next = y.next;
            }
            return d;
          }
        }
      }
    }

    // 02-15-2027
    if (a.s === '-' && c.s === '-' && !a.sp && !b.sp && !c.sp && !this.tok(p + 4).sp && /^\d\d?$/.test(t.s) && /^\d\d?$/.test(b.s) &&
        /^20\d\d$/.test(this.tok(p + 4).s) && n.n >= 1 && +b.s >= 1 && (n.n <= 12 || +b.s <= 12)) {
      d.a = n.n;
      d.b = +b.s;
      d.sep = '/';
      d.y = +this.tok(p + 4).s;
      d.next = p + 5;
      return d;
    }

    // 14. januar 2027, 14th of January
    if (n.n < 1) { return null; }
    var q = p + 1, dot = false;
    if (/^[.,]$/.test(this.tok(q).s) && !this.tok(q).nl) { dot = this.tok(q).s === '.'; q++; }
    if (/^of$/.test(this.low(q))) { q++; }
    if ((m = this.month(q)) && !this.tok(q).blank && !(n.bare && !dot)) {
      var word = this.tok(q).s, line = this.tok(q).nl;
      var heads = line && (this.tok(m.next).nl || (this.year(m.next) && this.tok(this.year(m.next).next).nl));
      var maybe = this.lang === 'en' && word === 'may' && !t.ord && /^(be|not|have|need|bring|also|take|wear|come|only|go|use)$/.test(this.low(m.next));
      var first = this.lang === 'en' && !t.ord && /^\d{1,2}$/.test(this.tok(m.next).s) && !this.tok(m.next).time && !this.tok(m.next).nl; // 5, June 7
      if (!first && !(heads && !dot && d.wd === null) && !maybe && !(word === 'des' && this.lang === 'en') && !(m.fixed && word.length < 4 && !dot)) {
        d.d = n.n;
        d.m = m.m;
        d.monthFixed = m.fixed;
        d.spaced = m.spaced;
        d.broken = d.broken || line;
        d.next = m.next;
        if (this.tok(d.next).s === '.' && !this.tok(d.next).nl && word.length < 5 && !/^(mai|may|mars|juni|june|juli|july)$/i.test(word)) { d.next++; }
        q = d.next;
        if (this.tok(q).s === ',') { q++; }
        if ((y = this.year(q))) { d.y = y.y; d.next = y.next; }
        return d;
      }
    }
    if (d.wdShort && /^[.:]$/.test(a.s) && !a.sp && !b.sp && /^[0-5]\d$/.test(b.s) && n.n < 24) { return null; } // ons 10.15
    // 14. (the month comes from what follows, or from a heading)
    if (n.bare) { return null; }
    d.d = n.n;
    d.only = true;
    d.dot = dot || t.ord;
    d.next = p + (this.tok(p + 1).s === '.' && !this.tok(p + 1).nl && !this.tok(p + 1).sp ? 2 : 1);
    return d;
  };

  Finder.prototype.joiner = function (p) { // between two dates → {range, next} or null
    var s = this.low(p), t = this.tok(p), q = p, range = false, any = false, m;
    if (t.end || t.blank || t.time) { return null; }
    if (t.nl && /^[-–—‐‑−~*+]$/.test(t.s)) { return null; } // the dash is a bullet: a new item in a list
    m = /^(t\.? ?o\.? ?m\.?|til og med|til og med\.|up to and including|up to|og til og med|fram til|frem til|og fram til)(?=[\s\d])/i.exec(this.text.slice(t.i));
    if (m) {
      while (this.tok(q).i < t.i + m[0].length && !this.tok(q).end) { q++; }
      return { range: true, next: q };
    }
    var dash = /^[-–—‐‑−~]$/.test(s);
    while (RANGE_WORDS.test(s) || LIST_WORDS.test(s)) {
      any = true;
      if (RANGE_WORDS.test(s)) { range = true; }
      q++;
      s = this.low(q);
      if (q - p > 2 || this.tok(q).blank) { return null; }
    }
    return any ? { range: range, next: q, dash: dash } : null;
  };

  // Dates that belong together: "3. til 7. mars", "14., 15. og 16. januar", "Jan 14-17"
  Finder.prototype.list = function (p) {
    var first = this.date(p), items, j, d, i, last;
    if (!first) { return null; }
    items = [first];
    while ((j = this.joiner(items[items.length - 1].next))) {
      d = this.date(j.next);
      if (!d) { break; }
      last = items[items.length - 1];
      if (d.only && last.m && !last.monthFirst) { break; }
      if (d.only && last.a) { break; }
      if (d.only && last.monthFirst) {
        var after = this.low(d.next), adj = this.tok(d.next);
        if (/^(am|pm|a|p|:|\/)$/.test(after) || (d.wd === null && !d.dot && !adj.nl && /^[a-z]/.test(adj.s) &&
            !/^(and|to|at|from|is|are|we|for|in|the|will|or|no|there|through)$/.test(after))) { break; }
      }
      d.range = j.range;
      d.dash = j.dash;
      items.push(d);
      if (items.length > 12) { break; }
    }
    if (items[0].only && !items[0].dot && items.some(function (e, k) { return k && e.a && !e.range; })) { return null; } // 08-16, 29.12
    if (items.length > 1 && items[0].only && !items[0].dot && items[0].wd === null && items[1].wd !== null && (!items[1].range || items[1].dash)) { return null; } // Ukc 2, torsdag 14. januar
    // the month from the right (14. og 15. januar) or the left (Jan 14 and 15)
    for (i = items.length - 2; i >= 0; i--) {
      if (items[i].only && !items[i + 1].only) {
        if (items[i + 1].a) {
          items[i].a = items[i].d;
          items[i].b = items[i + 1].b;
          items[i].sep = items[i + 1].sep;
          items[i].borrowed = true;
        } else {
          items[i].m = items[i + 1].m;
        }
        if (items[i + 1].monthFirst) { delete items[i].m; continue; }
        items[i].y = items[i + 1].y;
        items[i].only = false;
      }
    }
    for (i = 1; i < items.length; i++) {
      if (items[i].only && items[i - 1].monthFirst) {
        items[i].m = items[i - 1].m;
        items[i].y = items[i - 1].y;
        items[i].monthFirst = true;
        items[i].only = false;
      }
    }
    for (i = 0; i < items.length - 1; i++) {
      if (!items[i].y && items[i + 1].y && items[i].m && items[i].m <= (items[i + 1].m || 12)) { items[i].y = items[i + 1].y; }
    }
    // "tirsdag 14." followed by nothing useful: only the start of the list, as far as it has a month
    if (items.length > 1 && items[items.length - 1].only && !items[0].only) {
      while (items[items.length - 1].only) { items.pop(); }
    }
    // "14 Jan - 21 Jan - 28 Jan": a dash between each is a list
    if (items.length > 2 && items.slice(1).every(function (e) { return e.dash; })) {
      items.forEach(function (e) { e.range = false; e.listed = true; });
    }
    return items;
  };

  Finder.prototype.week = function (p) { // uke 8, uke 8-9, uke 7 og 8, week 8 → {weeks, next}
    var s = this.low(p), t = this.tok(p), q = p + 1, n, m, weeks;
    if (!/^(uke|uker|uka|veke|veker|veka|week|weeks|wk|ukene|vekene|vekene|uko)$/.test(s) || t.hidden) { return null; }
    if (/^(nr|no|:|\.)$/.test(this.low(q))) { q++; }
    if (this.tok(q).s === '.') { q++; }
    t = this.tok(q);
    n = number(t.s);
    if (!n || n.bare || t.nl || n.n < 1 || n.n > 53 || t.s.length > 2) { return null; }
    if (/^(av|of)$/.test(this.low(q + 1)) || ((/^\d/.test(this.tok(q + 1).s) || this.tok(q + 1).hidden) && !this.tok(q + 1).nl && !this.tok(q + 1).time) || /^(per|pr)$/.test(this.low(p - 1))) { return null; } // 1 av 4; per uke: 1 850 kr
    weeks = [[n.n, n.n]];
    q++;
    while (/^(-|–|—|og|and|til|to|,|&|\/)$/.test(this.low(q)) && !this.tok(q).nl) {
      var k = q + 1;
      if (/^(uke|veke|week)$/.test(this.low(k))) { k++; }
      m = number(this.tok(k).s);
      if (!m || m.bare || this.tok(k).nl || this.tok(k).time || m.n < 1 || m.n > 53 || /^[.\/:]$/.test(this.tok(k + 1).s) && !this.tok(k + 1).sp && /^\d/.test(this.tok(k + 2).s) && !this.tok(k + 2).sp) { break; }
      if (this.month(k + 1) || (this.tok(k + 1).s === '.' && this.month(k + 2))) { break; }
      if (this.low(q) === ',') { // "uke 8, 22.-26. februar": the days of that week
        var far = k + 1;
        while (far < k + 6 && /^(?:[.–—-]|til|to|\d{1,2})$/.test(this.low(far))) { far++; }
        if (far > k + 2 && this.month(far)) { break; }
      }
      if (/^(-|–|—|til|to)$/.test(this.low(q)) || m.n === weeks[weeks.length - 1][1] + 1) { weeks[weeks.length - 1][1] = m.n; } else { weeks.push([m.n, m.n]); }
      q = k + 1;
    }
    return { weeks: weeks, fixed: n.fixed ? 1 : 0, next: q };
  };

  // -------------------------------------------------------------------------------------------------- the whole note

  var MOVED = /(flytt[a-zæøå]{0,4}|forskyves|utsatt|utsett|utsette|utsetje|postpone|moved|rescheduled|postponed|changed)(?![a-zæøå])/i;
  var CANCELLED = /(avlys(?:t|e|es|ast|ing|ning|er)(?![a-zæøå])|må (?:vi )?(?:dessverre |diverre )?(?:utsette|utsetje)|(?:have|had) to postpone|ny dato (?:kommer|kjem)|new date (?:to|will) (?:follow|be)|(?:to|must|have) cancel(?![a-z])|(?:er |blir |vert |blitt )?innstilt|utgår|går ut(?![a-zæøå])|cancel(?:led|ed|lation)|called off|(?:postponed|utsatt|utsett) (?:until further|på ubestemt|til videre|inntil videre)|(?:blir|vert) (?:det )?(?:dessverre |diverre )?(?:ikke noe|ikkje noko) av|(?:blir|vert|kan|vil) (?:dessverre |diverre )?(?:ikke|ikkje) (?:bli |verte )?(?:gjennomfør|arranger|holdt|avholdt|noe av|noko av)[a-zæøå]*|(?:will not|won't|cannot|can't) (?:now |be )?(?:take place|taking place|go ahead|going ahead|be held|held|happen|run)|no longer (?:take|taking|be|going|happening|on)[a-z ]{0,14})/i;
  // the same without the usual word: "settes på vent", "faller bort", "is off", "we are unable to hold"
  var DROPPED = /(på vent(?![a-zæøå])|på is(?![a-zæøå])|(?:faller|fell|går) (?:dessverre |diverre )?(?:bort|ut|vekk)(?![a-zæøå])|dropp(?:es|er|et|ast)|sløyf|stryk(?:es|er)|strøket|strøke(?![a-zæøå])|struk(?:ket|et)|skrinl|står over|stå over|(?:får|klarer|greier|kan|kommer) (?:vi )?(?:dessverre |diverre )?(?:ikke|ikkje) (?:til(?![a-zæøå]| å)|å |holde|halde|arrangere|gjennomføre|ha |tilby|møtes)|(?:blir|vert) (?:det )?(?:dessverre |diverre )?(?:ingen|inga|ikke|ikkje)[^.!?]*(?:likevel|planlagt|allikevel)|(?:is|are|now|be) off(?![a-z])|ute av (?:drift|funksjon)|annen løsning|annan løysing|out of order|scrapped|dropped|shelved|on hold|abandoned|(?:unable|not able) to (?:hold|host|run|offer|go|have|do|put)|(?:can|could) (?:not|no longer) (?:hold|host|run|offer|go|have)|(?:can't|cannot) (?:hold|host|run|offer|go|have)|not (?:be )?(?:going ahead|happening|running|taking place)|skulle (?:ha |egentlig |eigentleg )?(?:vært|vore|hatt|holdt|gått)|(?:was|were) (?:due|supposed|meant|planned|going|originally)|(?:opprinnelig|opphavleg|originally) |call(?:ed|ing)? (?:it |[a-z']+ )?off|(?:won't|will not) be (?:any|a|an|held|able)|(?:ikke|ikkje) (?:nok|mulig|mogleg|råd)|not enough|too few|for få|(?:må|have to|has to) (?:vi )?(?:dessverre )?(?:la |vente|wait|gå over)|en annen gang|ein annan gong|(?:some|an)other (?:time|day)|hopper? over|avblås|skipp(?:ed|ing)|no longer|(?:ikke|ikkje|not) (?:la(?:r|te)? seg |possible to )?(?:gjennomfør|arranger))/i;
  var WRITTEN_WORDS = /(?:oppdatert|publisert|updated|published|revised|revidert|endret|kl|av|by)/gi;
  var SENDER = /(?:skole|skule|barnehage|kommune|school|nursery|kindergarten|academy|college|primary|council|kontor|office|sfo|fau|pta)\W*$/i;
  var THANKS = /(?:^|[^a-zæøå])(?:takk (?:for|til)|takker|tusen takk|thank you|thanks)(?![a-zæøå])/i;
  var STANDING = /(?:^|[^a-zæøå])(?:meny|menyen|middag|middager|middagsplan|lunsj|lunsjmeny|menu|lunch|dinner|dinners|meals|faste (?:dager|aktiviteter|aktivitetar)|faste|hver uke|kvar veke|every week|weekly|regular)(?![a-zæøå])/i;
  var SIDE = /^\W*(?:dørene|dører|døren|doors?|sted|stad|(?:hvor|kor)(?=\s*:)|where|place|venue|tickets?|billett(?:er|ene)?|entr[ée]|inngang|inngangspenger|pris|price|cost|admission|entry|kr|£)(?![a-zæøåé])/i;
  // it can no longer be joined
  var FULL = /(?:fully booked|sold out|utsolgt|utseld|fulltegnet|fullteikna|fullbooket|(?:er|is|now|nå|no) (?:helt |already |allerede |dessverre )?full(?:t|e)?(?![a-zæøå])|ingen (?:ledige )?plasser igjen|no (?:places|spaces|spots|tickets) left)/i;
  var BYLINE = /(?:^|[^a-zæøå])(?:rektor|styre\w*|leder|leiar|lærer|sekretær\w*|redaksjon\w*|redaktør|admin\w*|webansvarlig|kontoret|trener|nyhe(?:t|ter)|nyhende|aktuelt|nytt|artikkel|news|update[ds]?|oppdatert|lagt ut|publi\w+|posted|blog|article|head ?teacher|principal|secretary|editor|office|coach|staff|min read|read)(?![a-zæøå])/i;
  var VENUE = /^(?!open |åpen |åpent |new |ny )(?:(?:i|in|at|på|the) )?(?:[a-zæøå0-9'’.-]+ ){0,3}[a-zæøå]*(?:hall|hallen|sal|salen|aula|aulaen|kantina|kantinen|bibliotek|biblioteket|library|gym|gymnasium|auditorium|cafeteria|canteen|park|parken|huset|klasserom|klasserommet|room ?\w*|rom \w+|playground|skolegården|church|kirka|kirken|centre|center|stadium|banen|field)$/i;
  var MESSAGE = /(?:^|[^a-zæøå])(?:reminder|message|information|info|informasjon|update|notice|letter|news|summary|notes? (?:on|about|from)|words? (?:on|about|from)|beskjed|melding|påminnelse|oppsummering|orientering|brev|nytt fra|spørsmål|questions|policy|rutiner|regler|rules|om|about|regarding|ang\.?|angående|ordet)(?![a-zæøå])/i;
  var EVENT_ING = /(?:meeting|training|swimming|skating|reading|trening|bading|svømming|symjing|øving|samling|avslutning|forestilling|førestilling|utstilling|åpning|opning|opening|feiring|markering|baking|utflytting|overnatting|grilling|rydding|oppvisning|høytlesning|generalforsamling|vaksinering|fotografering)(?:en|s)?(?![a-zæøå])/i;
  // "Children must be 5 by 31 August", "fylt 6 år innen 1. mai": who may come, not when
  var AGE = /(?:^|[^a-zæøå0-9])(?:fylt|fyller|fylle|født|fødd|born|aged?|turn(?:s|ed|ing)?|(?:be|are|is) (?:at least )?\d{1,2}|\d{1,2} (?:år|years?(?: old)?))(?![a-zæøå])[^.!?]{0,40}(?:innen|før|by|before)\s*(?:den |the )?$/i;
  // what is left when the times that were read are taken away
  var CLOCKISH = /(?:^|[^a-zæøå])(?:kl|klokk[ae]n?|o.?clock|[ap]\.?m|halv|kvart|quarter|half past|presis|sharp|noon|(?:at|starter|begynner|åpner|opens?|starts?|fra|from|til|until|vi starter|we start) (?:\d|en|ett|to|tre|fire|fem|seks|sju|syv|åtte|ni|ti|elleve|tolv|tretten|fjorten|femten|seksten|sytten|atten|nitten|tjue|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve))(?![a-zæøå])|\d(?:ish)|(?:^|\s)[\dlIoO]{1,2}[:.][\dlIoO]{1,2}(?![\w.])/i;
  var FOOD = /(?:suppe|gryte|grateng|kaker|kake(?![a-zæøå])|pølse|fisk|laks|torsk|sei(?![a-zæøå])|kylling|kjøtt|karbonad|lapskaus|pasta|spag|pizza|taco|ris(?![a-zæøå])|grøt|vaffel|vafler|omelett|salat|burger|brød|potet|koteletter|biff|wok|curry|soup|stew|roast|chicken|beef|pork|lamb|fish|salmon|potato|meatball|sausage|casserole|risotto|noodle|omelette|sandwich|\bpie\b|lasagn|salad|rice(?![a-z])|beans|pancake|pannekak|cheese|curry)/i;
  var HARMLESS = /(?:no need|no cost|no charge|no later than|no uniform|no booking|not necessary|(?:do not|don't) forget|(?:ikke|ikkje) (?:glem|gløym|nødvendig|naudsynt)|(?:trenger|trengs|treng|trengst) (?:ikke|ikkje)|ingen påmelding|ikke senere enn|no school|no classes)(?![a-zæøå])/gi;
  // the words of a plain announcement, see `announced`
  var SAYS = /^(?:er det|er vi|er skolen|er barnehagen|blir det|blir vi|vert det|har vi|har skolen|har klassen|skal vi|skal|kommer|kjem|starter|startar|begynner|byrjar|åpner|opnar|feirer|inviterer|arrangerer|holder|holdes|avholdes|arrangeres|foregår|serveres|serverer|selger|spiller|synger|viser|besøker|møtes|drar|reiser|går (?:vi|turen|barna|elevene)|tar vi|får vi|we have|we are (?:having|going|holding|off to)|we will|we'll|there is|there will be|there's|is|the [a-z]+ (?:opens|starts|begins))(?![a-zæøå])/i;
  var VERB = /(?:^| )(?:har|hadde|er|var|ble|blei|vart|blir|må|måtte|kan|kunne|skal|skulle|vil|får|fikk|fekk|går|gikk|gjekk|mangler|has|have|had|is|are|was|were|will|must|can|got|did|do|does|went|gets|be)(?![a-zæøå])/i;
  // "skolen er stengt", "our class will be visiting": these verbs are plain
  var COMING = /(?:^| )(?:(?:skolen |skulen |barnehagen |sfo |the school |school )?(?:er|is|are|will be) (?:stengt|stengd|closed|open|åpen|åpent|fri)|will be [a-z]+ing|will (?:have|visit|hold|start|go|take|open|celebrate)|får (?:vi|alle|elevene|barna) (?:besøk|fri)|skal)(?![a-zæøå])/gi;
  var LEAD = /^(?:.{0,40}(?:le[t] you know|inform you|invite you|remind you|invitere|informere|minne|minner|note|obs|merk|see you|se dere)(?: (?:that|om at|om|at|til|to|on|på))?|(?:reminder|påminnelse|husk|remember)[ :]+(?:at |that )?|(?:du|dere|you) (?:har|have) (?:fått|received|been given|got) )/i;
  var PLANNED = /(?:^|[^a-zæøå])(?:inviterer|velkommen|velkomen|welcome|join us|avholdes|holdes|haldast|arrangeres|takes? place|will be held|skal vi|har vi|we have|blir det|er det)(?![a-zæøå])/i;
  // whose date is that of the text: "18. januar 2027 skriver rektor til alle hjem"
  var WRITES = /(?:^|[^a-zæøå])(?:skriver|skriv|informerer|melder|opplyser|kunngjør|vedtar|vedtok|bekrefter|meddeler|sender|writes?|informs?|announces?|reports|confirms|issued|published|publisert|oppdatert|endret|updated|sender ut|i dag|today|as of|per dags dato)(?![a-zæøå])/i;
  var PLACE = /^(?:between|mellom|der|hvor|kor|where|when|starting|starts|starter|beginning|begins|until|hele dagen|all day|som vanlig|as usual|inkl|gratis|free|tema|theme|både|alle|everyone|klokk[ae]n?|i|på|ved|hos|til|for|fra|frå|med|under|in|at|on|from|to|for|with|by|kl|the main|room|rom|\(|\d)(?![a-zæøå])/i;
  var DONE = /(?:^| )(?:har|have|has|had|hadde|we've|we'd)(?: [a-zæøå]+ly)? (?:[a-zæøå]*(?:et|tt|dd|ed)|lost|run|been|no|null|mista|avtalt)(?![a-zæøå])/i;
  // "is", "er": only at the end, or before what a day can be
  var STATE = /(?:^| )(?:er|is|are|blir|vert)(?= (?!(?:being|på|den|det|the|on|i|in|at|from|fra|til|to|stengt|stengd|closed|open|åpen|åpent|ope|fri|due|back|holdt|held|scheduled|planned|planlagt|satt|invited|invitert|velkomm?en|velkomne|welcome|no|our|a|an|en|et|ei|vår|dugnad|having|going|holding|visiting|starting|coming|kommende|neste|next|first|første|last|siste)(?![a-zæøå])))/i;
  // the next sentence says something was done with it: "Begge deler er …", "It has been …"
  var BACK = /^\W*(?:begge|alt|alle(?: to| tre)?|den|dette|denne|disse|desse|de|dei|it|this|both|all|they|these)(?: [a-zæøå]+){0,2} (?:er|ble|blir|må|is|are|was|were|will|must|has|have)(?: [a-zæøå]+)? (?!invit|velkom|welcom|planned|planlagt|organis|organiz|included|inkludert|required)[a-zæøå]+(?:et|tt|gt|ed|led|en|off|ut|bort)(?![a-zæøå])/i;
  var WITHDRAW = /(?:^|[^a-zæøå])(?:stryk|slett|fjern|ignore|delete|remove|cross out|scrap|forget|glem at|disregard)(?![a-zæøå])/i;
  // a sentence with these says more than when: a reason, a contrast, a wait
  var TROUBLE = /(?:^|[^a-zæøå])(men|but|however|derfor|difor|fordi|because|grunnet|på grunn av|pga|due to|owing to|dessverre|diverre|unfortunately|regret|sorry|beklager|sykdom|syk|sjuk|ill|illness|vente|wait|senere|seinare|later|måtte|had to|likevel|heller|rather|until further|tidligere|tidlegare|previously|endring|change|changes|changed|nei|usikker|avhengig|depends?|depending|nok|enough|klarte|managed)(?![a-zæøå])/i;
  var DOUBT = /(?:^|[^a-zæøå])(kanskje|muligens|truleg|trolig|sannsynligvis|vurderer|vurderar|tentativ[a-z]*|foreløpig|førebels|forslag|foreslår|ikke bestemt|ikkje bestemt|håper|vonar|håpar|enten|anten|eller|maybe|perhaps|possibly|probably|may (?!\d)|might|could|provisional(?:ly)?|tbc|to be confirmed|proposed|hope|hoping|either|or|unsure|not (?:yet )?(?:decided|confirmed)|subject to)(?![a-zæøå])/i;
  var NOT = /(?:^|[^a-zæøå])(ikke|ikkje|ingen|inga|not|no longer|never|aldri|unable|istedenfor|i stedet|i staden|instead|no(?! (?:school|class)))(?![a-zæøå])/i;
  var CHANGES = /(framskynd|fremskynd|brought forward|put back|pushed (?:back|to)|now (?:on|be)|ny dato|nye datoen|new date|endret|endra|bytte|erstatt|i stedet|i staden|instead)/i;
  var IS = /(?:^|[^a-zæøå])(er|blir|vert|holdes|haldast|avholdes|arrangeres|arrangerer|arrangerast|inviterer|velkomm?en|gjennomføres|skal|har|drar|går|reiser|feirer|starter|startar|begynner|byrjar|slutter|kommer|kjem|leveres?|is|are|will|starts?|begins?|ends?|reopens?|closes?|due|join|welcome|takes? place|have|return|needs?)(?![a-zæøå])/i;
  var IF = /(?:^|[^a-zæøå])(?:hvis|dersom|såfremt|så sant|forutsatt|om været|om vêret|ved (?:dårlig|dårleg|mye|mykje)|if|in case|in the event|unless|may be|might be|kan bli|risikerer)(?![a-zæøå])/i;
  var REFERS = /(?:^|[^a-zæøå])(viser til|visar til|vises til|jf\.?|jmf\.?|ref\.|(?:resultat[a-zæøå]*|bilde[a-zæøå]*|bilete|referat|fotografier|results|photos|pictures|minutes|feedback) (?:fra|frå|from|of)|takk(?:er|ar)? for|(?:as|som) (?:we|vi) (?:wrote|said|told|informed|sent|skrev|skreiv|sendte|sa|informerte|meldte)|(?:we|vi) (?:wrote|informed|skrev|skreiv|sendte ut)|(?:skrev|skreiv|sendte) vi|(?:takk|thank you|thanks) (?:til|to) (?:alle|everyone|all)|with reference to|refer(?:s|ring)? to|further to|following (?:the|our|on)|thank you (?:all )?(?:so much |very much )?for|thanks (?:to .{0,40})?for|as (?:discussed|agreed|mentioned)|vedtatt|vedteke|siden|sidan|since|sist|sist oppdatert|last year|i fjor|forrige|førre|last (?:week|month)|earlier letter|brev (?:av|datert)|letter (?:of|dated)|dated|datert)(?![a-zæøå])/i;
  var PAST = /(^|[^a-zæøå])(var|vært|vore|been|ble|blei|vart|hadde|gikk|gjekk|was|were|had|went|took place|enjoyed|raised)(?![a-zæøå])/i;
  // told as something that has been: "vi besøkte", "we welcomed", "den fine turen vi hadde"
  var TOLD = /(?:^|[^a-zæøå])(?:(?:vi|dei|de|barna|borna|elevene|elevane|klassen|skolen|skulen|barnehagen|alle|mange|det) (?:[a-zæøå]+ )?(?:besøkte|vitja|feiret|feira|feirte|lagde|laga|lagte|dro|drog|reiste|møtte|lærte|startet|starta|fikk|fekk|kom|så|såg|deltok|sang|song|markerte|gjennomførte|arrangerte|hentet|henta|spiste|åt|koste|storkoste|gledet|gleda|begynte|byrja|hadde|gikk|gjekk|var|tok|samlet|samla|vant|ønsket|ønskte|satte|holdt|heldt)|(?:we|they|children|pupils|students|class|school|everyone|staff|year \w+) (?:all |have |has |also |really )?(?:visited|welcomed|celebrated|attended|enjoyed|raised|learned|learnt|started|finished|watched|explored|performed|collected|planted|cooked|baked|played|travelled|traveled|walked|received|managed|tried|joined|shared|completed|discussed|worked|helped|listened|danced|painted|arrived|hosted|organised|organized|loved|took|held|made|came|went|had|saw|sang|won|met|began|gave|got|spent|were|was)|(?:besøkte|feiret|feira|begynte|byrja|startet|starta|hadde|gikk|gjekk|var|lagde|dro|reiste|møtte|lærte|fikk|fekk) (?:vi|barna|borna|elevene|elevane|dei|de|klassen|mange)|(?:that|who|som) (?:won|came|attended|took|joined|vant|kom|deltok|var|hjalp)|ga (?:oss )?(?:hele )?\d|(?:i går|i gjår|i fjor|sist (?:uke|uka|veke)|forrige|førre|yesterday|last (?:week|month|term|night|monday|tuesday|wednesday|thursday|friday)|earlier this))(?![a-zæøå])/i;
  // was/ble/has been, but about something still to come: "er blitt flyttet til", "has been set for"
  var ARRANGED = /(?:ble|blei|vart|blitt|vorte|been|was|were) (?:nå |no |now )?(?:flytt|satt|sett|bestemt|utsatt|utsett|moved|set|booked|arranged|scheduled|postponed|rescheduled|changed|cancel|avlyst|confirmed|planlagt)/i;
  var ISSUE = /(?:nyhetsbrev|nyheitsbrev|ukebrev|vekebrev|månedsbrev|månadsbrev|ukenytt|ukeslutt|ukeinfo|ukesinfo|oppdatering|update|fredagshilsen|helgehilsen|månedsnytt|newsletter|news|bulletin|issue|edition|utgave|utgåve|årgang|volume|vol|gazette|avis|skoleavis|information letter|informasjonsskriv|infoskriv|referat|minutes|brev|letter)(?![a-zæøå])/i;
  // things that last, so a long time from – to is likely
  var LASTS = /(ferie|termin|semester|halvår|periode|stengt|stengd|fri(?![a-zæøå])|utstilling|kurs|prosjekt|påmelding|leir|skoleår|term(?![a-z])|break|holiday|closed|exhibition|course|project|season|sesong|every|hver|kvar|camp|half|vacation|recess|registration|åpent|ope|open|praksis|permisjon|innsamling|kampanje|challenge|autumn|spring|summer|winter|høst|haust|vår|sommer|vinter|jul|påske|christmas|easter|month|måned|window|period|exam|eksamen|week|uke|veke)/i;
  var WRITTEN = /^\W*(?:skrevet|skrive|sendt|utsendt|oppdatert|sist oppdatert|sist endret|revidert|publisert|utskrift|skrevet ut|printed|updated|last updated|revised|issued|published|sent|posted|date of issue|letter date|vår dato|our date)(?![a-zæøå])/i;
  var DATE_LABEL = /^\W*(?:dato|date)\s*[:.]?\s*$/i;
  var LABEL = /^\W*(?:dato|når|tid|tidspunkt|klokkeslett|kl|klokka|klokken|sted|stad|hvor|kor|oppmøte|date|dates|when|time|times|where|place|venue|location|day|dag|datoer|datoar)\s*(?:og (?:tid|klokkeslett|sted|stad)|and (?:time|place)|\/\s*tid)?\s*[:.–-]*\s*$/i;
  var TIME_LABEL = /^\W*(?:tid|tidspunkt|klokkeslett|kl|k[lI1]\.?|klokka|klokken|når|time|when|start|oppmøte|starts?|begins?|dører|doors)(?![a-zæøå])/i;
  var ANY_LABEL = /^\W*(?:dato|når|tid|tidspunkt|klokkeslett|sted|stad|hvor|kor|date|when|time|where|place|venue|location|pris|cost|price|kostnad|kontakt|contact)\s*[:]/i;
  var PLAN = /(månedsplan|månadsplan|ukeplan|vekeplan|ukebrev|vekebrev|månedsbrev|månadsbrev|lekseplan|arbeidsplan|årsplan|halvårsplan|nyhetsbrev|[a-zæøå]*brev(?![a-zæøå])|nyheitsbrev|newsletter|calendar|kalender|viktige dato|important dates|key dates|dates for|dato(?:er|ar|ene)? |datoer|datoar|terminliste|skolerut[ea]|skulerut[ea]|weekly plan|diary dates|upcoming|kommende|aktivitet(?:er|ar)|activities|events|hva skjer|kva skjer|what.s on|program|informasjon|information|ferie og fridager|term dates|schedule|homework|lekser|overview|oversikt)/i;
  var GREETING = /^\W*(?:hei|heisann|kjære|kjæra|til (?:alle|foreldre|foresatte|føresette)|dear|hello|hi|hilsen|helsing|med vennlig|med venleg|vennlig hilsen|mvh|vh|best regards|kind regards|regards|sincerely|yours|thank you|thanks|tusen takk|takk)(?![a-zæøå])/i;
  var BRING = /(husk(?! (?:at|foreldre|møte|frist|å melde))|hugs(?! (?:at|foreldre|møte|frist|å melde))|ta (?:gjerne |også )?med|ha med|tek med|tar med|må ha|treng|trenger|pakk|pack|bring|remember(?! that| to (?:sign|register|return))|don.t forget|wear|kle (?:dere|barna|dykk|deg)|matpakke|klær|klede|packed lunch|drikke(?:flaske)?|medbring|lag varme)/i;
  var DEADLINE = /(frist|fristen|innen|innan|senest|seinast|deadline|due|no later than|rsvp|(?:returned?|reply|respond|sign up|register|pay|payment|booked|book|submit|hand in|in|back|tilbake|svar|påmelding|meld|betal\w*|lever\w*)[^.]{0,40} (?:by|before|before|før))(?![a-zæøå])/i;
  var BY = /(?:^|[^a-zæøå])(by|before|innen|innan|senest|seinast|før)\s*(?:the|den)?\s*$/i;
  var EVERY = /(?:^|[^a-zæøå])(hver|kvar|alle|every|each|annenhver|annankvar|every other)\s*$/i;

  function reader(text, opt) {
    text = String(text || '').replace(/\r\n?/g, '\n').replace(/[\u00a0\u2000-\u200a\u202f\t]/g, ' ').replace(/[\u200b\ufeff\u00ad]/g, '')
      .replace(/([A-Za-z0-9]) ([.,:;])(?=\s|$)/g, '$1$2').replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d\u201e]/g, '"')
      .replace(/^.*\|.*\|.*$/gm, function (l) { return /[A-Za-zÀ-ÿ]{2}\s*\|/.test(l) ? l.replace(/ *\| */g, ' | ') : l; }); // a table, not the figure 1
    var today = dayOf(+opt.today.slice(0, 4), +opt.today.slice(5, 7), +opt.today.slice(8, 10));
    var lang = language(text, opt.lang);
    var say = opt.lang === 'nb' || opt.lang === 'nn' || opt.lang === 'no' || (!opt.lang && lang === 'nb') ? 'nb' : 'en';
    var hidden = hide(text);
    // the rows of a month drawn as a table: "11 12 13 14 15". A name in it cannot be tied to its day.
    var grid = {}, gridRows = 0;
    text.split('\n').forEach(function (l, n) {
      var nums = l.match(/\d+/g) || [], up = 0;
      if (nums.length < 3 || /\d\s?[.:\/]\s?\d|\d{3}/.test(l.replace(/20\d\d/, ''))) { return; }
      nums.forEach(function (q, k) { if (k && +q === +nums[k - 1] + 1) { up++; } });
      if (up >= 2 && up >= nums.length - 3 && /(?:^|[^\d])\d{1,2}(?:[\s|]+[a-zæøå]{0,3}[\s|]*\d{1,2}){2}/i.test(l)) { grid[n] = true; gridRows++; }
    });
    if (gridRows > 1) {
      hidden = hidden.split('\n').map(function (l, n) {
        // and the short rows at its edges: "1 2", "29 30 31"
        return grid[n] || (/^[\s|]*\d{1,2}(?:[\s|]+\d{1,2})*[\s|]*$/.test(l) && [1, 2, 3].some(function (k) { return grid[n - k] || grid[n + k]; })) ? l.replace(/\d/g, '\u0001') : l;
      }).join('\n');
    }
    // "1.1 Cups 1.2 Plates 2.1 Floor" is numbering
    var numbered = hidden.match(/(?:^|\s)\d{1,2}\.\d{1,2}\.? (?=[A-ZÆØÅ])/g) || [];
    if (numbered.length > 2 && numbered.some(function (q, k) {
      var u = q.trim().split('.'), v = (numbered[k + 1] || '0.0').trim().split('.');
      return u[0] === v[0] && +u[1] < 4 && +v[1] === +u[1] + 1;
    })) { hidden = hidden.replace(/(^|\s)\d{1,2}\.\d{1,2}(?=\.? [A-ZÆØÅ])/g, function (q, c0) { return c0 + q.slice(c0.length).replace(/./g, '\u0001'); }); }
    // "14./15. mars" and "26./27./28. februar" are "14.-15." and "26.-28."; "3./10. mars" is "3., 10."
    hidden = hidden.replace(/(^|[^\d.\/])(\d{1,2})\.?((?:\/\d{1,2}\.?)+)(?= ?([a-zæøå]{3,9}))/gi, function (q, c0, one1, rest, word) {
      var days1 = (one1 + rest).match(/\d+/g), last1 = days1[days1.length - 1];
      if (!MONTHS.hasOwnProperty(word.toLowerCase()) || +days1[0] > 31 || +last1 > 31) { return q; }
      if (days1.every(function (z, k) { return !k || +z === +days1[k - 1] + 1; })) {
        var cut1 = q.lastIndexOf('/');
        return q.slice(0, q.indexOf('/')) + '-' + q.slice(q.indexOf('/') + 1, cut1 + 1).replace(/./g, ' ') + q.slice(cut1 + 1);
      }
      return q.replace(/\//g, ',');
    });
    var times = findTimes(hidden);
    var finder = new Finder(hidden, lang, times);
    var lines = text.split('\n'), starts = [], i, at = 0;
    for (i = 0; i < lines.length; i++) { starts.push(at); at += lines[i].length + 1; }

    function lineOf(pos) {
      var a = 0, b = starts.length - 1, c;
      while (a < b) { c = (a + b + 1) >> 1; if (starts[c] <= pos) { a = c; } else { b = c - 1; } }
      return a;
    }
    function tell(nb, en) { return say === 'nb' ? nb : en; }
    function dateName(n) {
      var p = parts(n);
      return say === 'nb' ? p.d + '. ' + MONTH_NB[p.m - 1] + ' ' + p.y : p.d + ' ' + MONTH_EN[p.m - 1] + ' ' + p.y;
    }
    function dayName(w) { return (say === 'nb' ? DAY_NB : DAY_EN)[w]; }

    // ------------------------------------------------------------------ find the mentions

    // A mention: {i, e, kind, items: [date…] | weeks | wd | …}
    var mentions = [], p = 0, t, m, k, list, w, w2, mon;
    var toks = finder.tokens;

    function push(kind, a, b, more) {
      var x = more || {};
      x.kind = kind;
      x.i = toks[a].i;
      x.e = toks[b - 1].e;
      x.line = lineOf(x.i);
      x.lastLine = lineOf(x.e - 1);
      mentions.push(x);
      return b;
    }

    var ORDINAL = { 'første': 1, fyrste: 1, first: 1, '1': 1, andre: 2, second: 2, '2': 2, tredje: 3, third: 3, '3': 3, fjerde: 4, fourth: 4, '4': 4, siste: -1, last: -1 };

    while (p < toks.length) {
      t = toks[p];
      if (t.hidden || t.time) { p++; continue; }
      var low = t.s.toLowerCase(), nextLow = finder.low(p + 1);

      // week of May 5, uken 3.–7. mars
      if (/^(week|uken|uka|veka|w)$/.test(low)) {
        k = p + 1;
        if (low === 'w' && finder.tok(k).s === '/' && finder.low(k + 1) === 'c') { k += 2; }
        while (/^(of|beginning|commencing|starting|from|fra|frå|med|og|som|that|which|starter|startar|begynner|byrjar|starts|begins|den|the)$/.test(finder.low(k))) { k++; }
        if (k > p + 1 || low !== 'week') {
          list = k > p + 1 || /^\d/.test(finder.tok(k).s) ? finder.list(k) : null;
          if (list && (list[0].m || list[0].a)) {
            p = push('dates', p, list[list.length - 1].next, { items: list, weekOf: list.length === 1, weekSpan: list.length === 2 && !!list[1].range });
            continue;
          }
        }
      }
      if ((w = finder.week(p))) {
        w2 = null;
        k = w.next;
        while (/^(,|:|-|–|på|on|\()$/.test(finder.low(k)) && !finder.tok(k).nl) { k++; }
        if (!finder.tok(k).nl && w.weeks.length === 1 && w.weeks[0][0] === w.weeks[0][1] && (w2 = dayWord(finder.tok(k).s, lang, false)) && !w2.plural && w2.wd >= 0 &&
            !(finder.date(k) && (finder.date(k).m || finder.date(k).a))) {
          p = push('weekday', p, k + 1, { wd: w2.wd, week: w.weeks[0][0] });
        } else {
          p = push('week', p, w.next, w);
        }
        continue;
      }
      // the first Monday in March, siste fredag i januar
      if (ORDINAL.hasOwnProperty(low)) {
        k = p + 1;
        if (finder.tok(k).s === '.') { k++; }
        w = dayWord(finder.tok(k).s, lang, false);
        if (w && !w.plural && w.wd >= 0 && /^(i|in|of|1|l|\|)$/.test(finder.low(k + 1)) && (mon = finder.month(k + 2))) {
          p = push('nth', p, mon.next, { wd: w.wd, nth: ORDINAL[low], m: mon.m, year: finder.year(mon.next) });
          continue;
        }
      }
      w = dayWord(t.s, lang, false);
      // Fridays in January, hver onsdag i mars; torsdag i uke 12
      if (w && w.wd >= 0) {
        k = p + 1;
        while (/^(i|in|of|,|\()$/.test(finder.low(k)) && k < p + 3 && !finder.tok(k).nl) { k++; }
        var before = hidden.slice(Math.max(0, t.i - 16), t.i);
        if (!finder.tok(k).nl && !w.plural && (w2 = finder.week(k)) && w2.weeks.length === 1) {
          p = push('weekday', p, w2.next, { wd: w.wd, week: w2.weeks[0][0], fixed: w2.fixed });
          continue;
        }
        if (/^(i|in)$/.test(finder.low(p + 1)) && (w.plural || EVERY.test(before)) && (w2 = finder.week(p + 2))) {
          p = push('every', p, w2.next, { wd: w.wd, months: [], weeks: w2.weeks });
          continue;
        }
        if (/^(i|in|of)$/.test(finder.low(p + 1)) && (w.plural || EVERY.test(before))) {
          var months = [];
          k = p + 2;
          while ((mon = finder.month(k)) && !finder.tok(k).nl) {
            months.push(mon.m);
            k = mon.next;
            if (/^(og|and|,)$/.test(finder.low(k)) && finder.month(k + 1)) { k++; } else { break; }
          }
          if (months.length) {
            var yr = finder.year(k);
            p = push('every', p, yr ? yr.next : k, { wd: w.wd, months: months, year: yr });
            continue;
          }
        }
      }
      list = finder.list(p);
      if (list && !list[0].only) {
        p = push('dates', p, list[list.length - 1].next, { items: list });
        continue;
      }
      if (list && list[0].only) {
        var wd0 = finder.tok(list[0].next);
        if (list.length === 1 && list[0].wd === null && !wd0.nl && /^[\W_]*$/.test(hidden.slice(starts[lineOf(t.i)], t.i)) && (w2 = dayWord(wd0.s, lang, true)) && !w2.plural && w2.wd >= 0 && !finder.tok(list[0].next + 1).time) {
          list[0].wd = w2.wd;
          list[0].wdFixed = w2.fixed;
          list[0].next++;
          list[0].dot = true;
        }
        // "tirsdag 14." or "den 14." or, under the name of a month, a row that starts with a number
        var startOfLine = /^[\W_]*$/.test(hidden.slice(starts[lineOf(t.i)], t.i));
        var lastOne = list[list.length - 1], afterTok = finder.tok(lastOne.next), strong = list[0].wd !== null || (list[0].the && list[0].dot);
        var unit = !afterTok.nl && !afterTok.end && /^[\/:°%]$/.test(afterTok.s);
        var lineHead = hidden.slice(starts[lineOf(t.i)], t.i), headMonth = /^\W*([A-Za-zÀ-ÿ]{3,9})(?:\s+20\d\d)?\s*[:–—-]/.exec(lineHead);
        var inline = headMonth && MONTHS.hasOwnProperty(headMonth[1].toLowerCase()) && /(?:[:;,–—-]|\.|og|and)\s*$/.test(lineHead);
        if (!unit && inline && !strong) {
          p = push('days', p, lastOne.next, { items: list, strong: false, row: true, inline: MONTHS[headMonth[1].toLowerCase()], loose: !lastOne.dot && !/^[,;]|^$/.test(afterTok.s) });
          continue;
        }
        if (!unit && (strong || startOfLine)) {
          p = push('days', p, lastOne.next, {
            items: list, strong: strong, row: startOfLine,
            loose: !(lastOne.dot || afterTok.nl || afterTok.end || /^[:–—\-|]$/.test(afterTok.s))
          });
          continue;
        }
      }
      if (!w && p && toks[p - 1].s === '(' && finder.tok(p + 1).s === ')' && (w = dayWord(t.s, lang, true))) { // "Uke 3: matte (ons)"
        p = push('weekday', p, p + 1, { wd: w.wd, week: null, short: true });
        continue;
      }
      if (!w && /^[:–—|.-]$/.test(finder.tok(p + 1).s) && !finder.tok(p + 1).nl && /^[\W_]*$/.test(hidden.slice(starts[lineOf(t.i)], t.i)) && (w = dayWord(t.s, lang, true))) {
        p = push('weekday', p, p + 1, { wd: w.wd, week: null, short: true }); // only below a week
        continue;
      }
      if (!w && (lang === 'en' && /^(?:mon|sat|sun|fri)$/.test(t.s) || /^[A-ZÆØÅ]|^(?:tirs|ons|tors|fre|lør|thurs?|tues?|wed)$/.test(t.s)) && t.s.length > 2 && (finder.tok(p + 1).time || finder.tok(p + 1).s === '.' && finder.tok(p + 2).time || /^\d{1,2}$/.test(finder.tok(p + 1).s) && /^[.:]$/.test(finder.tok(p + 2).s) && /^[0-5]\d$/.test(finder.tok(p + 3).s) && !finder.tok(p + 3).sp) && !finder.tok(p + 1).nl &&
          (w = dayWord(t.s, lang, true) || dayWord(t.s, 'nb', true))) {
        p = push('weekday', p, p + 1, { wd: w.wd, plural: false, week: null });
        continue;
      }
      if (w && w.wd >= 0) {
        p = push('weekday', p, p + 1, { wd: w.wd, plural: w.plural, fixed: w.fixed ? 1 : 0, week: null });
        continue;
      }
      if (/^(i|on)$/.test(low) && /^(morgen|morgon|overmorgen|overmorgon|overimorgen)$/.test(nextLow)) {
        p = push('relative', p, p + 2, { plus: /^over/.test(nextLow) ? 2 : 1 });
        continue;
      }
      if (/^(tomorrow|imorgen|imorgon|overmorgen)$/.test(low)) { p = push('relative', p, p + 1, { plus: low === 'overmorgen' ? 2 : 1 }); continue; }
      if (low === 'i' && /^(dag|kveld|ettermiddag)$/.test(nextLow)) { p = push('relative', p, p + 2, { plus: 0 }); continue; }
      if (/^(today|tonight)$/.test(low)) { p = push('relative', p, p + 1, { plus: 0 }); continue; }
      p++;
    }

    // ---------------------------------------------------------------- day/month or month/day

    var order = lang === 'nb' ? 'dmy' : (opt.dateOrder || ''), orderSure = lang === 'nb';
    if (lang !== 'nb') {
      var dm = 0, md = 0;
      mentions.forEach(function (x) {
        (x.items || []).forEach(function (d) {
          if (!d.a || d.sep !== '/') { return; }
          if (d.a > 12) { dm++; } else if (d.b > 12) { md++; } else if (d.y && d.wd >= 0 && d.wd !== null) {
            var f1 = valid(d.y, d.b, d.a) && weekday(dayOf(d.y, d.b, d.a)) === d.wd, f2 = valid(d.y, d.a, d.b) && weekday(dayOf(d.y, d.a, d.b)) === d.wd;
            if (f1 && !f2) { dm++; }
            if (f2 && !f1) { md++; }
          }
        });
      });
      if (dm && !md) { order = 'dmy'; orderSure = true; }
      if (md && !dm) { order = 'mdy'; orderSure = true; }
      if (!order) { order = /(january|february|march|april|may|june|july|august|september|october|november|december)\.? \d/i.test(text) ? 'mdy' : 'dmy'; }
    }

    // ----------------------------------------------------------------- the date the note was written, and its year

    var schoolYear = null, ref = today, refFrom = null;
    (hidden.match(/\b20[2-4]\d\s?[\/–-]\s?(?:20)?[2-4]\d\b(?!\s?[-\/.]\d)/g) || []).forEach(function (q) {
      var y0 = +q.slice(0, 4);
      if (y0 % 100 + 1 === +q.slice(-2) && dayOf(y0 + 1, 7, 31) >= today && schoolYear === null) { schoolYear = y0; } // not one that is over
    });
    var springYear = null;
    m = /(?:våren|vår|vårhalvåret|spring(?: term)?|haust(?:en)?|høsten|høst|autumn(?: term)?|fall)\s(20[2-4]\d)/i.exec(hidden);
    if (m && +m[1] >= parts(today).y) { springYear = +m[1]; }

    function outside(x) { // the rest of the lines the mention is on
      return (hidden.slice(starts[x.line], x.i) + ' \u0002 ' + hidden.slice(x.e, starts[x.lastLine] + lines[x.lastLine].length));
    }
    var filled = [];
    lines.forEach(function (l, n) { if (/[a-zæøå0-9]/i.test(l)) { filled.push(n); } });
    function place(n) { return { top: filled.indexOf(n), bottom: filled.length - 1 - filled.indexOf(n) }; }
    function realDates() {
      return mentions.filter(function (x) { return x.kind === 'dates' && !x.written; }).length +
        mentions.filter(function (x) { return x.kind === 'week' || (x.kind === 'days' && x.row) || x.kind === 'relative' || (x.kind === 'weekday' && !x.plural); }).length;
    }
    function letterBelow(n) { return [1, 2, 3].some(function (k) { return lines[n + k] && GREETING.test(lines[n + k]); }); }
    function alike(x) { // rows of "word date" are a list of events, not the head of a letter
      return mentions.some(function (y) {
        return y !== x && y.kind === 'dates' && Math.abs(y.line - x.line) < 3 && y.line !== x.line && y.i - starts[y.line] > 3 && /^\W*[A-Za-zÀ-ÿ]+[ :,]+$/.test(hidden.slice(starts[y.line], y.i));
      });
    }
    var EVENTISH = /(dag|fest|møte|møter|tur|ferie|fri|kveld|kafe|kaffe|avslutning|avslutting|konsert|start|slutt|stengt|ing|karneval|frokost|lunsj|frist|leir|besøk|time|kamp|cup|marked|bading|teater|kino|party|trip|day|night|evening|fair|sale|concert|play|holiday|closed|meeting|show|club|picnic|deadline|exam|test|prøve|vaksine|salg|sal|verksted|workshop|dugnad|basar|forestilling|førestilling|aksjon|disco|diskotek|trening|øving|practice|reading|foto|photos|kor|choir)s?$/i;
    mentions.forEach(function (x) {
      if (x.kind !== 'dates' || x.items.length > 1) { return; }
      var rest = outside(x), half = rest.split('\u0002'), left = half[0], right = half[1], pos = place(x.line), d = x.items[0];
      if (pos.top < 4 && !x.weekOf && !/[A-Za-zÀ-ÿ]/.test(left) && /^[\s|,–—•·-]*(?:issue|edition|nr|no|number|utgave|utgåve|vol|volume|årgang|newsletter|nyhetsbrev|ukebrev|term \d|week \d+|uke \d+)\.?(?![a-zæøå])[^a-zæøå]{0,20}(?:issue|edition|utgave|årgang|newsletter|nyhetsbrev|term|week|uke)?[^a-zæøå]{0,8}$/i.test(right) && realDates() > 1) { x.written = true; return; }
      if (!/^[\s.)]*$/.test(right.replace(/(?:side|page)?\s*\d*\s*(?:av|of|\/)\s*\d+/i, ''))) {
        if (WRITTEN.test(left) && /^[\s,]*(?:kl\.?|at)?\s*\d\d?[.:]\d\d\s*$/i.test(right)) { x.written = true; }
        if (WRITTEN.test(left) && /(?:oppdatert|endret|updated|revised|skrevet ut|printed)/i.test(left)) { x.written = true; }
        return;
      }
      var edge = pos.top < 4 || pos.bottom < 3, words0 = left.replace(/[^A-Za-zÀ-ÿ ]/g, ' ').trim();
      if (d.y && pos.top < 2 && realDates() > 1 && !EVENTISH.test(words0) && words0.split(/\s+/).length < 4 && !mentions.some(function (y) { return y !== x && y.items && y.items[0].y; })) { x.maybeWritten = true; }
      // the head of a newsletter: "Friday 15 January 2027 | Issue 14", or a date alone below its name
      if (d.y && pos.top < 4 && /^\W*(?:term|week|uke|veke|issue|nr|no)\.?\s*\d+(?:\W+(?:term|week|uke|veke|issue)\s*\d+)?\W*$/i.test(left) && realDates() > 1) { x.written = true; return; }
      if (pos.top < 5 && !x.weekOf) {
        var bare = left.replace(/[^A-Za-zÀ-ÿ ]/g, ' ').trim(), above = [], up;
        for (up = filled.indexOf(x.line) - 1; up >= 0 && above.length < 3; up--) { above.push(lines[filled[up]]); }
        if (ISSUE.test(bare) && !/(?:frist|møte|deadline|meeting|innen|innan|by|due|fra og med|før|before|for|til)\s*$/i.test(bare) && (bare.split(/\s+/).length < 8) && (d.y || realDates() > 1 || pos.top < 2)) { x.written = true; return; }
        if (!bare && above.some(function (l) { return ISSUE.test(l) && !/\d{1,2}[.\/]\s?\d/.test(l); }) && !above.some(function (l) { return EVENTISH.test(l.trim()) && !ISSUE.test(l) && above.indexOf(l) === 0; })) { x.written = true; return; }
        if (d.y && letterBelow(x.lastLine) && /(?:skole|skolen|skule|skulen|barnehage|barnehagen|sfo|school|nursery|kindergarten|academy|preschool)$/i.test(bare)) { x.written = true; return; }
        if (!bare && letterBelow(x.lastLine) && (d.y || realDates() > 1) && (!above.length || !EVENTISH.test(above[0].trim()) && !/[!?]\s*$/.test(above[0]))) { x.written = true; return; }
        if (!bare && d.y && pos.top < 3 && (!above.length || PLAN.test(above[0]) || /(?:skole|skule|barnehage|school|nursery|kindergarten|academy)\W*$/i.test(above[0])) && !(lines[x.line + 1] && /\d[.:]\d\d/.test(lines[x.line + 1]))) { x.maybeWritten = true; }
      }
      if (WRITTEN.test(left)) { x.written = true; return; }
      if (DATE_LABEL.test(left)) {
        var near = [x.lastLine + 1, x.lastLine + 2, x.line - 1].some(function (n) {
          return lines[n] !== undefined && (ANY_LABEL.test(lines[n]) || TIME_LABEL.test(lines[n]));
        });
        if (!near && d.wd === null && pos.top < 5 && (d.y || realDates() > 1)) { x.written = true; }
        return;
      }
      if (!edge || d.wd !== null && !/,/.test(left)) { return; }
      var words = left.replace(/[^A-Za-zÀ-ÿ -]/g, ' ').trim();
      if (/^[A-ZÆØÅ][a-zæøåA-ZÆØÅ-]+(?: (?:i|in|den|[A-ZÆØÅ][a-zæøå]+)){0,2}$/.test(words) && !EVENTISH.test(words.replace(/ den$/, '')) && !LABEL.test(left) &&
          (d.y || realDates() > 1) && !alike(x) && (/,\s*(?:den )?$/.test(left) || (realDates() > 1 && (pos.top < 2 || letterBelow(x.lastLine))))) {
        x.written = true;
      } else if (/^(den)?$/i.test(words) && d.y && pos.top < 3 && realDates() > 1 && d.wd === null) {
        x.written = true;
      }
    });

    function order2(d, o) { return o === 'mdy' ? { m: d.a, d: d.b } : { m: d.b, d: d.a }; }

    // the day a day and a month mean, counted from `from`: → {n, passed, next}
    function nearest(mo, da, from, wd) {
      var y = parts(from).y, best = null, prev = null, c;
      for (c = y - 1; c <= y + 4 && best === null; c++) {
        if (!valid(c, mo, da)) { continue; }
        if (dayOf(c, mo, da) >= from) { best = dayOf(c, mo, da); } else { prev = dayOf(c, mo, da); }
      }
      return { next: best, prev: prev };
    }

    mentions.forEach(function (x) {
      if (!x.written || refFrom !== null) { return; }
      var d = x.items[0], q = d.a ? order2(d, d.b > 12 ? 'mdy' : (d.a > 12 ? 'dmy' : order)) : d, n;
      if (d.y) { n = valid(d.y, q.m, q.d) ? dayOf(d.y, q.m, q.d) : null; } else {
        n = nearest(q.m, q.d, today + 1).prev;
      }
      if (n !== null && n > today - 200 && n < today + 15) { ref = n; refFrom = n; }
    });

    // ------------------------------------------------------------------ headings: the month or week of what follows

    // "Høsten 2026" / "2027" above its rows
    var yearAt = [], curYear = null;
    lines.forEach(function (l, n) {
      var s = hidden.slice(starts[n], starts[n] + l.length).replace(/20\d\d\s?[\/–-]\s?(?:20)?\d\d/g, ''), y = /(høst|haust|autumn|fall|vår|spring|summer|sommer|winter|vinter|halvår|termin|term|semester|januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember|january|february|march|may|june|july|october|december)[a-zæøå]*(?: (?:term|semester|halvår))?,? ?(20[2-4]\d)(?!\d)/i.exec(s), only = /^\W*(20[2-4]\d)\W*$/.exec(s);
      if (y && !mentions.some(function (x) { return x.items && x.i <= starts[n] + y.index + y[0].length - 1 && x.e >= starts[n] + y.index + y[0].length; })) {
        curYear = { y: +y[2], autumn: /^(?:høst|haust|autumn|fall)/i.test(y[1]) };
      } else if (only) { curYear = { y: +only[1], autumn: false }; }
      yearAt.push(curYear);
    });
    // dates that run through autumn and on into the spring are one school year: "14. august, 13. november, 4. januar, 14. mai"
    (function () {
      var row = [], wraps = 0, k, y0, now = parts(ref);
      mentions.forEach(function (x) {
        if (x.kind !== 'dates' || x.written) { return; }
        x.items.forEach(function (d) {
          var mo = d.a ? order2(d, d.b > 12 ? 'mdy' : (d.a > 12 || d.sep === '.' ? 'dmy' : order)).m : d.m;
          if (mo) { row.push({ d: d, m: mo, x: x }); }
        });
      });
      if (row.length < 4 || row.some(function (q) { return q.d.y; }) || schoolYear) { return; }
      for (k = 1; k < row.length; k++) {
        if (row[k].m < row[k - 1].m) { wraps++; if (row[k - 1].m < 9 || row[k].m > 3) { return; } }
      }
      if (wraps !== 1 || row[0].m < 7 || row[row.length - 1].m > 7) { return; }
      y0 = now.m >= 4 ? now.y : now.y - 1;
      row.forEach(function (q) { if (!yearAt[q.x.line]) { q.d.hint = q.m >= 7 ? y0 : y0 + 1; q.d.row = true; } });
    })();

    var used = {}; // lines with a mention of its own
    mentions.forEach(function (x) { for (var n = x.line; n <= x.lastLine; n++) { (used[n] = used[n] || []).push(x); } });
    var monthAt = [], weekAt = [], curMonth = null, curWeek = null;
    lines.forEach(function (l, n) {
      var own = used[n] || [], s = hidden.slice(starts[n], starts[n] + l.length), words = s.match(new RegExp('[' + LET + ']+', 'g')) || [], f, k, mo;
      if (!own.some(function (x) { return x.kind === 'dates' || x.kind === 'days' || x.kind === 'every' || x.kind === 'nth'; }) && words.length && words.length <= 7) {
        f = [];
        for (k = 0; k < toks.length; k++) {
          if (toks[k].i >= starts[n] && toks[k].e <= starts[n] + l.length && !toks[k].hidden && (mo = finder.month(k)) &&
              (!mo.fixed || words.length <= 2) && toks[k].s.length > 2) {
            f.push({ m: mo.m, y: finder.year(mo.next) });
          }
        }
        if (f.length === 1 && !(/[.!?]\s*$/.test(l) && words.length > 3) && !/^\W*(i|in) /i.test(l) &&
            (words.length <= 2 || PLAN.test(l) || /\d{4}/.test(l) || /:\s*$/.test(l) || /(?:for|i|in)\s+\S+\s*\d*\W*$/i.test(l)) && !DEADLINE.test(l)) {
          curMonth = { m: f[0].m, y: f[0].y ? f[0].y.y : null, line: n };
          curWeek = null;
        }
      }
      own.forEach(function (x) {
        if (x.kind === 'week' && x.weeks.length === 1 && x.weeks[0][0] === x.weeks[0][1]) {
          var rest = outside(x).replace(/\u0002/g, ' ').replace(/[^A-Za-zÀ-ÿ ]/g, ' ').trim();
          if (rest.split(/\s+/).length <= 6) { curWeek = { x: x, line: n }; }
        }
        if (x.kind === 'dates' && (x.weekOf || (x.items.length === 2 && x.items[1].range))) {
          if (outside(x).replace(/[^A-Za-zÀ-ÿ ]/g, ' ').trim().split(/\s+/).length <= 5) { curWeek = { x: x, line: n }; }
        }
      });
      monthAt.push(curMonth);
      weekAt.push(curWeek);
    });

    // ------------------------------------------------------------------------------- which day

    // Every found date: {day, last, wd given, sure, why, flags, mention}
    var found = [];

    function note(f, flag, factor, nb, en) {
      f.flags.push(flag);
      if (factor < 0) { f.sure = Math.min(f.sure, -factor); } else { f.sure *= factor; }
      if (nb) { f.why.push(tell(nb, en)); }
    }

    function year(mo, line) {
      var c = yearAt[line];
      if (c) { return c.autumn && mo < 7 ? c.y + 1 : c.y; }
      if (schoolYear) { return mo >= 8 ? schoolYear : schoolYear + 1; }
      return springYear;
    }

    function checkDay(f, n, wd, d) {
      if (wd === null || wd === undefined) { return; }
      if (wd === -1) { note(f, 'weekday', 0.6, 'Ukedagen er vanskelig å lese.', 'The weekday is hard to read.'); return; }
      if (weekday(n) === wd) { f.fits = true; return; }
      note(f, 'weekday', -0.2, 'Ukedagen stemmer ikke: ' + dateName(n) + ' er en ' + dayName(weekday(n)) + ', men det står ' + dayName(wd) + '.',
        'The weekday does not fit: ' + dateName(n) + ' is a ' + dayName(weekday(n)) + ', but the note says ' + dayName(wd) + '.');
    }

    function resolve(d, f, after) { // d: {a,b | m,d, y, wd} → day number, or null when there is no such day
      var o = null, q, n, got, hint;
      if (d.a) {
        if (d.a > 12) { o = 'dmy'; } else if (d.b > 12) { o = 'mdy'; } else { o = d.sep === '.' ? 'dmy' : order; }
        if (lang === 'nb' && o === 'mdy') { if (d.sep === '.') { return null; } note(f, 'order', 0.4, 'Lest som måned/dag.', 'Read as month/day.'); }
        if (o === 'mdy' && d.sep === '.') { return null; }
        if (d.a <= 12 && d.b <= 12 && d.a !== d.b && d.sep === '/' && lang !== 'nb') {
          var one = pick(order2(d, o)), two2 = pick(order2(d, o === 'dmy' ? 'mdy' : 'dmy'));
          var has = d.wd !== null && d.wd >= 0;
          if (has && one !== null && weekday(one) === d.wd && !(two2 !== null && weekday(two2) === d.wd)) {
            f.flags.push('order-by-weekday');
          } else if (has && two2 !== null && weekday(two2) === d.wd && !(one !== null && weekday(one) === d.wd)) {
            o = o === 'dmy' ? 'mdy' : 'dmy';
            note(f, opt.dateOrder ? 'order' : 'order-by-weekday', opt.dateOrder ? 0.85 : 1, 'Ukedagen passer bare med ' + (o === 'dmy' ? 'dag/måned.' : 'måned/dag.'), 'The weekday only fits when read as ' + (o === 'dmy' ? 'day/month.' : 'month/day.'));
          } else if (!orderSure) {
            if (!opt.dateOrder && one !== null && two2 !== null && two2 < one) { o = o === 'dmy' ? 'mdy' : 'dmy'; } // the nearer one
            note(f, 'order', 0.5, d.a + '/' + d.b + ' kan være ' + spell(order2(d, 'dmy')) + ' eller ' + spell(order2(d, 'mdy')) + '.',
              'Ambiguous: ' + d.a + '/' + d.b + ' could be ' + spell(order2(d, 'dmy')) + ' or ' + spell(order2(d, 'mdy')) + '.');
          }
        } else if (d.a <= 12 && d.b <= 12 && d.a !== d.b && lang === 'nb' && d.sep === '/') {
          f.why.push(tell(d.a + '/' + d.b + ' er lest som dag/måned.', d.a + '/' + d.b + ' was read as day/month.'));
        }
        q = order2(d, o);
      } else {
        q = d;
      }
      return pick(q, f);

      function spell(z) { return say === 'nb' ? z.d + '. ' + MONTH_NB[z.m - 1] : z.d + ' ' + MONTH_EN[z.m - 1]; }
      function pick(z, f2) {
        if (d.y) { return valid(d.y, z.m, z.d) ? dayOf(d.y, z.m, z.d) : null; }
        hint = d.hint || year(z.m, f2 && f2.x ? f2.x.line : -1);
        if (hint && valid(hint, z.m, z.d) && hint - parts(today).y < 3 && parts(today).y - hint < 3) { return dayOf(hint, z.m, z.d); }
        got = nearest(z.m, z.d, after === undefined ? ref : after);
        if (got.next === null) { return null; }
        n = got.next;
        if (after !== undefined) { return n; }
        // it was some weeks ago, and the weekday says so
        if (got.prev !== null && ref - got.prev < 150 && d.wd !== null && d.wd >= 0 && weekday(got.prev) === d.wd && weekday(n) !== d.wd) { return got.prev; }
        if (f2 && got.prev !== null && ref - got.prev < 60 && n - ref > 290 && !(d.wd !== null && weekday(n) === d.wd)) {
          note(f2, 'just-passed', -0.3, 'Datoen var for ' + (ref - got.prev) + ' dager siden, eller er ment for neste år.', 'This was ' + (ref - got.prev) + ' days ago, or next year is meant.');
        }
        return n;
      }
    }

    function start(x, d) {
      var f = { x: x, d: d || null, sure: 0.88, why: [], flags: [], fits: false };
      if (d) {
        if (d.a) { f.sure = d.y || d.padded || d.sep === '/' ? 0.84 : 0.74; }
        if (d.y) { f.sure = 0.9; }
      }
      return f;
    }

    function faults(f, d) {
      if (f.fits && !d.wdFixed && !f.flags.some(function (g) { return g !== 'order-by-weekday'; })) { f.sure = Math.max(f.sure, 0.95); }
      if (d.fixed) {
        note(f, 'repaired', f.fits ? 0.75 : 0.5, 'Tallet er vanskelig å lese, og er gjettet.', 'The number is hard to read; this is a guess.');
      }
      if (d.monthFixed) {
        note(f, 'repaired', f.fits ? 0.8 : 0.6, 'Måneden er vanskelig å lese, og er gjettet.', 'The month is hard to read; this is a guess.');
      } else if (d.spaced) { note(f, 'repaired', 0.88, 'Måneden var delt i to.', 'The month was split in two.'); }
      if (d.wdFixed && d.wd >= 0) { note(f, 'repaired', 0.85, 'Ukedagen er vanskelig å lese.', 'The weekday is hard to read.'); }
      if (d.broken) { note(f, 'broken', 0.92, 'Datoen går over to linjer.', 'The date runs over two lines.'); }
    }

    // a word like "ti1" or a number like "29." that nothing was made of, next to a date: something was read badly
    function doubts(f) {
      var x = f.x, se = x.sentence || sentenceOf(x.i, x.e), a = Math.max(se[0], x.i - 45), b = Math.min(se[1], x.e + 25), s = hidden.slice(a, b), pos, m, re, bad = false;
      function free(i, e) {
        return !mentions.some(function (y) { return y.i < e && i < y.e; }) && !times.some(function (y) { return y.i < e && i < y.e; });
      }
      re = new RegExp('[0-9|' + LET + ']+', 'g');
      while ((m = re.exec(s))) {
        pos = a + m.index;
        if (/[A-Za-zÀ-ÿ]\d|\d[A-Za-zÀ-ÿ]{2}|[^|]\||\|[^|]/.test(m[0]) && free(pos, pos + m[0].length) &&
            !/^(\d+(st|nd|rd|th|am|pm|kr|kl|min|km|kg|dje|de|åringer|years?)|[A-ZÆØÅ]\d{1,3}|\d+[A-Z]{1,2}|[ck]l\d+|kl.*|v\d+)$/i.test(m[0])) { bad = true; }
      }
      re = /(?:^|[^\d.])(\d{1,2})\. ?([a-zæøå]{3,})/g;
      while ((m = re.exec(s))) {
        pos = a + m.index + m[0].indexOf(m[1]);
        if (free(pos, pos + 1) && !/^(trinn|klasse|klassen|klassane|klassene|klassinger|del|gang|omgang|time|runde|dose|plass|etasje|avdeling|prioritet|bok|steget|styremøte|møte|termin|skoleår|skuleår|årstrinn|samling)/.test(m[2])) { bad = true; }
      }
      if ((x.kind === 'week' || x.weekOf || x.weekSpan) && /(?:man|måna?|tirs|tys|ons|tors|fre|lør|laur|søn|sun)\S{0,2}d[aeo]g/i.test(s) && !mentions.some(function (y) { return y !== x && y.kind !== 'week' && y.i >= a && y.e <= b; })) { bad = true; }
      // "Morch 29 – April 2": the start of a range that was not read
      m = /(?:^|[^\d.:])(\d{1,2})\.?(?:\s*[A-Za-zÀ-ÿ]{0,9}\.?\s*)(?:-|–|—|til|to|through|t\.o\.m\.?|til og med)\s*$/i.exec(hidden.slice(se[0], x.i));
      if (m && +m[1] <= 31 && free(se[0] + m.index + m[0].indexOf(m[1]), se[0] + m.index + m[0].indexOf(m[1]) + 1)) { bad = true; }
      if (x.kind === 'dates' && x.items[0].y && place(x.line).top < 3 && /^\W*[A-Za-z]{3,8}:\s*$/.test(hidden.slice(starts[x.line], x.i)) &&
          /^\s*\d\d:\d\d\s*$/.test(hidden.slice(x.e, starts[x.line] + lines[x.line].length)) && !EVENTISH.test(hidden.slice(starts[x.line], x.i).replace(/\W+$/, ''))) {
        note(f, 'written', 0.7, 'Dette kan være datoen notatet ble skrevet.', 'This may be the date the note was written.');
      }
      if (bad) { note(f, 'garbled', 0.72, 'Teksten rundt datoen er vanskelig å lese.', 'The words around the date are hard to read.'); }
      if (x.kind === 'dates') {
        var others = mentions.filter(function (y) { return y !== x && y.kind === 'dates' && y.i >= se[0] && y.e <= se[1]; }), text0 = hidden.slice(se[0], se[1]);
        if (others.length && MOVED.test(text0) && f.flags.indexOf('moved') < 0) {
          note(f, 'moved', 0.6, 'Noe er flyttet. Sjekk hvilken dato som gjelder.', 'Something was moved. Check which date is the right one.');
        } else if (!others.length && MOVED.test(text0) && f.flags.indexOf('moved') < 0) {
          note(f, 'moved', 0.8, 'Noe er flyttet. Sjekk at dette er den nye datoen.', 'Something was moved. Check that this is the new date.');
        } else if (x.items.length === 1 && others.length && /(?:fra|frå|f\.? ?o\.? ?m\.?|fra og med|from|mellom|between)\s*(?:den|the)?\s*$/i.test(hidden.slice(se[0], x.i)) ||
            others.some(function (y) { return y.i < x.i && y.items.length === 1 && /(?:fra|frå|from|mellom|between)\s*(?:den|the)?\s*$/i.test(hidden.slice(se[0], y.i)); })) {
          note(f, 'period', 0.75, 'Det kan være et tidsrom fra – til.', 'This may be a period from – to.');
        }
      }
    }

    function finish(f) {
      doubts(f);
      if (f.last < today) {
        if (f.day < today - 60 && f.explicit) { return; }
        note(f, 'passed', -0.25, 'Datoen har vært.', 'This date has passed.');
      } else if (f.day - today > 330) {
        note(f, 'far', -0.4, 'Det er lenge til. Sjekk året.', 'This is far away. Check the year.');
      } else if (f.day - today > 250 && !f.explicit) { note(f, 'far', 0.8, 'Det er lenge til. Sjekk året.', 'This is far away. Check the year.'); }
      found.push(f);
    }

    function weekDays(n) { // the Monday of week n, from the reference date on
      var y = isoYear(ref), s = weekStart(y, n);
      if (n > weeksIn(y) || s + 6 < ref) { y++; s = weekStart(y, n); }
      return n > weeksIn(y) ? null : s;
    }

    function named(x) { // has its line, or its part of the line, a name for it?
      return good(clean(hidden.slice(Math.max(x.sentence[0], starts[x.line]), x.i))) || good(clean(hidden.slice(x.e, Math.min(x.sentence[1], starts[x.lastLine] + lines[x.lastLine].length))));
    }
    function monday(c, x) { // the Monday that a heading gives
      if (!c || c.x === x) { return null; }
      if (c.x.kind === 'week') { return weekDays(c.x.weeks[0][0]); }
      var g = start(c.x), n = resolve(c.x.items[0], g);
      return n === null ? null : (weekday(n) === 6 && c.x.weekOf ? n + 1 : mondayOf(n));
    }

    function sentenceOf(a, b) { // the sentence around a mention, [from, to)
      var s = blockStart(a), e = blockEnd(b), re = /[.!?](?=\s+["(]?[A-ZÆØÅ0-9])/g, q, from = s, cut;
      var body = hidden.slice(s, e), closed = hidden.charAt(b - 1) === '.' && /^\s+[A-ZÆØÅ]/.test(hidden.slice(b));
      while ((q = re.exec(body))) {
        cut = s + q.index + 1;
        if (cut <= a) { if (isStop(cut - 1, s)) { from = cut; } } else if (cut > b && isStop(cut - 1, s)) { return [from, closed && /[A-Za-zÀ-ÿ]{3}/.test(hidden.slice(Math.max(from, starts[lineOf(a)]), a)) ? b : cut]; }
      }
      // "… fredag 29.01. Da er det stengt."
      if (hidden.charAt(b - 1) === '.' && /^\s+[A-ZÆØÅ]/.test(hidden.slice(b)) && /[A-Za-zÀ-ÿ]{3}/.test(hidden.slice(Math.max(from, starts[lineOf(a)]), a))) { return [from, b]; }
      return [from, e];
    }
    function isStop(pos, s) { // a full stop that ends a sentence, not "14." or "kl."
      if (hidden.charAt(pos) !== '.') { return true; }
      var word = /(\S*)$/.exec(hidden.slice(Math.max(s, pos - 14), pos))[1], j;
      if (/^(kl|ca|fom|tom|bl|f|t|o|a|m|p|nr|tlf|jan|feb|mar|apr|jun|jul|aug|sep|sept|okt|oct|nov|des|dec|osv|evt|st|mr|mrs|ms|dr|inkl|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|man|tir|tirs|ons|tor|tors|fre|lør|søn|gr|dvs|jf|ref|k[I1i|])$/i.test(word.replace(/^[("]/, '')) || /[A-Za-z]\.[A-Za-z]$/.test(word)) {
        if (!/^(st|sat|sun|fri)$/.test(word)) { return false; }
      }
      if (/^\d{1,2}$/.test(word)) {
        if (mentions.some(function (y) { return y.e === pos; })) { return true; } // "on December 17. We …"
        for (j = 0; j < times.length; j++) { if (times[j].i < pos && pos <= times[j].e) { return pos >= times[j].e - 1; } }
        // "møterom 2. Dugnad" ends one, "tirsdag 14. Turdag" and a row "5. Skidag" do not
        return /[a-zæøå] \d{1,2}$/i.test(hidden.slice(s, pos)) && /^\.\s+[A-ZÆØÅ]/.test(hidden.slice(pos)) &&
          !mentions.some(function (y) { return y.i <= pos && pos <= y.e; });
      }
      return true;
    }

    // Lines that were only broken because the paper ended belong together
    var widest = 0;
    lines.forEach(function (l) { widest = Math.max(widest, l.trim().length); });
    var hard = lines.map(function (l, n) { // is there a real break before line n?
      if (!n) { return true; }
      var a = lines[n - 1].trim(), b = l.trim();
      if (!a || !b) { return true; }
      if (mentions.some(function (x) { return x.line < n && x.lastLine >= n; })) { return false; }
      if (/^([-–—•*·●▪o►>]\s|\d{1,2}[.)]\s|\|)/.test(b)) { return !/^\d/.test(b) || !/[a-zæøå,]$/.test(a) || a.length < 45; }
      if (ANY_LABEL.test(b) || ANY_LABEL.test(a) || GREETING.test(b) || GREETING.test(a)) { return true; }
      if (/[:!?]$/.test(a)) { return true; }
      if (/^[A-ZÆØÅ]/.test(b) && mentions.some(function (x) { return x.lastLine === n - 1 && /^\W*$/.test(hidden.slice(x.e, starts[n - 1] + lines[n - 1].length)); })) { return true; }
      if (/^(?:RSVP|Frist|Påmelding|Husk|Hugs|Remember|Please|Bring|Ta med|Svar[a-zæøå]*|Reply|Meld)(?![a-zæøå])/.test(b) && !/(?:^|\s)(?:og|til|for|på|i|and|to|of|the|a|en|et|er)$|,$/.test(a)) { return true; }
      if (a.length < 45 && !/(?:^|\s)(?:og|til|for|på|i|and|to|of|the|a|en|et|er|at|on|den|fra|frå|from|by|innen|med)$|,$/.test(a) &&
          (used[n] || []).some(function (x) { return x.line === n && x.kind !== 'relative' && /^\W*$/.test(hidden.slice(starts[n], x.i)); })) { return true; }
      if ((used[n] || []).some(function (x) {
        return x.line === n && /^\W*$/.test(hidden.slice(starts[n], x.i)) &&
          (x.kind === 'week' || (used[n - 1] || []).some(function (y) { return y.line === n - 1 && /^\W*$/.test(hidden.slice(starts[n - 1], y.i)); }));
      }) && !/(?:^|\s)(?:og|til|for|på|i|and|to|of|den|the|from|fra|frå|by|innen|on)$|,$/.test(a)) { return true; }
      if (/^[a-zæøå(]/.test(b) && !/[.!?:]$/.test(a)) { return a.length < 12 || (a.length < widest * 0.45 && !/(og|til|for|på|i|and|to|of|the|a|en|et|er|at|on|,)$/.test(a)); }
      if (a.length < 38 || a.length < widest * 0.7) { return true; }
      return (used[n] || []).some(function (x) { return x.line === n && /^\W*$/.test(hidden.slice(starts[n], x.i)); }) && /[.!?]$/.test(a);
    });
    function blockFirst(n) { while (n > 0 && !hard[n]) { n--; } return n; }
    function blockLast(n) { while (n + 1 < lines.length && !hard[n + 1]) { n++; } return n; }
    function blockStart(pos) { return starts[blockFirst(lineOf(pos))]; }
    function blockEnd(pos) { var n = blockLast(lineOf(Math.max(0, pos - 1))); return starts[n] + lines[n].length; }

    // a dotted pair after a real date on the same line is a clock time: "14. januar 10.10"
    mentions = mentions.filter(function (x) {
      if (x.kind !== 'dates' || !x.items.every(function (d) { return d.a && d.sep === '.' && !d.y && d.wd === null && !d.dotEnd; })) { return true; }
      var d0 = x.items[0], asTime = times.filter(function (c) { return c.i <= x.i + 1 && c.e >= x.i + 1; })[0];
      if (lang === 'en' && !d0.padded) { return false; }
      if (!asTime) { return true; }
      var bs = blockStart(x.i);
      var other = mentions.some(function (y) {
        return y !== x && y.i < x.i && y.i >= bs && (y.kind === 'dates' && !y.items[0].sep || y.kind === 'weekday' || (y.kind === 'days' && y.strong) ||
          (y.kind === 'dates' && !/^[\s,]*(og|and|til|–|-|,|&)?\s*$/.test(hidden.slice(y.e, x.i)) && !/[a-zæøå]{4}/i.test(text.slice(y.e, x.i))));
      });
      if (other) { return false; }
      // "07.40, 08.10, 14.05": a row of clock times
      if (times.some(function (c) { return c !== asTime && c.e <= x.i && (!c.weak || c.dropped) && /^\s*(?:,|og|and|\/|;)\s*$/.test(hidden.slice(c.e, x.i)); })) { asTime.dropped = true; return false; }
      // a day's programme: rows of clock times
      var clocks = 0, near;
      for (near = x.line - 3; near <= x.line + 3; near++) {
        if (near !== x.line && lines[near] && (m = /^\W*(\d{1,2})[.:](\d\d)(?!\d|\.\d)/.exec(lines[near])) && +m[1] < 24 && +m[2] < 60 && (+m[2] > 12 || +m[2] === 0)) { clocks++; }
      }
      if (clocks && /^\W*$/.test(hidden.slice(starts[x.line], x.i)) && d0.a > 6 && d0.a < 24) { return false; }
      var row = times.filter(function (c) { return c.lone && !c.weak && lineOf(c.i) === x.line; }).length;
      x.maybeTime = d0.padded && row > 1 && d0.a > 6 && d0.a < 24 || d0.padded && d0.a > 6 && d0.a < 24 && d0.b % 5 === 0 && !mentions.some(function (y) {
        return y !== x && y.kind === 'dates' && y.items[0].a && (y.items[0].a > 23 || y.items[0].a < 7 || y.items[0].b % 5) && y.line !== x.line;
      });
      return true;
    });

    // several mentions that make one: "fra 3. mars kl. 10 til 5. mars kl. 14", "14. januar (uke 2)"
    var merged = [];
    mentions.forEach(function (x) {
      var prev = merged[merged.length - 1], gap, c, plain;
      if (prev && x.i - prev.e < 60) {
        gap = hidden.slice(prev.e, x.i);
        c = times.filter(function (z) { return z.i >= prev.e && z.e <= x.i; });
        plain = c.reduceRight(function (g, z) { return g.slice(0, z.i - prev.e) + g.slice(z.e - prev.e); }, gap);
        if (prev.kind === 'dates' && x.kind === 'dates' && prev.items.length === 1 && x.items.length === 1 && !prev.weekOf && c.length < 2 &&
            !/\n\s*[-–—]/.test(plain) && /^[\s,]*(?:og )?(?:til|to|until|till|through|t\.? ?o\.? ?m\.?|til og med|fram til|frem til|and ends|-|–|—)[\s:]*$/i.test(plain) && !/\n\s*\n/.test(plain)) {
          x.items[0].range = true;
          x.items[0].dash = /^[\s,]*[-–—][\s:]*$/.test(plain);
          x.items[0].from = c[0] || null;
          prev.items.push(x.items[0]);
          prev.e = x.e;
          prev.lastLine = x.lastLine;
          prev.timed = c[0] || null;
          return;
        }
        if (prev.kind === 'dates' && x.kind === 'dates' && prev.items.length === 1 && x.items.length === 1 && !c.length &&
            /^[\s,]*(?:er |blir |vert |ble |is |has been |will be |was )?(?:nå |no |now )?(?:flytt\S*|utsatt|utsett|moved|postponed|rescheduled|changed) (?:til|to)\s*$/i.test(gap)) {
          x.items[0].range = true;
          prev.items.push(x.items[0]);
          prev.e = x.e;
          prev.lastLine = x.lastLine;
          prev.moved = true;
          return;
        }
        if (prev.kind === 'week' && x.kind === 'week' && /^\s*(?:til|to|t\.?o\.?m\.?|til og med|-|–)\s*$/i.test(gap)) {
          prev.weeks[prev.weeks.length - 1][1] = x.weeks[0][1];
          prev.e = x.e;
          return;
        }
        if ((prev.kind === 'week' && x.kind === 'dates' || prev.kind === 'dates' && x.kind === 'week') && /^[\s,:(;–-]*$/.test(gap) && gap.indexOf('\n') < 0 && !prev.written) {
          var wk = prev.kind === 'week' ? prev : x, dt = wk === prev ? x : prev;
          dt.weekNo = wk.weeks[0][0];
          dt.i = prev.i;
          dt.e = x.e;
          dt.line = prev.line;
          merged[merged.length - 1] = dt;
          return;
        }
      }
      merged.push(x);
    });
    // a week heading above rows of weekdays only says which week
    merged.forEach(function (x) {
      var rows = merged.filter(function (y) {
        return y.line > x.lastLine && weekAt[y.line] && (weekAt[y.line].x === x || weekAt[y.line].line === x.line) &&
          (y.kind === 'weekday' || y.kind === 'days' || (y.kind === 'dates' && y.items.length === 1 && x.kind === 'week')) && /^\W*$/.test(hidden.slice(starts[y.line], y.i));
      });
      var name = outside(x).replace(/\u0002/g, ' ');
      if (((x.kind === 'week' && rows.some(function (y) { return y.kind !== 'dates'; })) || (x.kind !== 'weekday' && x.kind !== 'days' && (PLAN.test(name) || !/[A-Za-zÀ-ÿ]{4}/.test(name.replace(/(week|uken?|uka|veke|veka)/gi, ''))))) && rows.length && (rows.length > 1 || PLAN.test(lines[x.line]) || rows[0].kind === 'weekday') && weekAt[x.lastLine] && weekAt[x.lastLine].line === x.line) { x.heading = true; }
    });
    mentions = merged;
    // "Uke 4: … onsdag 27. januar": the day says more than the week
    mentions.forEach(function (x) {
      if (x.kind !== 'week' || x.weeks.length > 1 || x.weeks[0][0] !== x.weeks[0][1] || !/^\W*$/.test(hidden.slice(starts[x.line], x.i))) { return; }
      if (mentions.some(function (y) {
        return y.i > x.e && blockFirst(y.line) === blockFirst(x.line) && y.line === x.line && (y.kind === 'dates' || (y.kind === 'weekday' && !y.plural));
      })) { x.heading = true; }
    });

    // "Week commencing 11 January: swimming on Tuesday": the week only says which Tuesday
    function oneWeek(y) { return y.weekOf || y.weekSpan || y.kind === 'week' && y.weeks.length === 1 && y.weeks[0][0] === y.weeks[0][1]; }
    mentions.forEach(function (x) {
      if (!oneWeek(x) || x.written) { return; }
      var se = sentenceOf(x.i, x.e), first = blockFirst(x.line), nameless = !good(clean(outside(x).replace(/\u0002/g, ' ')));
      mentions.forEach(function (y) {
        if (y.kind !== 'weekday' || y.plural || y.week || y.weekIs || EVERY.test(hidden.slice(Math.max(0, y.i - 16), y.i))) { return; }
        var inside = y.i >= se[0] && y.e <= se[1], later = y.i > x.i && (blockFirst(y.line) === first || y.line - x.lastLine < 9 && (nameless || weekAt[y.line] && weekAt[y.line].x === x)) &&
          !mentions.some(function (z) { return z !== x && z.i > x.i && z.i < y.i && (z.kind === 'dates' || z.kind === 'week'); });
        if (!inside && !later) { return; }
        y.weekIs = x;
        y.near = inside;
        // "Leirskole uke 38, avreise mandag" is a week with a name, and a departure
        if (nameless || inside && !/(avreise|hjemkomst|heimkomst|oppmøte|avgang|depart|leave|leaving|return|arriv)/i.test(hidden.slice(se[0], se[1]))) { x.heading = true; }
      });
    });

    mentions.forEach(function (x) {
      var f, n, d, c, j, g, s, left, around;
      if (x.written || x.heading) { return; }
      around = sentenceOf(x.i, x.e);
      x.sentence = around;
      left = hidden.slice(around[0], x.i);
      if (/(?:^|[^a-zæøå])(ikke|ikkje|not|i stedet for|istedenfor|i staden for|instead of|rather than)\s*(?:på|on|den|the)?\s*$/i.test(left)) { x.skip = true; return; }
      s = mentions.some(function (y) { return y !== x && y.i >= around[0] && y.e <= around[1] && y.kind === 'dates' && !y.written; });
      if (s && x.kind === 'week' && /(?:for|gjelder|gjeld|til)\s*$/i.test(left) && DEADLINE.test(hidden.slice(around[0], around[1]))) { x.skip = true; return; }
      if (s && x.kind === 'dates' && /^-[a-zæøå]/.test(hidden.slice(x.e, x.e + 2))) { x.skip = true; return; }
      if (x.kind === 'dates') {
        if (/(?:født|fødd|fødde|født i|born)(?: (?:den|on|i))?\s*$/i.test(left)) { x.skip = true; return; }
        var refers = REFERS.exec(left), whole = hidden.slice(around[0], around[1]);
        var dates = x.items, isRange = dates.length === 2 && dates[1].range;
        // hver onsdag fra 6. januar til 10. februar
        var every = isRange && /(?:(?:hver|kvar|every|each|alle)\s+([a-zæøå]+)|([a-zæøå]+(?:dager|dagar|days)))(?![a-zæøå])/i.exec(left) || isRange && /^[\s,(]*(?:hver|kvar|every|each)\s+([a-zæøå]+)(?![a-zæøå])/i.exec(hidden.slice(x.e, around[1]));
        for (j = 0; j < dates.length; j++) {
          d = dates[j];
          if (x.items[j + 1] && x.items[j + 1].range) {
            g = start(x, d);
            c = resolve(x.items[j + 1], g);
            if (c === null) { j++; continue; }
            n = d.y ? resolve(d, g) : null;
            if (n === null) {
              n = resolve(d, g, c - 364);
              if (n === null || n > c) { j++; continue; }
            }
            if (n > c || c - n > 120) { if (n > c || c - n > 200) { note(g, 'range', -0.3, 'Sluttdatoen er før startdatoen.', 'The end is before the start.'); if (n > c) { c = n; } } }
            if (MOVED.test(left) || x.moved) {
              g.day = g.last = c;
              checkDay(g, c, x.items[j + 1].wd);
              g.why.push(tell('Flyttet fra ' + dateName(n) + '.', 'Moved from ' + dateName(n) + '.'));
              g.flags.push('moved');
              g.shifted = true;
              faults(g, x.items[j + 1]);
              finish(g);
              j++;
              continue;
            }
            var a = every && dayWord(every[1] || every[2], lang, false);
            if (a && a.wd >= 0) {
              var also = {};
              also[a.wd] = true;
              (every.input === left ? left.slice(every.index) : '').split(/[^A-Za-zÀ-ÿ]+/).forEach(function (q0) { var q1 = q0 && dayWord(q0, lang, false); if (q1 && q1.wd >= 0) { also[q1.wd] = true; } });
              for (s = n; s <= c && s - n < 400; s++) {
                if (!also[weekday(s)]) { continue; }
                f = start(x, d);
                f.day = f.last = s;
                note(f, 'repeats', 0.85, 'Hver ' + dayName(weekday(s)) + ' i perioden.', 'Every ' + dayName(weekday(s)) + ' in that time.');
                finish(f);
              }
              j++;
              continue;
            }
            checkDay(g, n, d.wd);
            checkDay(g, c, x.items[j + 1].wd);
            if (g.flags.indexOf('weekday') >= 0) { g.fits = false; }
            faults(g, d);
            faults(g, x.items[j + 1]);
            if (x.weekNo) {
              s = weekStart(isoYear(n), x.weekNo);
              if (c < s || n > s + 6) { note(g, 'week', -0.3, dateName(n) + ' er ikke i uke ' + x.weekNo + '.', dateName(n) + ' is not in week ' + x.weekNo + '.'); }
            }
            g.day = n;
            g.last = c;
            g.explicit = !!(d.y || x.items[j + 1].y);
            g.passing = refers || (PAST.test(whole) || TOLD.test(whole)) && !ARRANGED.test(whole);
            if (g.passing && (c < today || n - ref > 200)) { j++; continue; }
            if (g.passing) { note(g, 'told', 0.55, 'Det høres ut som noe som har vært.', 'This sounds like something that has been.'); }
            // "14. januar - 18. februar" may be two dates with a dash between
            if (x.items[j + 1].dash && !LASTS.test(whole) && !(j < 1 && good(headline(x)) && LASTS.test(headline(x))) && (c - n > 13 || c - n > 5 && d.m && !d.borrowed && (c - n) % 7 === 0)) {
              note(g, 'two', 0.7, 'Det kan være to datoer, ikke et tidsrom.', 'These may be two dates, not a time from – to.');
            }
            finish(g);
            j++;
            continue;
          }
          f = start(x, d);
          n = resolve(d, f);
          if (n === null) { continue; }
          var q = d.a ? null : nearest(d.m, d.d, today);
          if (q === null) { var z = parts(n); q = nearest(z.m, z.d, today); }
          if (refers || PAST.test(whole)) {
            var gone = d.y ? n < today : (q.prev !== null && today - q.prev < q.next - today);
            if (gone && !ARRANGED.test(whole)) { continue; }
            if (refers) { note(f, 'reference', 0.45, 'Dette kan være en henvisning til noe som har vært.', 'This may only refer to something that has been.'); }
          }
          if (!refers && !ARRANGED.test(whole) && (PAST.test(whole) || TOLD.test(whole))) {
            if (n - ref > 200) { continue; }
            note(f, 'told', 0.55, 'Det høres ut som noe som har vært.', 'This sounds like something that has been.');
          }
          if (x.maybeWritten) { note(f, 'written', 0.75, 'Dette kan være datoen notatet ble skrevet.', 'This may be the date the note was written.'); }
          if (/^\W*(?:etter|after|following)\s[^,.]{3,50}$/i.test(left)) { note(f, 'reference', 0.6, 'Dette kan være en henvisning til noe som har vært.', 'This may only refer to something that has been.'); }
          if (/(?:uker|veker|dager|dagar|weeks?|days?|months?) (?:from|after|before|fra|frå|etter|før)\s*$/i.test(text.slice(around[0], x.i))) { note(f, 'offset', 0.4, 'Notatet regner fra denne datoen.', 'The note counts from this date.'); }
          if (x.maybeTime) { note(f, 'maybe-time', 0.75, 'Det kan også være et klokkeslett.', 'It could also be a time of day.'); }
          if (x.weekOf) {
            s = weekday(n) === 6 ? n : mondayOf(n);
            if (s !== n) { note(f, 'week', 0.8, 'Uken som ' + dateName(n) + ' er i.', 'The week that ' + dateName(n) + ' is in.'); }
            f.day = s;
            f.last = s + 6;
            f.explicit = !!d.y;
            faults(f, d);
            if (!named(x)) { note(f, 'week-only', -0.6, 'Bare uken står der.', 'Only the week is given.'); }
            finish(f);
            continue;
          }
          checkDay(f, n, d.wd);
          faults(f, d);
          if (d.listed) { note(f, 'listed', 0.9); }
          if (x.weekNo) {
            s = weekStart(isoYear(n), x.weekNo);
            if (n < s || n > s + 6) { note(f, 'week', -0.3, dateName(n) + ' er ikke i uke ' + x.weekNo + '.', dateName(n) + ' is not in week ' + x.weekNo + '.'); }
          }
          f.day = f.last = n;
          f.explicit = !!d.y;
          if (/(?:^|[^a-zæøå])(?:til|fram til|frem til|until|till)\s*(?:den|the)?\s*$/i.test(left) && !MOVED.test(left) && !ARRANGED.test(left) && !/(velkommen|velkomen|inviter\w*) til\s*$/i.test(left)) {
            note(f, 'until', 0.7, 'Notatet sier bare når det slutter.', 'The note only says when it ends.');
          }
          finish(f);
        }
      } else if (x.kind === 'days') {
        c = monthAt[x.line];
        if (x.inline) { c = { m: x.inline, y: c && c.m === x.inline ? c.y : null, line: -1 }; }
        if (!c && !x.strong) { x.skip = true; return; }
        if (!x.strong && (x.loose && !/^\s+[A-ZÆØÅ]/.test(hidden.slice(x.e)) || !x.row)) { x.skip = true; return; }
        if (c && c.line === x.line) { x.skip = true; return; }
        if (/^\s*(?:of |i |)(?:every|each|hver|kvar) /i.test(hidden.slice(x.e))) { x.skip = true; return; }
        for (j = 0; j < x.items.length; j++) {
          d = x.items[j];
          var ds = [d], isR = x.items[j + 1] && x.items[j + 1].range;
          if (isR) { ds.push(x.items[j + 1]); j++; }
          f = start(x, d);
          var res = ds.map(function (e) {
            var o = { d: e.d, wd: e.wd, y: c && c.y }, v, base, mm;
            if (c) { o.m = c.m; return resolve(o, f); }
            // no month anywhere: the next month where the day and the weekday fit
            base = monday(weekAt[x.line], x);
            if (base !== null && e.wd !== null && e.wd >= 0 && parts(base + e.wd).d === e.d) { f.byWeek = true; return base + e.wd; }
            for (v = ref; v < ref + 62; v++) { if (parts(v).d === e.d) { mm = mm || v; if (e.wd === null || e.wd < 0 || weekday(v) === e.wd) { return v; } } }
            return mm || null;
          });
          if (res[0] === null || (isR && (res[1] === null || res[1] < res[0]))) { continue; }
          if (f.byWeek) { f.sure = 0.92; } else if (!c) { note(f, 'month', 0.55, 'Måneden står ikke i notatet.', 'The note does not say which month.'); } else {
            f.sure = 0.82;
            if (d.wd === null && x.loose) { f.sure = 0.65; }
            // under the name of a month the days go up; when they do not, the month may be another
            if (d.wd === null && !x.inline && mentions.some(function (y) {
              return y.kind === 'days' && y !== x && monthAt[y.line] === c && (y.i < x.i ? y.items[0].d > d.d : y.items[0].d < d.d);
            })) { note(f, 'order', 0.75, 'Dagene står ikke i rekkefølge. Sjekk måneden.', 'The days are not in order. Check the month.'); }
            if (d.wd === null && !good(clean(outside(x).replace(/\u0002/g, ' ')))) { note(f, 'day-only', -0.6, 'Bare dagen står der.', 'Only the day is given.'); }
          }
          checkDay(f, res[0], d.wd);
          if (isR) { checkDay(f, res[1], ds[1].wd); }
          if (f.fits && c && f.flags.indexOf('weekday') < 0) { f.sure = 0.93; }
          if (d.fixed) { note(f, 'repaired', 0.6, 'Tallet er vanskelig å lese, og er gjettet.', 'The number is hard to read; this is a guess.'); }
          f.day = res[0];
          f.last = res[1] || res[0];
          f.explicit = !!(c && c.y);
          finish(f);
        }
      } else if (x.kind === 'week') {
        for (j = 0; j < x.weeks.length; j++) {
          n = weekDays(x.weeks[j][0]);
          c = weekDays(x.weeks[j][1]);
          if (n === null || c === null || c < n) { continue; }
          s = outside(x).replace(/\u0002/g, ' ');
          if (PLAN.test(s) && s.trim().split(/\s+/).length < 6) { continue; }
          if (REFERS.test(left) || PAST.test(hidden.slice(around[0], around[1])) || /^\W*(?:plan|planen|program|oversikt|overview)(?: (?:for|over))?\s*$/i.test(left)) { continue; }
          f = start(x);
          f.sure = lang === 'en' ? 0.45 : 0.8;
          if (lang === 'en') { note(f, 'week', 1, 'Ukenummer i året.', 'Taken as the number of the week in the year.'); }
          if (x.fixed) { note(f, 'repaired', 0.5, 'Tallet er vanskelig å lese, og er gjettet.', 'The number is hard to read; this is a guess.'); }
          if (n - today > 250) { note(f, 'far', 0.6, 'Det er lenge til. Sjekk året.', 'This is far away. Check the year.'); }
          if (!named(x)) { note(f, 'week-only', -0.6, 'Bare uken står der.', 'Only the week is given.'); }
          f.day = n;
          f.last = c + 6;
          f.week = true;
          finish(f);
        }
      } else if (x.kind === 'weekday') {
        f = start(x);
        if (x.week) {
          n = weekDays(x.week);
          if (n === null) { return; }
          f.day = f.last = n + x.wd;
          f.sure = lang === 'en' ? 0.5 : 0.85;
          if (x.fixed) { note(f, 'repaired', 0.5, 'Tallet er vanskelig å lese, og er gjettet.', 'The number is hard to read; this is a guess.'); }
          finish(f);
          return;
        }
          if (x.plural || EVERY.test(left) || /^\s*(?:i|in|of)\s+(?:hver|kvar|every|each)\s/i.test(hidden.slice(x.e))) { x.recurs = true; return; }
        x.bare = true;
        x.f = f;
      } else if (x.kind === 'every') {
        (x.weeks || []).forEach(function (wk) {
          var v, no;
          for (no = wk[0]; no <= wk[1]; no++) {
            if ((v = weekDays(no)) !== null) {
              f = start(x);
              f.day = f.last = v + x.wd;
              note(f, 'repeats', 0.85, 'Hver ' + dayName(x.wd) + ' i ukene.', 'Every ' + dayName(x.wd) + ' in those weeks.');
              finish(f);
            }
          }
        });
        x.months.forEach(function (mo) {
          var q0 = nearest(mo, 1, ref - 27), y = x.year ? x.year.y : (year(mo) || parts(q0.next).y), v;
          for (v = dayOf(y, mo, 1); parts(v).m === mo; v++) {
            if (weekday(v) === x.wd && (v >= ref || x.year)) {
              f = start(x);
              f.day = f.last = v;
              note(f, 'repeats', 0.85, 'Hver ' + dayName(x.wd) + ' i måneden.', 'Every ' + dayName(x.wd) + ' in the month.');
              f.explicit = !!x.year;
              finish(f);
            }
          }
        });
      } else if (x.kind === 'nth') {
        var nth = function (y) {
          var v = dayOf(y, x.m, 1), e;
          v += (x.wd - weekday(v) + 7) % 7;
          if (x.nth > 0) { return v + 7 * (x.nth - 1); }
          e = v;
          while (parts(e + 7).m === x.m) { e += 7; }
          return e;
        };
        n = nth(x.year ? x.year.y : parts(ref).y);
        if (!x.year && n < ref) { n = nth(parts(ref).y + 1); }
        if (REFERS.test(left) || s) { return; } // the stated date counts
        f = start(x);
        f.sure = 0.8;
        f.day = f.last = n;
        finish(f);
      } else if (x.kind === 'relative') {
        s = hidden.slice(around[0], around[1]);
        if (/(?:pr|per|fra|frå|from|as of|until|til)\.?\s*$/i.test(left)) { return; }
        if (!x.plus && !(mentions.length === 1 && text.length < 160) && !times.some(function (z) { return z.i >= around[0] && z.e <= around[1]; })) { return; }
        f = start(x);
        f.sure = refFrom === null ? 0.5 : 0.75;
        f.why.push(refFrom === null ? tell('Regnet fra i dag, for notatet har ingen dato.', 'Counted from today, since the note has no date.') :
          tell('Regnet fra datoen på notatet.', 'Counted from the date on the note.'));
        f.flags.push('relative');
        f.day = f.last = ref + x.plus;
        finish(f);
      }
    });

    // weekdays alone, when the other dates are known
    mentions.forEach(function (x) {
      if (!x.bare) { return; }
      var base = monday(weekAt[x.line], x), f = x.f, left = hidden.slice(x.sentence[0], x.i), row = /^\W*$/.test(hidden.slice(starts[x.line], x.i));
      var onLine = mentions.filter(function (y) { return y.line === x.line && y.kind === 'weekday'; }).length;
      if (onLine > 2 && lines[x.line].split(/[^A-Za-zÀ-ÿ]+/).filter(function (q0) { return q0 && !dayWord(q0, lang, true); }).length < 3) { return; } // the head of a timetable
      if (REFERS.test(left) && !x.weekIs) { return; }
      if (x.fixed && !row) { return; }
      var by = x.weekIs || base !== null && weekAt[x.line].x;
      if (x.weekIs) { base = monday({ x: by }, x); }
      if (base !== null) { x.placed = true; }
      if (base !== null && (x.weekIs || row || by.heading || by.kind === 'week')) {
        f.day = f.last = base + x.wd;
        f.sure = row || x.near ? 0.8 : 0.65;
        if (by.kind === 'week' && lang === 'en') { f.sure *= 0.6; }
        if (REFERS.test(left) || PAST.test(hidden.slice(x.sentence[0], x.sentence[1])) && !ARRANGED.test(hidden.slice(x.sentence[0], x.sentence[1]))) { note(f, 'told', 0.6, 'Det høres ut som noe som har vært.', 'This sounds like something that has been.'); }
        if (x.fixed) { note(f, 'repaired', 0.8, 'Ukedagen er vanskelig å lese.', 'The weekday is hard to read.'); }
        f.why.push(tell('Uken er tatt fra overskriften.', 'The week comes from the heading.'));
        finish(f);
        return;
      }
      if (x.short) { return; }
      // "… på onsdag" when the note already has that Wednesday
      var has = found.filter(function (g) { return g.last - g.day < 7 && !g.week && (x.wd - weekday(g.day) + 7) % 7 <= g.last - g.day; })[0];
      if (has && (has.day === has.last || has.x.sentence[0] === x.sentence[0] || has.day < today)) { return; }
      if (has) { // "Leseuke 18.–22. januar. Forfatterbesøk onsdag."
        f.day = f.last = has.day + (x.wd - weekday(has.day) + 7) % 7;
        f.sure = Math.min(0.65, has.sure);
        f.why.push(tell('Bare ukedagen står der: uken er tatt fra teksten rundt.', 'Only the weekday is given: the week comes from the words around it.'));
        f.flags.push('relative');
        finish(f);
        return;
      }
      if (PAST.test(hidden.slice(x.sentence[0], x.sentence[1]))) { return; }
      // "moved from Tuesday to Thursday" is Thursday; "Monday to Friday" is nothing
      var around2 = hidden.slice(x.sentence[0], x.sentence[1]), goes = MOVED.test(around2) || /(?:endre|bytte|bytta|instead|i stedet|switch)/i.test(around2);
      if (goes && /(?:fra|from|frå)\s*(?:på )?$/i.test(left)) { return; }
      if (!goes && (/^\s*(?:til|to|-|–)\s/.test(hidden.slice(x.e, x.e + 5)) || /(?:til|to|-|–|fra|from|frå)\s*$/i.test(left) && (!/(?:til|to)\s*$/i.test(left) || /(?:fra|frå|from)(?![a-zæøå])/i.test(left) || mentions.some(function (y) { return y !== x && y.kind === 'weekday' && y.e <= x.i && x.i - y.e < 6; })))) { return; }
      if (/^s\b/.test(hidden.slice(x.e, x.e + 3))) { return; }
      // a row "Onsdag: …" below or after "Mandag 4. januar: …" is in the same week
      // "Prøve mandag og tirsdag i uke 3"
      var wk = mentions.filter(function (y) { return y.i >= x.sentence[0] && y.e <= x.sentence[1] && (y.kind === 'week' && y.weeks.length === 1 && y.weeks[0][0] === y.weeks[0][1] || y.kind === 'weekday' && y.week); })[0];
      if (wk && (base = weekDays(wk.week || wk.weeks[0][0])) !== null) {
        f.day = f.last = base + x.wd;
        f.sure = lang === 'en' ? 0.45 : 0.78;
        if (wk.kind === 'week' && wk.i > x.i) { found = found.filter(function (g) { return g.x !== wk; }); }
        finish(f);
        return;
      }
      var from = ref, above = found.filter(function (g) { return g.x.i < x.i && g.x.kind === 'dates' && g.x.items[0].wd !== null && x.line - g.x.lastLine < 4 && g.day >= ref; }).pop();
      if ((m = /(neste|next|denne|this) (?:uke|uka|uken|veke|veka|week)(?![a-zæøå])/i.exec(hidden.slice(x.sentence[0], x.sentence[1])))) {
        from = mondayOf(ref) + (/^[nN]/.test(m[1]) ? 7 : 0) - 1;
        above = null;
      }
      if (above && (row || /^\W*$/.test(left))) { from = above.day; }
      var n = from + ((x.wd - weekday(from) + 7) % 7 || 7);
      f.sure = refFrom === null ? 0.45 : 0.65;
      f.flags.push('relative');
      f.why.push(from === ref ? tell('Bare ukedagen står der: den neste er valgt.', 'Only the weekday is given: the next one was taken.') :
        tell('Bare ukedagen står der: uken er tatt fra teksten rundt.', 'Only the weekday is given: the week comes from the words around it.'));
      if (/(?:neste|next)\s*$/i.test(left)) { note(f, 'next', 0.75, 'Neste kan bety uken etter.', 'Next can mean the week after.'); }
      f.day = f.last = n;
      finish(f);
    });

    // ------------------------------------------------------------------------- the time, the title, the rest

    // Words left of a sentence when dates and times are taken out
    function without(a, b) {
      var cuts = mentions.concat(times.filter(function (c) {
        return !mentions.some(function (x) { return x.i < c.e && c.i < x.e; });
      })), s = '', pos = a;
      cuts.filter(function (c) { return c.e > a && c.i < b; }).sort(function (c, d) { return c.i - d.i; }).forEach(function (c) {
        if (c.skip || c.plural) { return; }
        if (c.i > pos) { s += text.slice(pos, c.i); }
        s += ' \u0003 ';
        pos = Math.max(pos, c.e);
      });
      return s + text.slice(pos, b);
    }

    var OPENERS = new RegExp('^(?:' + [
      '(?:hei|heisann|kjære|kjæra|dear|hello|hi)(?![a-zæøå])[^,!.]{0,40}[,!]', '(?:da |så )?er det (?:klart|klårt|tid) for', 'that', '(?:i |in )?(?:januar|februar|mars|april|mai|juni|juli|august|september|oktober|november|desember|january|february|march|may|june|july|october|december)(?= (?:har|skal|er|blir|we|is|there)(?![a-zæøå]))', 'har(?! (?:vi|skolen|skulen|barnehagen|klassen|elevene|elevane|barna|borna|du|dere) )', 'til slutt', 'finally', 'til sist', '(?:vi planlegger|vi planlegg|we are planning)(?: our| the| a| an)?', 'starter vi med', 'startar vi med', 'begynner vi med', 'som (?:avtalt|kjent|nevnt|nemnt|dere vet|de veit)', 'as (?:you know|agreed|usual|mentioned)', 'må', '(?:our |the )?next event is(?: a| an| the)?', 'neste arrangement er', 'save the date(?: for)?', 'mark your calendars?(?: for)?', '(?:hold|sett) av (?:datoen|dagen|kvelden)', 'da', 'her',
      '(?:we are|we\'re|vi er) (?:very |so |veldig |så )?(?:excited|pleased|happy|delighted|glad|thrilled|proud|glade|stolte) (?:to (?:le[t] you know|inform you|tell you|announce|invite you to|share)|(?:over|for) å (?:kunne )?(?:invitere til|fortelle))(?: that| at)?',
      '(?:vi gleder oss|me gler oss|vi ser fram|vi ser frem) til å (?:se|møte|treffe) (?:dere|deg|dykk|alle)(?: (?:igjen|alle|alle sammen))?(?: (?:på|til))?', 'vi (?:ses|sees|møtes) på',
      '(?:we (?:would|\'d) (?:love|like) to (?:see you (?:all )?at|remind you (?:that|of|about)|invite you to|le[t] you know that)|we look forward to (?:seeing|welcoming) you (?:all )?(?:at|to)|please be aware that)',
      '(?:du|dere|you) (?:har|have) (?:fått |been given |got )?(?=time |time$|an? appointment)',
      'og', 'men', 'så', 'samt', 'and', 'but', 'then', 'obs', 'nb', 'viktig', 'important', 'reminder', 'påminnelse', 'påminning', 'please note(?: that)?', 'note that', 'merk(?: at)?',
      'husk(?: at| på)?', 'hugs(?: at| på)?', '(?:vi )?(?:ønsker å |ynskjer å |vil )?minner? om(?: at)?', 'vi minner om', '(?:just )?a (?:quick )?reminder that', 'remember(?: that)?', "don't forget(?: that)?(?: the)?",
      'vi (?:ønsker|ynskjer)(?: \\S+){0,4} til', '(?:vi |skolen |skulen |barnehagen )?(?:inviterer|innkaller|kaller inn|kallar inn)(?: \\S+){0,6}? til', '(?:hjertelig |hjarteleg )?velkomm?en til',
      '(?:du|dere|de|dykk|alle|foreldre|foresatte|føresette) er (?:hjertelig )?(?:invitert|velkomm?en|velkomne) til', '(?:invitasjon|innkalling|påmelding) til(?= \\S+ ?\u0003)',
      '(?:you are|you\'re|all are|everyone is|parents are|families are)(?: \\S+){0,3} (?:invited|welcome) to(?: attend)?(?: our| the| a| an)?', '(?:please )?join us(?: for| at)?(?: our| the| a| an)?',
      'we (?:would like to |are pleased to )?invite(?: \\S+){0,5}? to(?: our| the| a| an)?', 'we are (?:having|holding|hosting)(?: our| the| a| an)?', "we(?: will|'ll) (?:be (?:having|holding|hosting|going (?:on|to))|have|hold|host|visit)(?: our| the| a| an)?", "we(?:'re| are) going (?:on|to)(?: our| the| a| an)?", 'we (?:have|hold|host)(?: our| the| a| an)?',
      '(?:the )?(?:school|class|we) (?:is|are|will be) (?:having|holding|hosting)(?: our| the| a| an)?', 'there(?: will be|\'ll be| is| are)(?: our| the| a| an)?', 'welcome to(?: our| the| a| an)?',
      '(?:da |så |her )?(?:har|skal|går|reiser|drar|dreg|arrangerer|held|holder|feirer|markerer|gjennomfører|besøker|får|avslutter|starter|avsluttar|startar|har) (?:vi|skolen|skulen|barnehagen|klassen|elevene|elevane|barna|borna)(?: med)?(?: på)?(?: til)?(?= )',
      '(?:vi|klassen|barna|borna|elevene|elevane) (?:har|skal ha|skal|arrangerer|held|holder|feirer|markerer|går|reiser|drar|dreg)(?: på)?(?: til)?', '(?:er|blir|vert|holdes|haldast|avholdes|arrangeres) (?:det|vi)', 'det (?:er|blir|vert|holdes|avholdes|arrangeres|skal være)',
      'skal (?:du|dere|de) (?:være|vere|bli) med på', 'skal', 'er', 'blir', 'vert', 'holdes', 'avholdes', 'arrangeres', 'arrangerast', 'gjennomføres', 'gjennomførast', lang === 'nb' ? 'is the' : 'is', 'are', 'will be', 'on', 'at', 'in', 'by', 'from', 'to', 'for', 'the', 'our', 'a', 'an', 'of', 'is the',
      'på', 'til', 'fra', 'frå', 'i', 'den', 'innen', 'innan', 'fra og med', 'f\\.?o\\.?m\\.?', 'til og med', 't\\.?o\\.?m\\.?', 'mellom', 'between', 'med', 'kl\\.?', 'ca\\.?', 'både', 'it is', "it's", 'it will be',
      'dato', 'når', 'tid', 'tidspunkt', 'date', 'dates', 'when', 'time', 'what', 'hva', 'kva', 'event'
    ].join('|') + ')(?![a-zæøå])[\\s:,.–—-]*', 'i');
    var CLOSERS = new RegExp('(?:^|[\\s,.:;(–—-]+)(?:' + [
      'og', 'and', 'på', 'til', 'fra', 'frå', 'i', 'den', 'er', 'blir', 'vert', 'innen', 'innan', 'senest', 'seinast', 'holdes', 'haldast', 'avholdes', 'arrangeres', 'arrangerast', 'finner sted', 'starter', 'startar', 'begynner', 'byrjar', 'skjer', 'går av stabelen',
      'on', 'at', 'in', 'by', 'from', 'to', 'the', 'is', 'are', 'will be', 'will be held', 'is held', 'be held', 'held', 'will take place', 'takes place', 'take place', 'starts', 'begins', 'will start', 'until', 'of', 'between', 'mellom', 'til og med', 'fra og med', 'f\\.?o\\.?m\\.?', 't\\.?o\\.?m\\.?', 'fram til', 'both', 'both on', 'både', 'kl\\.?', 'ca\\.?', 'med', 'with', 'or', 'eller', 'så', 'so', 'men', 'but', 'no later than', 'before', 'før', 'dato', 'date', 'this', 'fom', 'tom', 'hver', 'kvar', 'every', 'each', 'alle', 'coming', 'neste', 'next', 'førstkommende', 'er på', 'blir på', 'now', 'which is', 'som er', '(?:er |blir |vert |is |has been |have been )?(?:flyttet|flytta|moved|rescheduled|utsatt|utsett|postponed)', 'das', 'a', 'an', 'is due', 'er satt', 'is now', 'due', 'er no', 'er nå', 'for', 'av', '(?:en gang |ein gong )?i løpet av', 'during', 'starting', 'commencing', 'beginning', '(?:på |on )?(?:mandager|tirsdager|onsdager|torsdager|fredager|lørdager|søndager|måndagar|tysdagar|onsdagar|torsdagar|fredagar|mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays)', 'tas', 'takast', 'on the (?:evening|morning|afternoon)s?(?: of)?', 'varer', 'varar', 'lasts', 'runs', 'sometime'
    ].join('|') + ')[\\s:,.;(–—-]*$', 'i');

    function clean(s) {
      var old, n = 0, m;
      s = s.replace(/\s(?:every|each|hver|kvar)\s*\u0003[\s\S]*$/i, ' ').replace(/[|]/g, ' – ').replace(/["*_#•●▪►]/g, ' ').replace(/\(\s*(?:\u0003\s*[,;]?\s*)*\)/g, ' ').replace(/\s+/g, ' ').trim();
      m = /(?:invit[a-zæøå]+|innkall[a-zæøå]+|velkomm?en)(?![a-zæøå])[^.]{0,30}? (?:til|to) (?=\S{4})/i.exec(s);
      if (m && m.index + m[0].length < s.length && !/^\u0003/.test(s.slice(m.index + m[0].length))) { s = s.slice(m.index + m[0].length); }
      do {
        old = s;
        s = s.replace(/^(?:[\s\u0003.,:;!?)>~+=\/–—-]|o (?=[A-ZÆØÅ]))+/, '').replace(/[\s\u0003.,:;(<~+=\/–—-]+$/, '');
        s = s.replace(OPENERS, '').replace(/^(?:cancelled|canceled|avlyst|utsatt|postponed)\W+(?:but|men|og|and) /i, '');
        s = s.replace(CLOSERS, '');
      } while (s !== old && n++ < 12);
      m = s.split(/\s*(?:fra |til |på |from |on |to )?\u0003\s*/)[0].trim();
      if (m !== s && /[A-Za-zÀ-ÿ]{4}/.test(m) && !LABEL.test(m)) { s = m; }
      s = s.replace(/\s*\u0003\s*/g, ' ').replace(/\s+([,.;:!?])/g, '$1').replace(/\(\s+/g, '(').replace(/\s+/g, ' ').replace(/[!.]+$/, '').trim();
      if (s.indexOf(')') >= 0 && s.indexOf('(') < 0) { s = s.replace(/\)/g, ''); }
      if (s.indexOf('(') >= 0 && s.indexOf(')') < 0) { s = s.replace(/\s*\([^)]*$/, ''); }
      return s;
    }
    function shorten(s) {
      var bring = new RegExp('[\\s,.;:!(–—-]+(?=(?:og |and |please )?' + BRING.source + ')', 'i').exec(s), words, m;
      if (bring && bring.index > 1 && good(clean(s.slice(0, bring.index))) && !/^(?:må|vi må|alle må|elevene må|barna må|please|skal|children|pupils|students|borna|elevane)$/i.test(clean(s.slice(0, bring.index)))) { s = s.slice(0, bring.index); }
      m = /[.!?;](?=\s+[A-ZÆØÅ])/.exec(s);
      if (m && m.index > 2) { s = s.slice(0, m.index); }
      words = s.split(' ');
      // "Det nærmer seg vår, og vi planlegger dugnad": the last part is what the date is about
      m = /^(.{12,}), (?:og|and|så|so) (.*)$/i.exec(s);
      if (m && words.length > 6 && clean(m[2]).length > 4 && good(clean(m[2]))) { return shorten(clean(m[2])); }
      if (words.length > 7 || s.length > 50) {
        m = /(?:,|;| [–—-] | \(| (?:som|slik at|der|hvor|kor|for å|fordi|because|so that|which|where|who|so|då|når|when|as|og da|and we|og vi|hvis|if|please|vennligst|with|sammen med) )/i.exec(s.slice(8));
        if (m) { s = s.slice(0, 8 + m.index); }
        words = s.split(' ');
        if (words.length > 9) { s = words.slice(0, 9).join(' '); }
      }
      return clean(s);
    }
    function good(s) { return s && !/^(?:(?:but|men|so|så) )?(?:we|vi) (?:will |skal |kan |vil |now )?(?:go|reiser|reise|drar|dra|går|gå|prøver|prøve|try|have it|har den|tar den)(?: again| igjen| heller| instead| on| på)*$/i.test(s) && (new RegExp('[' + LET + ']{2}').test(s) || /^\d{1,2} ?[A-Z]$/.test(s)) && !LABEL.test(s) && !GREETING.test(s) && !/^(?:dersom|hvis|if|pris|price|cost|konto|tlf|telefon|phone|vipps)(?![a-zæøå])/i.test(s) && !/^(?:(?:viktig |important )?(?:melding|beskjed|info|informasjon|notice|message|news)|slutt|tilbake|er tilbake|back|(?:i )?(?:tidsrommet|perioden)|kveld|morgen|evening|morning|uke|week|vi|we|det|it|this|dette|løpet|i løpet|møtet|turen|festen|arrangementet|the (?:meeting|trip|event|party)|meeting|trip|event|påmelding|frist|fristen|deadline|all day|hele dagen|heile dagen|alle|everyone|kommer|skal|barna|elevene|dere|you|starter|starts|parents|foreldre|date|dato|avlyst|cancelled|obs|nb|husk|remember|ny|nytt|ny dato|new|new date|the new date|ny tid|\d+)$/i.test(s); }
    function weak(s) { return /^(møtet|turen|festen|arrangementet|(?:the )?(?:meeting|trip|event|party)|påmelding|påmeldingsfrist|frist(?: for påmelding)?|fristen|svarfrist|(?:påmelding|frist|deadline)\b.{0,12}|meld(?: (?:deg|dere|dykk))?(?: (?:på|fra|frå))?|gi beskjed|gje beskjed|svar(?: (?:på )?\S+| til .*)?|betal(?:es|ast|ing)|pay(?:ment)?|rsvp.*|reply|respond|please (?:reply|respond|return)|(?:the )?next one|neste gang|avlyst|cancelled|oppmøte|avreise|hjemkomst|heimkomst|hjemreise|heimreise|retur|departure|return)$/i.test(s); }
    function big(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }

    function lineTitle(n) { // a line that can be a title for the dates near it
      if (n < 0 || n >= lines.length || GREETING.test(lines[n]) || (used[n] || []).some(function (x) { return x.kind !== 'weekday' && !x.skip && !x.written; })) { return ''; }
      var l = lines[n].trim();
      if (monthAt[n] && monthAt[n].line === n && (l.match(/[A-Za-zÀ-ÿ]+/g) || []).length < 2) { return ''; }
      if (/^\W*(?:sted|stad|hvor|kor|where|place|venue|location|pris|cost|price|kontakt|contact|hvem|kven|who|for|målgruppe|from|fra|frå|til|to|side|page)\s*:/i.test(l)) { return ''; }
      if (/^\W*(?:tid|time|kl|k[lI1]\.|når|when)\b/i.test(l) || (BRING.exec(l) || { index: 9 }).index < 3 && !/[A-ZÆØÅ]{4}/.test(l)) { return ''; }
      var s = clean(without(starts[n], starts[n] + lines[n].length));
      return good(s) && s.split(' ').length <= 14 ? shorten(s) : '';
    }
    function uncancel(s) { // "Vi må dessverre avlyse foreldrekaffen" → "foreldrekaffen"
      return s.replace(/^\W*(?:avlyst|avlysning|avlysing|cancelled|canceled|cancellation)\W+(?=\S)/i, '').replace(/^.*(?:^| )(?:avlyse|cancel|utsette|utsetje|postpone) (?:the |our )?/i, '').replace(/^(?:we are|we're|vi|i am|i'm) (?:very |so )?(?:sorry|beklager|må dessverre) (?:to |å )?(?:say|tell you|inform you|announce|si|melde)?(?: that| at)? ?(?:the |our )?/i, '');
    }
    function headline(x) {
      var n, s, spare = '', first = blockFirst(x.line), seen = 0;
      // the sentence before it in the same paragraph
      var said = without(starts[first], x.sentence[0]).split(/[.!?](?:\s+|$)/);
      for (n = said.length - 1; n >= 0; n--) {
        if (GREETING.test(said[n]) || REFERS.test(said[n]) || PAST.test(said[n]) || TOLD.test(said[n]) || LABEL.test(said[n]) || BRING.test(said[n])) { continue; }
        s = shorten(clean(said[n]));
        if (CANCELLED.test(s)) { s = big(uncancel(s)); }
        if (good(s) && !weak(s) && s.length < 60) { return s; }
      }
      for (n = first - 1; n >= 0 && seen < 8; n--) {
        if (!lines[n].trim()) { continue; }
        seen++;
        s = lineTitle(n);
        if (!s) { continue; }
        if (PLAN.test(s) || weak(s) || /(?:skole|skule|barnehage|school|kindergarten|nursery|academy|sfo)$/i.test(s)) { spare = spare || s; continue; }
        if (lines[n].trim().split(/\s+/).length > 9) { spare = spare || s; continue; }
        return s;
      }
      return spare;
    }

    // Is what this date is about called off? In its own part of the sentence, in the next ("Den er dessverre avlyst"), or as a heading
    function off(x, same, at) {
      var a = x.sentence[0], b = x.sentence[1], whole = hidden.slice(a, b), part, next, n;
      if (IF.test(whole) || /(?:^|\s)(?:ikke|ikkje|not)(?: [a-zæøå]+)? (?:avlyst|cancelled|canceled)/i.test(whole)) { return false; }
      if (same.length < 2 && DROPPED.test(whole)) { return true; }
      if (CANCELLED.test(whole)) {
        if (same.length < 2) { return true; }
        part = hidden.slice(x.e, same[at + 1] ? same[at + 1].i : b).split(/(?:^|[\s,;])(?:men|but|og|and|ny|new|i stedet|istedenfor|instead)\s/i)[0];
        if (CANCELLED.test(part)) { return true; }
        part = hidden.slice(at ? same[at - 1].e : a, x.i);
        if (at && /(?:^|[\s,;])(?:men|but|ny|new|i stedet|instead)(?:\s|$)/i.test(part)) { return false; }
        return CANCELLED.test(hidden.slice(a, same[0].i)) || CANCELLED.test(part) && !CANCELLED.test(hidden.slice(same[at - 1] ? same[at - 1].e : a, x.i).split(/[,;]/)[0]);
      }
      next = hidden.slice(b, blockEnd(x.e)).split(/[.!?](?:\s|$)/)[0];
      if (!/[A-Za-z]{3}/.test(next)) { n = blockLast(x.lastLine) + 1; next = lines[n] && !(used[n] || []).length ? lines[n] : ''; }
      if ((CANCELLED.test(next) || DROPPED.test(next)) && !IF.test(next) && next.length < 120 && /^\W*(?:den|det|dette|denne|it|this|møtet|turen|arrangementet|festen|the (?:event|trip|meeting|party)|er|is|avlyst|cancelled|canceled|dessverre|diverre|unfortunately|sorry|vi må|we have)(?![a-zæøå])/i.test(next)) { return true; }
      n = blockFirst(x.line) - 1;
      while (n >= 0 && !lines[n].trim()) { n--; }
      return n >= 0 && /^\W*(?:avlyst|avlysing|cancelled|canceled|cancellation|utgår)\W*$/i.test(lines[n]);
    }

    // "Moved from 14 to 21 January", "it should have been on the 14th, but will be on the 21st": is this the old date?
    function old(x, same, at) {
      var a = x.sentence[0], b = x.sentence[1], whole = hidden.slice(a, b), prev = at ? same[at - 1].e : a, before = hidden.slice(prev, x.i), changed = MOVED.test(whole) || CHANGES.test(whole) || DROPPED.test(whole);
      if (!changed || IF.test(whole) || ARRANGED.test(whole) && same.length < 2 && !MOVED.test(whole)) { return false; }
      var into = /(?:^|[^a-zæøå])(?:til|to|on|blir|er|is|på|ny dato|new date|instead|i stedet|now)(?: (?:den|the|er|is|på|on|i stedet|heller|now|nå|no|instead))*[\s:]*$/i.test(before);
      if (same.length < 2) { return MOVED.test(whole) && !/(?:^|[^a-zæøå])(?:til|to|ny dato(?: er| blir)?|new date(?: is)?)[\s:]*(?:den |the )?$/i.test(before) && (MOVED.test(hidden.slice(x.e, b)) || /(?:fra|frå|from)\s*(?:den |the )?$/i.test(before)); }
      return at < same.length - 1 && !(into && (MOVED.test(before) || CHANGES.test(before)));
    }

    function headFor(x) { // is it the first date below its heading?
      var n = blockFirst(x.line) - 1;
      while (n >= 0 && !lines[n].trim()) { n--; }
      return x.sentence[0] > starts[blockFirst(x.line)] || !(used[n] || []).some(function (y) { return !y.skip; });
    }
    function titleFor(x, f) {
      if (x.named) { return x.named; }
      var a = x.sentence[0], b = x.sentence[1], same = mentions.filter(function (y) {
        return !y.skip && !y.written && !y.heading && !y.plural && !(y.kind === 'weekday' && !found.some(function (g) { return g.x === y; })) && y.i >= a && y.e <= b;
      }), at = same.indexOf(x), left, right, s = '', j, lead, h;
      if (at < 0) { same = [x]; at = 0; }
      left = clean(without(at ? same[at - 1].e : a, x.i).replace(/^\s*\([^)]*\)/, ' '));
      right = clean(without(x.e, same[at + 1] ? same[at + 1].i : b));
      lead = clean(without(a, same[0].i));
      if (same.length > 1) {
        if (good(lead) && !(/:\s*(?:på|on|den|the)?\s*$/i.test(hidden.slice(a, same[0].i)) && good(clean(without(same[0].e, same[1].i))) && !/^\s*\(/.test(hidden.slice(same[0].e)) && good(clean(without(same[same.length - 1].e, b))))) { // name before date
          s = left;
          for (j = at - 1; j >= 0 && !good(s); j--) { s = clean(without(j ? same[j - 1].e : a, same[j].i)); }
        } else { // date before name
          s = right;
          for (j = at + 1; j < same.length && !good(s); j++) { s = clean(without(same[j].e, same[j + 1] ? same[j + 1].i : b)); }
        }
      } else if (/^(?:møt\w*(?: opp)?|oppmøte|meet|arrive|gather|come)$/i.test(left) && good(right)) {
        s = left + ' ' + clean(without(x.e, b).replace(/^[\s\u0003,.]+/, '')).replace(/^(?=[A-ZÆØÅ])/, '– ');
      } else if (/[,;–-]\s*(?:og|men|så|and|but|so)\s+(?:på|on|den|the)?\s*$/i.test(hidden.slice(a, x.i)) && good(right) && right.length > 4) {
        s = right; // "Våren er her, og mandag 12. april starter vi med uteskole"
      } else if (good(left) && (!weak(left) || !good(right))) {
        s = left;
        // "SFO \3 stengt", "No school \3 for staff training"
        if (left.split(' ').length < 3 && good(right) && /^(?:er |is |are |blir )?(?:stengt|closed|avlyst|cancelled|fri|off)\b/i.test(right)) { s = left + ' ' + right; } else if (left.split(' ').length < 2 && /^(?:for|with|i|in|på|med|to|til) /i.test(without(x.e, b).replace(/[\s\u0003]+/g, ' ').trim()) && right.split(' ').length < 6 && /^[a-zæøå]/.test(left)) {
          s = left;
        }
      } else {
        s = right;
        if (x.kind === 'dates' && /^[\s\u0003,|]*(?:(?:at|in|i|på|ved|hos)\s|(?:the )?(?:cafeteria|library|gym|auditorium|hall|school hall|playground|aula|gymsal|storsal|kantin|bibliotek|skolegård|skulegard|klasserom|rom |room ))/i.test(without(x.e, b)) && good(h = headline(x)) && !PLAN.test(h)) { s = h; } // that is only the place
      }
      if (!s && weak(left)) { s = left; }
      if (FULL.test(hidden.slice(a, b)) && same.length > 1 && at && (/^full(?:t|e|teg|tei|book)?/i.test(s) || FULL.test(s) || !good(s) || /^(?:instead|i stedet|i staden)$/i.test(s))) { // the replacement: "… er fullt, men det er plass på ekstrakurset lørdag"
        s = clean(left.replace(new RegExp('^.*?(?:' + FULL.source + '|^full[te]?(?![a-z]))', 'i'), ' ').replace(/^[\s,;.–-]*(?:(?:så|men|og|so|but|and)(?![a-zæøå]))?/i, ' '));
        if (!good(s) || /^(?:(?:vi|we) )?(?:drar|reiser|går|go|are going)?\s*(?:på|on|i stedet|instead)?$/i.test(s)) { s = lead; }
      }
      var whole = hidden.slice(a, b), was = s, verb = /^(ends?|starts?|begins?|opens?|closes?|slutter|sluttar|starter|startar|avsluttes|åpner|opnar|stenger)$/i.exec(s);
      s = shorten(s);
      if (verb && good(lead)) { s = shorten(lead).replace(/ (?:ends|starts|begins|opens|closes|slutter|sluttar|starter|startar|åpner|opnar|stenger)$/i, '') + ' ' + verb[1].toLowerCase(); }
      if (s.split(' ').length > 5 || (/^(vi|we|barna|elevene|elevane|dere|alle|you|the children|children|pupils|students) /i.test(s) && s.split(' ').length > 3)) {
        h = headline(x);
        if (h && h.split(' ').length < 6 && !PLAN.test(h) && good(h) && headFor(x)) { s = h; }
      }
      if (/^\(.*\)$/.test(s)) {
        h = headline(x);
        s = good(h) ? h.replace(/:$/, '') + ' ' + s : s.slice(1, -1);
      }
      if (/^(?:\d{1,2}\.?(?:\s?[-–\/]\s?\d{1,2}\.?)? ?(?:trinn|klasse)|(?:klasse|gruppe|trinn|year|grade|group|class) ?\w{1,3}|\d{1,2} ?[A-Z])$/i.test(s)) {
        h = headline(x);
        if (!good(h) && f.before) { h = f.before.replace(/,? \d{1,2}\.? ?(?:trinn|klasse)$|,? (?:klasse|gruppe|trinn|year|grade|group|class) ?\w{1,3}$|,? \d{1,2} ?[A-Z]$/i, ''); }
        if (good(h) && h !== f.before) { s = h.replace(/:$/, '') + ', ' + s; }
      }
      if (/^\W*(?:dersom|hvis|om det|ved dårlig|ved dårleg|if |in case)/i.test(hidden.slice(a, x.i)) && f.before && !BY.test(hidden.slice(a, x.i))) { s = f.before + ' – ' + tell('reserve', 'reserve'); }
      if (!good(s) || weak(s)) {
        if (!s && lines[blockLast(x.lastLine) + 1] && /^\W*(?:kl\.? ?)?\d{1,2}[.:]\d\d/i.test(lines[blockLast(x.lastLine) + 1]) && x.line && good(h = lineTitle(blockFirst(x.line) - 1))) { return big(h.replace(/^(?:program|programme|dagsprogram|kjøreplan) (?:for|over|of)(?: the)? /i, '')); }
        h = at > 0 && weak(s) && f.before ? f.before : at > 0 && good(lead) && !weak(lead) ? shorten(lead) : adjacent(x, was) || headline(x);
        if (h && PLAN.test(h) && f.before && weak(s)) { h = f.before; }
        if (!good(h) && weak(s) && f.before) { h = f.before; }
        if (good(h)) {
          s = s.replace(/^rsvp.*/i, 'RSVP');
          if (weak(s) && !/^(meld.*|gi beskjed|gje beskjed|svar.*|reply|respond|please .*|next one|the next one|neste gang|betal.*|pay.*|møtet|turen|festen|arrangementet|(?:the )?(?:meeting|trip|event|party))$/i.test(s)) { s = s + ': ' + h; } else { s = h; }
        }
      }
      if (s && s.split(' ').length < 4) { // "Term starts", not "Term"
        m = whole.toLowerCase().indexOf(s.toLowerCase());
        verb = m >= 0 && /^\s+(starter|startar|starts|begins|ends|slutter|sluttar|åpner|opnar|opens|closes|stenger|resumes|begynner|byrjar)(?![a-zæøå])/i.exec(whole.slice(m + s.length));
        if (verb) { s += ' ' + verb[1]; }
      }
      if (BRING.test(s) && BRING.exec(s).index < 2 && /^(?:the )?(?:turen?|trip|festen?|party|møtet?|meeting|arrangementet?|event)$/i.test(left)) { s = left; }
      if (!f.shifted && !off(x, same, at) && x.kind === 'dates' && x.items.length === 1 && same.indexOf(x) >= 0 && old(x, same.filter(function (y) { return y.kind === 'dates'; }), same.filter(function (y) { return y.kind === 'dates'; }).indexOf(x))) {
        m = MOVED.exec(s) || CHANGES.exec(s) || DROPPED.exec(s);
        if (m && m.index > 4 && good(clean(s.slice(0, m.index)))) { s = clean(s.slice(0, m.index)); }
        note(f, 'cancelled', -0.3, 'Den gamle datoen: noe er flyttet.', 'The old date: something was moved.');
        return tell('Flyttet: ', 'Moved: ') + big(s);
      }
      if (!f.shifted && off(x, same, at)) {
        s = uncancel(s);
        m = CANCELLED.exec(s) || DROPPED.exec(s);
        if (m && m.index > 4 && good(clean(s.slice(0, m.index)))) { s = clean(s.slice(0, m.index)); }
        if (CANCELLED.test(s) && s.split(' ').length < 3 && new RegExp('[' + LET + ']{4}').test(left) && !CANCELLED.test(left)) { s = left; }
        s = s.replace(/^\W*(?:avlyst|cancelled|canceled|avlysing)\W+(?=\S)/i, '').replace(/ (?:er |blir |is |will be |has been )?(?:dessverre |diverre |unfortunately )?(?:avlyst|cancelled|canceled)$/i, '');
        if (!CANCELLED.test(s) || s.split(' ').length > 1) { s = tell('Avlyst: ', 'Cancelled: ') + big(s); }
        note(f, 'cancelled', -0.3, 'Notatet sier at det er avlyst.', 'The note says it is cancelled.');
      }
      var due = BY.test(hidden.slice(Math.max(a, x.i - 14), x.i)) || /(frist|deadline|\bdue\b|rsvp)/i.test(whole) && same.length === 1;
      if (due && s && !/(frist|deadline|due|rsvp)/i.test(s)) { s = (/^(?:påmelding|svar):/i.test(s) ? '' : tell('Frist: ', 'Deadline: ')) + s; f.flags.push('deadline'); }
      if ((!s || !good(s)) && at > 0 && f.before) { s = f.before; }
      if (!s || !new RegExp('[' + LET + ']{2}').test(s)) {
        s = due ? tell('Frist', 'Deadline') : tell('Fra et notat', 'From a note');
        note(f, 'title', -0.7, 'Notatet sier ikke hva det er.', 'The note does not say what it is.');
      }
      if (SIDE.test(s)) { // the price, the place or the doors: the heading says what it is
        h = !/(?:sale|salg|sold|available|selges|kjøpes)/i.test(whole) && lineTitle(x.line - 1) || '';
        f.headed = good(h) && !SIDE.test(h) && !PLAN.test(h) && h.split(' ').length < 8;
        if (!f.headed) { f.where = true; h = headline(x); }
        if (good(h) && !SIDE.test(h)) { s = shorten(clean(h)); }
      }
      // "Riverside Hall, 23 January, 7pm: Quiz night": where it is, is not what it is
      m = /^([^:]{4,40}): (\S.{3,})$/.exec(s);
      if (m && VENUE.test(m[1])) { f.venue = m[1]; s = m[2]; } else if (VENUE.test(s) && !eventful(s.replace(/\s?\S+$/, ''))) {
        h = [right, lineTitle(x.lastLine + 1), lineTitle(x.line - 1), lineTitle(x.line - 2)].filter(function (q) { q = clean(q); return good(q) && !VENUE.test(q) && EVENTISH.test(q.split(/ (?:med|with|for|i|på|in|at) /)[0]); })[0];
        if (h) { f.venue = s; s = shorten(clean(h)); } else { f.where = true; }
      }
      return big(s);
    }
    // alone: how many dates have a line to themselves; below: and their names stand under them
    var taken = {}, alone = 0, below = false;
    lines.forEach(function (l, n) {
      if ((used[n] || []).some(function (x) { return !x.written && x.line === n; }) && !good(clean(without(starts[n], starts[n] + l.length)))) {
        if (!alone++) { below = !n || !lines[n - 1].trim() || PLAN.test(lines[n - 1]) || GREETING.test(lines[n - 1]); }
      }
    });
    function adjacent(x) { // a date alone on its line: the name is on the line above, or else below
      var first = blockFirst(x.line), last = blockLast(x.lastLine), n = first - 1, s;
      if (!good(clean(without(starts[first], starts[last] + lines[last].length)))) {
        if (n >= 0 && lines[n].trim() && !(below && alone > 1) && !(taken[n] && taken[n] !== x)) {
          s = lineTitle(n);
          if (s && !PLAN.test(s)) { return s; }
        }
        s = headline(x);
        if (s && !PLAN.test(s) && !(taken[s] && taken[s] !== x) && alone < 2) { taken[s] = x; return s; }
        n = last + 1;
        while (n < lines.length && n < last + 5 && (LABEL.test(lines[n]) || /^\W*(?:hvem|kven|who|for|målgruppe|sted|stad|hvor|kor|where|place|venue)\s*:/i.test(lines[n]) || (lines[n].trim() && !/[a-zæøå]{3}/i.test(without(starts[n], starts[n] + lines[n].length))) || TIME_LABEL.test(lines[n]))) { n++; }
        if (n < lines.length && lines[n].trim() && !ANY_LABEL.test(lines[n])) {
          s = lineTitle(n);
          if (s) { taken[n] = x; return s; }
        }
      }
      return '';
    }

    function timeFor(x, f) {
      var a = x.sentence[0], b = x.sentence[1], c, n, l, s, chain = x, more, j;
      var own = mentions.filter(function (y) { return !y.skip && !y.recurs && !(y.short && !y.placed); });
      function between(p0, p1) {
        return times.filter(function (z) { return z.i >= p0 && z.e <= p1 && !/(?:instead of|rather than|i stedet for|istedenfor|i staden for|ikke|ikkje|not)\s+(?:at )?$/i.test(hidden.slice(Math.max(0, z.i - 20), z.i)) && !own.some(function (y) { return y.i < z.e && z.i < y.e; }); });
      }
      function nextOf(y) { var k = own.indexOf(y); return own[k + 1]; }
      // up to the next date in the sentence; dates that only follow each other share what comes after
      more = nextOf(x);
      while (more && more.i < b && /^[\s,]*(?:og|and|&|eller|or|samt)?\s*(?:på|on|den)?\s*$/i.test(hidden.slice(chain.e, more.i)) && !between(chain.e, more.i).length) { chain = more; more = nextOf(more); }
      c = between(chain.e, more && more.i < b ? more.i : b);
      if (c.length && more && more.i < b && /^[\s,]*(?:på|on|den)?\s*$/i.test(hidden.slice(c[c.length - 1].e, more.i))) {
        // "avreise kl. 9 mandag og hjemkomst kl. 15 onsdag"
        l = between(own.indexOf(x) > 0 ? Math.max(a, own[own.indexOf(x) - 1].e) : a, x.i);
        if (l.length && /^[\s,]*(?:på|on|den)?\s*$/i.test(hidden.slice(l[l.length - 1].e, x.i))) { c = l.slice(-1); }
      }
      if (!c.length) {
        j = own.indexOf(x);
        c = between(j > 0 && own[j - 1].e > a ? own[j - 1].e : a, x.i).filter(function (z) { return !z.bare; }); // those belong to the date before them
        if (c.length && BY.test(hidden.slice(a, x.i)) && !/^[\s,]*(?:på|on|den)?\s*$/i.test(hidden.slice(c[c.length - 1].e, x.i))) { c = []; } // "åpent 8–16 for dem som er påmeldt innen 12. februar"
        // between two dates, a clock time belongs to the first, unless each has its own in front
        if (c.length && j > 0 && own[j - 1].e > a) {
          c = /^[\s,]*(?:på|on|den)?\s*$/i.test(hidden.slice(c[c.length - 1].e, x.i)) && (c.length > 1 || between(j > 1 ? Math.max(a, own[j - 2].e) : a, own[j - 1].i).length) ? c.slice(-1) : [];
        }
      }
      if (!c.length && !(more && more.i < b)) {
        // the rest of the paragraph, then lines like "Tid: 18.00"
        l = blockEnd(x.e);
        more = nextOf(chain);
        c = BY.test(hidden.slice(a, x.i)) ? [] : between(b, more ? Math.min(more.sentence && more.sentence[0] >= b ? more.sentence[0] : more.i, l) : l);
        if (c.length) {
          f.later = true;
          s = sentenceOf(c[0].i, c[0].e);
          if (/(?:stenge|åpent|ope |closes|open |klubb|club|sfo)/i.test(hidden.slice(s[0], s[1])) && s[0] >= b - 1) { f.borrowed = true; }
        }
        for (n = blockLast(x.lastLine) + 1; !c.length && n < lines.length && n < blockLast(x.lastLine) + 5; n++) {
          if (more && more.line <= n) { break; }
          s = lines[n];
          if (!s.trim()) { if (n > blockLast(x.lastLine) + 1) { break; } continue; }
          if (/^\W*(?:sted|stad|hvor|kor|where|place|venue|location)/i.test(s)) { continue; }
          l = between(starts[n], starts[n] + s.length);
          if (l.length && (TIME_LABEL.test(s) || n <= blockLast(x.lastLine) + 2 || s.trim().split(/\s+/).length <= 6 || l[0].i - starts[n] < 4)) {
            c = l;
            f.later = true;
            // "SFO stenger kl. 16.30" on the line below is another matter
            if (!TIME_LABEL.test(s) && !/^\W*(?:depart|avreise|avgang|ankomst|arriv|oppmøte|vi (?:møtes|starter|startar|begynner|reiser)|we (?:meet|leave|start|begin)|møt|meet|åpning|dørene|doors|buss|bus|fra|frå|from)/i.test(s) && l[0].i - starts[n] > 4 && good(clean(without(starts[n], starts[n] + s.length)))) { f.borrowed = true; }
          }
        }
        // or a line above it, under the same title: "Tid: 18.00" / "Dato: 14. januar"
        n = x.line - 1;
        if (!c.length && n >= 0 && TIME_LABEL.test(lines[n]) && !(used[n] || []).length && !own.some(function (y) { return y.i < x.i && blockLast(y.lastLine) >= n - 1; })) { c = between(starts[n], starts[n] + lines[n].length); }
      }
      if (!c.length && x.kind === 'dates' && a > blockStart(x.i) && (own.indexOf(x) < 1 || own[own.indexOf(x) - 1].e < blockStart(x.i))) { // "Vi møtes kl. 9. Turen er torsdag 14. januar."
        c = between(blockStart(x.i), a);
        if (c.length) { f.later = true; }
      }
      if (!c.length) { // the bare hours of "14. januar 17-19"
        s = /^\s*[,:]?\s*(?:fra |from )?(\d{1,2})\s?[-–—]\s?(\d{1,2})(?!\d|[.\/:]\d)(?!\s*[a-zæøå]{3})/i.exec(hidden.slice(x.e, b));
        if (s && +s[1] >= 7 && +s[1] < +s[2] && +s[2] <= 24) { return { i: 0, from: +s[1] * 60, to: +s[2] * 60 }; }
        return null;
      }
      var t0 = { from: c[0].from, to: c[0].to, guess: c[0].guess, fixed: c[0].fixed };
      if (t0.to === null && c[1] && c[1].from > t0.from && c[1].to === null &&
          /(til|to|until|slutt|ferdig|hjemkomst|heimkomst|hjemme|heime|hent\w*|end\w*|pick.?up|tilbake|back|return\w*|finish\w*|avslutt\w*|over)(?:[^.]|ca\.){0,12}$/i.test(hidden.slice(c[0].e, c[1].i)) &&
          !/(senest|frist)/i.test(hidden.slice(c[0].e, c[1].i))) { t0.to = c[1].from; }
      // "kl. 12 og kl. 15", "at 2pm and 6.30pm": the same thing twice
      t0.again = c.slice(1).filter(function (z, k) { return /^[\s,]*(?:og|and|&|samt)?\s*(?:igjen|again)?\s*$/i.test(hidden.slice(c[k].e, z.i)); });
      t0.again = t0.again.length === c.length - 1 && t0.to === c[0].to ? t0.again.map(function (z) { return { from: z.from, to: z.to }; }) : [];
      if (c.length === 1 && c[0].again > c[0].from) { t0.again = [{ from: c[0].again, to: null }]; }
      if (t0.to === null && c[0].i >= x.e) { // a programme: rows that each start with a clock time, until the last
        var rows = [], nn = lineOf(c[0].i), stopAt = own.filter(function (y) { return y.i > x.i; })[0];
        while (nn < lines.length && (!stopAt || nn < stopAt.line) && lines[nn].trim()) {
          l = between(starts[nn], starts[nn] + lines[nn].length);
          if (!l.length || !/^\W*(?:kl\.?|ca\.?)?\s*$/i.test(hidden.slice(starts[nn], l[0].i)) || rows.length && l[0].from <= rows[rows.length - 1].from) { break; }
          rows.push(l[0]);
          nn++;
        }
        if (rows.length > 1) { t0.to = rows[rows.length - 1].to || rows[rows.length - 1].from; f.flags.push('programme'); }
      }
      s = hidden.slice(a, b);
      if (t0.from < 720 && !/^0/.test(hidden.slice(c[0].i).replace(/^\D+/, '')) && t0.from >= 420 && c[0].guess && /(kveld|evening|tonight)/i.test(s)) { t0.from += 720; }
      return t0;
    }

    function bringFor(x) {
      var out = [], first = blockFirst(x.line), last = blockLast(x.lastLine), n, body, own = mentions.filter(function (y) { return y === x || (!y.skip && !y.plural && !(y.bare && !weekAt[y.line])); });
      var next = own[own.indexOf(x) + 1], prev = own[own.indexOf(x) - 1], a = Math.max(starts[first], prev ? prev.e : 0), b = starts[last] + lines[last].length;
      for (n = last + 1; n < lines.length && n <= last + 5 && lines[n].trim() && !(used[n] || []).some(function (y) { return !y.bare && !y.plural; }); n++) { b = starts[n] + lines[n].length; }
      if (next && next.i < b) { b = next.i; }
      body = text.slice(a, x.i).split(/[.!?;\n](?=\s|$)/).slice(0, -1).join('. ') + '. ' + text.slice(x.e, b);
      body.split(/[.!?;](?=\s|$)|\n(?=\s*(?:[-•*]|[A-ZÆØÅ]))/).forEach(function (s) {
        s = s.replace(/\s+/g, ' ');
        var m = BRING.exec(s), cut;
        if (!m) { return; }
        cut = s.slice(0, m.index).lastIndexOf(',');
        if (cut < 0) { cut = Math.max(s.slice(0, m.index).lastIndexOf(' – '), s.slice(0, m.index).lastIndexOf('(') - 1, s.slice(0, m.index).lastIndexOf(': ')); }
        s = s.slice(cut < 0 ? 0 : cut + 1);
        s = s.replace(/^[\s\W]+/, '').replace(/[\s,)(|–-]+$/, '').replace(/^(?:og|and|så|so) /i, '');
        if (s.length > 5) { out.push(big(s.slice(0, 160))); }
      });
      return out.slice(0, 3).join('. ');
    }

    function locationFor(x) {
      var n, m, top = Math.max(0, x.line - 4), end = Math.min(lines.length, x.lastLine + 6);
      for (n = x.lastLine; n < end; n++) {
        if (n > x.lastLine && (used[n] || []).some(function (y) { return y.kind === 'dates'; })) { break; }
        if ((m = /(?:^|[\s|,.])(?:sted|stad|hvor|kor|where|place|venue|location)\s*:\s*([^|\n]{2,60})/i.exec(lines[n]))) { return m[1].trim(); }
      }
      for (n = x.line - 1; n >= top; n--) {
        if ((used[n] || []).some(function (y) { return y.kind === 'dates'; })) { break; }
        if ((m = /^\W*(?:sted|stad|hvor|kor|where|place|venue|location)\s*:\s*(.{2,60})/i.exec(lines[n]))) { return m[1].trim(); }
      }
      return '';
    }

    function stamp(day, minutes) { day += Math.floor(minutes / 1440); minutes = ((minutes % 1440) + 1440) % 1440; return iso(day) + 'T' + two(Math.floor(minutes / 60)) + ':' + two(minutes % 60); }

    found.sort(function (a, b) { return a.x.i - b.x.i || a.day - b.day; });
    var dated0 = mentions.some(function (y) { return y.kind !== 'weekday' && y.kind !== 'relative' && !y.written; });
    function inText(t) { return !mentions.some(function (y) { return y.i < t.e && t.i < y.e; }); } // "12.01" is a date here, not a time
    // A list of days with food, names or subjects, not events: a menu, a rota, a timetable
    var daily = (function () {
      var list3 = found.filter(function (f) { return f.x.kind === 'dates' || f.x.kind === 'days'; }).map(function (f) {
        var x = f.x, k = mentions.indexOf(x), end = mentions[k + 1] && mentions[k + 1].line === x.line ? mentions[k + 1].i : starts[x.lastLine] + lines[x.lastLine].length;
        return { f: f, name: hidden.slice(x.e, end) + ' ' + (/^\W*$/.test(hidden.slice(starts[x.line], x.i)) ? '' : hidden.slice(starts[x.line], x.i)) };
      });
      var near3 = list3.filter(function (q, k) { return [list3[k - 1], list3[k + 1]].some(function (z) { return z && Math.abs(z.f.day - q.f.day) < 5 && z.f.day !== q.f.day; }); });
      var plain3 = near3.filter(function (q) { return !eventful(q.name) && !IS.test(q.name) && !times.some(function (t) { return inText(t) && t.i >= starts[q.f.x.line] && t.e <= starts[q.f.x.line] + lines[q.f.x.line].length; }); });
      if (near3.length < 3 || plain3.length * 2 < near3.length) { return null; }
      return { these: near3.map(function (q) { return q.f; }), menu: STANDING.test(text) || near3.filter(function (q) { return FOOD.test(q.name); }).length * 3 > near3.length };
    })();
    // "fully booked" belongs to the date before it in its sentence, or to the first one after it; another day there is the replacement
    function isFull(x) {
      var a = x.sentence[0], b = Math.max(x.sentence[1], starts[x.lastLine] + lines[x.lastLine].length), said = hidden.slice(a, b), hit = FULL.exec(said), at, all, before, own;
      if (!hit) { return false; }
      at = a + hit.index;
      if (at > x.e && /[.!?]\s/.test(hidden.slice(x.e, at))) { return false; }
      all = mentions.filter(function (y) { return !y.skip && y.i >= a && y.e <= b && found.some(function (g) { return g.x === y; }); });
      before = all.filter(function (y) { return y.e <= at; });
      own = before.length ? before[before.length - 1] : all[0];
      return own === x;
    }
    // What is no event at all is left out
    found = found.filter(function (f) {
      var x = f.x, line = lines[x.line], said = text.slice(x.sentence[0], x.sentence[1]), left = hidden.slice(starts[x.line], x.i), right = hidden.slice(x.e, starts[x.lastLine] + lines[x.lastLine].length);
      if (f.flags.indexOf('just-passed') >= 0 || f.last < today && !(x.kind === 'dates' && (x.items.length > 2 || mentions.length > 2 && !/[.!?]\s*$/.test(line)))) { return false; } // the past rows of a list of dates stay, never sure
      if (isFull(x)) { return false; }
      // "Uke 7, 15.–19. februar": the days say more than the week
      if (x.kind === 'week' && mentions.some(function (y) {
        if (y.kind !== 'dates' || y.skip || y.items.length !== 2 || !y.items[1].range || eventful(clean(without(Math.min(x.e, y.e), Math.max(x.i, y.i))))) { return false; }
        var name = clean(y.line === x.line ? without(x.sentence[0], x.i) : outside(x).replace(/\u0002/g, ' '));
        if (y.line !== x.line && (y.line !== x.lastLine + 1 || good(name) && good(clean(outside(y).replace(/\u0002/g, ' '))) || !found.some(function (g) { return g.x === y && g.day <= f.last && g.last >= f.day; }))) { return false; }
        if (y.i > x.e && good(name) && !weak(name)) { y.named = big(shorten(name)); }
        return true;
      })) { return false; }
      if (AGE.test(hidden.slice(x.sentence[0], x.i)) && !DEADLINE.test(said.replace(/(?:innen|by|before|før)(?![a-zæøå])/gi, ' '))) { return false; }
      if (/^\W*(?:datert|dated|published|publisert|published on|minutes approved|referat godkjent)\W*(?:den |on )?$/i.test(hidden.slice(x.sentence[0], x.i))) { return false; }
      if (WRITTEN.test(left) && !/[a-zæøå]{3}/i.test(right.replace(WRITTEN_WORDS, ' '))) { return false; }
      // "Bergen kommune, 12. januar 2027": the head of a letter, with nothing else on the line
      if (x.kind === 'dates' && x.items.length === 1 && place(x.line).top < 4 && filled.length > 1 && !/[a-zæøå]/i.test(right) && !times.some(function (t) { return t.i >= starts[x.line] && t.e <= starts[x.line] + line.length; }) &&
        (f.d.y && SENDER.test(left) || /^\W*[A-ZÆØÅ][a-zæøå]+, (?:den )?$/.test(left) && f.d.y)) { return false; }
      if (x.kind === 'dates' && f.day - ref < 60 && !/[a-zæøå]/i.test(hidden.slice(0, starts[x.line])) && filled.length + said.length > 1) { // it opens the text
        if (/^\W*(?:i dag|today|per|as of)(?![a-zæøå])/i.test(left) || /^\W*(?:from|fra) (?!og|og med)[^,]{3,30},\s*$/i.test(left) || /^\W*(?:vedtok|vedtar|åpnet|ble|fikk|var|startet|kom|was|were|approved|opened|decided)(?![a-zæøå])/i.test(right)) { return false; }
        if (!/[a-zæøå]/i.test(left) && filled.length > 1 && SENDER.test(right)) { return false; }
        if (!/[a-zæøå]/i.test(left) && (x.closed || /^\s*[.]?\s+[A-ZÆØÅ][^.!?\n]*[.!?]/.test(right) && /\.\s*$/.test(hidden.slice(x.i, x.e + 1)))) { return false; } // "Mandag 11. januar 2027. Vi har fått ny gymlærer."
      }
      if (x.kind === 'relative' && /\?/.test(said)) { return false; }
      if (/weekday|relative/.test(x.kind) && (THANKS.test(said) || /(?:^|\s)\d{1,2} ?[-–] ?\d{1,2}(?=\s|[.,!])/.test(said) && /(?:^|[^a-zæøå])(?:won|lost|beat|drew|vant|tapte|slo|resultat|seier)(?![a-zæøå])/i.test(said))) { return false; }
      if (daily && daily.menu && daily.these.indexOf(f) >= 0) { return false; }
      if (THANKS.test(said) && f.day - ref > 200) { return false; }
      // a menu, or what is done every week
      return !(x.kind === 'weekday' && !weekAt[x.line] && !dated0 && STANDING.test(text) && mentions.filter(function (y) { return y.kind === 'weekday'; }).length > 2);
    });
    var before = '';
    var items = found.map(function (f) {
      f.before = before;
      var x = f.x, title = titleFor(x, f), c = timeFor(x, f), all = true, a = iso(f.day), b = iso(f.last + 1), n, ls = [], extra = bringFor(x);
      if (f.flags.indexOf('deadline') < 0 && f.flags.indexOf('title') < 0 && !(before && weak(title.split(':')[0])) && f.flags.indexOf('told') < 0) { before = title.replace(/^(?:Avlyst|Cancelled|Flyttet|Moved): /, ''); }
      if (c && f.day === f.last) {
        all = false;
        if (c.guess) { note(f, 'clock', 0.8, 'Klokkeslettet er lest som ' + stamp(0, c.from).slice(11) + '.', 'The time was read as ' + stamp(0, c.from).slice(11) + '.'); }
        f.afternoon = !!c.guess && !c.fixed && !f.borrowed; // "halv seks" is after noon at a school
        if (c.fixed) { note(f, 'clock', 0.7, 'Klokkeslettet er vanskelig å lese.', 'The time is hard to read.'); }
        if (f.later) { f.sure *= 0.95; }
        if (f.borrowed) { note(f, 'clock', -0.7, 'Klokkeslettet er tatt fra linjen under.', 'The time comes from the line below.'); }
        a = stamp(f.day, c.from);
        if (c.to !== null && c.to <= c.from && c.from >= 1080 && c.to <= 360) { c.to += 1440; }
        if (c.to === null || c.to <= c.from) {
          f.why.push(tell('Notatet sier ikke når det slutter: satt til én time.', 'The note does not say when it ends: one hour was taken.'));
          b = stamp(f.day, c.from + 60);
        } else { b = stamp(f.day, c.to); }
      } else if (x.timed && c) {
        all = false;
        a = stamp(f.day, x.timed.from);
        b = stamp(f.last, c.from);
      } else if (c && !f.week) {
        n = stamp(0, c.from).slice(11) + (c.to !== null && c.to > c.from ? '–' + stamp(0, c.to).slice(11) : '');
        extra = (tell('Kl. ', 'Time: ') + n) + (extra ? '. ' + extra : '');
      }
      for (n = x.line; n <= x.lastLine; n++) { ls.push(n); }
      f.again = c && !all && c.again || [];
      return {
        last: f.last, kind: x.kind, title: title, start: a, end: b, all_day: all, line: ls.map(function (k) { return lines[k].trim(); }).join(' '), lines: ls,
        sure: Math.round(Math.min(0.97, f.sure) * 100) / 100, why: f.why, flags: f.flags, notes: extra, location: locationFor(x) || f.venue || ''
      };
    });

    // Is the name the right one? In the date's own sentence, yes; from another line only where the note is laid out plainly
    (function () {
      function plain(s) { return s.toLowerCase().replace(/[^a-zæøåéö0-9]+/g, ' ').trim(); }
      function base(t) { return plain(t.replace(/^[^:]{3,16}: /, '').replace(/(?: – reserve|, .*|\(.*)$/, '')); }
      function dated(n) { return (used[n] || []).some(function (y) { return !y.skip && !y.written && y.kind !== 'weekday'; }); }
      function beside(n, step) { // the nearest line above or below that has words, but not a date
        for (n += step; n >= 0 && n < lines.length; n += step) { if (lines[n].trim()) { return dated(n) ? -1 : (lineTitle(n) ? n : -1); } }
        return -1;
      }
      var alones = found.filter(function (f) { return f.x.kind !== 'weekday' && !good(clean(outside(f.x).replace(/\u0002/g, ' '))); }), first = alones[0], last = alones[alones.length - 1];
      var up = first && beside(blockFirst(first.x.line), -1) >= 0, down = last && beside(blockLast(last.x.lastLine), 1) >= 0;
      items.forEach(function (it, k) {
        var x = found[k].x, name = plain(it.title.replace(/^[^:]{3,12}: /, '')).split(' ').slice(0, 3).join(' '), here, n, para, others, left, right;
        if (it.flags.indexOf('title') >= 0) { return; }
        here = plain(text.slice(x.sentence[0], x.sentence[1]));
        if (name.split(' ').every(function (w4) { return (' ' + here + ' ').indexOf(' ' + w4 + ' ') >= 0; })) {
          // "Kakesalg 22. januar Filmkveld": before or after?
          n = mentions.filter(function (y) { return !y.skip && !y.written && y.i >= x.sentence[0] && y.e <= x.sentence[1] && y.kind === 'dates'; });
          left = clean(hidden.slice(lineOf(x.sentence[0]) === x.line ? x.sentence[0] : starts[x.line], x.i));
          right = hidden.slice(x.e, Math.min(x.sentence[1], starts[x.lastLine] + lines[x.lastLine].length));
          if (n.length < 2 && good(left) && EVENTISH.test(left) && !DEADLINE.test(left) && /^\s*(?:[-–—|]\s*)?[A-ZÆØÅ][a-zæøå]/.test(right) && EVENTISH.test(clean(right).split(/[,.(]/)[0]) && !/^\s*[-–—|]?\s*(?:Kl|Klokk|From|At|Tid|Time|Sted|Stad|Bring|Husk|Ta)(?![a-zæøå])/.test(right)) {
            note(it, 'name', -0.72, 'Notatet nevner to ting ved denne datoen.', 'The note has two names by this date.');
          }
          // "Bake sale 22 January Film night 5 February Disco": a name before the first and after the last
          if (n.length > 1 && EVENTISH.test(clean(hidden.slice(x.sentence[0], n[0].i))) && EVENTISH.test(clean(hidden.slice(n[n.length - 1].e, x.sentence[1])).split(/[,.(]/)[0])) {
            note(it, 'name', -0.72, 'Notatet nevner to ting ved denne datoen.', 'The note has two names by this date.');
          }
          return;
        }
        // one date between two names
        if (alones.length === 1 && found.length === 1 && up && down && EVENTISH.test(clean(lines[beside(blockFirst(x.line), -1)])) && EVENTISH.test(clean(lines[beside(blockLast(x.lastLine), 1)])) && clean(lines[beside(blockLast(x.lastLine), 1)]).split(' ').length < 5) {
          note(it, 'name', -0.72, 'Notatet nevner to ting ved denne datoen.', 'The note has two names by this date.');
          return;
        }
        others = found.filter(function (g, j) { return g.x !== x && base(items[j].title) !== base(it.title) && items[j].flags.indexOf('deadline') < 0 && !weak(items[j].title.split(':')[0]); });
        if (!others.length) { return; }
        for (n = x.line; n >= 0 && plain(lines[n]).indexOf(name) < 0; n--) { /* up to the line of the name */ }
        if (n < 0) { for (n = x.lastLine; n < lines.length && plain(lines[n]).indexOf(name) < 0; n++) { /* or down */ } }
        // its own paragraph, with this one date in it
        para = n < lines.length && !found.some(function (g) { return g.x !== x && g.x.line >= firstOf(x.line) && g.x.line <= lastOf(x.line); }) && n >= firstOf(x.line) && n <= lastOf(x.line);
        if (para) { return; }
        if (alones.indexOf(found[k]) >= 0 && alones.length > 1 && up !== down && n === beside(up ? blockFirst(x.line) : blockLast(x.lastLine), up ? -1 : 1)) { return; }
        note(it, 'name', -0.72, 'Navnet er tatt fra en annen linje.', 'The name comes from another line.');
      });
      function firstOf(n) { while (n > 0 && lines[n - 1].trim()) { n--; } return n; }
      function lastOf(n) { while (n + 1 < lines.length && lines[n + 1].trim()) { n++; } return n; }
    })();

    // Sure needs all of the evidence below. `sure` from before the gate only orders what is unsure.
    // → '' when everything is there, or else what is missing
    function missing(it, f) {
      var x = f.x, d = f.d || { wd: null }, items2 = x.items || [], own = clause(x), a = own[0], b = own[1], said = hidden.slice(x.sentence[0], x.sentence[1]), here = text.slice(a, b);
      var row = hidden.slice(starts[x.line], starts[x.lastLine] + lines[x.lastLine].length), around = near(x.sentence[0], x.sentence[1]);
      var one = x.items && x.items.length === 1, span = x.items && x.items.length === 2 && x.items[1].range, name = it.title.replace(/^(?:Frist|Deadline): /, '');
      var dates = mentions.filter(function (y) { return y.kind === 'dates' && !y.written && !y.skip; });
      // the date itself: day and month together, read without a guess; or a day in a clean list below its month
      // (Norwegian weeks have one numbering; "vinterferie uke 8" is plain)
      if (x.kind === 'days' ? !monthList(x, f) : x.kind === 'week' ? lang !== 'nb' || x.weeks.length !== 1 || !/(?:ferie|stengt|stengd)(?![a-zæøå])/i.test(name) : x.kind !== 'dates' || x.weekOf || x.weekSpan || x.weekNo && f.flags.indexOf('week') >= 0 || x.maybeTime || x.maybeWritten) { return 'day'; }
      if (items2.some(function (e) { return e.fixed || e.monthFixed || e.spaced || e.broken || e.wdFixed || e.a && !known(e, f); })) { return 'day'; }
      if (d.wd !== null && !f.fits) { return 'weekday'; }
      if (f.flags.some(function (g) { return !/^(?:deadline|programme|order-by-weekday)$/.test(g) && !(g === 'clock' && f.afternoon); }) || it.flags.indexOf('name') >= 0) { return 'flag'; }
      // the year: the next time this day comes, soon
      if (f.day < today || f.day - today > 300 || !f.explicit && nearest(parts(f.day).m, parts(f.day).d, today).next !== f.day) { return 'year'; }
      if (place(x.line).top < 3 && /(?:^|\n)\W*(?:til stede|tilstede|present|attendees|fraværende|referent|absent)\s*:/i.test(text)) { return 'told'; } // minutes
      // one thing in its sentence, or its part of the sentence, and the name there
      if (daily && daily.these.indexOf(f) >= 0) { return 'list'; }
      if (f.where) { return 'name'; }
      if (/^(?:(?:the )?(?:next one|next|neste|neste gang|next time|det|this|går|er|blir|starter|is|starts)$|(?:vi|we|du|dere|de|den|det|you|they|it) )/i.test(name) && !/^(?:vi|we) (?:har|have) /i.test(name)) { return 'name'; }
      if (mentions.some(function (y) { return y !== x && y.i < b && y.e > a && !(y.kind === 'week' && x.weekNo); })) { return 'several'; }
      if (!f.headed && !inside(name, here) && !(name.indexOf(', ') > 0 && b - a < said.length && inside(name.slice(name.indexOf(', ')), here) && inside(name, text.slice(x.sentence[0], x.sentence[1]))) && !under(x, dates) && !above(x, name) && !listed(x, name)) { return 'name'; }
      var bare = said.replace(HARMLESS, ' '); // "ikke glem", "no need to book"
      if (NOT.test(bare) || TROUBLE.test(bare)) { return 'doubt'; }
      // it is announced: not told, doubted, denied, moved or called off, here or beside it
      if (PAST.test(said) || TOLD.test(said) || REFERS.test(said) || IF.test(said) || DOUBT.test(loose(x)) || /\?/.test(said) || ISSUE.test(said) && !d.y && x.line < 2) { return 'told'; }
      if ([said, around[0], around[1]].some(function (q) { return !IF.test(q) && !/(?:kan|may|might) (?:[a-zæøå]+ )?(?:bli|be)(?![a-z])/i.test(q) && (CANCELLED.test(q) || DROPPED.test(q) || MOVED.test(q) || CHANGES.test(q)); })) { return 'moved'; }
      if (!announced(x, a, b) || BACK.test(around[1])) { return 'doubt'; }
      if (!(d.wd !== null || span || items2.length > 1 || x.kind !== 'dates' || IS.test(said) || eventful(it.title) || !it.all_day || rows(x))) { return 'told'; }
      if (wordless(x, dates) || heading(x, it, dates)) { return 'written'; }
      // nothing in the way the note is laid out had to be interpreted
      if (gridRows > 1 && !f.fits || !oneRow(x, row) || weekAt[x.line] && weekAt[x.line].x !== x && weekAt[x.line].x.kind === 'week' && !f.fits || x.kind === 'dates' && monthAt[x.line] && monthAt[x.line].m !== parts(f.day).m) { return 'layout'; }
      if (/(?:^|[^a-zæøå])(?:hver|kvar|every|each|annenhver|ukentlig|weekly|monthly|månedlig|from now|week (?:commencing|beginning)|w\/c)(?![a-zæøå])/i.test(said) || one && /(?:fra og med|frå og med|f\.? ?o\.? ?m)/i.test(said)) { return 'repeats'; }
      if (clockLeft(x, it)) { return 'clock'; }
      // and its time from the same sentence, or the first one after it in a note about this day only
      if (f.later && f.flags.indexOf('programme') < 0 && !next(x)) { return 'time'; }
      return '';
    }
    function clockLeft(x, it) { // is there a time in the sentence that was not read, or was not used?
      var a = x.sentence[0], b = x.sentence[1], left = hidden.slice(a, b).split(''), used2 = 0;
      function blank(q) { for (var i = Math.max(q.i, a); i < Math.min(q.e, b); i++) { left[i - a] = ' '; } }
      mentions.forEach(blank);
      times.forEach(function (t) {
        if (t.i >= a && t.e <= b && inText(t)) { used2++; blank(t); if (/[a-z0-9]/i.test(hidden.charAt(t.e)) || /^[:.]\w/.test(hidden.slice(t.e, t.e + 2))) { used2 += 100; } }
      });
      return used2 > 99 || used2 > 0 && it.all_day && x.items && x.items.length === 1 || CLOCKISH.test(left.join('').replace(/\u0001/g, ' '));
    }
    function next(x) { // "… torsdag 21. januar. Vi går kl. 8.45": the sentence right after it, about the same thing
      var t = times.filter(function (q) { return q.i >= x.e; })[0], gap = t && hidden.slice(x.sentence[1], t.i);
      return !!t && t.i >= x.sentence[1] && !/[.!?]\s/.test(gap.trim()) && !mentions.some(function (y) { return y.i >= x.e && y.i < t.e; }) &&
        /^\W*(?:$|vi|we|me|det|it|tid|tidspunkt|klokkeslett|time|at|from|fra|oppmøte|frammøte|fremmøte|meet|start|bussen|buss|the (?:bus|coach|doors)|doors|dørene|kl|elevene|barna|children|pupils|avreise|arrive|arrival)(?![a-zæøå])/i.test(gap);
    }
    // "Foreldremøte 14. januar, skidag 3. februar og karneval 12. februar": the part of the sentence that is about x.
    // The name comes before every date or after every date, and there is a comma, "og" or "and" between the parts.
    function clause(x) {
      var a = x.sentence[0], b = x.sentence[1], all = mentions.filter(function (y) { return y.i >= a && y.e <= b && !y.skip; }), k = all.indexOf(x), after, cut;
      if (all.length < 2 || all.some(function (y) { return y.kind !== 'week' && (y.kind !== 'dates' || y.items.length !== 1); })) { return [a, b]; }
      after = /^\W*(?:den |on |på )?$/i.test(hidden.slice(a, all[0].i));
      function part(y, z) { // where the part of y ends and that of z begins
        var gap = hidden.slice(y.e, z.i), m, re = /[,;](?: (?:og|and))? |\s(?:og|and|&)\s/gi, at2 = [];
        while ((m = re.exec(gap))) { if (!times.some(function (t) { return t.i <= y.e + m.index && t.e > y.e + m.index; })) { at2.push(y.e + m.index); } }
        return at2.length === 1 || at2.length && !after && !gap.slice(0, at2[0] - y.e).replace(/[^a-zæøå]/gi, '') ? at2[0] : -1; // more than one place to cut: not clear
      }
      if (k > 0) { cut = part(all[k - 1], x); if (cut < 0) { return [a, b]; } a = cut; }
      if (k + 1 < all.length) { cut = part(x, all[k + 1]); if (cut < 0) { return [x.sentence[0], b]; } b = cut; }
      return [a, b];
    }
    // The rows "5. Første skoledag", "to 14. Kino" below a line that is only a month: every row starts with its day, has
    // one, and the days go up
    function monthList(x, f) {
      var c = monthAt[x.line], prev = 0, all;
      if (!c || x.inline || c.line < 0 || c.line === x.line || (lines[c.line].match(/[A-Za-zÀ-ÿ]+/g) || []).length > 5 || !(x.items.length === 1 || x.items.length === 2 && x.items[1].range)) { return false; }
      all = mentions.filter(function (y) { return !y.skip && y.line > c.line && monthAt[y.line] === c && (y.kind === 'days' || y.kind === 'dates'); });
      return all.length > 1 && all.every(function (y) {
        var d0 = y.items[0].d, up = d0 > prev;
        prev = d0;
        return y.kind === 'days' && up && /^\W*$/.test(hidden.slice(starts[y.line], y.i)) && /[a-zæøå]{3}/i.test(hidden.slice(y.e, starts[y.line] + lines[y.line].length)) &&
          !/(?:^|\s)\d{1,2}\.? [A-ZÆØÅ]/.test(hidden.slice(y.e, starts[y.line] + lines[y.line].length)) && (y !== x || y.items[0].wd === null || f.fits);
      });
    }
    function above(x, name) { // alone on the first line of a paragraph, its name on the second, and no other date there
      var n = x.line, end = x.lastLine + 1;
      if (n && lines[n - 1].trim() || x.lastLine !== n || !/^\W*$/.test(without(starts[n], starts[n] + lines[n].length)) || !lines[end] || !inside(name, lines[end])) { return false; }
      while (end < lines.length && lines[end].trim()) { end++; }
      return eventful(name) && !mentions.some(function (y) { return y !== x && y.line >= n && y.line < end; });
    }
    function listed(x, name) { // "Barnehagen er stengt:" and then only dates, one on each line
      var n = x.line, bare = /^\W*$/;
      function alone(q) { return mentions.some(function (y) { return y.line === q && y.kind === 'dates' && bare.test(hidden.slice(starts[q], y.i)) && bare.test(hidden.slice(y.e, starts[q] + lines[q].length)); }); }
      while (n >= 0 && alone(n)) { n--; }
      while (n > 0 && !lines[n].trim()) { n--; }
      return n >= 0 && n < x.line && /:\s*$/.test(lines[n]) && inside(name, lines[n]) && !IF.test(lines[n]) && !NOT.test(lines[n]) && !DOUBT.test(lines[n]);
    }
    // A date that opens the text, or stands beside a place or a sender, is the date of the text itself, unless there is
    // plainly something on that day
    // The first date of a note is when the text was put out, unless words of its own say what happens then: an event or a plan
    // joined to it, a label ("Når:"), or hours from – to. A headline over it, a name or a role beside it do not say that.
    function wordless(x, dates) {
      if (x.kind !== 'dates' || dates[0] !== x || x.items.length > 1 || rows(x)) { return false; } // a time from – to, or several days, is no such date
      var d = x.items[0], a = starts[x.line], b = starts[x.lastLine] + lines[x.lastLine].length, prose, left, right, own, wide = x.sentence;
      // a sentence that runs over the end of the line
      if (wide[0] < a && x.line && lines[x.line - 1].trim().split(/\s+/).length > 5 && /^\s*[a-zæøå0-9]/.test(lines[x.line])) { a = wide[0]; }
      if (wide[1] > b && lines[x.lastLine].trim().split(/\s+/).length > 5) { b = wide[1]; }
      left = hidden.slice(Math.max(a, wide[0]), x.i);
      right = hidden.slice(x.e, Math.min(b, wide[1]));
      if (/^\W*(?:når|dato|tid|tidspunkt|when|date|time)\s*:/i.test(left)) { return false; }
      if (/^\W*(?:kl\.?\s*)?\d{1,2}(?:[.:]\d\d)?\s*(?:[ap]m)?\s*(?:[-–]|til|to)\s*\d/i.test(lines[x.lastLine + 1] || '') || times.some(function (t) { return t.to > t.from && !t.guess && t.i >= a && t.e <= b && /[-–]|til|to/i.test(text.slice(t.i, t.e)); })) { return false; }
      if (/^\W*(?:sted|stad|hvor|kor|where|place|venue|tid|klokkeslett|time)\s*:/i.test(lines[x.lastLine + 1] || '')) { return false; }
      prose = lines.slice(x.lastLine + 1).some(function (l) { return l.trim().split(/\s+/).length > 7 || /^\W*\S+(?: \S+){2,}[.!?](?:\s|$)/.test(l); });
      own = prose ? left.split(/[|·•(]|\s[-–—]\s/).pop() + ' ' + right.split(/[|·•)]|\s[-–—]\s/)[0] : left + ' ' + right;
      // it opens the text: with a year, or before a story of what was
      if (!/[a-zæøå]/i.test(hidden.slice(0, x.i)) && !IS.test(right) && !SAYS.test(right.replace(/^\s+/, '')) && !PLANNED.test(right) && (d.y && (prose || /[.!?]\s+\S+ \S+ \S/.test(hidden.slice(x.e, b))) ||
        prose && /(?:^|\s)(?:was|were|had|ble|blei|vart|var|hadde)\s/i.test(lines[x.lastLine + 1] || ''))) { return true; }
      // words right up against the date, with no comma or bar between, that are not who wrote it or what kind of text it is
      var by = clean(left.split(/[|·•(,]|\s[-–—]\s/).pop()) || clean(right.split(/[|·•),.]|\s[-–—]\s/)[0]), many = by.split(/\s+/);
      if (/[a-zæøå]{3}/i.test(by) && !BYLINE.test(by) && !(many.length > 1 && many.length < 4 && many.every(function (w) { return /^[A-ZÆØÅ]/.test(w); })) && (d.y ? many.length > 2 : true)) { return false; }
      return !(eventful(clean(own)) || IS.test(own) || SAYS.test(right.replace(/^\s+/, '')) || PLANNED.test(own));
    }
    function heading(x, it, dates) {
      var d = found[items.indexOf(it)].d, left = hidden.slice(starts[x.line], x.i), said = hidden.slice(x.sentence[0], x.sentence[1]), opens = !/[a-zæøå]/i.test(hidden.slice(0, x.i).replace(/(?:^|\s)(?:on|på|den)\s*$/i, ''));
      var event = eventful(it.title);
      if (WRITES.test(said) || WRITTEN.test(left) || /^\W*(?:from|fra|frå|by|av|hilsen)\s/i.test(left)) { return true; }
      // a date that has its line to itself, with or without a clock time, before the first sentence
      if (x.kind === 'dates' && place(x.line).top < 5 && (opens || d.y) && !/[a-zæøå]/i.test(without(starts[x.line], starts[x.lastLine] + lines[x.lastLine].length).replace(/(?:^|\s)(?:kl|on|den|på)(?![a-zæøå])/gi, ' ')) &&
        lines.slice(x.lastLine + 1).some(function (l) { return l.trim().split(/\s+/).length > 7 || /^\W*\S+(?: \S+){2,}[.!?](?:\s|$)/.test(l); })) { return true; }
      if (rows(x) || x.kind !== 'dates' || PLANNED.test(said) || !d.y && d.wd !== null && SAYS.test(hidden.slice(x.e).replace(/^\s+/, ''))) { return false; }
      if (it.all_day && place(x.line).top < 4 && /^\W*[A-ZÆØÅ][a-zæøåA-ZÆØÅ]+(?: [a-zæøåA-ZÆØÅ]+){0,3},?\s*(?:den )?$/.test(left) && !event && (d.y || /,\s*(?:den )?$/.test(left))) { return true; } // "Oslo, 3. januar", "Lillevik skole 11.01"
      if (it.all_day && place(x.line).top < 2 && dates.length > 1 && !event && !IS.test(said) && left.trim().split(/\s+/).length < 5) { return true; }
      // a date alone between a headline and running text
      if (it.all_day && d.y && place(x.line).top < 4 && !/[a-zæøå]/i.test(left + hidden.slice(x.e, starts[x.lastLine] + lines[x.lastLine].length)) && lines.slice(x.lastLine + 1).some(function (l) { return l.trim().split(/\s+/).length > 7; })) { return true; }
      // "14. januar 2027: Kommunen bygger ny vei …": a whole sentence, not a name
      if (opens && !SAYS.test(hidden.slice(x.e).replace(/^\s+/, '')) && (d.y || it.all_day) && clean(without(x.e, x.sentence[1])).split(/\s+/).length > 4 &&
        !(!d.y && eventful(it.title.split(/\s+/).slice(0, 3).join(' ')) && !DONE.test(said))) { return true; }
      // "Tuesday 12 January: a reminder to all families about parking": what the text is, or a word that only ends like an event
      if (opens && (MESSAGE.test(hidden.slice(x.e, x.sentence[1])) || GREETING.test(hidden.slice(x.e, x.sentence[1]).replace(/^[^a-zæøå]+/i, '')))) { return true; }
      event = event && (!/ing(?:en|er|s)?$/i.test(it.title.split(/[ ,(]/)[0]) || EVENT_ING.test(it.title)) && it.title.split(/\s+/).some(function (w) { return EVENTISH.test(w) && (!/ing$/i.test(w) || EVENT_ING.test(w)); });
      return opens && it.all_day && !(event && !/^\s*[.\n]/.test(hidden.slice(x.e)));
    }
    function eventful(name) { return EVENTISH.test(name) || name.split(/\s+/).slice(0, 6).some(function (w) { return w.length > 3 && EVENTISH.test(w.replace(/[^a-zæøå]/gi, '')); }); }
    function oneRow(x, row) { // no table, or one with this date and its name in one row of the same shape as the others
      if (!/\|.*\||\S {3,}\S.* {3,}\S/.test(row)) { return true; }
      function cells(l) { return l.trim().replace(/^\||\|$/g, '').split(/\s*\|\s*| {3,}/).length; }
      return mentions.filter(function (y) { return y.line === x.line; }).length === 1 && x.kind === 'dates' && /^[\s|]*$/.test(hidden.slice(starts[x.line], x.i)) && cells(row) < 5 && dates3(x, cells(row));
      function dates3(z, c) {
        var other = mentions.filter(function (y) { return y !== z && y.line !== z.line && !y.skip; });
        return other.length > 0 && other.every(function (y) { return y.kind === 'dates' && cells(lines[y.line]) === c && /^[\s|]*$/.test(hidden.slice(starts[y.line], y.i)); });
      }
    }
    function known(e, f) { return lang === 'nb' || e.sep === '.' || e.a > 12 || e.b > 12 || e.a === e.b || orderSure || !!opt.dateOrder || f.flags.indexOf('order-by-weekday') >= 0; }
    function inside(name, where) {
      var there = ' ' + where.toLowerCase().replace(/[^a-zæøåéö0-9]+/g, ' ') + ' ';
      return name.toLowerCase().replace(/[^a-zæøåéö0-9]+/g, ' ').trim().split(' ').every(function (q) { return there.indexOf(' ' + q + ' ') >= 0; });
    }
    // Do the words around the date have the shape of an announcement? "X, Thursday 14 January at 6 in the hall", "X is on …",
    // "On … we have X". A verb that is not known here may say anything ("… fell through", "… ryker"), so the answer is no.
    function announced(x, a, b) {
      var i, whole = hidden.slice(a, b).split('');
      times.forEach(function (t) { for (i = Math.max(t.i, a); i < Math.min(t.e, b); i++) { whole[i - a] = ' '; } });
      whole = whole.join('').replace(/\u0002/g, ' ');
      var before = whole.slice(0, x.i - a).replace(/^[^a-zæøå0-9]+/i, '').replace(/\s+/g, ' ').trim();
      var after = whole.slice(x.e - a).replace(/^([\s,.!]*)\n\s*(?=[A-ZÆØÅ])[\s\S]*$/, '$1').replace(/\s+/g, ' ').replace(/^[ .]+/, '').replace(/[ .!]+$/, '');
      var label = /^[,:;(–—|*-]/.test(after), rest = after.replace(/^[^a-zæøå0-9]+/i, '');
      if (WITHDRAW.test(before)) { return false; }
      before = before.replace(/^(?:hei|hallo|kjære|kjæra|dear|hello|hi)(?![a-zæøå])[^,!.]{0,40}[,!] ?/i, '').replace(LEAD, '');
      if (/^(?:(?:on|på|den|the|,|husk|remember|reminder|påminnelse|dato|date|når|when|and|og)[ :,]*)*$/i.test(before)) { // the date comes first
        return !rest || SAYS.test(rest) || !DONE.test(rest) && !VERB.test(rest.replace(COMING, ' ').split(' ').slice(0, 8).join(' '));
      }
      if (DONE.test(before) || STATE.test(before.replace(/^(?:det (?:er|blir|vert)|there (?:is|are)) /i, ''))) { return false; }
      return !rest || (label ? !VERB.test(rest.split(' ').slice(0, 2).join(' ')) : PLACE.test(rest));
    }
    function loose(x) { // "or" far from the date is about something else: "Ta med ski eller akebrett"
      var a = x.sentence[0], b = x.sentence[1], from = Math.max(a, x.i - 25), to = Math.min(b, x.e + 25);
      return hidden.slice(a, from).replace(/(?:^|\s)(?:or|eller)(?=\s)/gi, ' ') + hidden.slice(from, to) + hidden.slice(to, b).replace(/(?:^|\s)(?:or|eller)(?=\s)/gi, ' ');
    }
    function near(a, b) { // the sentence before and the one after
      var before = hidden.slice(0, a).trim().split(/[.!?]\s+|\n/), after = hidden.slice(b).trim().split(/[.!?]\s+|\n/);
      return [before[before.length - 1], after[0]];
    }
    function rows(x) { // one of several lines of the same shape
      return mentions.filter(function (y) { return y !== x && y.kind === 'dates' && y.line !== x.line && Math.abs(filled.indexOf(y.line) - filled.indexOf(x.line)) === 1 && /^\W*$/.test(hidden.slice(starts[y.line], y.i)) === /^\W*$/.test(hidden.slice(starts[x.line], x.i)); }).length > 0;
    }
    function under(x, dates) { // alone on its line, right below its name, and the only date in that paragraph or note
      var n = blockFirst(x.line) - 1, top, end = x.lastLine;
      if (mentions.length > 1) {
        for (top = x.line; top > 0 && lines[top - 1].trim(); top--) { /* to the top of the paragraph */ }
        while (end + 1 < lines.length && lines[end + 1].trim()) { end++; }
        if (top !== n || mentions.some(function (y) { return y !== x && y.line >= top && y.line <= end; })) { return false; }
      } else { while (n >= 0 && !lines[n].trim()) { n--; } }
      return n >= 0 && !!lineTitle(n) && lines[n].trim().split(/\s+/).length < 8 && !/[.,;]\s*$/.test(lines[n]) && !(n && EVENTISH.test(clean(lines[n - 1]))) && !PLAN.test(lines[n]) && !IF.test(lines[n]) && !MOVED.test(lines[n]) && !good(clean(without(starts[x.line], starts[x.lastLine] + lines[x.lastLine].length)));
    }
    var REASON = {
      day: ['Dagen er ikke skrevet helt ut.', 'The day is not written out in full.'], weekday: ['Sjekk ukedagen.', 'Check the weekday.'], flag: ['Sjekk datoen.', 'Check the date.'],
      year: ['Sjekk året.', 'Check the year.'], several: ['Flere datoer er nevnt sammen.', 'Several dates are named together.'], name: ['Navnet er tatt fra en annen linje.', 'The name comes from another line.'],
      doubt: ['Les linjen: noe kan være avlyst, flyttet eller avhengig av noe.', 'Read the line: something may be off, moved or depend on something.'],
      list: ['En liste med én ting per dag: kanskje ikke avtaler.', 'A list with one thing for each day: perhaps no events.'],
      told: ['Det er ikke sikkert dette er en ny avtale.', 'This may not be a new event.'], moved: ['Noe er flyttet eller avlyst i nærheten.', 'Something near it was moved or called off.'],
      written: ['Dette kan være datoen notatet ble skrevet.', 'This may be the date the note was written.'], layout: ['Oppsettet på lappen måtte tolkes.', 'The layout of the note had to be interpreted.'],
      clock: ['Et klokkeslett ble ikke forstått.', 'A time of day was not understood.'],
      repeats: ['Dette kan gjelde flere dager.', 'This may be about more than one day.'], time: ['Klokkeslettet står et annet sted.', 'The time is from another place in the note.']
    };
    found.slice().forEach(function (f, k) {
      (f.again || []).forEach(function (t) {
        var it = items[k], one2 = {}, q;
        for (q in it) { one2[q] = it[q]; }
        one2.why = it.why.slice();
        one2.flags = it.flags.slice();
        one2.start = stamp(f.day, t.from);
        one2.end = stamp(f.day, t.to > t.from ? t.to : t.from + 60);
        items.push(one2);
        found.push(f);
      });
    });
    items.forEach(function (it, k) {
      var what = missing(it, found[k]);
      it.gate = what;
      if (what === 'doubt') { it.flags.push('doubt'); }
      if (!what) { it.sure = found[k].fits ? 0.95 : 0.9; return; }
      it.sure = Math.min(it.sure, 0.7);
      if (!it.why.some(function (q) { return !/(lest som|read as|når det slutter|when it ends)/.test(q); })) { it.why.push(tell(REASON[what][0], REASON[what][1])); }
    });

    // "14/1 eller 15/1": only one of them is right
    items.forEach(function (it, k) {
      var x = found[k].x, near = found.some(function (g) {
        var a = g.x.i < x.i ? g.x : x, b = a === x ? g.x : x;
        return g !== found[k] && (a === b ? /\s(eller|or)\s/i.test(hidden.slice(x.i, x.e)) : b.i - a.e < 40 && /(?:^|\s)(eller|or)\s+(?:på |on )?$/i.test(hidden.slice(a.e, b.i)));
      });
      if (near) {
        it.sure = Math.round(it.sure * 65) / 100;
        it.flags.push('either');
        it.why.push(tell('Notatet nevner flere mulige datoer.', 'The note gives more than one possible date.'));
      }
    });

    // how clearly the photo showed the line, when the server says so
    if (opt.seen) {
      // a good photo gives 95 or more; under 92 words and digits at the edge are lost without a trace
      var confs = opt.seen.map(function (l) { return l.conf; }).sort(function (q, w5) { return q - w5; }), page = confs[confs.length >> 1]; // the middle line
      items.forEach(function (it, k) {
        var x = found[k].x, worst = 100;
        opt.seen.forEach(function (l) { if (l.n >= x.line && l.n <= x.lastLine) { worst = Math.min(worst, l.digits >= 0 ? l.digits : l.conf); } });
        // on a poor photo the end of a line is what gets lost: "January 1" was "January 15"
        var end = x.items && x.items[x.items.length - 1], cut = !!end && !!(end.monthFirst || end.a) && /^\W*$/.test(hidden.slice(x.e, starts[x.lastLine] + lines[x.lastLine].length));
        if (page < 92 && worst >= 80 && (page < 75 || worst < 85 || cut)) {
          it.sure = Math.min(it.sure, 0.7);
          it.flags.push('unclear');
          it.why.push(tell('Bildet er utydelig. Noe kan mangle.', 'The photo is not clear. Something may be missing.'));
        }
        if (worst < 80) {
          it.sure = Math.round(it.sure * (worst < 50 ? 0.45 : worst < 65 ? 0.6 : (found[k].fits ? 0.9 : 0.75)) * 100) / 100;
          it.flags.push('unclear');
          it.why.push(tell('Bildet er utydelig her.', 'The photo is not clear here.'));
        }
      });
    }

    // The same from a photo, where some numbers are lost or misread. The month says in which column and row each day
    // stands, so all the numbers together show where the table is; those that do not fit are misread.
    function monthPhoto() {
      var month = 0, year0 = 0, nums = [], bits = [], best = null, sunday, lead, i2, j2, k2, fit;
      lines.forEach(function (l) {
        if (month) { return; }
        (l.match(/[A-Za-zÀ-ÿ]{3,}/g) || []).forEach(function (q) { if (!month && MONTHS.hasOwnProperty(q.toLowerCase()) && l.trim().split(/\s+/).length < 5) { month = MONTHS[q.toLowerCase()]; } });
        if (month && /20\d\d/.test(l)) { year0 = +/20\d\d/.exec(l)[0]; }
      });
      if (!month) { return []; }
      if (!year0) { year0 = parts(ref).y + (month < parts(ref).m ? 1 : 0); }
      opt.seen.forEach(function (q) {
        (q.cells || []).forEach(function (c, k) {
          var end = k + 1 < q.cells.length ? q.cells[k + 1][0] : q.text.length, s = q.text.slice(c[0], end).replace(/^[\s|]+|[\s|.]+$/g, ''), long = Math.max(1, s.length), word, re3 = /\S+/g;
          if (c.length < 4) { return; }
          while ((word = re3.exec(s))) { // where each word of the cell begins and ends
            var b0 = { s: word[0], n: q.n, conf: q.conf, x: c[1] + (c[2] - c[1]) * word.index / long, e: c[1] + (c[2] - c[1]) * (word.index + word[0].length) / long, y: c[3], first: !word.index };
            b0.clock = /(?:^|\s)(?:k[li1]|klokk[ae]n?|at|fra|from|til|to)[.:]?\s*$/i.test(s.slice(0, word.index)) || /^\s*[ap]\.?m/i.test(s.slice(word.index + word[0].length)); // "kl 18" is no day
            if (!b0.clock && /^\d{1,2}$/.test(b0.s) && valid(year0, month, +b0.s)) { b0.d = +b0.s; nums.push(b0); } else { bits.push(b0); }
          }
        });
      });
      if (nums.length < 8 || nums.length > 60) { return []; }
      function solve(p1, p2, p3, v1, v2, v3) { // the plane through three points: v = a + b col + c row
        var x1 = p2.c - p1.c, y1 = p2.r - p1.r, x2 = p3.c - p1.c, y2 = p3.r - p1.r, det = x1 * y2 - x2 * y1;
        if (!det) { return null; }
        var b1 = ((v2 - v1) * y2 - (v3 - v1) * y1) / det, c1 = (x1 * (v3 - v1) - x2 * (v2 - v1)) / det;
        return [v1 - b1 * p1.c - c1 * p1.r, b1, c1];
      }
      for (sunday = 0; sunday < 2; sunday++) {
        lead = (weekday(dayOf(year0, month, 1)) + sunday) % 7;
        var at4 = nums.map(function (q) { return { c: (q.d - 1 + lead) % 7, r: Math.floor((q.d - 1 + lead) / 7) }; });
        for (i2 = 0; i2 < nums.length; i2++) { for (j2 = i2 + 1; j2 < nums.length; j2++) { for (k2 = j2 + 1; k2 < nums.length; k2++) {
          var px = solve(at4[i2], at4[j2], at4[k2], nums[i2].x, nums[j2].x, nums[k2].x), py = px && solve(at4[i2], at4[j2], at4[k2], nums[i2].y, nums[j2].y, nums[k2].y);
          if (!py || px[1] < 0.04 || px[1] > 0.25 || py[2] < 0.03 || Math.abs(px[2]) > px[1] / 3 || Math.abs(py[1]) > py[2] / 5) { continue; }
          fit = 0;
          for (i = 0; i < nums.length; i++) {
            if (Math.abs(px[0] + px[1] * at4[i].c + px[2] * at4[i].r - nums[i].x) < px[1] * 0.2 && Math.abs(py[0] + py[1] * at4[i].c + py[2] * at4[i].r - nums[i].y) < py[2] * 0.2) { fit++; }
          }
          if (!best || fit > best.fit) { best = { fit: fit, px: px, py: py, lead: lead }; }
        } } }
      }
      if (!best || best.fit < 7 || best.fit < nums.length * 0.55) { return []; }
      function place4(x, y) { // → {u, v}: the column and the row, with parts, counted from the numbers
        var a1 = best.px[1], b1 = best.px[2], c1 = best.py[1], d1 = best.py[2], det = a1 * d1 - b1 * c1, p = x - best.px[0], q = y - best.py[0];
        return { u: (p * d1 - q * b1) / det, v: (a1 * q - c1 * p) / det };
      }
      var cells4 = {}, last4 = null, from4 = lines.length, to4 = 0;
      nums.forEach(function (q) { var p = place4(q.x, q.y); if (p.v > -0.3) { from4 = Math.min(from4, q.n); to4 = Math.max(to4, q.n); } });
      bits.forEach(function (q) {
        var p = place4(q.x, q.y), col = Math.round(p.u), row4 = Math.floor(p.v + 0.2), d;
        // a word goes with the one before it, unless it stands right under the next number
        if (!q.first && last4 && last4.n === q.n && last4.y === q.y && (Math.abs(p.u - col) > 0.12 || col === last4.col)) { col = last4.col; } else if (!q.first || Math.abs(p.u - col) > 0.3) { if (Math.abs(p.u - col) > 0.3) { col = Math.floor(p.u + 0.15); } }
        last4 = { n: q.n, y: q.y, col: col };
        d = row4 * 7 + col - best.lead + 1;
        if (!q.clock && /^\W*\d*\W*$/.test(q.s) && q.s.length < 5 || q.s.length < 4 && q.first && Math.abs(p.v - row4) < 0.15 && Math.abs(p.u - col) < 0.3) { last4.col = col; return; } // the number itself, misread
        if (p.v < -0.15 || col < 0 || col > 6 || q.conf < 55 || !valid(year0, month, d) || !/[a-zæøå0-9]{2}/i.test(q.s)) { return; }
        from4 = Math.min(from4, q.n);
        to4 = Math.max(to4, q.n);
        q.u = p.u;
        q.v = p.v;
        q.w = place4(q.e, q.y).u;
        q.cell = d;
        (cells4[d] = cells4[d] || []).push(q);
      });
      // A clock time counts only when it is clearly in this cell: right beside a name there, or lined up with one above or below it.
      function clear4(d) {
        var all = cells4[d], runs = [], names, near4;
        function hours(q) { return /\d/.test(q.s) || /^\W*(?:k[li1]|[ap]\.?m)?\W*$/i.test(q.s); }
        function gap(a, b) { return Math.max(a.u - b.w, b.u - a.w); }
        all.forEach(function (q) {
          var run = runs[runs.length - 1];
          if (run && run.n === q.n && run.y === q.y && q.u - run.w < 0.15) { run.w = q.w; run.these.push(q); } else { runs.push({ n: q.n, y: q.y, u: q.u, w: q.w, v: q.v, these: [q] }); }
        });
        names = runs.filter(function (run) { return !run.these.every(hours); });
        return all.filter(function (q) {
          if (!hours(q)) { return true; }
          var run = runs.filter(function (z) { return z.these.indexOf(q) >= 0; })[0], part = run.v - Math.floor(run.v);
          near4 = bits.some(function (z) { return z.cell && z.cell !== q.cell && z.n === q.n && Math.abs(z.y - q.y) < 0.01 && gap(z, run) < 0.08; });
          if (near4 || part > 0.7 && part < 0.9) { return false; }
          return names.indexOf(run) >= 0 || names.some(function (z) { return Math.abs(z.v - run.v) > 0.05 && (Math.abs(z.u - run.u) < 0.12 || Math.abs(z.u + z.w - run.u - run.w) < 0.2); });
        });
      }
      Object.keys(cells4).forEach(function (d) { cells4[d].clear = clear4(d); });
      Object.keys(cells4).forEach(function (d) { cells4[d] = cells4[d].clear; });
      return tableItems(year0, month, Object.keys(cells4).map(function (d) {
        return { d: +d, words: cells4[d].map(function (q) { return q.s; }), lines: cells4[d].map(function (q) { return q.n; }).filter(function (n, k, all5) { return all5.indexOf(n) === k; }) };
      }), [from4, to4], true);
    }
    function tableItems(y, m, cells5, span5, photo) {
      return cells5.filter(function (q) { return q.words.length && dayOf(y, m, q.d) >= today; }).map(function (q) {
        var day = dayOf(y, m, q.d), said = q.words.join(' ').replace(/(^|\s)k[i1](?=[.:]? ?\d)/i, '$1kl').replace(/(^|\s)(\d{1,2}) ?[-–] ?(\d{1,2})(?=\s|$)/, '$1kl $2-$3'), t = photo && findTimes(said)[0];
        if (t) { said = said.slice(0, t.i) + ' ' + said.slice(t.e); }
        var name = shorten(clean(said)), from5 = t ? stamp(day, t.from) : iso(day), to5 = t ? stamp(day, t.to > t.from ? t.to : t.from + 60) : iso(day + 1);
        return !good(name) || !/[a-zæøå]{3}/i.test(name) || dayWord(name, lang, true) ? null : { title: big(name), start: from5, end: to5, all_day: !t, line: q.lines.map(function (k) { return lines[k].trim(); }).join(' '), lines: q.lines, sure: 0.5, span: span5,
          why: [tell('Lest fra en månedsrute. Sjekk at navnet står på riktig dag.', 'Read from a month drawn as a table. Check that the name is on the right day.')], flags: ['grid'], notes: '', location: '' };
      }).filter(function (q) { return q; });
    }

    // A month drawn as a table: weekdays on top, rows of numbers, and words beside a number or under it. The words are
    // tied to a day by their place on the line, so all of it is unsure.
    function monthGrid() {
      var got = [], head = -1, month = null, year0, row = null, n, l, m, cells, first, spaced = false;
      function pieces(n1) { // → [{s, i, e, k}], what stands apart on the line; k: its cell between bars
        var list2 = [], re = /[^\s|]+(?: [^\s|]+)*/g, q;
        while ((q = re.exec(lines[n1]))) { list2.push({ s: q[0], i: q.index, e: q.index + q[0].length, k: lines[n1].slice(0, q.index).split('|').length }); }
        return list2;
      }
      for (n = 0; n < lines.length; n++) {
        l = lines[n];
        m = l.match(/[A-Za-zÀ-ÿ]+/g) || [];
        if (m.length > 4 && m.length < 9 && !/\d/.test(l) && (m.filter(function (q) { return dayWord(q, lang, true); }).length > 4 || /^\W*(?:(?:uke|veke)\W+)?(?:M\W+T\W+[OW]\W+T\W+F\W+[LS]\W+S|S\W+M\W+T\W+W\W+T\W+F\W+S)\W*$/i.test(l))) {
          for (head = -1, first = n - 1; first >= 0 && n - first < 6 && head < 0; first--) {
            (lines[first].match(/[A-Za-zÀ-ÿ]{3,}/g) || []).forEach(function (q) { if (MONTHS.hasOwnProperty(q.toLowerCase())) { head = n; month = MONTHS[q.toLowerCase()]; m = /20\d\d/.exec(lines[first]); year0 = m ? +m[0] : 0; } });
          }
          if (head >= 0 && !year0) { // the month that is now, or the next one with this name
            year0 = parts(ref).y + (month < parts(ref).m ? 1 : 0);
          }
          row = null;
          first = (l.match(/[A-Za-zÀ-ÿ]+/g) || []).filter(function (q) { return !/^(uke|veke|week|wk)$/i.test(q); })[0] || '';
          first = /^s/i.test(first) && !/^s[øo]n/i.test(first.slice(0, 3)) || /^sun/i.test(first) ? 6 : 0; // which day the rows start with
          continue;
        }
        if (head < 0 || !l.trim()) { continue; }
        // a row of numbers? "11 12 Skidag 13 14 15 16 17"
        var nums = [], re2 = /(^|[\s|])(\d{1,2})(?=[\s|.]|$)/g, q3;
        while ((q3 = re2.exec(l))) { nums.push({ d: +q3[2], c: q3.index + q3[1].length, e: q3.index + q3[0].length }); }
        if (nums.length > 2 && nums[0].d + 1 !== nums[1].d && nums[1].d + 1 === nums[2].d) { nums.shift(); } // the number of the week
        var run = nums.length > 0 && nums.every(function (q, k) { return !k || q.d === nums[k - 1].d + 1; }) && nums.every(function (q) { return valid(year0, month, q.d); });
        if (run && (nums.length > 2 || !/[a-zæøå]{3}/i.test(l) || nums[0].d === 1)) {
          var d1 = dayOf(year0, month, nums[0].d), whole = nums.length === 7 || nums[0].d === 1 && nums.length < 7;
          if (row && nums[0].d !== row[row.length - 1].d + 1 || !whole && !row || (nums.length === 7 ? weekday(d1) !== first : (weekday(d1) - first + 7) % 7 + nums.length > 7)) { head = -1; row = null; got = []; continue; } // not this month
          spaced = /\||\t|\d {2,}\d/.test(l);
          row = nums.map(function (q, k) {
            var next2 = nums[k + 1] ? nums[k + 1].c : l.length, words = l.slice(q.e, next2).replace(/[|]/g, ' ').trim();
            var cell = { d: q.d, i: q.c, e: q.e, k: l.slice(0, q.c).split('|').length, words: words ? [words] : [], lines: [n] };
            got.push(cell);
            return cell;
          });
          continue;
        }
        if (!row) { continue; }
        if ((used[n] || []).some(function (x) { return x.kind === 'dates' && !x.skip; }) || /[.!?]\s*$/.test(l) && l.trim().split(' ').length > 5) { head = -1; row = null; continue; } // the text below the table
        cells = pieces(n);
        if (!spaced || cells.length === row.length && !/\|/.test(l)) { // no columns to see: one name for each day, in order, or nothing
          if (cells.length < 2 && row.length > 1) { cells = l.trim().split(/\s+/).map(function (q) { return { s: q }; }); }
          if (cells.length === row.length) { row.forEach(function (q, k) { if (!/^[-–—.x*]$/.test(cells[k].s)) { q.words.push(cells[k].s); if (q.lines.indexOf(n) < 0) { q.lines.push(n); } } }); }
          continue;
        }
        var wide = row.length > 1 ? (row[row.length - 1].i - row[0].i) / (row.length - 1) : 0;
        cells = pieces(n);
        cells.forEach(function (c) {
          var best = null, far = 1e9;
          if (!/[a-zæøå]{3}/i.test(c.s) || /^(?:uke|veke|week)\b/i.test(c.s)) { return; }
          row.forEach(function (q) {
            var off2 = /\|/.test(l) ? Math.abs(q.k - c.k) * 1e3 : Math.min(Math.abs(q.i - c.i), Math.abs((q.i + q.e) / 2 - (c.i + c.e) / 2));
            if (off2 < far) { far = off2; best = q; }
          });
          if (best && (/\|/.test(l) ? !far : wide && far < wide * 0.45)) { best.words.push(c.s); if (best.lines.indexOf(n) < 0) { best.lines.push(n); } }
        });
      }
      return tableItems(year0, month, got);
    }

    // the same thing said twice is one; a week without a name is nothing
    var out = [];
    items = items.filter(function (it, k) { return !((found[k].week || found[k].x.kind === 'days' || (found[k].x.kind === 'weekday' && found[k].x.placed)) && it.flags.indexOf('title') >= 0); });
    function stems(s) { return (s.toLowerCase().match(new RegExp('[' + LET + ']{4,}', 'g')) || []).map(function (w3) { return w3.slice(0, 6); }); }
    items.forEach(function (it) {
      var hit = out.filter(function (o) {
        if (o.start.slice(0, 10) !== it.start.slice(0, 10)) { return false; }
        if (!o.all_day && !it.all_day && o.start !== it.start) { return false; }
        if (o.last !== it.last) { return false; }
        var s1 = stems(o.title), s2 = stems(it.title);
        return o.title === it.title || s1.some(function (q) { return s2.indexOf(q) >= 0; }) || it.flags.indexOf('title') >= 0 || o.flags.indexOf('title') >= 0;
      })[0];
      if (!hit) { out.push(it); return; }
      if (hit.all_day && !it.all_day) { hit.start = it.start; hit.end = it.end; hit.all_day = false; hit.why = hit.why.concat(it.why); }
      if (hit.flags.indexOf('title') >= 0) { hit.title = it.title; }
      if (!hit.notes) { hit.notes = it.notes; }
      if (!hit.location) { hit.location = it.location; }
      hit.sure = Math.max(hit.sure, Math.min(it.sure, 0.97));
      it.lines.forEach(function (n) { if (hit.lines.indexOf(n) < 0) { hit.lines.push(n); } });
    });
    var table = (opt.seen ? monthPhoto() : monthGrid()), rowsOf = [].concat.apply([], table.map(function (q) { return q.span || q.lines; }));
    out = out.filter(function (o) { // and what is left of a table that could not be read
      var words = o.title.split(/[^A-Za-zÀ-ÿ]+/).filter(function (q) { return q.length > 1; });
      return !(opt.seen && table.length && !(o.line.match(/[A-Za-zÀ-ÿ]{3,}/g) || []).some(function (q) { return MONTHS.hasOwnProperty(q.toLowerCase()); })) && !(words.length > 1 && words.filter(function (q) { return dayWord(q, lang, true); }).length * 2 >= words.length);
    });
    if (table.length) { // a row of it must not be read as a list too
      out = out.filter(function (o) { return !(o.lines[0] >= Math.min.apply(null, rowsOf) && o.lines[o.lines.length - 1] <= Math.max.apply(null, rowsOf)); });
    }
    table.forEach(function (it) { if (!out.some(function (o) { return o.start.slice(0, 10) === it.start.slice(0, 10) && stems(o.title).some(function (q) { return stems(it.title).indexOf(q) >= 0; }); })) { delete it.span; out.push(it); } });
    out.forEach(function (o) { delete o.last; delete o.kind; if (!opt.debug) { delete o.gate; } });
    return out;
  }

  function read(text, opt) {
    opt = opt || {};
    var now = new Date();
    return reader(text, {
      today: /^\d{4}-\d\d-\d\d/.test(opt.today || '') ? opt.today : now.getFullYear() + '-' + two(now.getMonth() + 1) + '-' + two(now.getDate()),
      lang: opt.lang || '',
      dateOrder: opt.dateOrder || '',
      debug: !!opt.debug,
      seen: opt.lines && opt.lines.length ? opt.lines : null
    });
  }

  return { read: read };
})();

if (typeof module !== 'undefined' && module.exports) { module.exports = Notes; }
