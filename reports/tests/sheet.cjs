// runs sheet.js outside a browser
const fs = require("fs"),
  vm = require("vm");
const [file, input] = process.argv.slice(2),
  D = JSON.parse(input),
  out = [];
const box = {
  K: { toast() {} },
  document: { createElement: () => ({ click() {} }), addEventListener() {} },
  URL: { createObjectURL: (b) => out.push(b), revokeObjectURL() {} },
  setTimeout() {},
  fetch: async () => ({ ok: true, headers: new Headers({ "Content-Disposition": 'attachment; filename="a-b.csv"' }), text: async () => D.csv }),
  Blob, TextEncoder, Response, CompressionStream, console,
};
box.window = box;
vm.createContext(box);
vm.runInContext(fs.readFileSync(file, "utf8"), box);
(async () => {
  await (D.csv ? box.K.sheet.from("/x.csv") : box.K.sheet("x.csv", D.rows));
  process.stdout.write(Buffer.from(await out[0].arrayBuffer()).toString("base64"));
})();
