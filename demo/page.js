{
  const $ = (id) => document.getElementById(id), esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const SCREENS = {
    wall: ["Wall", 1280, 800, "Tap an event to change it, or hold it and drag it to another day. Swipe for the next week. Arrow keys work too."],
    phone: ["Phone", 390, 760, "Everything can be done here, so the wall needs no touch."],
    tv: ["TV", 1280, 720, "Click it once, then use the arrow keys as a remote: left and right for days, up and down for events, Enter to open."],
    eink: ["E-ink", 800, 1060, "Today and the week in black and white, and always when it was made. Nothing to touch."]
  };
  const stage = $("stage"), frames = {}, small = matchMedia("(max-width:700px)");
  let now = location.hash.slice(1) in SCREENS ? location.hash.slice(1) : small.matches ? "phone" : "wall";

  function device(k) {
    if (frames[k]) return frames[k];
    const [name, w, h] = SCREENS[k], dev = document.createElement("div"), clip = document.createElement("div"), f = document.createElement("iframe");
    dev.className = "dev " + k;
    clip.className = "clip";
    f.src = k + ".html";
    f.title = name + " screen";
    f.width = w;
    f.height = h;
    clip.append(f);
    dev.append(clip);
    stage.append(dev);
    return (frames[k] = { dev, clip, f, w, h });
  }
  function size(d, room) {
    const k = Math.min(1, room / d.w);
    d.clip.style.width = d.w * k + "px";
    d.clip.style.height = d.h * k + "px";
    d.f.style.transform = k < 1 ? `scale(${k})` : "";
  }
  function draw() {
    const W = document.documentElement.clientWidth, both = now === "wall" && W >= 1180;
    document.querySelector(".tabs").innerHTML = Object.keys(SCREENS).map((k) => `<button role="tab" id="t-${k}" aria-selected="${k === now}">${k === "wall" && W >= 1180 ? "Wall and phone" : SCREENS[k][0]}</button>`).join("") + '<button id="reset">Start over</button>';
    device(now);
    if (both) device("phone");
    for (const k in frames) frames[k].dev.style.display = k === now || (both && k === "phone") ? "" : "none";
    const pad = W < 700 ? 40 : 100, d = frames[now];
    if (now === "phone") { d.w = Math.min(430, Math.max(320, W - 44)); d.f.width = d.w; size(d, d.w); }
    else size(d, Math.min(now === "eink" ? 520 : 1280, both ? W - 390 * 0.82 - 150 : W - pad));
    if (both) { frames.phone.w = 390; frames.phone.f.width = 390; size(frames.phone, 390 * 0.82); }
    $("hint").textContent = SCREENS[now][3];
    for (const k in SCREENS) $("t-" + k).onclick = () => { now = k; draw(); };
    $("reset").onclick = () => Pretend.reset();
  }
  draw();
  addEventListener("resize", draw);
  addEventListener("message", (e) => {
    const d = e.data, from = Object.values(frames).find((x) => x.f.contentWindow === e.source);
    if (!from || !d || !d.family) return;
    Pretend.request(d.method, d.path, d.body, (status, json) => from.f.contentWindow.postMessage({ family: d.family, status, json: json && JSON.parse(JSON.stringify(json)) }, "*"));
  });

  // ---- reading a photo, in this browser: the same Tesseract the home server runs ----
  let worker, urls = {};
  const load = (src) => new Promise((ok, no) => { const s = document.createElement("script"); s.src = src; s.onload = ok; s.onerror = () => no(new Error("could not load " + src)); document.head.append(s); });
  async function reader() {
    await load("ocr/tesseract.min.js");
    const at = (f) => new URL(f, document.baseURI).href;
    return Tesseract.createWorker(["nor", "eng"], 1, { workerPath: at("ocr/worker.js"), corePath: at("ocr/core.js"), langPath: at("ocr"), workerBlobURL: false, cacheMethod: "none" });
  }
  Pretend.readPhoto = async (blob, done) => {
    try {
      worker = worker || reader();
      const r = await (await worker).recognize(blob, {}, { text: true });
      done(200, { text: r.data.text, lines: [] });
    } catch (err) {
      worker = null;
      console.error(err);
      done(500, { detail: "This browser could not start the reader. Paste the text of the note instead." });
    }
  };
  function show(blob) {
    if (now === "tv" || now === "eink") { now = small.matches ? "phone" : "wall"; draw(); }
    stage.scrollIntoView({ block: "center" });
    frames[now].f.contentWindow.postMessage({ note: blob }, "*");
  }
  $("own").onclick = () => $("ownfile").click();
  $("ownfile").onchange = (e) => { if (e.target.files[0]) show(e.target.files[0]); e.target.value = ""; };
  $("papers").innerHTML = [["note-nb.jpg", "In Norwegian"], ["note-en.jpg", "In English"]].map(([f, t]) => `<button data-f="${f}"><img src="${f}" alt="An invented school note"><span>${t}</span></button>`).join("");
  document.querySelectorAll("[data-f]").forEach((b) => (b.onclick = async () => show(await (await fetch(b.dataset.f)).blob())));

  $("need").innerHTML = STATUS.need.map(([a, b]) => `<li><strong>${esc(a)}</strong>${esc(b)}</li>`).join("");
  $("checks").innerHTML = STATUS.checks.map(([a, ok, b]) => `<li><strong>${esc(a)}</strong><em class="${ok ? "" : "no"}">${ok ? "Passed" : "Not yet"}</em> ${esc(b)}</li>`).join("");
  $("pretend").innerHTML = STATUS.pretend.map(([a, b]) => `<li><strong>${esc(a)}</strong>${esc(b)}</li>`).join("");
  $("next").innerHTML = STATUS.next.map((a) => `<li>${esc(a)}</li>`).join("");
  $("foot").textContent = STATUS.updated;
}
