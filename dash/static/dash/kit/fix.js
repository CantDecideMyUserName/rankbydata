(() => {
  const { sapi, lastFull } = K,
    TAG = "From Opportunities: ",
    iso = (d) => d.toLocaleDateString("sv-SE"),
    plus = (s, n) => {
      const d = new Date(s + "T12:00");
      d.setDate(d.getDate() + n);
      return iso(d);
    },
    gap = (a, b) => Math.round((new Date(b + "T12:00") - new Date(a + "T12:00")) / 864e5);
  // kind keeps shared queries apart
  const sign = (it) => TAG + it.kind + ": " + it.key,
    isMine = (it) => (n) => n.description === sign(it),
    taskOf = (n) => {
      const m = /^(\w+): ([^]*)$/.exec(n.description.slice(TAG.length));
      return { kind: m[1], key: m[2] };
    };
  const notes = async () =>
      (await sapi("notes/", {}, { state: false })).items.filter((n) => n.description.startsWith(TAG)),
    drop = (n) => sapi("notes/" + n.id + "/", {}, { method: "DELETE", state: false });
  const setNote = (it, n, date) =>
    n
      ? sapi(
          "notes/" + n.id + "/",
          {},
          {
            method: "PATCH",
            body: Object.assign({ date }, n.end_date && n.end_date <= date ? { end_date: null } : {}),
            state: false,
          },
        )
      : sapi(
          "notes/",
          {},
          {
            body: Object.assign(
              { date, title: it.title.slice(0, 200), description: sign(it) },
              it.page ? { scope: "pages", pages: [it.page.key] } : {},
            ),
            state: false,
          },
        );
  // note keeps the finish date
  async function done(it) {
    const r = await sapi(
        "opps/action/items/",
        {},
        { body: { kind: it.kind, key: it.key, status: "done" }, state: false },
      ),
      o = Object.assign({}, it, r.item),
      date = iso(new Date());
    try {
      const n = (await notes()).find(isMine(it));
      if (!n || n.date !== date) await setNote(it, n, date);
    } catch (e) {
      o.noteError = e.message;
    }
    return o;
  }
  async function undo(it) {
    await sapi("opps/action/items/" + it.id + "/", {}, { method: "DELETE", state: false });
    for (const n of (await notes()).filter(isMine(it))) await drop(n);
  }
  let first;
  const earliest = () =>
    (first =
      first ||
      sapi("meta/", {}, { state: false }).then(
        (m) => m.earliest || "",
        () => {
          first = null;
          return "";
        },
      ));
  // whole weeks, same length both sides
  async function result(it, date, through) {
    const n = Math.min(28, 7 * Math.floor(gap(date, lastFull(through)) / 7));
    if (n < 7) return { state: "waiting", ready: plus(date, 10), days: 0 };
    const [c, e] = await Promise.all([
        sapi(
          "chart/",
          {
            f: it.filter,
            range: "custom",
            start: plus(date, 1),
            end: plus(date, n),
            cmp: "custom",
            cstart: plus(date, 1 - n),
            cend: date,
          },
          { state: false },
        ),
        earliest(),
      ]),
      a = c.totals.prev,
      b = c.totals.cur;
    return {
      state: a && a.impressions && plus(date, 1 - n) >= e ? (n < 28 ? "partial" : "complete") : "no_before",
      days: n,
      before: a,
      after: b,
      chart: c,
    };
  }
  window.FIX = { done, undo, result, notes, setNote, isMine, taskOf, TAG };
})();
