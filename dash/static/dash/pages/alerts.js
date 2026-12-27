(function () {
  const { $, esc, num, day, ico, info, fav, site, api, sapi, go, kpis, dialog, toast, skel, empty, delta } = K;
  const mid = K.mid || ((s) => `<span class="t">${esc(s)}</span>`);
  const BASE = site ? `s/${site}/alerts/` : "alerts/",
    ORDER = [
      ["site", "Whole site"],
      ["group", "Sections"],
      ["cluster", "Topics"],
      ["keyword", "Keywords"],
    ],
    NOTE = { not_configured: "emails are off", no_address: "no address", opted_out: "turned off" },
    STATE = {
      sending: "Sending now",
      unsure: "Stopped while sending",
      retry: "Not sent yet, trying again",
      failed: "Could not be sent",
      waiting: "In the next daily email",
      expired: "Not sent",
      not_configured: "Not sent, emails are off",
      no_address: "Not sent, no address",
      opted_out: "Not sent, turned off",
    },
    MAILS = {
      drop_alerts: "Drop alerts",
      page_changes: "Page changes",
      weekly_indexing: "Weekly indexing report",
    },
    LEVELS = [
      ["critical", "Critical only"],
      ["important", "Critical and important"],
      ["all", "Everything"],
    ],
    COUNTS = [
      ["Critical", "Hidden from Google, removed, server error, canonical to another page, or robots.txt blocks pages"],
      ["Important", "Any change to robots.txt, title, main heading, description, canonical, redirect, structured data, languages or a large text edit, or a page that lost many of its internal links"],
      ["Minor", "New page, works again, and every other edit. Automated ones are always left out"],
    ],
    WATCHES = ["site_clicks", "priority_groups", "priority_clusters", "tracked_keywords"],
    LIMITS = [
      ["drop_pct", "Clicks drop by at least", "%"],
      ["min_clicks", "Skip weeks with fewer than", "clicks"],
      ["position_drop", "A keyword drops by at least", "places"],
      ["min_impressions", "Skip keywords with fewer than", "impressions"],
    ],
    CHOICES = { page_changes: ["level", "broken_links"], drop_alerts: [...WATCHES, ...LIMITS.map(([k]) => k)] };
  let D,
    saved = {},
    rows = [],
    open = false,
    more = false,
    events = [],
    pages = [];
  const all = (d, s) => [...d.querySelectorAll(s)],
    span = (w) => `${w.start.slice(0, 7) === w.end.slice(0, 7) ? +w.start.slice(8) : day(w.start)} to ${day(w.end)}`,
    sw = (on, label, key) =>
      `<button type="button" class="sws" role="switch" aria-checked="${!!on}" aria-label="${esc(label)}" data-sw="${esc(
        key,
      )}"></button>`,
    bad = (e) => toast(e.message.replace(/\.$/, ""), 1);

  // numbers of that week
  function href(e, win) {
    const o = new URLSearchParams({ range: "custom", start: win.start, end: win.end, cmp: "prev" });
    if (e.kind === "keyword") o.set("f", `query:equals:${e.key}`);
    else if (e.kind !== "site") o.set("f", `${e.kind}:${e.key}`);
    if (e.metric !== "clicks") o.set("m", e.metric);
    return go(`google/?${o}`, e.domain);
  }
  const value = (e, v) => (e.metric === "position" ? v.toFixed(1) : num(v)),
    change = (e) => delta(e.after, e.before, e.metric === "position" ? "pos" : "pct"),
    clicks = (e) =>
      e.kind === "keyword" && e.clicks
        ? e.clicks.before || e.clicks.after
          ? `${num(e.clicks.after)} <span class="muted">from ${num(e.clicks.before)}</span>`
          : '<span class="n0">0</span>'
        : "",
    moved = (e) =>
      e.metric === "impressions"
        ? ""
        : e.kind === "keyword"
          ? change(e)
          : `${(e.after > e.before ? "+" : "") + num(e.after - e.before).replace("-", "−")}<span class="hs">${change(e)}</span>`,
    weight = (e) =>
      e.kind === "keyword" ? (e.impressions ? e.impressions.before : 0) : Math.max(e.before - e.after, 0);
  const KIND = { group: "section", cluster: "topic" };
  const name = (e, part, tag) =>
    `<span class="nm" style="--w:${(100 * part).toFixed(1)}%">${mid(
      e.kind === "site" ? "All clicks from Google" : e.label,
    )}${tag && KIND[e.kind] ? `<span class="tg">${KIND[e.kind]}</span>` : ""}</span>`;
  const place = (e) => (site ? "" : `<span class="do">${fav(e.domain)}<span class="t">${esc(K.nm(e.domain))}</span></span>`);

  // one block for each kind
  function block(L, title, dim, win) {
    if (!L.length) return "";
    const kw = L[0].kind === "keyword",
      size = dim && !kw ? (e) => Math.max(e.before, e.after) : weight,
      top = Math.max(...L.map(size), 1);
    const k = kw ? "k2" : "k1";
    return `<div class="gp${dim ? " dim" : ""}"><div class="ev h ${k}"><h4>${title}</h4>${site ? "" : "<span></span>"}${
      kw ? '<span class="hs r">Clicks</span><span class="hs r">Impressions before</span>' : ""
    }<span class="r">${kw ? "Position" : "Clicks"}</span><span class="hs r">Before</span><span class="r">Change</span></div>${L.map(
      (e) =>
        `<a class="ev${site ? "" : " s"} ${k}" href="${esc(href(e, win(e)))}">${place(e)}${name(e, size(e) / top, dim)}${
          kw ? `<span class="hs r">${clicks(e)}</span><span class="hs r muted">${e.impressions ? num(e.impressions.before) : ""}</span>` : ""
        }<span class="vv r">${
          e.metric === "impressions" ? '<span class="muted">Not seen</span>' : value(e, e.after)
        }</span><span class="hs r muted">${e.metric === "impressions" ? "" : value(e, e.before)}</span><span class="vv r">${moved(e)}</span></a>`,
    ).join("")}</div>`;
  }
  const blocks = (list, win) =>
    ORDER.map(([k, t]) =>
      block(
        list.filter((e) => e.kind === k),
        t,
        0,
        win,
      ),
    ).join("");

  function drops() {
    const el = $("now"),
      win = (e) => (e.win || D.window).cur,
      small = site ? D.small_total : D.sites.reduce((a, s) => a + s.small_total, 0),
      s = site ? D.setting : null;
    if (site && !D.window) {
      el.innerHTML =
        '<div class="ch"><h3>Drops in the latest week</h3><span class="muted">They show after two weeks of Google data</span></div>';
      return;
    }
    if (!site && !D.sites.length) {
      el.innerHTML = empty(
        "<b>No data yet</b>",
        `<span>Drops show after a site has two weeks of Google data.</span><a class="pill" href="${K.all("sites/")}">All sites</a>`,
      );
      return;
    }
    const cut = !open && rows.length > 15,
      shown = cut ? rows.slice(0, 12) : rows,
      rule = s
        ? `Limits: clicks down ${s.drop_pct}%, from ${num(s.min_clicks)} a week. Keywords down ${s.position_drop} ${
            s.position_drop === 1 ? "place" : "places"
          } in the top ${D.rules.top_position}, from ${num(s.min_impressions)} impressions or ${num(s.min_clicks)} clicks a week.`
        : "Each site uses its own limits.";
    el.innerHTML = `<div class="ch"><h3>Drops in the latest week</h3><span class="muted">${num(
      rows.length,
    )}</span>${K.info("Google can still change its newest days, so alerts wait until they are final")}<span class="sp"></span>${
      D.window
        ? `<span class="muted hs" style="padding-right:6px">${span(D.window.cur)}, compared with ${span(D.window.prev)}</span>`
        : ""
    }</div><div class="ls${site ? "" : " st0"}">${
      rows.length
        ? blocks(shown, win)
        : `<div class="ok0" style="padding-left:8px">${ico("check")}Nothing dropped past your limits</div>`
    }${site ? block(D.steady, "Within your limits", 1, win) : ""}${more ? block(D.small, "Smaller keyword drops", 1, win) : ""}</div><div class="rl0"><span>${rule}</span>${
      site ? '<button class="lk" id="lim">Change limits</button>' : ""
    }<span class="sp"></span>${cut ? `<button class="lk" id="alld">Show all ${num(rows.length)}</button>` : ""}${
      small && site
        ? `<button class="lk" id="sm" aria-expanded="${more}">${more ? "Hide" : "Show"} ${num(small)} smaller ${
            small === 1 ? "drop" : "drops"
          }</button>`
        : small
          ? `<span class="muted">${num(small)} smaller keyword drops left out</span>`
          : ""
    }</div>`;
    if ($("lim"))
      $("lim").onclick = () => {
        const f = $("l-min_impressions");
        f.scrollIntoView({ block: "center", behavior: "smooth" });
        f.focus({ preventScroll: true });
      };
    if ($("alld"))
      $("alld").onclick = () => {
        open = true;
        drops();
      };
    if ($("sm"))
      $("sm").onclick = () => {
        more = !more;
        drops();
        $("sm").focus();
      };
  }

  const mailed = (e) =>
    e.emailed_at
      ? `Emailed ${day(e.emailed_at.slice(0, 10))}`
      : !e.email_note && D.email.ready
        ? "In the next daily email"
        : `Not emailed, ${NOTE[e.email_note || "not_configured"] || esc(e.email_note)}`;
  function recent() {
    const el = $("rec"),
      total = D.events.total;
    el.hidden = !total;
    if (!total) return;
    const top = {};
    events.forEach((e) => (top[e.kind] = Math.max(top[e.kind] || 0, weight(e))));
    const sent = events.some((e) => e.emailed_at || !["", "not_configured"].includes(e.email_note)),
      cls = `k3${sent ? "" : " k4"}`;
    el.innerHTML = `<div class="ch"><h3>Past drop alerts</h3><span class="muted">${num(total)}</span></div><div class="ls${
      site ? "" : " st0"
    }"><div class="ev h ${cls}">${site ? "" : "<span></span>"}<span></span><span class="hs r">Clicks</span><span class="r">That week</span><span class="hs r">Before</span><span class="r">Change</span><span class="hs wk">Week</span>${
      sent ? '<span class="hs">Email</span>' : ""
    }</div>${events
      .map((e) => {
        const w = { start: e.window_start, end: e.window_end };
        return `<a class="ev${site ? "" : " s"} ${cls}" href="${esc(href(e, w))}">${place(e)}${name(
          e,
          weight(e) / (top[e.kind] || 1),
          1,
        )}<span class="hs r">${clicks(e)}</span><span class="vv r">${
          e.metric === "impressions" ? '<span class="muted">Not seen</span>' : value(e, e.after)
        }</span><span class="hs r muted">${value(e, e.before)}${
          e.metric === "impressions" ? " seen" : ""
        }</span><span class="vv r">${moved(e)}</span><span class="hs wk muted">${span(w)}</span>${
          sent ? `<span class="hs muted t">${mailed(e)}</span>` : ""
        }</a>`;
      })
      .join("")}</div>${
      events.length < total
        ? `<div class="cf"><button class="lk">Show more</button><span>${num(events.length)} of ${num(total)}</span></div>`
        : ""
    }`;
    const b = el.querySelector(".cf .lk");
    if (b)
      b.onclick = async () => {
        b.disabled = true;
        try {
          events = events.concat((await api(`${BASE}more/?offset=${events.length}`)).items);
          recent();
        } catch (e) {
          b.disabled = false;
          bad(e);
        }
      };
  }

  const pagesOn = () => D.pages.setting.enabled && D.email.pages,
    pagesAny = () => !K.social && (D.pages.setting.dashboard || pagesOn()),
    crit = (e) => e.own && (e.counts.critical || e.counts.unread || e.counts.file === "critical"),
    found = (c) =>
      [
        c.unread ? "Check failed" : "",
        ...["critical", "important", "minor"].filter((k) => c[k]).map((k) => `${num(c[k])} ${k}`),
        c.file ? "robots.txt" : "",
        c.links ? `${num(c.links)} broken ${c.links === 1 ? "link" : "links"}` : "",
      ]
        .filter(Boolean)
        .join(", "),
    said = (e) =>
      e.counts.unread
        ? "The site could not be read"
        : e.lead
          ? e.lead.text
          : e.title
              .replace(/^Critical: /, "")
              .replace(new RegExp(` (of|on) ${e.domain.replace(/\./g, "\\.")}(?= |$)`), ""),
    also = (e) => (e.lead ? [e.lead.note, e.lead.more ? `+${num(e.lead.more)} more` : ""].filter(Boolean).join(", ") : e.about),
    mailed2 = (e) => (e.state === "sent" ? `Emailed ${day(e.emailed_at.slice(0, 10))}` : STATE[e.state] || "");
  // how many are not read
  function seen(n) {
    D.pages.new = n;
    K.unread(n);
    top();
    const b = $("pall");
    if (b) b.hidden = !n;
  }
  function openAlert(id) {
    const e = pages.find((x) => x.id === id);
    preview("page_changes", { id });
    if (e && !e.new) return;
    api(`${BASE}new/`, { body: { id } })
      .then((r) => {
        const b = document.querySelector(`#pgs [data-id="${id}"]`);
        if (e) e.new = false;
        if (b) {
          b.classList.remove("new");
          const s = b.querySelector(".pt > .sr");
          if (s) s.remove();
        }
        seen(r.total);
      })
      .catch(bad);
  }
  function pageAlerts() {
    const el = $("pgs"),
      p = D.pages,
      total = p.events.total,
      off = site && !pagesAny();
    el.hidden = K.social || (!site && !total);
    if (el.hidden) return;
    const last = site && p.last_check ? `Last check ${day(p.last_check.slice(0, 10))}` : "",
      line = off
        ? total
          ? ""
          : "Know when a page changes, breaks or is hidden from Google"
        : !site
          ? ""
          : !p.own
            ? "Your pages are not checked yet"
            : total || p.failed
              ? ""
              : last
                ? `Nothing to report. ${last}`
                : "They show after the first check of your pages",
      act = off ? ["pon", "Turn on"] : site && !p.own ? ["pst", "Start checks"] : 0;
    const mails = pages.some((e) => e.state),
      k = mails ? "k5" : "k5 k6";
    el.innerHTML = `<div class="ch"><h3>Page changes</h3>${total ? `<span class="muted">${num(total)}</span>` : ""}${
      line ? `<span class="muted">${line}</span>` : ""
    }<span class="sp"></span>${total && !off && last && !p.failed ? `<span class="muted hs" style="padding-right:6px">${last}</span>` : ""}${
      total ? `<button class="lk" id="pall"${p.new ? "" : " hidden"}>Mark all as read</button>` : ""
    }${act ? `<button class="pill" id="${act[0]}">${act[1]}</button>` : ""}</div>${
      site && p.failed
        ? `<div class="ok0">${ico("alert")}<span>The last check failed on ${day(p.failed.at.slice(0, 10))}. ${esc(p.failed.why)}. ${
            p.last_check ? `Last good check ${day(p.last_check.slice(0, 10))}` : "No good check yet"
          }</span></div>`
        : ""
    }${
      total
        ? `<div class="ls${site ? "" : " st0"}"><div class="ev h ${k}">${
            site ? "" : "<span></span>"
          }<span></span><span class="hs">Found</span><span>Checked</span>${mails ? '<span class="hs">Email</span>' : ""}</div>${pages
            .map(
              (e) =>
                `<button type="button" class="ev${site ? "" : " s"} ${k}${e.new ? " new" : ""}" data-id="${e.id}">${place(e)}<span class="pt${
                  crit(e) ? " cr" : ""
                }">${e.new ? '<span class="sr">New. </span>' : ""}${ico(e.own ? (crit(e) ? "alert" : "page") : "competitors")}<span title="${esc(said(e))}"><span class="t">${esc(said(e))}</span>${
                  !also(e) || e.title.includes(also(e)) ? "" : `<span class="muted t" title="${esc(also(e))}">${esc(also(e))}</span>`
                }${mailed2(e) ? `<span class="muted why">${mailed2(e)}</span>` : ""}</span></span><span class="hs muted t"${e.own ? ` title="${esc(found(e.counts))}"` : ""}>${e.own ? found(e.counts) : "Competitors"}</span><span class="muted">${day(
                  e.at.slice(0, 10),
                )}</span>${mails ? `<span class="hs muted t">${mailed2(e)}</span>` : ""}</button>`,
            )
            .join("")}</div>${
            pages.length < total
              ? `<div class="cf"><button class="lk">Show more</button><span>${num(pages.length)} of ${num(total)}</span></div>`
              : ""
          }`
        : ""
    }`;
    all(el, "[data-id]").forEach(
      (b) =>
        (b.onclick = () => openAlert(+b.dataset.id)),
    );
    const more = el.querySelector(".cf .lk");
    if (more)
      more.onclick = async () => {
        more.disabled = true;
        try {
          pages = pages.concat((await api(`${BASE}more/?kind=pages&offset=${pages.length}`)).items);
          pageAlerts();
        } catch (e) {
          more.disabled = false;
          bad(e);
        }
      };
    const press = (id, run) => {
      const b = $(id);
      if (b)
        b.onclick = async () => {
          b.disabled = true;
          try {
            await run();
          } catch (e) {
            bad(e);
          }
          b.disabled = false;
        };
    };
    press("pall", async () => {
      const r = await api(`${BASE}new/`, { body: { upto: Math.max(...pages.map((e) => e.id)) } });
      pages.forEach((e) => (e.new = false));
      seen(r.total);
      pageAlerts();
    });
    press("pon", async () => {
      const r = await api(BASE, { method: "PUT", body: { pages: { dashboard: true } } });
      settle("dashboard");
      show(r);
      toast("Page changes are on");
    });
    press("pst", async () => {
      await sapi("competitors/", {}, { body: { own: true, check: true }, state: false });
      toast("Checks started");
      await load();
    });
  }

  // choices on screen
  function form() {
    const f = $("mf"),
      o = {};
    if (!f) return o;
    all(f, "[data-sw]").forEach((b) => (o[b.dataset.sw] = b.getAttribute("aria-checked") === "true"));
    all(f, "[name]").forEach((i) => (o[i.name] = i.value));
    return o;
  }
  const typed = () => Object.fromEntries(Object.entries(form()).filter(([k, v]) => v !== saved[k])),
    settle = (...keys) => {
      const now = form();
      (keys.length ? keys : Object.keys(now)).forEach((k) => (saved[k] = now[k]));
    };

  // settings in one form
  function mail() {
    const kept = typed(),
      el = $("mail"),
      e = D.email,
      s = D.setting,
      c = D.counts,
      on = site && s.enabled && e.drops,
      pg = site && D.pages.setting,
      pon = site && pagesOn(),
      WATCH = site && [
        ["site_clicks", "Whole site clicks"],
        ["priority_groups", "Starred sections", c.groups, "topics/?view=groups"],
        ["priority_clusters", "Starred topics", c.clusters, "topics/"],
        ["tracked_keywords", "Tracked keywords", c.keywords, "keywords/"],
      ];
    const row = (label, note, kind, key, v) =>
      `<div><span class="g">${label}<span class="muted${site && key === "pages" ? "" : " hs"}">${note}</span></span><button type="button" class="lk" data-pv="${kind}" aria-label="Preview ${label}">Preview</button>${sw(
        v,
        label,
        key,
      )}</div>`;
    const drops = row(
        "Drop alerts",
        "Every day, when something dropped",
        "drop_alerts",
        "drops",
        site ? on : e.drops,
      ),
      changes = row(
        site ? "Send by email" : "Page changes",
        "One email for each check",
        "page_changes",
        "pages",
        site ? pon : e.pages,
      ),
      here = () =>
        `<div class="hd0"><span class="g">Page changes<span class="muted">Pages are checked once a day</span></span></div><div><span class="g">Show in the dashboard<span class="muted hs">A number on the Alerts button</span></span>${sw(
          pg.dashboard,
          "Show in the dashboard",
          "dashboard",
        )}</div>`,
      weekly = row("Weekly indexing report", "Mondays, all sites", "weekly_indexing", "weekly", e.weekly),
      pair = (...x) =>
        `<div class="c2"${x.length > 1 ? "" : ' style="grid-template-columns:1fr"'}>${x.map((h) => `<div>${h}</div>`).join("")}</div>`,
      op = (h) => `<div class="op">${h}</div>`,
      add = (to, text) =>
        `<a class="lk" style="line-height:24px;display:inline-block" href="${go(to)}">${text}</a>`,
      note = (n) => `<span class="muted">${n}</span>`;
    const watch = () =>
        `<div class="op sub" id="ro">${WATCH.map(
          ([k, l, n, h]) =>
            `<div><span class="g">${l}${n == null ? "" : n ? note(num(n)) : add(h, "Add")}</span>${sw(s[k], l, k)}</div>`,
        ).join("")}</div>`,
      limits = () =>
        `<h4>Limits</h4>${op(
          LIMITS.map(
            ([k, l, u]) =>
              `<div><label for="l-${k}">${l}</label><input class="in" id="l-${k}" name="${k}" type="number" inputmode="numeric" min="${
                D.limits[k][0]
              }" max="${D.limits[k][1]}" step="1" required value="${s[k]}"><span class="un">${u}</span></div>`,
          ).join(""),
        )}<p class="muted" style="margin:10px 0 0;font-size:13px">A keyword with ${num(
          s.min_clicks,
        )} clicks or more is never skipped. After an alert, the same item stays quiet for ${D.rules.quiet_days} days.</p>`,
      what = () =>
        `<div class="op sub" id="rp"><div><label for="lv">Tell me about</label><select class="in" id="lv" name="level">${LEVELS.map(
          ([k, l]) => `<option value="${k}"${k === pg.level ? " selected" : ""}>${l}</option>`,
        ).join("")}</select></div><div><span class="g">Broken links</span>${sw(
          pg.broken_links,
          "Broken links",
          "broken_links",
        )}</div><div><span class="g">Competitor changes${
          D.pages.rivals ? note("Once a day") : add("competitors/", "Add one")
        }</span>${sw(pg.competitors, "Competitor changes", "competitors")}</div></div>`,
      counts = `<h4>What counts</h4><dl class="wc">${COUNTS.map(
        ([l, t]) => `<div><dt>${l}</dt><dd>${t}</dd></div>`,
      ).join("")}</dl>`,
      checks =
        site && !D.index_enabled
          ? `<div><span class="g muted" style="font-weight:400">Indexing checks are off, so this site is not in it</span><a class="lk" style="line-height:32px" href="${go(
              "indexing/",
            )}">Turn on</a></div>`
          : "";
    el.innerHTML = `<form id="mf" novalidate style="display:contents"><div class="ch"><h3>${site ? "Alert settings" : "Email me"}</h3><span class="sp"></span></div><div class="ad"><label class="muted" for="ad">Send to</label><input class="in" id="ad" type="email" name="address" maxlength="254" placeholder="you@example.com" autocomplete="email" spellcheck="false" value="${esc(
      e.address,
    )}"></div>${
      site
        ? pair(op(drops) + watch(), limits()) + `<div${K.social ? " hidden" : ""}>${pair(op(here() + changes) + what(), counts) + pair(op(weekly + checks))}</div>`
        : pair(op(drops + changes + weekly))
    }<div class="bt"><button class="go" id="save">Save</button><button type="button" class="pill" id="mt"${
      e.ready ? "" : ' disabled data-tip="Emails are off"'
    }>Send a test</button>${
      site
        ? `<button type="button" class="pill" id="chk"${s.enabled ? "" : " disabled"}>${ico("refresh")}Check now</button>${
            s.enabled ? "" : '<span class="muted">Check now looks for drops. Turn on drop alerts first</span>'
          }`
        : ""
    }</div></form>`;
    const f = $("mf"),
      at = (k) => el.querySelector(`[data-sw="${k}"]`),
      is = (k) => at(k).getAttribute("aria-checked") === "true",
      paint = () => {
        if (!site) return;
        $("ro").classList.toggle("off", !is("drops"));
        $("rp").classList.toggle("off", !is("pages") && !is("dashboard"));
      };
    all(el, ".sws").forEach(
      (b) =>
        (b.onclick = () => {
          b.setAttribute("aria-checked", b.getAttribute("aria-checked") !== "true");
          paint();
        }),
    );
    saved = form();
    Object.entries(kept).forEach(([k, v]) => {
      if (at(k)) at(k).setAttribute("aria-checked", v);
      else if (f[k]) f[k].value = v;
    });
    paint();
    const put = async () => {
      const wrong = site && LIMITS.find(([k]) => !f[k].checkValidity());
      if (wrong) {
        const [lo, hi] = D.limits[wrong[0]];
        toast(`Pick a number from ${num(lo)} to ${num(hi)}`, 1);
        f[wrong[0]].focus();
        return 0;
      }
      const o = { email: { weekly: is("weekly") } };
      if (f.address) {
        if (f.address.value.trim() && !f.address.checkValidity()) {
          toast("Check the email address", 1);
          f.address.focus();
          return 0;
        }
        o.email.address = f.address.value.trim();
      }
      if (site) {
        o.setting = {};
        if (is("drops") !== on) o.setting.enabled = is("drops");
        WATCH.forEach(([k]) => (o.setting[k] = is(k)));
        LIMITS.forEach(([k]) => (o.setting[k] = +f[k].value));
        o.pages = { dashboard: is("dashboard"), level: f.level.value, broken_links: is("broken_links"), competitors: is("competitors") };
        if (is("pages") !== pon) o.pages.enabled = is("pages");
      } else Object.assign(o.email, { drops: is("drops"), pages: is("pages") });
      try {
        const r = await api(BASE, { method: "PUT", body: o });
        settle();
        show(r);
        return 1;
      } catch (x) {
        bad(x);
        return 0;
      }
    };
    f.onsubmit = async (x) => {
      x.preventDefault();
      $("save").disabled = true;
      if (await put()) toast("Saved");
      if ($("save")) $("save").disabled = false;
    };
    $("mt").onclick = async () => {
      if (f.address && f.address.value.trim() !== (e.address || "") && !(await put())) return;
      try {
        toast(`Sent to ${(await api(`email/test/${site ? `?site=${site}` : ""}`, { method: "POST" })).to}`);
      } catch (x) {
        bad(x);
      }
    };
    if ($("chk"))
      $("chk").onclick = async () => {
        if (!(await put())) return;
        try {
          const n = (await sapi("alerts/check/", {}, { method: "POST", state: false })).fired.length;
          toast(n ? `${num(n)} new ${n === 1 ? "alert" : "alerts"}` : "No new drops");
          load();
        } catch (x) {
          bad(x);
        }
      };
    all(el, "[data-pv]").forEach(
      (b) =>
        (b.onclick = () => {
          const keys = (site && CHOICES[b.dataset.pv]) || [],
            now = form(),
            t = typed(),
            say = (v) => (v === true ? "1" : v === false ? "0" : v);
          preview(b.dataset.pv, keys.some((k) => k in t) ? Object.fromEntries(keys.map((k) => [k, say(now[k])])) : {});
        }),
    );
  }
  async function preview(kind, q) {
    const title = MAILS[kind],
      d = dialog(
        "em",
        "dr wd",
        `<div class="dw"><div class="ch"><h3>${title}</h3><span class="sp"></span><button class="ib" data-close aria-label="Close">${ico(
          "close",
        )}</button></div><div class="db">${skel(8)}</div></div>`,
      ),
      box = d.querySelector(".db");
    try {
      const f = document.createElement("iframe");
      f.title = title;
      f.setAttribute("sandbox", "allow-popups allow-popups-to-escape-sandbox");
      f.srcdoc = (await api(`${BASE}preview/${kind}/?${new URLSearchParams(q)}`)).html.replace("</head>", '<base target="_blank"></head>');
      box.style.overflow = "hidden";
      box.replaceChildren(f);
    } catch (e) {
      box.innerHTML = empty(esc(e.message));
    }
  }

  const lit = (s, part) =>
    part === "dashboard" ? s.pages.dashboard : s[part].enabled && D.email[part === "pages" ? "pages" : "drops"];
  function table() {
    const el = $("sites"),
      off = [
        ["pages", "Page change emails are"],
        ["setting", "Drop alert emails are"],
      ].filter(([p]) => D.sites.some((s) => s[p].enabled && !lit(s, p)));
    el.hidden = !D.sites.length;
    el.innerHTML = `<div class="ch"><h3>Sites</h3><span class="muted">${num(D.sites.length)}</span>${info(
      "Sites with Google data",
    )}</div><div class="ls"><div class="st1 h"><span></span><span>Drops by email</span><span>Pages in dashboard</span><span>Pages by email</span><span class="hs r">Clicks drop by</span><span class="hs r">Skip under</span><span class="hs r">Keyword drops</span><span class="hs r">Skip under</span><span class="r">Drops</span></div>${D.sites
      .map((s, i) => {
        const v = s.setting,
          z = lit(s, "setting") ? "" : " n0";
        return `<div class="st1"><a class="do" href="${go("alerts/", s.domain)}">${fav(s.domain)}<span class="t">${esc(
          K.nm(s.domain),
        )}</span></a><span>${sw(lit(s, "setting"), `Drop alerts for ${K.nm(s.domain)}`, `${i} setting`)}</span>${
          s.pages.own
            ? `<span>${sw(lit(s, "dashboard"), `Show page changes of ${s.domain} in the dashboard`, `${i} dashboard`)}</span><span>${sw(
                lit(s, "pages"),
                `Email page changes of ${s.domain}`,
                `${i} pages`,
              )}</span>`
            : K.isSocial(s.domain) ? '<span class="two"></span>' : `<span class="two"><span class="muted">Not checked yet</span><button class="lk" data-own="${i}" aria-label="Start checks of ${esc(K.nm(s.domain))}">Start checks</button></span>`
        }<span class="hs r${z}">${
          v.drop_pct
        }%</span><span class="hs r${z}">${num(v.min_clicks)} clicks</span><span class="hs r${z}">${v.position_drop} ${
          v.position_drop === 1 ? "place" : "places"
        }</span><span class="hs r${z}">${num(v.min_impressions)} impressions</span><span class="r${s.drops.length ? "" : " n0"}">${num(
          s.drops.length,
        )}</span></div>`;
      })
      .join("")}</div>${off
      .map(([p, t]) => `<div class="rl0"><span>${t} off for your account, so no site sends them</span><button class="lk" data-acc="${p}">Turn on</button></div>`)
      .join("")}`;
    const press = (b, run) =>
      (b.onclick = async () => {
        b.disabled = true;
        try {
          await run();
        } catch (e) {
          b.disabled = false;
          bad(e);
        }
      });
    all(el, "[data-own]").forEach((b) =>
      press(b, async () => {
        const s = D.sites[b.dataset.own];
        await api(`s/${s.domain}/competitors/`, { body: { own: true, check: true } });
        s.pages.own = true;
        toast("Checks started");
        table();
      }),
    );
    all(el, "[data-acc]").forEach((b) =>
      press(b, async () => {
        const k = b.dataset.acc === "pages" ? "pages" : "drops",
          r = await api(BASE, { method: "PUT", body: { email: { [k]: true } } });
        settle(k);
        show(r);
      }),
    );
    all(el, ".sws").forEach(
      (b) =>
        (b.onclick = async () => {
          const [i, part] = b.dataset.sw.split(" "),
            s = D.sites[i],
            was = lit(s, part),
            here = part === "dashboard",
            key = part === "setting" ? "setting" : "pages",
            others = here ? 0 : D.sites.filter((x) => x !== s && x[part].enabled && !lit(x, part)).length;
          b.setAttribute("aria-checked", !was);
          try {
            const r = await api(`s/${s.domain}/alerts/`, { method: "PUT", body: { [key]: { [here ? "dashboard" : "enabled"]: !was } } });
            s.setting = r.setting;
            s.pages = { ...r.pages.setting, own: r.pages.own };
            D.email = r.email;
            toast(
              here
                ? `Page changes ${was ? "no longer show" : "show"} in the dashboard`
                : `${part === "pages" ? "Page change" : "Drop alert"} emails are ${was ? "off" : "on"}${
                    !was && others ? ` for ${num(others + 1)} sites` : ""
                  }`,
            );
            if (here) await load();
            else settle(part === "pages" ? "pages" : "drops");
            top();
            table();
            mail();
          } catch (e) {
            b.setAttribute("aria-checked", was);
            bad(e);
          }
        }),
    );
  }
  function top() {
    const e = D.email,
      fresh = D.pages.new ? `<span class="muted">${num(D.pages.new)} new</span>` : "";
    if (site) {
      const s = D.setting,
        whole = D.window && [...D.steady, ...D.drops].find((x) => x.kind === "site");
      kpis($("kp"), [
        ["Drops, latest week", D.window ? num(rows.length) : "-", "", "The last 7 days of Google data"],
        ["Clicks, latest week", whole ? num(whole.after) : "-", whole ? delta(whole.after, whole.before, "pct") : ""],
        ["Past drop alerts", num(D.events.total)],
        ...(K.social ? [] : [["Page changes", num(D.pages.events.total), fresh]]),
        ["Alerts", s.enabled ? (pagesAny() ? "On" : "Drops only") : pagesAny() ? "Pages only" : "Off"],
      ]);
      $("cta").hidden = s.enabled && e.drops;
      $("cta").lastChild.textContent = pagesAny() ? "Turn on drop alerts" : "Turn on alerts";
    } else
      kpis($("kp"), [
        ["Drops, latest week", num(rows.length), "", "Each site's last 7 days of Google data"],
        [
          "Sites with drops",
          num(D.sites.filter((s) => s.drops.length).length),
          `<span class="muted">of ${num(D.sites.length)} ${D.sites.length === 1 ? "site" : "sites"}</span>`,
        ],
        ["Past drop alerts", num(D.events.total)],
        ["Page changes", num(D.pages.events.total), fresh],
        [
          "Alerts on",
          num(D.sites.filter((s) => lit(s, "setting") || (s.pages.own && (s.pages.dashboard || lit(s, "pages")))).length),
          `<span class="muted">of ${num(D.sites.length)} ${D.sites.length === 1 ? "site" : "sites"}</span>`,
        ],
      ]);
    $("wn").hidden = e.ready;
    if (e.ready) return;
    $("wn").innerHTML = `<span>Emails are not on yet. Alerts still show here.</span>${
      e.env.length ? '<button class="lk">Set up email</button>' : ""
    }`;
    const b = $("wn").querySelector("button");
    if (b)
      b.onclick = () =>
        dialog(
          "st",
          "sm",
          `<div class="fm"><h3 style="margin:0">Set up email</h3><p style="margin:0">Add these to the .env file on the server, then restart the app.</p><ul class="vars">${e.env
            .map((x) => `<li><code>${esc(x)}</code></li>`)
            .join("")}</ul><div class="end"><button class="pill" data-close>Close</button></div></div>`,
        );
  }
  function show(r) {
    D = r;
    rows = site
      ? r.drops
      : r.sites
          .flatMap((s) => s.drops.map((e) => ({ ...e, domain: s.domain, win: s.window })))
          .sort((a, b) => weight(b) - weight(a));
    if (events.length < r.events.items.length || !events.some((e) => e.id === (r.events.items[0] || {}).id))
      events = r.events.items;
    const first = r.pages.events.items;
    if (pages.length < first.length || !pages.some((e) => e.id === (first[0] || {}).id)) pages = first;
    else pages = pages.map((e) => first.find((x) => x.id === e.id) || e);
    if (!D.pages.new) pages.forEach((e) => (e.new = false));
    top();
    K.unread(D.pages.new);
    drops();
    pageAlerts();
    recent();
    if (!site) table();
    mail();
  }
  async function load() {
    try {
      show(await api(BASE));
    } catch (e) {
      $("now").innerHTML = empty(esc(e.message), '<button class="pill" id="again">Try again</button>');
      $("again").onclick = load;
      ["kp", "sites", "mail", "pgs", "rec"].forEach((i) => $(i) && ($(i).hidden = true));
      return;
    }
    ["kp", "sites", "mail"].forEach((i) => $(i) && ($(i).hidden = i === "sites" && !D.sites.length));
  }
  $("kp").innerHTML = skel(5, "kpi");
  K.hold(["now"], 6);
  K.hold(["pgs"], 1);
  K.hold(["mail"], 6);
  if ($("sites")) K.hold(["sites"], 4);
  if ($("cta"))
    $("cta").onclick = async () => {
      $("cta").disabled = true;
      try {
        const r = await api(BASE, {
          method: "PUT",
          body: { setting: { enabled: true }, ...(pagesAny() || K.social ? {} : { pages: { dashboard: true } }) },
        });
        settle("drops", "dashboard");
        show(r);
        toast("Alerts are on");
      } catch (e) {
        bad(e);
      }
      $("cta").disabled = false;
    };
  if (site) K.fresh("google");
  const one = +K.qs.get("alert");
  load().then(() => {
    if (!one || !D) return;
    K.set({ alert: null });
    openAlert(one);
  });
})();
