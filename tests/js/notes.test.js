// Invented notes, as schools and kindergartens write them, with the dates a person would take from them.
// Run: node --test tests/js/*.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const Notes = require('../../src/chairframe/static/family/notes.js');

const TODAY = '2026-12-28'; // a Monday

// Each expected date: 'start' or 'start/end' (all-day end exclusive; left out: one day or not checked), a word of the
// title, and how sure: '+' at least 0.7, '-' at most 0.45, '' not checked.
const CASES = [
  // ---------------------------------------------------------------------------------------------------- bokmål
  ['nb: one sentence', 'Foreldremøte tirsdag 12. januar kl. 17.30–19.00 i aulaen. Husk matpakke.',
    [['2027-01-12T17:30/2027-01-12T19:00', /^Foreldremøte$/, '+', /matpakke/]]],
  ['nb: weekday does not fit', 'Foreldremøte tirsdag 14. januar kl. 17.30-19.00', [['2027-01-14T17:30', /Foreldremøte/, '-']]],
  ['nb: letter', `Oslo, 3. januar 2027

Kjære foreldre og foresatte i 3. trinn

Vi viser til møtet 3. desember. Som avtalt skal vi på skitur til Vestmarka onsdag 20. januar.
Vi reiser fra skolen kl 08.30 og er tilbake kl. 14.00.
Ta med varme klær, matpakke og drikke.

Hilsen kontaktlærerne`, [['2027-01-20T08:30/2027-01-20T14:00', /[Ss]kitur/, '+', /matpakke/]]],
  ['nb: labels', `FORELDREMØTE 2B
Dato: 14. januar
Tid: 18.00 - 19.30
Sted: Rom 204`, [['2027-01-14T18:00/2027-01-14T19:30', /FORELDREMØTE/, '+']]],
  ['nb: labels with a weekday', `Hva: Karneval
Når: Fredag 12. februar kl 10-12
Hvor: Avdeling Blåklokka`, [['2027-02-12T10:00/2027-02-12T12:00', /Karneval/, '+']]],
  ['nb: days off, several on a line', 'Planleggingsdager våren 2027: 4. januar, 12. februar og 18. mai. SFO er stengt disse dagene.',
    [['2027-01-04', /Planleggingsdag/, '+'], ['2027-02-12', /Planleggingsdag/, '+'], ['2027-05-18', /Planleggingsdag/, '+']]],
  ['nb: each its own name', 'Vi har foreldremøte 14. januar, skidag 3. februar og vinterferie uke 8.',
    [['2027-01-14', /[Ff]oreldremøte/, '+'], ['2027-02-03', /[Ss]kidag/, '+'], ['2027-02-22/2027-03-01', /[Vv]interferie/, '+']]],
  ['nb: week', 'Vinterferie i uke 8. Skolen og SFO er stengt.', [['2027-02-22/2027-03-01', /Vinterferie/, '+']]],
  ['nb: two weeks', 'Svømming uke 5-6 for 4. trinn', [['2027-02-01/2027-02-15', /Svømming/, '+']]],
  ['nb: weekday in a week', 'Torsdag i uke 12 blir det skøytedag. Husk hjelm!', [['2027-03-25', /[Ss]køytedag/, '+', /hjelm/]]],
  ['nb: week first', 'Uke 4, onsdag: besøk av tannpleier', [['2027-01-27', /tannpleier/, '+']]],
  ['nb: from – to', 'SFO er stengt fra 29. mars til 2. april.', [['2027-03-29/2027-04-03', /SFO er stengt/, '+']]],
  ['nb: short range', 'Leirskole 3.-7. mai for 7. trinn', [['2027-05-03/2027-05-08', /Leirskole/, '+']]],
  ['nb: numeric range', 'Høstferie 4.10–8.10', [['2027-10-04/2027-10-09', /Høstferie/, '']]],
  ['nb: f.o.m. t.o.m.', 'Barnehagen er stengt f.o.m. 24. mars t.o.m. 29. mars', [['2027-03-24/2027-03-30', /stengt/, '+']]],
  ['nb: around new year', 'Juleferie fra 21. desember til 3. januar. Vel møtt til skolestart mandag 4. januar kl. 08.15!',
    [['2026-12-21/2027-01-04', /Juleferie/, ''], ['2027-01-04T08:15', /skolestart/i, '+']]],
  ['nb: deadline', 'Påmelding til skirenn: frist mandag 1/2', [['2027-02-01', /skirenn/, '+']]],
  ['nb: deadline does not fit', 'Frist mandag 3/2', [['2027-02-03', /Frist/, '-']]],
  ['nb: deadline by', 'Lever svarslippen innen fredag 15. januar.', [['2027-01-15', /svarslipp/, '+']]],
  ['nb: clock faults', 'Møt opp på tirsdag 19. januar kl 0830 ved klatrehallen', [['2027-01-19T08:30', /klatrehallen/, '+']]],
  ['nb: clock in words', 'Grillkveld fredag 22. januar, vi starter halv seks.', [['2027-01-22T17:30', /Grillkveld/, '+']]],
  ['nb: clock in words, whole', 'Lysfest torsdag 21. januar klokken seks', [['2027-01-21T18:00', /Lysfest/, '+']]],
  ['nb: not dates', `Skolemat koster kr 14,50 per dag, eller 14.50 kr. Ring 22 14 01 27 eller tlf. 901 14 012.
Les side 14 og § 9-2. Klasse 7B har rom 12. Versjon 2.1. Org.nr 987 654 321. 12.5 % rabatt. Skolen ble startet i 1987.
Vi starter kl. 10.10 hver dag.`, []],
  ['nb: recurring is no date', 'Vi har gym hver tirsdag kl. 10.15. Husk gymtøy på mandager.', []],
  ['nb: month heading', `Viktige datoer i januar

5. Første skoledag etter ferien
14. Planleggingsdag
21.-22. Overnattingstur
28. Foreldremøte kl. 18.00`,
    [['2027-01-05', /skoledag/, '+'], ['2027-01-14', /Planleggingsdag/, '+'], ['2027-01-21/2027-01-23', /Overnatting/, '+'],
      ['2027-01-28T18:00', /Foreldremøte/, '+']]],
  ['nb: several month headings', `HALVÅRSPLAN
Januar
to 14. Planleggingsdag
on 20. Skidag
Februar 2027
fr 12. Karneval
22.–26. Vinterferie`,
    [['2027-01-14', /Planleggingsdag/, '+'], ['2027-01-20', /Skidag/, '+'], ['2027-02-12', /Karneval/, '+'],
      ['2027-02-22/2027-02-27', /Vinterferie/, '+']]],
  ['nb: table', `Dato | Hva | Tid
14.01 | Foreldremøte | 18.00-19.30
03.02 | Skidag | 09.00-14.00
17.03 | Vårkonsert | 17.30`,
    [['2027-01-14T18:00/2027-01-14T19:30', /Foreldremøte/, '+'], ['2027-02-03T09:00/2027-02-03T14:00', /Skidag/, '+'],
      ['2027-03-17T17:30', /Vårkonsert/, '+']]],
  ['nb: list with a range in it', `VIKTIGE DATOER
03.02 Skidag
22.02-26.02 Vinterferie
17.03 Vårkonsert
17.06 Sommeravslutning`, [['2027-02-03', /Skidag/, '+'], ['2027-02-22/2027-02-27', /Vinterferie/, '+'], ['2027-03-17', /Vårkonsert/, '+'], ['2027-06-17', /Sommeravslutning/, '+']]],
  ['nb: bullets are not ranges', `Barnehagen er stengt følgende dager:
- 4. januar
- 12. mars
- 7. mai`, [['2027-01-04/2027-01-05', /stengt/, '+'], ['2027-03-12/2027-03-13', /stengt/, '+'], ['2027-05-07', /stengt/, '+']]],
  ['nb: opening hours', 'Åpningstider i romjulen: 28.12: 08-16, 29.12: 08-16, 31.12: stengt',
    [['2026-12-28T08:00/2026-12-28T16:00', /./, ''], ['2026-12-29T08:00/2026-12-29T16:00', /./, ''], ['2026-12-31', /./, '']]],
  ['nb: the number as a word', 'Onsdag den trettende januar er det nissefest', [['2027-01-13', /[Nn]issefest/, '+']]],
  ['nb: one or the other', 'Skitur 14/1 eller 15/1, etter været.', [['2027-01-14', /Skitur/, ''], ['2027-01-15', /Skitur/, '']]],
  ['nb: dots with spaces', 'Torsdag 14 . januar kl . 18 . 00 - 20 . 00 Klassefest', [['2027-01-14T18:00/2027-01-14T20:00', /Klassefest/, '+']]],
  ['nb: moved, short', 'Foreldremøtet 14. januar flyttes til 21. januar.', [['2027-01-21', /Foreldremøte/, '']]],
  ['nb: two weekdays in a week', 'Vi går på ski tirsdag og torsdag i uke 6.', [['2027-02-09', /ski/i, '+'], ['2027-02-11', /ski/i, '+']]],
  ['nb: two concerts', 'Skolens nyttårskonsert søndag 10. januar kl. 16 og 18.', [['2027-01-10T16:00/2027-01-10T17:00', /konsert/, '+']]],
  ['nb: d/m-d/m', 'Påsketur 20/3-22/3 (Trysil)', [['2027-03-20/2027-03-23', /Påsketur/, '+']]],
  ['nb: price per week', 'Ferieklubb uke 26 og 27. Pris per uke: 1 850 kr', [['2027-06-28/2027-07-12', /Ferieklubb/, '+']]],
  ['nb: next week', 'Neste uke er det planleggingsdag på mandag og tur på torsdag.', [['2027-01-04', /planleggingsdag/i, ''], ['2027-01-07', /./, '']]],
  ['nb: a wrapped letter', `Kjære alle sammen,
nå nærmer det seg vår, og vi planlegger dugnad lørdag 17. april fra
kl. 10.00 til ca. 14.00. Vi trenger folk til raking, maling og
vaffelsteking. Regnværsdag blir lørdag 24. april.`, [['2027-04-17T10:00/2027-04-17T14:00', /^Dugnad$/, '+'], ['2027-04-24', /Regnværsdag/, '+']]],
  ['nb: one meeting for each class', 'Foreldremøte 1. klasse 14. januar, 2. klasse 15. januar og 3. klasse 18. januar.',
    [['2027-01-14', /Foreldremøte.*1/, '+'], ['2027-01-15', /Foreldremøte.*2/, '+'], ['2027-01-18', /Foreldremøte.*3/, '+']]],
  ['nb: a stray dash at the end of a line', `VIKTIGE DATOER
19.01 Foreldremøte kl. 18.00 —
03.02 Skidag`, [['2027-01-19T18:00', /Foreldremøte/, '+'], ['2027-02-03', /Skidag/, '+']]],
  ['nb: bus times', 'Kjøreplan buss 14: 07.40, 08.10, 14.05, 15.10', []],
  ['nb: a clock time before the date', 'Skolen starter 08.30 den 4. januar.', [['2027-01-04T08:30', /Skolen starter/, '+']]],
  ['nb: forwarded letter', `Fra: Skolen
Sendt: 08.01.2027 14:22
På onsdag skal vi til tannlegen.`, [['2027-01-13', /tannlege/i, '']]],
  ['nb: weekly plan', `Ukeplan for uke 3
Mandag: Gym, husk joggesko
Tirsdag: Bibliotek
Onsdag: Tur til skogen. Ta med sitteunderlag og matpakke.
Fredag: Prøve i matte`,
    [['2027-01-18', /^Gym$/, '+', /joggesko/], ['2027-01-19', /Bibliotek/, '+'], ['2027-01-20', /Tur til skogen/, '+', /sitteunderlag/],
      ['2027-01-22', /[Pp]røve/, '+']]],
  ['nb: over two lines', 'Vi ønsker velkommen til åpen dag i barnehagen torsdag 21.\njanuar kl. 15-17. Det blir kaffe og vafler.',
    [['2027-01-21T15:00/2027-01-21T17:00', /[Åå]pen dag/, '+']]],
  ['nb: OCR letters', 'Foreldremøte tirsdag l2. jan uar kI. 17.3O', [['2027-01-12T17:30', /Foreldremøte/, '']]],
  ['nb: OCR without a weekday', 'Foreldremøte l2. janvar', [['2027-01-12', /Foreldremøte/, '-']]],
  ['nb: no dots', 'Skidag onsdag 20 januar kl 9', [['2027-01-20T09:00', /Skidag/, '+']]],
  ['nb: with a year', 'Sommeravslutning 17.06.2027 kl. 17.00', [['2027-06-17T17:00', /Sommeravslutning/, '+']]],
  ['nb: day/month-year', 'Dugnad 24/4-27 kl 10-13', [['2027-04-24T10:00/2027-04-24T13:00', /Dugnad/, '+']]],
  ['nb: moved', 'Foreldremøtet er flyttet fra 14. januar til torsdag 21. januar kl. 18.', [['2027-01-21T18:00', /[Ff]oreldremøte/, '']]],
  ['nb: thanks for the last one', 'Takk for hyggelig julegrøt 10. desember! Neste fellesmøte er 19. januar kl. 19.00.',
    [['2027-01-19T19:00', /fellesmøte/, '+']]],
  ['nb: tomorrow', 'I morgen kommer fotografen kl. 9. Husk pen genser.', [['2026-12-29T09:00', /[Ff]otograf/, '']]],
  ['nb: tomorrow in a dated note', `Dato: 11.01.2027
I morgen er det skidag.`, [['2027-01-12', /skidag/i, '']]],
  ['nb: weekday alone', 'På fredag har vi pysjamasfest!', [['2027-01-01', /pysjamasfest/i, '']]],
  ['nb: title on its own line', `Karneval!

Fredag 12. februar kl. 09.30
Barna kan kle seg ut hjemmefra.`, [['2027-02-12T09:30', /Karneval/, '+']]],
  ['nb: title below', `Onsdag 13. januar
Besøk på brannstasjonen

Torsdag 21. januar
Bursdagsfeiring`, [['2027-01-13', /[Bb]rannstasjonen/, '+'], ['2027-01-21', /Bursdagsfeiring/, '+']]],
  ['nb: SFO', `Informasjon fra SFO
SFO er stengt 4. januar (planleggingsdag).
Påmelding til vinterferien: frist 29. januar.`, [['2027-01-04', /SFO er stengt/, '+'], ['2027-01-29', /vinterferie/, '+']]],
  ['nb: 17 May', '17. mai: Oppmøte i skolegården kl. 09.15. Kle dere etter været.', [['2027-05-17T09:15', /./, '+']]],
  ['nb: two times', 'Juniorkveld fredag 29. januar. Levering kl 17.00, henting kl 20.30.', [['2027-01-29T17:00/2027-01-29T20:30', /Juniorkveld/, '+']]],
  ['nb: two dates share a time', 'Utviklingssamtaler 19. og 20. januar kl. 14-18', [['2027-01-19T14:00/2027-01-19T18:00', /Utviklingssamtaler/, '+'], ['2027-01-20T14:00/2027-01-20T18:00', /Utviklingssamtaler/, '+']]],
  ['nb: week and date', 'Uke 2, torsdag 14. januar: kinotur', [['2027-01-14', /[Kk]inotur/, '+']]],
  ['nb: wrong week', 'Kinotur torsdag 14. januar (uke 5)', [['2027-01-14', /[Kk]inotur/, '-']]],
  ['nb: last Friday', 'Siste fredag i januar har vi temadag om vennskap', [['2027-01-29', /temadag/i, '+']]],
  ['nb: every Wednesday between', 'Skøyter hver onsdag fra 6. januar til 27. januar kl 12',
    [['2027-01-06T12:00', /Skøyter/, ''], ['2027-01-13T12:00', /Skøyter/, ''], ['2027-01-20T12:00', /Skøyter/, ''], ['2027-01-27T12:00', /Skøyter/, '']]],
  ['nb: day programme', `Temadag torsdag 11. februar
09.10 Samling
10.10 Verksted
11.30 Lunsj
12.10 Utelek`, [['2027-02-11*', /Temadag/, '']]],
  ['nb: cancelled', 'Svømmingen torsdag 14. januar er avlyst.', [['2027-01-14', /^Avlyst: Svømmingen$/, '-']]],
  ['nb: abbreviations', 'Tors. 14. jan. kl. 18: Klassefest i gymsalen', [['2027-01-14T18:00', /Klassefest/, '+']]],
  ['nb: thanks that is not past', 'Takk for påmeldingen til skileiren 5.–7. februar.', [['2027-02-05/2027-02-08', /./, '']]],

  // --------------------------------------------------------------------------------------------------- nynorsk
  ['nn: letter', `Kjære føresette
Vi inviterer til foreldremøte måndag 18. januar kl. 18.00 på skulen.
Hugs innesko.`, [['2027-01-18T18:00', /foreldremøte/i, '+', /innesko/]]],
  ['nn: weekdays', 'Skidag tysdag 9. februar. Reservedag laurdag 13. februar.', [['2027-02-09', /Skidag/, '+'], ['2027-02-13', /Reservedag/, '+']]],
  ['nn: closed', 'Barnehagen er stengd frå 29. mars til og med 5. april.', [['2027-03-29/2027-04-06', /stengd/, '+']]],
  ['nn: week', 'Vinterferie veke 9', [['2027-03-01/2027-03-08', /Vinterferie/, '+']]],
  ['nn: weekday in a week', 'Onsdag i veke 3 skal vi på bondegardsbesøk. Ta med støvlar.', [['2027-01-20', /[Bb]ondegardsbesøk/, '+', /støvlar/]]],
  ['nn: deadline', 'Svarfrist er fredag 22. januar', [['2027-01-22', /[Ff]rist/, '+']]],
  ['nn: tomorrow', 'I morgon er det pysjamasdag!', [['2026-12-29', /pysjamasdag/i, '']]],
  ['nn: weekly plan', `Vekeplan veke 5
Måndag: Symjing, hugs badetøy
Tysdag: Turdag
Laurdag: Fri`, [['2027-02-01', /Symjing/, '+', /badetøy/], ['2027-02-02', /Turdag/, '+'], ['2027-02-06', /Fri/, '+']]],

  // --------------------------------------------------------------------------------------------------- English
  ['en: one sentence', 'The science fair is on Friday, March 12th at 3:30pm in the gym.', [['2027-03-12T15:30', /[Ss]cience fair/, '+']]],
  ['en: weekday does not fit', 'Science fair Friday, March 14th at 3:30pm', [['2027-03-14T15:30', /Science fair/, '-']]],
  ['en: no school', 'No school Monday 1/18', [['2027-01-18', /No school/, '+']], { dateOrder: 'mdy' }],
  ['en: no school, does not fit', 'No school Monday 1/20', [['2027-01-20', /No school/, '-']], { dateOrder: 'mdy' }],
  ['en: ambiguous', 'Swimming gala 3/4', [['2027-04-03', /Swimming gala/, '']], { dateOrder: 'dmy' }],
  ['en: ambiguous without a hint', 'Swimming gala 3/4', [['*', /Swimming gala/, '-']]],
  ['en: ambiguous but the weekday knows', 'Swimming gala Thursday 3/4', [['2027-03-04', /Swimming gala/, '+']]],
  ['en: ambiguous, and the weekday fits both', 'Talent show Fri. 3/12 at 6:30pm', [['2027-03-12T18:30', /Talent show/, '']]],
  ['en: week of', 'Book fair the week of May 3', [['2027-05-03/2027-05-10', /Book fair/, '+']]],
  ['en: Fridays in January', 'Pizza Fridays in January', [['2027-01-01', /Pizza/, ''], ['2027-01-08', /Pizza/, ''], ['2027-01-15', /Pizza/, ''], ['2027-01-22', /Pizza/, ''], ['2027-01-29', /Pizza/, '']]],
  ['en: letter', `January 4, 2027

Dear parents,

Thank you for coming to our winter concert on December 17. We are going on a trip to the Natural History Museum on Tuesday, January 19. The bus leaves at 8:45 am and returns at 2:15 pm. Please bring a packed lunch and a water bottle.
Permission slips are due by Friday, January 15.

Kind regards,
The Year 4 team`, [['2027-01-19T08:45/2027-01-19T14:15', /Museum/i, '+', /packed lunch/], ['2027-01-15', /[Pp]ermission slips/, '+']]],
  ['en: flyer', `SPRING FAIR
When: Saturday 15 May, 11am - 2pm
Where: School field
Cost: £2.50`, [['2027-05-15T11:00/2027-05-15T14:00', /SPRING FAIR/, '+']]],
  ['en: range', 'Half term: 15-19 February', [['2027-02-15/2027-02-20', /Half term/, '+']]],
  ['en: month first range', 'Spring Break March 29 - April 2', [['2027-03-29/2027-04-03', /Spring Break/, '+']]],
  ['en: month first short range', 'Camp for grade 5: June 7-9', [['2027-06-07/2027-06-10', /Camp/, '+']]],
  ['en: calendar', `Important dates - January 2027
4  School reopens
11 Parent evening 6-8pm
18 No school
25-29 Assessment week`,
    [['2027-01-04', /School reopens/, ''], ['2027-01-11T18:00/2027-01-11T20:00', /Parent evening/, ''], ['2027-01-18', /No school/, ''], ['2027-01-25/2027-01-30', /Assessment/, '']]],
  ['en: not dates', `Call the office at 555-0142 or 020 7946 0123. Lunch is $3.50, or £14.01 a week. Read pages 12-14 in room 4.
Children in Year 3/4 may bring a toy. Section 9.2, version 1.10. 1/2 day tickets. Founded in 1998. School starts at 8:30 every day.`, []],
  ['en: closed over', 'The kindergarten will be closed from Thursday 25 March through Tuesday 30 March.', [['2027-03-25/2027-03-31', /closed/, '+']]],
  ['en: deadline', 'Please return the form by Feb 3.', [['2027-02-03', /form/, '+']]],
  ['en: noon', 'Early dismissal at noon on Wednesday, February 10', [['2027-02-10T12:00', /Early dismissal/, '+']]],
  ['en: tomorrow', 'Reminder: picture day is tomorrow!', [['2026-12-29', /[Pp]icture day/, '']]],
  ['en: may, the verb', 'Group 10 may bring snacks. Sports day is 10 May.', [['2027-05-10', /Sports day/, '+']]],
  ['en: weekly', `Newsletter: week of January 11
Monday: Library books due
Wednesday - Pajama day
Friday: Field trip, bring boots`, [['2027-01-11', /Library books/, '+'], ['2027-01-13', /Pajama day/, '+'], ['2027-01-15', /Field trip/, '+', /boots/]]],
  ['en: short weekdays under a week', `Week 3 (18-22 January)
Mon - PE kit
Thu - Library`, [['2027-01-18', /PE kit/, ''], ['2027-01-21', /Library/, '']]],
  ['en: two sentences, one time', 'We break up for Easter on Thursday 25th March at 1.30pm and return on Monday 12th April.',
    [['2027-03-25T13:30', /break up/, '+'], ['2027-04-12', /[Rr]eturn/, '+']]],
  ['en: two weekdays in a time', 'Swim lessons: Tuesdays and Thursdays, January 12 – January 21, 4:00-4:45 pm',
    [['2027-01-12T16:00/2027-01-12T16:45', /^Swim lessons$/, ''], ['2027-01-14T16:00', /Swim/, ''], ['2027-01-19T16:00', /Swim/, ''], ['2027-01-21T16:00', /Swim/, '']]],
  ['en: OCR', 'Parents evening Thursday l4 January at 6:OO pm', [['2027-01-14*', /Parents evening/, '']]],
  ['en: first Monday', 'PTA meeting: first Monday in March, 7:30 pm', [['2027-03-01T19:30', /PTA meeting/, '+']]],
  ['en: ISO', 'Concert 2027-03-18 19:00', [['2027-03-18T19:00', /Concert/, '+']]],
  ['en: updated', `Winter show: Thursday, January 21, 6 p.m.
Doors open 5:30 p.m.
Updated 12/20/2026`, [['2027-01-21T18:00', /Winter show/, '+']]]
];

function problems(text, want, opt) {
  const got = Notes.read(text, Object.assign({ today: TODAY, lang: '' }, opt));
  const bad = [];
  if (got.length !== want.length) { bad.push(`${got.length} dates, not ${want.length}`); }
  want.forEach(([when, title, sure, notes], i) => {
    const g = got[i];
    if (!g) { return; }
    const [start, end] = when.split('/');
    if (start.endsWith('*') ? !g.start.startsWith(start.slice(0, -1)) : g.start !== start) { bad.push(`${i}: start ${g.start}, not ${start}`); }
    if (end && g.end !== end) { bad.push(`${i}: end ${g.end}, not ${end}`); }
    if (!title.test(g.title)) { bad.push(`${i}: title "${g.title}"`); }
    if (g.title.length > 60) { bad.push(`${i}: long title`); }
    if (sure === '+' && g.sure < 0.7) { bad.push(`${i}: only ${g.sure} sure (${g.why.join(' ')})`); }
    if (sure === '-' && g.sure > 0.45) { bad.push(`${i}: ${g.sure} sure`); }
    if (sure === '-' && !g.why.length) { bad.push(`${i}: no reason`); }
    if (notes && !notes.test(g.notes)) { bad.push(`${i}: notes "${g.notes}"`); }
  });
  return bad;
}

for (const [name, text, want, opt] of CASES) {
  test(name, () => assert.deepStrictEqual(problems(text, want, opt), []));
}

test('there are at least 60 notes', () => assert.ok(CASES.length >= 60));

test('a school year read in August', () => {
  const text = `Skoleruta 2026-2027
Skolestart 17. august
Høstferie 5.-9. oktober
Juleferie f.o.m. 21. desember t.o.m. 1. januar
Leirskole uke 38, avreise mandag kl. 08.00

Tirsdag 1. september
Turdag. Husk sekk
Onsdag 2. september
Lesedag`;
  const got = Notes.read(text, { today: '2026-08-24', lang: 'nb' });
  assert.deepStrictEqual(got.map((g) => [g.start, g.title]), [['2026-08-17', 'Skolestart'], ['2026-10-05', 'Høstferie'], ['2026-12-21', 'Juleferie'],
    ['2026-09-14', 'Leirskole'], ['2026-09-14T08:00', 'Avreise: Leirskole'], ['2026-09-01', 'Turdag'], ['2026-09-02', 'Lesedag']]);
  assert.ok(got[0].sure < 0.3 && got[1].sure > 0.8);
});

test('the same note read on other days', () => {
  const at = (today, text) => Notes.read(text, { today, lang: 'nb' })[0];
  assert.strictEqual(at('2026-08-20', 'Foreldremøte 3. september').start, '2026-09-03');
  assert.strictEqual(at('2026-10-20', 'Skidag 14. januar').start, '2027-01-14');
  // it was six days ago: the weekday says this year, and nobody should be told it is sure
  const past = at('2027-01-20', 'Foreldremøte torsdag 14. januar');
  assert.strictEqual(past.start, '2027-01-14');
  assert.ok(past.sure <= 0.3 && past.why.length);
  assert.strictEqual(at('2027-02-28', 'Vinterferie uke 8').start, '2027-02-22');
  assert.strictEqual(at('2028-02-01', 'Skuddårsfest 29. februar').start, '2028-02-29');
});

test('every answer has the shape the pages expect', () => {
  for (const [, text, , opt] of CASES) {
    for (const g of Notes.read(text, Object.assign({ today: TODAY, lang: 'nb' }, opt))) {
      const re = g.all_day ? /^\d{4}-\d\d-\d\d$/ : /^\d{4}-\d\d-\d\dT\d\d:\d\d$/;
      assert.match(g.start, re);
      assert.match(g.end, re);
      assert.ok(g.end > g.start);
      assert.ok(g.title && g.sure >= 0 && g.sure < 1);
      assert.ok(Array.isArray(g.why) && g.lines.length && g.line);
    }
  }
});

test('a guess is never shown as sure', () => {
  // the page marks what is below 0.75 as unsure
  const guesses = ['Talent show Fri. 3/12 at 6:30pm', 'Swimming gala 3/4', 'Science fair Friday, March 14th', 'Books are due 2 weeks from January 5',
    'Foreldremøte l2. janvar', 'På fredag er det fest', 'Neste onsdag er det tur', 'Møte den 14.', 'Skidag 14/1 eller 15/1', 'Fest i morgen',
    'Kinotur torsdag 14. januar (uke 5)', 'Julegrøt 12. desember', 'Foreldremøte 14. januar 2028', 'Avgang 14.10'];
  for (const text of guesses) {
    const got = Notes.read(text, { today: TODAY, lang: '' });
    assert.ok(got.length, text);
    for (const g of got) {
      assert.ok(g.sure < 0.75, `${text}: ${g.start} ${g.sure}`);
      assert.ok(g.why.length, text);
    }
  }
});

test('letters read wrongly seldom give a wrong date that looks sure', () => {
  const looks = { 1: ['l', 'I', '|'], 0: ['O', 'o'], 5: ['S'], l: ['1', 'I'], i: ['l', '1'], m: ['rn'], r: ['n'], e: ['c'], u: ['v'], a: ['o'],
    '.': ['', ' ', ','], ' ': ['', '  '], 'ø': ['o'], 'å': ['a'], n: ['r'] };
  let seed = 11, notes = 0, wanted = 0, found = 0;
  const random = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  const wrong = [];
  for (const [name, text, want, opt] of CASES) {
    const days = want.map((w) => w[0].slice(0, 10));
    if (days.includes('*')) { continue; }
    for (let i = 0; i < 8; i++) {
      const poor = text.split('').map((c) => (looks[c] && random() < 0.03 ? looks[c][Math.floor(random() * looks[c].length)] : c)).join('');
      const got = Notes.read(poor, Object.assign({ today: TODAY, lang: '' }, opt));
      notes++;
      wanted += days.length;
      found += days.filter((d) => got.some((g) => g.start.startsWith(d))).length;
      got.filter((g) => g.sure >= 0.75 && !days.includes(g.start.slice(0, 10))).forEach((g) => wrong.push(`${name}: ${g.start} ${poor}`));
    }
  }
  assert.ok(wrong.length <= notes * 0.01, `${wrong.length} of ${notes}:\n${wrong.join('\n')}`);
  assert.ok(found > wanted * 0.8, `${found} of ${wanted}`);
});

test('an unclear photo is never sure', () => {
  const text = 'Foreldremøte 17. januar';
  const seen = (digits, conf = 96) => Notes.read(text, { today: TODAY, lang: 'nb', lines: [{ text, conf, digits, n: 0 }] })[0];
  assert.ok(seen(95).sure > 0.8);
  assert.ok(seen(70).sure < 0.75);
  assert.ok(seen(95, 88).sure < 0.75);
  assert.ok(seen(40).sure < 0.45 && seen(40).why.length);
});

test('odd input does not break it, and does not take long', () => {
  const odd = ['', '\n\n', '....', '32. januar', '0/0', '31.02', '99. mai', 'uke 54', '|||', 'l. l. l', '1/1/1/1', 'mandag mandag mandag',
    '14. '.repeat(3000), 'mandag 14. januar og '.repeat(400), 'a'.repeat(20000), '1 '.repeat(10000), '\u0000\ud800'];
  for (const text of odd) {
    const t = Date.now();
    Notes.read(text, { today: TODAY });
    assert.ok(Date.now() - t < 1500, `${JSON.stringify(text.slice(0, 30))} took ${Date.now() - t} ms`);
  }
  assert.deepStrictEqual(Notes.read('31.02.2027 og 30. februar', { today: TODAY }), []);
});

test('it is ES5, with nothing Chrome 58 does not know', () => {
  const src = require('node:fs').readFileSync(require.resolve('../../src/chairframe/static/family/notes.js'), 'utf8');
  const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  assert.doesNotMatch(code, /\(\?<|=>|`(?!´)|\b(?:let|const|class) [A-Za-z{[]|\.\.\.[a-z]|\.padStart|\.flat\(|\.includes\(/);
});
// The kinds a second reader's notes showed to be hard. Nothing here may be sure and wrong.
const SECOND = [
  // a weekday inside a named week
  ['week: en, one weekday', 'Week commencing 18 January: Year 4 have swimming on Wednesday.', [['2027-01-20', /swimming/i, '']]],
  ['week: en, letter', `Dear parents,
In the week beginning 1st February we will be holding our Book Fair. The hall will be open on Thursday from 3.15pm.`, [['2027-02-01/2027-02-08', /Book Fair/, ''], ['2027-02-04T15:15', /hall|Book/i, '']]],
  ['week: en, rows', `Week commencing 25 January
Monday - Football club
Wednesday - Choir
Friday - Non-uniform day`, [['2027-01-25', /Football/, ''], ['2027-01-27', /Choir/, ''], ['2027-01-29', /Non-uniform/, '']]],
  ['week: nb, one weekday', 'Uken som begynner 8. februar har vi skidag på onsdag.', [['2027-02-10', /skidag/i, '']]],
  ['week: nb, two weekdays', 'I uken fra 1. mars er det prøve i matte tirsdag og prøve i norsk fredag.', [['2027-03-02', /matte/i, ''], ['2027-03-05', /norsk/i, '']]],
  ['week: nn, weekday first', 'Tysdag i veka som startar 25. januar kjem tannpleiaren.', [['2027-01-26', /tannplei/i, '']]],
  // one dash between dates that have nothing to do with each other
  ['dash: list nb', 'Turgruppa møtes 11. januar - 25. januar - 8. februar - 22. februar', [['2027-01-11/2027-01-12', /Turgruppa/, ''], ['2027-01-25/2027-01-26', /Turgruppa/, ''], ['2027-02-08/2027-02-09', /Turgruppa/, ''], ['2027-02-22/2027-02-23', /Turgruppa/, '']]],
  ['dash: list en', 'Recorder club: 13 Jan – 20 Jan – 27 Jan', [['2027-01-13/2027-01-14', /Recorder/, ''], ['2027-01-20/2027-01-21', /Recorder/, ''], ['2027-01-27/2027-01-28', /Recorder/, '']]],
  ['dash: names between', 'Kommende: 14. januar - Bamsefest - 11. februar - Karneval - 18. mars - Påskeverksted', [['2027-01-14/2027-01-15', /Bamsefest/, ''], ['2027-02-11/2027-02-12', /Karneval/, ''], ['2027-03-18/2027-03-19', /Påskeverksted/, '']]],
  ['dash: classes', 'Skolefoto: 1. trinn 11.01 - 2. trinn 13.01 - 3. trinn 18.01', [['2027-01-11/2027-01-12', /Skolefoto/, ''], ['2027-01-13/2027-01-14', /Skolefoto/, ''], ['2027-01-18/2027-01-19', /Skolefoto/, '']]],
  ['dash: slashes', 'Leksehjelp 12/1 - 26/1 - 9/2', [['2027-01-12/2027-01-13', /Leksehjelp/, ''], ['2027-01-26/2027-01-27', /Leksehjelp/, ''], ['2027-02-09/2027-02-10', /Leksehjelp/, '']]],
  // months as tables, and days below the name of a month
  ['grid: nb', `MARS 2027
Uke Ma Ti On To Fr Lø Sø
9 1 2 3 4 5 6 7
10 8 9 10 11 12 13 14
11 15 16 17 18 19 20 21
12 22 23 24 25 26 27 28
13 29 30 31`, []],
  ['grid: en with names', `FEBRUARY
Sun Mon Tue Wed Thu Fri Sat
1 2 3 4 5 6
Picture day
7 8 9 10 11 12 13
Party 2pm
14 15 16 17 18 19 20
No school
21 22 23 24 25 26 27
28`, []],
  ['grid: a note beside it', `APRIL
M T O T F L S
5 6 7 8 9 10 11
12 13 14 15 16 17 18
19 20 21 22 23 24 25
Dugnad lørdag 24. april kl. 11`, [['2027-04-24T11:00', /Dugnad/, '+']]],
  ['days: en rows', `JANUARY
Tue 12 Vision tests
Thu 21 Parents evening
FEBRUARY
Mon 1 Library visit`, [['2027-01-12', /Vision/, ''], ['2027-01-21', /Parents/, ''], ['2027-02-01', /Library/, '']]],
  ['days: nb on one line', 'Februar: 3. skøytedag, 12. karneval og 22. vinterferie', [['2027-02-03', /skøytedag/i, ''], ['2027-02-12', /karneval/i, ''], ['2027-02-22', /vinterferie/i, '']]],
  ['days: only numbers', `Januar
Gym: 12., 19. og 26.
Husk innesko`, null],
  // told as something that has been
  ['past: nb thanks', 'Takk for sist! Vi hadde en flott kveld 5. januar. Neste foreldrekaffe er 4. februar.', [['2027-01-05', /./, ''], ['2027-02-04', /foreldrekaffe/i, '+']], { today: '2027-01-02' }],
  ['past: nb gone', 'Onsdag 13. januar besøkte vi brannstasjonen. Barna fikk prøve hjelm og slange.', null, { today: '2027-01-18' }],
  ['past: en gone', 'On 14 January we visited the fire station. Our next trip is to the farm on 11 February.', [['2027-02-11', /trip|farm/i, '+']], { today: '2027-01-20' }],
  ['past: en fair', 'The winter fair on Saturday 9 January raised £430 for new books. Well done everyone!', [], { today: '2027-01-15' }],
  ['past: nn', 'Laurdag 9. januar hadde vi dugnad. Neste dugnad er laurdag 13. mars.', [['2027-03-13', /dugnad/i, '+']], { today: '2027-01-12' }],
  ['past: something planned', 'Foreldremøtet ble satt til torsdag 21. januar kl. 18.', [['2027-01-21T18:00', /Foreldremøte/, '+']]],
  // the date of the newsletter itself
  ['own date: with issue', `THE OAK TREE
Issue 7 – Friday 22 January 2027
Our science fair is on Thursday 11 February.`, [['2027-02-11', /science fair/i, '+']]],
  ['own date: below the name', `Månedsbrev for småbarna
3. januar 2027
Hei alle sammen!
Vi har karneval fredag 12. februar.`, [['2027-02-12', /karneval/i, '+']]],
  ['own date: after a place', `Granlia barnehage, 4. januar 2027
Kjære foreldre
Det blir foreldremøte tirsdag 19. januar kl. 18.00.`, [['2027-01-19T18:00', /foreldremøte/i, '+']]],
  ['own date: weekday first', `Friday 8 January 2027
Dear families,
Please return library books by 15 January.`, [['2027-01-15', /library books/i, '+']]],
  ['own date: slashes', `Riverside Primary Newsletter 08/01/2027
Sports day is on 11/06/2027.`, [['2027-06-11', /Sports day/, '']]],
  ['own date: an invitation is not a letter head', `Juleverksted
Torsdag 14. januar 2027
Kl. 17.00 i gymsalen`, [['2027-01-14T17:00', /Juleverksted/, '+']]],
  // a week number and nothing more
  ['bare week: nb', `Uke 5
Denne uken lærer vi om dyr i skogen.
Vi leser hver dag.`, null],
  ['bare week: homework', `Uke 6
Norsk: Les side 24
Matte: Oppgave 3
Engelsk: Øv på glosene`, null],
  ['bare week: en', `Week 4
Spelling: because, friend, people`, null],
  ['bare week: with days', `Uke 7
Tirsdag: Skitur
Fredag: Morsdagskaffe kl. 14.30`, [['2027-02-16', /Skitur/, ''], ['2027-02-19T14:30', /Morsdagskaffe/, '']]],
  ['bare week: row of weeks', 'Uke 2 | Uke 3 | Uke 4 | Uke 5', []],
  // called off
  ['off: next sentence', 'Foreldremøtet torsdag 14. januar. Det er dessverre avlyst på grunn av sykdom.', [['2027-01-14', /^Avlyst: Foreldremøtet/, '-']]],
  ['off: heading', `AVLYST
Skøytedag onsdag 20. januar`, [['2027-01-20', /^Avlyst: Skøytedag/, '-']]],
  ['off: en, new date', 'The trip to the zoo on 19 January is cancelled, but we will go on 9 February.', [['2027-01-19', /^Cancelled/, '-'], ['2027-02-09', /zoo/, '']]],
  ['off: en, will not', 'Gym club on Tuesday 12 January will not take place.', [['2027-01-12', /^Cancelled: Gym club/, '-']]],
  ['off: nn', 'Skidagen onsdag 27. januar blir diverre ikkje noko av.', [['2027-01-27', /^Avlyst: Skidagen/, '-']]],
  ['off: only if it rains', 'Grillkveld fredag 21. mai kl. 17. Blir det regn, kan arrangementet bli avlyst.', [['2027-05-21T17:00', /Grillkveld/, '+']]],
  // school years
  ['year: nb planning days', 'Planleggingsdager i skoleåret: 16. august, 1. oktober, 12. november, 4. januar og 7. mai', [['2026-08-16', /./, '-'], ['2026-10-01', /./, '-'], ['2026-11-12', /./, '-'], ['2027-01-04', /Planleggingsdager/, '+'], ['2027-05-07', /Planleggingsdager/, '+']]],
  ['year: seen in May', `Skolerute
Første skoledag 18. august
Høstferie 4. - 8. oktober
Juleferie fra 20. desember
Vinterferie 21. - 25. februar
Siste skoledag 17. juni`, [['2027-08-18', /Første skoledag/, ''], ['2027-10-04/2027-10-09', /Høstferie/, ''], ['2027-12-20', /Juleferie/, ''], ['2028-02-21/2028-02-26', /Vinterferie/, ''], ['2028-06-17', /Siste skoledag/, '']], { today: '2027-05-20' }],
  ['year: en terms', `Autumn term 2026
Starts 3 September
Ends 17 December
Spring term 2027
Starts 5 January
Ends 25 March`, [['2026-09-03', /./, '-'], ['2026-12-17', /./, '-'], ['2027-01-05', /./, ''], ['2027-03-25', /./, '']]],
  ['year: headed by years', `2026
Foreldremøte 24. september
2027
Foreldremøte 28. januar
Sommerfest 10. juni`, [['2026-09-24', /./, '-'], ['2027-01-28', /Foreldremøte/, '+'], ['2027-06-10', /Sommerfest/, '+']]],
  ['year: nn over new year', 'Foreldrekaffi hausten 2026 og våren 2027: 9. september, 11. november, 13. januar, 10. mars', [['2026-09-09', /./, '-'], ['2026-11-11', /./, '-'], ['2027-01-13', /Foreldrekaffi/, '+'], ['2027-03-10', /Foreldrekaffi/, '+']]],
  // short messages
  ['short: nb', 'Hei! Matteprøve på torsdag', [['2026-12-31', /Matteprøve/, '']]],
  ['short: nb moved', 'Svømming er flyttet til fredag denne uka', [['2027-01-01', /^Svømming$/, '']]],
  ['short: en', 'Dress rehearsal is on Wednesday at 2pm', [['2026-12-30T14:00', /Dress rehearsal/, '']]],
  ['short: en tomorrow', 'Bake sale tomorrow, please bring change', [['2026-12-29', /Bake sale/, '']]],
  ['short: nn', 'Leirtur på laurdag kl. 10. Hugs drikke.', [['2027-01-02T10:00', /Leirtur/, '']]],
  ['short: en abbreviations', 'Football Tue 6pm', [['2026-12-29T18:00', /Football/, '']]],
  // the date only in the heading
  ['programme: nb', `Åpen dag lørdag 16. januar
10.00 Velkommen
10.15 Omvisning
11.30 Kaffe og kaker
12.30 Slutt`, [['2027-01-16T10:00/2027-01-16T12:30', /Åpen dag/, '+']]],
  ['programme: en', `Science Night – Thursday 28 January
5:30 pm Doors open
6:00 pm Rocket show
7:15 pm Prizes`, [['2027-01-28T17:30/2027-01-28T19:15', /Science Night/, '+']]],
  ['programme: nn', `Program for skuledagen måndag 17. mai
Kl. 09.00 Flaggheising
Kl. 10.00 Tog
Kl. 12.00 Leikar`, [['2027-05-17T09:00/2027-05-17T12:00', /skuledagen/, '+']]],
  ['programme: date below the name', `Leseaksjon
Onsdag 3. februar

09.00 Oppstart i aulaen
10.30 Lesestafett
13.00 Avslutning`, [['2027-02-03T09:00/2027-02-03T13:00', /Leseaksjon/, '+']]],
  ['programme: week trip', `Leirskole 15.-17. mars
Mandag: Avreise kl. 08.30
Tirsdag: Klatring
Onsdag: Hjemkomst kl. 14.00`, [['2027-03-15/2027-03-18', /Leirskole/, '+'], ['2027-03-15T08:30', /Avreise/, ''], ['2027-03-16', /Klatring/, ''], ['2027-03-17T14:00', /Hjemkomst/, '']]],
  // a name or a time that belongs to something else
  ['near: time of the shop', `Foreldremøte tirsdag 19. januar
SFO stenger kl. 16.30 hver dag`, null],
  ['near: names between dates', `Fredag 15. januar

Karneval

Fredag 12. februar

Vårfest`, null],
  ['near: one date between two', `Kakesalg
Torsdag 21. januar
Filmkveld`, null],
  ['near: two names by a date', 'Bake sale 22 January Film night 5 February Disco', null],
  ['week: a span as heading', 'Uken 25.-29. januar: Mandag er det uteskole. Torsdag kommer brannvesenet kl. 10.', [['2027-01-25/2027-01-26', /uteskole/i, ''], ['2027-01-28T10:00', /brannvesenet/i, '']]],
  ['week: en, a trip', 'Year 5 residential: week commencing 7 June. We leave on Monday at 9am and are back on Friday at 3pm.', [['2027-06-07/2027-06-14', /residential/, '+'], ['2027-06-07T09:00', /./, ''], ['2027-06-11T15:00', /./, '']]],
  ['week: every Tuesday after the span', 'Svømmekurs 12. januar – 26. januar, hver tirsdag kl. 16', [['2027-01-12T16:00', /Svømmekurs/, ''], ['2027-01-19T16:00', /Svømmekurs/, ''], ['2027-01-26T16:00', /Svømmekurs/, '']]],
  ['days: list with dots', `FEBRUAR
01. Månedssamling
05. Bamsedag
15.-19. Vinterferie`, [['2027-02-01', /Månedssamling/, '+'], ['2027-02-05', /Bamsedag/, '+'], ['2027-02-15/2027-02-20', /Vinterferie/, '+']]],
  ['days: every day has a row', `Januar 2027
2 lø
3 sø
4 ma Første skoledag
5 ti
6 on Gym
7 to`, [['2027-01-04', /Første skoledag/, '+'], ['2027-01-06', /Gym/, '+']]],
  ['past: results', 'Resultatene fra prøven 12. januar kommer hjem i sekken.', null],
  ['past: a cup', 'We are proud of the team that won the cup on 6 January.', null],
  ['past: thanks for coming', 'Vi takker for oppmøtet på foreldremøtet tirsdag 12. januar. Neste møte er 13. april.', [['2027-01-12', /./, '-'], ['2027-04-13', /møte/i, '+']]],
  ['past: as we wrote', 'As we wrote on 4 January, the gym is closed until 1 February.', null],
  ['own date: term and week', `Hilltop School Bulletin
Term 3, Week 2 | 22 January 2027
Upcoming: Athletics Day Friday 12 February`, null, null, ['2027-02-12']],
  ['own date: end of the week', `Ukeslutt 15. januar 2027
God helg! På tirsdag 19. januar kommer fotografen.`, [['2027-01-19', /fotografen/, '+']]],
  ['off: must cancel', 'Vi må dessverre avlyse foreldrekaffen 21. januar. Vi prøver igjen 4. februar.', [['2027-01-21', /^Avlyst: Foreldrekaffen/, '-'], ['2027-02-04', /^Foreldrekaffen/, '']]],
  ['off: one of two rows', `Kinotur 14. januar - AVLYST!
Kinotur 21. januar - går som planlagt`, [['2027-01-14', /^Avlyst: Kinotur/, '-'], ['2027-01-21', /^Kinotur/, '+']]],
  ['off: not at all', 'Turen 14. januar er ikke avlyst! Vi møtes kl. 9.', [['2027-01-14T09:00', /./, '+']]],
  ['off: put off without a new date', 'Grunnet sykdom må vi utsette foreldremøtet 14. januar. Ny dato kommer.', [['2027-01-14', /^Avlyst: Foreldremøtet/, '-']]],
  ['off: moved is not off', 'Karnevalet fredag 12. februar er utsatt til fredag 5. mars.', [['2027-03-05', /^Karnevalet/, '+']]],
  ['year: en rows with weekdays', 'INSET days: Fri 23 Oct, Mon 4 Jan, Fri 12 Feb, Mon 7 June', [['2026-10-23', /INSET/, '-'], ['2027-01-04', /INSET/, '+'], ['2027-02-12', /INSET/, '+'], ['2027-06-07', /INSET/, '+']]],
  ['short: a time that is not a date', 'Tannlege ons 10.15', [['2026-12-30T10:15', /Tannlege/, '']]],
  ['short: instead of', 'Pick up at 1pm today instead of 3pm', [['2026-12-28T13:00', /Pick up/, '']]],
  ['a table with lines', `|Dato|Hva|
|13.01|Tannlege|
|27.01|Brannøvelse|`, [['2027-01-13', /Tannlege/, '+'], ['2027-01-27', /Brannøvelse/, '+']]],
  ['near: a time of the prizes', 'Skirenn 5. februar kl. 9. Påmelding innen 29. januar. Premieutdeling i gymsalen kl. 14.', [['2027-02-05T09:00', /Skirenn/, '+'], ['2027-01-29', /Påmelding/, '']]],
  ['near: two blocks', `Foreldremøte
Tirsdag 19. januar kl. 18.00

Dugnad
Lørdag 17. april kl. 11.00`, [['2027-01-19T18:00', /Foreldremøte/, '+'], ['2027-04-17T11:00', /Dugnad/, '+']]]
];

SECOND.forEach(([name, text, want, opt, right]) => { // right: days that may look sure
  test(name, () => {
    if (want) {
      assert.deepEqual(problems(text, want, opt), []);
    } else { // whatever is offered must look like a guess
      const got = Notes.read(text, Object.assign({ today: TODAY, lang: '' }, opt));
      got.forEach((g) => assert.ok(g.sure < 0.75 || (right || []).includes(g.start.slice(0, 10)), `${g.start} ${g.title} ${g.sure}`));
    }
  });
});
