(function () {
  const { $, M, api, day, esc, hideTip, ico, qs, set, site, toast } = K;
  const seg = (el, items, on, pick) => {
    el.classList.add("seg");
    el.innerHTML = items
      .map(
        ([k, l, off, t]) =>
          `<button type="button" aria-pressed="${[].concat(on).map(String).includes(String(k))}" data-k="${k}"${
            off ? (off.big ? ' aria-disabled="true"' : " disabled") : ""
          }${off && off.big ? ` data-tip="${esc(off)}"` : t ? ` data-tip="${esc(t)}"` : ""}>${l}</button>`,
      )
      .join("");
    el.querySelectorAll("button").forEach((b) => (b.onclick = () => b.ariaDisabled || pick(b.dataset.k)));
  };
  // day, week, month
  const grain = (el, meta, now) =>
    seg(
      el,
      [
        ["day", "D", "By day", "These numbers come by week"],
        ["week", "W", "By week", "Pick 22 days or more"],
        ["month", "M", "By month", "Pick 28 days or more"],
      ].map(([k, l, t, why]) => [k, l, meta.granularities.includes(k) ? "" : why, t]),
      now,
      (k) => set({ g: k }),
    );
  // items: [value, label, note, disabled, icon] or null for a line
  const menu = (el, icon, label, items, on, pick, more) => {
    el.className = "dd";
    const act = more && more.active;
    el.innerHTML = `<summary class="pill"${act ? ' aria-pressed="true"' : ""}>${ico(icon)}<span>${label}</span>${ico(
      "chevronDown",
    )}</summary><div class="pop">${items
      .map((x) =>
        !x
          ? "<hr>"
          : `<button class="o" aria-pressed="${String(x[0]) === String(on)}" data-k="${esc(x[0])}"${
              x[3] ? " disabled" : ""
            }>${x[4] ? ico(x[4]) : ""}<span class="t">${x[1]}</span>${x[2] ? `<span class="muted nt">${x[2]}</span>` : ""}</button>`,
      )
      .join("")}${(more && more.html) || ""}</div>`;
    el.querySelectorAll(".o").forEach(
      (b) =>
        (b.onclick = () => {
          el.open = false;
          pick(b.dataset.k);
        }),
    );
  };

  const OPS = [
    ["contains", "contains"],
    ["not_contains", "does not contain"],
    ["equals", "is"],
    ["not_equals", "is not"],
    ["regex", "regex"],
    ["not_regex", "not regex"],
  ];
  const KIND = { web: "sites", ai: "bot", ai_disc: "layers", discover: "cards", news: "note", image: "image", video: "video" };
  // what Google leaves out
  const HIDES = {
    __proto__: null,
    ai: { dims: ["query"], why: "Google does not share the queries for AI answers" },
    ai_disc: { dims: ["query", "device"], why: "Google does not share queries or devices for AI in Discover" },
  };
  const span = (p) => {
    const two = p.start.slice(0, 4) !== p.end.slice(0, 4);
    return p.start === p.end ? day(p.end, 1) : `${day(p.start, two)} to ${day(p.end, 1)}`;
  };
  const own = (a, b, x, y, min, max) =>
    `<form class="form two"><label>From<input class="in" type="date" name="${a}" value="${x || ""}" min="${min}" max="${max}" required></label><label>To<input class="in" type="date" name="${b}" value="${y || ""}" min="${min}" max="${max}" required></label><button class="pill wide">Use</button></form>`;
  // dates of the one under the pointer
  const preview = (box, still) => {
    const now = (t) => (box.querySelector(".dn").textContent = t);
    box.querySelectorAll(".o").forEach((b) => {
      b.onpointerenter = b.onfocus = () => now(b.dataset.d);
      b.onpointerleave = b.onblur = () => now(still);
    });
  };
  // o: now, on, range, list, min, max, pick, own
  function dateMenu(el, o) {
    // the button follows at once
    const say = (t) => (el.querySelector("summary > span:not(.i)").textContent = t),
      chip = (p) =>
        `<button class="o" aria-pressed="${p.id === o.on}" data-k="${p.id}" data-d="${span(p)}"${p.off ? " disabled" : ""}>${p.label.replace(/^Last (?=\d)/, "")}</button>`,
      last = (p) => /^Last (\d|day)/.test(p.label),
      picked = span(o.range);
    menu(
      el,
      "calendar",
      o.now,
      [],
      o.on,
      (k) => {
        say(o.list.find((p) => p.id === k).label);
        o.pick(k);
      },
      {
        html: `<div class="dp"><p class="dn">${picked}</p><h6>Last</h6><div class="g4">${o.list.filter(last).map(chip).join("")}</div><h6>Calendar</h6><div class="g3">${o.list
          .filter((p) => !last(p))
          .map(chip)
          .join("")}</div><h6>Own dates</h6>${own("start", "end", o.range.start, o.range.end, o.min, o.max)}</div>`,
      },
    );
    preview(el, picked);
    el.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      const f = e.target;
      if (f.start.value > f.end.value) return toast("The first date must come before the second", 1);
      say(`${day(f.start.value)} to ${day(f.end.value)}`);
      o.own(f.start.value, f.end.value);
    };
  }
  // dates, compare, filters, metrics
  function bar(meta, o) {
    K.meta = meta;
    const el = $("bar"),
      st = meta.state,
      P = meta.presets,
      cur = P.find((p) => p.id === st.range) || {},
      // one kind of result needs no menu
      types = o.types ? meta.search_types.filter((t) => t.has_data || t.id === (st.type || "web")) : [],
      nice = (p) =>
        p.id === "1d"
          ? "Last day"
          : p.id === "custom"
            ? `${day(meta.range.start)} to ${day(meta.range.end)}`
            : /^\d+ /.test(p.label)
              ? `Last ${p.label}`
              : p.label.replace(/ (Week|Month|Quarter|Date)/, (x) => x.toLowerCase()).replace("to date", "to date");
    el.innerHTML = `<details id="b-date"></details><details id="b-cmp"${K.compare && K.compare.on() ? " hidden" : ""}></details>${
      o.filters === false ? "" : '<details class="dd" id="b-f"></details>'
    }${types.length > 1 ? '<details id="b-type"></details>' : ""}<span class="sp"></span>${
      o.metrics ? '<div id="ms" role="group" aria-label="Metrics"></div>' : ""
    }<div class="chips" id="chips"></div>`;
    // phones: filters get their own row
    document.querySelectorAll(".bar + .chips").forEach((x) => x.remove());
    if (innerWidth <= 860) el.after($("chips"));
    const dated = span;
    const form = (a, b, x, y) => own(a, b, x, y, meta.min_date, meta.through);
    dateMenu($("b-date"), {
      now: nice(cur),
      on: st.range,
      range: meta.range,
      list: P.filter((p) => p.id !== "custom").map((p) => ({ ...p, label: nice(p), off: p.end < meta.earliest })),
      min: meta.min_date,
      max: meta.through,
      pick: (k) => set({ range: k, start: null, end: null }),
      own: (x, y) => set({ range: "custom", start: x, end: y }),
    });
    const CL = {
        off: "No comparison",
        prev: "Previous period",
        yoy: "Same weeks last year",
        pm: "Previous month",
        custom: "Custom",
      },
      C = meta.compare_options,
      against = st.cmp !== "off" && meta.compare ? dated(meta.compare) : "No comparison",
      bare = st.cmp !== "off" && meta.compare && meta.compare.end && meta.earliest && meta.compare.end < meta.earliest;
    menu(
      $("b-cmp"),
      st.cmp === "off" || bare ? "plus" : "check",
      st.cmp === "off"
        ? "Compare"
        : bare
          ? "No earlier data"
          : `vs ${
            st.cmp === "custom" ? `${day(meta.compare.start)} to ${day(meta.compare.end)}` : CL[st.cmp].toLowerCase()
          }`,
      [],
      st.cmp,
      (k) => set({ cmp: k, cstart: null, cend: null }),
      {
        html: `<div class="dp dpc"><p class="dn">${against}</p><div class="g2">${C.filter((c) => c.id !== "custom")
          .sort((a, b) => (a.id === "off") - (b.id === "off"))
          .map(
            (c) =>
              `<button class="o" aria-pressed="${c.id === st.cmp}" data-k="${c.id}" data-d="${c.start ? dated(c) : "No comparison"}"${
                c.end && c.end < meta.earliest ? " disabled" : ""
              }>${CL[c.id]}</button>`,
          )
          .join("")}</div><h6>Own dates</h6>${form("cstart", "cend", meta.compare && meta.compare.start, meta.compare && meta.compare.end)}</div>`,
      },
    );
    preview($("b-cmp"), against);
    $("b-cmp").querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      set({ cmp: "custom", cstart: e.target.cstart.value, cend: e.target.cend.value });
    };
    if (types.length > 1) {
      const none = meta.search_types.filter((t) => !types.includes(t) && t.id !== "ai_disc").map((t) => t.label);
      menu(
        $("b-type"),
        KIND[st.type || "web"],
        types.find((t) => t.id === (st.type || "web")).label,
        types.map((t) => [t.id, t.label, "", 0, KIND[t.id]]),
        st.type || "web",
        (k) => set({ type: k === "web" ? null : k }),
        { html: none.length ? `<p class="no0">No data for ${none.join(" or ")}</p>` : "" },
      );
    }
    if (o.filters !== false) filters(meta, o);
    if (o.metrics) {
      const on = metricsOn(o.metrics);
      picks($("ms"), o.metrics, on, (n) => set({ m: n.join(",") }));
      document.body.style.setProperty("--mc", on.length);
      document.body.classList.toggle("mc", on.length > 2);
    }
  }
  // all, or any mix
  let pt;
  function picks(el, all, on, pick) {
    const full = on.length === all.length;
    el.className = "seg";
    el.innerHTML =
      (all.length > 1 ? `<button data-all aria-pressed="${full}">All</button>` : "") +
      all
        .map(
          (k) =>
            `<button aria-pressed="${on.includes(k)}" data-k="${k}" aria-label="${M[k].l}" data-tip="${M[k].l}" style="--ic:${M[k].c}">${ico(
              M[k].i,
            )}<span class="w">${M[k].l}</span></button>`,
        )
        .join("");
    // no room: words only, then icons
    ["words", "tight"].forEach((c) => {
      const box = el.parentNode;
      if (el.offsetTop > box.firstElementChild.offsetTop + 20 || el.offsetWidth > box.clientWidth) el.className = `seg ${c}`;
    });
    // light up before data arrives
    el.querySelectorAll("button").forEach(
      (b) =>
        (b.onclick = () => {
          const k = b.dataset.k,
            n = !k
              ? full
                ? [all[0]]
                : all
              : !on.includes(k)
                ? all.filter((x) => x === k || on.includes(x))
                : on.length > 1
                  ? on.filter((x) => x !== k)
                  : on;
          if (n === on) return;
          hideTip();
          picks(el, all, n, pick);
          const f = el.querySelector(k ? `[data-k="${k}"]` : "[data-all]");
          if (f) f.focus({ preventScroll: true });
          clearTimeout(pt);
          pt = setTimeout(() => pick(n), 260);
        }),
    );
  }
  const metricsOn = (all) => {
    const v = (qs.getAll("m").join(",") || "").split(","),
      on = all.filter((x) => v.includes(x));
    return on.length ? on : [all[0]];
  };
  // filters this page has
  function choices(meta, o) {
    const N = {
        query: "Query",
        page: "Page",
        country: "Country",
        device: "Device",
        pos: "Position",
        brand: "Brand",
        preset: "Ready-made",
        cluster: "Topic",
        group: "Section",
        source: "Source",
        medium: "Medium",
        channel: "Channel",
        ...o.names,
      },
      opt = {
        country: (meta.countries || []).map((c) => [`include:${c.code}`, c.name, K.flag(c)]),
        device: [
          ["include:MOBILE", "Mobile", ico("mobile")],
          ["include:DESKTOP", "Desktop", ico("desktop")],
          ["include:TABLET", "Tablet", ico("tablet")],
        ],
        pos: [
          ["top3", "Top 3"],
          ["top10", "Top 10"],
          ["top20", "Top 20"],
          ["11to20", "11 to 20"],
        ],
        brand: [
          ["only", "Branded only"],
          ["exclude", "Leave out branded"],
        ],
        preset: [
          ["paa", "Questions"],
          ["longtail", "Long queries"],
          ["llm", "AI style queries"],
        ],
        cluster: (meta.clusters || []).map((c) => [c.id, c.name]),
        group: (meta.groups || []).map((c) => [c.id, c.name]),
        ...o.opts,
      };
    if (meta.brand_configured === false) opt.brand = [];
    if (K.source !== "ga4" && (meta.groups || []).some((g) => g.priority))
      opt.preset = opt.preset.concat([["=priority", "Starred pages"]]);
    const PIC = {
        query: "query",
        page: "page",
        country: "country",
        device: "device",
        pos: "position",
        brand: "tag",
        preset: "idea",
        cluster: "topics",
        group: "folder",
        source: "link",
        medium: "layers",
        channel: "split",
        event: "target",
        traffic: "trendUp",
        priority: "star",
        saved: "star",
      },
      D = o.dims || ["query", "page", "country", "device", "pos", "brand", "preset", "cluster", "group"];
    return { N, opt, PIC, hints: o.hints || {}, dims: D.filter((d) => !(d in opt) || opt[d].length) };
  }
  const NOT = { country: 1, device: 1, event: 1 },
    ASK = { query: "running shoes", page: "/blog", source: "newsletter", medium: "email", channel: "Direct" };
  // draws one kind of filter
  function rule(box, d, { N, opt, hints }, back, add) {
    const at = (s) => box.querySelector(s),
      L = opt[d],
      H = hints[d],
      // only one stays pressed
      press = (row, b) => row.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", x === b));
    let not = false,
      op = "contains";
    box.innerHTML = `<div class="fh"><button class="ib" type="button" data-b aria-label="All filters">${ico("chevronRight")}</button><b>${N[d] || d}</b><span class="sp"></span>${
      NOT[d]
        ? '<span class="seg fn" role="group" aria-label="Match"><button type="button" aria-pressed="true">is</button><button type="button" aria-pressed="false">is not</button></span>'
        : ""
    }</div>${
      L
        ? `${L.length > 8 ? '<input class="in fq" placeholder="Find" aria-label="Find" autocomplete="off">' : ""}<div class="vl"></div>`
        : `<form class="form"><div class="g2" role="group" aria-label="Match">${OPS.map(
            ([v, l], i) => `<button class="o" type="button" aria-pressed="${!i}" data-v="${v}">${l}</button>`,
          ).join(
            "",
          )}</div><label><span class="sr">Text</span><input class="in" name="val" placeholder="${ASK[d] || ""}" required autocomplete="off"${H ? ' list="hints"' : ""}></label><small>Commas for more than one</small><button class="pill wide">Add filter</button></form>${H ? `<datalist id="hints">${H.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>` : ""}`
    }`;
    at("[data-b]").onclick = back;
    if (L) {
      const V = at(".vl"),
        find = at(".fq"),
        is = at(".fn"),
        list = () => {
          const q = find ? find.value.trim().toLowerCase() : "";
          V.innerHTML =
            L.filter(([, l]) => l.toLowerCase().includes(q))
              .slice(0, 200)
              .map(
                ([v, l, pic]) =>
                  `<button class="o" type="button" data-v="${esc(v)}">${pic || ""}<span class="t">${esc(l)}</span></button>`,
              )
              .join("") || '<div class="none">No match</div>';
        };
      list();
      V.onclick = (e) => {
        const b = e.target.closest("[data-v]"),
          v = b && b.dataset.v;
        if (b) add(v[0] === "=" ? v.slice(1) : `${d}:${not ? v.replace(/^include/, "exclude") : v}`);
      };
      if (is)
        is.onclick = (e) => {
          const b = e.target.closest("button");
          if (!b) return;
          press(is, b);
          not = b === is.lastElementChild;
        };
      if (find) {
        find.oninput = list;
        find.onkeydown = (e) => {
          const b = e.key === "Enter" && V.querySelector("button");
          if (b) b.click();
        };
      }
      (find || V.querySelector("button")).focus();
      return;
    }
    const f = at("form"),
      hint = at("small"),
      ops = at(".g2");
    ops.onclick = (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      press(ops, b);
      op = b.dataset.v;
      hint.hidden = !/contains$/.test(op);
      f.val.focus();
    };
    f.onsubmit = (e) => {
      e.preventDefault();
      const T = f.val.value
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean),
        many = T.length > 1 && /contains$/.test(op);
      add(`${d}:${many ? `${op === "contains" ? "any" : "not_any"}:${T.join("\n")}` : `${op}:${f.val.value.trim()}`}`);
    };
    f.addEventListener("paste", (e) => {
      const t = e.clipboardData.getData("text");
      if (/\n/.test(t.trim())) {
        e.preventDefault();
        e.target.value = t
          .split(/\n/)
          .map((x) => x.trim())
          .filter(Boolean)
          .join(", ");
      }
    });
    f.val.focus();
  }
  function filters(meta, o) {
    const el = $("b-f"),
      F = qs.getAll("f"),
      ch = meta.chips || [],
      C = choices(meta, o),
      { N, PIC, dims } = C,
      two = K.compare,
      extra = o.extra || { n: 0, html: "" },
      count = F.length + extra.n,
      add = (f) => {
        el.open = false;
        if (!F.includes(f)) set({ f: F.concat(f) });
      };
    if (two) two.know(meta, C);
    el.innerHTML = `<summary class="pill"${count ? ' aria-pressed="true"' : ""}>${ico("filter")}<span>Filter${
      count ? ` ${count}` : ""
    }</span>${ico("chevronDown")}</summary><div class="pop fp"><div id="f1">${dims
      .map(
        (d) =>
          `<button class="o" type="button" data-dim="${d}">${ico(PIC[d] || "filter")}<span class="t">${N[d] || d}</span>${ico("chevronRight")}</button>`,
      )
      .join("")}${
      two
        ? `<hr><button class="o" type="button" data-two>${ico("split")}<span class="t">${two.on() ? "Change the two sides" : "Compare two filters"}</span></button>`
        : ""
    }${
      (meta.saved_filters || []).length
        ? `<h6>Saved</h6>${meta.saved_filters
            .map(
              (s) =>
                `<div class="sv"><button class="o" type="button" data-s="${s.id}">${ico("star")}<span class="t">${esc(
                  s.name,
                )}</span></button><button class="ib" type="button" data-del="${s.id}" aria-label="Delete ${esc(s.name)}">${ico(
                  "close",
                )}</button></div>`,
            )
            .join("")}`
        : ""
    }${
      F.some((x) => !/^saved:/.test(x))
        ? '<form class="form" id="fs"><label>Save these filters as<input class="in" name="name" maxlength="80" required autocomplete="off"></label><button class="pill">Save</button></form>'
        : ""
    }${extra.html}</div><div id="f2" hidden></div></div>`;
    const back = () => {
      $("f2").hidden = true;
      $("f1").hidden = false;
    };
    function step(d) {
      $("f1").hidden = true;
      $("f2").hidden = false;
      rule(
        $("f2"),
        d,
        C,
        () => {
          back();
          $("f1").querySelector(`[data-dim="${d}"]`).focus();
        },
        add,
      );
    }
    if (two)
      el.querySelector("[data-two]").onclick = () => {
        el.open = false;
        two.open();
      };
    el.querySelectorAll("[data-dim]").forEach((b) => (b.onclick = () => step(b.dataset.dim)));
    el.ontoggle = () => el.open || back();
    el.querySelectorAll("[data-s]").forEach((b) => (b.onclick = () => add(`saved:${b.dataset.s}`)));
    el.querySelectorAll("[data-del]").forEach(
      (b) =>
        (b.onclick = async () => {
          try {
            await api(`saved-filters/${b.dataset.del}/`, { method: "DELETE" });
            toast("Deleted");
            set({ f: F.filter((x) => x !== `saved:${b.dataset.del}`) });
          } catch (x) {
            toast(x.message, 1);
          }
        }),
    );
    if ($("fs"))
      $("fs").onsubmit = async (e) => {
        e.preventDefault();
        const p = new URLSearchParams();
        F.forEach((x) => /^saved:/.test(x) || p.append("f", x));
        try {
          await api("saved-filters/", {
            body: { name: e.target.name.value.trim(), site, source: o.source || K.source, params: p.toString() },
          });
          toast("Saved");
          set({});
        } catch (x) {
          toast(x.message, 1);
        }
      };
    const by = (f, i) => ch.find((z) => z.f === f) || ch[i];
    $("chips").innerHTML =
      (F.length && two && two.on() ? '<span class="muted">On both sides</span>' : "") +
      F.map(
        (f, i, _, c = by(f, i)) =>
          `<span class="cp${c && c.error ? " er" : ""}" title="${esc((c && c.label) || f)}"><span class="t">${esc(
            ((c && c.label) || f) + (c && c.error ? `: ${c.error}` : ""),
          )}</span><button aria-label="Remove filter" data-i="${i}">${ico("close")}</button></span>`,
      ).join("") + (F.length > 1 ? '<button class="lk" id="fx">Clear all</button>' : "");
    $("chips")
      .querySelectorAll("[data-i]")
      .forEach((b) => (b.onclick = () => set({ f: F.filter((_, i) => i !== +b.dataset.i) })));
    if ($("fx")) $("fx").onclick = () => set({ f: null });
  }
  Object.assign(K, { seg, grain, menu, bar, dateMenu, filters, choices, rule, picks, metricsOn, HIDES });
})();
