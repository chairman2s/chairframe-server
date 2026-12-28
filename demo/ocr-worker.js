/* Tesseract's worker, with the two languages as scripts: a page may load its own scripts, but not every kind of file. */
self.fetch = (url) => {
  const lang = /(nor|eng)\.traineddata/.exec(url)[1];
  importScripts(lang + ".js");
  const data = Uint8Array.from(atob(OCR[lang]), (c) => c.charCodeAt(0));
  delete OCR[lang];
  return Promise.resolve(new Response(data));
};
importScripts("worker.min.js");
