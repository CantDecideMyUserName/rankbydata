(function () {
  const { $, esc, num, day, ico, sapi, dialog, skel, empty, toast } = K;
  const { KINDS, say, send, undoToast, bad } = window.TRULES;
  const ASK = {
      clusters: ["Topics", "Groups of queries about one thing"],
      groups: ["Sections", "Groups of pages of one kind"],
      priorities: ["Stars", "Which topics and sections matter most"],
      brand: ["Brand words", "Your name and the ways people type it"],
      full: ["Everything", "Topics, sections, brand words and a summary of the site"],
      summary: ["Summary", "A short text about the site"],
    },
    PARTS = [
      ["clusters", KINDS.topics, "Topics"],
      ["groups", KINDS.sections, "Sections"],
    ],
    WAIT = 2500;
  let st = null,
    run = null,
    picks = null,
    changed = () => {};
  // closed cards stay closed
  const KEY = `rd-ai-${K.site}`,
    shut = (id) => {
      try {
        if (id != null) localStorage.setItem(KEY, id);
        return +localStorage.getItem(KEY);
      } catch (e) {
        return 0;
      }
    };
  const live = (r) => !!r && ["queued", "running"].includes(r.status),
    stars = (r) => r.kind === "priorities",
    fresh = (r, x) => (stars(r) ? x.priority !== x.current : !x.exists && x.matches > 0),
    when = (iso) => day(iso.slice(0, 10)),
    one = (n, a) => `${num(n)} ${a[n === 1 ? 0 : 1]}`,
    get = (path) => sapi(`ai/${path}`, {}, { state: false });
  const first = (r) => {
    const o = r.output || {},
      b = o.brand || {},
      part = (k) => new Set((o[k] || []).map((x, i) => (fresh(r, x) ? i : -1)).filter((i) => i >= 0));
    return {
      summary: !!o.summary,
      regex: !!b.regex && !b.keep_regex,
      brand: new Set((b.keywords || []).map((w, i) => ((b.have || []).includes(w) ? -1 : i)).filter((i) => i >= 0)),
      clusters: part("clusters"),
      groups: part("groups"),
    };
  };
  const count = (p) => (p ? +p.summary + +p.regex + p.brand.size + p.clusters.size + p.groups.size : 0);
  const pick = (r) => {
    run = r;
    picks = r && r.status === "done" && !r.applied ? first(r) : null;
  };

  async function load() {
    st = await get("");
    const r = st.runs.find((x) => !x.quick);
    if (!r) return pick(null);
    if (!run || run.id !== r.id || live(run)) pick((await get(`runs/${r.id}/`)).run);
    if (live(run)) poll(run.id);
  }
  // open when there is something to do
  const wanted = () => !!run && (run.shown || shut() !== run.id) && (live(run) || run.status === "failed" || count(picks) > 0 || run.shown);

  let asked = 0;
  async function poll(id) {
    if (asked === id) return;
    asked = id;
    for (;;) {
      await new Promise((ok) => setTimeout(ok, WAIT));
      let r;
      try {
        r = (await get(`runs/${id}/`)).run;
      } catch (e) {
        continue;
      }
      if (live(r)) continue;
      asked = 0;
      pick(r);
      run.shown = 1;
      return changed(1);
    }
  }

  const box = (k, i, on, no, label) =>
    `<input type="checkbox" data-k="${k}" data-i="${i}"${on ? " checked" : ""}${no ? " disabled" : ""} aria-label="Pick ${esc(label)}">`;
  function rows(k, P, title) {
    const L = (run.output || {})[k] || [];
    if (!L.length) return "";
    return `<section class="ai0"><h4><label><input type="checkbox" data-all="${k}" aria-label="Pick all">${title}</label><small>${num(L.length)}</small></h4><ul>${L.map((x, i) => {
      const no = !fresh(run, x),
        note = stars(run)
          ? no
            ? "No change"
            : x.priority
              ? "Add star"
              : "Remove star"
          : x.exists
            ? "Already added"
            : one(x.matches, P.u);
      return `<li class="${no ? "off" : ""}"><label>${box(k, i, picks[k].has(i), no, x.name)}<span class="t n1">${esc(x.name)}</span>${x.priority && !stars(run) ? `<span class="s1" data-tip="Comes with a star">${ico("star")}</span>` : ""}</label><small class="t" title="${esc(say(x.rules, P.f))}">${esc(say(x.rules, P.f))}</small><span class="v">${note}</span></li>`;
    }).join("")}</ul></section>`;
  }
  function brand() {
    const o = run.output || {},
      b = o.brand;
    return `${
      b && (b.keywords.length || b.regex)
        ? `<section class="ai0"><h4>Brand words<small>${one(b.matches, KINDS.topics.u)}</small></h4><div class="aw">${b.keywords
            .map((w, i) => {
              const no = (b.have || []).includes(w);
              return `<label class="${no ? "off" : ""}">${box("brand", i, picks.brand.has(i), no, w)}${esc(w)}</label>`;
            })
            .join("")}${b.regex && !b.keep_regex ? `<label>${box("regex", 0, picks.regex, 0, "the pattern")}Pattern ${esc(b.regex)}</label>` : ""}</div></section>`
        : ""
    }${o.summary ? `<section class="ai0"><h4>Summary of the site</h4><label class="as0">${box("summary", 0, picks.summary, 0, "the summary")}<span>${esc(o.summary)}</span></label></section>` : ""}`;
  }
  function left() {
    const o = run.output || {},
      L = []
        .concat(o.partial ? "The answer was cut short" : [])
        .concat((o.missing || []).map((m) => m.error))
        .concat((o.dropped || []).map((q) => (q.name ? `${q.name}: ${q.reason}` : q.reason)));
    return L.length ? `<details class="al"><summary>${num(L.length)} left out</summary><ul>${L.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : "";
  }
  function applied() {
    const a = run.applied_items || {},
      names = (k, l) => ((a[k] || []).length ? `<li><b>${l}</b><span>${a[k].map((x) => esc(x.name || x)).join(", ")}</span></li>` : "");
    return `<ul class="ad">${
      names("clusters", "Topics") +
        names("groups", "Sections") +
        names("priorities", "Stars changed") +
        names("brand_added", "Brand words") +
        (a.regex ? "<li><b>Brand words</b><span>Pattern</span></li>" : "") +
        (a.summary ? "<li><b>Summary</b><span>Saved</span></li>" : "") +
        (a.skipped || []).map((x) => `<li><b>Skipped</b><span>${esc(x.name)}. ${esc(x.reason)}</span></li>`).join("") || "<li><span>Nothing was added</span></li>"
    }</ul>`;
  }

  function draw(el) {
    const head = (x) =>
      `<div class="ch"><h3>AI suggestions</h3><span class="lb">${esc(ASK[run.kind] ? ASK[run.kind][0] : run.kind_label)}, from ${when(run.created)}</span><span class="sp"></span>${x || ""}<button class="ib" type="button" data-shut aria-label="Close" data-tip="Close">${ico("close")}</button></div>`;
    if (live(run))
      el.innerHTML = `${head()}<div class="bd ar"><p>Reading your queries and pages. It takes about a minute, you can leave this page.</p>${skel(4)}</div>`;
    else if (run.status === "failed")
      el.innerHTML = `${head()}<div class="bd">${empty(esc(run.error || "This did not work"), '<button class="pill" type="button" data-more>Try again</button>')}</div>`;
    else if (run.applied) el.innerHTML = `${head(`<span class="muted">Added ${when(run.applied)}</span>`)}<div class="bd">${applied()}</div>`;
    else {
      const body = PARTS.map((p) => rows(...p)).join("") + brand();
      el.innerHTML = `${head()}<div class="bd">${body || empty("Nothing to suggest")}</div>${body ? `<div class="cf af">${left()}<span class="sp"></span><button class="pill" type="button" data-add></button></div>` : ""}`;
      ticks(el);
    }
    el.querySelector("[data-shut]").onclick = () => {
      shut(run.id);
      run.shown = 0;
      changed();
    };
    const m = el.querySelector("[data-more]");
    if (m) m.onclick = () => ask(run.kind);
  }
  function ticks(el) {
    const add = el.querySelector("[data-add]"),
      all = [...el.querySelectorAll("[data-all]")],
      each = (k) => [...el.querySelectorAll(`[data-k="${k}"]:not(:disabled)`)],
      sync = () => {
        const n = count(picks);
        if (add) {
          add.textContent = `${stars(run) ? "Save" : "Add"} ${num(n)} from AI`;
          add.disabled = !n;
        }
        all.forEach((a) => {
          const B = each(a.dataset.all);
          a.disabled = !B.length;
          a.checked = B.length > 0 && B.every((b) => b.checked);
          a.indeterminate = !a.checked && B.some((b) => b.checked);
        });
      },
      put = (b) => {
        const k = b.dataset.k;
        if (k === "summary" || k === "regex") picks[k] = b.checked;
        else picks[k][b.checked ? "add" : "delete"](+b.dataset.i);
      };
    el.querySelectorAll("[data-k]").forEach(
      (b) =>
        (b.onchange = () => {
          put(b);
          sync();
        }),
    );
    all.forEach(
      (a) =>
        (a.onchange = () => {
          each(a.dataset.all).forEach((b) => {
            b.checked = a.checked;
            put(b);
          });
          sync();
        }),
    );
    if (add)
      add.onclick = async () => {
        add.disabled = true;
        try {
          const r = (
            await send(`ai/runs/${run.id}/apply/`, "POST", {
              summary: picks.summary,
              regex: picks.regex,
              brand: [...picks.brand],
              clusters: [...picks.clusters],
              groups: [...picks.groups],
            })
          ).run;
          pick(r);
          run.shown = 1;
          done(r.applied_items);
        } catch (e) {
          bad(e);
          add.disabled = false;
        }
      };
    sync();
  }
  function done(a) {
    const made = PARTS.flatMap(([k, P]) => (a[k] || []).map((x) => `settings/${P.set}/${x.id}/`)),
      other = a.brand_added.length || a.regex || a.summary || a.priorities.length;
    changed(1);
    if (!made.length || other) return toast("Saved");
    undoToast(`${num(made.length)} added`, async () => {
      await Promise.all(made.map((p) => send(p, "DELETE")));
      toast("Undone");
      run.shown = 0;
      changed(1);
    });
  }

  async function ask(kind) {
    const d = dialog("ai-d", "sm", `<div class="fm"><h3>Suggest with AI</h3>${skel(5)}</div>`);
    try {
      st = await get("");
    } catch (e) {
      d.close();
      return bad(e);
    }
    const old = st.runs.filter((r) => !r.quick).slice(0, 6),
      K0 = st.kinds.map((k) => k[0]).filter((k) => ASK[k] && k !== "summary").sort((a, b) => Object.keys(ASK).indexOf(a) - Object.keys(ASK).indexOf(b)),
      ready = st.setup.ready;
    d.innerHTML = `<form class="fm"><h3>Suggest with AI</h3>${
      ready
        ? `<div class="ak" role="radiogroup" aria-label="What to suggest">${K0.map(
            (k) =>
              `<label><input type="radio" name="kind" value="${k}"${k === kind ? " checked" : ""}><span><b>${ASK[k][0]}</b><small>${ASK[k][1]}</small></span></label>`,
          ).join("")}</div><p class="ap">${esc(st.privacy)}</p>`
        : `<p>${esc(st.setup.body)}</p>`
    }${
      old.length
        ? `<div class="ao"><h4>Earlier</h4>${old
            .map(
              (r) =>
                `<button type="button" data-r="${r.id}"><span>${esc((ASK[r.kind] || [r.kind_label])[0])}</span><small>${r.applied ? "Added" : { done: "Not added", failed: "Failed" }[r.status] || "Running"}</small><small>${when(r.created)}</small></button>`,
            )
            .join("")}</div>`
        : ""
    }<div class="end"><button type="button" class="pill" data-close>Cancel</button>${ready ? `<button class="go">Suggest</button>` : `<a class="go" href="${esc(K.all("account/ai/"))}">Set up AI</a>`}</div></form>`;
    const f = d.querySelector("form");
    d.querySelectorAll("[data-r]").forEach(
      (b) =>
        (b.onclick = async () => {
          try {
            pick((await get(`runs/${b.dataset.r}/`)).run);
            run.shown = 1;
            d.close();
            changed(0, 1);
          } catch (e) {
            bad(e);
          }
        }),
    );
    f.onsubmit = async (e) => {
      e.preventDefault();
      if (!ready) return;
      const b = f.querySelector(".go");
      b.disabled = true;
      try {
        pick((await send("ai/runs/", "POST", { kind: f.kind.value || "clusters" })).run);
        d.close();
        changed(0, 1);
        poll(run.id);
      } catch (x) {
        bad(x);
        b.disabled = false;
      }
    };
  }
  window.TAI = { ask, load, draw, wanted, on: (fn) => (changed = fn) };
})();
