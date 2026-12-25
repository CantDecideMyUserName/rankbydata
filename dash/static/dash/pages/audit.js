(() => {
  "use strict";
  const { $, esc, num, short, day, path, mid, ico, info, site, qs, set, sapi, go, seg, tools, save, drawer, toast, skel, empty } = K;
  const call = (p, extra, o) => sapi(p, extra || {}, { state: false, ...o });
  const bad = (e) => toast(e.message.replace(/\.$/, ""), 1);
  const safe = (u) => (/^https?:/.test(u || "") ? u : "");
  const many = (n, one, more) => `${num(n)} ${n === 1 ? one : more || `${one}s`}`;
  const LEVEL = { critical: "Critical", important: "Important", minor: "Minor" };
  const SHOW = { new: "New since the last check", fixed: "Fixed since the last check", ignored: "Ignored" };
  // the editor can change these
  const TEXT = /^(title|description|h1|thin|alike)/;
  let S = null,
    turn = 0,
    timer,
    by = {};

  const when = (s) => {
    if (!s) return "-";
    const d = new Date(s);
    return day(d.toLocaleDateString("sv-SE"), d.getFullYear() !== new Date().getFullYear());
  };
  const clock = (s) => (s ? `${when(s)}, ${new Date(s).toTimeString().slice(0, 5)}` : "");
  const pick = () => ({ kind: qs.get("kind") || "", show: qs.get("show") || "", level: qs.get("level") || "" });
  const asked = (more) => {
    const o = { ...more };
    ["kind", "show", "level", "q", "p"].forEach((k) => qs.get(k) && (o[k] = qs.get(k)));
    return o;
  };
  const only = (o) => set({ kind: null, show: null, level: null, q: null, p: null, ...o });
  const link = (u, text) =>
    safe(u) ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer nofollow">${text}</a>` : text;
  const home = (u) => (path(u) === "/" ? "Home page" : path(u));
  const near = (u) => {
    try {
      return new URL(u).host.replace(/^www\./, "") === site.replace(/^www\./, "") ? home(u) : u;
    } catch (e) {
      return u;
    }
  };

  // grey: what Google drops
  const cut = (v) => `${esc(v.text.slice(0, v.cut))}<span class="gone">${esc(v.text.slice(v.cut))}</span>`;
  // the exact value, short
  function found(r) {
    const [a, b] = said(r);
    return [r.value.letters ? a : esc(a), b];
  }
  function said(r) {
    const v = r.value;
    const others = v.others ? `Same as ${v.others.slice(0, 2).map(near).join(", ")}${v.others.length + v.more > 2 ? ` and ${num(v.others.length + v.more - 2)} more` : ""}` : "";
    if (r.kind === "alike") return [near(v.others[0]), `${v.text}${v.others.length + v.more > 1 ? `, and ${num(v.others.length + v.more - 1)} more like it` : ""}`];
    if (v.cut) return [cut(v), many(v.letters, "letter")];
    if (v.letters) return [esc(v.text), many(v.letters, "letter")];
    if (others) return [v.text, others];
    if (r.kind === "alt_none") return [`${v.text} pictures`, v.addresses.map((a) => a.split("/").pop()).join(", ")];
    if (r.kind === "http_links") return [v.links[0][0], v.count > 1 ? `and ${num(v.count - 1)} more` : ""];
    if (r.kind === "hreflang") return [`${v.links[0][0]}: ${near(v.links[0][1])}`, v.links.length > 1 ? `${v.links[0][2]}, and ${num(v.links.length - 1)} more` : v.links[0][2]];
    if (r.kind === "h1_many") return [v.text, `${num(v.count)} main headings`];
    return v.address ? [near(v.address), v.text] : [v.text, ""];
  }

  // a task button fits here
  function buttons(kind, url, off) {
    const out = [];
    if (S.can_edit) out.push(`<button class="pill" type="button" data-off="${off ? 1 : ""}">${off ? "Stop ignoring" : url ? "Ignore this page" : "Ignore for the whole site"}</button>`);
    if (url && TEXT.test(kind)) out.push(`<a class="pill" href="${go(`editor/?page=${encodeURIComponent(url)}`)}">${ico("edit")}Open in the editor</a>`);
    return out.join("");
  }
  function wire(root, kind, url, done) {
    const b = root.querySelector("[data-off]");
    if (!b) return;
    b.onclick = () => {
      const off = !!b.dataset.off;
      b.disabled = true;
      ignore(kind, url, off).then(
        () => {
          done && done();
          toast(off ? "Counted again" : "Ignored");
          if (!off) {
            // undo stays with the message
            const t = document.querySelector(".toast"),
              u = document.createElement("button");
            u.type = "button";
            u.textContent = "Undo";
            u.className = "un";
            u.onclick = () => (t.remove(), ignore(kind, url, 1).then(load, bad));
            t.append(u);
          }
          load();
        },
        (e) => {
          b.disabled = false;
          bad(e);
        },
      );
    };
  }
  const ignore = (kind, url, off) => call("audit/ignore/", {}, { method: off ? "DELETE" : "POST", body: { kind, url } });

  function numbers() {
    const p = pick(),
      cell = (o, dot, l, n, sub, tip) => {
        const on = o && Object.keys(o).every((k) => p[k] === o[k]) && !p.kind;
        return `<${o ? `button type="button" data-o='${JSON.stringify(o)}' aria-pressed="${on}"` : "div"} class="k"><div class="l">${dot ? `<i class="dot ${dot}"></i>` : ""}${l}${
          tip ? info(tip) : ""
        }</div><div class="v"><strong>${num(n)}</strong><span class="muted">${sub}</span></div></${o ? "button" : "div"}>`;
      };
    $("kp").hidden = false;
    $("kp").innerHTML =
      cell(null, "", "Pages in order", S.clean, `of ${many(S.pages, "page")}`, "Pages read at the last check that have no critical and no important problem. It goes up when you fix them.") +
      ["critical", "important", "minor"]
        .map((k) =>
          cell(
            { level: k },
            k,
            LEVEL[k],
            S.levels[k],
            "",
            k === "critical" ? "The page is lost for Google or for visitors, or soon will be." : k === "minor" ? "Small things, and problems on pages nobody saw in Google in the last 28 days." : "",
          ),
        )
        .join("") +
      cell({ show: "new" }, "", "New", S.new, "since last check") +
      cell({ show: "fixed" }, "", "Fixed", S.fixed, "since last check");
    $("kp")
      .querySelectorAll("button")
      .forEach((b) => (b.onclick = () => (b.getAttribute("aria-pressed") === "true" ? only() : only(JSON.parse(b.dataset.o)))));
  }

  const seen = (c) => (S.end ? `<b>${short(c.clicks)}</b>` : "-");
  const JOBS = [
    ["search", "Search and answers", "Search", "Without them, AI answers cannot show your site as a source."],
    ["person", "A person asks", "Person", "They open one page to answer one question."],
    ["training", "Training and collecting", "Training", "Letting them in or not is your choice."],
  ];
  const share = (b) => (b.state === "part" ? `${num(b.out)} of ${many(S.bots.pages, "page")} kept out` : b.state === "in" ? "Let in" : "Kept out");
  function robots() {
    const { state, bots } = S.bots,
      line = {
        unread: "Your robots.txt is read at the next check of your pages. Then this shows which AI bots it lets in.",
        failed: "Your robots.txt could not be read last time. The next check tries again.",
        none: "Your site has no robots.txt, so every bot is let in.",
      }[state];
    const head = `<section class="card full" id="ai"><div class="ch"><h3>AI bots and your robots.txt</h3></div><p class="ant">${line ? `${line} ` : ""}${
      bots.length ? "robots.txt is a request. It does not stop a bot, and it does not show who really visits." : ""
    }</p>`;
    if (!bots.length) return `${head}</section>`;
    const cell = (b, i) =>
      `<button class="aib s-${b.state}${b.job === "search" && b.state === "out" ? " w" : ""}" type="button" data-b="${i}">${ico(b.state === "out" ? "close" : "check")}<span class="t">${esc(b.name)}</span>${
        b.state === "in" ? "" : `<small>${share(b)}</small>`
      }</button>`;
    const heads = JOBS.map(([job, name, , text]) => {
      const mine = bots.filter((b) => b.job === job);
      return `<div><b>${name}</b><span class="muted">${num(mine.filter((b) => b.state !== "out").length)} of ${num(mine.length)} let in</span><small>${text}</small></div>`;
    }).join("");
    const rows = [...new Set(bots.map((b) => b.company))]
      .map(
        (c) =>
          `<div class="aro"><b>${esc(c)}</b>${JOBS.map(([job, , word]) => `<div data-l="${word}">${bots.map((b, i) => (b.company === c && b.job === job ? cell(b, i) : "")).join("")}</div>`).join("")}</div>`,
      )
      .join("");
    return `${head}<div class="agr"><div class="aro ahd"><span></span>${heads}</div>${rows}</div></section>`;
  }
  function robot(b) {
    const out = b.state === "out",
      by = !b.by ? "Not named there, so the lines for all bots count" : b.by === b.name ? "Named there, with its own lines" : `Not named there. ${b.company} then follows the lines for ${b.by}`,
      facts = [
        ["What it does", esc(b.does)],
        ["robots.txt", `${esc(by)}${b.state === "part" ? `. ${share(b)}` : ""}`],
      ];
    if (b.free) facts.push(["Good to know", `${esc(b.company)} says this bot may open a page even when robots.txt keeps it out, because a person asked`]);
    const lines = (words, rule) =>
      `<div class="kf"><h4>${words} with these lines in robots.txt</h4><pre class="rtx">User-agent: ${esc(b.name)}\n${rule}: /</pre><p class="muted">A bot with its own lines ignores the lines for all bots. Repeat the ones it should still follow.</p></div>`;
    drawer(
      esc(b.name),
      `<div class="top"><div class="a">${esc(b.name)}</div><div class="g"><span class="lb ${out && b.job === "search" ? "important" : "o"}">${b.state === "part" ? "Some pages kept out" : share(b)}</span><span class="lb o">${esc(b.company)}</span></div><dl>${facts
        .map(([x, y]) => `<dt>${x}</dt><dd>${y}</dd>`)
        .join("")}</dl>${out && b.job === "search" ? `<div class="todo">Your site cannot be shown as a source there while this bot may not read it.</div>` : ""}<p style="margin:0">${link(b.docs, `<span class="lk" style="margin:0;padding:0">What ${esc(b.company)} says about it</span>`)}</p></div>${
        out ? lines("Let it in", "Allow") : b.job === "search" ? "" : lines("Keep it out", "Disallow")
      }`,
    );
  }
  function overview() {
    const open = S.checks.filter((c) => c.state === "open"),
      good = S.checks.filter((c) => c.state === "good"),
      off = S.checks.filter((c) => c.state === "skipped"),
      gone = S.checks.filter((c) => c.state === "ignored"),
      cols = "104px 84px 104px 84px";
    const news = (c) => [c.new && `${num(c.new)} new`, c.fixed && `${num(c.fixed)} fixed`].filter(Boolean).join(", ");
    const rows = open
      .map(
        (c) =>
          `<div class="lr"><span class="w"><span class="nb"><i class="dot ${c.level}" title="${LEVEL[c.level]}"></i><button class="u" type="button" data-k="${c.kind}"><span class="t">${esc(c.title)}</span></button></span><small class="t">${esc(
            c.why,
          )}</small></span><span class="r mt0"><b>${many(c.pages, "page")}</b><i style="--w:${Math.min(100, (100 * c.pages) / (S.pages || 1)).toFixed(1)}%"></i></span><span class="r hs">${seen(c)}</span><span class="r md">${
            S.end ? short(c.impressions) : "-"
          }</span><span class="r muted md">${news(c) || "-"}</span></div>`,
      )
      .join("");
    const list = (rows, icon, cls) =>
      `<ul class="ok ${cls}">${rows.map((c) => `<li>${ico(icon)}<span class="t" title="${esc(c.title)}">${esc(c.title)}</span>${c.reason ? `<small>${esc(c.reason)}</small>` : c.state === "ignored" ? `<button class="lk" type="button" data-back="${c.kind}">Undo</button>` : ""}</li>`).join("")}</ul>`;
    const card = (title, n, html) => `<section class="card full"><div class="ch"><h3>${title}</h3><span class="muted">${num(n)}</span></div>${html}</section>`;
    const side = [];
    if (good.length) side.push(card("Nothing wrong here", good.length, list(good, "check", off.length || gone.length ? "" : "two")));
    if (off.length || gone.length)
      side.push(
        `<div style="display:grid;gap:16px">${off.length ? card("Not checked yet", off.length, list(off, "info", "n")) : ""}${gone.length ? card("Ignored for the whole site", gone.length, list(gone, "close", "n")) : ""}</div>`,
      );
    const dead = `<span>${S.broken_links ? `${many(S.broken_links, "broken link address", "broken link addresses")} on their own page` : "Broken links have their own page"}</span><a class="lk" style="margin:0" href="${go("links/")}">Broken links</a>`;
    $("wrap").innerHTML = `<section class="card full" id="ls"><div class="ch lh"><h3>What to fix first</h3>${info(
      `Critical problems first, then the ones on pages with the most clicks${S.end ? ` from ${when(S.start)} to ${when(S.end)}` : ""}.`,
    )}<span class="sp"></span>${S.ignored ? `<button class="pill" type="button" id="ig">Ignored ${num(S.ignored)}</button>` : ""}</div>${
      open.length
        ? `<div class="ls1" style="--c:${cols};--c1:104px 84px;--c0:92px"><div class="lr h"><span>Problem</span><span class="r">Pages</span><span class="r hs">Clicks</span><span class="r md">Impressions</span><span class="r md">Change</span></div>${rows}</div>`
        : empty("<b>No problems found</b>Every page that was read is fine.")
    }<div class="cf">${dead}</div></section>${robots()}${side.length ? `<div class="duo">${side.join("")}</div>` : ""}`;
    $("wrap")
      .querySelectorAll("[data-k]")
      .forEach((b) => (b.onclick = () => only({ kind: b.dataset.k })));
    $("wrap")
      .querySelectorAll("[data-back]")
      .forEach((b) => (b.onclick = () => ignore(b.dataset.back, "", 1).then(load, bad)));
    $("wrap")
      .querySelectorAll("[data-b]")
      .forEach((b) => (b.onclick = () => robot(S.bots.bots[b.dataset.b])));
    if ($("ig")) $("ig").onclick = () => only({ show: "ignored" });
    if (open.length) tools($("ls"), "Site audit", csv);
  }

  function csv() {
    call("audit/export/", asked()).then((r) => {
      if (r.cut) toast("The first 10,000 rows are in the file");
      const p = pick(),
        all = (x) => {
          const v = x.value;
          return (
            (v.fields && v.text) ||
            (v.links && v.links.map((l) => l.join(" ")).join("; ")) ||
            (v.addresses && v.addresses.join("; ")) ||
            [v.text, v.address, v.others && `same as ${v.others.join(", ")}${v.more ? ` and ${v.more} more` : ""}`].filter(Boolean).join(" | ")
          );
        };
      save(
        `${site}-${(p.kind || p.show || p.level || "site-audit").replace(/_/g, "-")}.csv`,
        [["page", "problem", "level", "found", "clicks", "impressions", "since", "fixed", "how to fix"]].concat(
          r.rows.map((x) => [x.url, x.title, LEVEL[x.level], all(x), x.clicks, x.impressions, (x.found || "").slice(0, 10), (x.fixed || "").slice(0, 10), x.fix]),
        ),
      );
    }, bad);
  }

  async function pages() {
    const me = ++turn,
      p = pick(),
      c = by[p.kind],
      off = p.show === "ignored" || (c && c.state === "ignored");
    const title = c ? "Pages" : p.show ? SHOW[p.show] : `${LEVEL[p.level] || "All"} problems`;
    $("wrap").innerHTML = `${
      c
        ? `<section class="card full hdc"><div class="a"><button class="pill" type="button" id="bk">All problems</button><h2>${esc(c.title)}</h2>${c.pages ? `<span class="lb ${c.level}">${LEVEL[c.level]}</span>` : ""}<span class="y" id="act">${buttons(
            c.kind,
            "",
            c.state === "ignored",
          )}</span></div><div class="b"><p><b>Why it matters</b>${esc(c.why)}</p><p><b>How to fix it</b>${esc(c.fix)}</p></div></section>`
        : ""
    }<section class="card full" id="ls"><div class="ch lh">${c ? "" : `<button class="pill" type="button" id="bk">All problems</button>`}<h3>${title}</h3><span class="muted" id="ln"></span><span class="sp"></span><div id="sh" role="group" aria-label="Which pages"></div><input class="in" id="q" type="search" placeholder="Search pages" aria-label="Search pages" maxlength="200" autocomplete="off"></div><div class="bd" id="bd">${skel(
      6,
    )}</div><div class="cf" id="cf"><span class="ct"></span></div></section>`;
    $("bk").onclick = () => only();
    if (c) wire($("act"), c.kind, "");
    if (c && c.state !== "ignored" && (c.new || c.fixed || c.ignored || p.show))
      seg(
        $("sh"),
        [["", `Open ${num(c.pages)}`], ["new", `New ${num(c.new)}`], ["fixed", `Fixed ${num(c.fixed)}`], ["ignored", `Ignored ${num(c.ignored)}`]],
        p.show,
        (x) => set({ show: x || null, p: null }),
      );
    const q = $("q");
    q.value = qs.get("q") || "";
    q.oninput = () => {
      clearTimeout(q.t);
      q.t = setTimeout(() => set({ q: q.value.trim() || null, p: null }), 350);
    };
    await fill(me, p, c, off);
  }

  function under(x, c) {
    const t = c ? [Object.keys(c.levels).length > 1 && LEVEL[x.level], x.new && "New"].filter(Boolean).join(", ") : esc(by[x.kind].title);
    return t ? `<small class="t">${t}</small>` : "";
  }
  async function fill(me, p, c, off) {
    const bd = $("bd");
    let r;
    try {
      r = await call("audit/pages/", asked(c && c.state === "ignored" && !p.show ? { show: "ignored" } : {}));
    } catch (e) {
      if (me !== turn) return;
      bd.classList.remove("old");
      bd.innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = pages;
      return;
    }
    if (me !== turn) return;
    bd.classList.remove("old");
    $("ln").textContent = r.total ? num(r.total) : "";
    $("q").hidden = r.total < 10 && !qs.get("q");
    const last = p.show === "fixed" ? "Fixed" : "Since";
    bd.innerHTML = r.rows.length
      ? `<div class="ls1" style="--c:minmax(0,1.05fr) 72px 96px 76px;--c1:minmax(0,1.05fr) 72px;--c0:64px"><div class="lr h pg"><span>Page</span><span class="fd">${c ? esc(c.shows) : "Found"}</span><span class="r">Clicks</span><span class="r md">Impressions</span><span class="r md">${last}</span></div>${r.rows
          .map((x, i) => {
            const [a, b] = found(x);
            return `<div class="lr pg"><span class="w"><button class="u" type="button" data-i="${i}" title="${esc(x.url)}">${mid(home(x.url))}</button>${under(x, c)}</span><span class="fd"><span>${a}</span>${b ? `<small>${esc(b)}</small>` : ""}</span><span class="r">${S.end ? num(x.clicks) : "-"}</span><span class="r md">${
              S.end ? num(x.impressions) : "-"
            }</span><span class="r muted md">${when(p.show === "fixed" ? x.fixed : x.found)}</span></div>`;
          })
          .join("")}</div>`
      : empty(
          qs.get("q") ? "<b>No matches</b>Try other words." : `<b>${p.show === "new" ? "Nothing new since the last check" : p.show === "fixed" ? "Nothing fixed since the last check yet" : p.show === "ignored" ? "Nothing is ignored" : "No page has this problem"}</b>`,
          qs.get("q") ? '<button class="lk" id="clr" type="button" style="margin:0">Clear search</button>' : "",
        );
    if ($("clr")) $("clr").onclick = () => set({ q: null, p: null });
    bd.querySelectorAll("[data-i]").forEach((b) => (b.onclick = () => panel(r.rows[b.dataset.i], off)));
    const cf = $("cf");
    cf.hidden = !r.rows.length;
    cf.innerHTML =
      r.pages > 1
        ? `<span>Page ${num(r.page)} of ${num(r.pages)}</span><button class="pill" type="button"${r.page < 2 ? " disabled" : ""}>Back</button><button class="pill" type="button"${r.page >= r.pages ? " disabled" : ""}>Next</button>`
        : `<span class="ct">${many(r.total, "row")}</span>`;
    cf.querySelectorAll(".pill").forEach((b, i) => (b.onclick = () => set({ p: r.page + (i ? 1 : -1) }).then(() => $("ls").scrollIntoView({ block: "start" }))));
    if (r.rows.length) tools($("ls"), c ? c.title : title(p), csv);
  }
  const title = (p) => SHOW[p.show] || `${LEVEL[p.level] || "All"} problems`;

  function panel(x, off) {
    const c = by[x.kind],
      v = x.value,
      facts = [];
    if (v.text) facts.push([c.shows === "Found" || v.address || v.links || v.addresses ? "Found" : c.shows, v.cut ? cut(v) : esc(v.text)]);
    if (v.address) facts.push([c.shows, link(v.address, esc(v.address))]);
    if (v.letters) facts.push(["Length", `${many(v.letters, "letter")}${v.cut ? `, Google shows about ${num(v.cut)}` : ""}`]);
    if (S.end && !v.bots) facts.push(["In Google", `${many(x.clicks, "click")}, ${many(x.impressions, "impression")} in 28 days`]);
    facts.push(x.fixed ? ["Fixed", clock(x.fixed)] : ["First found", clock(x.found)]);
    const part = (h, rows, more) => `<div class="kf"><h4>${h}</h4><ul>${rows.join("")}</ul>${more ? `<p class="muted">and ${num(more)} more</p>` : ""}</div>`;
    let list = "";
    if (v.others) list = part("Pages with the same", v.others.map((u) => `<li>${link(u, esc(near(u)))}</li>`), v.more);
    if (v.fields) list = part("Missing fields", v.fields.map(([a, b]) => `<li><span>${esc(b)}</span><span class="lb o">${esc(a)}</span></li>`));
    if (v.addresses) list = part("Pictures", v.addresses.map((u) => `<li>${link(u, esc(u.split("/").pop() || u))}</li>`), v.count - v.addresses.length);
    if (v.bots) list = part("Kept out", v.bots.map(([a, b]) => `<li><span>${esc(b)}</span><span class="lb o">${esc(a)}</span></li>`));
    if (v.links) list = part("Addresses", v.links.map(([a, b, w]) => (x.kind === "hreflang" ? `<li>${link(b, esc(near(b)))}<small>${esc(w)}</small><span class="lb o">${esc(a)}</span></li>` : `<li>${link(a, esc(a))}<small>${esc(b || "No text")}</small><span class="lb o">${w === "picture" ? "Picture" : "Link"}</span></li>`)), v.count ? v.count - v.links.length : 0);
    const d = drawer(esc(c.title), `<div class="top"><div class="a">${safe(x.url) ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(home(x.url))}${ico("external")}</a>` : esc(x.url)}</div><div class="g"><span class="lb ${x.level}">${LEVEL[x.level]}</span></div><dl>${facts
        .map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`)
        .join("")}</dl><p style="margin:0">${esc(c.why)}</p><div class="todo">${esc(c.fix)}</div></div>${list}`);
    const act = x.fixed || c.state === "ignored" ? "" : buttons(x.kind, x.url, off);
    if (act) d.querySelector(".dw").insertAdjacentHTML("beforeend", `<div class="ft">${act}</div>`);
    wire(d, x.kind, x.url, () => d.close());
  }

  function status(now) {
    const cta = $("cta");
    cta.hidden = !S.can_edit;
    cta.disabled = !!now;
    cta.lastChild.textContent = now ? "Checking" : "Check now";
    const left = now && now.total ? `, ${num(now.done)} of ${num(now.total)}` : "";
    const t = now ? { reading: `Reading your pages${left}`, links: `Checking links${left}`, audit: "Looking for problems" }[now.step] : "";
    $("sub").innerHTML = t
      ? `<span class="wait">${ico("refresh")}${t}</span>`
      : S.checked
        ? `${many(S.pages, "page")} read ${clock(S.pages_read)}${S.notes.sections ? ", only the sections you watch" : ""}`
        : "Problems on your own pages, checked every day";
    if ($("mt")) $("mt").style.width = `${now && now.step === "reading" && now.total ? (100 * now.done) / now.total : 0}%`;
    if ($("ms") && t) $("ms").textContent = t;
  }
  function poll(on) {
    clearTimeout(timer);
    if (!on) return;
    timer = setTimeout(async () => {
      try {
        const r = await call("audit/check/");
        if (!r.running) return load();
        status(r.running);
      } catch (e) {}
      poll(1);
    }, 4000);
  }
  $("cta").onclick = async () => {
    $("cta").disabled = true;
    try {
      const r = await call("audit/check/", {}, { body: {} });
      status(r.running || { step: "reading" });
      toast("Check started");
      poll(1);
    } catch (e) {
      bad(e);
      load();
    }
  };

  function start(title, text, act) {
    $("kp").hidden = true;
    $("wrap").innerHTML = `<section class="card full start"><div><h2>${title}</h2><p id="ms">${text}</p>${act}</div><div><ul>${[
      ["search", "Pages Google is told to leave out"],
      ["indexing", "Pages in the sitemap that do not work"],
      ["edit", "Titles, descriptions and headings"],
      ["copy", "Pages that are nearly the same"],
      ["tag", "Structured data Google cannot use"],
    ]
      .map(([i, t]) => `<li>${ico(i)}${t}</li>`)
      .join("")}</ul></div></section>`;
  }
  function off() {
    start(
      "Find what holds your pages back",
      `Every page of ${esc(site)} is read once a day and checked for problems. The ones on pages people see come first.`,
      S.can_edit ? '<button class="go" type="button" id="turn">Watch my site</button>' : "Ask the owner of the site to turn it on.",
    );
    $("cta").hidden = true;
    if (!$("turn")) return;
    $("turn").onclick = async () => {
      $("turn").disabled = true;
      try {
        await call("competitors/", {}, { body: { own: true, check: true } });
        toast("Your site is now watched");
      } catch (e) {
        bad(e);
      }
      load();
    };
  }

  async function load() {
    const me = ++turn;
    let r;
    try {
      r = await call("audit/");
    } catch (e) {
      if (me !== turn) return;
      $("kp").hidden = true;
      $("wrap").innerHTML = `<section class="card full">${empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>')}</section>`;
      $("rt").onclick = load;
      return;
    }
    if (me !== turn) return;
    S = r;
    poll(!!S.running);
    if (S.state === "off") return off();
    if (S.state === "waiting") {
      start(S.running ? "The first check is running" : "Waiting for the first check", "The problems show after the next check of your pages.", S.running ? '<div class="meter"><i id="mt" style="width:0"></i></div>' : "");
      return status(S.running);
    }
    by = Object.fromEntries(S.checks.map((c) => [c.kind, c]));
    status(S.running);
    draw();
  }
  function draw() {
    const p = pick();
    numbers();
    if (p.kind && !by[p.kind]) return only();
    return p.kind || p.show || p.level ? pages() : (turn++, overview());
  }
  $("kp").innerHTML = skel(6, "kpi");
  $("wrap").innerHTML = `<section class="card full"><div class="ch0"><span class="sk" style="width:120px"></span></div>${skel(8)}</section>`;
  K.on((ch) => {
    if (!S || S.state !== "ready") return;
    const q = $("q"),
      typing = q && document.activeElement === q;
    if (typing && Object.keys(ch).every((k) => k === "q" || k === "p")) {
      const p = pick(),
        c = by[p.kind];
      $("bd").classList.add("old");
      return fill(++turn, p, c, p.show === "ignored" || (c && c.state === "ignored"));
    }
    if (["kind", "show", "level", "q", "p"].some((k) => k in ch)) draw();
  });
  load();
})();
