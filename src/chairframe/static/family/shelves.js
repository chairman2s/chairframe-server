/* Words to things: which shelf in the shop a grocery stands on, and which picture a chore has. English and Norwegian, no network.
   The last word says what it is ("oat milk" is milk, "grovbrød" is bread), but a longer known phrase wins ("coconut milk", "peanøttsmør").
   Shelves.of(text) gives a key from Shelves.order, or "" when it is not known. Shelves.picture(text) gives a name from Shelves.pictures, or "". */
(function (root) {
  "use strict";
  var ORDER = ["fruit", "bread", "meat", "fish", "dairy", "frozen", "dry", "cans", "spices", "breakfast", "snacks", "drinks", "baby", "care", "home", "pets"];
  var NAMES = {
    fruit: ["Fruit and vegetables", "Frukt og grønt"], bread: ["Bread", "Brød"], meat: ["Meat", "Kjøtt"], fish: ["Fish", "Fisk"], dairy: ["Milk, cheese, eggs", "Melk, ost, egg"], frozen: ["Frozen", "Frys"],
    dry: ["Pasta, rice, baking", "Pasta, ris, bakevarer"], cans: ["Tins, sauces, soups", "Hermetikk, saus, suppe"], spices: ["Spices and oil", "Krydder og olje"], breakfast: ["Breakfast and spreads", "Frokost og pålegg"],
    snacks: ["Sweets and snacks", "Godteri og snacks"], drinks: ["Drinks", "Drikke"], baby: ["Baby", "Baby"], care: ["Pharmacy and care", "Apotek og pleie"], home: ["Household", "Husholdning"], pets: ["Pets", "Dyr"]
  };
  /* Phrases by comma. Plurals and Norwegian endings are found by themselves; irregular ones are written out. */
  var WORDS = {
    fruit: "fruit,vegetable,veg,veggies,apple,banana,pear,orange,clementine,satsuma,mandarin,tangerine,lemon,lime,grapefruit,grape,melon,watermelon,pineapple,mango,kiwi,avocado,peach,peaches,nectarine,plum,apricot,cherry,cherries,berry,berries,strawberry,strawberries,blueberry,blueberries,raspberry,raspberries,blackberry,blackberries,pomegranate,fig,papaya,passion fruit," +
      "potato,potatoes,sweet potato,carrot,onion,red onion,spring onion,shallot,garlic,garlic clove,leek,tomato,tomatoes,cherry tomato,cucumber,pepper bell,bell pepper,red pepper,green pepper,yellow pepper,pepper red,sweet pepper,peppers,chilli,chili,lettuce,salad,rocket,spinach,kale,cabbage,red cabbage,broccoli,cauliflower,brussels sprout,sprout,celery,celeriac,parsnip,swede,turnip,beetroot,radish,radishes,fennel,asparagus,aubergine,eggplant,courgette,zucchini,squash,pumpkin,mushroom,corn on the cob,green bean,french bean,sugar snap,mangetout,ginger,herb,fresh herbs,fresh basil,basil pot,parsley,coriander,cilantro,dill,chive,mint,fresh thyme,flowers,tulip," +
      "frukt,grønnsak,grønt,eple,epler,banan,pære,appelsin,klementin,sitron,drue,vannmelon,ananas,fersken,nektarin,plomme,aprikos,kirsebær,morell,bær,jordbær,blåbær,bringebær,bjørnebær,rips,solbær,granateple,fiken,pasjonsfrukt," +
      "potet,søtpotet,gulrot,gulrøtter,løk,rødløk,vårløk,sjalottløk,hvitløk,purre,purreløk,tomat,cherrytomat,agurk,slangeagurk,paprika,salat,isbergsalat,ruccola,ruccula,spinat,grønnkål,kål,hodekål,rødkål,brokkoli,blomkål,rosenkål,stangselleri,selleri,sellerirot,pastinakk,kålrot,nepe,rødbet,rødbete,rødbeter,reddik,fennikel,asparges,sopp,champignon,sjampinjong,sukkererter,ingefær,urter,persille,koriander,gressløk,mynte,fersk basilikum,basilikumplante,blomster,tulipan",
    bread: "bread,loaf,loaves,baguette,roll,bread roll,bun,burger bun,hot dog bun,bagel,croissant,pita,pita bread,naan,flatbread,tortilla,wrap,taco shell,crispbread,cracker bread,toast,muffin,scone,crumpet,cinnamon bun," +
      "brød,loff,rundstykke,boller,bolle,kanelbolle,skolebrød,skolebolle,hamburgerbrød,pølsebrød,lompe,lefse,potetlefse,knekkebrød,flatbrød,tacoskjell,tortillalefse,naanbrød,pitabrød,polarbrød,horn,wienerbrød,rugbrød",
    meat: "meat,beef,minced beef,ground beef,mince,minced meat,steak,sirloin,pork,pork chop,chop,bacon,ham,sausage,hot dog,salami,chorizo,pepperoni,chicken,chicken breast,chicken thigh,chicken wing,drumstick,turkey,duck,lamb,meatball,burger,hamburger,liver pate,pate,ribs,roast,cold cuts,veal,stewing steak," +
      "kjøtt,kjøttdeig,karbonadedeig,deig kjøtt,biff,oksekjøtt,storfe,svinekjøtt,svin,svinekotelett,kotelett,ribbe,pinnekjøtt,skinke,nuggets,kyllingnuggets,andebryst,kokt skinke,pølse,wienerpølse,grillpølse,spekepølse,spekeskinke,spekemat,kylling,kyllingfilet,kyllinglår,kyllingvinge,kalkun,lam,lammekjøtt,fårikålkjøtt,fårikål,kjøttkake,kjøttbolle,karbonade,kjøttpålegg,leverpostei,medister,medisterdeig,indrefilet,ytrefilet,entrecote,pulled pork,grytekjøtt,bacon i terninger,servelat",
    fish: "fish,salmon,smoked salmon,cod,haddock,trout,tuna steak,prawn,shrimp,crab,mussel,squid,herring,mackerel,fish cake,fish finger,seafood,scampi," +
      "fisk,laks,røkelaks,laksefilet,torsk,torskefilet,sei,seifilet,hyse,ørret,sild,reker,reke,krabbe,blåskjell,scampi,fiskekake,fiskebolle,fiskepudding,fiskepinne,klippfisk,lutefisk,kaviar fersk,skalldyr",
    dairy: "milk,oat milk,soy milk,almond milk,skimmed milk,cream,whipping cream,double cream,single cream,sour cream,creme fraiche,crème fraîche,yoghurt,yogurt,greek yoghurt,butter,margarine,cheese,cream cheese,cottage cheese,cheddar,mozzarella,parmesan,feta,halloumi,brie,ricotta,mascarpone,quark,skyr,egg,custard,pudding,buttermilk,kefir,tofu,yeast fresh," +
      "melk,lettmelk,helmelk,skummetmelk,havremelk,havredrikk,soyamelk,mandelmelk,sjokolademelk,kulturmelk,surmelk,fløte,kremfløte,matfløte,rømme,lettrømme,seterrømme,yoghurt naturell,smør,meierismør,ost,gulost,hvitost,brunost,norvegia,jarlsberg,fetaost,smøreost,kremost,revet ost,parmesanost,blåmuggost,kvarg,kesam,cottage,vaniljesaus fersk,vaniljekrem",
    frozen: "frozen,ice cream,ice lolly,lollies,ice cube,ice,frozen pea,frozen berries,frozen vegetables,frozen pizza,pizza,grandiosa,chips oven,oven chips,fries,french fries,puff pastry,sorbet,peas," +
      "frossen,frosne,fryst,fryste,frysevarer,is,iskrem,saftis,isbiter,isterninger,erter,pommes frites,frossenpizza,wok,wokblanding,wokgrønnsaker,butterdeig,vårrull",
    dry: "pasta,spaghetti,macaroni,penne,fusilli,tagliatelle,lasagne,lasagne sheet,noodle,rice,basmati,risotto rice,couscous,quinoa,bulgur,lentil,red lentil,dried beans,flour,plain flour,wheat flour,bread flour,corn flour,cornflour,cornstarch,sugar,brown sugar,icing sugar,baking powder,baking soda,bicarbonate,yeast,dry yeast,vanilla sugar,vanilla,vanilla essence,cocoa,cooking chocolate,baking chocolate,breadcrumbs,gelatine,food colouring,sprinkles,marzipan,cake mix,pancake mix,syrup,golden syrup,raisin,desiccated coconut,almond flour,stock cube," +
      "makaroni,lasagneplater,nudler,ris,basmatiris,jasminris,grøtris,risottoris,linser,mel,hvetemel,sammalt hvete,sammalt,rugmel,maismel,maisenna,potetmel,sukker,brunt sukker,melis,bakepulver,natron,gjær,tørrgjær,fersk gjær,vaniljesukker,vaniljestang,kakao,kokesjokolade,griljermel,strøbrød,gelatin,konditorfarge,kakestrøssel,strøssel,marsipan,kakemiks,pannekakemiks,sirup,rosin,rosiner,kokosmasse,mandelmel,mandler hakkede,semulegryn",
    cans: "tin,tinned tomatoes,chopped tomatoes,canned tomatoes,crushed tomatoes,tomato puree,tomato paste,passata,pasta sauce,pesto,ketchup,mustard,mayonnaise,mayo,sauce,soy sauce,tomato sauce,taco sauce,salsa,gravy,curry paste,coconut milk,coconut cream,baked beans,beans,kidney beans,black beans,white beans,butter beans,chickpea,sweetcorn,corn,tuna,sardine,olive,gherkin,pickle,capers,sun dried tomatoes,soup,stock,broth,hummus,houmous,dressing,salad dressing,dip,guacamole,taco kit,taco," +
      "hermetikk,hermetiske tomater,hakkede tomater,knuste tomater,tomatpuré,tomatpure,tomatsaus,pastasaus,sennep,majones,remulade,saus,brun saus,soyasaus,tacosaus,bearnaise,karripaste,kokosmelk,kokosfløte,tomatbønner,bønner,kidneybønner,svarte bønner,hvite bønner,kikert,kikerter,mais,maiskorn,tunfisk,makrell i tomat,oliven,sylteagurk,kapers,soltørkede tomater,suppe,tomatsuppe,buljong,buljongterning,kraft,fond,rødkål på glass,rømmedressing",
    spices: "salt,sea salt,pepper,black pepper,spice,cinnamon,cardamom,cumin,curry,curry powder,turmeric,paprika powder,smoked paprika,oregano,basil,thyme,rosemary,bay leaf,bay leaves,nutmeg,cloves,garlic powder,taco spice,taco seasoning,seasoning,olive oil,oil,sunflower oil,rapeseed oil,sesame oil,coconut oil,vinegar,balsamic,balsamic vinegar,chilli flakes," +
      "havsalt,sort pepper,krydder,kanel,kardemomme,spisskummen,karri,gurkemeie,paprikapulver,basilikum,timian,rosmarin,laurbærblad,muskat,nellik,tacokrydder,grillkrydder,pizzakrydder,hvitløkspulver,olivenolje,olje,matolje,rapsolje,solsikkeolje,sesamolje,kokosolje,eddik,balsamicoeddik,balsamico",
    breakfast: "cereal,cornflakes,oats,rolled oats,porridge,porridge oats,muesli,granola,jam,strawberry jam,marmalade,honey,peanut butter,chocolate spread,nutella,seeds,sunflower seeds,flax seeds,maple syrup," +
      "frokostblanding,havregryn,havre,havregrøt,müsli,mysli,syltetøy,jordbærsyltetøy,bringebærsyltetøy,honning,peanøttsmør,sjokoladepålegg,nugatti,pålegg,kaviar,makrell,prim,frø,solsikkekjerner,linfrø,gresskarkjerner,sunda,banos",
    snacks: "crisps,chips,potato chips,popcorn,sweets,candy,chocolate,milk chocolate,dark chocolate,biscuit,cookie,cracker,cake,nuts,peanut,cashew,almond,walnut,pretzel,chewing gum,gum,liquorice,marshmallow,snack,tortilla chips,nachos,rice cake,gingerbread,christmas sweets," +
      "potetgull,godteri,smågodt,lørdagsgodt,sjokolade,melkesjokolade,kjeks,kake,småkaker,nøtter,peanøtter,cashewnøtter,mandel,mandler,valnøtter,saltstenger,tyggegummi,lakris,seigmenn,tortillachips,riskaker,pepperkaker,pepperkake,kvikk lunsj",
    drinks: "drink,water,sparkling water,mineral water,juice,orange juice,apple juice,squash drink,cordial,soda,cola,coke,coca cola,pepsi,pepsi max,fanta,sprite,lemonade,beer,wine,red wine,white wine,cider,coffee,ground coffee,filter coffee,coffee beans,tea,green tea,tea bags,hot chocolate,smoothie,tonic,energy drink," +
      "drikke,vann,farris,mineralvann,brus,jus,appelsinjuice,eplejuice,eplemost,saft,solo,øl,vin,rødvin,hvitvin,kaffe,filterkaffe,kaffebønner,kaffekapsler,te,grønn te,tesposer,kakaodrikk,rett i koppen,iste,gløgg,julebrus",
    baby: "nappy,nappies,diaper,baby food,baby wipes,wet wipes,formula,baby milk,baby porridge,dummy," + "bleie,bleier,babymat,barnemat,våtservietter,morsmelkerstatning,barnegrøt,babygrøt,smokk",
    care: "shampoo,conditioner,soap,hand soap,shower gel,toothpaste,toothbrush,toothbrushes,floss,dental floss,mouthwash,deodorant,razor,shaving foam,sun cream,suncream,sunscreen,lotion,hand cream,lip balm,cotton buds,cotton wool,plaster,painkillers,paracetamol,ibuprofen,vitamins,vitamin d,cod liver oil,tampon,sanitary towel,pads,contact lens solution,nose spray," +
      "sjampo,balsam,såpe,håndsåpe,dusjsåpe,tannkrem,tannbørste,tanntråd,munnskyll,barberhøvel,barberskum,solkrem,krem,håndkrem,leppepomade,q-tips,bomull,plaster,paracet,ibux,vitaminer,tran,bind,tamponger,linsevæske,nesespray",
    home: "toilet paper,toilet roll,loo roll,kitchen roll,kitchen paper,paper towel,napkin,tissues,washing up liquid,dish soap,dishwasher tablet,dishwasher salt,washing powder,laundry detergent,detergent,fabric softener,bleach,cleaner,cleaning spray,sponge,cloth,dishcloth,bin bag,bin liner,rubbish bag,freezer bag,sandwich bag,cling film,foil,tin foil,baking paper,baking parchment,greaseproof paper,candle,tealight,matches,battery,batteries,light bulb,bulb,lunch box,wrapping paper,tape,glue,charcoal,firelighters,paper plates," +
      "dopapir,toalettpapir,tørkepapir,kjøkkenrull,serviett,servietter,lommetørkle,oppvaskmiddel,zalo,oppvasktabletter,maskinoppvask,oppvasksalt,vaskepulver,vaskemiddel,tøyvask,skyllemiddel,klorin,grønnsåpe,rengjøring,svamp,oppvaskbørste,klut,kluter,søppelpose,søppelposer,avfallspose,bossposer,fryseposer,brødposer,matpapir,plastfolie,aluminiumsfolie,folie,bakepapir,stearinlys,telys,lys,kubbelys,fyrstikker,batteri,batterier,lyspære,matboks,gavepapir,teip,lim,grillkull,tennbriketter,opptenning,ved,papptallerkener",
    pets: "cat food,dog food,cat litter,cat treats,dog treats,bird seed,fish food,pet food,hay,dog bags," + "kattemat,hundemat,kattesand,hundegodbit,kattegodbit,fuglemat,fiskefôr,fôr,høy,hundeposer,bæsjeposer"
  };
  var FROZEN = /^(frozen|frosne|frossen|frosset|fryste?)( |$)/;
  /* What stands before the thing itself: 2 x 500 g, 3 pk, 1/2 l, a tin of */
  var AMOUNT = /^((ca\.?|about|\d+([.,\/]\d+)?|[¼½¾⅓⅔]|[-–x×]|a|an|en|et|ei|noen|some|litt|kg|kilo|g|gram|hg|mg|l|dl|cl|ml|litre|liter|litres|liters|lb|lbs|oz|pint|pints|pk|pkt|pack|packs|packet|packets|pakke|pakker|pose|poser|bag|bags|boks|bokser|can|cans|tin|tins|jar|jars|glass|flaske|flasker|bottle|bottles|kartong|kartonger|carton|cartons|stk|pcs|bunt|bunter|bunch|ss|ts|tbsp|tsp|cup|cups|fedd|klype|pinch|never|handful|beger|tub|tube|rull|ruller|roll|rolls|of|med)( |$))+/;
  var CUT = /[,(;:]| - | – |\*| (for|til|to|without|uten|eller|or|and|og|with|med|if|hvis|fra|from|ca\.?|about) /;

  function clean(text) {
    var s = (" " + String(text || "").slice(0, 120).toLowerCase() + " ").replace(/([a-z]{3})-(?=[a-z])/g, "$1 ").replace(/\s+/g, " ").replace(/(\d)([a-zæøå])/g, "$1 $2").trim(), cut, bare;
    bare = s.replace(AMOUNT, "") || s;
    cut = (bare + " ").search(CUT);
    if (cut > 0) bare = bare.slice(0, cut);
    return bare.replace(/[.!?"”“]/g, "").replace(/( |^)\d+([.,\/]\d+)?( ?(%|kg|g|l|dl|cl|ml|stk|pk|x|w))?(?= |$)/g, " ").replace(/\s+/g, " ").trim();
  }

  /* The word as it stands, then without its ending. */
  function forms(w) {
    var out = [w], m;
    if ((m = /^(.{2,})ies$/.exec(w))) out.push(m[1] + "y");
    if (/(ches|shes|sses|xes|oes)$/.test(w)) out.push(w.slice(0, -2));
    if (/.{2,}[^s]s$/.test(w)) out.push(w.slice(0, -1));
    if ((m = /^(.{3,}?)(ene|er|en|et|ne|r|n|a|e)$/.exec(w))) { out.push(m[1]); out.push(m[1] + "e"); }
    return out;
  }
  function table(words) {
    var t = {}, k;
    for (k in words) words[k].split(",").forEach(function (w) { if (!t.hasOwnProperty(w)) t[w] = k; });
    return t;
  }
  function look(t, phrase) {
    var f = forms(phrase), i;
    for (i = 0; i < f.length; i++) if (t.hasOwnProperty(f[i])) return t[f[i]];
    return "";
  }
  /* A Norwegian compound: its end says what it is. */
  function tail(t, w) {
    var i, hit;
    for (i = 2; i <= w.length - 3; i++) {
      if (t.hasOwnProperty(w.slice(i))) return t[w.slice(i)];
      if (w.length - i > 5 && (hit = look(t, w.slice(i)))) return hit; // a short word with an ending is too often another word
    }
    return "";
  }
  function find(t, s) {
    var w = s.split(" "), end, from, hit;
    if (!s) return "";
    for (end = w.length; end > 0; end--) {
      for (from = Math.max(0, end - 4); from < end; from++) if ((hit = look(t, w.slice(from, end).join(" ")))) return hit;
      if ((hit = tail(t, w[end - 1]))) return hit;
    }
    return "";
  }
  var shelves = table(WORDS);
  function of(text) {
    var s = clean(text);
    if (FROZEN.test(s)) return "frozen";
    return find(shelves, s);
  }

  // ---- chores: a picture for those who cannot read yet ----

  var PICTURES = {
    bed: "bed,make the bed,re opp,seng,senga,sengen,pyjamas,sleep,legge seg",
    pet: "cat,dog,pet,rabbit,hamster,guinea pig,walk the dog,litter,cat litter,katt,katta,hund,hunden,kanin,marsvin,lufte,gå tur med hunden,mate,fisken,akvarium,fish tank,horse,hest",
    dishes: "dishwasher,dishes,wash up,washing up,cups,oppvask,oppvaskmaskin,oppvaskmaskinen,tallerkener,kopper",
    table: "table,set the table,clear the table,lay the table,dekke bordet,dekke på,dekk på,rydde av,bordet,bord,plates",
    plant: "plant,plants,flower,garden,water the plants,blomster,blomstene,planter,vanne,hagen,hage,lawn,plenen,weeds",
    broom: "vacuum,hoover,sweep,mop,floor,clean the bathroom,bathroom,clean,støvsuge,støvsug,koste,feie,vaske gulv,gulv,gulvet,vaske badet,badet,bad,vask,vaske,dust,tørke støv",
    teeth: "teeth,brush teeth,brush your teeth,tooth,tannpuss,pusse tenner,tenner,tennene,puss",
    book: "homework,read,reading,book,practise,practice,spelling,maths,study,lekser,lekse,lese,bok,øve,gjøre lekser,ukelekse",
    music: "piano,violin,guitar,instrument,drums,trumpet,practise piano,practice piano,øve piano,fiolin,gitar,korps,trommer",
    clothes: "clothes,laundry,get dressed,dressed,wardrobe,fold,socks,klær,klesvask,kle på seg,kle på,skittentøy,skittentøyet,brette,sokker,vaske klær,henge opp klær,clean clothes",
    bin: "bin,bins,rubbish,trash,garbage,recycling,bottles,compost,søppel,søpla,søppelet,søppeldunk,papp,flasker,pant,boss,bosset,avfall",
    toys: "toys,tidy,tidy up,room,bedroom,tidy your room,lego,leker,rydde,rydd,rydde rommet,rom,rommet,rydde leker",
    bag: "bag,school bag,backpack,pack,pack your bag,lunch box,gym bag,sekk,sekken,skolesekk,skolesekken,pakke sekken,pakk,matpakke,matboks,gymbag,gymtøy",
    shower: "shower,bath,wash hands,wash your hair,hair,dusj,dusje,vaske hender,vaske håret,hår,badekar,bade",
    food: "cook,dinner,breakfast,make dinner,cooking,bake,lage middag,middag,frokost,lage mat,bake kake,help with dinner",
    snow: "snow,shovel,clear the snow,snø,måke,måke snø,måking,sand",
    post: "post,mail,letters,posten,postkassa,postkassen,hente posten"
  };
  var pictures = table(PICTURES);
  function picture(text) {
    var s = String(text || "").slice(0, 120).toLowerCase().replace(/[.!?,:;()"]/g, " ").replace(/\s+/g, " ").trim(), w = s.split(" "), n, i, hit, best;
    for (n = Math.min(4, w.length); n > 0; n--) for (i = 0; i + n <= w.length; i++) { // the longest known phrase, wherever it stands
      hit = look(pictures, w.slice(i, i + n).join(" "));
      if (hit) return hit;
    }
    for (i = w.length - 1; i >= 0; i--) if (w[i].length > 5 && (best = tail(pictures, w[i]))) return best;
    return "";
  }

  var api = { order: ORDER, names: NAMES, of: of, clean: clean, picture: picture, pictures: Object.keys(PICTURES) };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Shelves = api;
})(this);
