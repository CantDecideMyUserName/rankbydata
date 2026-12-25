// tables as real Excel files
(function () {
  const RISKY = /^[=+\-@\t\r\n＝＋－＠]/,
    NUMBER = /^-?(?:0|[1-9]\d{0,14})(?:\.\d+)?%?$/,
    DAY = /^\d{4}-\d\d-\d\d$/,
    TIME = /^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?Z$/,
    MOST = 32000;
  const none = (v) => v == null || v === "",
    x = (v) =>
      String(v)
        .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ufffe\uffff]/g, "")
        .replace(/[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g, "")
        .replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // styles, in the order of styles.xml
  const S = { text: 0, head: 1, day: 2, whole: 3, part: 4, percent: 5, risky: 6, time: 7, cents: 8 };
  function kind(name, L, first) {
    const V = L.filter((v) => !none(v));
    if (!V.length) return "text";
    if (V.every((v) => DAY.test(v))) return "day";
    if (V.every((v) => TIME.test(v))) return "time";
    if (V.some((v) => typeof v === "boolean")) return "text";
    const raw = V.every((v) => typeof v === "number" && isFinite(v));
    // a search can be a number
    if (!raw && (first || !V.every((v) => (typeof v === "number" ? isFinite(v) : NUMBER.test(v))))) return "text";
    if (V.some((v) => /%$/.test(v))) return "percent";
    if (/(^|[\s_])(ctr|rate|share|good|middling|slow)([\s_]|$)/i.test(name) && V.every((v) => Math.abs(v) <= 1)) return "percent";
    if (/position/i.test(name)) return "part";
    if (V.every((v) => Number.isInteger(+v))) return "whole";
    return V.every((v) => /^-?\d+(\.\d)?$/.test(v)) ? "part" : "cents";
  }
  const at = (c) => (c > 25 ? String.fromCharCode(64 + Math.floor(c / 26)) : "") + String.fromCharCode(65 + (c % 26));
  function cell(ref, k, v) {
    if (none(v)) return "";
    if (k === "day") return `<c r="${ref}" s="${S.day}"><v>${Math.round(Date.parse(`${v}T00:00Z`) / 864e5) + 25569}</v></c>`;
    if (k === "time") return `<c r="${ref}" s="${S.time}"><v>${Date.parse(v) / 864e5 + 25569}</v></c>`;
    if (k === "text" || k === "head") {
      const t = String(v).slice(0, MOST),
        s = k === "head" ? S.head : RISKY.test(t) ? S.risky : S.text;
      return `<c r="${ref}" s="${s}" t="inlineStr"><is><t xml:space="preserve">${x(t)}</t></is></c>`;
    }
    const n = /%$/.test(v) ? +(parseFloat(v) / 100).toFixed(8) : +v;
    return isFinite(n) ? `<c r="${ref}" s="${S[k]}"><v>${n}</v></c>` : "";
  }
  function page(rows) {
    const [head, ...R] = rows,
      wide = head.map((h, c) => R.slice(0, 300).reduce((m, r) => Math.max(m, String(r[c] ?? "").length + 2), Math.max(12, String(h).length + 3))),
      kinds = head.map((h, c) => kind(String(h), R.map((r) => r[c]), !c)),
      end = `${at(head.length - 1)}${R.length + 1}`,
      line = (r, n, k) => `<row r="${n}">${r.map((v, c) => cell(`${at(c)}${n}`, k || kinds[c], v)).join("")}</row>`;
    const names = head.map((h, c) => (kinds[c] === "time" ? `${h} (UTC)` : h));
    return `<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>${wide
      .map((w, c) => `<col min="${c + 1}" max="${c + 1}" width="${Math.min(70, w)}" customWidth="1"/>`)
      .join("")}</cols><sheetData>${line(names, 1, "head")}${R.map((r, n) => line(r, n + 2)).join("")}</sheetData>${
      R.length ? `<autoFilter ref="A1:${end}"/>` : ""
    }</worksheet>`;
  }
  const STYLES = `<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><numFmts count="3"><numFmt numFmtId="164" formatCode="d\\ mmm\\ yyyy"/><numFmt numFmtId="165" formatCode="#,##0.0"/><numFmt numFmtId="166" formatCode="d\\ mmm\\ yyyy\\ hh:mm"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font><font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFECEDEF"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="9"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf fontId="1" fillId="2" applyFont="1" applyFill="1"/><xf numFmtId="164" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="left"/></xf><xf numFmtId="3" applyNumberFormat="1"/><xf numFmtId="165" applyNumberFormat="1"/><xf numFmtId="10" applyNumberFormat="1"/><xf quotePrefix="1"/><xf numFmtId="166" applyNumberFormat="1" applyAlignment="1"><alignment horizontal="left"/></xf><xf numFmtId="4" applyNumberFormat="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>`;
  const TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml",
    REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    PACK = "http://schemas.openxmlformats.org/package/2006";
  function files(rows) {
    const top = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
    return [
      [
        "[Content_Types].xml",
        `<Types xmlns="${PACK}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="${TYPE}.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="${TYPE}.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="${TYPE}.styles+xml"/></Types>`,
      ],
      ["_rels/.rels", `<Relationships xmlns="${PACK}/relationships"><Relationship Id="rId1" Type="${REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>`],
      [
        "xl/workbook.xml",
        `<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="${REL}"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>`,
      ],
      [
        "xl/_rels/workbook.xml.rels",
        `<Relationships xmlns="${PACK}/relationships"><Relationship Id="rId1" Type="${REL}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="${REL}/styles" Target="styles.xml"/></Relationships>`,
      ],
      ["xl/styles.xml", STYLES],
      ["xl/worksheets/sheet1.xml", page(rows)],
    ].map(([n, t]) => [n, new TextEncoder().encode(top + t)]);
  }
  const TABLE = Array.from({ length: 256 }, (_, n) => {
    for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
    return n >>> 0;
  });
  const crc = (b) => {
    let c = ~0;
    for (const v of b) c = TABLE[(c ^ v) & 255] ^ (c >>> 8);
    return ~c >>> 0;
  };
  async function pack(b) {
    if (!window.CompressionStream) return [0, b];
    try {
      const s = new Blob([b]).stream().pipeThrough(new CompressionStream("deflate-raw"));
      return [8, new Uint8Array(await new Response(s).arrayBuffer())];
    } catch (e) {
      return [0, b];
    }
  }
  const num = (...L) => {
    // [value, bytes] pairs, low byte first
    const out = [];
    L.forEach(([v, n]) => {
      for (let k = 0; k < n; k++) out.push(Math.floor(v / 256 ** k) % 256);
    });
    return new Uint8Array(out);
  };
  async function zip(L) {
    const body = [],
      list = [];
    let pos = 0;
    for (const [n, b] of L) {
      const name = new TextEncoder().encode(n),
        [how, data] = await pack(b),
        // 1 January 1980
        about = [[20, 2], [2048, 2], [how, 2], [0, 2], [33, 2], [crc(b), 4], [data.length, 4], [b.length, 4], [name.length, 2], [0, 2]],
        head = num([0x04034b50, 4], ...about);
      body.push(head, name, data);
      list.push(num([0x02014b50, 4], [20, 2], ...about, [0, 2], [0, 2], [0, 2], [0, 4], [pos, 4]), name);
      pos += head.length + name.length + data.length;
    }
    const size = list.reduce((n, b) => n + b.length, 0);
    return new Blob([...body, ...list, num([0x06054b50, 4], [0, 2], [0, 2], [L.length, 2], [L.length, 2], [size, 4], [pos, 4], [0, 2])], {
      type: `${TYPE}.sheet`,
    });
  }
  // text of a csv file, as rows
  function parse(text) {
    const rows = [[]];
    let v = "",
      quoted = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) {
        if (c !== '"') v += c;
        else if (text[i + 1] === '"') v += text[++i];
        else quoted = false;
      } else if (c === '"') quoted = true;
      else if (c === "," || c === "\n") {
        rows[rows.length - 1].push(v);
        v = "";
        if (c === "\n") rows.push([]);
      } else if (c !== "\r") v += c;
    }
    rows[rows.length - 1].push(v);
    if (rows[rows.length - 1].join("") === "") rows.pop();
    // the guard is for csv only
    return rows.map((r) => r.map((t) => (t[0] === "'" && RISKY.test(t.slice(1)) ? t.slice(1) : t)));
  }
  async function sheet(name, rows) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await zip(files(rows)));
    a.download = name.replace(/\.csv$/, "") + ".xlsx";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1e4);
  }
  // a csv address, saved as Excel
  sheet.from = async (address, head) => {
    const r = await fetch(address);
    if (!r.ok) throw new Error("Could not make the file. Try again.");
    const name = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "");
    const rows = parse(await r.text());
    if (head) rows[0] = head.split(",");
    await sheet(name ? name[1] : "table.csv", rows);
  };
  K.sheet = sheet;
  // data-sheet names the csv link
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-sheet]");
    if (!b || b.disabled) return;
    b.disabled = true;
    try {
      const a = document.getElementById(b.dataset.sheet);
      await sheet.from(a.href, a.dataset.head);
    } catch (x) {
      K.toast(x.message, 1);
    }
    b.disabled = false;
  });
})();
