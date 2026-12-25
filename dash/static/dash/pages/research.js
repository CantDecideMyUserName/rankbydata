(function () {
  const { $, esc, num, short, day, ico, qs, sapi, go, toast, empty, flag, failed, skel } = K,
    D = K.data;
  const SHOW = {
    ideas: { tab: "Ideas", job: "ideas", box: "A keyword, like running shoes", yes: "Get ideas", title: "Keyword ideas", brings: "See new keyword ideas with how many people search for each and how hard it is to rank" },
    questions: { tab: "Questions", job: "ideas", box: "A keyword, like running shoes", yes: "Get questions", title: "Questions people ask", brings: "See the questions people ask around a keyword, with searches a month" },
    site: { tab: "What a site ranks for", job: "site_keywords", box: K.site, yes: "Get keywords", title: "Keywords it ranks for", brings: "See the keywords any website ranks for, with its position and visits" },
    gap: { tab: "Competitor gap", job: "compare", box: "A competitor, like example.com", yes: "Compare", title: "Keywords they have and you do not", brings: "See the keywords a competitor ranks for and you do not" },
  };
  let R = null,
    run = 0,
    off = () => {},
    kept = {};
  const show = () => (SHOW[qs.get("show")] ? qs.get("show") : "ideas"),
    state = (name) => kept[`${show()}|${R.q}|${R.country}|${name}`] || (kept[`${show()}|${R.q}|${R.country}|${name}`] = {}),
    word = (t) => go(`keyword/?${new URLSearchParams({ q: t })}`),
    google = (t) => `https://www.google.com/search?${new URLSearchParams({ q: t, pws: 0 })}`,
    dash = '<span class="z">-</span>';

  function tabs() {
    $("tb").innerHTML = Object.entries(SHOW)
      .map(([k, x]) => `<a href="?show=${k}" data-t="${k}"${k === show() ? ' aria-current="page"' : ""}>${x.tab}</a>`)
      .join("");
    $("tb").scrollLeft = $("tb").querySelector("[aria-current]").offsetLeft - 40;
  }
  $("tb").onclick = (e) => {
    const a = e.target.closest("a");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    const word = (k) => k === "ideas" || k === "questions",
      same = word(a.dataset.t) && word(show());
    move({ show: a.dataset.t, q: same ? qs.get("q") : null });
  };
  // address first, then the page
  function move(o) {
    Object.entries(o).forEach(([k, v]) => (v ? qs.set(k, v) : qs.delete(k)));
    K.address(`?${qs}`, 1);
    return load();
  }
  K.onBack(() => {
    [...qs.keys()].forEach((k) => qs.delete(k));
    new URLSearchParams(location.search).forEach((v, k) => qs.append(k, v));
    load();
  });

  async function load() {
    const n = ++run;
    tabs();
    if (!R || R.show !== show()) {
      $("wr").innerHTML = `<section class="card full">${skel(12)}</section>`;
      if (!R) $("rf").innerHTML = "";
    }
    const ask = { show: show() };
    ["q", "country", "language"].forEach((k) => qs.get(k) && (ask[k] = qs.get(k)));
    let r;
    try {
      r = await sapi("keyword-research/", ask, { state: false });
    } catch (e) {
      if (n !== run) return;
      if (e.code === "bad_input" && R) {
        toast(e.message, 1);
        return R;
      }
      R = null;
      failed($("wr"), e, () => (qs.delete("q"), load()));
      return;
    }
    if (n !== run) return;
    R = r;
    form();
    draw();
    return r;
  }

  function form() {
    const f = $("rf"),
      x = SHOW[R.show],
      p = D.places(R, R),
      can = R.keys.tools[x.job] && R.keys.spend;
    // nothing to look up without a key
    f.hidden = !R.keys.tools[x.job] && (R.show === "gap" || R.show === "site") && (!R.q || R.q === K.site);
    const on = f.contains(document.activeElement) && document.activeElement.name;
    f.innerHTML = `<input class="in" type="search" name="q" maxlength="80" placeholder="${esc(x.box)}" aria-label="${R.show === "site" || R.show === "gap" ? "Website" : "Keyword"}" value="${esc(R.q)}" spellcheck="false" autocapitalize="none">${p.country}${p.language}<button class="go">${ico(can ? "search" : "filter")}${can ? x.yes : "Search"}</button>`;
    f.onsubmit = async (e) => {
      e.preventDefault();
      const q = f.q.value.trim();
      if (!q && R.show !== "site") return f.q.focus();
      const same = q === R.q && f.country.value === R.country && f.language.value === R.language,
        r = same ? R : await move({ q, country: f.country.value, language: f.language.value });
      // only a press asks the tool
      if (r && r.keys.spend && r.keys.tools[SHOW[r.show].job] && (same || !r.result)) ask();
    };
    f.country.onchange = f.language.onchange = () => move({ country: f.country.value, language: f.language.value });
    if (on === "country" || on === "language") f[on].focus();
  }
  const field = () => ({ ideas: { keyword: R.q, kind: "ideas" }, questions: { keyword: R.q, kind: "questions" }, site: { domain: R.q || K.site }, gap: { rival: R.q } })[R.show],
    place = () => `${esc(R.country_name)}, ${esc((R.languages.find((l) => l[0] === R.language) || ["", ""])[1])}`;
  function ask() {
    const x = SHOW[R.show],
      on = R.result ? R.result.limit : 100;
    D.ask({
      title: { ideas: `Ideas for "${esc(R.q)}"`, questions: `Questions about "${esc(R.q)}"`, site: `What ${esc(R.q || K.site)} ranks for`, gap: `Compare with ${esc(R.q)}` }[R.show],
      text: `For ${place()}.`,
      job: x.job,
      yes: x.yes,
      fields: `<label>How many keywords<select class="in" name="limit">${R.limits.map((n) => `<option value="${n}"${n === on ? " selected" : ""}>Up to ${num(n)}</option>`).join("")}</select></label>`,
      body: (f) => ({ ...field(), country: R.country, language: R.language, limit: +f.limit.value }),
      done: (j) => {
        if (!j) return load();
        R.jobs = [j];
        progress();
      },
    });
  }
  function progress() {
    off();
    const j = R.jobs[0],
      el = $("rw");
    if (!el) return;
    el.hidden = !j;
    // one message at a time
    if ($("na")) $("na").hidden = !!j && j.state !== "failed";
    if (j) off = D.watch(el, j, (end) => end.state !== "failed" && load());
  }

  async function track(words, b) {
    if (b) b.disabled = true;
    try {
      const r = await sapi("tracked-keywords/", {}, { method: "POST", body: { keywords: words.join("\n") }, state: false });
      toast(r.added.length ? `${num(r.added.length)} ${r.added.length === 1 ? "keyword" : "keywords"} added to Tracked keywords` : "You track this already");
      const set = new Set(words.map((w) => w.toLowerCase()));
      [R.result, R.own].forEach((t) => t && t.rows.forEach((x) => set.has(x.keyword.toLowerCase()) && (x.tracked = true)));
      return true;
    } catch (e) {
      toast(e.message, 1);
      if (b) b.disabled = false;
    }
  }
  const name = {
      k: "keyword", l: "Keyword", c: "nc", up: 1,
      v: (r) => r.keyword,
      h: (r) => `<span class="t0"><a class="t" href="${esc(r.ours || r.ours_now ? word(r.keyword) : google(r.keyword))}"${r.ours || r.ours_now ? "" : ' target="_blank" rel="noopener"'} title="${esc(r.keyword)}">${esc(r.keyword)}</a>${r.intent && r.intent.length ? D.intent(r.intent) : ""}</span>${r.url ? `<span class="ds"><a class="t" href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.url.replace(/^https?:\/\/(www\.)?/, ""))}</a></span>` : ""}`,
    },
    add = {
      k: "track", l: "", w: 96, c: "k0",
      h: (r) => (r.tracked ? '<span class="muted">Tracked</span>' : K.boot.role === "viewer" ? "" : `<button class="tb0" type="button" data-tr="${esc(r.keyword)}" aria-label="Track ${esc(r.keyword)}">${ico("plus")}<span>Track</span></button>`),
    };
  function list(id, o) {
    const el = $(id);
    D.grid(el, {
      find: "Search keywords",
      words: (r) => `${r.keyword} ${r.url || ""}`,
      cls: `kwt${id === "rr" && R.result.engine === "Bing" ? " bv" : ""}`,
      id: (r) => (r.tracked || K.boot.role === "viewer" ? "" : r.keyword),
      act: (a, sel, clear) => {
        a.innerHTML = `<b>${num(sel.size)} ticked</b><span class="sp"></span><button class="pill" type="button">${ico("target")}Track ${sel.size === 1 ? "it" : "them"}</button><button class="ib" type="button" aria-label="Clear ticks" data-tip="Clear ticks">${ico("close")}</button>`;
        a.querySelector(".pill").onclick = async (e) => {
          const words = [...sel];
          if (await track(words, e.currentTarget)) {
            clear();
            lists();
          }
        };
        a.querySelector(".ib").onclick = clear;
      },
      wire: (bd) =>
        bd.querySelectorAll("[data-tr]").forEach(
          (b) =>
            (b.onclick = async () => {
              if (await track([b.dataset.tr], b)) lists();
            }),
        ),
      ...o,
    });
  }
  const pos = (v) => (v == null ? dash : num(v)),
    average = (v) => (v == null ? dash : v.toFixed(1));

  function found() {
    const t = R.result,
      x = SHOW[R.show],
      site = R.show === "site" || R.show === "gap",
      bing = t.engine === "Bing",
      has = (k) => t.rows.some((r) => r[k] != null);
    list("rr", {
      title: x.title,
      sub: `${t.total != null && t.total > t.rows.length ? `${num(t.rows.length)} of ${num(t.total)}` : num(t.rows.length)}, from ${esc(t.tool)}, ${day(t.got.slice(0, 10))}`,
      extra: R.keys.spend && R.keys.tools[x.job] ? `<button class="pill ex" type="button" id="rm" data-tip="Get more or newer">${ico("refresh")}<span class="hs">${t.rows.length ? "Get more" : "Ask again"}</span></button>` : "",
      rows: t.rows,
      state: state("found"),
      by: has("traffic") ? "traffic" : "volume",
      empty: R.show === "gap" ? "You rank for everything they rank for" : `${bing ? "Bing" : esc(t.tool)} knows no ${R.show === "questions" ? "questions" : "keywords"} for this`,
      next: site ? "" : "<span>Try fewer words, or another country.</span>",
      cols: [
        name,
        site && { k: "position", l: R.show === "gap" ? "Their position" : "Position", w: 128, c: "p2", up: 1, v: (r) => r.position, h: (r) => pos(r.position) },
        { k: "volume", l: bing ? "Bing volume" : "Volume", w: bing ? 132 : 104, c: "x m1", v: (r) => r.volume, h: (r) => (r.volume == null ? dash : num(r.volume)), t: bing ? `Searches on Bing in ${t.days} days, not Google` : "Searches a month" },
        has("difficulty") && { k: "difficulty", l: "Difficulty", w: 116, c: "p2", up: 1, v: (r) => r.difficulty, h: (r) => D.difficulty(r.difficulty), t: "How hard it is to reach the first page, 0 to 100" },
        has("cpc") && { k: "cpc", l: "Click price", w: 112, c: "p1", v: (r) => r.cpc, h: (r) => D.usd(r.cpc), t: "What advertisers pay for one click, in US dollars" },
        has("traffic") && { k: "traffic", l: "Visits", w: 92, c: "p1", v: (r) => r.traffic, h: (r) => (r.traffic == null ? dash : num(r.traffic)), t: "Visits a month this keyword brings them, an estimate" },
        { k: "ours", l: "Your position", w: 128, c: "p2", up: 1, v: (r) => r.ours_now && r.ours_now.position, h: (r) => (r.ours_now ? average(r.ours_now.position) : dash), t: "From Search Console, last 3 months" },
        { k: "seen", l: "Your clicks", w: 112, c: "p1", v: (r) => r.ours_now && r.ours_now.clicks, h: (r) => (r.ours_now ? num(r.ours_now.clicks) : dash) },
        add,
      ],
      csv: [
        `${R.show}-${(R.q || K.site).replace(/[^a-z0-9]+/gi, "-")}`,
        ["keyword", bing ? "volume on Bing" : "volume", "difficulty", "click price", "their position", "their page", "your position", "your clicks"],
        (r) => [r.keyword, r.volume, r.difficulty, r.cpc, r.position, r.url, r.ours_now && r.ours_now.position, r.ours_now && r.ours_now.clicks],
      ],
    });
    if ($("rm")) $("rm").onclick = ask;
  }
  function own() {
    const o = R.own,
      asked = R.show === "questions";
    list("ro", {
      title: asked ? "Questions that already show your site" : R.q && R.show === "ideas" ? "Queries that already show your site" : "What your site ranks for now",
      note: "From Search Console, last 3 months. Free",
      sub: o.total > o.rows.length ? `Top ${num(o.rows.length)} of ${num(o.total)}` : num(o.total),
      rows: o.rows,
      state: state("own"),
      by: "impressions",
      per: R.result ? 10 : 50,
      empty: R.q ? `Nobody saw your site for queries with "${esc(R.q)}" in the last 3 months` : "No queries yet",
      next: R.q ? "" : "<span>They come from Search Console.</span>",
      cols: [
        name,
        { k: "position", l: "Position", w: 100, c: "x m1", up: 1, v: (r) => r.ours.position, h: (r) => average(r.ours.position) },
        { k: "clicks", l: "Clicks", w: 96, c: "p2", v: (r) => r.ours.clicks, h: (r) => num(r.ours.clicks) },
        { k: "impressions", l: "Impressions", w: 124, c: "p2", v: (r) => r.ours.impressions, h: (r) => num(r.ours.impressions) },
        add,
      ],
      csv: ["searches", ["keyword", "position", "clicks", "impressions"], (r) => [r.keyword, r.ours.position, r.ours.clicks, r.ours.impressions]],
    });
  }
  function lists() {
    if (R.result) found();
    if (R.own) own();
  }
  const total = () => {
    const L = R.result.rows,
      sum = L.reduce((n, r) => n + (r.volume || 0), 0),
      easy = L.some((r) => r.difficulty != null) && L.filter((r) => r.difficulty != null && r.difficulty < 30).length,
      ours = L.filter((r) => r.ours_now && r.ours_now.position && r.ours_now.position <= 10).length;
    return !L.length ? "" : `<div class="rsm${easy === false ? " t3" : ""}"><div><span>Keywords</span><strong>${num(L.length)}</strong></div><div><span>${R.result.engine === "Bing" ? "Searches on Bing" : "Searches a month"}</span><strong>${short(sum)}</strong></div>${easy === false ? "" : `<div><span>Easy, under 30</span><strong>${num(easy)}</strong></div>`}<div><span>You are in the top 10</span><strong>${num(ours)}</strong></div></div>`;
  };

  const about = () =>
    R.result.engine === "Bing"
      ? `<p class="why0">${R.result.rows.length ? "These are searches on" : "This comes from"} Bing, not Google, in the ${R.result.days} days before ${day(R.result.got.slice(0, 10), 1)}.${R.result.rows.length ? " Bing has fewer searches, so use the numbers to compare keywords." : ""}</p>`
      : "";

  function draw() {
    const x = SHOW[R.show],
      tool = R.keys.tools[x.job],
      past = R.recent.filter((r) => !(r.show === R.show && r.q === (R.q || K.site) && r.country === R.country)),
      need = R.show === "gap" && !R.q && !R.result;
    $("sub").innerHTML = "";
    $("wr").innerHTML =
      (tool ? "" : `<section class="card full">${D.none(R.keys, x.brings)}</section>`) +
      `<div class="full" id="rw" hidden></div>` +
      (R.result
        ? `<section class="card full"><div class="ch"><h3>${{ ideas: "Ideas for", questions: "Questions about", site: "", gap: "Compared with" }[R.show]} ${esc(R.q || K.site)}</h3><span class="muted">${place()}</span></div>${about()}${total()}</section><section class="card tl full" id="rr"></section>`
        : tool && R.q
          ? `<section class="card full" id="na">${empty(tool.error && !R.jobs.length ? esc(tool.error) : `Not asked yet for "${esc(R.q)}" in ${esc(R.country_name)}`, R.keys.spend ? `<button class="pill" type="button" id="rg">${ico("search")}${x.yes}</button>` : "<span>Only people who can change this site can ask.</span>")}</section>`
          : tool && need
            ? `<section class="card full">${empty(R.rivals.length || R.above.sites.length ? "Pick a site below, or type any website above" : "Type a competitor's website above", R.rivals.length ? "" : `<a class="lk" href="${go("competitors/")}">Add your competitors</a>`)}</section>`
            : "") +
      ((R.show === "gap" || R.show === "site") && R.rivals.length
        ? `<section class="card full"><div class="ch"><h3>Your competitors</h3></div><div class="rc0">${R.rivals.map((d) => `<button type="button" data-go="${esc(d)}">${D.mark(d)}${esc(d)}</button>`).join("")}</div></section>`
        : "") +
      (R.above && R.above.sites.length
        ? `<section class="card full"><div class="ch"><h3>Sites above you on Google</h3>${K.info(`From the last check of ${num(R.above.of)} tracked keywords. The number is how many keywords they beat you for`)}</div><div class="rc0">${R.above.sites.map(([d, n]) => `<button type="button" data-go="${esc(d)}">${D.mark(d)}${esc(d)}<small>${num(n)}</small></button>`).join("")}</div></section>`
        : "") +
      (past.length
        ? `<section class="card full"><div class="ch"><h3>Asked before</h3>${K.info("Opening these is free, the answers are saved")}</div><div class="rc0">${past.map((r, i) => `<button type="button" data-p="${i}">${flag({ iso2: r.country })}${esc(r.q)}<small>${SHOW[r.show].tab}</small></button>`).join("")}</div></section>`
        : "") +
      (R.own ? '<section class="card tl full" id="ro"></section>' : "");
    if ($("rg")) $("rg").onclick = ask;
    $("wr").querySelectorAll("[data-go]").forEach((b) => (b.onclick = async () => {
      const r = await move({ q: b.dataset.go });
      if (r && !r.result && r.keys.spend && r.keys.tools[x.job]) ask();
    }));
    $("wr").querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => {
      const r = past[+b.dataset.p];
      move({ show: r.show, q: r.q, country: r.country, language: r.language });
      scrollTo(0, 0);
    }));
    lists();
    progress();
  }
  load();
})();
