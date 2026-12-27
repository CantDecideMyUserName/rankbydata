(function () {
  const { $, esc, num, day, ico, info, site, qs, set, sapi, go, seg, menu, kpis, drawer, dialog } = K;
  const { toast, skel, empty, spark, stat } = K;
  const path = (u) => (K.path(u) === "/" ? "Home page" : K.path(u));
  const cid = +qs.get("c") || 0,
    FILTERS = ["status", "date", "type", "severity", "triage", "q", "p"],
    SEV = { critical: "Critical", important: "Important", minor: "Minor" },
    KIND = {
      new_page: ["New page", "plus", "p"],
      updated: ["Updated", "refresh", "v"],
      removed: ["Removed", "close", ""],
      status_change: ["Status", "arrowUpRight", "o"],
      links: ["Internal links", "link", "o"],
    },
    WAIT = "Waiting for another check to end. This one then starts by itself.",
    busy = (r) => `Checking now${r.found ? `, ${num(r.checked)} of ${num(r.found)} pages` : ""}`,
    ids = (rows) =>
      rows
        .map((c) => c.id)
        .sort()
        .join(),
    STATE = { first: "First check", partial: "Partly done", complete: "Complete", running: "Running" },
    SOURCE = { sitemap: "Sitemap", crawl: "Links" };
  const call = (p, o, extra) => sapi(`competitors/${p || ""}`, extra || {}, { state: false, ...o });
  const one = (d, s) => d.querySelector(s),
    all = (d, s) => [...d.querySelectorAll(s)],
    bad = (e) => toast(e.message.replace(/\.$/, ""), 1);
  const safe = (u) => (/^https?:/.test(u || "") ? u : "");
  // server's day, like the charts
  const local = (s) => [day(s.slice(0, 10)), s.slice(11, 16), Date.parse(s)];
  const pic = (c) => (c.own ? K.fav(site) : K.fav(c.name || c.domain, c.competitor || c.id));
  const filters = (more) => {
    const o = {};
    FILTERS.forEach((k) => qs.get(k) && (o[k] = qs.get(k)));
    if (cid) o.c = cid;
    Object.entries(more || {}).forEach(([k, v]) => (v == null ? delete o[k] : (o[k] = v)));
    return o;
  };
  // remembered in the address, no reload
  const mark = (k, v) => {
    if (v) qs.set(k, v);
    else qs.delete(k);
    const q = qs.toString();
    K.address(location.pathname + (q ? `?${q}` : ""));
  };
  let L = null,
    X = null,
    side = innerWidth >= 760,
    showAll = false,
    turn = 0,
    timer;

  // adding and editing
  const scope = (list) =>
    `<label>Pages to watch<select class="in" name="scope"><option value="all">Whole website</option><option value="prefixes"${
      list.length ? " selected" : ""
    }>Chosen sections</option></select></label><label data-sec${
      list.length ? "" : " hidden"
    }>Sections, one path on each line<textarea class="in" name="sections" rows="3" placeholder="/blog/&#10;/guides/">${esc(
      list.join("\n"),
    )}</textarea></label>`;
  const form = (f, send) => {
    f.scope.onchange = () => (one(f, "[data-sec]").hidden = f.scope.value === "all");
    f.onsubmit = async (e) => {
      e.preventDefault();
      const lines = f.scope.value === "all" ? [] : f.sections.value.split("\n").filter((x) => x.trim());
      if (f.scope.value !== "all" && !lines.length) {
        toast("Add at least one section, like /blog/", 1);
        return f.sections.focus();
      }
      const b = one(f, "button:not([type=button])");
      b.disabled = true;
      try {
        await send(lines);
      } catch (x) {
        bad(x);
      }
      b.disabled = false;
    };
  };
  const addForm = (buttons, title) =>
    `<form class="fm" id="af" novalidate>${
      title ? '<h3 style="margin:0">Add competitor</h3>' : ""
    }<label>Website<input class="in" name="domain" placeholder="example.com" maxlength="190" autocomplete="off" spellcheck="false" autocapitalize="none"></label><label>Name, optional<input class="in" name="name" maxlength="120" autocomplete="off"></label>${scope(
      [],
    )}<label class="ck"><input type="checkbox" name="check" checked>Check it now</label>${buttons}</form>`;
  function wireAdd(f) {
    form(f, async (sections) => {
      const host = f.domain.value
          .trim()
          .toLowerCase()
          .replace(/^\w+:\/\//, "")
          .split(/[/?#:]/)[0]
          .replace(/\.$/, ""),
        plain = (d) => d.replace(/^www\./, ""),
        stop = (t) => {
          f.domain.focus();
          throw new Error(t);
        };
      if (!/^[^\s.]+(\.[^\s.]+)+$/.test(host) || /^[\d.]+$/.test(host)) stop("Enter a domain like example.com");
      if (plain(host) === plain(site)) stop("This is your own site. Use Watch my site");
      const r = await call("", {
        body: { domain: host, name: f.elements.name.value.trim() || plain(host), sections, check: f.check.checked },
      });
      location.href = go(`competitors/?c=${r.competitor.id}`);
    });
  }
  function addBox() {
    const f = $("af");
    if (f && !f.closest("dialog")) {
      f.domain.focus();
      return f.scrollIntoView({ block: "center", behavior: "smooth" });
    }
    const d = dialog(
      "add",
      "sm",
      addForm(
        '<div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">Add</button></div>',
        1,
      ),
    );
    wireAdd(one(d, "form"));
    one(d, "input").focus();
  }
  $("cta").onclick = addBox;
  async function watchMine(e) {
    e.currentTarget.disabled = true;
    try {
      await call("", { body: { own: true, check: true } });
      toast("Your site is now watched");
      load();
    } catch (x) {
      bad(x);
      load();
    }
  }
  async function check(id) {
    try {
      await call("check/", { body: id ? { competitor: id } : {} });
      toast("Check started");
    } catch (e) {
      bad(e);
    }
    load();
  }
  function edit() {
    const c = X.competitor,
      d = dialog(
        "ed",
        "sm",
        `<form class="fm" novalidate><h3 style="margin:0">Edit ${esc(
          c.name,
        )}</h3><label>Name<input class="in" name="name" maxlength="120" value="${esc(
          c.name,
        )}" autocomplete="off"></label>${scope(
          c.sections,
        )}<label>Page limit for each check<input class="in" name="max_pages" type="number" inputmode="numeric" min="1" max="100000" value="${
          c.max_pages || ""
        }" placeholder="${num(X.default_max_pages)}"></label><label class="ck"><input type="checkbox" name="active"${
          c.active ? " checked" : ""
        }>Check every day</label><div class="end"><button type="button" class="pill" id="rm">${
          c.own ? "Stop watching" : "Remove"
        }</button><span class="sp"></span><button type="button" class="pill" data-close>Cancel</button><button class="go">Save</button></div></form>`,
      ),
      f = one(d, "form"),
      name = f.elements.name;
    form(f, async (sections) => {
      if (!name.value.trim()) {
        name.focus();
        throw new Error("Enter a name");
      }
      if (!f.max_pages.checkValidity()) {
        f.max_pages.focus();
        throw new Error("Pick a limit from 1 to 100,000");
      }
      const max = f.max_pages.value ? +f.max_pages.value : null;
      await call(`${cid}/`, {
        method: "PATCH",
        body: { name: name.value.trim(), sections, max_pages: max, active: f.active.checked },
      });
      d.close();
      toast("Saved, used from the next check");
      load();
    });
    $("rm").onclick = () => {
      const word = c.own ? "Stop watching" : "Remove";
      d.innerHTML = `<div class="fm"><h3 style="margin:0">${word} ${esc(
        c.name,
      )}?</h3><p style="margin:0">Its pages, saved copies and changes are deleted.</p><div class="end"><button class="pill" data-close>Cancel</button><button class="dk" id="rmy">${word}</button></div></div>`;
      $("rmy").focus();
      $("rmy").onclick = () =>
        call(`${cid}/`, { method: "DELETE" }).then(() => (location.href = go("competitors/")), bad);
    };
  }

  // exclusions
  const RULE = { url: "/tag/ or /*?page=*", selector: ".reviews-widget" };
  const ruleRow = (r) =>
    `<div class="rl"><span class="lb">${r.kind === "selector" ? "Part of a page" : "Pages"}</span><code>${esc(
      r.value,
    )}</code><span class="muted">${esc(r.applies_to || "All competitors")}</span><button class="ib" data-rm="${
      r.id
    }" aria-label="Remove ${esc(r.value)}">${ico("close")}</button></div>`;
  const wireRules = (box, then) =>
    all(box, "[data-rm]").forEach(
      (b) =>
        (b.onclick = () =>
          call(`exclusions/${b.dataset.rm}/`, { method: "DELETE" }).then(() => {
            toast("Exclusion removed");
            then();
          }, bad)),
    );
  async function rules(pick) {
    const d = drawer("Exclusions", `<div id="ex">${skel(3)}</div>`);
    let r, c;
    try {
      [r, c] = await Promise.all([call("exclusions/"), L ? null : call()]);
    } catch (e) {
      $("ex").innerHTML = empty(esc(e.message));
      return;
    }
    L = L || c;
    const rows = r.exclusions;
    $("ex").innerHTML = `${
      rows.length ? `<div class="rs">${rows.map(ruleRow).join("")}</div>` : ""
    }<form class="fm"><h3 style="margin:0">Add exclusion</h3><label>Leave out<select class="in" name="kind"><option value="url">Pages, by address</option><option value="selector">Part of a page, by CSS selector</option></select></label><label>Rule<input class="in" name="value" maxlength="500" placeholder="${
      RULE.url
    }" autocomplete="off" spellcheck="false" autocapitalize="none"></label><label>Applies to<select class="in" name="competitor"><option value="">All competitors</option>${L.competitors
      .map((w) => `<option value="${w.id}"${w.id === pick ? " selected" : ""}>${esc(w.name)}</option>`)
      .join(
        "",
      )}</select></label><p class="muted" style="margin:0;font-size:13px">Used from the next check. A * stands for any text.</p><div class="end"><button class="go">Add</button></div></form>`;
    const f = one($("ex"), "form"),
      again = () => {
        rules(pick);
        load();
      };
    f.kind.onchange = () => (f.value.placeholder = RULE[f.kind.value]);
    f.onsubmit = (e) => {
      e.preventDefault();
      const value = f.elements.value.value.trim();
      if (!value) {
        toast("Enter a rule", 1);
        return f.elements.value.focus();
      }
      call("exclusions/", { body: { kind: f.kind.value, value, competitor: +f.competitor.value || null } }).then(() => {
        toast("Exclusion added");
        again();
      }, bad);
    };
    wireRules(d, again);
  }

  // list of changes
  const tag = (kind) => {
    const [l, i, c] = KIND[kind] || [kind, "refresh", ""];
    return `<span class="lb ${c}">${ico(i)}${l}</span>`;
  };
  const lines = (n, word, unit) => n && `${num(n)}${unit ? (n > 1 ? " lines" : " line") : ""} ${word}`;
  const what = (r) => {
    const t = r.what
      .map((f) => {
        if (f.name === "status")
          return f.after ? `status ${f.after}${f.before ? `, was ${f.before}` : ""}` : "no answer";
        const l = f.label.toLowerCase(),
          text = f.name === "main_text" || f.name === "headings",
          count = [lines(f.plus, "added", text), lines(f.minus, "removed", text && !f.plus)].filter(Boolean).join(", ");
        if (["title", "meta_description", "canonical", "robots"].includes(f.name)) return l;
        return r.file ? count : `${l}: ${count}`;
      })
      .join(", ");
    return t.charAt(0).toUpperCase() + t.slice(1);
  };
  const name = (r) => (r.file ? "robots.txt" : path(r.url)),
    sev = (r) => (r.severity === "critical" ? `<span class="lb crit">${SEV.critical}</span>` : SEV[r.severity] || ""),
    many = (n) => `${num(n)} broken link${n > 1 ? "s" : ""}`,
    toLinks = (r) => esc(go(`links/?change=${r.broken_change}`)),
    toResult = (r) => esc(go(`notes/?impact=change:${r.id}`));
  function changeRow(r) {
    const sub = [cid || (L && L.competitors.length < 2) ? "" : r.name, r.summary || what(r)]
      .filter(Boolean)
      .map(esc)
      .join(" · ");
    return `<div class="cg${cid ? " solo" : ""}${r.reviewed ? " done" : ""}">${
      cid ? "" : pic(r)
    }<button class="w" type="button" data-id="${r.id}"><span class="u t">${esc(name(r))}</span>${
      sub ? `<small class="t">${sub}</small>` : ""
    }</button><span class="tags"><span class="ex">${
      r.pages > 1 ? `<span class="lb o">${ico("layers")}${num(r.pages)} pages</span>` : ""
    }${r.label === "automated" ? '<span class="lb o">Automated</span>' : ""}${
      r.reviewed ? `<span class="lb o">${ico("check")}Reviewed</span>` : ""
    }${r.own && r.broken_links ? `<a class="lb o" href="${toLinks(r)}">${ico("link")}${many(r.broken_links)}</a>` : ""}${
      r.own ? `<a class="lb o" href="${toResult(r)}" data-tip="Month by month after this change">${ico("sparkline")}Result</a>` : ""
    }</span><span class="sv ${r.severity}">${sev(r)}</span><span class="kd">${tag(r.kind)}</span></span><span class="d">${
      local(r.at)[0]
    }</span></div>`;
  }
  function feed(F) {
    const box = $("fd"),
      st = qs.get("status") || "",
      ty = qs.get("type") || "",
      dt = qs.get("date") || "",
      sv = qs.get("severity") || "",
      auto = qs.get("triage") === "all",
      narrowed = ty || dt || sv || auto || qs.get("q"),
      cut = !showAll && F.rows.length > 14,
      rows = cut ? F.rows.slice(0, 12) : F.rows;
    if (!F.any) {
      const wait = L
        ? L.competitors.every((w) => !w.last_check || w.last_check.state === "first")
        : X.checks.filter((r) => r.finished).length < 2 && !(X.checks[0] || {}).problem;
      box.innerHTML = `<div class="ch"><h3>Changes</h3><span class="muted">${
        wait ? "They show from the second check" : "None found yet"
      }</span></div>`;
      return;
    }
    if (!one(box, ".fr"))
      box.innerHTML =
        `<div class="ch"><h3>Changes</h3><span class="muted" id="fn"></span><span class="sp"></span><div id="fs" role="group" aria-label="Reviewed or not"></div></div><div class="fr"><details id="f1"></details><details id="f2"></details><details id="f5"></details><button class="pill" type="button" id="f3" data-tip="Changes marked as automatic, such as counters and dates">Automated</button><input class="in" id="f4" type="search" placeholder="Search changes" aria-label="Search changes" maxlength="200" autocomplete="off"><a class="pill" id="f6" download>${ico("download")}CSV</a><button class="pill" type="button" id="f7" data-sheet="f6">${ico("download")}Excel</button></div><div class="bd" id="fb"></div><div class="cf" id="ff" hidden></div>`;
    const pick = (o) => set({ p: null, ...o });
    $("fn").textContent = num(F.total);
    seg(
      $("fs"),
      [
        ["", "To review"],
        ["reviewed", "Reviewed"],
        ["all", "All"],
      ],
      st,
      (k) => pick({ status: k || null }),
    );
    menu(
      $("f1"),
      "filter",
      ty ? KIND[ty][0] : "All types",
      [["", "All types"], ...Object.entries(KIND).map(([k, v]) => [k, v[0]])],
      ty,
      (k) => pick({ type: k || null }),
      { active: ty },
    );
    const DATES = [
      ["", "Any date"],
      ["7", "Last 7 days"],
      ["30", "Last 30 days"],
      ["90", "Last 90 days"],
    ];
    menu(
      $("f2"),
      "calendar",
      (DATES.find((x) => x[0] === dt) || DATES[0])[1],
      DATES,
      dt,
      (k) => pick({ date: k || null }),
      { active: dt },
    );
    menu(
      $("f5"),
      "info",
      SEV[sv] || "Any severity",
      [["", "Any severity"], ...Object.entries(SEV)],
      sv,
      (k) => pick({ severity: k || null }),
      { active: sv },
    );
    $("f6").hidden = $("f7").hidden = !F.total;
    $("f6").href = `${K.boot.base}api/${K.url(`s/${site}/competitors/changes.csv`, filters({ p: null }), false)}`;
    // only when the AI labelled some
    $("f3").hidden = !F.automated && !auto;
    $("f3").setAttribute("aria-pressed", auto);
    $("f3").onclick = () => pick({ triage: auto ? null : "all" });
    const s = $("f4");
    // Back can change it too
    if (!s.t && s.value.trim() !== (qs.get("q") || "")) s.value = qs.get("q") || "";
    s.oninput = () => {
      clearTimeout(s.t);
      s.t = setTimeout(() => {
        s.t = 0;
        pick({ q: s.value.trim() || null });
      }, 350);
    };
    $("fb").classList.remove("old");
    $("fb").innerHTML = rows.length
      ? `<div style="padding:0 8px">${rows.map(changeRow).join("")}</div>`
      : empty(
          narrowed ? "No matches" : st ? "No changes here" : "Nothing left to review",
          narrowed ? '<button class="lk" id="fx" style="margin:0">Clear filters</button>' : "",
        );
    if ($("fx"))
      $("fx").onclick = () => {
        s.value = "";
        pick({ type: null, date: null, severity: null, triage: null, q: null });
      };
    all($("fb"), "[data-id]").forEach((b) => (b.onclick = () => change(+b.dataset.id)));
    const foot = $("ff");
    foot.hidden = !cut && F.pages < 2;
    foot.innerHTML = `${cut ? `<button class="lk">Show all ${F.rows.length}</button>` : ""}${
      F.pages > 1
        ? `<span>Page ${F.page} of ${F.pages}</span><span class="sp"></span><button class="pill" data-p="${
            F.page - 1
          }"${F.page < 2 ? " disabled" : ""}>Newer</button><button class="pill" data-p="${F.page + 1}"${
            F.page >= F.pages ? " disabled" : ""
          }>Older</button>`
        : ""
    }`;
    if (cut)
      one(foot, ".lk").onclick = () => {
        showAll = true;
        feed(F);
      };
    all(foot, "[data-p]").forEach(
      (b) =>
        (b.onclick = () => {
          showAll = false;
          set({ p: +b.dataset.p > 1 ? b.dataset.p : null }).then(() => box.scrollIntoView({ block: "start" }));
        }),
    );
  }
  const getFeed = () => call("changes/", {}, filters());

  // before and after
  const FIRST = 30;
  function diff(f, kind, whole) {
    const text = (r) => (["links", "images", "inbound", "linked"].includes(f.name) ? esc(r.text).replace(/ -&gt; (?=\S*$)/, ' <span class="to">→</span> ') : esc(r.text)),
      line = (r, c) => (r ? `<p class="${c}">${text(r)}</p>` : '<p class="z"></p>'),
      skip = (r) =>
        `<div><div class="q0">${num(r.n)} ${f.name === "main_text" ? "lines" : r.n > 1 ? "rows" : "row"} with no change</div></div>`,
      two = side && kind === "updated",
      out = [];
    if (!f.rows.length) return "";
    if (!two)
      f.rows.forEach((r) =>
        out.push(
          r.t === "skip"
            ? skip(r)
            : `<div>${line(r, !["updated", "links"].includes(kind) || f.name === "linked" ? "" : r.t === "del" ? "x" : r.t === "add" ? "y" : "")}</div>`,
        ),
      );
    else {
      let old = [],
        now = [];
      const flush = () => {
        for (let i = 0; i < Math.max(old.length, now.length); i++)
          out.push(`<div>${line(old[i], "x")}${line(now[i], "y")}</div>`);
        old = [];
        now = [];
      };
      f.rows.forEach((r) => {
        if (r.t === "del") return old.push(r);
        if (r.t === "add") return now.push(r);
        flush();
        out.push(r.t === "skip" ? skip(r) : `<div>${line(r, "")}${line(r, "")}</div>`);
      });
      flush();
    }
    const cut = !whole && out.length > FIRST + 10;
    return `<div class="df${two ? " s" : ""}${f.name === "main_text" ? "" : " li"}">${two ? '<div class="hh"><p>Before</p><p>After</p></div>' : ""}${(cut
      ? out.slice(0, FIRST)
      : out
    ).join("")}</div>${cut ? `<button class="lk all">Show all ${num(out.length)} rows</button>` : ""}`;
  }
  function statusRows(rows) {
    if (!rows.length) return "";
    const word = (r, v) =>
      esc(r.url ? (v ? `Redirects to ${path(v)}` : "No redirect") : v ? `Status ${v}` : "No answer");
    return `<section class="fd"><header><h4>Status</h4></header><div class="df s"><div class="hh"><p>Before</p><p>After</p></div>${rows
      .map((r) => `<div><p class="x">${word(r, r.before)}</p><p class="y">${word(r, r.after)}</p></div>`)
      .join("")}</div></section>`;
  }
  const field = (f, n, kind) => {
    const lines = f.plus || f.minus,
      count =
        kind === "links" && f.name === "inbound"
          ? [f.minus && `${num(f.minus)} lost`, f.plus && `${num(f.plus)} gained`].filter(Boolean).join(", ")
          : kind === "updated"
          ? [f.minus && `${num(f.minus)} removed`, f.plus && `${num(f.plus)} added`].filter(Boolean).join(", ")
          : lines > 1
            ? `${num(lines)}${f.name === "main_text" ? " lines" : ""}`
            : "";
    return `<section class="fd"><header><h4>${esc(
      f.label,
    )}</h4><span class="muted">${count}</span><span class="sp"></span>${
      f.can_full
        ? `<button class="lk" data-full="${f.full ? "" : f.name}">${f.full ? "Changes only" : "Full text"}</button>`
        : ""
    }</header><div data-df="${n}"></div>${
      f.cut ? `<p class="muted" style="font-size:13px;margin:8px 0 0">${num(f.cut)} more not shown</p>` : ""
    }</section>`;
  };
  // our own numbers
  const pos = (n) => (n && n.position != null ? n.position.toFixed(1) : "-");
  function rival(r, show) {
    if (!r.rows.length) return `<p class="muted no">${esc(r.message)}</p>`;
    const wait = r.state === "waiting",
      more = r.rows.length > 5 && !show,
      two = (a, b) => `<s>${a}</s>${wait ? "" : `<i>→</i><b>${b}</b>`}`,
      cells = (x) => {
        const b = x.before,
          a = x.after || {};
        return `<span>${two(pos(b), pos(x.after))}<em>${
          x.firm ? K.delta(a.position, b.position, "position") : ""
        }</em></span><span>${two(num(b.clicks), num(a.clicks))}</span><span class="hs">${two(num(b.impressions), num(a.impressions))}</span>`;
      };
    return `<div class="rv"><div class="h"><span>Query and your page</span><span>Position</span><span>Clicks</span><span class="hs">Impressions</span></div>${r.rows
      .slice(0, more ? 5 : r.rows.length)
      .map(
        (x) =>
          `<div><span class="w"><a class="t" href="${esc(go(`keyword/?${new URLSearchParams({ q: x.query })}`))}" title="${esc(x.query)}">${esc(
            x.query,
          )}</a><small class="t">${x.page ? esc(path(x.page)) : ""}</small></span>${cells(x)}</div>`,
      )
      .join("")}<div class="sum"><span class="w">${
      r.matched > 1 ? `All ${num(r.matched)} matching queries` : "Total"
    }</span>${cells(r.total)}</div></div>${more ? `<button class="lk all">Show ${num(r.rows.length)} queries</button>` : ""}`;
  }
  function rivalBox(r, box) {
    const D = K.dates,
      last = r.ready_on && r.rows.length ? `, all ${r.full_days} on ${day(r.ready_on)}` : "",
      n = `${r.days} day${r.days === 1 ? "" : "s"}`;
    one(box, "header .muted").textContent = !r.rows.length
      ? ""
      : r.state === "waiting"
        ? `${r.message}${last}`
        : r.days < r.full_days
          ? `${n} before and ${n} after${last}`
          : `${n} before and after`;
    if (r.rows.length)
      one(box, "h4").insertAdjacentHTML(
        "beforeend",
        info(
          `${[r.before && `Before: ${D(r.before)}`, r.after && `After: ${D(r.after)}`].filter(Boolean).join("|")}|Your queries closest to the address, title and main heading of this page. Words that few of your queries use count most.|Left out: your own name, other years, and the day of the change`,
        ),
      );
    const body = one(box, ".in0"),
      paint = (show) => {
        body.innerHTML = `${rival(r, show)}${
          r.rows.length
            ? "<p class='muted say'>Rank by Data does not know this competitor's position, and a move after their change does not prove a link.</p>"
            : ""
        }`;
        const b = one(body, ".all");
        if (b) b.onclick = () => paint(1);
      };
    paint();
  }
  const shell = (body, head) =>
    `<div class="dw"><div class="ch">${head || "<h3>Change</h3><span class='sp'></span>"}<button class="ib" data-close aria-label="Close">${ico(
      "close",
    )}</button></div>${body}</div>`;
  let asked = 0;
  async function change(id, full) {
    const me = ++asked,
      open = $("chg") && $("chg").open;
    if (open) one($("chg"), ".db").classList.add("old");
    else {
      dialog("chg", "dr wd", shell(`<div class="db">${skel(8)}</div>`));
      $("chg").onclose = () => {
        asked++;
        mark("change");
      };
    }
    mark("change", id);
    let c;
    try {
      c = await call(`changes/${id}/`, {}, filters({ p: null, full }));
    } catch (e) {
      if (me !== asked) return;
      one($("chg"), ".db").classList.remove("old");
      one($("chg"), ".db").innerHTML = empty(esc(e.message));
      return;
    }
    if (me !== asked) return;
    const [date, time] = local(c.at),
      g = c.group && c.group.count > 1 ? c.group : null,
      step = (to, label, flip) =>
        `<button class="ib${flip ? " f" : ""}" ${to ? `data-go="${to}"` : "disabled"} aria-label="${label}">${ico(
          "chevronRight",
        )}</button>`,
      head = `${pic(c)}<h3 class="t" style="white-space:nowrap">${esc(
        c.name,
      )}</h3><span class="sp"></span><div class="nx">${step(c.prev, "Newer change", 1)}${
        c.position ? `<span>${num(c.position)} of ${num(c.total)}</span>` : ""
      }${step(c.next, "Older change")}</div>`,
      pages = g && c.kind !== "links"
        ? `<details><summary>Same change on ${num(g.count)} pages</summary><ul>${g.urls
            .map((u) => `<li>${esc(path(u))}</li>`)
            .join("")}${g.more ? `<li class="muted">and ${num(g.more)} more</li>` : ""}</ul></details>`
        : "",
      gone = !c.fields.length && !c.status.length ? empty("The older copy of this page is no longer stored") : "",
      url = safe(c.url);
    const d = dialog(
      "chg",
      "dr wd",
      shell(
        `<div class="db"><div class="cv"><div class="u">${
          url
            ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer nofollow">${esc(name(c))}${ico("external")}</a>`
            : esc(c.url)
        }</div><div class="g">${c.severity === "critical" ? sev(c) : `<span class="lb ${c.severity === "important" ? "p" : "o"}">${sev(c)}</span>`}${tag(c.kind)}${
          c.label === "automated" ? '<span class="lb o">Automated</span>' : ""
        }<span class="muted">${date}, ${time}</span>${
          c.reviewed ? `<span class="lb o">${ico("check")}Reviewed ${local(c.reviewed)[0]}</span>` : ""
        }<span class="sp"></span>${
          c.kind === "updated" && c.fields.length ? '<div id="dv" role="group" aria-label="Layout"></div>' : ""
        }</div>${c.summary ? `<p>${esc(c.summary)}</p>` : ""}${pages}${
          c.own
            ? `<div class="g"><a class="pill" href="${toResult(c)}">${ico("sparkline")}Result by month</a>${
                c.broken_links ? `<a class="pill" href="${toLinks(c)}">${ico("link")}${many(c.broken_links)}</a>` : ""
              }</div>`
            : ""
        }</div>${
          c.own || c.file
            ? ""
            : `<section class="fd" id="rv"><header><h4>Your positions for the same queries</h4><span class="muted"></span></header><div class="in0">${skel(5)}</div></section>`
        }${statusRows(c.status)}${c.fields
          .map((f, n) => field(f, n, c.kind))
          .join("")}${gone}</div><div class="ft">${
          c.reviewed
            ? '<button class="pill" data-m="0">Mark as not reviewed</button>'
            : `<button class="go" data-m="1">${ico("check")}Mark as reviewed</button>${
                g && g.unreviewed > 1
                  ? `<button class="pill" data-m="1" data-scope="group">Mark all ${num(g.unreviewed)}</button>`
                  : ""
              }`
        }</div>`,
        head,
      ),
    );
    if ($("rv"))
      call(`changes/${id}/searches/`).then(
        (r) => me === asked && $("rv") && rivalBox(r, $("rv")),
        (e) => me === asked && $("rv") && (one($("rv"), ".in0").innerHTML = `<p class="muted no">${esc(e.message)}</p>`),
      );
    const whole = new Set();
    const paint = () => {
      all(d, "[data-df]").forEach((b) => {
        const f = c.fields[b.dataset.df];
        b.innerHTML = diff(f, c.kind, whole.has(f.name) || f.full);
        const m = one(b, ".all");
        if (m)
          m.onclick = () => {
            whole.add(f.name);
            paint();
          };
      });
      if ($("dv"))
        seg(
          $("dv"),
          [
            ["1", "Side by side"],
            ["0", "One column"],
          ],
          side ? "1" : "0",
          (v) => {
            side = v === "1";
            paint();
          },
        );
    };
    paint();
    // redraw drops the focus
    if (!d.contains(document.activeElement)) one(d, "[data-close]").focus();
    all(d, "[data-go]").forEach(
      (b) =>
        (b.onclick = async () => {
          const label = b.getAttribute("aria-label");
          await change(+b.dataset.go);
          (one(d, `.nx [data-go][aria-label="${label}"]`) || one(d, "[data-close]")).focus();
        }),
    );
    all(d, "[data-full]").forEach(
      (b, n) =>
        (b.onclick = async () => {
          const y = one(d, ".db").scrollTop;
          await change(id, b.dataset.full || null);
          one(d, ".db").scrollTop = y;
          const x = all(d, "[data-full]")[n];
          if (x) x.focus({ preventScroll: true });
        }),
    );
    all(d, "[data-m]").forEach(
      (b) =>
        (b.onclick = async () => {
          const on = b.dataset.m === "1";
          let r;
          b.disabled = true;
          try {
            r = await call(
              `changes/${id}/`,
              { method: "PATCH", body: { reviewed: on, scope: b.dataset.scope || "" } },
              filters({ p: null }),
            );
          } catch (e) {
            b.disabled = false;
            return bad(e);
          }
          toast(on ? "Marked as reviewed" : "Back in the review list");
          load();
          if (!on) return change(id);
          const next = r.next || r.prev;
          if (next) change(next);
          else d.close();
        }),
    );
  }

  const card = (id, cls, h, b, f) =>
      `<section class="card ${cls}" id="${id}">${h ? `<div class="ch">${h}</div>` : ""}${b || ""}${f || ""}</section>`,
    warn = (t) => {
      $("wn").textContent = t;
      $("wn").hidden = !t;
    };
  function poll(on, wait, was) {
    clearTimeout(timer);
    if (!on && !wait) return;
    timer = setTimeout(async () => {
      try {
        const r = await call("check/"),
          mine = r.competitors.find((c) => c.id === cid);
        if ((!r.running && on) || (mine && wait) || (!cid && ids(r.competitors) !== was)) return load();
        if (mine) warn(busy(mine));
        else if (cid && X && X.progress) return load();
      } catch (e) {}
      poll(on, wait, was);
    }, 4000);
  }

  const WHAT = [
    ["plus", "New pages"],
    ["close", "Removed pages"],
    ["refresh", "Title, description, heading and text changes"],
    ["arrowUpRight", "Status and redirect changes"],
  ];
  function first() {
    const bar = (x, y, w, on) =>
        `<rect x="${x}" y="${y}" width="${w}" height="${y === 20 ? 10 : 7}" rx="${y === 20 ? 5 : 3.5}" fill="var(--${on ? "p" : "p160"})"/>`,
      n = L.exclusions.length;
    warn("");
    $("kp").innerHTML = "";
    $("kp").className = "";
    $("wrap").innerHTML = `<section class="card full first"><div><h2>Add your first competitor</h2>${addForm(
      '<div class="end"><button class="go">Add competitor</button></div>',
    )}</div><div class="r"><svg class="ill" viewBox="0 0 420 170" aria-hidden="true"><g fill="#fff" stroke="var(--p200)"><rect x=".5" y=".5" width="180" height="169" rx="12"/><rect x="239.5" y=".5" width="180" height="169" rx="12"/></g>${[
      [18, 20, 96],
      [18, 48, 144],
      [18, 66, 128],
      [18, 84, 138],
      [18, 112, 144],
      [18, 130, 88],
      [257, 20, 122, 1],
      [257, 48, 144],
      [257, 66, 104, 1],
      [257, 84, 138],
      [257, 112, 144],
      [257, 130, 88],
    ]
      .map((b) => bar(...b))
      .join(
        "",
      )}<path d="M196 85h28m-9-9 9 9-9 9" fill="none" stroke="var(--p)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg><ul>${WHAT.map(
      ([i, t]) => `<li>${ico(i)}${t}</li>`,
    ).join("")}</ul></div><div class="mine">${K.fav(site)}<span class="t">Record changes on ${esc(
      site,
    )} too</span>${n ? `<button class="pill" id="exb">Exclusions ${num(n)}</button>` : ""}<button class="pill" id="mine">Watch my site</button></div></section>`;
    wireAdd($("af"));
    $("mine").onclick = watchMine;
    if ($("exb")) $("exb").onclick = () => rules();
  }

  function table() {
    const W = L.competitors.slice().sort((a, b) => b.own - a.own || a.name.localeCompare(b.name)),
      top = Math.max(...W.map((w) => w.pages), 1),
      cell = (w, k) => `<span class="hs${w.month[k] ? "" : " n0"}">${w.last_check ? num(w.month[k]) : "-"}</span>`,
      last = (w) => {
        if (w.running) return "Checking now";
        if (w.waiting) return "Waiting";
        if (w.last_check && w.last_check.problem)
          return `<span data-tip="${esc(w.last_check.problem)}">Not read</span>`;
        return w.last_check ? local(w.last_check.started).slice(0, 2).join(", ") : "Not checked yet";
      };
    $("ws").innerHTML =
      `<div class="ls"><div class="ws h"><span></span><span>Pages</span><span class="hs">New</span><span class="hs">Updated</span><span class="hs">Removed</span><span class="hs sk0">${
        W.some((w) => w.weeks.some(Boolean)) ? "12 weeks" : ""
      }</span><span>To review</span><span class="hs">Last check</span></div>${W.map(
        (w) =>
          `<a class="ws" href="${go(`competitors/?c=${w.id}`)}"><span class="nm" style="--w:${(
            (100 * w.pages) /
            top
          ).toFixed(1)}%">${pic(w)}<span class="t">${esc(w.name)}</span>${
            w.own
              ? '<span class="lb o"><span>You<span class="hs">r site</span></span></span>'
              : w.name !== w.domain
                ? `<span class="tg t">${esc(w.domain)}</span>`
                : ""
          }${w.active ? "" : '<span class="lb">Paused</span>'}</span><b>${w.pages ? num(w.pages) : "-"}</b>${cell(
            w,
            "new_page",
          )}${cell(w, "updated")}${cell(w, "removed")}<span class="hs sk0">${
            w.weeks.some(Boolean) ? spark(w.weeks, 110, 26) : ""
          }</span><span>${
            w.to_review ? `<span class="lb p">${num(w.to_review)}</span>` : '<span class="n0">0</span>'
          }</span><span class="hs muted">${last(w)}</span></a>`,
      ).join("")}</div>`;
  }
  async function home() {
    if (!one($("wrap"), ".card")) $("wrap").innerHTML = card("l0", "full", "", skel(5));
    let F;
    [L, F] = await Promise.all([call(), getFeed()]);
    const W = L.competitors;
    $("cta").hidden = !W.length;
    if (!W.length) return first();
    warn(L.running ? "Checking now" : "");
    poll(
      L.running,
      W.some((w) => w.waiting),
      ids(W.filter((w) => w.running)),
    );
    if (!$("ws")) {
      $("wrap").innerHTML =
        card(
          "wc",
          "full",
          `<h3>Watched sites</h3>${info(`New, updated and removed pages in the last ${L.days} days`)}<span class="sp"></span>${
            W.some((w) => w.own) ? "" : '<button class="pill" id="mine">Watch my site</button>'
          }`,
          '<div id="ws"></div>',
        ) + '<section class="card full" id="fd"></section>';
      if ($("mine")) $("mine").onclick = watchMine;
      if (!$("chk"))
        $("tt").insertAdjacentHTML(
          "beforeend",
          '<div class="acts"><button class="pill" id="exb"></button><button class="pill" id="chk"></button></div>',
        );
      $("exb").onclick = () => rules();
      $("chk").onclick = () => check();
    }
    $("exb").textContent = `Exclusions${L.exclusions.length ? ` ${num(L.exclusions.length)}` : ""}`;
    $("chk").innerHTML = ico("refresh") + (L.running ? "Checking" : "Check now");
    $("chk").disabled = L.running;
    const sum = (f) => num(W.reduce((a, w) => a + f(w), 0)),
      rivals = W.filter((w) => !w.own),
      newest = W.map((w) => w.last_check && local(w.last_check.started))
        .filter(Boolean)
        .sort((a, b) => b[2] - a[2])[0];
    kpis($("kp"), [
      ["Competitors", num(rivals.length)],
      ["Pages watched", sum((w) => w.pages)],
      ["To review", sum((w) => w.to_review)],
      [`New pages, ${L.days} days`, num(rivals.reduce((a, w) => a + w.month.new_page, 0)), "", "On competitor sites"],
      ["Last check", newest ? newest[0] : "-", newest ? `<span class="muted">${newest[1]}</span>` : ""],
    ]);
    table();
    feed(F);
  }

  async function checkBox(id) {
    const d = drawer("Check", skel(8)),
      body = one(d, ".db");
    mark("check", id);
    d.onclose = () => mark("check");
    let r;
    try {
      r = await call(`${cid}/checks/${id}/`);
    } catch (e) {
      body.innerHTML = empty(esc(e.message));
      return;
    }
    const c = r.check,
      n = r.failures.length;
    one(d, "h3").textContent = `Check on ${local(c.started).slice(0, 2).join(", ")}`;
    body.innerHTML = `<div class="dg">${[
      ["Status", c.problem ? "Not read" : STATE[c.state]],
      ["Pages found", num(c.found)],
      ["Pages checked", num(c.checked)],
      ["Need attention", num(c.attention)],
      ["Found from", SOURCE[c.source] || "-"],
      ["Took", esc(c.took.replace(/ minutes?/, " min").replace(/ seconds?/, " sec"))],
    ]
      .map(([l, v]) => stat(l, v))
      .join("")}</div>${
      c.notes.length ? `<p class="warn" style="margin:16px 20px 0">${c.notes.map(esc).join(". ")}</p>` : ""
    }<div class="fl3"><h4>Changes found</h4>${
      c.state === "first" ? '<p class="muted" style="margin:0">The first check saves a copy to compare with</p>' : ""
    }<div>${Object.entries(KIND)
      .map(
        ([k, v]) =>
          `<div class="r2">${{ new_page: "New pages", updated: "Updated", removed: "Removed", status_change: "Status" }[k] || v[0]}<b>${num(r.kinds[k])}</b></div>`,
      )
      .join("")}</div></div><div class="fl3" id="fls"></div>`;
    let on = "";
    const paint = () => {
      $("fls").innerHTML = `<h4>Pages that need attention</h4>${
        n
          ? `<div class="rz">${[{ reason: "", count: n }, ...r.reasons]
              .map(
                (x) =>
                  `<button class="pill" aria-pressed="${x.reason === on}" data-w="${esc(x.reason)}">${esc(
                    x.reason || "All",
                  )}<span class="muted">${num(x.count)}</span></button>`,
              )
              .join("")}</div><div>${r.failures
              .filter((f) => !on || f.reason === on)
              .map(
                (f) =>
                  `<div class="r2"><a href="${esc(safe(f.url))}" target="_blank" rel="noopener noreferrer nofollow">${esc(
                    path(f.url),
                  )}</a><span>${esc(f.reason)}</span></div>`,
              )
              .join("")}</div>${c.attention > n ? `<p class="muted" style="margin:0">First ${num(n)} shown</p>` : ""}`
          : '<p class="muted" style="margin:0">None</p>'
      }`;
      all($("fls"), "[data-w]").forEach(
        (b) =>
          (b.onclick = () => {
            on = b.dataset.w;
            paint();
          }),
      );
    };
    paint();
  }

  async function view() {
    if (!$("c1")) $("wrap").innerHTML = card("l0", "full", "", skel(8));
    let F;
    [X, F] = await Promise.all([call(`${cid}/`), getFeed()]);
    const c = X.competitor,
      done = X.checks.find((r) => r.finished),
      at = done && local(done.started),
      home = safe(c.home);
    document.title = `${c.name} | Rank by Data`;
    $("tt").innerHTML = `<div class="a">${pic(
      c,
    )}<div><h2><span class="t">${esc(c.name)}</span>${c.own ? '<span class="lb o">Your site</span>' : ""}${
      c.active ? "" : '<span class="lb">Paused</span>'
    }</h2><p><a href="${esc(home)}" target="_blank" rel="noopener noreferrer nofollow">${esc(c.domain)}${ico(
      "external",
    )}</a></p></div></div><div class="acts"><button class="pill" id="edb">${ico(
      "settings",
    )}Edit</button><button class="pill" id="chk"${X.running ? " disabled" : ""}>${ico("refresh")}${
      X.running ? "Checking" : "Check now"
    }</button></div>`;
    $("edb").onclick = edit;
    $("chk").onclick = () => check(cid);
    const p = X.progress;
    warn(
      c.waiting && !p
        ? WAIT
        : X.running
          ? busy(p || {})
          : X.checks.length && X.checks[0].problem
            ? `${X.checks[0].problem}. ${c.pages ? "The pages below are from an earlier check." : "Its pages cannot be watched."}`
            : "",
    );
    poll(X.running, c.waiting && !p);
    kpis($("kp"), [
      ["Pages watched", num(c.pages)],
      ["To review", num(c.to_review)],
      [`New pages, ${X.days} days`, num(c.month.new_page)],
      [`Updated, ${X.days} days`, num(c.month.updated)],
      ["Last check", at ? at[0] : "-", at ? `<span class="muted">${at[1]}</span>` : ""],
    ]);
    if (!$("c1"))
      $("wrap").innerHTML = `<section class="card full" id="fd"></section>${card(
        "c1",
        "",
        "<h3>What is watched</h3>",
        '<dl class="kv" id="kv"></dl>',
        '<div class="cf" style="margin-top:auto"><button class="lk" id="c1x">Add exclusion</button></div>',
      )}${card("c2", "", "<h3>Checks</h3>", '<div class="bd" id="rn"></div>')}`;
    $("kv").innerHTML = [
      ["Pages", c.sections.length ? c.sections.map((s) => `<code>${esc(s)}</code>`).join(" ") : "Whole website"],
      ["Page limit", num(c.max_pages || X.default_max_pages)],
      ["Daily check", c.active ? "On" : "Off"],
      ["Exclusions", X.exclusions.length ? X.exclusions.map(ruleRow).join("") : "None"],
    ]
      .map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`)
      .join("");
    $("c1x").onclick = () => rules(cid);
    wireRules($("kv"), load);
    $("rn").innerHTML = X.checks.length
      ? `<div class="rk">${K.table(
          [["Started"], ["Status", "hs"], ["Checked"], ["Attention", "hs"], ["Changes"]],
          X.checks.map((r) => [
            `<button class="rb0">${local(r.started).slice(0, 2).join(", ")}</button>`,
            r.problem ? "Not read" : STATE[r.state],
            num(r.checked),
            num(r.failed),
            num(r.changes),
          ]),
        )}</div>`
      : empty(c.waiting ? "Not checked yet" : X.running ? "The first check is starting" : "Not checked yet");
    all($("rn"), "tbody tr").forEach((t, i) => (t.onclick = () => checkBox(X.checks[i].id)));
    feed(F);
  }

  async function load() {
    const me = ++turn;
    try {
      await (cid ? view() : home());
    } catch (e) {
      if (me !== turn) return;
      $("wrap").innerHTML = `<section class="card full">${empty(
        esc(e.message),
        `<a class="lk" data-again style="line-height:32px;margin:0" href="${go("competitors/")}">${
          cid ? "All competitors" : "Try again"
        }</a>`,
      )}</section>`;
    }
  }
  K.on(async (ch) => {
    if (!FILTERS.some((k) => k in ch)) return;
    if ($("fb")) $("fb").classList.add("old");
    if (ch.p == null) showAll = false;
    const me = ++turn;
    try {
      const F = await getFeed();
      if (me === turn) feed(F);
    } catch (e) {
      if ($("fb")) $("fb").classList.remove("old");
      bad(e);
    }
  });
  const openChange = +qs.get("change"),
    openCheck = cid && +qs.get("check");
  load().then(() => {
    if (openChange) change(openChange);
    else if (openCheck) checkBox(openCheck);
  });
})();
