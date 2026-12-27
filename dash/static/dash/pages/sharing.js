(function () {
  const { $, esc, ico, num, qs, sapi, toast } = K;
  const { bad, code, copy, date, sure } = K.form;
  const MS = ["clicks", "impressions", "ctr", "position"],
    plain = { state: false };
  let link,
    setup,
    cards,
    opts,
    saved = "",
    made = "",
    embed = "",
    // result kind, filters taken off
    kind = "",
    gone = [],
    lock = false,
    pass = "",
    run = 0;
  const send = (method, body, p) => sapi(p || "share/", {}, { method, body, state: false }),
    view = () => ({ params: K.state().toString(), options: opts }),
    now = () => JSON.stringify([view(), lock, pass]),
    // none sent: the old one stays
    body = () => Object.assign(view(), lock ? (pass ? { password: pass } : {}) : { password: "" }),
    empty = () => lock && !pass && !(link && link.has_password),
    dirty = () => now() !== saved;

  const { hint, swt } = K.clientView;
  // cards this kind of result has
  const FEW = { ai: ["pages", "groups", "countries", "devices"], ai_disc: ["pages", "groups", "countries"], discover: ["pages", "groups"] },
    mine = () => cards.filter((c) => !FEW[kind] || FEW[kind].includes(c.id));
  function state() {
    if (made)
      return `<h2>Your link</h2>${code("s-url", made)}<p class="muted" style="margin:8px 0 0">Copy it now. It is shown once.</p>${
        link.has_password
          ? '<p class="muted" style="margin:8px 0 0">With a password it does not open inside another web page.</p>'
          : `<details class="emb"><summary class="lk at0">Put it on a web page${ico("chevronDown")}</summary><div style="margin-top:8px">${code("s-emb", embed)}</div></details>`
      }<div class="ac"><button class="pill" type="button" id="s-off">Turn off</button></div>`;
    if (!link)
      return `<h2>Link</h2><div class="muted">${setup.ready ? "No link yet. Pick what to show, then make one." : esc(setup.body || setup.title)}</div>`;
    return `<h2>Link</h2><dl><dt>State</dt><dd><span class="lb p">On</span></dd><dt>Starts with</dt><dd>${esc(link.prefix)}</dd><dt>Made</dt><dd>${date(link.created)}${link.created_by ? ` by ${esc(link.created_by)}` : ""}</dd><dt>Opened</dt><dd>${
      link.views ? `${num(link.views)} ${link.views === 1 ? "time" : "times"}, last ${date(link.last_viewed)}` : "Not yet"
    }</dd></dl><div class="ac"><button class="pill" type="button" id="s-make">${ico("refresh")}New link</button><button class="pill" type="button" id="s-off">Turn off</button></div>`;
  }
  function paint() {
    $("opt").innerHTML = `<section>${state()}</section><section>${swt("lock", "Ask for a password", lock)}${
      lock
        ? `<input class="in" id="s-pass" autocomplete="new-password" spellcheck="false" maxlength="200" aria-label="Password" placeholder="${
            link && link.has_password ? "Leave empty to keep the old one" : "8 letters or more"
          }" value="${esc(pass)}">`
        : ""
    }</section><section><h2>Show</h2>${swt("all", "Numbers and chart", true, "Always shown", true)}${mine()
      .map((c) => swt(c.id, esc(c.label), c.ready && opts.show.includes(c.id), hint(c), !c.ready))
      .join("")}</section><section><h2>Your client can</h2>${swt("dates", "Change the dates", !opts.fixed)}${swt("notes", "See your notes", opts.notes, "On the chart")}</section>`;
    copy($("opt"));
    $("opt")
      .querySelectorAll("[data-k]")
      .forEach(
        (b) =>
          (b.onchange = () => {
            const k = b.dataset.k;
            if (k === "lock") {
              lock = b.checked;
              paint();
              if (lock) $("s-pass").focus();
              return;
            }
            if (k === "dates") opts.fixed = !b.checked;
            else if (k === "notes") opts.notes = b.checked;
            else opts.show = cards.map((c) => c.id).filter((id) => (id === k ? b.checked : opts.show.includes(id)));
            look();
            soon();
          }),
      );
    if ($("s-pass"))
      $("s-pass").oninput = (e) => {
        pass = e.target.value;
        look();
      };
    if ($("s-make"))
      $("s-make").onclick = () => typed() && sure("New link", "The old address stops working.", "Create", (_, d) => make().then(() => d.close()));
    if ($("s-off"))
      $("s-off").onclick = () =>
        sure("Turn off this link?", "Anyone who has it loses access.", "Turn off", async (_, d) => {
          await send("DELETE");
          d.close();
          link = null;
          made = pass = "";
          lock = false;
          paint();
          toast("Turned off");
        });
    look();
  }
  function typed() {
    if (!empty()) return true;
    $("s-pass").focus();
    toast("Type a password of 8 letters or more", 1);
    return false;
  }
  function look() {
    const b = $("cta");
    b.textContent = link ? "Save" : "Create link";
    b.disabled = link ? !dirty() : !setup.ready;
  }
  const keep = (r) => {
    link = r.link;
    opts = link.options;
    lock = link.has_password;
    pass = "";
    saved = now();
    K.note({ warnings: r.warnings });
    paint();
  };
  async function make() {
    const r = await send("POST", body());
    made = r.url;
    embed = `<iframe src="${r.url}?embed=1" title="Search results" width="100%" height="900" style="border:0" loading="lazy"></iframe>`;
    keep(r);
    scrollTo({ top: 0 });
  }
  $("cta").onclick = async () => {
    if (!typed()) return;
    $("cta").disabled = true;
    try {
      if (!link) await make();
      else {
        keep(await send("PATCH", body()));
        toast("Saved. The address stays the same.");
      }
    } catch (e) {
      bad(e);
      look();
    }
  };

  const { preview, soon } = K.clientView(async () => {
    const r = await send("POST", view(), "share/preview/"),
      off = gone.length > 1 ? `${gone.length} filters` : `Filter "${gone[0]}"`,
      told = gone.length ? [`${off} removed. ${K.HIDES[qs.get("type")].why}.`] : [];
    return { ...r, warnings: told.concat(r.warnings || []) };
  });

  // Google shares no searches here
  function trim(m) {
    const no = K.HIDES[m.state.type];
    if (!no) return [];
    const F = qs.getAll("f"),
      of = (f) => m.chips.find((c) => c.f === f) || {},
      bad = (f) => no.dims.includes(of(f).level) && !of(f).error,
      names = F.filter(bad).map((f) => of(f).label);
    if (!names.length) return [];
    qs.delete("f");
    F.filter((f) => !bad(f)).forEach((f) => qs.append("f", f));
    K.address(`${location.pathname}?${qs}`);
    return names;
  }
  // dates asked for, even without data
  const asked = (m) => {
    const st = m.state,
      c = m.compare_options.find((x) => x.id === st.cmp && x.start);
    return m.compare || st.cmp === "off" ? m : { ...m, compare: c || { start: st.cstart, end: st.cend } };
  };
  async function bar() {
    const me = ++run;
    let m = await sapi("meta/");
    if (me !== run) return;
    gone = trim(m);
    if (gone.length) {
      look();
      soon();
      m = await sapi("meta/");
      if (me !== run) return;
    }
    const t = m.state.type,
      repaint = FEW[t] !== FEW[kind];
    kind = t;
    if (repaint) paint();
    K.bar(asked(m), {
      metrics: FEW[t] ? MS.slice(0, 3) : MS,
      types: m.search_types,
      dims: t === "web" ? undefined : ["page"].concat(FEW[t] && FEW[t].includes("countries") ? ["country"] : [], t === "ai" ? ["device"] : [], ["group"]),
    });
  }
  async function start() {
    let r;
    try {
      r = await sapi("share/", {}, plain);
    } catch (e) {
      $("opt").innerHTML = "<section></section>";
      K.failed($("opt").firstChild, e, () => location.reload());
      $("fr").innerHTML = "";
      return;
    }
    ({ link, setup, sections: cards } = r);
    opts = link ? link.options : { show: cards.filter((c) => c.ready && c.id !== "tracked").map((c) => c.id), notes: false, fixed: false };
    lock = !!link && link.has_password;
    if (link) {
      // show the link as it is now
      const was = new URLSearchParams(link.params),
        ch = {};
      new Set([...K.state().keys(), ...was.keys()]).forEach((k) => (ch[k] = was.getAll(k)));
      K.set(ch);
    }
    saved = now();
    paint();
    K.on(() => {
      look();
      soon();
      return bar().catch(bad);
    });
    preview();
    bar().catch(bad);
  }
  addEventListener("beforeunload", (e) => link && dirty() && e.preventDefault());
  start();
})();
