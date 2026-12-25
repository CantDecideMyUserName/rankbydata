(() => {
  "use strict";
  const { $, boot, cols, day, delta, drawer, empty, ends, esc, ga, go, ico, info, kpis, menu, mid, num, pc } = K,
    { qs, sapi, save, seg, set, short, site, spark, stat, toast, tools } = K,
    F = K.form;
  const RANGES = [
      ["7d", "Last 7 days"],
      ["28d", "Last 28 days"],
      ["3m", "Last 3 months"],
      ["6m", "Last 6 months"],
      ["12m", "Last 12 months"],
    ],
    COLOR = { search: "var(--p)", person: "var(--p800)", training: "var(--p300)", other: "var(--off)" },
    LOGO = { openai: "chatgpt", google: "gemini", microsoft: "copilot", anthropic: "claude", perplexity: "perplexity" },
    CODES = {
      200: "Got the page",
      301: "Moved for good",
      302: "Moved for now",
      304: "Not changed since the last visit",
      307: "Moved for now",
      308: "Moved for good",
      401: "Asked to log in",
      403: "Refused",
      404: "Not found",
      410: "Removed",
      429: "Too many visits",
      499: "The bot left first",
      500: "Server error",
      502: "Server error",
      503: "Server not ready",
      504: "Server too slow",
    },
    BIG = 12;
  let D = null,
    AI = null,
    run = 0,
    timer,
    polls = 0,
    busy = false,
    said = boot.messages.filter((m) => m.keep).map((m) => m.text).join(" ");
  const open = { who: false, pages: false, wrong: false };
  const many = (n, one, more) => `${num(n)} ${n === 1 ? one : more}`,
    call = (p, o, q) => sapi(`bots/${p || ""}`, q || {}, { state: false, ...o }),
    means = (c) =>
      CODES[c] || (c < 200 || c >= 499 ? "Server error" : c < 300 ? "Got the page" : c < 400 ? "Moved" : "Refused"),
    good = (c) => (c >= 200 && c < 300) || +c === 304,
    logo = (company) => ga.logo(LOGO[company]),
    bot = (id) => D.bots.find((b) => b.id === id) || { id, name: id, company: "" },
    by = () => (qs.get("by") === "company" ? "company" : "purpose"),
    range = () => (qs.get("start") && qs.get("end") ? "custom" : qs.get("range") || "28d"),
    params = () => ({
      range: range() === "custom" ? null : range(),
      start: qs.get("start"),
      end: qs.get("end"),
      source: qs.get("source"),
    }),
    show = (id, on) => ($(id).hidden = !on),
    last = (d) => day(d, d.slice(0, 4) !== D.last.slice(0, 4));
  const proof = (b) =>
    b.real === b.visits
      ? `<span class="ok0 ok2" data-tip="The address belongs to ${esc(D.companies[b.company])}">${ico("check")}<span class="sr">Address checked</span></span>`
      : `<span class="sy" data-tip="${esc(why(b))}">${b.real ? "partly checked" : "says it is"}</span>`;
  const why = (b) =>
    b.real
      ? `${pc(b.real / b.visits)} came from an address of ${D.companies[b.company]}. The rest only says so by name`
      : `It gives this name. The address is not on a list of ${D.companies[b.company]}, so nobody can say if it is real`;
  const codes = (b) => Object.entries(b.codes).sort((x, y) => y[1] - x[1]);
  const share = (n, all) => (n / all < 0.01 ? "&lt;1%" : `${Math.round((100 * n) / all)}%`);
  const answers = (b) =>
    `<span class="cds" data-tip="${esc(codes(b).map(([c, n]) => `${c} ${means(c)}: ${num(n)}`).join("|"))}">${codes(b)
      .slice(0, 3)
      .map(([c, n]) => `<span><b>${c}</b> ${share(n, b.visits)}</span>`)
      .join("")}</span>`;
  const logos = (bots) => {
    const c = {};
    Object.entries(bots).forEach(([id, n]) => (c[bot(id).company] = (c[bot(id).company] || 0) + n));
    return `<span class="wh">${Object.entries(c)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 3)
      .map(
        ([k, n]) =>
          `<span data-tip="${esc(`${D.companies[k] || "Bots"}: ${num(n)}`)}"><span class="sr">${esc(D.companies[k] || "Bots")}</span>${logo(k)}${short(n)}</span>`,
      )
      .join("")}</span>`;
  };
  const cut = (id, rows, total) => {
    const el = $(id);
    if (total <= BIG) return;
    el.insertAdjacentHTML(
      "beforeend",
      `<div class="cf"><button class="lk" type="button" style="margin:0">${open[id] ? "Show fewer" : `Show all ${num(Math.min(total, rows))}`}</button>${
        total > rows ? `<span class="ct">Top ${num(rows)} of ${num(total)}</span>` : ""
      }</div>`,
    );
    el.querySelector(".cf button").onclick = () => {
      open[id] = !open[id];
      draw();
    };
  };
  const head = (id, title, tip, more) =>
    ($(id).innerHTML = `<div class="ch"><h3>${title}</h3>${tip ? info(tip) : ""}<span class="sp"></span>${more || ""}<span class="tools"></span></div><div class="bd"></div>`) &&
    $(id).querySelector(".bd");

  function numbers() {
    const t = D.total,
      p = D.before,
      bad = (o) => o.refused + o.gone + o.failed,
      asked = D.bots.filter((b) => b.purpose === "person"),
      sum = (k) => asked.reduce((a, b) => a + (b[k] || 0), 0);
    kpis($("kp"), [
      ["Bot visits", short(t.visits), p ? delta(t.visits, p.visits, "clicks") : "", "Every address a known bot asked for"],
      ["Different bots", num(t.bots), p ? `<span class="dl flat">was ${num(p.bots)}</span>` : ""],
      [D.purposes.person.name, short(sum("visits")), p ? delta(sum("visits"), sum("before"), "clicks") : "", D.purposes.person.text],
      [
        "Did not get the page",
        t.visits ? pc(bad(t) / t.visits) : "-",
        "",
        `Refused: ${num(t.refused)}|Not found: ${num(t.gone)}|Server error: ${num(t.failed)}`,
      ],
      ["Fake visits", short(t.fakes), "", "They use the name of a bot, but come from another address. They are not counted in the other numbers"],
    ]);
  }
  function plot() {
    const G = Object.keys(D.purposes).filter((p) => D.bots.some((b) => b.purpose === p)),
      of = (p, i) => D.bots.reduce((a, b) => a + (b.purpose === p ? b.series[i] : 0), 0);
    $("lg").innerHTML = G.map((p) => `<span style="--c:${COLOR[p]}"><i></i>${D.purposes[p].name}</span>`).join("");
    if (!G.length) {
      $("plot").innerHTML = empty("No bots in these dates");
      return;
    }
    $("plot").innerHTML = `<div class="fig"></div>${ends(D.buckets)}`;
    cols(
      $("plot").firstChild,
      D.buckets.map((_, i) => G.map((p) => of(p, i))),
      G.map((p) => COLOR[p]),
      (i) =>
        `${ga.span(D.buckets[i])}|${
          G.filter((p) => of(p, i))
            .map((p) => `${D.purposes[p].name}: ${num(of(p, i))}`)
            .join("|") || "No bots"
        }`,
      innerWidth < 640 ? 190 : 240,
    );
    tools($("cc"), "AI bots by day", () =>
      save(
        `${site}-ai-bots-by-day.csv`,
        [["date", ...D.bots.map((b) => b.name)]].concat(
          D.buckets.map((x, i) => [x.start, ...D.bots.map((b) => b.series[i])]),
        ),
      ),
    );
  }
  function who() {
    const bd = head("who", "Who visits", "", '<div id="by" role="group" aria-label="Group by"></div>'),
      kind = by(),
      mx = Math.max(...D.bots.map((b) => b.visits), 1),
      all = (k) => D.bots.reduce((a, b) => a + (b[kind] === k ? b.visits : 0), 0),
      keys = (kind === "purpose" ? Object.keys(D.purposes) : Object.keys(D.companies).sort((a, b) => all(b) - all(a))).filter(all);
    seg(
      $("by"),
      [
        ["purpose", "By purpose"],
        ["company", "By company"],
      ],
      kind,
      (k) => set({ by: k === "company" ? k : null }),
    );
    bd.innerHTML = `<div class="ls"><div class="hd"><span></span><span>Visits</span><span>Pages</span><span>Answers it got</span><span>Last seen</span><span>Trend</span></div>${keys
      .map((k) => {
        const rows = D.bots.filter((b) => b[kind] === k),
          [name, text] =
            kind === "purpose"
              ? [D.purposes[k].name, D.purposes[k].text]
              : [D.companies[k], many(all(k), "visit", "visits")];
        return `<h4${kind === "purpose" ? ` style="--c:${COLOR[k]}"><i></i>` : ">"}${esc(name)}<small>${esc(text)}</small></h4>${rows
          .map(
            (b) =>
              `<button class="rw" type="button" data-k="${b.id}"><span class="nm" style="--w:${((100 * b.visits) / mx).toFixed(1)}%">${logo(b.company)}<span class="t">${esc(b.name)}</span>${proof(b)}</span><span class="vv">${short(b.visits)}${
                b.before == null ? "" : b.before ? delta(b.visits, b.before, "clicks") : '<span class="dl flat">new</span>'
              }</span><span class="vv">${num(b.pages)}</span>${answers(b)}<span class="muted">${last(b.last)}</span><span class="sp0">${spark(b.series, 160, 28)}</span></button>`,
          )
          .join("")}`;
      })
      .join("")}</div>`;
    bd.querySelectorAll(".rw").forEach((b) => (b.onclick = () => panel(bot(b.dataset.k))));
    tools($("who"), "AI bots", () =>
      save(
        `${site}-ai-bots.csv`,
        [["bot", "company", "purpose", "visits", "visits_before", "address_checked", "pages", "last_seen", "answers"]].concat(
          D.bots.map((b) => [
            b.name,
            D.companies[b.company],
            D.purposes[b.purpose].name,
            b.visits,
            b.before,
            b.real,
            b.pages,
            b.last,
            codes(b).map(([c, n]) => `${c}: ${n}`).join(", "),
          ]),
        ),
      ),
    );
  }
  const plain = (p) => p.replace(/\/+$/, "") || "/";
  const safe = (p) => {
    try {
      return decodeURI(p);
    } catch (e) {
      return p;
    }
  };
  const visits = (p) => AI && AI.get(plain(safe(p)));
  const people = (p) => {
    const v = visits(p);
    return v && v.n
      ? `<span class="wh">${Object.entries(v.who)
          .filter((x) => x[1])
          .sort((a, b) => b[1] - a[1])
          .slice(0, 2)
          .map((x) => ga.logo(x[0]))
          .join("")}<b style="font-weight:500;color:var(--ink)">${num(v.n)}</b></span>`
      : '<span class="muted">0</span>';
  };
  function pages() {
    const P = D.pages,
      rows = open.pages ? P.rows : P.rows.slice(0, BIG),
      mx = Math.max(...P.rows.map((r) => r.visits), 1),
      bd = head("pages", "Pages they read", D.pages_from ? `Pages are kept for ${D.keep_pages} days, so this list starts on ${day(D.pages_from, 1)}` : "");
    $("pages").classList.toggle("no", !AI);
    bd.innerHTML = rows.length
      ? `<div class="ls"><div class="hd"><span></span><span>Read by</span><span>Bot visits</span><span>${
          AI ? `<a href="${esc(go("ai-traffic/"))}" data-tip="Visits from people who came from an AI assistant">People from AI</a>` : ""
        }</span></div>${rows
          .map(
            (r, i) =>
              `<button class="rw" type="button" data-i="${i}"><span class="nm" title="${esc(r.path)}" style="--w:${((100 * r.visits) / mx).toFixed(1)}%">${mid(safe(r.path))}</span>${logos(r.bots)}<span class="vv">${num(r.visits)}</span><span class="vv">${AI ? people(r.path) : ""}</span></button>`,
          )
          .join("")}</div>`
      : empty("No page was read in these dates");
    bd.querySelectorAll(".rw").forEach((b) => (b.onclick = () => page(P.rows[b.dataset.i])));
    cut("pages", P.rows.length, P.total);
    tools($("pages"), "Pages bots read", () =>
      save(
        `${site}-pages-ai-bots-read.csv`,
        [["page", "bot_visits", ...(AI ? ["people_from_ai"] : []), "bots"]].concat(
          P.rows.map((r) => [r.path, r.visits, ...(AI ? [(visits(r.path) || { n: 0 }).n] : []), names(r.bots)]),
        ),
      ),
    );
  }
  const sorted = (bots) => Object.entries(bots).sort((a, b) => b[1] - a[1]);
  const names = (bots) => sorted(bots).map(([id, n]) => `${bot(id).name}: ${n}`).join(", ");
  function wrong() {
    const W = D.wrong,
      rows = open.wrong ? W.rows : W.rows.slice(0, BIG),
      mx = Math.max(...W.rows.map((r) => r.visits), 1);
    show("wrong", W.total);
    if (!W.total) return;
    const bd = head("wrong", "Pages they did not get", "The bot asked for this address and got no page");
    bd.innerHTML = `<div class="ls"><div class="hd"><span></span><span>Answer</span><span>Asked by</span><span>Bot visits</span></div>${rows
      .map(
        (r, i) =>
          `<button class="rw" type="button" data-i="${i}"><span class="nm" title="${esc(r.path)}" style="--w:${((100 * r.visits) / mx).toFixed(1)}%">${mid(safe(r.path))}</span><span class="vv">${r.status} <span class="muted" style="font-weight:400">${means(r.status)}</span></span>${logos(r.bots)}<span class="vv">${num(r.visits)}</span></button>`,
      )
      .join("")}</div>`;
    bd.querySelectorAll(".rw").forEach((b) => (b.onclick = () => page(W.rows[b.dataset.i])));
    cut("wrong", W.rows.length, W.total);
    tools($("wrong"), "Pages bots did not get", () =>
      save(
        `${site}-pages-ai-bots-did-not-get.csv`,
        [["page", "answer", "bot_visits", "bots"]].concat(W.rows.map((r) => [r.path, r.status, r.visits, names(r.bots)])),
      ),
    );
  }
  function fake() {
    show("fake", D.fakes.length);
    if (!D.fakes.length) return;
    head(
      "fake",
      "Fake bots",
      "Each company publishes the addresses its bots use. These visits came from other addresses, so somebody else used the name",
    ).innerHTML = `<div class="fk">${D.fakes
      .map((f) => `<span>${esc(f.name)} <b>${num(f.visits)}</b></span>`)
      .join("")}</div>`;
  }

  const list = (title, rows) => (rows.length ? `<div class="dt3"><h4>${title}</h4><ul>${rows.join("")}</ul></div>` : "");
  const item = (r) =>
    `<li><span class="pt" title="${esc(r.path)}">${mid(safe(r.path))}</span>${r.status ? `<small>${r.status} ${means(r.status)}</small>` : ""}<b>${num(r.visits)}</b></li>`;
  async function panel(b) {
    drawer(
      b.name,
      `<div class="dg">${stat("Visits", num(b.visits), b.before ? delta(b.visits, b.before, "clicks") : "")}${stat("Pages", num(b.pages))}</div><div class="dt3"><p>${esc(
        `${D.companies[b.company]}. ${D.purposes[b.purpose].text}.`,
      )}</p><p>${b.real === b.visits ? `Every visit came from an address of ${esc(D.companies[b.company])}.` : `${esc(why(b))}.`}</p></div>${list(
        "Answers it got",
        codes(b).map(([c, n]) => `<li>${c}<small>${means(c)}</small><b>${num(n)}</b></li>`),
      )}<div id="p-p"><div class="dt3"><div class="sk" style="height:180px"></div></div></div>`,
    );
    const el = $("p-p");
    try {
      const r = await call("", {}, { ...params(), source: D.source, bot: b.id });
      if (el !== $("p-p")) return;
      el.innerHTML =
        list("Pages it read", r.pages.rows.slice(0, 50).map(item)) + list("Pages it did not get", r.wrong.rows.slice(0, 50).map(item));
    } catch (e) {
      if (el === $("p-p")) el.innerHTML = empty(esc(e.message));
    }
  }
  function page(r) {
    const v = visits(r.path);
    drawer(
      safe(r.path),
      `<div class="dg">${stat("Bot visits", num(r.visits))}${
        r.status ? stat("Answer", r.status, `<span class="dl flat">${means(r.status)}</span>`) : AI ? stat("People from AI", num(v ? v.n : 0)) : ""
      }</div>${list(
        r.status ? "Asked by" : "Read by",
        sorted(r.bots).map(
          ([id, n]) => `<li>${logo(bot(id).company)}${esc(bot(id).name)}<small>${esc(D.purposes[bot(id).purpose]?.name || "")}</small><b>${num(n)}</b></li>`,
        ),
      )}${
        v
          ? list(
              "People who came from",
              Object.entries(v.who)
                .filter((x) => x[1])
                .sort((a, b) => b[1] - a[1])
                .map(([id, n]) => `<li>${ga.logo(id)}${esc(ga.name(id))}<b>${num(n)}</b></li>`),
            )
          : ""
      }<div class="ac">${v ? `<a class="pill" href="${esc(go("ai-traffic/"))}">${ico("bot")}See AI traffic</a>` : ""}<a class="pill" target="_blank" rel="noopener" href="${esc(
        `https://${site}${r.path}`,
      )}">${ico("external")}Open page</a></div>`,
    );
  }

  // above it lives the zone
  const below = () => site.replace(/\.(co|com|org|net|gov|ac|edu)\.\w\w$/, ".x").split(".").length > 2;
  const steps = (last) =>
    `<ol class="stp0"><li><i>1</i><span>Open the token form at Cloudflare and log in. Under <b>Policies</b> it shows two rights, both only to read</span><span class="rt"><span class="lb">Zone Read</span><span class="lb">Analytics Read</span></span><a class="pill" target="_blank" rel="noopener" href="${esc(
      D.make,
    )}">${ico("external")}Open Cloudflare</a></li><li><i>2</i><span>Press the pencil beside them. Change <b>All zones</b> to <b>Specific zone</b>, then pick <b>${esc(site)}</b>${
      below() ? " or the main domain it belongs to" : ""
    }</span><p class="muted">If the two rights are missing, tick Read for Zone and for Analytics there.</p></li><li><i>3</i><span>Press <b>Continue to summary</b>, then <b>Create Token</b>. Copy the token, Cloudflare shows it only once</span></li><li><i>4</i>${last}</li></ol>`;
  const box = (id, more, after) =>
    `<label for="${id}">Paste the token here</label><div class="tk"><input class="in" id="${id}" name="token" type="password" required autocomplete="off" spellcheck="false">${more || ""}</div>${after || ""}<p class="muted">The token can only read. It is stored encrypted and never shown again.</p>`;
  const connect = async (value) => {
    D = await call("cloudflare/", { method: "POST", body: { token: value.trim() } }, params());
    toast(`Connected. Reading the last ${num(D.days_back)} days`);
    polls = 60;
  };
  const right = `<span class="rt"><span class="lb">Zone Read</span><span class="lb">Analytics Read</span></span>`,
    enter = (text) => `<a class="go" href="${esc(D.login)}">${text || "Connect with Cloudflare"}</a>`,
    // a login first, else a token
    join = () => (D.login ? (location.href = D.login) : token());
  function token() {
    F.form(
      D.cloudflare ? "New Cloudflare token" : "Connect Cloudflare",
      steps(box("tk")),
      D.cloudflare ? "Save" : "Connect",
      async (form, d) => {
        await connect(form.token.value);
        d.close();
        draw();
      },
      { wide: 1 },
    ).classList.add("st2");
  }
  // the empty page starts here
  function start(on) {
    const el = $("link");
    show("link", on);
    if (!on || el.firstChild) return;
    el.innerHTML = `<form class="fm st2" autocomplete="off"><h2>Connect Cloudflare</h2><p class="muted">For every site that runs through Cloudflare, also on the free plan. Nothing to install.</p>${
      D.login
        ? `<p>Log in at Cloudflare, pick the account that has <b>${esc(site)}</b> and approve two rights, both only to read.</p>${right}<div class="ac0">${enter()}<button class="lk" type="button" id="l-t">Use a token instead</button></div><p class="muted">You approve a whole account there, but only the numbers of this site are read. Your password stays at Cloudflare. You can end the access here or there.</p>`
        : steps(box("tk0", '<button class="go">Connect</button>', '<div class="er" role="alert"></div>'))
    }</form><div><h2>What you get</h2><ul>${[
      ["bot", "Which bots of ChatGPT, Claude, Google, Bing, Perplexity and others visit, and how often"],
      ["page", "Which pages they read, and which they could not get"],
      ["check", "Which visits are real, and which only use the name of a bot"],
      ["calendar", `The last ${num(D.days_back)} days at once, then a new day every night`],
    ]
      .map(([i, t]) => `<li>${ico(i)}<span>${t}</span></li>`)
      .join("")}</ul></div>`;
    if (D.login) {
      $("l-t").onclick = token;
      return;
    }
    const f = el.querySelector("form"),
      b = f.querySelector(".go"),
      er = f.querySelector(".er");
    f.oninput = () => (er.textContent = "");
    f.onsubmit = async (e) => {
      e.preventDefault();
      b.disabled = true;
      er.textContent = "";
      try {
        await connect(f.token.value);
        f.reset();
        draw();
      } catch (x) {
        er.textContent = x.message;
      }
      b.disabled = false;
    };
  }
  const again = async () => {
    try {
      D = await call("cloudflare/", { method: "POST", body: { again: true } }, params());
      polls = 60;
      draw();
    } catch (e) {
      toast(e.message, 1);
    }
  };
  const send = () => {
    $("file").value = "";
    $("file").click();
  };
  $("file").onchange = async () => {
    const f = $("file").files[0];
    if (!f || busy) return;
    if (f.size > D.most_mb * 1024 * 1024)
      return toast(`Send a file of up to ${D.most_mb} MB. A .gz file is much smaller`, 1);
    busy = true;
    sources();
    try {
      const r = await fetch(`${K.boot.base}api/bot-logs/${site}/`, {
          method: "POST",
          headers: { Accept: "application/json", "Content-Type": "application/octet-stream", "X-CSRFToken": K.boot.csrf },
          body: f,
        }),
        j = await r.json().catch(() => ({}));
      if (r.status === 401) K.leave();
      if (!r.ok) throw new Error((j.error && j.error.message) || "The file could not be read");
      busy = false;
      const c = j.counted;
      toast(
        c.visits
          ? `${many(c.visits, "bot visit", "bot visits")} found in ${many(c.lines, "line", "lines")}${c.old ? `, ${num(c.old)} left out because they are over two years old` : ""}`
          : c.old
            ? `The ${many(c.old, "bot visit", "bot visits")} in this log are over two years old`
            : c.skipped
              ? "This log was already counted"
              : `No known bot in ${many(c.lines, "line", "lines")}`,
      );
      if (qs.get("source") || qs.get("start")) await set({ source: "log", start: null, end: null });
      else await load();
      if (c.hidden) {
        $("wn").textContent =
          "Every visit in this log comes from other addresses than the companies use. Often a service in front of your site hides the real ones, so nobody can say which bots are real.";
        show("wn", true);
      }
    } catch (e) {
      busy = false;
      sources();
      toast(e instanceof TypeError ? "Could not reach Rank by Data" : e.message, 1);
    }
  };
  const drop = (title, text, yes, p) => () =>
    F.sure(title, text, yes, async (f, d) => {
      D = await call(p, { method: "DELETE" }, params());
      d.close();
      draw();
      if (D.ended === false) toast("Disconnected here. Also remove Rank by Data in your profile at Cloudflare", 1);
    });

  const row = (icon, title, text, acts, more) =>
    `<div class="so">${ico(icon)}<div><h3>${title}</h3><p>${text}</p>${more || ""}</div><div class="acts">${acts}</div></div>`;
  function sources() {
    const c = D.cloudflare,
      L = D.logs,
      off = c && c.problem && c.problem.fix === "token",
      out = [];
    if (c)
      out.push(
        row(
          "layers",
          `Cloudflare<span class="lb ${off ? "w" : "p"}">${off ? (c.login ? "Connect it again" : "Needs a new token") : "Connected"}</span>`,
          `${c.read_to ? `Counted to ${day(c.read_to, 1)}. ` : ""}${off ? "" : "A new day is added every night. "}On busy sites Cloudflare counts from a sample, so large numbers are close, not exact.`,
          D.owner
            ? `${off || c.login ? "" : '<button class="pill" type="button" id="s-t">New token</button>'}<button class="lk" type="button" id="s-d">Disconnect</button>`
            : "",
        ),
      );
    else if (D.total)
      out.push(
        row(
          "layers",
          "Cloudflare",
          "Get these numbers every day without sending files. For every site that runs through Cloudflare, also on the free plan.",
          D.owner
            ? D.login
              ? `${enter()}<button class="lk" type="button" id="s-t">Use a token</button>`
              : '<button class="pill" type="button" id="s-t">Connect Cloudflare</button>'
            : '<span class="muted">The owner of this site can connect it</span>',
        ),
      );
    if (D.can_edit || L.length)
      out.push(
        row(
          "note",
          c || D.total ? "Server log" : "Not on Cloudflare? Send a server log",
          `The access log of nginx or Apache, plain or .gz, up to ${num(D.most_mb)} MB. Your host may call it raw access log. Bots are counted, then the file is thrown away. Addresses of visitors are never saved.`,
          D.can_edit
            ? `<button class="pill" type="button" id="s-l"${busy ? " disabled" : ""}>${ico("plus")}${busy ? "Counting" : L.length ? "Send another log" : "Send a log"}</button>${
                L.length ? '<button class="lk" type="button" id="s-r">Remove log numbers</button>' : ""
              }`
            : "",
          L.length
            ? `<ul>${L.slice(0, 5)
                .map(
                  (l) =>
                    `<li><span>${ga.span({ start: l.first.slice(0, 10), end: l.last.slice(0, 10) }, 1)}</span><span>${many(l.visits, "bot visit", "bot visits")}${
                      l.skipped ? `, ${num(l.skipped)} counted before` : ""
                    }</span></li>`,
                )
                .join("")}</ul>`
            : "",
        ),
      );
    show("src", out.length);
    $("src").innerHTML = out.join("");
    if ($("s-t")) $("s-t").onclick = token;
    if ($("s-d"))
      $("s-d").onclick = drop(
        "Disconnect Cloudflare?",
        `The numbers already counted stay. ${c.login ? "The access at Cloudflare ends too." : "Delete the token at Cloudflare too."}`,
        "Disconnect",
        "cloudflare/",
      );
    if ($("s-l")) $("s-l").onclick = send;
    if ($("s-r"))
      $("s-r").onclick = () =>
        F.sure("Remove log numbers?", "Everything counted from your server logs is removed. Numbers from Cloudflare stay.", "Remove", async (f, d) => {
          await K.api(`bot-logs/${site}/`, { method: "DELETE" });
          d.close();
          load();
        });
  }
  function problem() {
    const c = D.cloudflare,
      p = c && c.problem;
    show("bad", p);
    if (!p) return;
    const act = !D.owner ? "" : p.fix === "token" ? (c.login ? "Connect again" : "New token") : p.fix ? "Try again" : "",
      text = D.owner || !p.fix ? p.text : p.fix === "token" ? "The connection no longer works. The owner of this site can connect it again here." : "The rest is read tonight.";
    $("bad").firstElementChild.innerHTML = row(
      "alert",
      p.code === "empty" ? "Cloudflare sees no visitors" : p.fix === "again" ? "Not all days are read yet" : "The numbers from Cloudflare stopped",
      esc(text),
      act ? `<button class="${p.fix === "token" ? "go" : "pill"}" type="button" id="b-f">${act}</button>` : "",
    );
    if (act) $("b-f").onclick = p.fix === "token" ? (c.login ? join : token) : again;
  }
  function bar() {
    const now = range(),
      name = RANGES.find((r) => r[0] === now);
    menu($("b-r"), "calendar", name ? name[1] : ga.span(D.range), RANGES, now, (k) => set({ range: k, start: null, end: null }));
    show("b-s", D.sources.length > 1);
    seg($("b-s"), D.sources.map((s) => [s.id, s.name]), D.source, (k) => set({ source: k }));
  }
  function draw() {
    const t = D.total,
      c = D.cloudflare,
      wait = c && !c.up_to_date && !c.problem,
      begin = !t && !c && D.owner;
    clearTimeout(timer);
    ["kp", "cc", "who", "pages", "wrong", "fake"].forEach((i) => show(i, !!t));
    show("bar", !!t);
    show("none", !t && !(c && c.problem) && !(begin && !D.logs.length));
    start(begin);
    problem();
    sources();
    if (!t) {
      $("none").innerHTML = empty(
        wait
          ? "Reading your numbers at Cloudflare. They show here in a minute or two"
          : c || D.logs.length
            ? "No known bot has come by yet"
            : "See which AI and search bots visit this site and which pages they read. The owner of this site can connect Cloudflare here",
      );
    } else {
      $("sub").textContent = `${D.sources.find((s) => s.id === D.source).name}, ${ga.span(D.range, 1)}`;
      bar();
      numbers();
      plot();
      show("who", D.bots.length);
      if (D.bots.length) who();
      show("pages", D.pages.rows.length);
      pages();
      wrong();
      fake();
    }
    // the first reading runs meanwhile
    if (wait && polls-- > 0) timer = setTimeout(load, 5000, 1);
  }
  async function assistants(me) {
    // the page works without it
    const r = await sapi("ai-traffic/pages/", { start: D.range.start, end: D.range.end }, { state: false }).catch(() => null);
    if (me !== run || !r || r.unavailable || !r.rows || !r.since) return;
    AI = new Map();
    r.rows.forEach((x) => {
      let p;
      try {
        p = plain(safe(new URL(x.url).pathname));
      } catch (e) {
        return;
      }
      const o = AI.get(p) || { n: 0, who: {} };
      o.n += x.cur.sessions;
      Object.entries(x.who || {}).forEach(([k, v]) => (o.who[k] = (o.who[k] || 0) + (v.cur ? v.cur.sessions : v)));
      AI.set(p, o);
    });
    pages();
  }
  async function load(quiet) {
    const me = ++run,
      old = ["kp", "cc", "who", "pages", "wrong"];
    clearTimeout(timer);
    if (quiet !== 1) old.forEach((i) => $(i).classList.add("old"));
    let d;
    try {
      d = await call("", {}, params());
    } catch (e) {
      if (me !== run) return;
      ["bar", "src", "fake", "link", "bad", ...old].forEach((i) => show(i, false));
      show("none", true);
      $("none").innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = () => load();
      return;
    }
    if (me !== run) return;
    old.forEach((i) => $(i).classList.remove("old"));
    D = d;
    AI = null;
    show("wn", said);
    $("wn").textContent = said;
    said = "";
    draw();
    if (D.total) assistants(me);
  }
  $("none").innerHTML = K.skel(5);
  K.on((ch) => ("by" in ch ? who() : load()));
  K.resize(() => D && D.total && plot());
  polls = 60;
  load();
})();
