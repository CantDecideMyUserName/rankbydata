// Google positions looked up now
(function () {
  const { $, esc, num, day, ico, info, delta, menu, sapi, go, tools, save, toast, dialog, drawer, empty, flag, site } = K,
    D = K.data,
    EVERY = { hand: "Only when you ask", weekly: "Every week", daily: "Every day" };
  let L = null,
    lost = null,
    off = () => {};

  const load = async () => {
    try {
      L = await sapi("live-positions/", {}, { state: false });
      lost = null;
    } catch (e) {
      lost = e;
    }
  };
  const row = (k) => (L && L.rows[k.text]) || null,
    numbers = (k) => (L && L.numbers[k.text]) || null,
    // past the last result counts last
    place = (r) => (r ? (r.position == null ? r.depth + 1 : r.position) : null),
    moved = (k) => {
      const r = row(k);
      return r && r.before && r.before.depth === r.depth ? place(r.before) - place(r) : null;
    },
    volume = (k) => (k.volume != null ? k.volume : numbers(k) && numbers(k).volume),
    difficulty = (k) => numbers(k) && numbers(k).difficulty,
    // a typed number has no tool
    from = (k) => {
      const n = numbers(k);
      return n && n.volume != null && (k.volume == null || (n.engine !== "Bing" && k.volume === n.volume)) ? n : null;
    },
    bing = (k) => !!from(k) && from(k).engine === "Bing",
    onBing = (k) => (bing(k) ? '<span class="onb">on Bing</span>' : ""),
    source = (k) => (volume(k) == null ? "" : from(k) ? from(k).tool : "typed by hand"),
    asked = (k) => volume(k) != null || !!numbers(k),
    tip = (L, more) => {
      const names = [...new Set(L.map(from).filter(Boolean).map((n) => n.tool))];
      return [`Searches a month${names.length ? `, from ${names.join(" and ")}` : ""}`, L.some(bing) && "The ones marked on Bing are searches on Bing in 4 weeks, not Google", L.some((k) => volume(k) == null && numbers(k)) && "A dash means the tool has no number", more]
        .filter(Boolean)
        .join("|");
    },
    within = (k, n) => !!row(k) && row(k).position != null && row(k).position <= n,
    some = () => !!L && Object.keys(L.rows).length > 0,
    show = (r) => (r == null ? '<span class="z">-</span>' : r.position == null ? `<span class="z" data-tip="Not in the first ${r.depth} results">${r.depth}+</span>` : num(r.position)),
    change = (k) => {
      const m = moved(k);
      return m == null ? '<span class="z">-</span>' : m ? `<span class="dl ${m > 0 ? "up" : "down"}">${m > 0 ? "↑" : "↓"} ${num(Math.abs(m))}</span>` : '<span class="dl flat">0</span>';
    };
  // same bounds as the server
  const long = (t) => t.length > 80 || t.split(/\s+/).length > 10;
  const when = (d) => day(d, d.slice(0, 4) !== String(new Date().getFullYear())),
    spends = () => L.keys.spend && L.keys.tools.positions,
    path = (u) => {
      try {
        const x = new URL(u);
        return x.pathname === "/" ? "Home page" : x.pathname;
      } catch (e) {
        return u;
      }
    };

  const ONLY = {
    all: ["All keywords", () => true],
    up: ["Moved up", (k) => moved(k) > 0],
    down: ["Moved down", (k) => moved(k) < 0],
    top3: ["Top 3", (k) => within(k, 3)],
    top10: ["Top 10", (k) => within(k, 10)],
    out: ["Not found", (k) => !!row(k) && row(k).position == null],
    none: ["Not checked yet", (k) => !row(k)],
  };
  const VAL = { live: (k) => place(row(k)), lmove: moved, volume, difficulty };

  let T; // page tools from keywords.js
  const again = async () => {
    await load();
    T.draw();
  };
  const settings = () => {
    const s = L.setting,
      p = D.places(L, s),
      opt = (list, on, name) => list.map(([v, l]) => `<option value="${v}"${String(v) === String(on) ? " selected" : ""}>${name ? name(l) : esc(l)}</option>`).join(""),
      d = dialog(
        "lset",
        "sm",
        `<form class="fm"><h3>How positions are checked</h3><div class="two"><label>Country${p.country}</label><label>Language${p.language}</label><label>On a<select class="in" name="device">${opt(L.devices, s.device)}</select></label><label>Look through<select class="in" name="depth">${L.depths.map((n) => `<option value="${n}"${n === s.depth ? " selected" : ""}>First ${n} results</option>`).join("")}</select></label></div><label>How often<select class="in" name="every">${opt(L.every, s.every, (x) => EVERY[L.every.find((e) => e[1] === x)[0]])}</select></label><div class="qz"></div><div class="er" role="alert"></div><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">Save</button></div></form>`,
      ),
      f = d.querySelector("form"),
      cost = () => {
        const u = L.uses && L.uses.uses[f.depth.value],
          e = f.every.value;
        f.querySelector(".qz").innerHTML = !u
          ? "<div><span>Add a key to check positions</span></div>"
          : `<div><span>One check of ${num(L.uses.words)} ${L.uses.words === 1 ? "keyword" : "keywords"}</span><span>About ${esc(u.once)}</span></div><div><span>A month</span><span>${e === "hand" ? "Only what you ask for" : `About ${esc(u[e])} of your ${esc(L.uses.tool)} account`}</span></div>`;
      };
    f.oninput = cost;
    cost();
    f.onsubmit = async (x) => {
      x.preventDefault();
      const b = f.querySelector(".end .go");
      b.disabled = true;
      try {
        L = await D.post("live-positions/", { country: f.country.value, language: f.language.value, device: f.device.value, depth: +f.depth.value, every: f.every.value }, "PUT");
        d.close();
        toast("Saved");
        T.draw();
      } catch (e) {
        f.querySelector(".er").textContent = e.message;
        b.disabled = false;
      }
    };
  };
  const started = (j) => {
    if (!j) return again().then(() => toast("Already checked today"));
    L.jobs = [j];
    T.draw();
  };
  const check = (list, title) =>
    D.ask({
      title: title || "Check positions now",
      job: "positions",
      text: `One Google search for each keyword from ${esc(L.setting.country_name)}, ${L.setting.device === "mobile" ? "on a phone" : "on a computer"}.`,
      yes: "Check now",
      body: () => (list ? { ids: list.map((k) => k.id) } : {}),
      done: started,
    });
  const fill = (list) =>
    D.ask({
      title: "Get search volume",
      job: "volume",
      text: `${L.keys.tools.volume.engine === "Bing" ? "How often people search each keyword on Bing" : "Searches a month, difficulty and click price"} in ${esc(L.setting.country_name)}. Numbers you typed yourself stay.`,
      yes: "Get volume",
      body: () => (list ? { ids: list.map((k) => k.id) } : {}),
      done: (j) => (j ? ((L.jobs = [j]), T.draw()) : again()),
    });

  // progress on whichever tab is open
  function progress(el) {
    off();
    off = () => {};
    const j = L && L.jobs[0];
    if (!el) return;
    el.hidden = !j;
    if (!j) return;
    off = D.watch(el, j, async (end) => {
      await load();
      if (L) L.jobs = end.state === "failed" ? [end] : [];
      T.draw();
    });
  }

  async function open(k) {
    const r = row(k),
      n = from(k),
      gsc = k.cur.position,
      d = drawer(
        k.text,
        `<div class="lv"><div class="two1"><div><span>${r && !r.live ? "Last saved" : "Live"}</span><strong>${show(r)}</strong></div><div><span>Search Console</span><strong>${gsc == null ? "-" : gsc.toFixed(1)}</strong></div><div><span>${bing(k) ? "Searches on Bing" : "Searches a month"}</span><strong>${volume(k) == null ? "-" : num(volume(k))}</strong></div></div><div id="lt0">${r ? '<div class="sk" style="height:320px"></div>' : empty("Not checked yet")}</div></div>`,
      );
    if (!r) return;
    let x;
    try {
      x = await sapi(`live-positions/${r.id}/`, {}, { state: false });
    } catch (e) {
      return ($("lt0").innerHTML = empty(esc(e.message)));
    }
    if (!d.open || !$("lt0")) return;
    const past = r.days.slice(-12).reverse();
    $("lt0").innerHTML = `<h4>First ${x.results.length} results, ${when(x.day)}</h4><ol class="srp">${x.results
      .map((q) => `<li class="${q.ours ? "us" : ""}"><b>${q.position}</b><div class="t0"><a class="t" href="${esc(q.url)}" target="_blank" rel="noopener">${esc(q.title || q.domain)}</a><span class="s">${esc(q.domain)}${q.ours ? ", your site" : ""}</span></div></li>`)
      .join("")}</ol>${
      x.position != null && x.position > 10 ? `<p class="tip0">Your page is at ${x.position}: <a class="lk at0" href="${esc(x.url)}" target="_blank" rel="noopener">${esc(path(x.url))}</a></p>` : ""
    }${x.features.length ? `<h4 style="margin-top:16px">Also on the page</h4><div class="chs">${x.features.map((q) => `<span class="lb" style="--ic:var(--ic-${D.FEATURES[q][2]})">${ico(D.FEATURES[q][1])}${D.FEATURES[q][0]}</span>`).join("")}</div>` : ""}${
      past.length > 1 ? `<h4 style="margin-top:16px">Earlier checks</h4><div class="hs0">${past.map(([at, p]) => `<span>${when(at)}</span><b>${p == null ? "Not found" : num(p)}</b>`).join("")}</div>` : ""
    }<p class="tip0" style="margin-top:16px">Checked with ${esc(x.tool)}${n && n.tool !== x.tool ? `, volume from ${esc(n.tool)}` : ""}. <a class="lk at0" href="${T.word(k.text)}">See this keyword in Search Console data</a></p>`;
  }

  function strip() {
    const s = L.setting,
      t = L.keys.tools.positions,
      used = L.uses && s.every !== "hand" ? L.uses.uses[s.depth][s.every] : null;
    return `<section class="card full" id="lh"><div class="ch"><h3>Live Google positions</h3><span class="sp"></span>${L.keys.spend ? `<button class="pill" type="button" id="ls">${ico("settings")}Settings</button>` : ""}</div><div class="lch"><span class="lb">${flag({ iso2: s.country })}${esc(s.country_name)}</span><span class="lb">${esc(s.language_name)}</span><span class="lb">${ico(s.device === "mobile" ? "mobile" : "desktop")}${s.device === "mobile" ? "Phone" : "Computer"}</span><span class="lb">First ${s.depth} results</span><span class="lb${s.every === "hand" ? "" : " p"}">${EVERY[s.every]}${s.next ? `, next on ${when(s.next.slice(0, 10))}` : ""}</span>${used ? `<span class="lb">About ${esc(used)} a month</span>` : ""}</div><p class="why0">${
      t && t.note ? `${esc(t.note)} ` : ""
    }Live is one search from ${esc(s.country_name)} at one moment. Search Console is the average of what real people saw, in every place and on every device, so the two can differ.</p>${s.error ? `<p class="why0"><b>Last planned check:</b> ${esc(s.error)}</p>` : ""}<div id="lw" hidden></div></section>`;
  }

  function page(tool) {
    T = tool;
    const kp = $("kp"),
      wr = $("wr");
    if (!L) {
      kp.hidden = true;
      wr.innerHTML = `<section class="card full">${lost ? empty(esc(lost.message), '<button class="pill" type="button" id="lagain">Try again</button>') : K.skel(8)}</section>`;
      if (lost) $("lagain").onclick = again;
      return;
    }
    if (!L.keys.tools.positions && !some()) {
      kp.hidden = true;
      const V = T.inGroup().filter((k) => k.cur.position != null).slice().sort((a, b) => b.cur.clicks - a.cur.clicks).slice(0, 25);
      wr.innerHTML = `<section class="card full">${D.none(L.keys, "See the exact position each keyword has on Google today, and who is above you")}</section><section class="card tl full"><div class="ch"><h3>Look yourself</h3>${info("Google shows you results for your own place and past searches, so what you see can differ from others|Position is the average in Search Console")}</div><div class="bd">${`<table class="gr tk0 kw0 lv0">${T.th([{ l: "Keyword", c: "nc" }, { l: "Position", w: 150, c: "x" }, { l: "Clicks", w: 100, c: "p2" }, { l: "", w: 150 }])}<tbody>${V.map((k) => `<tr><td class="nc"><a class="nm" href="${esc(T.word(k.text))}"><span class="t">${esc(k.text)}</span></a><span class="ds">${T.addr(k.page)}</span></td><td class="x">${k.cur.position.toFixed(1)}</td><td class="p2">${num(k.cur.clicks)}</td><td><a class="pill" href="${esc(T.google(k.text))}" target="_blank" rel="noopener">See on Google${ico("external")}</a></td></tr>`).join("")}</tbody></table>`}</div></section>`;
      return;
    }
    const mine = T.inGroup(),
      n = (f) => mine.filter(f).length,
      was = (top) => mine.filter((k) => row(k) && row(k).before && row(k).before.position != null && row(k).before.position <= top).length,
      old = mine.some((k) => row(k) && row(k).before);
    kp.hidden = false;
    K.kpis(kp, [
      ["Checked", `${num(n((k) => row(k)))}<small class="muted"> of ${num(mine.length)}</small>`],
      ["In top 3", num(n((k) => within(k, 3))), old ? delta(n((k) => within(k, 3)), was(3), "abs") : ""],
      ["In top 10", num(n((k) => within(k, 10))), old ? delta(n((k) => within(k, 10)), was(10), "abs") : ""],
      ["Moved up", old ? num(n((k) => moved(k) > 0)) : "-", "", "Against the check before the last one"],
      ["Moved down", old ? num(n((k) => moved(k) < 0)) : "-", "", "Against the check before the last one"],
    ]);
    wr.innerHTML = strip() + '<section class="card tl full" id="lt"></section>';
    if ($("ls")) $("ls").onclick = settings;
    progress($("lw"));
    table();
  }
  function table() {
    const el = $("lt");
    if (!el) return page(T);
    const { P, put, order, th, sorter, search, pager, side } = T,
      only = ONLY[P("only")] ? P("only") : "all",
      mine = T.inGroup(),
      s = ["name", "live", "lmove", "position", "volume", "difficulty"].includes(P("s")) ? P("s") : some() ? "live" : "position",
      d = ["live", "position", "difficulty"].includes(s) && !P("d") ? 1 : side(s, P("d")),
      w = P("q").toLowerCase(),
      R = order(
        mine.filter((k) => ONLY[only][1](k) && (!w || k.text.includes(w) || (row(k) && row(k).url.toLowerCase().includes(w)))),
        s,
        d,
        VAL[s],
      );
    if (!el.querySelector(".bd"))
      el.innerHTML = `<div class="ch"><h3>Keywords</h3><span class="sp"></span>${L.keys.spend && L.keys.tools.volume ? `<button class="pill ex" type="button" id="lv" data-tip="Get search volume">${ico("search")}<span class="hs">Get volume</span></button>` : ""}<details id="lo"></details><input class="in" type="search" id="lq" placeholder="Search keywords" aria-label="Search keywords" autocomplete="off"><span class="tools"></span></div><div class="bd"></div><div class="cf" hidden><span class="ct"></span><span class="sp"></span><span class="pg"></span></div>`;
    if ($("lv")) $("lv").onclick = () => fill();
    search($("lq"), "q", "p");
    menu($("lo"), "filter", ONLY[only][0], Object.entries(ONLY).map(([k, [l, f]]) => [k, l, num(mine.filter(f).length)]), only, (k) => put({ only: k === "all" ? null : k, p: null }), { active: only !== "all" });
    const bd = el.querySelector(".bd");
    if (!R.length) {
      bd.innerHTML = empty(w ? "No keyword has these words" : "No keyword fits this choice", '<button class="pill" type="button" id="cl">Show all</button>');
      $("cl").onclick = () => put({ q: null, only: null, p: null });
      return (el.querySelector(".cf").hidden = true);
    }
    const from = pager(el, R.length, 50, "p", ["keyword", "keywords"]),
      V = R.slice(from, from + 50),
      hard = mine.some((k) => difficulty(k) != null),
      vol = mine.some(asked),
      old = mine.some((k) => row(k) && row(k).days.length > 1),
      C = [
        { k: "name", l: "Keyword", c: "nc" },
        { k: "live", l: "Live", w: 84, c: "x" },
        { k: "lmove", l: "Change", w: 90, c: "mv" },
        { k: "position", l: "Search Console", w: 142, c: "p2" },
        { l: "Also on the page", w: 142, c: "p1 tx" },
        vol && { k: "volume", l: "Volume", w: 96, c: "p1", t: tip(mine) },
        hard && { k: "difficulty", l: "Difficulty", w: 112, c: "p1", t: "How hard it is to reach the first page, 0 to 100" },
        old && { l: "Trend", w: 108, c: "p1" },
        { l: "Checked", w: 88, c: "p2" },
      ].filter(Boolean);
    bd.innerHTML = `<table class="gr tk0 kw0 lv0">${th(C, s, d)}<tbody>${V.map((k) => {
      const r = row(k);
      return `<tr data-id="${k.id}"><td class="nc"><a class="nm" href="${esc(T.word(k.text))}" title="${esc(k.text)}"><span class="t">${esc(k.text)}</span></a><span class="ds">${
        !r ? (long(k.text) ? "Too long to check" : "Not checked yet") : r.url ? `<a class="t" href="${esc(r.url)}" target="_blank" rel="noopener" title="${esc(r.url)}">${esc(path(r.url))}</a>` : `Not in the first ${r.depth}`
      }</span></td><td class="x">${show(r)}</td><td class="mv">${change(k)}</td><td class="p2">${k.cur.position == null ? '<span class="z">-</span>' : k.cur.position.toFixed(1)}</td><td class="p1 tx">${r ? D.features(r.features) : '<span class="z">-</span>'}</td>${
        vol ? `<td class="p1">${volume(k) == null ? '<span class="z">-</span>' : num(volume(k)) + onBing(k)}</td>` : ""
      }${hard ? `<td class="p1">${D.difficulty(difficulty(k))}</td>` : ""}${old ? `<td class="p1">${r ? T.line(r.days.map((x) => x[1])) : ""}</td>` : ""}<td class="p2 muted">${r ? when(r.day) : "-"}</td></tr>`;
    }).join("")}</tbody></table>`;
    sorter(bd, s, d, "s", "d", "p");
    bd.onclick = (e) => {
      if (e.target.closest("a, input, button, details, th")) return;
      const tr = e.target.closest("tr[data-id]");
      if (tr && !String(getSelection())) open(R.find((k) => k.id === +tr.dataset.id));
    };
    tools(el, "Live positions", () =>
      save(
        `${site}-live-positions.csv`,
        [["keyword", "live position", "before", "search console position", "page", "features", "volume", "volume from", "difficulty", "checked", "tool"]].concat(
          R.map((k) => {
            const r = row(k) || {};
            return [k.text, r.position, r.before && r.before.position, k.cur.position, r.url, (r.features || []).map((x) => D.FEATURES[x][0]).join(", "), volume(k), source(k), difficulty(k), r.day, r.tool];
          }),
        ),
      ),
    );
  }
  const count = () => (some() ? Object.keys(L.rows).length : null);
  K.live = { load, page, table, row, numbers, volume, onBing, source, asked, tip, difficulty, place, show, some, count, open, check, fill, progress, spends: () => !!L && !!spends(), use: (t) => (T = t), fills: () => !!L && L.keys.spend && !!L.keys.tools.volume, could: () => (L ? L.keys : null) };
})();
