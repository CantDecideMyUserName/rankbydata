(function () {
  const { $, api, empty, esc, ico, num, toast } = K;
  const { bad, card, date, fail, form, line, manage, sure, wait, when } = K.form;
  const URL = "account/data-keys/",
    COLOURS = ["var(--p)", "var(--ic-violet)", "var(--ic-teal)", "var(--ic-orange)", "var(--ic-iris)", "var(--ic-amber)"],
    JOB = {
      positions: "Live positions",
      volume: "Search volume",
      ideas: "Keyword ideas",
      site_keywords: "Site keywords",
      compare: "Competitor gap",
      backlinks: "Backlinks",
      authority: "Domain score",
    },
    STATE = { waiting: "Waiting", running: "Running", done: "Done", failed: "Stopped", stopped: "Stopped by you" };
  let D,
    only = "",
    find = "";
  const tool = (slug) => D.tools.find((t) => t.slug === slug),
    lb = (text, on) => `<span class="lb${on ? " p" : ""}">${text}</span>`,
    logo = (t) => `<span class="lg0" style="--lc:${COLOURS[[...t.name].reduce((n, c) => n + c.charCodeAt(0), 0) % COLOURS.length]}" aria-hidden="true">${esc(t.name[0])}</span>`;

  async function load() {
    D = await api(URL);
    paint();
  }
  async function send(method, body, text) {
    D = await api(URL, { method, body });
    paint();
    if (text) toast(text);
  }

  function mine(t) {
    const k = t.key,
      full = k.limit ? Math.min(100, (100 * k.used) / k.limit) : 0;
    return `<div class="kr"><div class="who">${logo(t)}<div class="t0"><b>${esc(t.name)}</b><span class="s">${k.linked ? "Uses your connected Bing" : `Key ending ${esc(k.hint || "hidden")}, added ${date(k.added)}`}</span></div></div><div class="u">${
      t.day ? `${esc(k.today_text)} used today<span class="pb"><i class="${k.today > 0.85 * t.day ? "hi" : ""}" style="width:${Math.min(100, (100 * k.today) / t.day)}%"></i></span>` : k.limit == null ? `${esc(k.used_text)} used in ${D.month}<span class="s">No monthly limit</span>` : `${esc(t.money ? k.used_text : k.used_text.split(" ")[0])} of ${esc(k.limit_text)} used in ${D.month}<span class="pb"><i class="${full > 85 ? "hi" : ""}" style="width:${full}%"></i></span>`
    }${k.held_text ? `<span class="s">${esc(k.held_text)} kept for running jobs</span>` : ""}</div><div class="b">${
      t.day ? '<span class="muted">Free</span>' : k.left_text != null ? `${esc(k.left_text)} left there<span class="s">Read ${when(k.left_at)}${k.resets ? `, renews ${date(k.resets)}` : ""}</span>` : `<span class="muted">${t.says_left ? "Press Check it now to see what is left" : `${esc(t.name)} does not say what is left`}</span>`
    }</div><div class="e">${lb(k.error ? "Problem" : "Works", !k.error)}<details data-m="${t.slug}"></details></div>${k.error ? `<div class="say">${esc(k.error)}</div>` : ""}</div>`;
  }
  const tile = (t) =>
    `<div class="tk"><div class="hd0">${logo(t)}<div><h4>${esc(t.name)}</h4><a href="${esc(t.site)}" target="_blank" rel="noopener">${esc(t.site.replace(/^https:\/\/(www\.)?/, "").replace(/\/$/, ""))}</a></div></div><p>${esc(t.brings)}</p><div class="jb">${t.jobs.map((j) => lb(JOB[j])).join("")}</div><div class="ft"><span class="s">${esc(t.plan)}</span>${t.key ? lb("Added", 1) : `<button class="pill" type="button" data-add="${t.slug}">${ico("plus")}Add key</button>`}</div></div>`;

  const shown = () => {
    const w = find.toLowerCase();
    return D.tools.filter((t) => (!only || t.jobs.includes(only)) && (!w || `${t.name} ${t.brings}`.toLowerCase().includes(w)));
  };
  function tiles() {
    const L = shown();
    $("d-t").innerHTML = L.length ? `<div class="tks">${L.map(tile).join("")}</div>` : empty("No tool fits this");
    $("d-t").querySelectorAll("[data-add]").forEach((b) => (b.onclick = () => add(tool(b.dataset.add))));
  }
  function paint() {
    const keys = D.tools.filter((t) => t.key),
      // one tool leaves nothing to pick
      some = D.choices.filter((c) => c.tools.length > 1 || c.tools.some((t) => t.note));
    $("bd").innerHTML =
      (keys.length ? card("Your keys", keys.map(mine).join("")) : "") +
      (some.length
        ? card(
            "Which tool answers what",
            `<div class="jbs">${some
              .map((c) => {
                const now = c.tools.find((t) => t.slug === c.tool);
                return line(
                  esc(c.label),
                  c.tools.length > 1
                    ? `<select class="in" data-job="${c.job}" id="j-${c.job}">${c.tools.map((t) => `<option value="${t.slug}"${t.slug === c.tool ? " selected" : ""}>${esc(t.name)}</option>`).join("")}</select>${now.note ? `<span class="s">${esc(now.note)}</span>` : ""}`
                    : `${esc(now.name)}${now.note ? `<span class="s">${esc(now.note)}</span>` : ""}`,
                  "",
                  c.tools.length > 1 ? `j-${c.job}` : "",
                );
              })
              .join("")}</div>`,
            some.some((c) => c.tools.length > 1) ? '<span class="muted">Only the tool you pick is used. If it fails, no other key is spent.</span>' : "",
          )
        : "") +
      `<section class="card full"><div class="ch"><h3>${keys.length ? "Add another tool" : "Tools you can add"}</h3><span class="sp"></span><details id="d-o"></details><div class="fbar"><input class="in" type="search" id="d-q" placeholder="Find a tool" aria-label="Find a tool" autocomplete="off" value="${esc(find)}"></div></div>${
        keys.length ? "" : '<p class="sub">You pay the tool yourself. Your key is stored encrypted, only its last letters are shown, and people on your team use the results without seeing it.</p>'
      }<div id="d-t"></div></section>` +
      (D.waiting.length
        ? card(
            "Off on this server",
            D.waiting.map((w) => line(esc(w.name), `${esc(w.note)}<span class="s">To switch it on, set DATAKEYS_CONSENT=${esc(w.slug)} on the server.</span>`)).join(""),
            '<span class="muted">Only admins see this</span>',
          )
        : "") +
      (D.log.length
        ? card(
            "Recent use",
            `<div class="tw log0">${K.table(
              [["What", "l"], ["Site", "l hs"], ["Tool", "l hs"], ["Used", ""], ['<span class="sr">Result</span>', "l"]],
              D.log.map((r) => [
                `${esc(r.what)}<span class="s">${num(r.done)} of ${num(r.total)}, ${when(r.created)}${r.planned ? ", by schedule" : ""}</span>`,
                esc(r.site),
                esc(r.tool),
                esc(r.used || "-"),
                r.error ? `<span class="lb" data-tip="${esc(r.error.message)}" tabindex="0">${STATE[r.state]}</span>` : lb(STATE[r.state], r.state === "done"),
              ]),
            )}</div>`,
          )
        : "");
    const each = (s, fn) => $("bd").querySelectorAll(s).forEach(fn);
    each("[data-job]", (s) => (s.onchange = () => send("PATCH", { job: s.dataset.job, tool: s.value }, "Saved").catch((e) => (bad(e), load()))));
    each("[data-m]", (el) => {
      const t = tool(el.dataset.m);
      manage(el, t.name, [t.check && ["check", "Check it now"], !t.day && ["limit", "Change the limit"], ["add", t.key.linked ? "Use a key instead" : "Replace the key"], null, ["drop", "Remove"]].filter((x) => x !== false), (k) =>
        ({ check: () => check(t), limit: () => limit(t), add: () => add(t), drop: () => drop(t) })[k](),
      );
    });
    K.menu($("d-o"), "filter", only ? JOB[only] : "Any use", [["", "Any use", num(D.tools.length)]].concat(Object.keys(JOB).map((j) => [j, JOB[j], num(D.tools.filter((t) => t.jobs.includes(j)).length)])), only, (k) => ((only = k), paint()), { active: !!only });
    $("d-o").querySelector(".pop").classList.add("r");
    $("d-q").oninput = (e) => ((find = e.target.value.trim()), tiles());
    tiles();
  }

  const amount = (t, v) =>
    `<label>Monthly limit<span class="pre">${t.money ? "$" : ""}<input class="in" name="limit" inputmode="decimal" autocomplete="off" value="${v == null ? "" : v}">${t.money ? "" : esc(t.unit)}</span></label><p class="tip0">Jobs stop when it is reached, until next month. Empty means no limit.</p>`;
  const read = (f) => {
    const v = f.limit.value.replace(/[,\s$]/g, "");
    if (v && !/^\d+(\.\d+)?$/.test(v)) throw new Error("The monthly limit must be a number");
    return v ? +v : null;
  };
  function add(t) {
    const f = form(
      `${t.key ? "New key for" : "Add your key from"} ${esc(t.name)}`,
      `<p class="tip0"><a class="lk at0" href="${esc(t.help)}" target="_blank" rel="noopener">Find it at ${esc(t.name)} ${ico("external")}</a></p>${t.fields
        .map((x) => `<label>${esc(x.label)}<input class="in" name="f-${x.name}" type="${x.secret ? "password" : "text"}" autocomplete="off" spellcheck="false" required></label>${x.hint ? `<p class="tip0">${esc(x.hint)}</p>` : ""}`)
        .join("")}${t.day ? `<p class="tip0">Free. Rank by Data asks it at most ${num(t.day)} questions a day for you.</p>` : amount(t, t.key ? t.key.limit : t.limit)}<p class="tip0">${t.terms.days ? `Results are kept here for ${num(t.terms.days)} days at most. ` : ""}${t.terms.share ? "" : "They never show on links you share. "}<a class="lk at0" href="${esc(t.terms.link)}" target="_blank" rel="noopener">Their terms</a></p>`,
      t.check ? "Check and save" : "Save",
      async (f, d) => {
        const fields = {};
        t.fields.forEach((x) => (fields[x.name] = f[`f-${x.name}`].value));
        const body = { tool: t.slug, fields, limit: t.day ? t.limit : read(f) };
        await send("PUT", body);
        d.close();
        toast(t.check ? `${t.name} works` : "Saved");
      },
    );
    f[`f-${t.fields[0].name}`].focus();
  }
  function limit(t) {
    const f = form(`Limit for ${esc(t.name)}`, amount(t, t.key.limit), "Save", async (f, d) => {
      await send("PATCH", { tool: t.slug, limit: read(f) });
      d.close();
      toast("Saved");
    });
    f.limit.focus();
  }
  async function check(t) {
    try {
      D = await api(`${URL}check/`, { body: { tool: t.slug } });
      paint();
      toast(D.problem || `${t.name} works`, D.problem ? 1 : 0);
    } catch (e) {
      bad(e);
    }
  }
  const drop = (t) =>
    sure(
      `Remove ${esc(t.name)}`,
      t.key.linked ? "Results from Bing searches are deleted. Your Bing connection stays. To use this again, connect Bing again under Connections." : t.terms.days ? "Its results are deleted too, as their terms ask. Positions and volumes from it go from all sites." : "Results you already have stay. Checks planned with it stop.",
      "Remove",
      async (f, d) => {
        await send("DELETE", { tool: t.slug });
        d.close();
        toast("Removed");
      },
    );
  const again = () => (wait(6), load().catch((e) => fail(e, again)));
  again();
})();
