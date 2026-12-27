(function () {
  const { $, all, api, boot, day, empty, esc, go, ico, kpis, num, path, pc, sapi, site, toast } = K;
  const { addMaps, bad, card, count, covers, date, fail, form, line, manage, maps, sure, track, wait, when } = K.form;
  const S = {},
    plain = { state: false };
  const lb = (text, look) => `<span class="lb s${look ? ` ${look}` : ""}">${text}</span>`,
    put = (p, body, method) => sapi(p, {}, { body, method: method || "PUT", state: false });

  S.general = async () => {
    wait(8);
    const [g, d] = await Promise.all([
        sapi("settings/general/", {}, plain),
        sapi("settings/data/", {}, plain),
      ]),
      c = g.connections,
      held = (k) => {
        const s = d.stored.find((x) => x.source === k);
        return s.first ? `<span class="s">Data from ${day(s.first, 1)} to ${day(s.last, 1)}</span>` : "";
      },
      row = (icon, label, on, text, key) =>
        line(ico(icon) + label, `${on ? text : '<span class="muted">Not connected</span>'}${on ? held(key) : ""}`, lb(on ? "On" : "Off", on && "p")),
      mine = c.can_edit && !boot.admin;
    document.querySelector(".ttl p").textContent = `${K.nm(site)}, added ${date(g.added)}`;
    $("bd").innerHTML =
      `<form class="full card" id="gf" autocomplete="off"><div class="ch"><h3>Site</h3></div>${line(
        "Name",
        `<input class="in" id="g-name" name="name" maxlength="120" required value="${esc(g.name)}">`,
        "",
        "g-name",
      )}${line(
        "About",
        `<textarea class="in" id="g-about" name="about" rows="3" maxlength="1000" placeholder="What the site does and who it is for">${esc(g.about)}</textarea><span class="s">AI apps read this when you connect them to this site.</span>`,
        "",
        "g-about",
      )}${
        boot.admin
          ? line(
              `Daily sync`,
              '<span class="muted">Off stops new data and hides the site from lists.</span>',
              `<input type="checkbox" role="switch" class="swt" name="active" aria-label="Daily sync"${g.active ? " checked" : ""}>`,
            )
          : ""
      }</form>` +
      card(
        "Connected to this site",
        row("search", "Search Console", c.google, c.search ? `${esc(c.search.name)}<span class="s">${covers(c.search)}</span>` : "Connected", "google") +
          (K.social
            ? ""
            : row("bing", "Bing", c.bing, "Queries and pages", "bing") +
              row("analytics", "Analytics", c.has_analytics, "Sessions, pages and key events", "ga4") +
              row("clarity", "Clarity", !!c.clarity, "Scrolling, clicks and page problems", "clarity")),
        `<span class="sp"></span><a class="pill" href="${all(`account/connections/?site=${encodeURIComponent(site)}`)}">${ico("plug")}Change</a>`,
      ) +
      (boot.admin || mine
        ? card(
            "",
            line(
              "Remove site",
              `<span class="muted">${boot.admin ? "Syncing stops. An admin can bring it back from the trash." : "Syncing stops and everything stored for this site is deleted."}</span>`,
              `<button type="button" class="pill" id="g-del">${ico("trash")}Remove</button>`,
            ),
          )
        : "");
    const f = $("gf");
    track(
      f,
      () => ({ name: f.name.value.trim(), about: f.about.value.trim(), ...(f.active ? { active: f.active.checked } : {}) }),
      async (body) => {
        await put("settings/general/", body, "PATCH");
        toast("Saved");
      },
    );
    if ($("g-del"))
      $("g-del").onclick = () => {
        const name = K.nm(site),
          q = form(
          `Remove ${esc(name)}`,
          `<label>Type ${esc(name)} to remove it<input class="in" name="confirm" required spellcheck="false"></label>`,
          "Remove site",
          async (x) => {
            if (x.confirm.value.trim().toLowerCase() !== name.toLowerCase()) throw new Error(`Type ${name} exactly.`);
            if (boot.admin) await put("settings/trash/", {}, "POST");
            else await api(`account/sites/${encodeURIComponent(site)}/`, { method: "DELETE", body: { confirm: site } });
            K.later(`${name} removed`);
            location.replace(all("sites/"));
          },
          { dark: 1 },
        );
        q.confirm.focus();
      };
  };

  // words as chips
  S.brand = async () => {
    wait(6);
    const b = await sapi("settings/brand/", {}, plain);
    let words = b.brand_keywords.slice(),
      run = 0,
      timer;
    $("bd").innerHTML = `<form class="card" id="bf" autocomplete="off"><div class="ch"><h3>Words</h3></div><div class="fm" style="padding-top:0"><div class="wb" id="wb"><input id="w-in" aria-label="Add a brand word" placeholder="Type a word, then Enter" spellcheck="false"></div><div id="sg0" hidden><div class="muted" style="margin-bottom:7px">Suggested from your queries</div><div class="ads" id="ads"></div></div><label>Pattern, if words are not enough<input class="in" id="w-re" name="regex" value="${esc(b.brand_regex)}" maxlength="500" spellcheck="false" placeholder="acme|a c m e"></label></div></form><section class="card" id="bm"><div class="ch"><h3>Matching queries</h3></div><div id="mt"></div></section>`;
    const f = $("bf"),
      box = $("wb"),
      type = $("w-in");
    let look = () => {},
      ideas = [];
    const read = () => ({ brand_keywords: words, brand_regex: f.regex.value.trim() });
    const paint = () => {
      box.querySelectorAll(".cp").forEach((x) => x.remove());
      type.insertAdjacentHTML(
        "beforebegin",
        words
          .map((w, i) => `<span class="cp">${esc(w)}<button type="button" data-i="${i}" aria-label="Remove ${esc(w)}">${ico("close")}</button></span>`)
          .join(""),
      );
      box.querySelectorAll("[data-i]").forEach((x) => (x.onclick = () => change(words.filter((_, i) => i !== +x.dataset.i))));
      let known = null;
      try {
        known = f.regex.value.trim() && new RegExp(f.regex.value.trim(), "i");
      } catch (e) {
        // half typed
      }
      const left = ideas.filter((x) => !words.includes(x[0]) && !(known && known.test(x[0])));
      $("sg0").hidden = !left.length;
      $("ads").innerHTML = left
        .map(([w, n]) => `<button class="ad" type="button" data-w="${esc(w)}">${ico("plus")}${esc(w)}<span class="muted">${num(n)}</span></button>`)
        .join("");
      $("ads").querySelectorAll("button").forEach((x) => (x.onclick = () => change(words.concat(x.dataset.w))));
    };
    const change = (next) => {
      words = next;
      paint();
      look();
      matches();
    };
    const add = (text) => {
      const more = text
        .split(/[,\n]/)
        .map((x) => x.trim().toLowerCase().replace(/\s+/g, " "))
        .filter((x, i, a) => x && a.indexOf(x) === i && !words.includes(x));
      type.value = "";
      if (more.length) change(words.concat(more));
    };
    const mark = (q) => {
      const hit = words.filter((w) => q.includes(w)).sort((x, y) => y.length - x.length)[0],
        at = hit ? q.indexOf(hit) : -1;
      return at < 0 ? esc(q) : `${esc(q.slice(0, at))}<mark>${esc(hit)}</mark>${esc(q.slice(at + hit.length))}`;
    };
    const matches = () => {
      clearTimeout(timer);
      const me = ++run;
      $("mt").classList.add("old");
      timer = setTimeout(async () => {
        let html;
        try {
          const r = await put("settings/preview/", { kind: "brand", ...read() }, "POST"),
            list = (r.sample || []).map((x) => (typeof x === "string" ? x : x.query || x.label || x.text || ""));
          html = r.matches
            ? `<div class="mt"><strong>${num(r.matches)}</strong><span>${r.matches === 1 ? "query counts" : "queries count"} as branded</span></div><ul class="smp">${list.map((x) => `<li>${mark(x)}</li>`).join("")}</ul>`
            : empty(words.length || f.regex.value.trim() ? "<b>No queries match</b>Try another word." : "<b>No brand words yet</b>Add a word to see what matches.");
        } catch (e) {
          html = empty(esc(e.message));
        }
        if (me !== run) return;
        $("mt").innerHTML = html;
        $("mt").classList.remove("old");
      }, 300);
    };
    const strip = async () => {
      const r = await sapi("branded/", { range: "28d", sm: "clicks" }, plain).catch(() => null);
      if (!r || r.unavailable || !r.totals) return ($("kp").innerHTML = "");
      const t = r.totals.cur,
        named = (t.branded || 0) + (t.non_branded || 0),
        // Google does not name these
        hidden = t.anonymized == null ? t.other : t.anonymized;
      kpis($("kp"), [
        ["Branded clicks", num(t.branded), "", "Last 28 days"],
        ["Other clicks", num(t.non_branded), "", "Last 28 days"],
        ["Branded share", t.branded ? pc(t.branded / named) : named ? "0%" : "-", "", "Of the queries Google names"],
        ["Hidden", num(hidden), "", "Clicks from queries Google does not name"],
      ]);
    };
    box.onclick = (e) => e.target === box && type.focus();
    type.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === ",") {
        e.preventDefault();
        add(type.value);
      } else if (e.key === "Backspace" && !type.value && words.length) change(words.slice(0, -1));
    };
    type.onblur = () => type.value.trim() && add(type.value);
    type.addEventListener("paste", (e) => {
      const text = e.clipboardData.getData("text");
      if (/[,\n]/.test(text)) {
        e.preventDefault();
        add(text);
      }
    });
    f.regex.addEventListener("input", () => {
      paint();
      matches();
    });
    paint();
    look = track(f, read, async (body) => {
      const r = await put("settings/brand/", body);
      words = r.brand_keywords.slice();
      paint();
      toast("Saved");
      strip();
    });
    matches();
    strip();
    const r = await sapi("ai/quick/", {}, plain).catch(() => null);
    if (r) {
      ideas = r.output.brand.keywords.map((w, i) => [w, r.output.brand.counts[i]]).filter(([, n]) => n).slice(0, 12);
      paint();
    }
  };

  const STATE = { done: "Done", running: "Running", failed: "Did not finish" };
  S.data = async () => {
    wait(6);
    const d = await sapi("settings/data/", {}, plain);
    if (d.waiting) {
      $("wn").textContent = "Your older data is on its way. New days appear here as they arrive.";
      $("wn").hidden = false;
    }
    const icon = { google: "search", bing: "bing", ga4: "analytics", clarity: "clarity" };
    $("bd").innerHTML =
      card(
        "Stored",
        `<div class="tw"><table class="tb"><thead><tr><th>Source</th><th class="l hs">Holds</th><th>First day</th><th>Last day</th><th class="hs">Days</th></tr></thead><tbody>${d.stored
          .map(
            (s) =>
              `<tr${s.first ? "" : ' class="off"'}><td><span class="st0">${ico(icon[s.source])}${s.label}</span></td><td class="l hs muted">${s.first ? s.holds : ""}</td><td>${
                s.first ? day(s.first, 1) : s.connected ? "Waiting" : "Not connected"
              }</td><td>${s.last ? day(s.last, 1) : ""}</td><td class="hs">${s.days ? num(s.days) : "-"}</td></tr>`,
          )
          .join("")}</tbody></table></div>`,
        `<span class="sp"></span><a class="pill" href="${all(`account/connections/?site=${encodeURIComponent(site)}`)}">${ico("plug")}Change</a>`,
      ) +
      card(
        "Last syncs",
        d.syncs.length
          ? `<div class="tw"><table class="tb"><thead><tr><th>Started</th><th class="l">Source</th><th class="l hs">Days</th><th class="hs">Rows</th><th>Result</th></tr></thead><tbody>${d.syncs
              .map(
                (r) =>
                  `<tr><td>${when(r.started)}</td><td class="l two">${esc(r.source)}<span class="s">${esc(r.error || r.parts.join(", "))}</span></td><td class="l hs muted">${
                    r.first ? (r.first === r.last ? day(r.last, 1) : `${day(r.first, r.first.slice(0, 4) !== r.last.slice(0, 4))} to ${day(r.last, 1)}`) : "-"
                  }</td><td class="hs">${r.rows ? num(r.rows) : "-"}</td><td>${lb(STATE[r.state], { done: "p", failed: "w" }[r.state])}</td></tr>`,
              )
              .join("")}</tbody></table></div>`
          : empty("<b>No syncs yet</b>Each sync shows here once it has run."),
      );
    K.fresh("google");
  };

  S.indexing = async () => {
    wait(8);
    const [s, m, x] = await Promise.all([
      sapi("indexing/settings/", {}, plain),
      sapi("indexing/sitemaps/", {}, plain),
      sapi("indexing/summary/", {}, plain),
    ]);
    const strip = (z, q) =>
      kpis($("kp"), [
        ["Pages in sitemaps", num(z.pages.active)],
        ["Checked", num(z.progress.inspected)],
        ["On Google", num(z.counts.indexed), `<span class="muted">of ${num(z.progress.inspected)} checked</span>`],
        ["Checks left today", `${num(q.left)} of ${num(q.limit)}`],
      ]);
    strip(x, s.quota);
    $("bd").innerHTML =
      `<form class="full card" id="xf" autocomplete="off"><div class="ch"><h3>Indexing checks</h3><span class="sp"></span><a class="pill" href="${go("indexing/")}">${ico("indexing")}Open Indexing</a></div>${line(
        "Run checks",
        `<span class="muted">${s.connected ? (s.last_run ? `Last checked ${when(s.last_run)}` : "Not checked yet") : "Connect Search Console first."}</span>`,
        `<input type="checkbox" role="switch" class="swt" name="enabled" aria-label="Run indexing checks"${s.enabled ? " checked" : ""}${s.connected ? "" : " disabled"}>`,
      )}${line(
        "Checks a day",
        '<span class="muted">Google allows 2,000 a day for each site.</span>',
        `<input class="in n" id="x-day" type="number" name="daily_limit" min="1" max="2000" required value="${s.daily_limit}">`,
        "x-day",
      )}${line(
        "Pages to follow",
        '<span class="muted">The most pages to keep checking, 5,000 at most.</span>',
        `<input class="in n" id="x-max" type="number" name="max_pages" min="1" max="5000" required value="${s.max_pages}">`,
        "x-max",
      )}${s.last_error ? line("Last problem", esc(s.last_error)) : ""}</form><section class="card full" id="xs"></section>`;
    const f = $("xf");
    track(
      f,
      () => ({ enabled: f.enabled.checked, daily_limit: +f.daily_limit.value, max_pages: +f.max_pages.value }),
      async (body) => {
        const r = await put("indexing/settings/", body);
        strip(x, r.quota);
        toast("Saved");
      },
    );
    sitemaps(m);
  };
  function sitemaps(m) {
    const el = $("xs");
    el.innerHTML = `<div class="ch"><h3>Sitemaps</h3><span class="sp"></span><button class="pill" type="button" id="x-ref">${ico("refresh")}Read again</button><button class="pill" type="button" id="x-add">${ico("plus")}Add sitemaps</button></div><div class="bd"></div><div class="cf"><span class="ct"></span></div>`;
    const draw = (z) => maps(el, z, again),
      again = () => sapi("indexing/sitemaps/", {}, plain).then(draw, bad);
    draw(m);
    $("x-ref").onclick = async () => {
      $("x-ref").disabled = true;
      try {
        const z = await put("indexing/sitemaps/refresh/", {}, "POST");
        await again();
        toast(`${count(z.pages, "page")}, ${num(z.new)} new`);
      } catch (e) {
        bad(e);
      }
      $("x-ref").disabled = false;
    };
    $("x-add").onclick = () => addMaps(again);
  }

  S.redirects = async () => {
    wait(6);
    const SHOWN = 100,
      picked = new Set(),
      url = "redirects/",
      names = (r) => (new URL(r.old).origin === new URL(r.new).origin ? path : (u) => u),
      cell = (u, show, more) => `<span class="t" title="${esc(u)}" style="display:block">${esc(show(u))}</span>${more || ""}`;
    let r,
      find = "",
      most = SHOWN;
    const take = (z) => {
      r = z;
      picked.clear();
      paint();
    };
    const drop = (ids, title) =>
      sure(title, ids.length === 1 ? "The old page shows with its own numbers again." : "The old pages show with their own numbers again.", "Delete", async (_, d) => {
        const z = await sapi(url, {}, { method: "DELETE", body: { ids }, state: false });
        d.close();
        toast(z.removed === 1 ? "Redirect deleted" : `${count(z.removed, "redirect")} deleted`);
        take(z);
      });
    const rows = () => {
      const hit = r.rows.filter((x) => !find || `${x.old} ${x.new}`.toLowerCase().includes(find)),
        list = hit.slice(0, most);
      $("rd-l").innerHTML = hit.length
        ? K.table(
            [
              r.can_edit ? ['<span class="sr">Pick</span>', "ck0"] : null,
              ["Old page", "l"],
              ["New page", "l"],
              ["Added", "hs"],
              r.can_edit ? ['<span class="sr">Actions</span>', "ac0"] : null,
            ].filter(Boolean),
            list.map((x) => {
              const show = names(x);
              return [
                r.can_edit ? `<input type="checkbox" data-c="${x.id}" aria-label="Pick ${esc(show(x.old))}"${picked.has(x.id) ? " checked" : ""}>` : null,
                cell(x.old, show),
                cell(x.new, show, x.counts_under === x.new ? "" : `<span class="s">Counts under ${esc(show(x.counts_under))}</span>`),
                date(x.added),
                r.can_edit ? `<button class="ib" type="button" data-x="${x.id}" aria-label="Delete the redirect of ${esc(show(x.old))}" data-tip="Delete">${ico("trash")}</button>` : null,
              ].filter((c) => c !== null);
            }),
          )
        : empty("No matches");
      $("rd-m").hidden = hit.length <= list.length;
      $("rd-l").querySelectorAll("[data-c]").forEach(
        (b) =>
          (b.onchange = () => {
            picked[b.checked ? "add" : "delete"](+b.dataset.c);
            some();
          }),
      );
      $("rd-l")
        .querySelectorAll("[data-x]")
        .forEach((b) => (b.onclick = () => drop([+b.dataset.x], "Delete this redirect?")));
      some();
    };
    const some = () => {
      const b = $("rd-d");
      if (!b) return;
      b.hidden = !picked.size;
      b.innerHTML = `${ico("trash")}Delete ${num(picked.size)}`;
      b.onclick = () => drop([...picked], `Delete ${count(picked.size, "redirect")}?`);
    };
    const paint = () => {
      const cta = $("cta");
      if (cta) {
        cta.disabled = r.total >= r.limit;
        cta.onclick = add;
      }
      const used = `${num(r.total)} of ${num(r.limit)}`;
      $("bd").innerHTML = card(
        "",
        r.rows.length
          ? `<div class="ch"><h3>${ico("split")}Redirects</h3><span class="muted">${used}</span><span class="sp"></span><button class="pill" type="button" id="rd-d" hidden></button>${
              r.total > 10 ? `<input class="in" id="rd-q" placeholder="Search" aria-label="Search redirects" autocomplete="off" value="${esc(find)}">` : ""
            }</div><div class="tw rd0" id="rd-l"></div><div class="cf" id="rd-m" hidden><button class="lk" type="button">Show more</button></div>`
          : empty(
              `<b>No redirects yet</b>${r.can_edit ? "Add the old and the new address of a page that moved." : "Nobody added one for this site."}`,
              `<span class="muted">${used}</span>`,
            ),
      );
      if (!r.rows.length) return;
      if ($("rd-q"))
        $("rd-q").oninput = (e) => {
          find = e.target.value.trim().toLowerCase();
          most = SHOWN;
          rows();
        };
      $("rd-m").firstChild.onclick = () => {
        most += SHOWN;
        rows();
      };
      rows();
    };
    const add = () => {
      let many = false;
      const f = form(
        "Add redirects",
        `<div role="group" aria-label="How many" id="rf-n"></div><div id="rf-1" class="form0"><label>Old page<input class="in" name="old" maxlength="1200" spellcheck="false" autocapitalize="off" placeholder="/old-page"></label><label>New page<input class="in" name="new" maxlength="1200" spellcheck="false" autocapitalize="off" placeholder="/new-page"></label></div><div id="rf-2" class="form0" hidden><label>One pair on each line: old page, then new page<textarea class="in" name="text" rows="8" spellcheck="false" autocapitalize="off" placeholder="/old-page /new-page"></textarea></label></div><div id="rf-r" class="form0"></div>`,
        "Add",
        async (q, d) => {
          const body = many ? { text: q.text.value } : { old: q.old.value, new: q.new.value };
          if (many ? !body.text.trim() : !body.old.trim() || !body.new.trim()) throw new Error("Add an old and a new address.");
          const z = await sapi(url, {}, { method: "POST", body, state: false }),
            bad = z.problems,
            done = z.added ? `${count(z.added, "redirect")} added` : z.had ? "Already on the list" : "";
          take(z);
          if (!bad.length) {
            d.close();
            return toast(done);
          }
          // keep what needs a change
          q.text.value = bad.map((b) => b.text).join("\n");
          $("rf-r").innerHTML = `<div class="pk rf0"><strong>${done ? `${done}. ` : ""}${count(bad.length, "line")} left to fix</strong>${bad
            .map((b) => `<div><span class="t" title="${esc(b.text)}">${esc(b.text)}</span><span class="muted">${esc(b.message)}</span></div>`)
            .join("")}</div>`;
        },
        { wide: 1 },
      );
      const turn = (k) => {
        many = k === "many";
        K.seg($("rf-n"), [["one", "One"], ["many", "Many"]], k, turn);
        $("rf-1").hidden = many;
        $("rf-2").hidden = !many;
        $("rf-r").innerHTML = "";
        (many ? f.text : f.old).focus();
      };
      turn("one");
    };
    take(await sapi(url, {}, plain));
  };

  const PAGES = { google: "google/", bing: "bing/", ga4: "analytics/" };
  S.filters = async () => {
    wait(5);
    const paint = async () => {
      const { items } = await api(`saved-filters/?site=${encodeURIComponent(site)}`);
      $("bd").innerHTML = items.length
        ? card(
            "",
            `<div class="tw open"><table class="tb"><thead><tr><th>Name</th><th class="l">Shows</th><th class="l hs">Works on</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${items
              .map(
                (s, i) =>
                  `<tr><td><span class="st0">${esc(s.name)}</span></td><td class="l" style="white-space:normal"><span class="rs">${s.labels.map((x) => `<span class="lb"><span class="t">${esc(x)}</span></span>`).join("")}</span></td><td class="l hs muted">${s.site ? "This site" : "All sites"}</td><td><span class="rt"><a class="pill hs" href="${go(`${PAGES[s.source] || PAGES.google}?f=saved:${s.id}`)}">Open</a><details data-i="${i}"></details></span></td></tr>`,
              )
              .join("")}</tbody></table></div>`,
          )
        : card(
            "",
            empty("<b>No saved filters yet</b>Pick a filter on Performance, then save it there.", `<a class="pill" href="${go("google/")}">Open Performance</a>`),
          );
      $("bd")
        .querySelectorAll("details[data-i]")
        .forEach((el) => {
          const s = items[el.dataset.i];
          manage(
            el,
            s.name,
            [
              ["open", "Open"],
              ["edit", "Edit"],
              ["delete", "Delete"],
            ],
            (k) =>
              k === "open"
                ? (location.href = go(`${PAGES[s.source] || PAGES.google}?f=saved:${s.id}`))
                : k === "edit"
                  ? edit(s)
                  : sure(`Delete ${esc(s.name)}?`, "", "Delete", async (_, d) => {
                      await api(`saved-filters/${s.id}/`, { method: "DELETE" });
                      d.close();
                      toast("Deleted");
                      paint();
                    }),
          );
        });
    };
    const edit = (s) => {
      let keep = s.filters.slice();
      const f = form(
          "Edit filter",
          `<label>Name<input class="in" name="name" maxlength="80" required value="${esc(s.name)}"></label><label>Works on<select class="in" name="site"><option value="${esc(site)}"${s.site ? " selected" : ""}>${esc(site)}</option><option value=""${s.site ? "" : " selected"}>All sites</option></select></label><div><div class="muted" style="font-size:13px;margin-bottom:5px">Shows</div><div class="ads" id="ef"></div></div>`,
          "Save",
          async (q, d) => {
            await api(`saved-filters/${s.id}/`, { method: "PATCH", body: { name: q.name.value.trim(), site: q.site.value || null, filters: keep } });
            d.close();
            toast("Saved");
            paint();
          },
        ),
        draw = () => {
          $("ef").innerHTML = keep
            .map(
              (x, i) =>
                `<span class="cp">${esc(s.labels[s.filters.indexOf(x)])}${keep.length > 1 ? `<button type="button" data-i="${i}" aria-label="Remove ${esc(s.labels[s.filters.indexOf(x)])}">${ico("close")}</button>` : "&nbsp;&nbsp;"}</span>`,
            )
            .join("");
          $("ef").querySelectorAll("button").forEach(
            (b) =>
              (b.onclick = () => {
                keep = keep.filter((_, i) => i !== +b.dataset.i);
                draw();
              }),
          );
        };
      draw();
      f.name.focus();
    };
    await paint();
  };

  const open = S[K.section] || S.general,
    start = () => open().catch((e) => fail(e, start));
  start();
})();
