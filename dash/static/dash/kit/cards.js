(function () {
  const { $, M, boot, chart, day, delta, dialog, drawer, empty, esc, go, ico, info, metricsOn, mid, num } = K;
  const { qs, sapi, seg, set, site, skel, toast, url } = K;
  // columns people can read
  const column = (h) =>
      !/^[a-z0-9 _]+$/.test(h)
        ? h
        : h
            .replace(/_/g, " ")
            .replace(/^eng /, "engagement ")
            .replace(/^engaged\b/, "engaged sessions")
            .replace(/\bgoogle\b/, "Google")
            .replace(/\b(ctr|ai|url|lcp|inp|cls|fcp|ttfb)\b/g, (w) => w.toUpperCase())
            .replace(/^[a-z]/, (c) => c.toUpperCase()),
    write = K.save,
    save = (f, [top, ...rows]) => write(f, [top.map((h) => column(String(h))), ...rows]);
  K.save = save;
  const early = (r) => K.meta && K.meta.earliest && r && r.compare && r.compare.end && r.compare.end < K.meta.earliest,
    noPrev = (r) => r.rows.forEach((q) => [q, ...(q.old || [])].forEach((z) => delete z.prev));
  async function copyImage(el, nm) {
    try {
      if (!window.htmlToImage)
        await new Promise((ok, no) => {
          const s = document.createElement("script");
          s.src = boot.toImage;
          s.onload = ok;
          s.onerror = no;
          document.head.append(s);
        });
      const b = await window.htmlToImage.toBlob(el, {
        pixelRatio: 2,
        backgroundColor: "#fff",
        filter: (n) => !(n.matches && n.matches(".tools, .ch .ex, .cf > .lk")),
      });
      try {
        await navigator.clipboard.write([new ClipboardItem({ "image/png": b })]);
        toast("Image copied");
      } catch (e) {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(b);
        a.download = `${K.named(nm || "chart")}.png`;
        a.click();
        toast("Image downloaded");
      }
    } catch (e) {
      toast("Could not make the image", 1);
    }
  }
  // csv or Excel, same rows
  async function get(csv, sheet) {
    try {
      if (typeof csv !== "function") return sheet ? await K.sheet.from(csv) : (location.href = csv);
      K.asSheet = sheet;
      await csv();
    } catch (e) {
      toast(e.message, 1);
    }
  }
  // image and download buttons for a card
  function tools(card, nm, csv) {
    let t = card.querySelector(".tools");
    if (!t) {
      t = document.createElement("span");
      t.className = "tools";
      (card.querySelector(".cf") || card.querySelector(".ch")).append(t);
    }
    const extra = t.closest(".ch") ? [...card.querySelectorAll(".ch .ex")] : [];
    t.innerHTML = `<button class="ib" data-tip="Copy as image" aria-label="Copy ${esc(nm)} as image">${ico(
      "image",
    )}</button>${
      csv
        ? `<details class="dd getx"><summary class="ib" data-tip="Download" aria-label="Download ${esc(nm)}">${ico(
            "download",
          )}</summary><div class="pop r"><button class="o" type="button">CSV</button><button class="o" type="button">Excel</button></div></details>`
        : ""
    }`;
    const b = t.querySelectorAll("button");
    // phones: one menu, header only
    if (t.closest(".ch")) {
      const all = [...extra, ...b];
      t.insertAdjacentHTML(
        "beforeend",
        `<details class="dd mo"><summary class="ib" aria-label="More">${ico("more")}</summary><div class="pop r">${all
          .map(
            (x) =>
              `<button class="o" type="button">${
                x.closest(".getx") ? `${ico("download")}<span>${x.textContent}</span>` : x.innerHTML
              }${x.dataset.tip ? `<span>${x.dataset.tip}</span>` : ""}</button>`,
          )
          .join("")}</div></details>`,
      );
      t.querySelectorAll(".mo .o").forEach((x, i) => {
        x.onclick = () => {
          t.querySelector(".mo").open = false;
          all[i].click();
        };
      });
    }
    b[0].onclick = () => copyImage(card, `${site}-${nm.toLowerCase().replace(/\W+/g, "-")}`);
    [1, 2].forEach(
      (n) =>
        b[n] &&
        (b[n].onclick = () => {
          t.querySelector(".getx").open = false;
          get(csv, n === 2);
        }),
    );
  }

  const plain = (h) => h.replace(/<[^>]+>/g, "");
  // old pages in a row
  const oldBtn = (r, i) =>
      `<button class="ib oa" type="button" aria-expanded="false" data-a="${i}" aria-label="Old pages counted in ${esc(r.label)}" data-tip="Old pages counted here">${ico("chevronRight")}</button>`,
    oldName = (z) => `${mid(z.label)}<span class="oy">Redirect added ${day(z.added, 1)}</span>`,
    oldPages = (el, rows, o, find) =>
      el.querySelectorAll(".oa").forEach((b) => {
        const r = rows[b.dataset.a],
          open = (on) => {
            b.setAttribute("aria-expanded", on);
            find(b).forEach((n) => (n.hidden = !on));
          };
        b.onclick = (e) => {
          e.stopPropagation();
          open(b.getAttribute("aria-expanded") !== "true");
        };
        b.onkeydown = (e) => e.stopPropagation();
        find(b)
          .flatMap((n) => (n.matches("[data-z]") ? [n] : [...n.querySelectorAll("[data-z]")]))
          .forEach((n) => {
            n.onclick = () => (o.onRow || detail)(r.old[n.dataset.z], o);
            n.onkeydown = (e) => e.key === "Enter" && n.tagName === "TR" && n.onclick();
          });
      });
  const star = (o = {}) =>
    `<span class="mk0" data-tip="${/^(clusters|groups)$/.test(o.section) ? "Starred" : "In a starred topic or section"}">${ico("star")}</span>`;
  function rowsHtml(rows, cm, o) {
    // labels first, they may change rows
    const texts = rows.map((r) => (o.label ? o.label(r) : r.label)),
      mx = Math.max(...rows.map((r) => (M[cm[0]].flip ? 0 : r.cur[cm[0]] || 0)), 1e-9),
      ranked = o.rank && !cm.includes("position"),
      column = ranked && o.wide,
      cells = rows.map((r) => cm.map((k) => [M[k].s(r.cur[k]), r.prev ? delta(r.cur[k], r.prev[k], k) : ""])),
      // columns as wide as their numbers
      widths = cm.map((k, j) =>
        Math.min(
          132,
          Math.ceil(
            Math.max(
              M[k].l.length * 7,
              ...cells.map((c) => c[j][0].length * 8.3 + (c[j][1] ? 7 + plain(c[j][1]).length * 7.4 : 0)),
            ) + 4,
          ),
        ),
      ),
      style = `--c1:${widths[0]}px;--cols:${widths
        .concat(column ? 58 : [])
        .map((w) => `${w}px`)
        .join(" ")}`,
      rank = (r) => Math.round(r.cur.position),
      box = (r) =>
        `<span class="rb ${r.cur.position < 3.5 ? "a" : ""}" data-tip="Average position ${rank(r)}"><span class="sr">Position </span>${rank(r)}</span>`;
    return `<div class="hd" style="${style}"><span></span>${cm.map((k) => `<span>${M[k].l}</span>`).join("")}${
      column ? "<span>Position</span>" : ""
    }</div>${rows
      .map((r, i) => {
        const text = texts[i],
          w = M[cm[0]].flip ? 0 : ((100 * (r.cur[cm[0]] || 0)) / mx).toFixed(1);
        const row = `<button class="rw" style="${style}" data-i="${i}"><span class="nm" title="${esc(r.url || text)}" style="--w:${w}%">${
          o.icon ? o.icon(r) : ""
        }${mid(text)}${ranked && !column && r.cur.position != null ? box(r) : ""}${r.priority ? star(o) : ""}${
          r.group ? `<span class="tg t">${esc(r.group)}</span>` : ""
        }</span>${cells[i].map(([v, d]) => `<span class="vv">${v}${d}</span>`).join("")}${
          column ? `<span class="vv">${r.cur.position != null ? box(r) : "-"}</span>` : ""
        }</button>`;
        return r.old
          ? `<div class="rz">${row}${oldBtn(r, i)}<div hidden>${r.old
              .map(
                (z, n) =>
                  `<button class="rw" style="${style}" data-z="${n}"><span class="nm" title="${esc(z.url)}">${oldName(z)}</span>${cm
                    .map((k) => `<span class="vv">${M[k].s(z.cur[k])}${z.prev ? delta(z.cur[k], z.prev[k], k) : ""}</span>`)
                    .join("")}</button>`,
              )
              .join("")}</div></div>`
          : row;
      })
      .join("")}`;
  }
  const T3 = (k) => [
      ["all", "All"],
      ["growing", "Growing"],
      ["decaying", k === "clicks" ? "Losing clicks" : "Dropping"],
    ],
    tabs = {};
  // empty cards until the data comes
  const hold = (ids, n, kind) =>
    ids.forEach((id) => {
      if ($(id).children.length) return;
      const body = kind === "chart" ? `<div class="fg">${skel(n, kind)}</div>` : skel(n || 10);
      $(id).classList.add("card");
      $(id).innerHTML =
        `<div class="ch0"><span class="sk" style="width:120px"></span></div>${body}${kind === "chart" ? "" : '<div class="cf"></div>'}`;
    });
  // file with all rows
  const every = (o, tab, x) =>
    `${boot.base}api/${url(`s/${site}/${o.src || ""}export/${o.section === "new" ? `new_${tab}` : o.section}.csv`, x)}`;
  // card backed by a section of the API
  async function list(id, o) {
    const el = $(id),
      tab = tabs[id] || (o.tabs ? o.tabs[0][0] : "all"),
      all = o.metrics || ["clicks", "impressions"],
      on = o.fixed || metricsOn(all),
      cm = on.length > 1 ? on : on[0] === all[1] ? [all[1], all[0]] : [on[0], all[1]],
      src = o.src || "",
      T = o.tabs || (o.tabs === null ? null : T3(cm[0])),
      key = o.tabKey || "tab",
      x = Object.assign({ sm: cm[0], limit: o.limit || 10 }, o.params || {});
    if (T) x[key] = tab;
    const mark = (el._n = (el._n || 0) + 1);
    el.classList.add("card");
    if (!el.querySelector(".ch"))
      el.innerHTML = `<div class="ch"><h3>${o.title}</h3>${o.info ? info(o.info) : ""}<span class="sp"></span>${
        T ? `<div role="group" aria-label="${o.title}"></div>` : ""
      }</div><div class="bd">${skel(
        o.limit || 10,
      )}</div><div class="cf"><button class="lk" hidden>Show all</button><span class="ct"></span><span class="sp"></span></div>`;
    else el.querySelector(".bd").classList.add("old");
    if (T)
      seg(el.querySelector(".ch [role=group]"), T, tab, (k) => {
        tabs[id] = k;
        list(id, o);
      });
    let r;
    try {
      r = await sapi(`${src + o.section}/`, x);
    } catch (e) {
      if (mark === el._n) {
        el.querySelector(".bd").classList.remove("old");
        K.failed(el.querySelector(".bd"), e, () => list(id, o));
      }
      return;
    }
    if (mark !== el._n) return;
    const bd = el.querySelector(".bd"),
      rows = r.rows || [];
    if (early(r)) noPrev(r);
    bd.classList.remove("old");
    bd.innerHTML = r.unavailable
      ? empty(esc(typeof r.unavailable === "string" ? r.unavailable : r.unavailable.message || "Not available here"))
      : rows.length
        ? `<div class="ls">${rowsHtml(rows, cm, Object.assign({}, o, { wide: el.clientWidth > 900 }))}</div>`
        : qs.getAll("f").length
          ? K.nothing()
          : empty(
              o.tabs || tab === "all" ? o.empty || "No data in these dates" : `Nothing ${tab === "decaying" ? "dropping" : tab} in these dates`,
              tab === "all" ? o.add || "" : "",
            );
    el.querySelector(".ct").textContent = rows.length ? `${num(rows.length)} of ${num(r.total_rows)}` : "";
    const ex = el.querySelector(".cf .lk");
    ex.hidden = o.expand === false || !!r.unavailable || !rows.length || r.total_rows <= rows.length;
    ex.onclick = () => full(o, tab, cm);
    tools(
      el,
      o.title,
      rows.length && r.total_rows > rows.length && o.expand !== false
        ? every(o, tab, Object.assign({}, x, { limit: null, sort: cm[0], dir: M[cm[0]].flip ? "asc" : "desc" }))
        : rows.length
          ? () =>
              save(
                `${site}-${o.section}.csv`,
                [["name"].concat(all.flatMap((k) => [k, `${k}_before`]))].concat(
                  rows.map((q) => [q.url || q.label].concat(all.flatMap((k) => [q.cur[k], q.prev && q.prev[k]]))),
                ),
              )
          : null,
    );
    el.querySelectorAll(".rw[data-i]").forEach((b) => (b.onclick = () => (o.onRow || detail)(rows[b.dataset.i], o)));
    oldPages(el, rows, o, (b) => [b.nextElementSibling]);
    if (o.after) o.after(r, el);
    return r;
  }
  const stat = (l, v, d) =>
    `<div class="k"><div class="l">${l}</div><div class="v"><strong>${v}</strong>${d || ""}</div></div>`;
  // row panel: numbers, own chart, actions
  async function detail(r, o) {
    const all = o.metrics || ["clicks", "impressions", "ctr", "position"],
      four = all[0] === "clicks" ? ["clicks", "impressions", "ctr", "position"] : all.slice(0, 4),
      u = /^https?:/.test(r.serp || r.url) ? r.serp || r.url : "";
    const d = drawer(
      o.label ? o.label(r) : r.label,
      `<div class="dg">${four
        .map((k) => stat(M[k].l, M[k].f(r.cur[k]), r.prev ? delta(r.cur[k], r.prev[k], k) : ""))
        .join("")}</div><div class="plot" id="k-c"><div class="sk" style="height:200px"></div></div><div class="ac">${
        r.filter
          ? `<button class="pill" id="k-f">${ico("filter")}${
              $("chips") ? "Filter the page by this" : "See in Performance"
            }</button>`
          : ""
      }${
        all[0] === "clicks" && !o.src && /^query:equals:/.test(r.filter || "")
          ? `<a class="pill" href="${esc(go(`keyword/?${new URLSearchParams({ q: r.filter.slice(13) })}`))}">${ico("target")}Keyword page</a>`
          : ""
      }${
        u
          ? `<a class="pill" target="_blank" rel="noopener" href="${esc(u)}">${ico("external")}${
              r.serp ? "See on Google" : "Open page"
            }</a>`
          : ""
      }</div>`,
    );
    if ($("k-f"))
      $("k-f").onclick = () => {
        if (!$("chips"))
          return (location.href = go(
            (all[0] === "clicks" ? "google/?" : "analytics/?") + new URLSearchParams({ f: r.filter }),
          ));
        document.querySelectorAll("dialog[open]").forEach((z) => z.close());
        set({ f: qs.getAll("f").concat(r.filter) });
        scrollTo({ top: 0 });
      };
    if (!r.filter) {
      $("k-c").remove();
      return;
    }
    try {
      const c = await sapi(`${o.src || ""}chart/`, { f: r.filter });
      if ($("k-c"))
        chart($("k-c"), {
          buckets: c.buckets,
          prevBuckets: c.prev_buckets,
          cur: c.series.cur,
          prev: c.series.prev,
          metrics: metricsOn(all).slice(0, 1),
          h: 210,
        });
    } catch (e) {
      if ($("k-c")) K.failed($("k-c"), e, () => detail(r, o));
    }
  }
  // full table with paging, sorting, search
  function full(o, tab, cm) {
    const sec = o.section === "new" ? `new_${tab}` : o.section;
    const S = { sort: cm[0], dir: M[cm[0]].flip ? "asc" : "desc", page: 1, search: "" },
      all = o.metrics && o.metrics[0] !== "clicks" ? o.metrics : ["clicks", "impressions", "ctr", "position"],
      x = () =>
        Object.assign(
          { per: 50, sm: S.sort, sort: S.sort, dir: S.dir, page: S.page, search: S.search },
          o.params || {},
          o.tabs === null ? {} : { [o.tabKey || "tab"]: tab },
        );
    const d = dialog(
      "k-full",
      "big",
      `<div class="fw"><div class="fb"><h3>${
        o.title
      }</h3><span class="muted" id="kf-n"></span><span class="sp"></span><input class="in" id="kf-q" placeholder="Search" aria-label="Search" autocomplete="off"><a class="pill hs" id="kf-c">${ico(
        "download",
      )}CSV</a><button class="pill hs" type="button" data-sheet="kf-c">${ico(
        "download",
      )}Excel</button><button class="ib" data-close aria-label="Close">${ico(
        "close",
      )}</button></div><div class="fs"><table><thead id="kf-h"></thead><tbody id="kf-b"></tbody></table></div><div class="cf" id="kf-p"></div></div>`,
    );
    let t,
      n = 0;
    const load = async () => {
      const me = ++n;
      $("kf-b").classList.add("old");
      $("kf-c").href = every(o, tab, x());
      $("kf-h").innerHTML = `<tr><th scope="col">Name</th>${all
        .map(
          (k) =>
            `<th scope="col"${k === all[0] || k === S.sort ? "" : ' class="hs"'}><button aria-pressed="${
              S.sort === k
            }" data-k="${k}">${M[k].l}${S.sort === k ? (S.dir === "desc" ? " ↓" : " ↑") : ""}</button></th>`,
        )
        .join("")}</tr>`;
      $("kf-h")
        .querySelectorAll("button")
        .forEach(
          (b) =>
            (b.onclick = () => {
              const k = b.dataset.k;
              S.dir = k === S.sort ? (S.dir === "desc" ? "asc" : "desc") : M[k].flip ? "asc" : "desc";
              S.sort = k;
              S.page = 1;
              load();
            }),
        );
      let r;
      try {
        r = await sapi(`${o.src || ""}expand/${sec}/`, x());
      } catch (e) {
        if (me !== n) return;
        $("kf-b").innerHTML = '<tr><td colspan="9"></td></tr>';
        K.failed($("kf-b").querySelector("td"), e, load);
        $("kf-b").classList.remove("old");
        return;
      }
      if (me !== n) return;
      $("kf-b").classList.remove("old");
      $("kf-n").textContent = num(r.total_rows);
      if (early(r)) noPrev(r);
      const nums = (q) =>
        all
          .map(
            (k) =>
              `<td${k === all[0] || k === S.sort ? "" : ' class="hs"'}>${M[k].f(q.cur[k])} ${
                q.prev ? delta(q.cur[k], q.prev[k], k) : ""
              }</td>`,
          )
          .join("");
      $("kf-b").innerHTML =
        r.rows
          .map(
            (q, i) =>
              `<tr data-i="${i}" tabindex="0"><td class="n1" title="${esc(q.url || q.label)}">${
                q.old ? `<span class="oi">${oldBtn(q, i)}` : ""
              }${mid(o.label ? o.label(q) : q.label)}${q.old ? "</span>" : ""}</td>${nums(q)}</tr>${(q.old || [])
                .map(
                  (z, n) =>
                    `<tr class="oz" data-of="${i}" data-z="${n}" tabindex="0" hidden><td class="n1" title="${esc(z.url)}"><span class="oi">${oldName(z)}</span></td>${nums(z)}</tr>`,
                )
                .join("")}`,
          )
          .join("") || '<tr><td colspan="9" class="muted">No matches</td></tr>';
      $("kf-b")
        .querySelectorAll("tr[data-i]")
        .forEach((z) => {
          z.onclick = () => (o.onRow || detail)(r.rows[z.dataset.i], o);
          z.onkeydown = (e) => e.key === "Enter" && z.onclick();
        });
      oldPages($("kf-b"), r.rows, o, (b) => [...$("kf-b").querySelectorAll(`[data-of="${b.dataset.a}"]`)]);
      $("kf-p").innerHTML = `<span>Page ${r.page} of ${num(
        r.pages,
      )}</span><span class="sp"></span><button class="pill" ${
        r.page <= 1 ? "disabled" : ""
      }>Back</button><button class="pill" ${r.page >= r.pages ? "disabled" : ""}>Next</button>`;
      const b = $("kf-p").querySelectorAll("button");
      b[0].onclick = () => {
        S.page--;
        load();
      };
      b[1].onclick = () => {
        S.page++;
        load();
      };
    };
    $("kf-q").oninput = (e) => {
      clearTimeout(t);
      t = setTimeout(() => {
        S.search = e.target.value.trim();
        S.page = 1;
        load();
      }, 250);
    };
    load();
    return d;
  }
  // small table for custom pages
  const table = (heads, rows) =>
    `<table class="tb"><thead><tr>${heads
      .map((h) => `<th scope="col" class="${h[1] || ""}">${h[0]}</th>`)
      .join("")}</tr></thead><tbody>${rows
      .map(
        (r, i) =>
          `<tr data-i="${i}">${r
            .map((c, k) => `<td class="${(heads[k] && heads[k][1]) || ""}">${c}</td>`)
            .join("")}</tr>`,
      )
      .join("")}</tbody></table>`;
  // stored colour, shown colour
  const PAL = [
      ["#9333ea", "var(--p)"],
      ["#e06a00", "var(--ic-orange)"],
      ["#12a08c", "var(--ic-teal)"],
      ["#7a3ff2", "var(--ic-iris)"],
      ["#d6336c", "var(--ic-pink)"],
      ["#c98a00", "var(--ic-gold)"],
    ],
    // no longer offered
    OLD = [
      ["#7e22ce", "var(--p700)"],
      ["#c084fc", "var(--p400)"],
      ["#3f434b", "var(--ink-2)"],
      ["#70757f", "var(--muted)"],
      ["#a3a7af", "var(--faint)"],
    ],
    LINE = [...PAL.map((x) => x[1]), "var(--ic-violet)", "var(--p400)"],
    slot = (c) => PAL.concat(OLD).find((x) => x[0] === String(c).toLowerCase()) || PAL[0];
  const TITLES = { "Connect an app": "plug", "Admin calls": "settings", "Where your pages stand": "indexing", "Pages to improve": "page", "Click rate of every query": "ctr", "Queries with no clicks": "clicks", "Nothing to do, just letting you know": "impressions", "Queries left out": "filter", "Every query near the top": "position", "Every query with two or more pages": "split", "Every page that lost clicks": "trendDown", "Saved filters": "filter", Words: "tag", "Matching searches": "search", "Daily checks": "refresh", Data: "table", Login: "users", "Your data": "download", Accounts: "plug", "Our own Google key": "key", Site: "sites", Sites: "sites", "Connected to this site": "plug", Sections: "layers", Topics: "topics", Queries: "query", Pages: "page", Countries: "country", Devices: "device", "Branded and other": "tag", "Queries by position": "position", "New rankings": "trendUp", "Lost rankings": "trendDown", "Tracked keywords": "target", "Key events": "target", "Landing pages": "page", Sources: "link", "Visits from AI assistants": "bot", "Pages not found": "alert", "Suggested topics": "topics", "Queries in no topic": "query", Assistants: "bot", "Pages they send people to": "page", "New pages this period": "plus", "Key events from AI visits": "target", "Drops in the latest week": "trendDown", "Biggest drops": "trendDown", "Email me": "alert", "Pages that rank": "page", "By week": "week", "Then these": "today", "Fix first": "idea", "Finished tasks": "check", "Other changes": "refresh", Tasks: "today", "To do": "today", Done: "check", Skipped: "close", "Suggested keywords": "target", Keywords: "target", "Keywords by position": "position", Groups: "folder", Timeline: "calendar", "Past alerts": "calendar", Changes: "refresh", "Watched sites": "competitors", Checks: "check", Sitemaps: "indexing", "Why pages are not on Google": "indexing", "Came in and dropped out": "trendUp", "Where people get stuck": "clarity", "Page changes": "edit", Also: "layers", "Past drop alerts": "calendar", People: "users", "Invites waiting": "calendar", "What each role can do": "key", "Team name": "tag", "Your Google bot": "key", "Your keys": "key", "Add another tool": "plus", "Waiting for permission": "calendar", "Recent use": "table", "Last deliveries": "calendar", "Which alerts are on": "alert", "What your client sees": "impressions", "Pages in AI answers": "page", "AI in Discover": "layers", "Countries and devices": "country", "By assistant": "bot", Questions: "chat", "Your pages used as a source": "page", "Other sites used as a source": "sites", "Month by month": "calendar", "Tested on the last 90 days": "check", "What if a keyword moves up": "trendUp", "Pages not on Google": "indexing", "Every query close to the top": "position", "Clicks by month": "clicks", "Pages with almost no clicks": "page", "CTR by position": "ctr", "CTR of every query": "ctr", "What is watched": "impressions", "Your drafts": "edit", "Broken links": "link", "Core Web Vitals": "check", "What to fix first": "idea", "AI bots and your robots.txt": "bot", "Nothing wrong here": "check", "Not checked yet": "help", "Results by month": "calendar", "Alert settings": "settings", "Asked before": "calendar", "What your site ranks for now": "position", Stored: "table", "Last syncs": "refresh" };
  TITLES["Queries that no page is made for"] = "idea";
  // before the first paint
  const mark = () => {
    document.querySelectorAll(":is(.ch, .fb) > h3:not([data-t])").forEach((h) => {
      const i = TITLES[h.textContent.trim()];
      h.dataset.t = "";
      if (i && !h.querySelector(".i")) h.insertAdjacentHTML("afterbegin", ico(i));
    });
    document.querySelectorAll(".wrap .card > .em:only-child:not([data-t])").forEach((e) => {
      const i = document.querySelector(".sn [aria-current] [data-ico]") || document.querySelector(":is(#side, #dock) [aria-current] [data-ico]");
      e.dataset.t = "";
      if (i) e.insertAdjacentHTML("afterbegin", ico(i.dataset.ico));
    });
  };
  new MutationObserver(mark).observe(document.body, { childList: true, subtree: true });
  mark();
  // label to icon, metrics come from M
  const ICONS = { "Pages in sitemaps": "indexing", "On Google": "check", "Not on Google": "alert", Checked: "refresh", Competitors: "competitors", "Pages watched": "page", "To review": "impressions", "Last check": "calendar", Keywords: "target", "In top 3": "star", "In top 10": "position", "Moved up": "trendUp", "Moved down": "trendDown", "Pages per session": "page", "Active time": "calendar", "Scroll depth": "sort", "Queries near the top": "query", "Their impressions": "impressions", "Competing queries": "split", "High level": "alert", "Pages losing clicks": "page", "Clicks lost": "trendDown", "Below usual": "trendDown", "Missed clicks": "clicks", "No clicks": "query", "On page one": "position", Sites: "sites", "Sites with drops": "sites", "Google accounts": "plug", "Search Console": "search", Analytics: "analytics", Bing: "bing", Clarity: "clarity", "Keys for AI apps": "key", Joined: "calendar", "Share of all visits": "bot", "Clicks in topics": "topics", "Clicks in no topic": "clicks", "Queries in no topic": "query", Gaps: "idea", "Drops, latest week": "trendDown", "Clicks, latest week": "clicks", "Past alerts": "calendar", Alerts: "alert", "Alerts on": "alert", "Likely extra clicks": "trendUp", "Tasks to do": "today", "Pages to improve": "page", Finished: "check", "Finished tasks": "check", "Waiting for results": "calendar", "Queries left out": "filter", "Clicks before": "clicks", "Clicks after": "clicks", "Share of all sessions": "bot", "Past drop alerts": "calendar", "Page changes": "edit", People: "users", "Invites waiting": "calendar", "Teams you are in": "layers", Places: "chat", "Sent, 30 days": "check", "Failed, 30 days": "alert", "Last sent": "calendar", "Share of all clicks": "bot", "Share of Discover": "cards", "Likely clicks": "clicks", "Lowest to highest": "sparkline", "Likely impressions": "impressions", "History used": "calendar", "Positions 3 to 10": "position", "New pages, 30 days": "plus", "Updated, 30 days": "refresh", Broken: "alert", Redirects: "split", "Could not check": "help", "Pages nobody links to": "link" };
  Object.assign(ICONS, { "Without a page": "query", "Impressions gained": "trendUp", "New queries": "plus" });
  const named = (l) => {
    const i = ICONS[l] || (Object.values(M).find((m) => m.l === l) || {}).i;
    return (i ? ico(i) : "") + l;
  };
  const kpis = (el, a) => {
    el.className = `kp${a.length === 4 ? " four" : a.length === 5 ? " five" : ""}`;
    el.innerHTML = a
      .map(
        ([l, v, d, t]) =>
          `<div class="k"><div class="l">${named(l)}${t ? info(t) : ""}</div><div class="v"><strong>${v}</strong>${
            d || ""
          }</div></div>`,
      )
      .join("");
  };
  Object.assign(K, { star, copyImage, tools, rowsHtml, hold, list, stat, detail, full, table, kpis, named, PAL, LINE, slot });
})();
