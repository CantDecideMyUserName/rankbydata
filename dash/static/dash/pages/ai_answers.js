(function () {
  const { $, qs, esc, num, day, mid, ico, info, seg, sapi, skel, empty, tools, save, site, delta, toast } = K,
    logo = K.ga.logo;
  const RANGE = [["4w", "4 weeks"], ["3m", "3 months"], ["12m", "12 months"]],
    BEFORE = { "4w": "4 weeks", "3m": "3 months", "12m": "12 months" },
    EVERY = [["1", "Every day"], ["7", "Every week"], ["30", "Every month"]],
    OFTEN = { 1: "every day", 7: "every week", 30: "every month" },
    SHOW = 12,
    TONES = { good: ["Good", "var(--ic-teal)"], neutral: ["Neutral", "var(--off)"], bad: ["Bad", "var(--ic-orange)"] };
  let R = null,
    run = 0,
    timer,
    F = null,
    ideas = null,
    places = {};
  const more = { own: false, others: false, ideas: false };
  const opt = { state: false },
    range = () => (BEFORE[qs.get("range")] ? qs.get("range") : "3m"),
    who = () => (R && R.setup.companies.some((c) => c.id === qs.get("ai")) ? qs.get("ai") : ""),
    firm = (id) => R.setup.companies.find((c) => c.id === id),
    color = (id) => `var(--${id})`,
    pct = (a, b) => (b ? `${Math.round((100 * a) / b)}%` : "-"),
    many = (n, w) => `${num(n)} ${n === 1 ? w : `${w}s`}`,
    nth = (n) => `${n}${["th", "st", "nd", "rd"][n % 100 > 10 && n % 100 < 14 ? 0 : n % 10] || "th"}`,
    date = (iso, y) => day(new Date(iso).toLocaleDateString("sv-SE"), y),
    list = (a) => (a.length < 2 ? a.join("") : `${a.slice(0, -1).join(", ")} and ${a[a.length - 1]}`),
    bad = (e) => toast(String(e.message || e).replace(/\.$/, ""), 1),
    toned = (r) => (r ? r.good + r.neutral + r.bad : 0),
    view = () => (["source", "tone"].includes(qs.get("v")) ? qs.get("v") : "named"),
    setting = () => !R.setup.ready || qs.get("edit") === "1",
    calls = (q, c, every) => (every < 28 ? Math.ceil((q * c * 365) / 12 / every) : q * c);

  // answers are Markdown from outside
  const HREF = "https?:\\/\\/[^\\s()<>\"]+(?:\\([^\\s()<>\"]*\\)[^\\s()<>\"]*)*",
    TOKEN = new RegExp(`\`([^\`]+)\`|!?\\[([^\\[\\]]*)\\]\\((${HREF})(?:\\s+"[^"]*")?\\)|(https?:\\/\\/[^\\s<>"'\`\\])}|*]+)`, "g");
  function inline(s) {
    const kept = [];
    return esc(
      s.replace(/\u0001/g, "").replace(TOKEN, (m, code, label, href, bare) => {
        const u = href || bare,
          no = label && /^(?:web:)?\d+$/.test(label.trim());
        kept.push(
          code
            ? `<code>${esc(code)}</code>`
            : `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer nofollow"${no ? ` class="nr" title="${esc(u)}"` : ""}>${esc((label || "").replace(/\*\*/g, "") || u.replace(/^https?:\/\/(www\.)?/, "").slice(0, 60))}</a>`,
        );
        return `\u0001${kept.length - 1}\u0001`;
      }),
    )
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      .replace(/(^|[\s(])[*_]([^*_\s][^*_]*)[*_](?=[\s).,;:!?]|$)/g, "$1<i>$2</i>")
      .replace(/\u0001(\d+)\u0001/g, (_, i) => kept[i]);
  }
  const ITEM = /^(\s*)(?:([-*+\u2022])|(\d{1,3})[.)])\s+(.*)$/,
    HEAD = /^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$/,
    HR = /^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/,
    LINE = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$/;
  function bullets(rows) {
    if (!rows.length) return "";
    const base = Math.min(...rows.map((r) => r.d)),
      out = [];
    rows.forEach((r) => {
      if (r.d === base || !out.length) out.push({ ...r, in: [] });
      else out[out.length - 1].in.push(r);
    });
    let html = "",
      open = "";
    out.forEach((r) => {
      const t = r.n == null ? "ul" : "ol";
      if (t !== open) html += `${open ? `</${open}>` : ""}<${t}${r.n > 1 ? ` start="${+r.n}"` : ""}>`;
      open = t;
      html += `<li>${r.t.map(inline).join("<br>")}${bullets(r.in)}</li>`;
    });
    return `${html}</${open}>`;
  }
  function rich(text) {
    const L = text.split("\n"),
      out = [];
    for (let i = 0; i < L.length; ) {
      const l = L[i];
      let m;
      if (!l.trim() || HR.test(l)) i++;
      else if (/^\s*```/.test(l)) {
        const a = [];
        for (i++; i < L.length && !/^\s*```/.test(L[i]); i++) a.push(L[i]);
        i++;
        out.push(`<pre>${esc(a.join("\n"))}</pre>`);
      } else if ((m = HEAD.exec(l))) (out.push(`<h4>${inline(m[1].replace(/\*\*/g, ""))}</h4>`), i++);
      else if (l.includes("|") && L[i + 1] && L[i + 1].includes("|") && LINE.test(L[i + 1])) {
        const a = [];
        for (; i < L.length && L[i].includes("|"); i++) a.push(L[i].trim().replace(/^\||\|$/g, "").split("|"));
        const tr = (r, t) => `<tr>${r.map((c) => `<${t}>${inline(c.trim())}</${t}>`).join("")}</tr>`;
        out.push(`<div class="fs"><table><thead>${tr(a[0], "th")}</thead><tbody>${a.slice(2).map((r) => tr(r, "td")).join("")}</tbody></table></div>`);
      } else if (ITEM.test(l)) {
        const a = [];
        while (i < L.length) {
          if ((m = ITEM.exec(L[i]))) a.push({ d: m[1].replace(/\t/g, "    ").length, n: m[3], t: [m[4]] });
          else if (!L[i].trim()) {
            const next = L.slice(i).find((x) => x.trim()) || "";
            if (!ITEM.test(next) && !/^\s{2,}\S/.test(next)) break;
          } else if (HEAD.test(L[i]) || (!L[i - 1].trim() && !/^\s/.test(L[i]))) break;
          else a[a.length - 1].t.push(L[i].trim());
          i++;
        }
        out.push(bullets(a));
      } else {
        const a = [];
        for (; i < L.length && L[i].trim() && !HEAD.test(L[i]) && !ITEM.test(L[i]) && !HR.test(L[i]) && !/^\s*```/.test(L[i]); i++) a.push(L[i].trim());
        out.push(`<p>${a.map(inline).join("<br>")}</p>`);
      }
    }
    return out.join("");
  }
  function shine(el) {
    const names = [site, ...R.setup.names].map((n) => n.split(/[^\p{L}\p{N}]+/u).filter(Boolean).map((w) => w.replace(/[^\p{L}\p{N}]/gu, "")).join("[^\\p{L}\\p{N}]{0,3}")).filter(Boolean);
    if (!names.length) return;
    const re = new RegExp(`(?<![\\p{L}\\p{N}])(?:${names.join("|")})(?![\\p{L}\\p{N}])`, "giu"),
      walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT),
      nodes = [];
    while (walk.nextNode()) nodes.push(walk.currentNode);
    nodes.forEach((n) => {
      const t = n.textContent;
      if (!t.match(re)) return;
      const s = document.createElement("span");
      s.innerHTML = esc(t).replace(re, "<mark>$&</mark>");
      n.replaceWith(...s.childNodes);
    });
  }

  // the smallest block with that sentence
  function find(el, text) {
    const bare = (t) => t.replace(/[^\p{L}\p{N}]+/gu, ""),
      want = bare(text),
      hit = [...el.querySelectorAll("p, li, h4, tr")].filter((x) => bare(x.textContent).includes(want)).sort((a, b) => a.textContent.length - b.textContent.length)[0];
    if (!hit) return;
    el.querySelectorAll(".hit").forEach((x) => x.classList.remove("hit"));
    hit.classList.add("hit");
    hit.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  function top() {
    const s = R.setup,
      form = setting();
    $("ab").hidden = !s.ready;
    $("a-rg").hidden = $("a-ck").hidden = form;
    seg($("a-rg"), RANGE, range(), (k) => K.set({ range: k === "3m" ? null : k }));
    $("a-co").hidden = form || !who();
    if (who()) $("a-co").innerHTML = `${logo(who())}${firm(who()).label}${ico("close")}`;
    $("a-ck").textContent = s.waiting ? "Asking now" : s.on ? `Asked ${OFTEN[s.every]}${s.checked ? `, last on ${date(s.checked)}` : ""}` : "Switched off";
    $("a-now").hidden = form || !s.on || !s.can;
    $("a-now").disabled = s.waiting;
    $("a-set").innerHTML = form ? "Back" : `${ico("settings")}Settings`;
    $("cta").hidden = form || !s.can;
    $("nt").hidden = form;
    const w = [];
    if (!form && s.ready && !s.on) w.push("Switched off. No new answers come in until it is switched on again.");
    if (s.on && s.used >= s.limit) w.push(`This month's limit of ${many(s.limit, "call")} is used up. It starts again on the 1st.`);
    $("wn").hidden = !w.length;
    $("wn").textContent = w.join(" ");
  }
  function numbers() {
    const n = R.now,
      b = R.before,
      s = R.setup,
      was = (a, c, d, e) => (d ? delta(a / c, d / e, "pp") : "");
    $("kp").hidden = false;
    K.kpis($("kp"), [
      ["Answers naming you", pct(n.named, n.asked), n.asked ? was(n.named, n.asked, b.asked && b.named, b.asked) : "", `${num(n.named)} of ${many(n.asked, "answer")} in ${BEFORE[R.range]}.|The change is against the ${BEFORE[R.range]} before`],
      ["Your page as a source", pct(n.cited, n.search), n.search ? was(n.cited, n.search, b.search && b.cited, b.search) : "", `${num(n.cited)} of ${many(n.search, "answer")} from assistants that search the web.|Gemini is not counted, it is asked without web search`],
      ["Place in lists", n.place == null ? "-" : n.place, n.place != null && b.place != null ? delta(n.place, b.place, "pos") : "", `Average of the ${many(n.listed, "answer")} that name you in a list`],
      ["Questions", num(R.questions.length), `<span class="dl flat">${many(s.companies.filter((c) => c.on).length, "assistant")}</span>`],
      ["Calls this month", num(s.used), `<span class="dl flat">of ${num(s.limit)}</span>`, `One question to one assistant is one call.|About ${num(s.expected)} calls are expected in a full month${s.tone ? `, and up to ${num(s.expected)} more to read the tone` : ""}`],
    ]);
  }
  const span = (i) => (R.step === "month" ? new Date(`${R.buckets[i]}T12:00`).toLocaleDateString("en-GB", { month: "short", year: "numeric" }) : R.step === "week" ? `Week of ${day(R.buckets[i])}` : day(R.buckets[i]));
  function tones(el, H) {
    const all = R.buckets.map((_, i) => Object.keys(TONES).map((t) => Object.values(R.series).reduce((n, v) => n + (v[i] ? v[i][t] : 0), 0))),
      sum = (a) => a.reduce((x, y) => x + y, 0),
      end = (i) => (R.step === "month" ? span(i) : day(R.buckets[i])),
      n = toned(R.now);
    $("lg").innerHTML = n ? Object.entries(TONES).map(([t, [l, c]]) => `<button type="button" data-tone="${t}" style="--c:${c}" title="Read the sentences"><i></i>${l}<b>${pct(R.now[t], n)}</b></button>`).join("") : "";
    if (!n)
      return (el.innerHTML = R.setup.tone
        ? empty(R.setup.waiting ? "Reading the tone now" : "No answer that names you was read in these dates")
        : empty(R.setup.manage ? "See if the answers that name you speak well of you. This takes one more short call for each of them" : "The owner of this site can switch this on", R.setup.manage ? '<button class="pill" type="button" data-set>Switch on in Settings</button>' : ""));
    el.innerHTML = `<div class="fig"></div><div class="ends"><span>${end(0)}</span><span>${many(n, "answer")} that name${n === 1 ? "s" : ""} you</span><span>${all.length > 1 ? end(all.length - 1) : ""}</span></div>`;
    K.cols(
      el.firstChild,
      all.map((a) => a.map((v) => (sum(a) ? (100 * v) / sum(a) : 0))),
      Object.values(TONES).map((t) => t[1]),
      (i) => `${span(i)}|${sum(all[i]) ? Object.values(TONES).map(([l], k) => `${l}: ${all[i][k]} of ${sum(all[i])}`).join("|") : "No answer that names you"}`,
      H - 28,
    );
  }
  const plot = () => (view() === "tone" ? tones : lines)($("plot"), innerWidth > 1100 ? Math.min(460, Math.max(312, $("by").offsetHeight - 90)) : 312);
  // share of answers, one line for each assistant
  function lines(el, H) {
    const mode = view() === "source" ? "cited" : "named",
      base = mode === "cited" ? "search" : "asked",
      ids = R.setup.companies.map((c) => c.id).filter((c) => R.series[c] && (mode === "named" || firm(c).searches)),
      w = el.clientWidth - 32,
      n = R.buckets.length,
      L = 44,
      B = 26,
      X = (i) => L + (n > 1 ? (i * (w - L - 14)) / (n - 1) : (w - L) / 2),
      Y = (v) => H - B - v * (H - B - 14),
      val = (c, i) => {
        const r = R.series[c][i];
        return r && r[base] ? r[mode] / r[base] : null;
      },
      name = span;
    $("lg").innerHTML = ids.map((c) => `<span style="--c:${color(c)}"><i></i>${firm(c).label}</span>`).join("");
    if (!ids.length) return (el.innerHTML = empty(mode === "cited" ? "No answers from assistants that search the web in these dates" : "No answers in these dates"));
    let g = [0, 0.25, 0.5, 0.75, 1].map((v) => `<line x1="${L}" x2="${w}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${L - 9}" y="${Y(v) + 4}" text-anchor="end" fill="var(--muted)">${100 * v}%</text>`).join("");
    const T = Math.min(w < 520 ? 3 : 6, n);
    for (let t = 0; t < T; t++) {
      const i = T > 1 ? Math.round((t * (n - 1)) / (T - 1)) : 0;
      g += `<text x="${X(i)}" y="${H - 5}" text-anchor="${T < 2 ? "middle" : t ? (t === T - 1 ? "end" : "middle") : "start"}" fill="var(--muted)">${T < 2 ? name(i) : R.step === "month" ? name(i) : day(R.buckets[i])}</text>`;
    }
    // equal lines stay visible
    const same = {};
    ids.forEach((c, k) => {
      let d = "",
        dots = "",
        gap = true;
      R.buckets.forEach((_, i) => {
        const v = val(c, i);
        if (v == null) return;
        const key = `${i}:${v.toFixed(3)}`,
          up = (same[key] = (same[key] || 0) + 1) - 1,
          y = Y(v) + (v > 0.5 ? 1 : -1) * up * 3;
        d += `${gap ? "M" : "L"}${X(i).toFixed(1)} ${y.toFixed(1)}`;
        gap = false;
        if (n < 15) dots += `<circle cx="${X(i)}" cy="${y}" r="3.5" fill="${color(c)}" stroke="#fff" stroke-width="1.5"/>`;
      });
      g += `<path d="${d}" fill="none" stroke="${color(c)}" stroke-width="2.25" stroke-linejoin="round" stroke-linecap="round"/>${dots}`;
    });
    el.innerHTML = `<svg data-live width="${w}" height="${H}" role="img" aria-label="Share of answers over time"><g>${g}</g><line class="cur" y1="14" y2="${H - B}" stroke="var(--ink-2)" stroke-opacity=".45" opacity="0"/></svg>`;
    const s = el.firstChild,
      cur = s.querySelector(".cur");
    s.onpointermove = (e) => {
      const r = s.getBoundingClientRect(),
        i = n > 1 ? Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - L) / (w - L - 14)) * (n - 1)))) : 0;
      cur.setAttribute("opacity", 1);
      cur.setAttribute("transform", `translate(${X(i)} 0)`);
      K.showTip(`<div class="h"><span>${name(i)}</span></div><div class="g">${ids.map((c) => { const q = R.series[c][i]; return `<i style="background:${color(c)}"></i><span>${firm(c).label}</span><b>${q && q[base] ? pct(q[mode], q[base]) : "-"}</b><s>${q && q[base] ? `${q[mode]} of ${q[base]}` : ""}</s>`; }).join("")}</div>`, r.left + X(i), r.top + 10, 1);
    };
    s.onpointerleave = () => (K.hideTip(), cur.setAttribute("opacity", 0));
  }
  const mark = (l, c) => {
    if (!l) return '<span class="z" data-tip="Not asked yet">-</span>';
    if (l.error) return `<span class="rs" data-tip="${esc(l.error === "ai_declined" ? `${firm(c).label} would not answer` : "The answer was cut short")}">No answer</span>`;
    const src = l.cited ? `<span class="src" data-tip="Your page is a source">${ico("link")}</span>` : "";
    const how = l.tone ? `<i class="td0" style="--c:${TONES[l.tone][1]}" data-tip="${TONES[l.tone][0]} tone|${esc(l.tone_text)}"></i>` : "";
    return l.named ? `<span class="rs y"${l.place ? ` data-tip="${nth(l.place)} in a list of ${l.places}"` : ""}>${ico("check")}${l.place ? nth(l.place) : '<span class="wd0">Named</span>'}${how}${src}</span>` : `<span class="rs">${src ? "" : '<span class="wd0">Not named</span><span class="nn">no</span>'}${src ? `<span class="wd0">Not named</span>${src}` : ""}</span>`;
  };
  function board() {
    const s = R.setup,
      cols = s.companies.filter((c) => c.on || R.questions.some((q) => q.latest[c.id])),
      full = R.answers > 0;
    $("pg").innerHTML = `<div class="wrap tw">
      <section class="card cc w8" id="cc"><div class="ch"><div class="lg" id="lg"></div><span class="sp"></span><div id="a-vw" role="group" aria-label="Chart"></div><span class="tools"></span></div><div class="plot" id="plot"></div></section>
      <section class="card w4" id="by"><div class="ch"><h3>By assistant</h3>${info("Share of answers that name you. Press one to see only its answers")}</div><div class="who">${cols
        .map((c) => {
          const r = R.by_company[c.id];
          return `<button type="button" data-ai="${c.id}" aria-pressed="${who() === c.id}"><span class="a">${logo(c.id)}${c.label}<b>${r ? pct(r.named, r.asked) : "-"}</b></span><span class="br" style="--w:${r ? (100 * r.named) / r.asked : 0}%;--c:${color(c.id)}"><i></i></span>${
            c.problem && c.on ? `<span class="b bad">${esc(c.problem)}</span>` : `<span class="b">${r ? `Named in ${r.named} of ${r.asked}${c.searches ? `, a source in ${r.cited}` : ", asked without web search"}` : c.on ? (who() && who() !== c.id ? "Hidden by the filter" : s.waiting ? "Asking now" : "No answers in these dates") : "Switched off"}</span>`
          }${
            toned(r) ? `<span class="b tn">${Object.entries(TONES).filter(([t]) => r[t]).map(([t, [l, k]]) => `<span style="--c:${k}"><i class="td0"></i>${r[t]} ${l.toLowerCase()}</span>`).join("")}</span>` : ""
          }</button>`;
        })
        .join("")}</div></section>
      <section class="card tl full" id="qs"><div class="ch"><h3>Questions</h3>${info("The newest answer of each assistant. The share counts all answers in these dates")}<span class="sp"></span><span class="tools"></span></div><div class="bd">${
        R.questions.length
          ? `<table class="gr qa"><thead><tr><th scope="col" class="nc q0">Question</th>${cols.map((c) => `<th scope="col" class="c1"><span class="hl">${logo(c.id)}<span class="wd0">${c.label}</span></span></th>`).join("")}<th scope="col" class="c2">Named</th><th class="e"><span class="sr">Actions</span></th></tr></thead><tbody>${R.questions
              .map((q) => `<tr data-q="${q.id}" tabindex="0"><td class="nc q0"><span class="t">${esc(q.text)}</span><span class="mn">${cols.map((c) => `<span class="${q.latest[c.id] && q.latest[c.id].named ? "" : "off"}">${logo(c.id)}</span>`).join("")}</span></td>${cols.map((c) => `<td class="c1">${mark(q.latest[c.id], c.id)}</td>`).join("")}<td class="c2 r2">${q.asked ? `<b>${pct(q.named, q.asked)}</b><small>${q.named} of ${q.asked}</small>` : '<span class="z">-</span>'}</td><td class="e">${s.can ? `<details class="dd mo0"><summary class="ib" aria-label="More">${ico("more")}</summary><div class="pop">${s.on ? `<button class="o" data-one="${q.id}">${ico("refresh")}<span class="t">Ask now</span></button>` : ""}<button class="o" data-rm="${q.id}">${ico("trash")}<span class="t">Remove</span></button></div></details>` : ""}</td></tr>`)
              .join("")}</tbody></table>`
          : empty("No questions yet", s.can ? '<button class="pill" type="button" data-add>Add questions</button>' : "")
      }</div></section>
      <section class="card w6" id="own"></section><section class="card w6" id="oth"></section></div>`;
    seg($("a-vw"), [["named", "Named"], ["source", "Source"], ["tone", "Tone"]], view(), (k) => K.set({ v: k === "named" ? null : k }));
    if (full && R.now.asked) plot();
    else $("plot").innerHTML = empty(s.waiting ? "Asking your questions now. The first answers show here in a few minutes" : full ? "No answers in these dates" : s.on ? "No answers yet. The daily run asks what is due" : "No answers yet", full || s.waiting || !s.on || !s.can ? "" : '<button class="pill" type="button" data-now>Ask now</button>');
    $("cc").querySelector(".ch").hidden = !(full && R.now.asked);
    if (full && R.now.asked) tools($("cc"), "AI mentions", () => save(`${site}-ai-mentions.csv`, [["from", "assistant", "answers", "named", "answers with search", "your page is a source", "good tone", "neutral tone", "bad tone"]].concat(R.buckets.flatMap((b, i) => Object.entries(R.series).filter(([, v]) => v[i]).map(([c, v]) => [b, firm(c).label, v[i].asked, v[i].named, v[i].search, v[i].cited, v[i].good, v[i].neutral, v[i].bad])))));
    if (R.questions.length)
      tools($("qs"), "AI mentions by question", () =>
        save(`${site}-ai-mentions-questions.csv`, [["question", "answers", "named", "average place"].concat(cols.map((c) => `${c.label} newest`))].concat(R.questions.map((q) => [q.text, q.asked, q.named, q.place == null ? "" : q.place].concat(cols.map((c) => { const l = q.latest[c.id]; return !l ? "" : l.error ? "no answer" : l.named ? `named${l.place ? `, place ${l.place} of ${l.places}` : ""}${l.tone ? `, ${l.tone} tone` : ""}` : "not named"; }))))),
      );
    lists();
  }
  function lists() {
    const draw = (el, key, title, tip, rows, total, none, row, csv) => {
      el.innerHTML = `<div class="ch"><h3>${title}</h3>${info(tip)}<span class="sp"></span><span class="tools"></span></div>${rows.length ? `<ul class="srl">${(more[key] ? rows : rows.slice(0, 8)).map(row).join("")}</ul>${rows.length > 8 && !more[key] ? `<div class="cf"><button class="lk" type="button" data-more="${key}">Show ${total > rows.length ? `${num(rows.length)} of ${num(total)}` : `all ${num(rows.length)}`}</button></div>` : ""}` : empty(none)}`;
      if (rows.length) tools(el, title, csv);
    };
    const path = (u) => u.replace(/^https?:\/\/[^/]+/, "") || "/";
    draw($("own"), "own", "Your pages used as a source", "How many answers link to each page of your site, in these dates", R.own, R.own_count, R.now.search ? "No answer used one of your pages yet" : "Sources come from assistants that search the web", (p) => `<li><a href="${esc(p.url)}" target="_blank" rel="noopener" title="${esc(p.url)}"><span class="h">${mid(path(p.url) === "/" ? "Home page" : path(p.url))}</span><span class="n">${many(p.answers, "answer")}</span></a></li>`, () => save(`${site}-ai-mentions-own-pages.csv`, [["page", "title", "answers"]].concat(R.own.map((p) => [p.url, p.title, p.answers]))));
    draw($("oth"), "others", "Other sites used as a source", "The sites the assistants read for your questions. A link or a mention there can bring you into the answer", R.others, R.others_count, R.now.search ? "No other sites yet" : "Sources come from assistants that search the web", (o) => `<li><button type="button" data-host="${esc(o.host)}"><span class="h"><span>${esc(o.host)}</span>${o.rival ? '<span class="lb p">Competitor</span>' : ""}</span><span class="n">${many(o.answers, "answer")}</span></button></li>`, () => save(`${site}-ai-mentions-other-sites.csv`, [["site", "answers", "pages", "competitor"]].concat(R.others.map((o) => [o.host, o.answers, o.pages, o.rival ? "yes" : ""]))));
  }

  // questions, in the setup and on their own
  function picker(el, after) {
    const have = R.questions.map((q) => q.text.toLowerCase()),
      full = R.questions.length >= R.setup.max_questions,
      found = ideas && ideas.filter((q) => !have.includes(q.text.toLowerCase()));
    if (!R.setup.can) {
      el.innerHTML = R.questions.length ? `<ul class="ql">${R.questions.map((q) => `<li><span>${esc(q.text)}</span></li>`).join("")}</ul>` : '<p class="tip0">No questions yet</p>';
      return;
    }
    el.innerHTML = `<form class="ad"><input class="in" name="q" maxlength="300" placeholder="Type what a customer would ask" aria-label="New question" autocomplete="off"${full ? " disabled" : ""}><button class="pill" type="submit"${full ? " disabled" : ""}>${ico("plus")}Add</button></form>${
      R.questions.length ? `<ul class="ql">${R.questions.map((q) => `<li><span>${esc(q.text)}</span><button class="ib" type="button" data-rm="${q.id}" aria-label="Remove">${ico("close")}</button></li>`).join("")}</ul>` : ""
    }${full ? `<p class="tip0">A site can have ${R.setup.max_questions} questions.</p>` : ""}${
      !ideas ? skel(4) : found.length ? [[0, "Questions people search and find you with", 8], [1, "From your top queries", 4]].map(([k, t, few]) => { const a = found.filter((q) => q.topic === !!k); return a.length ? `<h4>${t}</h4><ul class="sg0">${(more.ideas ? a : a.slice(0, few)).map((q) => `<li><button type="button" data-t="${esc(q.text)}"${full ? " disabled" : ""}>${ico("plus")}<span>${esc(q.text)}</span><small>shown ${K.short(q.impressions)}</small></button></li>`).join("")}</ul>` : ""; }).join("") + (more.ideas || found.length < 9 ? "" : `<div><button class="pill" type="button" data-ideas>Show all ${num(found.length)}</button></div>`) : '<p class="tip0">No queries to suggest from yet. Type what a customer would ask, without your own name in it.</p>'
    }`;
    const add = async (text) => {
      const box = el.querySelector("input");
      try {
        await sapi("ai-answers/questions/", {}, { ...opt, method: "POST", body: { texts: [text] } });
        await fresh();
        after();
        const next = el.isConnected && el.querySelector("input");
        if (next && document.activeElement === document.body && box) next.focus({ preventScroll: true });
      } catch (e) {
        bad(e);
      }
    };
    el.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      const v = e.target.q.value.trim();
      if (v) add(v);
    };
    el.querySelectorAll("[data-t]").forEach((b) => (b.onclick = () => ((b.disabled = true), add(b.dataset.t))));
    el.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = () => remove(b.dataset.rm, after)));
    const wide = el.querySelector("[data-ideas]");
    if (wide) wide.onclick = () => ((more.ideas = true), after());
    if (!ideas)
      sapi("ai-answers/questions/", {}, opt).then(
        (r) => ((ideas = r.found), (places = r.places), el.isConnected && after()),
        () => ((ideas = []), el.isConnected && after()),
      );
  }
  function remove(id, after) {
    const q = R.questions.find((x) => String(x.id) === String(id)),
      gone = () => sapi(`ai-answers/questions/${id}/`, {}, { ...opt, method: "DELETE" }).then(async () => (await fresh(), after(), toast("Removed")), bad);
    if (!q || !Object.keys(q.latest).length) return gone();
    const d = K.dialog("rq", "sm", `<form class="fm"><h3>Remove this question?</h3><p style="margin:0">Its answers are deleted too.</p><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="dk">Remove</button></div></form>`);
    d.querySelector("form").onsubmit = (e) => (e.preventDefault(), d.close(), gone());
  }
  function addBox() {
    const d = K.dialog("aq", "md", '<div class="ch"><h3>Add questions</h3><span class="sp"></span><button class="ib" data-close aria-label="Close"></button></div><div class="db"><div class="stp"></div></div>');
    const note = R.setup.on ? '<p class="tip0">New questions are asked in the next daily run, or when you press Ask now.</p>' : "";
    d.querySelector("[data-close]").innerHTML = ico("close");
    const draw = () => {
      if (!d.open) return;
      picker(d.querySelector(".stp"), draw);
      d.querySelector(".ad").insertAdjacentHTML("afterend", note);
    };
    draw();
    d.addEventListener("close", paint, { once: true });
  }

  function keyBox(c) {
    const d = K.dialog("ky", "sm", `<form class="fm"><h3>${c.key ? "Replace" : "Add"} ${esc(c.key_name)}</h3><p style="margin:0;color:var(--ink-2)">Make one at <a href="${esc(c.help_url)}" target="_blank" rel="noopener" style="color:var(--p)">${esc(c.help_url.replace(/^https:\/\//, "").split("/")[0])}</a>. ${esc(c.maker)} bills your account there for each call.</p><label>Key<input class="in" name="key" type="password" autocomplete="off" required maxlength="400"></label><p class="tip0">It is stored encrypted and never shown again. It is only used to ask your questions.</p><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">${c.key ? "Save" : "Add"}</button></div></form>`);
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const b = d.querySelector(".go");
      b.disabled = true;
      try {
        const r = await sapi("ai-answers/key/", {}, { ...opt, method: "POST", body: { company: c.id, key: e.target.key.value.trim() } });
        R.setup = r.setup;
        F.companies[c.id] = F.companies[c.id] || firm(c.id).model;
        d.querySelector("form").reset();
        d.close();
        toast("Key saved");
        form();
      } catch (x) {
        b.disabled = false;
        bad(x);
      }
    };
  }
  function begin() {
    const s = R.setup;
    F = { companies: {}, every: s.every, limit: s.limit, country: s.country, names: s.names.join(", "), tone: s.tone };
    s.companies.forEach((c) => (s.ready ? c.on : c.key) && (F.companies[c.id] = c.models.some((m) => m.id === c.model) ? c.model : c.models[0].id));
  }
  function form() {
    const s = R.setup,
      off = s.manage ? "" : " disabled";
    if (!F) begin();
    $("kp").hidden = true;
    $("pg").innerHTML = `<div class="wrap tw"><div class="left w8">
      <section class="card" id="s1"><div class="ch"><span class="no">1</span><h3>Assistants</h3></div><div class="stp"><p>Each one is asked on your own key, so the calls are on your account with that company.</p><div>${s.companies
        .map((c) => `<div class="asr"><input type="checkbox" id="c-${c.id}" data-c="${c.id}"${F.companies[c.id] ? " checked" : ""}${off || (c.key ? "" : " disabled")}><label for="c-${c.id}">${logo(c.id)}<span><b>${c.label}</b><small>${c.searches ? "Searches the web and gives its sources" : "Asked without web search, so no sources"}</small></span></label><select class="in" data-m="${c.id}" aria-label="${c.label} model"${off || (c.key ? "" : " disabled")}>${c.models.map((m) => `<option value="${esc(m.id)}"${(F.companies[c.id] || c.model) === m.id ? " selected" : ""}>${esc(m.label)}</option>`).join("")}</select><span class="kst">${
          !s.manage ? (c.key ? "Has a key" : "No key") : c.shared ? `Your Ask AI key, ${esc(c.hint)}` : c.key ? `Key ${esc(c.hint)}<button class="lk" type="button" data-key="${c.id}">Replace</button><button class="lk" type="button" data-nokey="${c.id}">Remove</button>` : `<button class="pill" type="button" data-key="${c.id}">${ico("key")}Add key</button>`
        }</span></div>`)
        .join("")}</div><p class="tip0">Gemini is the assistant from Google, not the AI answers inside Google Search. It is asked without web search, because Google's terms do not allow storing or counting those results. It answers from what it has learned.</p></div></section>
      <section class="card" id="s2"><div class="ch"><span class="no">2</span><h3>Questions</h3>${info("Ask what a customer would ask, without your own name in it. Questions that ask for a list or a pick name the most sites")}</div><div class="stp" id="s2b"></div></section>
      <section class="card" id="s3"><div class="ch"><span class="no">3</span><h3>How often</h3></div><div class="stp"><div class="fgr"><div class="f0">Ask every question<div id="f-ev" role="group" aria-label="How often"></div></div><label>Most calls in one month<input class="in" id="f-li" type="number" min="1" max="${s.max_limit}" value="${F.limit}"${off}></label><label>Search from<select class="in" id="f-co"${off}><option value="" data-icon="country">No country</option>${Object.entries(places).sort((a, b) => a[1].localeCompare(b[1])).map(([k, l]) => `<option value="${k}" data-flag="${esc(k.toLowerCase())}"${k === F.country ? " selected" : ""}>${esc(l)}</option>`).join("")}</select></label><label>Names that count as you<input class="in" id="f-na" value="${esc(F.names)}" placeholder="Your brand, another spelling"${off} autocomplete="off"></label></div><p class="tip0">${esc(site)} always counts. Put a comma between names. Type a name with its capitals, then the same words in a normal sentence do not count.</p><label class="ck0"><input type="checkbox" id="f-to"${F.tone ? " checked" : ""}${off}><span><b>Read how the answers speak about you</b><small>Good, neutral or bad, with the sentence it is based on. The same company reads the answer once more, without web search. That is one more call for each answer that names you.</small></span></label></div></section></div>
      <section class="card w4 sm0" id="s4"></section></div>`;
    picker($("s2b"), form);
    const ev = (k) => ((F.every = +k), seg($("f-ev"), EVERY.map(([a, b]) => [a, b, !s.manage]), String(F.every), ev), sum());
    seg($("f-ev"), EVERY.map(([a, b]) => [a, b, !s.manage]), String(F.every), ev);
    $("f-li").oninput = (e) => ((F.limit = Math.round(+e.target.value) || 0), sum());
    $("f-co").onchange = (e) => (F.country = e.target.value);
    $("f-na").oninput = (e) => (F.names = e.target.value);
    $("f-to").onchange = (e) => ((F.tone = e.target.checked), sum());
    $("pg").querySelectorAll("[data-c]").forEach((b) => (b.onchange = () => (b.checked ? (F.companies[b.dataset.c] = $("pg").querySelector(`[data-m="${b.dataset.c}"]`).value) : delete F.companies[b.dataset.c], sum())));
    $("pg").querySelectorAll("[data-m]").forEach((b) => (b.onchange = () => F.companies[b.dataset.m] && (F.companies[b.dataset.m] = b.value)));
    sum();
  }
  function sum() {
    const s = R.setup,
      q = R.questions.length,
      ids = Object.keys(F.companies),
      n = calls(q, ids.length, F.every),
      once = q * ids.length,
      now = Math.min(once, Math.max(0, F.limit - s.used)),
      ready = q && ids.length && F.limit > 0;
    $("s4").innerHTML = `<div class="ch"><h3>Each month</h3></div><div class="stp"><div class="big">${num(n)}<small>${n === 1 ? "call" : "calls"}</small></div><p>${ready || n ? `${many(q, "question")}, ${many(ids.length, "assistant")}, ${OFTEN[F.every]}.` : !ids.length ? "Add a key for one assistant and pick it." : "Add a question to see how many calls it takes."}${F.tone && n ? ` Reading the tone takes up to ${num(n)} more, one for each answer that names you.` : ""}${F.limit > 0 && n * (F.tone ? 2 : 1) > F.limit ? ` The limit ${n > F.limit ? "stops" : "can stop"} it after ${num(F.limit)}.` : ""}</p>${
      s.manage
        ? `<button class="go" type="button" id="f-ok"${ready ? "" : " disabled"}>${s.on ? "Save" : `Switch on and ask ${once > 1 ? `${num(now)} times now` : "now"}`}</button>${s.on ? '<button class="pill" type="button" id="f-off">Switch off</button>' : s.ready ? '<button class="pill" type="button" id="f-sv">Save, keep it off</button>' : ""}`
        : '<p class="tip0">The owner of this site picks the assistants, pays for the calls and switches this on.</p>'
    }<ul><li style="--c:var(--ic-blue)">${ico("chat")}<span>One question to one assistant is one call. An assistant can search the web several times for it, and most companies bill each search too.</span></li><li style="--c:var(--ic-violet)">${ico("users")}<span>Answers from the API can differ from what people see in the apps.</span></li><li style="--c:var(--ic-teal)">${ico("key")}<span>Only the question is sent, and the country if you pick one.${F.tone ? " For the tone, the part of the answer about you goes back to the same company with your names." : ""}</span></li><li style="--c:var(--ic-orange)">${ico("analytics")}<span>No clicks or visits are counted here. For visits, open <a href="${K.go("ai-traffic/")}" style="color:var(--p);text-decoration:underline">AI traffic</a>.</span></li></ul></div>`;
    const send = async (on, b) => {
      b.disabled = true;
      try {
        await sapi("ai-answers/setup/", {}, { ...opt, method: "POST", body: { ...(on == null ? {} : { on }), companies: F.companies, every: F.every, limit: F.limit, country: F.country, tone: F.tone, names: F.names.split(",").map((x) => x.trim()).filter(Boolean) } });
        toast(on === false ? "Switched off" : on && !s.on ? "Switched on" : "Saved");
        F = null;
        await fresh();
        if (qs.get("edit")) K.set({ edit: null });
        else paint();
        scrollTo(0, 0);
      } catch (e) {
        b.disabled = false;
        bad(e);
      }
    };
    if ($("f-ok")) $("f-ok").onclick = (e) => send(true, e.currentTarget);
    if ($("f-off")) $("f-off").onclick = (e) => send(false, e.currentTarget);
    if ($("f-sv")) $("f-sv").onclick = (e) => send(null, e.currentTarget);
  }

  async function open() {
    const id = qs.get("page");
    if (!id) return;
    const host = id.startsWith("site:") ? id.slice(5) : "",
      how = id.startsWith("tone:") && TONES[id.slice(5)] ? id.slice(5) : "",
      d = K.drawer(host || (how ? "What the answers say about you" : "Answer"), `<div class="pl">${skel(8)}</div>`),
      box = d.querySelector(".db");
    d.addEventListener("close", () => qs.get("page") === id && K.set({ page: null }), { once: true });
    if (host) {
      try {
        const r = await sapi("ai-answers/source/", { host, range: range(), company: qs.get("ai") || null }, opt);
        box.innerHTML = `<div class="so" style="border:0"><h4>Pages the answers link to</h4><ul class="srl">${r.pages.map((p) => `<li><a href="${esc(p.url)}" target="_blank" rel="noopener nofollow" title="${esc(p.url)}"><span class="h"><span>${esc(p.title && !/^https?:/.test(p.title) ? p.title : p.url.replace(/^https?:\/\/(www\.)?/, ""))}</span></span><span class="n">${many(p.answers, "answer")}</span></a></li>`).join("")}</ul></div><div class="so"><h4>Questions they answer</h4><ul class="srl">${r.questions.map((q) => `<li><button type="button" data-open="${q.id}"><span class="h"><span style="white-space:normal">${esc(q.text)}</span></span><span class="h">${q.companies.map(logo).join("")}</span></button></li>`).join("")}</ul></div>`;
        box.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => K.set({ page: b.dataset.open })));
      } catch (e) {
        K.failed(box, e, () => open());
      }
      return;
    }
    if (how) {
      if (!R) await ready;
      try {
        const r = await sapi("ai-answers/tones/", { tone: how, range: range(), company: qs.get("ai") || null }, opt);
        box.innerHTML = `<div class="at"><div id="d-to" role="group" aria-label="Tone"></div></div>${r.sentences.length ? `<ul class="srl tl0">${r.sentences.map((x) => `<li><button type="button" data-open="${x.question}.${x.answer}"><span><q>${esc(x.text)}</q><small>${logo(x.company)}<span>${esc(x.asked)}</span></small></span><span class="n">${date(x.at)}</span></button></li>`).join("")}</ul>${r.count > r.sentences.length ? `<p class="mt0">The newest ${num(r.sentences.length)} of ${num(r.count)}</p>` : ""}` : empty(`No ${how} sentence in these dates`)}`;
        seg($("d-to"), Object.entries(TONES).map(([t, [l]]) => [t, l]), how, (t) => K.set({ page: `tone:${t}` }));
        box.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => K.set({ page: b.dataset.open })));
      } catch (e) {
        K.failed(box, e, () => open());
      }
      return;
    }
    const [question, answer] = id.split(".").map((x) => x.replace(/\D/g, ""));
    let ai = answer ? "" : qs.get("ai") || "",
      at = answer || "";
    const load = async () => {
      let r;
      try {
        r = await sapi(`ai-answers/questions/${question || 0}/`, { company: ai || null, answer: at || null }, opt);
      } catch (e) {
        return K.failed(box, e, load);
      }
      d.querySelector("h3").textContent = r.text;
      const a = r.answer;
      if (!a) return (box.innerHTML = empty(R && R.setup.waiting ? "Asking now" : "This question was not asked yet"));
      const own = (a.sources || []).filter((x) => x.own),
        others = (a.sources || []).filter((x) => !x.own),
        c = firm(r.company),
        row = (x) => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener nofollow" title="${esc(x.url)}"><span class="h"><span>${esc(x.title && !x.own && !/^(https?:|\d+$)/.test(x.title) ? x.title : x.url.replace(/^https?:\/\/(www\.)?/, ""))}</span></span><span class="n">${x.own ? "" : esc(x.url.replace(/^https?:\/\/(www\.)?/, "").split("/")[0])}</span></a></li>`;
      box.innerHTML = `<div class="at"><div id="d-ai" role="group" aria-label="Assistant"></div><details id="d-at"></details></div><div class="vr">${
        a.error
          ? `<span class="lb">${a.error === "ai_declined" ? `${c.label} would not answer` : "The answer was cut short"}</span>`
          : `${a.named ? `<span class="lb y">${ico("check")}Names you${a.place ? `, ${nth(a.place)} in a list of ${a.places}` : ""}</span>` : '<span class="lb">Does not name you</span>'}${a.cited ? `<span class="lb c">${ico("link")}${many(own.length, "page")} of yours ${own.length === 1 ? "is a source" : "are sources"}</span>` : c.searches ? '<span class="lb">Your pages are not a source</span>' : ""}`
      }</div>${a.tone ? `<button class="qt0" type="button" style="--c:${TONES[a.tone][1]}" title="Show it in the answer"><span><i class="td0"></i>${TONES[a.tone][0]} tone</span><q>${esc(a.tone_text)}</q></button>` : ""}${a.text ? `<div class="an">${rich(a.text)}</div>` : ""}${own.length ? `<div class="so"><h4>Your pages</h4><ul class="srl">${own.map(row).join("")}</ul></div>` : ""}${others.length ? `<div class="so"><h4>Other sources</h4><ul class="srl">${others.map(row).join("")}</ul></div>` : ""}<p class="mt0">${esc(c.label)}${a.model ? `, ${esc(a.model)}` : ""}, asked on ${date(a.at, 1)}${a.error ? "" : a.searched ? ", searched the web" : ", did not search the web"}. The app can give another answer.</p>`;
      seg($("d-ai"), r.companies.map((k) => [k, `${logo(k)}${firm(k).label}`]), r.company, (k) => ((ai = k), (at = ""), load()));
      if (r.history.length > 1) K.menu($("d-at"), "calendar", date(a.at), r.history.map((h) => [h.id, date(h.at, 1), h.error ? "no answer" : h.named ? `${h.place ? `${nth(h.place)} of ${h.places}` : "named"}${h.tone ? `, ${h.tone}` : ""}` : "not named"]), a.id, (k) => ((ai = r.company), (at = k), load()));
      const an = box.querySelector(".an");
      if (an && a.named) shine(an);
      if (an && a.tone) box.querySelector(".qt0").onclick = () => find(an, a.tone_text);
      box.scrollTop = 0;
    };
    if (!R) await ready;
    if (R) load();
  }

  function paint() {
    top();
    if (setting()) return form();
    F = null;
    numbers();
    board();
  }
  async function fresh() {
    R = await sapi("ai-answers/", { range: range(), company: qs.get("ai") || null }, opt);
    return R;
  }
  async function all(quiet) {
    const me = ++run;
    clearTimeout(timer);
    if (R && !quiet) ["kp", "pg"].forEach((i) => $(i).classList.add("old"));
    try {
      const r = await sapi("ai-answers/", { range: range(), company: qs.get("ai") || null }, opt);
      if (me !== run) return;
      R = r;
    } catch (e) {
      if (me !== run) return;
      $("kp").hidden = true;
      return K.failed($("pg"), e, () => all());
    }
    ["kp", "pg"].forEach((i) => $(i).classList.remove("old"));
    paint();
    wait();
  }
  function wait() {
    clearTimeout(timer);
    // an open form is not redrawn
    if (R.setup.waiting && !setting()) timer = setTimeout(() => (document.querySelector("dialog[open], .dd[open]") ? wait() : all(true)), 6000);
  }
  async function ask(id) {
    try {
      const r = await sapi("ai-answers/ask/", {}, { ...opt, method: "POST", body: id ? { question: +id } : {} });
      toast(r.calls ? `Asking, ${many(r.calls, "call")}` : "Already asking");
      R.setup.waiting = true;
      paint();
      wait();
    } catch (e) {
      bad(e);
    }
  }
  function askAll() {
    const s = R.setup,
      n = Math.min(R.questions.length * s.companies.filter((c) => c.on).length, Math.max(0, s.limit - s.used)),
      d = K.dialog("an", "sm", `<form class="fm"><h3>Ask now?</h3><p style="margin:0">This takes up to ${many(n, "call")} on your keys${s.tone ? ", and one more for each answer that names you, to read the tone" : ""}. ${num(s.used)} of ${num(s.limit)} are used this month. What was asked in the last 20 hours is left out.</p><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">Ask now</button></div></form>`);
    d.querySelector("form").onsubmit = (e) => (e.preventDefault(), d.close(), ask());
  }
  $("cta").onclick = addBox;
  $("a-now").onclick = askAll;
  $("a-set").onclick = () => ((F = null), K.set({ edit: qs.get("edit") ? null : "1" }));
  $("a-co").onclick = () => K.set({ ai: null });
  $("pg").addEventListener("click", (e) => {
    const t = (s) => e.target.closest(s);
    let b;
    if ((b = t("[data-key]"))) return keyBox(firm(b.dataset.key));
    if ((b = t("[data-nokey]"))) {
      return sapi("ai-answers/key/", {}, { ...opt, method: "DELETE", body: { company: b.dataset.nokey } }).then((r) => ((R.setup = r.setup), delete F.companies[b.dataset.nokey], form(), toast("Key removed")), bad);
    }
    if (setting()) return;
    if (t("[data-add]")) return addBox();
    if (t("[data-now]")) return askAll();
    if (t("[data-set]")) return K.set({ edit: "1" });
    if ((b = t("[data-tone]"))) return K.set({ page: `tone:${b.dataset.tone}` });
    if ((b = t("[data-one]"))) return ask(b.dataset.one);
    if ((b = t("[data-rm]"))) return remove(b.dataset.rm, paint);
    if ((b = t("[data-more]"))) return ((more[b.dataset.more] = true), lists());
    if ((b = t("[data-host]"))) return K.set({ page: `site:${b.dataset.host}` });
    if ((b = t("[data-ai]"))) return K.set({ ai: who() === b.dataset.ai ? null : b.dataset.ai });
    if (!t(".mo0") && (b = t("tr[data-q]"))) K.set({ page: b.dataset.q });
  });
  $("pg").addEventListener("keydown", (e) => e.key === "Enter" && e.target.matches("tr[data-q]") && e.target.click());
  K.on((ch) => {
    const k = Object.keys(ch);
    if ("page" in ch) return open();
    if (R && k.length && k.every((x) => ["v", "edit"].includes(x))) return (paint(), wait());
    if (k.length) return all();
  });
  K.resize(() => R && !setting() && R.now.asked && plot());
  $("kp").className = "kp five";
  $("kp").innerHTML = skel(5, "kpi");
  $("pg").innerHTML = `<div class="wrap"><section class="card full">${skel(8)}</section></div>`;
  const ready = all();
  open();
})();
