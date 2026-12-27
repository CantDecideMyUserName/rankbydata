(function () {
  const { $, api, esc, ico, num, qs, sapi, site, toast } = K;
  const { bad, code, copy, date, sure } = K.form;
  const { swt } = K.clientView;
  let P = [],
    S = [],
    cards,
    setup,
    mine,
    now = null,
    F,
    saved = "",
    made = null,
    run = 0,
    find = "";
  const root = `portals/`,
    send = (p, method, body) => sapi(root + p, {}, { method, body, state: false }),
    params = () => K.state().toString(),
    want = () => ({ name: F.name.trim(), sites: F.sites, options: F.options, params: params() }),
    mark = () => JSON.stringify([want(), F.lock, F.password]),
    dirty = () => mark() !== saved,
    own = () => !now || now.owns,
    fresh = () => ({
      name: "",
      sites: [site],
      options: { show: cards.filter((c) => c.id !== "tracked").map((c) => c.id), notes: false, fixed: false },
      lock: false,
      password: "",
    });
  const { preview, soon } = K.clientView(() =>
    api(`s/${site}/portals/preview/`, { body: Object.assign(want(), { name: F.name.trim() || "Your client" }) }),
  );

  function head() {
    if (made)
      return `<h2>Your link</h2>${code("s-url", made)}<p class="muted" style="margin:8px 0 0">Copy it now. It is shown once.</p>${
        now.has_password
          ? '<p class="muted" style="margin:8px 0 0">With a password it does not open inside another web page.</p>'
          : `<details class="emb"><summary class="lk at0">Put it on a web page${ico("chevronDown")}</summary><div style="margin-top:8px">${code(
              "s-emb",
              `<iframe src="${made}?embed=1" title="Search results" width="100%" height="900" style="border:0" loading="lazy"></iframe>`,
            )}</div></details>`
      }<div class="ac"><button class="pill" type="button" id="p-off">Delete</button></div>`;
    if (!now)
      return `<h2>New portal</h2><div class="muted">${setup.ready ? "One link that opens several sites of one client." : esc(setup.body || setup.title)}</div>`;
    return `<h2>Portal</h2><dl><dt>Starts with</dt><dd>${esc(now.prefix)}</dd><dt>Made</dt><dd>${date(now.created)}${
      now.created_by ? ` by ${esc(now.created_by)}` : ""
    }</dd><dt>Opened</dt><dd>${
      now.views ? `${num(now.views)} ${now.views === 1 ? "time" : "times"}, last ${date(now.last_viewed)}` : "Not yet"
    }</dd></dl>${now.edit ? `<div class="ac">${now.owns ? `<button class="pill" type="button" id="p-make">${ico("refresh")}New link</button>` : ""}<button class="pill" type="button" id="p-off">Delete</button></div>` : ""}`;
  }
  const rows = () => {
    const q = find.toLowerCase(),
      L = S.filter((s) => !q || `${s.domain} ${s.name}`.toLowerCase().includes(q));
    return L.length
      ? L.map(
          (s) =>
            `<label class="ck">${K.fav(s.domain)}<span class="t">${esc(K.nm(s.domain))}</span>${s.has_data ? "" : '<span class="muted">No data yet</span>'}<input type="checkbox" value="${esc(s.domain)}"${
              F.sites.includes(s.domain) ? " checked" : ""
            }${s.domain === site ? " disabled" : ""}></label>`,
        ).join("")
      : '<div class="muted" style="padding:8px">No such site</div>';
  };
  function paint() {
    const o = F.options;
    $("opt").innerHTML = `${
      P.length
        ? `<section class="who1"><label class="muted" for="p-one">Portal</label><select class="in" id="p-one">${P.map(
            (p) => `<option value="${p.id}"${now && p.id === now.id ? " selected" : ""}>${esc(p.name)}</option>`,
          ).join("")}${mine ? `<option value=""${now ? "" : " selected"}>New portal</option>` : ""}</select></section>`
        : ""
    }<section>${head()}</section><section><label class="lbl" for="p-name">Client</label><input class="in" id="p-name" maxlength="80" autocomplete="off" placeholder="Acme" value="${esc(
      F.name,
    )}"></section><section><h2>Sites <span class="muted" id="p-n"></span></h2>${
      S.length > 8
        ? `<div class="fnd">${ico("search")}<input class="in" type="search" id="p-find" placeholder="Find a site" aria-label="Find a site" value="${esc(find)}"></div>`
        : ""
    }<div class="pick" id="p-sites"></div></section><section>${swt("lock", "Ask for a password", F.lock, own() ? "" : "Only its maker or the owner of the sites can change this", !own())}${
      F.lock && own()
        ? `<input class="in" id="p-pass" autocomplete="new-password" spellcheck="false" maxlength="200" aria-label="Password" placeholder="${
            now && now.has_password ? "Leave empty to keep the old one" : "8 letters or more"
          }" value="${esc(F.password)}">`
        : ""
    }</section><section><h2>Show</h2>${swt("all", "Numbers and chart", true, "Always shown", true)}${cards
      .map((c) => swt(c.id, esc(c.label), o.show.includes(c.id), c.ready ? "" : "Shown on sites that have it"))
      .join("")}</section><section><h2>Your client can</h2>${swt("dates", "Change the dates", !o.fixed)}${swt(
      "notes",
      "See your notes",
      o.notes,
      "On the chart",
    )}</section>`;
    list();
    copy($("opt"));
    wire();
    look();
  }
  const list = () => {
    $("p-sites").innerHTML = rows();
    $("p-n").textContent = F.sites.length;
  };
  function wire() {
    if ($("p-one")) $("p-one").onchange = (e) => K.set({ p: e.target.value || "new" });
    $("p-name").oninput = (e) => {
      F.name = e.target.value;
      look();
      soon();
    };
    if ($("p-find"))
      $("p-find").oninput = (e) => {
        find = e.target.value.trim();
        list();
      };
    $("p-sites").onchange = (e) => {
      const d = e.target.value;
      F.sites = S.map((s) => s.domain).filter((x) => (x === d ? e.target.checked : F.sites.includes(x)));
      $("p-n").textContent = F.sites.length;
      look();
      soon();
    };
    if ($("p-pass"))
      $("p-pass").oninput = (e) => {
        F.password = e.target.value;
        look();
      };
    $("opt")
      .querySelectorAll("[data-k]")
      .forEach(
        (b) =>
          (b.onchange = () => {
            const k = b.dataset.k,
              o = F.options;
            if (k === "lock") {
              F.lock = b.checked;
              paint();
              if (F.lock) $("p-pass").focus();
              return;
            }
            if (k === "dates") o.fixed = !b.checked;
            else if (k === "notes") o.notes = b.checked;
            else o.show = cards.map((c) => c.id).filter((id) => (id === k ? b.checked : o.show.includes(id)));
            look();
            soon();
          }),
      );
    if ($("p-make"))
      $("p-make").onclick = () =>
        sure("New link", "The old address stops working.", "Create", async (_, d) => {
          const r = await send(`${now.id}/link/`, "POST", {});
          d.close();
          took(r);
          made = r.url;
          paint();
          scrollTo({ top: 0 });
        });
    if ($("p-off"))
      $("p-off").onclick = () =>
        sure(`Delete ${esc(now.name)}?`, "Its link stops working at once.", "Delete", async (_, d) => {
          await send(`${now.id}/`, "DELETE");
          d.close();
          P = P.filter((p) => p.id !== now.id);
          toast("Deleted");
          saved = mark();
          K.set({ p: null });
        });
  }
  function look() {
    const b = $("cta"),
      ok = now ? now.edit : mine;
    b.hidden = !ok;
    b.textContent = now ? "Save" : "Create portal";
    b.disabled = now ? !dirty() : !setup.ready;
  }
  const took = (r) => {
    now = r.portal;
    P = P.filter((p) => p.id !== now.id)
      .concat(now)
      .sort((a, b) => a.name.localeCompare(b.name));
    F = Object.assign({}, now, { lock: now.has_password, password: "" });
    saved = mark();
  };
  function choose() {
    const id = qs.get("p");
    now = id === "new" ? null : P.find((p) => String(p.id) === id) || P[0] || null;
    made = null;
    F = now ? Object.assign(JSON.parse(JSON.stringify(now)), { lock: now.has_password, password: "" }) : fresh();
    if (now) {
      const was = new URLSearchParams(now.params),
        ch = {};
      new Set([...K.state().keys(), ...was.keys()]).forEach((k) => (ch[k] = was.getAll(k)));
      Object.entries(ch).forEach(([k, v]) => {
        qs.delete(k);
        v.forEach((x) => qs.append(k, x));
      });
      K.address(`${location.pathname}?${qs}`);
    }
    saved = mark();
    paint();
    preview();
    bar().catch(bad);
  }
  $("cta").onclick = async () => {
    const b = want();
    if (!b.name) {
      $("p-name").focus();
      return toast("Type the name of your client", 1);
    }
    if (F.lock && !F.password && !(now && now.has_password)) {
      $("p-pass").focus();
      return toast("Type a password of 8 letters or more", 1);
    }
    if (own()) {
      if (F.password && F.lock) b.password = F.password;
      if (!F.lock) b.password = "";
    }
    $("cta").disabled = true;
    try {
      const r = now ? await send(`${now.id}/`, "PATCH", b) : await send("", "POST", b);
      took(r);
      if (r.url) {
        made = r.url;
        qs.set("p", now.id);
        K.address(`${location.pathname}?${qs}`);
        scrollTo({ top: 0 });
      } else toast("Saved. The address stays the same.");
      paint();
      K.note({ warnings: r.warnings });
    } catch (e) {
      bad(e);
      look();
    }
  };
  async function bar() {
    const me = ++run,
      m = await sapi("meta/");
    if (me === run) K.bar(m, { filters: false });
  }
  async function start() {
    let r;
    try {
      r = await send("", "GET");
    } catch (e) {
      $("opt").innerHTML = "<section></section>";
      K.failed($("opt").firstChild, e, () => location.reload());
      $("fr").innerHTML = "";
      return;
    }
    ({ portals: P, sites: S, sections: cards, setup, edit: mine } = r);
    choose();
    K.on((ch) => {
      if ("p" in ch) return choose();
      look();
      soon();
      return bar().catch(bad);
    });
  }
  addEventListener("beforeunload", (e) => F && now && dirty() && e.preventDefault());
  start();
})();
