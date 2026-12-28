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
  ['nb: two concerts', 'Skolens nyttårskonsert søndag 10. januar kl. 16 og 18.', [['2027-01-10T16:00/2027-01-10T17:00', /konsert/, '+'], ['2027-01-10T18:00/2027-01-10T19:00', /konsert/, '+']]],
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
  // it was six days ago, and the weekday says this year: nothing to offer
  assert.strictEqual(at('2027-01-20', 'Foreldremøte torsdag 14. januar'), undefined);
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
    'Kinotur torsdag 14. januar (uke 5)', 'Foreldremøte 14. januar 2028', 'Avgang 14.10'];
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
  assert.ok(seen(95, 70).sure < 0.75);
  assert.ok(seen(40).sure < 0.45 && seen(40).why.length);
});

test('odd input does not break it, and does not take long', () => {
  const odd = ['', '\n\n', '....', '32. januar', '0/0', '31.02', '99. mai', 'uke 54', '|||', 'l. l. l', '1/1/1/1', 'mandag mandag mandag',
    '14. '.repeat(3000), 'mandag 14. januar og '.repeat(400), 'a'.repeat(20000), '1 '.repeat(10000), '\u0000\ud800'];
  for (const text of odd) {
    const t = process.cpuUsage(); // not the clock: a busy machine is not a slow reader
    Notes.read(text, { today: TODAY });
    const ms = process.cpuUsage(t).user / 1000;
    assert.ok(ms < 1500, `${JSON.stringify(text.slice(0, 30))} took ${ms} ms`);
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

// Notes to hold the rules for `sure` to. Most were written before the rules they test, and measured before they were looked at;
// since then the rules have seen them all, so new notes are needed for an honest number.
// c: plainly written, so it should be sure; u: right, but may be unsure; off: called off, never sure.
const HELD = [
[`Kjære foreldre på 2. trinn
Velkommen til foreldremøte onsdag 20. januar kl. 18.00 på biblioteket. Vi avslutter senest kl. 19.30.
Hilsen kontaktlærerne`,[['2027-01-20',/foreldremøte/i,'c']]],
[`Skidag
Torsdag 4. februar drar vi til Tverrfjellet. Buss kl. 08.40. Husk ski, staver og varm drikke.
Skredder ikke avgjort? Ring skolen.`,[['2027-02-04',/ski|tverrfjellet/i,'u']]],
[`Hei!
Vi fyller 5 år og vil feire lørdag 30. januar kl. 12-14 i klubbhuset. Gi beskjed innen 25. januar.
Hilsen tvillingene`,[['2027-01-30',/./,'u'],['2027-01-25',/beskjed|frist/i,'u']]],
[`Informasjon om vaksinering
Helsesykepleier vaksinerer 7. trinn tirsdag 26. januar.
Samtykkeskjema leveres innen fredag 22. januar.`,[['2027-01-26',/vaksin/i,'c'],['2027-01-22',/samtykke/i,'c']]],
[`Ferieplan for SFO
SFO er stengt fredag 26. mars.
SFO er stengt mandag 29. mars.
Sommerstengt uke 28, 29 og 30.`,[['2027-03-26',/stengt/i,'c'],['2027-03-29',/stengt/i,'c'],['2027-07-12',/stengt/i,'u']]],
[`Teaterkveld på skolen, fredag 19. februar kl. 18.30. Billetter kr 50 i døra.`,[['2027-02-19',/teater/i,'c']]],
[`Dugnaden torsdag 21. januar må dessverre settes på vent. Vi kommer tilbake med mer.`,[['2027-01-21',/dugnad/i,'off']]],
[`Vi får ikke til turen onsdag 27. januar likevel, det er for få voksne.`,[['2027-01-27',/tur/i,'off']]],
[`Grunnet vind blir det ingen aketur fredag 15. januar slik vi hadde planlagt.`,[['2027-01-15',/ak/i,'off']]],
[`Svømmingen 19. januar faller bort. Neste svømming er 26. januar.`,[['2027-01-19',/svøm/i,'off'],['2027-01-26',/svøm/i,'u']]],
[`Foreldremøtet som skulle vært 14. januar, blir i stedet torsdag 28. januar kl. 18.`,[['2027-01-28',/foreldremøte/i,'u']]],
[`Sorry folks, the quiz on Friday 22 January is off. We hope to run it in March.`,[['2027-01-22',/quiz/i,'off']]],
[`Due to illness we are unable to hold the parent workshop on Tuesday 19 January.`,[['2027-01-19',/workshop/i,'off']]],
[`The Year 6 trip on 3 February has been put back to 10 February. Everything else stays the same.`,[['2027-02-10',/trip/i,'u']]],
[`Sports day has been brought forward from 18 June to 11 June.`,[['2027-06-11',/sports/i,'u']]],
[`Rosenlund skole – nyhetsbrev 8. januar 2027
Velkommen tilbake etter ferien. Første skidag er onsdag 3. februar.`,[['2027-02-03',/skidag/i,'c']]],
[`WEEKLY NEWS Friday 8th January
Dear all, happy new year!
Our cake sale is on Friday 29th January in the hall.`,[['2027-01-29',/cake/i,'c']]],
[`Nytt fra Maurtua 4. januar
Denne måneden snakker vi om vinter. Barnehagen er stengt mandag 1. februar.`,[['2027-02-01',/stengt/i,'c']]],
[`Parents' update, January 7
Conferences are on Thursday, January 28 from 4 to 7 pm.`,[['2027-01-28',/conference/i,'c']]],
[`Week commencing 18 January
Monday: swimming kit
Tuesday: library
Thursday: trip to the farm, wear boots`,[['2027-01-18',/swim/i,'u'],['2027-01-19',/library/i,'u'],['2027-01-21',/farm/i,'u']]],
[`Neste uke, uke 2, har vi prøve på tirsdag og tur på fredag.`,[['2027-01-12',/prøve/i,'u'],['2027-01-15',/tur/i,'u']]],
[`Ukeplan uke 3 (18.–22. januar)
Mandag Uteskole
Onsdag Gym, husk sko
Fredag Bibliotek`,[['2027-01-18',/ute/i,'u'],['2027-01-20',/gym/i,'u'],['2027-01-22',/bibl/i,'u']]],
[`Uke   Dato        Tema
2     11.–15.1    Vinter
3     18.–22.1    Dyr i skogen
4     25.–29.1    Vann`,[['2027-01-11',/vinter/i,'u'],['2027-01-18',/dyr/i,'u'],['2027-01-25',/vann/i,'u']]],
[`UKE 5 (FEBRUAR)
Ma 1: Skøyter
Ti 2: Lesekvart
On 3: Skidag
To 4: Matteprøve
Fr 5: Kosetime`,[['2027-02-01',/skøyter/i,'u'],['2027-02-03',/skidag/i,'u'],['2027-02-04',/matte/i,'u']]],
[`Vi vil takke alle som bidro på julebasaren 5. desember. Det kom inn 12 400 kroner!
Årsmøte i korpset holdes onsdag 10. februar kl. 19.00.`,[['2027-02-10',/årsmøte/i,'c']]],
[`Class 3 had a wonderful visit to the castle on Thursday 7 January.
Parents' evening will be held on Wednesday 27 January at 6 pm.`,[['2027-01-27',/parents/i,'c']]],
[`Elevrådet møttes 5. januar og valgte ny leder. Neste møte i elevrådet er tirsdag 2. februar.`,[['2027-02-02',/møte/i,'c']]],
[`Skolefrokost siste fredag i hver måned. Neste gang er 29. januar.`,[['2027-01-29',/frokost|neste/i,'u']]],
[`Lesevenner første tirsdag i måneden kl. 14. Foreldrekaffe 11. februar.`,[['2027-02-11',/kaffe/i,'u']]],
[`Fotballtrening hver mandag kl. 17. Cup lørdag 13. februar kl. 10.`,[['2027-02-13',/cup/i,'c']]],
[`Every Wednesday: recorder club.
School photographs: Tuesday 9 February.`,[['2027-02-09',/photo/i,'c']]],
[`APRIL 2027
ma ti on to fr
      1 2
5 6 7 8 9
12 13 14 15 16
19 20 21 22 23
26 27 28 29 30`,[]],
[`Mars
2 Vaffeldag
10 Brannbil på besøk
18 Dugnad kl. 17
25 Påskefrokost`,[['2027-03-02',/vaffel/i,'u'],['2027-03-10',/brann/i,'u'],['2027-03-18',/dugnad/i,'u'],['2027-03-25',/påske/i,'u']]],
[`Program for barnas dag, søndag 7. februar
11.00 Åpning ved ordføreren
11.30 Trylleshow
13.00 Pølser
14.00 Slutt`,[['2027-02-07',/barnas dag/i,'c']]],
[`Winter Concert – Thursday 11 February
6.00 Doors open
6.30 Choir
7.15 Band`,[['2027-02-11',/concert/i,'c']]],
[`Coffee morning, Friday 5 February, 10-noon in the library.`,[['2027-02-05',/coffee/i,'c']]],
[`Open house Saturday 6 March, 9:30 am-noon.`,[['2027-03-06',/open house/i,'c']]],
[`I skoleåret 2025-2026 hadde vi 3 innbrudd. Alarmtest gjennomføres torsdag 18. februar.`,[['2027-02-18',/alarm/i,'u']]],
[`Etter ønske fra foreldre i 2025/2026 blir det nattevandring fredag 26. februar.`,[['2027-02-26',/natte/i,'u']]],
[`Skoleåret 2026/2027
Planleggingsdag: 29. januar
Vinterferie: 22.–26. februar
Påskeferie: 22.–29. mars
Fri: 7. mai`,[['2027-01-29',/plan/i,'c'],['2027-02-22',/vinter/i,'c'],['2027-03-22',/påske/i,'c'],['2027-05-07',/fri/i,'c']]],
[`Foreldremøte tirsdag 26. januar
SFO stenger 16.30 den dagen
Dugnad lørdag 17. april`,[['2027-01-26',/foreldremøte/i,'c'],['2027-04-17',/dugnad/i,'c']]],
[`Viktige datoer våren 2027:
Tirsdag 9. februar: Karneval
Fredag 12. mars: Skidag
Torsdag 29. april: Vårkonsert kl. 18.00`,[['2027-02-09',/karneval/i,'c'],['2027-03-12',/skidag/i,'c'],['2027-04-29',/konsert/i,'c']]],
[`Dates for the diary
Tuesday 2 February – Safer Internet talk, 9 am
Friday 12 February – Break up for half term
Monday 22 February – Back to school`,[['2027-02-02',/internet/i,'c'],['2027-02-12',/half term|break/i,'c'],['2027-02-22',/back/i,'c']]],
[`Mandag 18/1: Tannpuss-kurs
Onsdag 27/1: Tur til museet
Fredag 5/2: Pysjamasfest`,[['2027-01-18',/tann/i,'c'],['2027-01-27',/muse/i,'c'],['2027-02-05',/pysj/i,'c']]],
[`12.02 Karneval
19.02 Skidag
08.03 Kvinnedagen
25.03 Påskelunsj`,[['2027-02-12',/karneval/i,'c'],['2027-02-19',/skidag/i,'c'],['2027-03-08',/kvinne/i,'c'],['2027-03-25',/påske/i,'c']]],
[`Tannlegetime
Torsdag 21.01.2027 kl. 11:15
Tannklinikken i sentrum`,[['2027-01-21',/tannlege/i,'c']]],
[`Du har time til synstest 3.2.2027 kl 09.20. Ring oss om det ikke passer.`,[['2027-02-03',/syn|time/i,'c']]],
[`Picture day is Wednesday, February 3rd. Order forms are due Friday, January 29th.`,[['2027-02-03',/picture/i,'c'],['2027-01-29',/order/i,'c']]],
[`No school Monday, January 18 (Martin Luther King Day) or Monday, February 15.`,[['2027-01-18',/no school/i,'u'],['2027-02-15',/no school/i,'u']]],
[`Science fair 2/11 at 6:00 PM. Projects due 2/9.`,[['2027-02-11',/science/i,'u'],['2027-02-09',/project/i,'u']]],
[`Kjære føresette
Vi inviterer til open dag laurdag 6. februar kl. 11–14. Det blir vaflar og kaffi.`,[['2027-02-06',/open dag/i,'c']]],
[`Barnehagen held ope som vanleg i vinterferien. Planleggingsdag er fredag 5. mars.`,[['2027-03-05',/plan/i,'c']]],
[`Klassetur til Bergen 2.–4. juni. Betal andre del innan 15. april.`,[['2027-06-02',/klassetur/i,'c'],['2027-04-15',/betal|frist/i,'u']]],
[`Karneval eller fagdag? Vi vurderer fredag 12. februar, men dato er ikke bestemt.`,[['2027-02-12',/karneval|fagdag/i,'u']]],
[`Enten 9. mars eller 11. mars blir det brannøvelse.`,[['2027-03-09',/brann/i,'u'],['2027-03-11',/brann/i,'u']]],
[`Hvis nok melder seg på, drar vi til badeland søndag 14. februar.`,[['2027-02-14',/bade/i,'u']]],
[`We may hold a second open evening on Thursday 25 February if there is enough interest.`,[['2027-02-25',/open evening/i,'u']]],
[`Fra og med mandag 1. februar starter skoledagen kl. 08.15.`,[['2027-02-01',/skoledag|start/i,'u']]],
[`Lekser til torsdag 14. januar: les side 20-24 og gjør oppgave 5.`,[['2027-01-14',/lekser|les/i,'u']]],
[`Gruppe 1: 13. januar  Gruppe 2: 20. januar  Gruppe 3: 27. januar
Svømming for 4. trinn`,[['2027-01-13',/gruppe 1|svøm/i,'u'],['2027-01-20',/gruppe 2|svøm/i,'u'],['2027-01-27',/gruppe 3|svøm/i,'u']]],
[`Dato | Aktivitet | Ansvar
14. januar | Skøyter | 5A
11. februar | Karneval | 5B
18. mars | Quiz | 5C`,[['2027-01-14',/skøyter/i,'u'],['2027-02-11',/karneval/i,'u'],['2027-03-18',/quiz/i,'u']]],
[`Forrige foreldremøte ble holdt i november. Neste blir onsdag 17. februar kl. 18.`,[['2027-02-17',/./,'u']]],
[`Reminder: the book club money (£6) needs to be in by Thursday 21 January.`,[['2027-01-21',/book club/i,'c']]],
[`Year 1 class assembly: Friday 5 February, 9.15am. All welcome.`,[['2027-02-05',/assembly/i,'c']]],
[`Husk! Refleksdagen er torsdag 14. januar.
Hilsen FAU`,[['2027-01-14',/refleks/i,'c']]],
[`Skoleskirenn fredag 5. februar

Påmelding til gymlæreren

Premier til alle`,[['2027-02-05',/skirenn/i,'c']]],
[`Vinterleir
12.-14. februar
Oppmøte fredag kl. 16.00
Hentes søndag kl. 13.00`,[['2027-02-12',/leir/i,'u']]],
[`Neste ukes meny: mandag fisk, tirsdag suppe. Pizzadag fredag 22. januar.`,[['2027-01-22',/pizza/i,'c']]],
[`Møtet 12. januar er flyttet, ny dato er tirsdag 19. januar kl. 17.`,[['2027-01-19',/møte/i,'u']]],
[`Klassens time siste torsdag i januar, altså 28. januar.`,[['2027-01-28',/klassens/i,'u']]],
[`School reopens on Monday 11 January. The spring fair is on Saturday 24 April.`,[['2027-01-11',/school|reopen/i,'c'],['2027-04-24',/fair/i,'c']]],

[`Vi har dessverre ikke nok voksne til bading tirsdag 19. januar, så da blir det vanlig skoledag.`,[['2027-01-19',/./,'off']]],
[`Skitur 22. januar: IKKE NOK SNØ! Vi tar den en annen gang.`,[['2027-01-22',/./,'off']]],
[`Kakelotteriet onsdag 20. januar må vi la gå i år.`,[['2027-01-20',/./,'off']]],
[`Coach is ill, so there won't be any practice on Saturday 16 January.`,[['2027-01-16',/./,'off']]],
[`The visit from the author on 25 January will have to wait until later in the spring.`,[['2027-01-25',/./,'off']]],
[`We've had to call off Friday's disco (15 January).`,[['2027-01-15',/./,'off']]],
[`Foreldremøte 13. januar utsettes en uke, til onsdag 20. januar.`,[['2027-01-20',/foreldremøte/i,'u']]],
[`Vi flytter fagdagen. Den blir ikke 21. januar, men 4. februar.`,[['2027-02-04',/./,'u']]],
[`Change of date! Science week will now start on 8 March, not 1 March.`,[['2027-03-08',/science/i,'u']]],
[`Leirskolen skulle vært i uke 5, men vi måtte bytte til uke 11.`,[['2027-03-15',/./,'u']]],
[`Hyggelig å se så mange på bingokvelden torsdag 7. januar!
Neste bingo er torsdag 4. mars kl. 18.`,[['2027-03-04',/bingo/i,'c']]],
[`Vinnerne fra tegnekonkurransen 6. januar henger i gangen.`,[]],
[`Since the inspection on 5 January we have a new fence.`,[]],
[`Skolens fotograf var her 6. januar. Bildene kan bestilles innen 31. januar.`,[['2027-01-31',/bild|bestill/i,'u']]],
[`SOLSIKKEN BARNEHAGE
Januarbrev, 4. januar
Vi har nå 48 barn. Soldagen feires fredag 29. januar.`,[['2027-01-29',/soldag/i,'c']]],
[`Oakfield School
Head's Blog 8 January 2027
The new library opens on Monday 1 February.`,[['2027-02-01',/library/i,'c']]],
[`Fredagsinfo 8.1
Neste uke har vi leseuke. Foreldrene er velkomne til lesekafé torsdag 14. januar kl. 14.`,[['2027-01-14',/lesekaf/i,'c']]],
[`Week commencing 18th January
Year 3 – museum on Wednesday
Year 4 – swimming on Thursday
Week commencing 25th January
Year 3 – swimming on Thursday`,[['2027-01-20',/museum/i,'u'],['2027-01-21',/swim/i,'u'],['2027-01-28',/swim/i,'u']]],
[`Uke | Mandag | Onsdag | Fredag
3 | Gym | Tur | Kos
4 | Gym | Bading | Kos`,[]],
[`JANUAR
Uke 2: Mandag 11 Gym, Onsdag 13 Tur
Uke 3: Tirsdag 19 Bibliotek`,[['2027-01-13',/tur/i,'u'],['2027-01-19',/bibl/i,'u']]],
[`Febr.
1 Samling 2 Samling 3 Tur 4 Samling 5 Bakedag`,[]],
[`Turdag er hver torsdag. Foreldresamtaler tirsdag 2. februar og onsdag 3. februar.`,[['2027-02-02',/samtale/i,'u'],['2027-02-03',/samtale/i,'u']]],
[`Leksehjelp mandager og onsdager. Kurs i førstehjelp lørdag 6. februar kl. 10-15 for foreldre.`,[['2027-02-06',/førstehjelp|kurs/i,'c']]],
[`Klubben er åpen annenhver fredag fra 15. januar.`,[['2027-01-15',/klubb/i,'u']]],
[`Vinterkonsert – mandag 25. januar
kl 17.00 Oppmøte korps
kl 18.00 Konsert
kl 19.00 Kaffe`,[['2027-01-25',/konsert/i,'c']]],
[`Family Fun Day * Sunday 25 April * 10am to 3pm * Free entry`,[['2027-04-25',/family fun/i,'c']]],
[`Foreldrekveld, tirsdag 9. februar, kl. 18-20, kantina`,[['2027-02-09',/foreldrekveld/i,'c']]],
[`Klasse 2B skal på besøk til bondegården mandag 8. februar. Vi reiser kl. 9 og er tilbake til skoleslutt.`,[['2027-02-08',/bondegård|besøk/i,'u']]],
[`Husk at skolen er stengt torsdag 6. mai og fredag 7. mai.`,[['2027-05-06',/stengt/i,'u'],['2027-05-07',/stengt/i,'u']]],
[`School is closed on Monday 3 May for the bank holiday.`,[['2027-05-03',/closed/i,'c']]],
[`Your dental check-up is on Wednesday 13 January 2027 at 14:10.`,[['2027-01-13',/dental/i,'c']]],
[`Innskriving til første klasse foregår onsdag 3. februar kl. 9–14 på kontoret.`,[['2027-02-03',/innskriving/i,'c']]],
[`Påminning: Ullteppe og regntøy må takast med heim fredag 12. februar.`,[['2027-02-12',/./,'u']]],
[`Songkveld i grendehuset laurdag 27. februar klokka 19.00. Alle er velkomne.`,[['2027-02-27',/songkveld/i,'c']]],
[`Svømmestevne søndag 31. januar
Oppvarming kl. 09.00
Start kl. 10.00`,[['2027-01-31',/svømmestevne/i,'c']]],
[`Permission slips for the aquarium must be returned by Thursday, January 21.`,[['2027-01-21',/permission/i,'c']]],
[`The spelling bee takes place on Tuesday, March 9 at 1:15 PM in the gym.`,[['2027-03-09',/spelling/i,'c']]],
[`Pizza Night: Friday, March 5, 5-7 PM`,[['2027-03-05',/pizza/i,'c']]],
[`29.01.2027 Skuggedag for 9. trinn`,[['2027-01-29',/skuggedag/i,'c']]],
[`Tirsdag 26.1 kommer tannpleieren til 5. trinn.`,[['2027-01-26',/tannpleier/i,'c']]],
[`Vi ses på juletrefest søndag 10. januar kl 16! Ta med kaker.`,[['2027-01-10',/juletrefest/i,'c']]],
[`Karneval fredag 12. februar. Kle deg ut!`,[['2027-02-12',/karneval/i,'c']]],

[`Vi klarte ikke å skaffe buss til museumsturen 20. januar. Elevene møter på skolen som vanlig.`,[['2027-01-20',/./,'off']]],
[`Trening lørdag 16. januar går dessverre i vasken.`,[['2027-01-16',/./,'off']]],
[`På grunn av omgangssyke holder vi stengt i stedet for å ha foreldrekaffe 15. januar.`,[['2027-01-15',/./,'off']]],
[`Turnoppvisninga 23. januar let seg ikkje gjennomføre.`,[['2027-01-23',/./,'off']]],
[`We regret that Tuesday's concert (19 January) cannot take place because of the snow.`,[['2027-01-19',/./,'off']]],
[`There is no longer a film night on Friday 22 January.`,[['2027-01-22',/./,'off']]],
[`Heads up: we are skipping chess club on 14 January.`,[['2027-01-14',/./,'off']]],
[`The parents' coffee on 21 January is being rescheduled. Watch this space.`,[['2027-01-21',/./,'off']]],
[`Kampen 17. januar er flyttet. Vi gir beskjed når ny dato er klar.`,[['2027-01-17',/./,'off']]],
[`Bakedagen 26. januar tar vi heller etter vinterferien.`,[['2027-01-26',/./,'off']]],
[`Dansekveld 30. januar? Nei, den er avblåst!`,[['2027-01-30',/./,'off']]],
[`Storm warning: tomorrow's walk (Saturday 9 January) will not go ahead.`,[['2027-01-09',/./,'off']]],
[`Skolen avholder prøvemuntlig tirsdag 23. mars.`,[['2027-03-23',/muntlig/i,'c']]],
[`Book swap on Friday 12 March – bring a book you have finished.`,[['2027-03-12',/swap/i,'c']]],
[`Aktivitetsdag onsdag 24. februar kl. 9–13. Ta med skøyter.`,[['2027-02-24',/aktivitet/i,'c']]],
[`Året rundt-utstillingen åpner mandag 15. februar.`,[['2027-02-15',/utstilling/i,'c']]],
[`Dentist visit for Year 2: Thursday 18 March, 10:00`,[['2027-03-18',/dentist/i,'c']]],
[`Møt opp til vårryddingen lørdag 17. april kl. 11, grilling etterpå.`,[['2027-04-17',/vårrydding|møt/i,'c']]],

[`Hei alle sammen!
Da er vi godt i gang med et nytt halvår. Torsdag 21. januar skal 4. trinn på skitur til Granåsen. Vi går fra skolen kl. 08.45 og er tilbake ca. kl. 13.30.
Husk varme klær, matpakke og noe varmt å drikke. De som ikke har ski, kan låne av skolen.
Hilsen lærerne på 4. trinn`,[['2027-01-21',/skitur/i,'c']]],
[`Kjære foresatte
Det innkalles til foreldremøte onsdag 27. januar kl. 18.00-19.30 i klasserommet. Tema er vennskap og digitale medier. Vi håper alle hjem blir representert.
Mvh kontaktlærer`,[['2027-01-27',/foreldremøte/i,'c']]],
[`Dear families,
We are excited to let you know that our annual Winter Fair will take place on Saturday 6 February from 11am until 3pm in the school hall. There will be stalls, games and hot chocolate. If you can help on a stall, please speak to the office.
Thank you for your support!`,[['2027-02-06',/winter fair/i,'c']]],
[`Viktige datoer:
- Mandag 1. februar: Planleggingsdag, skolen er stengt
- Torsdag 11. februar: Karneval
- Uke 8: Vinterferie
- Tirsdag 9. mars kl. 17-19: Åpen skole`,[['2027-02-01',/planleggingsdag/i,'c'],['2027-02-11',/karneval/i,'c'],['2027-02-22',/vinterferie/i,'u'],['2027-03-09',/åpen skole/i,'c']]],
[`DATES FOR YOUR DIARY
Mon 25 Jan  Year 2 assembly, 9.10am
Thu 4 Feb  Parents' evening, 3.30pm - 6pm
Fri 12 Feb  Break up for half term
Mon 22 Feb  Back to school`,[['2027-01-25',/assembly/i,'c'],['2027-02-04',/parents/i,'c'],['2027-02-12',/half term/i,'c'],['2027-02-22',/back/i,'c']]],
[`Bursdag!
Kjære Mia
Du er invitert til bursdagsfesten min lørdag 30. januar kl. 13-16. Vi skal være på Leos lekeland. Gi beskjed til mamma innen 25. januar om du kan komme.`,[['2027-01-30',/bursdag/i,'c'],['2027-01-25',/./,'u']]],
[`Fredag 5. februar er det fri for alle elever, da lærerne har kurs. SFO holder åpent fra kl. 7.30.`,[['2027-02-05',/fri/i,'c']]],
[`Reminder: school photos are being taken on Tuesday 2 February. Please make sure your child is in full uniform.`,[['2027-02-02',/photo/i,'c']]],
[`I forbindelse med 100-årsjubileet arrangerer skolen åpen dag lørdag 24. april kl. 12-15. Alle er hjertelig velkomne!`,[['2027-04-24',/åpen dag|jubileum/i,'c']]],
[`Klasse 3A og 3B skal ha svømming på Pirbadet mandag 15. februar. Oppmøte ved hovedinngangen kl. 8.30. Husk badetøy, håndkle og såpe.`,[['2027-02-15',/svømming/i,'c']]],
[`Vi minner om at frist for påmelding til leirskolen er fredag 29. januar.`,[['2027-01-29',/leirskole/i,'c']]],
[`The deadline for returning the consent form is Friday 22 January.`,[['2027-01-22',/consent/i,'c']]],
[`Your child has been selected to take part in the cross-country race on Wednesday 10 February. The coach leaves at 12.15pm and returns at about 3pm.`,[['2027-02-10',/race|cross/i,'c']]],
[`Dugnad i barnehagen
Tid: Lørdag 10. april kl. 10.00-14.00
Sted: Uteområdet
Ta med: rake, hansker og godt humør`,[['2027-04-10',/dugnad/i,'c']]],
[`Årsmøte i FAU
Dato: 11. februar 2027
Klokkeslett: 19.00
Sted: Personalrommet`,[['2027-02-11',/årsmøte/i,'c']]],
[`What: Bake sale
When: Friday, February 26, 2:45 PM
Where: Main lobby`,[['2027-02-26',/bake/i,'c']]],
[`On Monday, February 8, our class will be visiting the fire station. We will leave school at 9:30 and be back in time for lunch.`,[['2027-02-08',/fire station/i,'c']]],
[`Tannlegetime: Emil
Du har fått time tirsdag 19. januar 2027 kl. 09:40 hos Sentrum tannklinikk. Kan du ikke møte, må du gi beskjed senest 24 timer før.`,[['2027-01-19',/tannlege|time/i,'c']]],
[`Vi gleder oss til å se dere på vårkonserten vår torsdag 22. april kl. 18 i aulaen. Inngang kr 50 for voksne, gratis for barn.`,[['2027-04-22',/vårkonsert/i,'c']]],
[`Neste foreldrekaffe blir fredag 5. mars kl. 07.30-09.00.`,[['2027-03-05',/foreldrekaffe/i,'c']]],
[`Please note that school will close early at 1pm on Thursday 25 March.`,[['2027-03-25',/close/i,'c']]],
[`The next PTA meeting is scheduled for Tuesday, February 9 at 7:00 PM in the library. All parents are welcome.`,[['2027-02-09',/PTA/i,'c']]],
[`Mandag 25. januar får vi besøk av politiet, som skal snakke om trafikk.`,[['2027-01-25',/politi/i,'c']]],
[`Fotballag G10: Første trening ute er tirsdag 6. april kl. 17.30 på kunstgresset.`,[['2027-04-06',/trening/i,'c']]],
[`Avslutning for korpset holdes i kulturhuset søndag 13. juni klokken 17.00.`,[['2027-06-13',/avslutning/i,'c']]],
[`Vi trenger også noen som kan bake kake til kafeen onsdag 3. mars.`,[['2027-03-03',/kake|kafe/i,'u']]],
[`Rektor informerer
Skolestart etter påske er tirsdag 30. mars.
Trivselsdag på hele skolen er fredag 16. april.
Siste skoledag er fredag 18. juni, og da slutter alle kl. 11.`,[['2027-03-30',/skolestart/i,'c'],['2027-04-16',/trivselsdag/i,'c'],['2027-06-18',/siste skoledag/i,'c']]],
[`Year 5 and 6 Science Evening
Wednesday 17 March
5.30pm to 7pm
Come and see what the children have been working on.`,[['2027-03-17',/science/i,'c']]],
[`Helsesykepleier kommer til skolen tirsdag 16. februar for å gi vaksine til 2. trinn.`,[['2027-02-16',/helse|vaksine/i,'c']]],
[`Book your slot for the parent-teacher conferences on Thursday, March 11.`,[['2027-03-11',/conference/i,'c']]],
[`World Book Day will be celebrated on Thursday 4 March. Children may come dressed as a favourite character.`,[['2027-03-04',/book day/i,'c']]],
[`Lyst til å være med på sjakkturnering? Den går lørdag 20. februar kl. 11 i kantina.`,[['2027-02-20',/sjakk/i,'u']]],
[`Heile bygda er invitert til basar i grendahuset laurdag 20. mars kl. 16.`,[['2027-03-20',/basar/i,'c']]],
[`Elevane på 7. steg reiser på leirskule måndag 3. mai og kjem heim fredag 7. mai.`,[['2027-05-03',/leirskule/i,'u'],['2027-05-07',/./,'u']]],
[`Mandag 11. januar 2027. Vi har fått ny gymlærer.
Skidag blir onsdag 3. februar.`,[['2027-02-03',/skidag/i,'c']]],
[`8 January 2027 – Oakfield Primary
The heating has now been repaired in all rooms.`,[]],
[`Bergen kommune, 12. januar 2027
Høringen om ny skolekrets er sendt ut til alle hjem.`,[]],
[`Publisert 14.01.2027. Oppdatert 15.01.2027
Slik søker du om plass på SFO.`,[]],
[`Thursday 14 January. Good morning everyone, a short update from the kitchen: the new menu is on our website.`,[]],
[`Mandag 18. januar 2027 skriver rektor til alle hjem om trygg skolevei.`,[]],
[`14. januar 2027 vedtok kommunestyret nye skolegrenser.`,[]],
[`From the head's desk, Friday 15 January
It has been a busy week for all of us.`,[]],
[`Lillevik skole 11.01.2027
Vår ref. 2027/114
Informasjon om nye skoleruter`,[]],
[`I dag, 11. januar, åpnet skolen sin nye nettside.`,[]],
[`Saksnr. 14/3 og 15/2 er behandlet. Se kommunens nettsted.`,[]],
[`Rules: 1.2 No running. 1.3 No shouting. 2.1 Hands to yourself.`,[]],
[`We won 3-2 and 4-1 on Saturday. Well played!`,[]],
[`Vil du være med på noe gøy i kveld?`,[]],
[`Thank you to everyone who came to the carol concert on 16 December and the fair on 5 December.`,[]],
[`Tusen takk til alle som bidro på juleverkstedet 3. desember!`,[]],
[`Middag denne uken
Mandag: fiskekaker
Tirsdag: taco
Onsdag: suppe`,[]],
[`Faste aktiviteter: Mandag turdag, onsdag gym, fredag samling.`,[]],

[`Hei!
Nå nærmer det seg årets juleball-erstatter: vinterball for 10. trinn fredag 12. februar kl. 19-23 i gymsalen. Billetter kjøpes hos elevrådet. Foreldre henter senest kl. 23.15.`,[['2027-02-12',/vinterball/i,'c']]],
[`Kjære alle på 1. trinn
Onsdag 20. januar besøker vi Teknisk museum. Vi tar bussen kl. 09.15, så det er viktig at barna er på skolen til vanlig tid.
Ta med liten sekk med mat og vannflaske.`,[['2027-01-20',/museum/i,'c']]],
[`Dear parents and carers,
Our Year 4 class assembly will be held on Friday 5 February at 9.05am. You are warmly invited to join us in the hall. Coffee will be served afterwards.
Kind regards, the Year 4 team`,[['2027-02-05',/assembly/i,'c']]],
[`Upcoming events
Tuesday, January 26: Spelling bee, 10 AM
Friday, February 5: Movie night, 6 PM
Monday, February 15: No school (Presidents' Day)
Wednesday, March 10: Early dismissal at noon`,[['2027-01-26',/spelling/i,'c'],['2027-02-05',/movie/i,'c'],['2027-02-15',/no school|president/i,'c'],['2027-03-10',/dismissal/i,'c']]],
[`Kalender våren 2027
to 28.01 Foreldrekonferanser
ma 15.02 Skolefri
fr 05.03 Skirenn på Lia
on 24.03 Siste dag før påske`,[['2027-01-28',/konferanse/i,'c'],['2027-02-15',/skolefri/i,'c'],['2027-03-05',/skirenn/i,'c'],['2027-03-24',/siste dag/i,'c']]],
[`Skolefrokost for alle elever serveres torsdag 28. januar fra kl. 07.45. Gratis!`,[['2027-01-28',/frokost/i,'c']]],
[`Turmarsj for hele familien søndag 25. april. Start mellom kl. 10 og 12 fra idrettsplassen. Medalje til alle som fullfører.`,[['2027-04-25',/turmarsj/i,'c']]],
[`We would love to see you at our Open Evening on Tuesday 9 March, 5pm to 7.30pm. No need to book.`,[['2027-03-09',/open evening/i,'c']]],
[`Forestilling: Ronja
Når: Lørdag 20. mars kl. 15.00
Hvor: Storsalen
Pris: 80 kr`,[['2027-03-20',/forestilling|ronja/i,'c']]],
[`The school nurse will be in on Wednesday 3 February to check hearing in Reception.`,[['2027-02-03',/nurse|hearing/i,'c']]],
[`Vi inviterer til besteforeldredag torsdag 18. februar mellom kl. 9 og 11. Barna har øvd på sanger og gleder seg veldig!`,[['2027-02-18',/besteforeldre/i,'c']]],
[`Time hos legen: mandag 1. februar 2027 kl. 13:20. Ta med vaksinasjonskort.`,[['2027-02-01',/lege/i,'c']]],
[`Cup i Fjellhallen lørdag 13. og søndag 14. februar. Kampoppsett kommer.`,[['2027-02-13',/cup/i,'u'],['2027-02-14',/cup/i,'u']]],
[`Barnehagen har planleggingsdag fredag 19. mars, og vi holder derfor stengt.`,[['2027-03-19',/planleggingsdag/i,'c']]],
[`Come along to the family picnic in Hill Park on Sunday, May 16, starting at noon.`,[['2027-05-16',/picnic/i,'c']]],
[`Bilbeltedag! Trygg Trafikk besøker skolen tirsdag 23. februar. Alle klasser får prøve veltebil.`,[['2027-02-23',/trafikk|bilbelte/i,'c']]],
[`Terminprøver for 10. trinn: norsk hovedmål mandag 8. februar, matematikk onsdag 10. februar.`,[['2027-02-08',/norsk/i,'u'],['2027-02-10',/matem/i,'u']]],
[`Generalforsamling i borettslaget avholdes torsdag 15. april kl. 18.30 i fellesrommet. Saker må være styret i hende innen 1. april.`,[['2027-04-15',/generalforsamling/i,'c'],['2027-04-01',/sak|./i,'u']]],
[`Library books must be back by Wednesday 27 January, please check under the bed!`,[['2027-01-27',/library/i,'c']]],
[`SFO inviterer til disco i gymsalen fredag 19. februar kl. 17–20. Inngang 40 kr. Kiosk med pølser og brus.`,[['2027-02-19',/disco/i,'c']]],
[`Second grade will put on a play for families on Thursday, April 15 at 8:45 AM.`,[['2027-04-15',/play/i,'c']]],
[`Opningskonsert for den nye kulturskulen er sundag 7. mars kl. 15.`,[['2027-03-07',/konsert/i,'c']]],
[`Lørdag 6. mars arrangerer idrettslaget skidag for barn i lysløypa. Det blir premie til alle.`,[['2027-03-06',/skidag/i,'c']]],
[`Football trials
Saturday 27 February
10am - 12pm
Bring boots, shin pads and water.`,[['2027-02-27',/trials/i,'c']]],
[`Husk utedag på torsdag 14. januar! Barna må ha med ull, regntøy og varm drikke.`,[['2027-01-14',/utedag/i,'c']]],
[`Your booking is confirmed: Swimming lesson, Monday 18 January 2027, 16:30, Leisure Centre.`,[['2027-01-18',/swimming/i,'c']]],
[`Møllebakken barnehage, 13. januar 2027.
Vi har for tiden mye forkjølelse på småbarnsavdelingen.`,[]],
[`13 January 2027. This leaflet explains how to apply for free school meals.`,[]],
[`Sist endret 20. januar 2027 av Servicekontoret.`,[]],
[`Tirsdag 12. januar, Tromsø. Mange har spurt oss om nye parkeringsplasser.`,[]],
[`As of 18 January 2027 the office team is Pat, Sam and Kim.`,[]],
[`Notat fra ledelsen 19. januar: vi har ansatt to nye assistenter.`,[]],
[`Case 12/4 is closed. See section 3.2 and 4.1.`,[]],
[`Resultat: 5-3, 2-2, 6-1. Bra kjempet!`,[]],
[`Are you coming tonight?`,[]],
[`Takk for fine julegaver og for hyggelig samvær 17. desember.`,[]],
[`Lunch menu
Monday pasta
Tuesday curry
Wednesday fish`,[]],
[`Vaskeliste: 1.1 Kopper 1.2 Tallerkener 2.1 Gulv`,[]],

[`Hei foreldre og foresatte på 6. trinn!
Fredag 22. januar drar vi på klassetur til Bymarka. Elevene må møte ved bussholdeplassen kl. 08.20.
Pakk godt med mat og varme votter.`,[['2027-01-22',/klassetur/i,'c']]],
[`Program våren 2027
12.01 Oppstartsmøte
09.02 Karnevalskveld
16.03 Quizkveld
11.05 Vårfest`,[['2027-01-12',/oppstart/i,'c'],['2027-02-09',/karneval/i,'c'],['2027-03-16',/quiz/i,'c'],['2027-05-11',/vårfest/i,'c']]],
[`Karateklubben inviterer til oppvisning søndag 7. februar kl. 14.00 i Midtbyhallen. Fri entré.`,[['2027-02-07',/oppvisning/i,'c']]],
[`Kjære alle! Det blir foreldremøte for 8. trinn tirsdag 26. januar klokka 18.30. Vel møtt!`,[['2027-01-26',/foreldremøte/i,'c']]],
[`FEBRUAR
2. Svømming
9. Biblioteksbesøk
12. Karneval
26. Baksteine-verksted`,[['2027-02-02',/svømming/i,'c'],['2027-02-09',/bibliotek/i,'c'],['2027-02-12',/karneval/i,'c'],['2027-02-26',/verksted/i,'c']]],
[`Fotodag onsdag 17. februar, vinterferie uke 8 og foreldresamtaler torsdag 4. mars.`,[['2027-02-17',/foto/i,'c'],['2027-03-04',/samtale/i,'c'],['2027-02-22',/vinterferie/i,'u']]],
[`Dear parents, Year 1 will be visiting the farm on Tuesday 27 April. The coach leaves at 9.15am.`,[['2027-04-27',/farm/i,'c']]],
[`PTA Quiz Night
Friday 5 March, 7pm
School hall
Tickets £5`,[['2027-03-05',/quiz/i,'c']]],
[`Term dates
Spring term begins: Monday 4 January
Half term: 15 - 19 February
Spring term ends: Thursday 25 March`,[['2027-02-15',/half term/i,'c'],['2027-03-25',/term/i,'c']]],
[`INSET days this year: 22 February, 7 May and 28 June.`,[['2027-02-22',/inset/i,'c'],['2027-05-07',/inset/i,'c'],['2027-06-28',/inset/i,'c']]],
[`Your son has an appointment with the optician on Monday 1 February at 3.40pm.`,[['2027-02-01',/appointment|optician/i,'c']]],
[`Family Math Night is coming up on Thursday, January 28, at 6 PM in the cafeteria.`,[['2027-01-28',/math/i,'c']]],
[`Date        Event           Time
Jan 20      Book fair       9-3
Feb 11      Choir concert   6:30 pm`,[['2027-01-20',/book fair/i,'c'],['2027-02-11',/choir/i,'c']]],
[`Skolen har planleggingsdag mandag 1. februar. Elevene har fri.`,[['2027-02-01',/planlegging/i,'c']]],
[`Speideren drar på hyttetur 12.-14. mars. Påmelding til Lars innen 1. mars.`,[['2027-03-12',/hytte/i,'c'],['2027-03-01',/påmeld/i,'u']]],
[`Storsamling i kantina onsdag 10. mars kl. 12.`,[['2027-03-10',/samling/i,'c']]],
[`Idrettsdagen for mellomtrinnet er flyttet til fredag 4. juni på grunn av banearbeid.`,[['2027-06-04',/idrett/i,'u']]],
[`Tirsdag 12. januar 2027
God dag. Kontoret har nye åpningstider, se oppslag på døra.`,[]],
[`Fjellvik skolekrins, 15. januar
Vi har hatt mange spørsmål om skoleskyss den siste tiden.`,[]],
[`15 January 2027: The council has approved the plans for a new school kitchen.`,[]],
[`Torsdag 14. januar ble det klart at skolen får ny rektor.`,[]],
[`Onsdag 13. januar 2027 la skolen ut nye retningslinjer på nettsiden.`,[]],
[`Friday 15 January. We hope you are all keeping well in this cold weather.`,[]],
[`Rundskriv 2/2027. Datert 18. januar. Gjelder alle ansatte.`,[]],
[`Minutes approved 14 January 2027 by the board of governors.`,[]],
[`Published 20 January by the school office in Westbury.`,[]],
[`Konserten 26. januar må vente til koret er friske igjen.`,[['2027-01-26',/./,'off']]],
[`Film night on 29 January is a no-go this time.`,[['2027-01-29',/./,'off']]],
[`Aktivitetsdag 3. februar går ut til fordel for eksamensforberedelser.`,[['2027-02-03',/./,'off']]],
[`Hei! Kampen 23. januar, mot Lia, spilles ikke. Hilsen trener.`,[['2027-01-23',/./,'off']]],
[`Tur 20. januar, kino 27. januar. Begge deler er strøket.`,[['2027-01-20',/./,'off'],['2027-01-27',/./,'off']]],
[`Foreldrekaffe 5. februar og 12. mars er lagt på is.`,[['2027-02-05',/./,'off'],['2027-03-12',/./,'off']]],
[`We raised 400 pounds at the fair on 5 December. Thank you!`,[]],
[`Er det noen som kan passe Bo i dag?`,[]],
[`Kapittel 3.1 Dyr 3.2 Planter 3.3 Sopp`,[]],

[`Kjære foreldre i 2. klasse
Mandag 1. februar har vi besøk av en ekte brannmann. Barna trenger ikke ta med noe spesielt.
Vennlig hilsen Kari`,[['2027-02-01',/brannmann|besøk/i,'c']]],
[`Håndballkamp søndag 24. januar kl. 12.30, Vestbyhallen. Oppmøte 45 minutter før.`,[['2027-01-24',/håndball/i,'c']]],
[`Aktiviteter i mars
02.03 Skidag
11.03 Bakedag
19.03 Teatertur`,[['2027-03-02',/ski/i,'c'],['2027-03-11',/bake/i,'c'],['2027-03-19',/teater/i,'c']]],
[`We invite all grandparents to our spring concert on Friday 19 March at 2pm. Tea and cake afterwards.`,[['2027-03-19',/concert/i,'c']]],
[`Tur til Vitensenteret: torsdag 4. februar kl. 9-14
Matpakke og drikke tas med i sekk.`,[['2027-02-04',/viten/i,'c']]],
[`Coming up: Science Fair on Wednesday, February 24, and Pajama Day on Friday, February 26.`,[['2027-02-24',/science/i,'c'],['2027-02-26',/pajama/i,'c']]],
[`Sykehuset har satt opp time til Per onsdag 10. februar 2027 kl. 11.15.`,[['2027-02-10',/time/i,'c']]],
[`Reception parents' evening is on Tuesday 23 February between 4pm and 7pm.`,[['2027-02-23',/parents/i,'c']]],
[`Påskeferien begynner mandag 22. mars, og første skoledag etter ferien er tirsdag 30. mars.`,[['2027-03-22',/påske/i,'c'],['2027-03-30',/skoledag/i,'c']]],
[`Skolekonsert med Lillevik brass torsdag 18. februar kl. 12.00.`,[['2027-02-18',/konsert/i,'c']]],
[`Swimming lessons for Year 3 start on Monday 22 February.`,[['2027-02-22',/swimming/i,'c']]],
[`Dugnad!
Lørdag 17. april
Kl. 11-14
Kaffe og vafler til alle`,[['2027-04-17',/dugnad/i,'c']]],
[`Vi søker frivillige til 17. mai-komiteen. Første møte er mandag 8. februar kl. 19 på lærerværelset.`,[['2027-02-08',/møte/i,'c']]],
[`Return the signed form by Friday, January 29.`,[['2027-01-29',/form/i,'c']]],
[`Storvik skole
14. januar 2027
Til alle foresatte: ny ordning for henting fra SFO.`,[]],
[`Mandag 11. januar. I helgen kom det mye snø, og skolegården er glatt.`,[]],
[`14 January 2027, Westbury. The road outside school is being repaired.`,[]],
[`Nytt fra FAU, 13. januar: Vi har valgt ny leder.`,[]],
[`Tuesday 12 January: a reminder to all families about parking near the gate.`,[]],
[`Rektors hjørne 15. januar 2027 – tanker om lek og læring`,[]],
[`Office notice, 18 January. The phone line has a new number.`,[]],
[`Fredag 15. januar er brevet sendt til alle.`,[]],
[`Kinokvelden 22. januar ble for dyr, så vi venter til våren.`,[['2027-01-22',/./,'off']]],
[`Camp on 12 March is full and closed for new bookings.`,[['2027-03-12',/camp/i,'u']]],
[`Skirennet 4. februar mangler snø. Vi håper på bedre forhold senere.`,[['2027-02-04',/./,'off']]],
[`Rugby on 16 January: pitch frozen, stay home.`,[['2027-01-16',/./,'off']]],
[`Svømming 25. januar. Dette tilbudet er nå avviklet.`,[['2027-01-25',/./,'off']]],
[`Vil dere bli med på tur i dag?`,[]],
[`Final score 4-2. Great effort from everyone on Saturday!`,[]],

[`Wednesday 13 January: information for everyone about the new parking and cycling rules.`,[]],
[`Tirsdag 19. januar: Viktig beskjed om levering og henting`,[]],
[`Mandag 18. januar – kort oppsummering av situasjonen med vannlekkasjen`,[]],
[`Thursday 21 January, dear families: a few words about reading at home.`,[]],
[`19. januar 2027: Spørsmål og svar om skolestart for nye elever`,[]],
[`Friday 22 January 2027
Behaviour and good manners: our policy on training staff`,[]],
[`Fredag 29. januar – Ledelsen har ordet: om mobbing og god oppførsel`,[]],
[`Notes from Hillside, 15 January: heating, parking and parents' feedback`,[]],
[`Lesetips fra biblioteket, januar. Lagt ut 20. januar av Anne.`,[]],
[`18.01.2027
Melding om lus: vi ber alle sjekke håret i kveld.`,[]],
[`Tirsdag 2. februar: Skøytedag på Lillebanen`,[['2027-02-02',/skøyte/i,'c']]],
[`Friday 12 February: Valentine disco, 6pm to 8pm`,[['2027-02-12',/disco/i,'c']]],
[`Onsdag 3. mars er det foreldremøte for 5. trinn kl. 18.`,[['2027-03-03',/foreldremøte/i,'c']]],
[`On Tuesday 9 February Year 2 will visit the bakery.`,[['2027-02-09',/bakery|visit/i,'c']]],
[`Lørdag 6. februar kl. 12: Barneteater i kulturhuset`,[['2027-02-06',/teater/i,'c']]],
[`Leseuken avsluttes med høytlesning fredag 12. mars mellom kl. 10 og 11.`,[['2027-03-12',/les/i,'c']]],
[`Kakelotteri torsdag 25. februar kl. 17-19
Alle familier tar med en kake`,[['2027-02-25',/lotteri/i,'c']]],
[`The choir sings at Elm House on Thursday 25 February at 2pm.`,[['2027-02-25',/choir/i,'c']]],
[`Foreldrekveld om nettbruk mandag 15. mars kl. 19.`,[['2027-03-15',/foreldrekveld/i,'c']]],
[`Zoo trip for Kindergarten: Tuesday, April 27, 9 AM - 1 PM`,[['2027-04-27',/zoo/i,'c']]],
[`Husk ski og staver mandag 25. januar.`,[['2027-01-25',/ski/i,'c']]],
[`Klassen vår har ansvar for morgensamling fredag 26. februar.`,[['2027-02-26',/samling|ansvar/i,'c']]],
[`Loppemarked lørdag 20. februar kl. 10-15 og søndag 21. februar kl. 11-14.`,[['2027-02-20',/loppe/i,'c'],['2027-02-21',/loppe/i,'c']]],

[`Middagsplan
Mandag 11. januar: Fiskegrateng
Tirsdag 12. januar: Pasta med tomatsaus
Onsdag 13. januar: Kyllingsuppe
Torsdag 14. januar: Pølser i brød`,[]],
[`11.01 Lapskaus
12.01 Torsk
13.01 Pannekaker
14.01 Grønnsakssuppe
15.01 Pizza`,[]],
[`School dinners
Mon 11 Jan - Roast chicken
Tue 12 Jan - Jacket potato
Wed 13 Jan - Beef stew
Thu 14 Jan - Cheese pie
Fri 15 Jan - Fish fingers`,[]],
[`Vaktliste kjøkken
11.01 Aud
12.01 Bo
13.01 Eli
14.01 Finn`,[['2027-01-11',/./,'u'],['2027-01-12',/./,'u'],['2027-01-13',/./,'u'],['2027-01-14',/./,'u']]],
[`14. januar 2027: Skolen har innført nytt system for fravær. Alle meldinger går nå via appen.`,[]],
[`Torsdag 14. januar 2027. Fire elever har fått stipend.`,[]],
[`January 12, 2027 — The district opened its new kitchen. Meals will be served warm.`,[]],
[`Lillevik, tirsdag 12. januar: Biblioteket har fått tusen nye bøker.`,[]],
[`Hyttetur 14./15. mars for speiderne`,[['2027-03-14',/hyttetur/i,'u']]],
[`Foreldresamtaler 9./10. februar i klasserommet.`,[['2027-02-09',/samtale/i,'u']]],
[`Vinterleir 26./27./28. februar`,[['2027-02-26',/leir/i,'u']]],
[`Turnoppvisning lørdag 13. mars kl. 12.00 og kl. 15.00 i Lillehallen.`,[['2027-03-13',/turn/i,'u']]],
[`School musical, Friday 19 March. Performances at 2pm and 6.30pm.`,[['2027-03-19',/musical/i,'u']]],
[`Fotballskole for barn født før 1. januar 2021. Oppstart lørdag 10. april.`,[['2027-04-10',/fotball|oppstart/i,'u']]],
[`Children must be 5 by 31 August to join. Trial session on Saturday 6 March at 10am.`,[['2027-03-06',/trial/i,'c']]],
[`Barn som har fylt 6 år innen 1. mai kan delta.`,[]],
[`Foreldremøte torsdag 4. februar klokka kvart på sju.`,[['2027-02-04',/foreldremøte/i,'u']]],
[`Konsert fredag 26. februar kl. l8.3O i aulaen`,[['2027-02-26',/konsert/i,'u']]],
[`Disco Friday 5 March at 6ish until late`,[['2027-03-05',/disco/i,'u']]],
[`Juniorklubb onsdag 10. februar, dørene åpner sytten tretti.`,[['2027-02-10',/klubb/i,'u']]],
[`Kakefest tirsdag 16. februar kl 14:00–15:30 på SFO.`,[['2027-02-16',/kakefest/i,'c']]],
[`Vi arrangerer pysjamasfest på biblioteket fredag 29. januar kl. 18–20.`,[['2027-01-29',/pysjamas/i,'c']]],
[`Foreldregruppa møtes mandag 1. mars kl. 19.30 hos Anne.`,[['2027-03-01',/gruppa|møt/i,'c']]],
[`Klassens time blir flyttet ut i skogen onsdag 24. februar.`,[['2027-02-24',/./,'u']]],
[`Skidag for 5.–7. trinn onsdag 10. februar. Vi reiser med buss kl. 08.30 og er tilbake kl. 14.`,[['2027-02-10',/skidag/i,'c']]],
[`Hei, minner om at det er dugnad på lekeplassen lørdag 24. april kl. 11!`,[['2027-04-24',/dugnad/i,'c']]],
[`Vaccinations for Year 9 will be given on Thursday 4 February.`,[['2027-02-04',/vaccin/i,'c']]],
[`The book bus comes to school on Monday 25 January.`,[['2027-01-25',/bus/i,'c']]],
[`Family swim session Sunday 14 February 3-5pm`,[['2027-02-14',/swim/i,'c']]],
[`Kjære foresatte, torsdag 25. februar inviterer 3. trinn til kunstutstilling i foajeen kl. 17.`,[['2027-02-25',/utstilling/i,'c']]],
[`Barselgruppa har treff tirsdag 2. februar kl. 11 på helsestasjonen.`,[['2027-02-02',/treff|barsel/i,'c']]],
[`Lucas skal til tannlegen torsdag 28. januar kl. 10.20.`,[['2027-01-28',/tannlege/i,'c']]],
[`Exam: Maths paper 1, Tuesday 18 May, 9.00am`,[['2027-05-18',/math/i,'c']]],
[`Skolens dag feires lørdag 8. mai fra kl. 11 til kl. 15 med boder og musikk.`,[['2027-05-08',/skolens dag/i,'c']]],
[`Ta med gymtøy torsdag 21. januar.`,[['2027-01-21',/gymtøy/i,'c']]],

[`Hva spiser vi?
18.01 Kjøttkaker
19.01 Laks
20.01 Tomatsuppe
21.01 Karbonader
22.01 Taco`,[]],
[`Menu week 3
Monday 18 January: tomato soup
Tuesday 19 January: meatballs
Wednesday 20 January: baked salmon`,[]],
[`Supper: 18 Jan burgers, 19 Jan curry, 20 Jan omelette, 21 Jan risotto`,[]],
[`Ordensvakter
Mandag 18. januar: Kim
Tirsdag 19. januar: Sol
Onsdag 20. januar: Pål
Torsdag 21. januar: Ine`,[['2027-01-18',/./,'u'],['2027-01-19',/./,'u'],['2027-01-20',/./,'u'],['2027-01-21',/./,'u']]],
[`13. januar 2027: Kommunen bygger ny gang- og sykkelvei forbi skolen.`,[]],
[`Monday 11 January 2027 - The school kitchen won first prize for its bread.`,[]],
[`Storvik 14. januar. Elevrådet har samlet inn penger til nye bøker.`,[]],
[`15.01.2027 Ny lekeplass på plass i skolegården`,[]],
[`Speiderhelg 20./21. februar på Granhytta`,[['2027-02-20',/speider/i,'u']]],
[`Tentamen 3./4. mars`,[['2027-03-03',/tentamen/i,'u']]],
[`Barneteater søndag 7. februar kl. 13 og 15.30.`,[['2027-02-07',/teater/i,'u']]],
[`Carol service rehearsal Tuesday 2 March, 1.15pm and 5pm`,[['2027-03-02',/rehearsal|carol/i,'u']]],
[`Open to children aged 4 before 1 September. Taster day is Friday 12 March.`,[['2027-03-12',/taster/i,'c']]],
[`Deltakere må være fylt 10 år innen 1. juni.`,[]],
[`Foreldrekveld mandag 8. mars, vi starter seks presis.`,[['2027-03-08',/foreldrekveld/i,'u']]],
[`Kickoff tirsdag 9. februar kl. I8.oo`,[['2027-02-09',/kickoff/i,'u']]],
[`Skøytekveld på dammen onsdag 27. januar kl. 18-20. Gratis utlån av skøyter.`,[['2027-01-27',/skøyte/i,'c']]],
[`Emma har fysioterapi mandag 25. januar kl. 14.15.`,[['2027-01-25',/fysio/i,'c']]],
[`Year 6 leavers' photo is on Friday 11 June at 10am.`,[['2027-06-11',/photo/i,'c']]],
[`Korpset øver ekstra lørdag 6. mars kl. 10-14.`,[['2027-03-06',/korps|øver/i,'c']]],
[`Det blir temauke om havet, og fredag 5. februar inviterer vi til utstilling kl. 13.`,[['2027-02-05',/utstilling/i,'c']]],
[`The dentist van visits school on Tuesday 16 March.`,[['2027-03-16',/dentist/i,'c']]],
[`Klassefest for 4B fredag 12. mars kl. 17.30 hos familien Berg.`,[['2027-03-12',/klassefest/i,'c']]],
[`Innlevering av norskoppgave torsdag 11. februar.`,[['2027-02-11',/norsk|innlevering/i,'c']]],
[`Skolen inviterer til kaffe og kake torsdag 18. mars kl. 8.15 i kantina.`,[['2027-03-18',/kaffe/i,'c']]],
[`Vinteraktivitetsdag tirsdag 9. februar. Ta med ski, akebrett eller skøyter.`,[['2027-02-09',/aktivitet/i,'c']]],
[`End of term is Thursday 25 March at 2pm.`,[['2027-03-25',/term/i,'c']]],
[`Girls' football tournament, Saturday, April 17, 9:30 AM, North Field`,[['2027-04-17',/tournament/i,'c']]],
];

test('sure means right, and what is plainly written is sure', () => {
  let plain = 0, doubted = 0;
  const wrong = [];
  for (const [text, want] of HELD) {
    const got = Notes.read(text, { today: '2027-01-08', lang: 'nb' });
    for (const g of got.filter((x) => x.sure >= 0.75)) {
      const w = want.find(([day]) => g.start.startsWith(day));
      if (!w || w[2] === 'off' || !w[1].test(g.title)) { wrong.push(`${g.start} ${g.title}: ${text}`); }
    }
    for (const [day] of want.filter((w) => w[2] === 'c')) {
      plain++;
      if (!got.some((g) => g.start.startsWith(day) && g.sure >= 0.75)) { doubted++; }
    }
  }
  assert.deepEqual(wrong, []);
  assert.ok(doubted <= plain * 0.12, `${doubted} of ${plain} doubted`);
});

test('a month drawn as a table is read by its columns, and never sure', () => {
  const read = (text, today = '2027-01-08') => Notes.read(text, { today, lang: '' }).map((g) => { assert.ok(g.sure < 0.75); return `${g.start} ${g.title}`; });
  assert.deepEqual(read(`FEBRUARY 2027
Mon       Tue       Wed       Thu       Fri       Sat       Sun
1         2         3         4         5         6         7
          Swimming            Museum
8         9         10        11        12        13        14
                                        Bake
                                        sale`), ['2027-02-02 Swimming', '2027-02-04 Museum', '2027-02-12 Bake sale']);
  assert.deepEqual(read(`Februar 2027
Uke | Ma | Ti | On | To | Fr | Lø | Sø
5 | 1 | 2 | 3 | 4 | 5 | 6 | 7
| | Gym | | Skidag | | |`), ['2027-02-02 Gym', '2027-02-04 Skidag']);
  assert.deepEqual(read(`April 2028
Mon  Tue  Wed  Thu  Fri  Sat  Sun
1  2  3  4  5  6  7
     Trip`), []); // the weekdays do not fit that month
});

test('what is no event is left out', () => {
  for (const text of ['Julegrøt 12. desember', 'Bergen kommune, 12. januar 2027\nHøringen er sendt ut.', 'Saksnr. 14/3 og 15/2 er behandlet.', '1.1 Kopper 1.2 Fat 2.1 Gulv',
    'Vil du bli med i kveld?', 'Faste aktiviteter: Mandag turdag, onsdag gym, fredag samling.', 'Published 20 January by the school office.']) {
    assert.deepEqual(Notes.read(text, { today: '2027-01-08', lang: '' }), [], text);
  }
});

test('hours without kl, and a place is not a name', () => {
  const one = (text) => { const g = Notes.read(text, { today: '2027-01-08', lang: '' })[0]; return [g.start, g.end, g.title, g.location].join(' '); };
  assert.equal(one('Thu 14 Jan  9-11  Coffee morning'), '2027-01-14T09:00 2027-01-14T11:00 Coffee morning ');
  assert.equal(one('Dato | Tid | Hva\n21.01.2027 | 18-20 | Foreldremøte'), '2027-01-21T18:00 2027-01-21T20:00 Foreldremøte ');
  assert.equal(one('Sat 30 Jan 10-2 Fair'), '2027-01-30T10:00 2027-01-30T14:00 Fair ');
  assert.equal(one('Riverside Hall, Saturday 23 January, 7-9pm: Quiz night'), '2027-01-23T19:00 2027-01-23T21:00 Quiz night Riverside Hall');
});

function monthPhoto(names) {
  const lines = [];
  const add = (text, cells) => lines.push({ text, cells, x: 0, y: 0, w: 1, h: 0.02, conf: 90, digits: 90, n: lines.length });
  add('Februar 2027', [[0, 0.4, 0.6, 0.05]]);
  for (let week = 0; week < 4; week++) { // February 2027 starts on a Monday
    for (const under of [false, true]) {
      let text = '';
      const cells = [];
      for (let day = week * 7 + 1; day < week * 7 + 8; day++) {
        const word = under ? names[day] : { 3: '31', 10: '', 20: '' }[day] ?? String(day);
        if (!word) { continue; }
        text += text ? '   ' : '';
        const left = 0.05 + 0.13 * ((day - 1) % 7);
        cells.push([text.length, left, left + 0.013 * word.length, 0.2 + 0.1 * week + (under ? 0.04 : 0)]);
        text += word;
      }
      if (text) { add(text, cells); }
    }
  }
  return Notes.read(lines.map((l) => l.text).join('\n'), { today: '2027-01-08', lang: 'nb', lines });
}

test('a month in a photo is read from where its numbers stand, also when some are lost or misread', () => {
  const got = monthPhoto({ 2: 'Svømming', 12: 'Karneval', 16: 'Tur til gård', 26: 'Bakedag' });
  assert.deepEqual(got.map((g) => `${g.start} ${g.title}`), ['2027-02-02 Svømming', '2027-02-12 Karneval', '2027-02-16 Tur til gård', '2027-02-26 Bakedag']);
  assert.ok(got.every((g) => g.sure < 0.75 && g.flags.includes('grid')));
});

test('a clock time in a cell of a photographed month stays with its day', () => {
  const got = monthPhoto({ 2: 'Møte kl 18', 5: 'Karneval', 12: 'Quiz 17.30', 23: 'Kino ki 18', 16: 'Dugnad 10-14', 25: 'Speider kl. 18.00-19.30' });
  assert.deepEqual(got.map((g) => `${g.start} ${g.end} ${g.title}`), ['2027-02-02T18:00 2027-02-02T19:00 Møte', '2027-02-05 2027-02-06 Karneval',
    '2027-02-12T17:30 2027-02-12T18:30 Quiz', '2027-02-16T10:00 2027-02-16T14:00 Dugnad', '2027-02-23T18:00 2027-02-23T19:00 Kino', '2027-02-25T18:00 2027-02-25T19:30 Speider']);
  assert.ok(got.every((g) => g.sure < 0.75));
});

test('menus, two days with a slash, two showings, ages, and times that were not understood', () => {
  const read = (text) => Notes.read(text, { today: '2027-01-08', lang: '' });
  assert.deepEqual(read('11.01 Lapskaus\n12.01 Torsk\n13.01 Pannekaker\n14.01 Grønnsakssuppe'), []);
  assert.deepEqual(read('Hyttetur 14./15. mars').map((g) => [g.start, g.end, g.title]), [['2027-03-14', '2027-03-16', 'Hyttetur']]);
  assert.deepEqual(read('Kurs 3./10. mars').map((g) => g.start), ['2027-03-03', '2027-03-10']);
  assert.deepEqual(read('Konsert søndag 7. februar kl. 13 og 15.30.').map((g) => g.start), ['2027-02-07T13:00', '2027-02-07T15:30']);
  assert.deepEqual(read('Children must be 5 by 31 August to join.'), []);
  assert.equal(read('Påmelding for barn fra 6 år innen 1. februar').length, 1);
  assert.ok(read('Konsert fredag 26. februar kl. l8.3O i aulaen').every((g) => g.sure < 0.75 || g.start.endsWith('T18:30')));
  assert.ok(read('Foreldrekveld mandag 8. mars, vi starter seks presis.')[0].sure < 0.75);
});

const fifth = (text) => Notes.read(text, { today: '2027-01-08' });

test('the date that opens a news text is never sure', () => {
  for (const text of ['15. januar 2027\nSkolekonserten samlet hele bygda. Korpset spilte i to timer.',
    'Karneval på skolen\nFredag 15. januar 2027\nElevene kledde seg ut og danset i gymsalen hele dagen.',
    'Tirsdag 12. januar 2027 kl 10.15\nForeldremøte på skolen handler om skolevei. Mange har meldt seg.',
    'Publisert 15. januar 2027 kl. 09.30\nSkidag for hele skolen blir i mars.',
    'Av rektor, 15. januar 2027\nVinterfesten nærmer seg, og alle hjelper til.',
    'Friday 15 January 2027\nWinter Fair\nThe fair is back and we need helpers.',
    'Written by the office, 15 January 2027. Sports day needs volunteers this spring.',
    'Lillevik 15. januar 2027 – Skoleforestilling med hundre barn på scenen trekker folk fra hele fylket.']) {
    assert.ok(fifth(text).every((g) => g.sure < 0.75), text);
  }
  // words of its own that say what happens then
  for (const text of ['Fredag 12. februar: Karneval', 'Karneval fredag 12. februar kl. 17 i gymsalen. Ta med noe å drikke.', 'Årsmøte i FAU\nDato: 11. februar 2027\nKlokkeslett: 19.00',
    'The book bus comes to school on Monday 25 January.', 'Mandag 1. februar har vi planleggingsdag, og skolen er stengt.', 'Leirskole 15.-17. mars']) {
    assert.ok(fifth(text)[0].sure >= 0.75, text);
  }
  assert.ok(fifth('Dugnad\nLørdag 17. april\nKl. 11-14')[0].sure >= 0.75);
});

test('the heading names it, not the line on the price, the place or the doors', () => {
  for (const [text, title] of [['Vårkonsert\nDørene åpner kl. 17.30 fredag 12. mars\nBilletter 100 kr', 'Vårkonsert'],
    ['Quiz Night\nTickets £5 on the door, Friday 12 March, 7pm', 'Quiz Night'],
    ['Sommerfest\nSted: Skolegården, lørdag 12. juni kl. 12', 'Sommerfest'],
    ['Loppemarked\nInngang 20 kr lørdag 20. mars kl. 10', 'Loppemarked']]) {
    assert.strictEqual(fifth(text)[0].title, title);
  }
  assert.ok(fifth('Kor øver fredag 12. februar kl. 18')[0].sure >= 0.75); // a choir
  for (const text of ['Doors open 6pm Friday 12 March', 'Entré 50 kr, lørdag 20. mars kl. 10']) { assert.ok(fifth(text)[0].sure < 0.75, text); }
});

test('the days say more than the week number', () => {
  for (const [text, start, end] of [['Uke 7: 15.-19. februar Vinterferie', '2027-02-15', '2027-02-20'],
    ['Vinterferie uke 8 (22.-26. februar)', '2027-02-22', '2027-02-27'],
    ['Leirskole 1.-5. mars (uke 9)', '2027-03-01', '2027-03-06'],
    ['Prosjektuke: uke 10, 8. mars - 12. mars', '2027-03-08', '2027-03-13'],
    ['Week 8, 22-26 February: Book week', '2027-02-22', '2027-02-27'],
    ['Leirskole uke 9, 1.-5. mars', '2027-03-01', '2027-03-06'],
    ['Leirskole i uke 9, altså 1.-5. mars', '2027-03-01', '2027-03-06'],
    ['Book week is week 9 this year, 1-5 March', '2027-03-01', '2027-03-06'],
    ['Leirskole uke 9\n1.-5. mars', '2027-03-01', '2027-03-06']]) {
    const got = fifth(text);
    assert.deepStrictEqual(got.map((g) => [g.start, g.end]), [[start, end]], text);
    assert.match(got[0].title, /^(?:Vinterferie|Leirskole|Prosjektuke|Book week)/, text);
  }
  assert.ok(fifth('Vinterferie uke 7 (22.-26. februar)')[0].sure < 0.75); // the two do not agree
  assert.strictEqual(fifth('Vinterferie uke 8\nLeirskole 1.-5. mars').length, 2);
});

test('what is full or past is not offered', () => {
  for (const text of ['Kurs i førstehjelp lørdag 6. februar er fullt.', 'Swimming course on Saturday 6 February - FULLY BOOKED',
    'The trip on 4 February is sold out.', 'Bake sale: January 5, 2027', 'Barna koste seg på teater mandag 4. januar.']) {
    assert.deepStrictEqual(fifth(text), [], text);
  }
  assert.deepStrictEqual(fifth('Yoga 9. februar (utsolgt)\nPilates 16. februar').map((g) => g.title), ['Pilates']);
  assert.deepStrictEqual(fifth('Skidag 6. januar\nKarneval 12. februar').map((g) => g.title), ['Karneval']);
  for (const text of ['Fullmåneturen er fredag 12. februar', 'Husk full regntøypakke på tur torsdag 11. februar', 'Concert with full orchestra Friday 12 February']) {
    assert.strictEqual(fifth(text).length, 1, text);
  }
});

// news texts from school and club pages: the first date is when they were put out
const OPENINGS = [
  'Vinterleker i skolegården\n14. januar 2027\nElevrådet inviterte til aking, stafett og kakao i storefri.',
  '14. januar 2027\nVinterleker i skolegården\nElevrådet inviterte til aking, stafett og kakao i storefri.',
  'Torsdag 14. januar 2027\nSkidag for hele skolen\nDet ble en strålende dag i løypene.',
  'Skidag for hele skolen\nTorsdag 14. januar kl. 08.15\nDet ble en strålende dag i løypene.',
  'Karneval på mellomtrinnet\nRektor | 11. februar 2027\nMusikk og dans fylte gymsalen.',
  'Karneval på mellomtrinnet\n11. februar 2027 | Rektor\nMusikk og dans fylte gymsalen.',
  '11. februar 2027 – Karneval på mellomtrinnet samlet to hundre barn i gymsalen.',
  '11.02.2027: Karnevalet samlet to hundre barn i gymsalen, og korpset spilte.',
  'Fredag 15. januar hadde klubben besøk av svømmelandslaget, og barna fikk autografer.',
  'Klubbkveld med ny trener\nAv styreleder, fredag 15. januar\nDen nye treneren er på plass og gleder seg.',
  'Klubbkveld med ny trener\nSist oppdatert 15.01.2027 kl. 12:40\nDen nye treneren er på plass og gleder seg.',
  'Klubbkveld med ny trener\nLagt ut av sekretæren 15. jan. 2027\nDen nye treneren er på plass og gleder seg.',
  'Juniorcup i hallen\n2027-02-13\nElleve lag stiller, og kiosken trenger flere hender.',
  'NYHETER\n20. januar 2027\nForeldremøte om nettvett\nMange foreldre er opptatt av skjermbruk.',
  'Nyheter - 20.1.2027 - Foreldremøte om nettvett\nMange foreldre er opptatt av skjermbruk.',
  'Vårkonserten nærmer seg\nonsdag 20. januar 2027, kl 14:05\nKoret øver hver dag, og billettene legges ut snart.',
  'Vårkonserten nærmer seg (20. januar 2027)\nKoret øver hver dag, og billettene legges ut snart.',
  'Vårkonserten nærmer seg – 20. januar\nKoret øver hver dag, og billettene legges ut snart.',
  'Hei alle sammen!\n18. januar 2027\nSkolefesten står for døren og vi trenger kaker.',
  'Winter Games in the Playground\n14 January 2027\nThe school council invited everyone to sledging and hot chocolate.',
  'January 14, 2027\nWinter Games in the Playground\nThe school council invited everyone to sledging.',
  'Thursday 14 January 2027\nSki Day a Huge Success\nEvery class went up the hill this year.',
  'Ski Day\nPosted on Thursday, January 14, 2027 at 9:15 am by Admin\nEvery class went up the hill.',
  'Ski Day\nThursday, January 14, 2027 9:15 am\nEvery class went up the hill.',
  'Carnival Fills the Hall\nHead teacher | 11 February 2027\nMusic and dancing took over the gym.',
  'Carnival Fills the Hall\n11 Feb 2027 — Club secretary\nMusic and dancing took over the gym.',
  '11 February 2027 – Carnival took over the gym as two hundred children danced.',
  'Summer Fair Needs You\n9th February 2027\nWe are looking for helpers on every stall.',
  'Science Fair | 15 Jan 2027\nPupils from every year showed volcanoes, rockets and robots.',
  'News: Science Fair - 15/01/2027\nPupils from every year showed volcanoes, rockets and robots.',
  'Swimming gala\nLast updated: 15 January 2027, 16:20\nOur youngest swimmers have been training hard.',
  'Club night returns\nFri, 15 Jan 2027\nThe hall is ready again and the new coach has arrived.',
  'Book Week\nFebruary 1st, 2027 · 3 min read\nReading is at the heart of what we do here.',
  'Dugnad på klubbhuset\nmandag 1. februar\nTaket lekker og veggene trenger maling.',
  'Turneringen er i gang\n1/2-2027\nLagene har reist langt for å være med.',
  'Nytt fra klubben\nHåndballskole, 1. februar 2027\nPåmeldingen har åpnet og mange har allerede meldt seg på.',
  'Hjem / Aktuelt / Svømmedag\nSvømmedag for 4. trinn\n29. januar 2027\nBarna gledet seg i ukevis.',
  'Svømmedag for 4. trinn\nPublisert: fredag 29. januar 2027\nBarna gledet seg i ukevis.',
  '29. JANUAR 2027\nSVØMMEDAG FOR 4. TRINN\nBarna gledet seg i ukevis og hadde det kjempegøy.',
  'Svømmedag! 29. januar 2027. Barna gledet seg i ukevis og hadde det kjempegøy.',
  '29/01/27 Svømmedag for 4. trinn. Barna gledet seg i ukevis.',
  'Fre 29. jan – Svømmedag\nBarna gledet seg i ukevis, og alle turte å stupe.',
  'Skrevet av trener den 29. januar 2027 klokken 20\nCupen i nabobygda ga mange fine minner.',
  'Cuphelg i nabobygda, 29. januar 2027\nLaget sto på fra første kamp og ga aldri opp.',
  'Cuphelg i nabobygda\n29. januar\nLaget sto på fra første kamp og ga aldri opp.',
  'Kampreferat\nCuphelg i nabobygda • 29.01.27 • Lagleder\nLaget sto på fra første kamp.',
  'Loppemarkedet slo alle rekorder\nTekst og foto: FAU, 1. februar 2027\nAldri før har så mange handlet.',
  'Loppemarkedet\nlørdag 30. januar 2027 17:22\nAldri før har så mange handlet hos oss.',
  '29 januar 2027 kl. 08:00 Foreldremøte om skolemiljø. Skolen ønsker et godt samarbeid med hjemmet.',
  'Klubben sin årsfest\n30. januar 2027 kl 23.10\nMat, musikk og god stemning heile kvelden.',
  'School News, 29 January 2027\nBook Fair\nThe hall was packed with readers of every age.',
  'Book Fair Fun!\nPublished 29 January 2027 in News\nThe hall was packed with readers.',
  'Book Fair Fun!\n01/29/2027\nThe hall was packed with readers of every age.',
  '29th January 2027 - Book Fair\nThe hall was packed with readers of every age.',
  'Fri 29 Jan: Book Fair Fun\nThe hall was packed with readers of every age.',
  'By the PTA chair • Jan 29, 2027 • Book Fair\nThe hall was packed with readers of every age.',
  'Our spring show\n29 January 2027 @ 8:00 am\nRehearsals are in full swing and costumes are being sewn.',
  'Our spring show, 29 January 2027: rehearsals are in full swing and costumes are being sewn.',
  'Tournament report\nSaturday 30 January\nOur under tens played six matches and never gave up.',
  'Friday 29 January 2027, 3pm\nMessage from the head\nThe spring concert is getting closer.',
  '29.1.2027 08:30 | Åpen dag | Skolen ønsker nye familier velkommen til et besøk.',
  'Åpen dag (oppdatert 29.1.2027)\nSkolen ønsker nye familier velkommen til et besøk.',
];

test('however a news text opens, its first date is not sure', () => {
  for (const text of OPENINGS) { assert.ok(fifth(text).every((g) => g.sure < 0.75), text); }
});

test('the replacement for what is full is offered', () => {
  for (const [text, start, title] of [['Museumsturen 4. februar er fullbooket, så vi drar til teknisk museum 11. februar i stedet.', '2027-02-11', /museum/i],
    ['The trip on 4 February is full, so we go on 11 February instead.', '2027-02-11', /trip/i],
    ['Kurset lørdag 6. februar er fulltegnet, men det er plass på ekstrakurset lørdag 13. februar.', '2027-02-13', /kurset/i],
    ['Extra show Friday 12 March, as Thursday 11 March is sold out.', '2027-03-12', /extra show/i],
    ['Lørdag 6. februar er utsolgt; ny forestilling søndag 7. februar kl. 15.', '2027-02-07T15:00', /ny forestilling/i]]) {
    const got = fifth(text);
    assert.deepStrictEqual(got.map((g) => g.start), [start], text);
    assert.match(got[0].title, title);
  }
});

test('a clock time between two cells of a photographed month is left out', () => {
  const lines = [{ text: 'Februar 2027', cells: [[0, 0.4, 0.6, 0.05]] }];
  const put = (y, words) => { // [text, left] …
    let text = '';
    const cells = words.map(([word, left]) => { text += text ? '   ' : ''; const c = [text.length, left, left + 0.01 * word.length, y]; text += word; return c; });
    lines.push({ text, cells });
  };
  for (let week = 0; week < 4; week++) {
    put(0.2 + 0.1 * week, [0, 1, 2, 3, 4, 5, 6].map((d) => [String(week * 7 + d + 1), 0.05 + 0.13 * d]));
    if (week === 1) { put(0.34, [['Karneval', 0.05], ['18.00', 0.145], ['Kino', 0.31], ['19.00', 0.36]]); put(0.37, [['17.30', 0.18]]); }
  }
  const got = Notes.read(lines.map((l) => l.text).join('\n'), { today: '2027-01-08', lang: 'nb', lines: lines.map((l, n) => Object.assign({ x: 0, y: 0, w: 1, h: 0.02, conf: 90, digits: 90, n }, l)) });
  assert.deepEqual(got.map((g) => `${g.start} ${g.title}`), ['2027-02-08 Karneval', '2027-02-10T19:00 Kino']);
});
