'use strict';
const test = require('node:test'), assert = require('node:assert');
const S = require('../../src/chairframe/static/family/shelves.js');

const SHELVES = {
  fruit: ['Bananas', '3 tomater', 'cherry tomatoes', 'sweet potatoes', 'Isbergsalat', '½ onion', '1/2 løk', '2-3 carrots', 'gulrøtter', 'hvitløk 2 fedd', 'garlic cloves', '1 purre til suppa', 'leeks for the soup', 'rød paprika', 'red pepper', 'mandelpotet', 'druer uten stein'],
  bread: ['Oat bread', 'Grovbrød', 'taco shells', 'knekkebrød', 'bread rolls'],
  meat: ['400 g minced beef', 'Kyllingfilet 1 kg', 'chicken breast fillet', 'kjøttkaker', 'Kokt skinke', 'chicken nuggets'],
  fish: ['smoked salmon', 'Laks', 'fiskekaker', 'fish fingers'],
  dairy: ['Milk', '2 l milk', 'Lettmelk 1,75 l', 'Eggs (12)', '12 egg', 'Revet ost', 'cheese, sliced', '2 dl fløte', 'crème fraîche', 'smør'],
  frozen: ['frozen peas', 'Frosne erter', 'frosne blåbær', 'ice cream', 'Is'],
  dry: ['bread flour', 'Jasminris', '2 pk gjær', 'vaniljesukker', 'egg noodles'],
  cans: ['Coconut milk', '1 boks kokosmelk', 'chopped tomatoes', 'Tomato puree', 'Ketchup'],
  spices: ['black pepper', 'olive oil', 'Olivenolje', 'Pepper'],
  breakfast: ['Peanut butter', 'Peanøttsmør', 'Havregryn', 'blåbærsyltetøy'],
  snacks: ['milk chocolate', 'Melkesjokolade', 'Potetgull', 'cake'],
  drinks: ['Coffee', 'orange juice', 'Appelsinjuice', 'Farris', 'Coca Cola Zero', 'te'],
  baby: ['Bleier str 4'], care: ['Tannkrem', 'tran', 'soap'],
  home: ['toilet paper', 'Dopapir', 'Light bulbs, E14', 'batterier AA', 'washing-up liquid', 'kitchen roll'],
  pets: ['Dog food', 'Hundemat', 'cat litter']
};
for (const shelf of Object.keys(SHELVES)) test('on the shelf ' + shelf, () => { for (const x of SHELVES[shelf]) assert.equal(S.of(x), shelf, x); });

test('what is not a grocery has no shelf', () => {
  for (const x of ['', ' ', '5', 'Picture hooks', 'Skruer 4x40', 'Call the plumber', 'Ring rørlegger', 'Gave til Nora', 'Avis', 'constructor', '__proto__', '((((', null, undefined]) assert.equal(S.of(x), '', String(x));
});
test('every shelf has a name in both languages, and no word is lost', () => {
  assert.deepEqual(Object.keys(S.names).sort(), S.order.slice().sort());
  for (const k of S.order) assert.ok(S.names[k][0] && S.names[k][1]);
  assert.deepEqual(Object.keys(SHELVES).sort(), S.order.slice().sort());
});
test('a picture for a chore', () => {
  const P = { bed: ['Make the bed', 'Re opp senga'], pet: ['Feed the cat', 'Mate katten'], dishes: ['Empty the dishwasher', 'Tømme oppvaskmaskinen'], table: ['Set the table', 'Dekke bordet'], plant: ['Water the plants', 'Vanne blomstene'],
    broom: ['Vacuum downstairs', 'Støvsuge stua'], teeth: ['Brush teeth', 'Pusse tennene'], book: ['Homework before screens', 'Lekser'], music: ['Øve piano', 'Practise piano'], toys: ['Tidy your room', 'Rydde rommet'], bin: ['Gå ut med søpla', 'Take the bins out'],
    bag: ['Pakke skolesekken'], clothes: ['Legge sammen klær'], snow: ['Måke snø'], '': ['Call grandma', '', null] };
  for (const k of Object.keys(P)) for (const x of P[k]) assert.equal(S.picture(x), k, String(x));
});
test('a long text takes no time', () => { const t = Date.now(); S.of('melk '.repeat(2000)); S.of('a'.repeat(5000)); S.picture('x'.repeat(5000)); assert.ok(Date.now() - t < 500); });
