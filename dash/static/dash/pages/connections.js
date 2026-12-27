(function () {
  const { $, all, api, boot, empty, esc, ico, kpis, mark, num, seg, toast } = K;
  const { bad, card, count, covers, date, fail, form, line, manage, sure, wait } = K.form;
  // on: true, or "w" for a problem
  const lb = (text, on) => `<span class="lb${on ? ` ${on === "w" ? on : "p"}` : ""}">${text}</span>`,
    told = (state, said, error) =>
      `<span class="s told">${state}${said ? `<span>${said}</span>` : ""}</span>${error ? `<span class="s">${esc(error)}</span>` : ""}`,
    asked = new URLSearchParams(location.search);
  let C,
    rows = [],
    admin = null,
    props = null,
    only = "all",
    find = asked.get("site") || "",
    shown = 50;

  const search = () => props || (props = api("account/properties/").then((r) => r.accounts));
  const names = () =>
    search().then(
      (list) => new Map(list.flatMap((a) => a.analytics.map((p) => [p.id, p.name]))),
      () => new Map(),
    );
  const connect = (id) => (location.href = C.connect_google_url + (id ? `?account=${id}` : ""));
  const bingIn = () => (location.href = C.connect_bing_url);
  const keep = boot.messages.filter((m) => m.keep).map((m) => m.text);
  if (keep.length) K.note({ notice: keep.join(" ") });

  async function load() {
    const [c, s, k] = await Promise.all([
      api("account/connections/"),
      api("account/site-connections/"),
      boot.admin ? api("account/google-key/") : null,
    ]);
    C = c;
    rows = s.sites;
    admin = k;
    paint();
  }
  const STATE = { connected: "Connected", ended: "Access ended", off: "Disconnected" };
  function account(g) {
    const oauth = g.kind === "oauth",
      shaky = g.state === "connected" && g.error,
      said = [
        g.sites.length ? count(g.sites.length, "site") : "No sites yet",
        g.last_ok ? `last checked ${date(g.last_ok)}` : "",
        g.state === "connected" && !g.analytics && C.asks_analytics ? "Analytics not allowed" : "",
      ].filter(Boolean);
    return line(
      `${mark("google")}Google`,
      `${esc(g.email)}${told(lb(shaky ? "Problem" : STATE[g.state], shaky || g.state === "ended" ? "w" : g.state === "connected"), said.join(", "), g.error)}`,
      `${
        g.state === "connected"
          ? `<button class="pill" type="button" data-add="${g.id}">${ico("plus")}Add sites</button>`
          : oauth
            ? `<button class="pill" type="button" data-again="${g.id}">Connect again</button>`
            : ""
      }${g.state === "off" && oauth ? "" : `<details data-g="${g.id}"></details>`}`,
    );
  }
  const over = (s) => s.account && !s.account.live;
  function paint() {
    const n = (f) => num(rows.filter(f).length),
      none = !C.google.length && !rows.length,
      b = C.bing,
      server = admin && (C.can_connect_google || admin.email),
      first = !C.google.length && !C.can_connect_google;
    $("kp").innerHTML = "";
    if (!none) kpis($("kp"), [
      ["Sites", num(rows.length)],
      ["Search Console", n((s) => s.google && !over(s))],
      ["Bing", n((s) => s.bing && !s.bing_ended)],
      ["Analytics", n((s) => s.has_analytics && !over(s))],
      ["Clarity", n((s) => s.clarity)],
    ]);
    $("cta").hidden = !C.can_connect_google;
    $("cta").onclick = () => connect();
    $("bd").innerHTML =
      (none && C.can_connect_google
        ? card(
            "",
            `<div class="cx0">${mark("google")}<h3>Connect Google to add your sites</h3><p>Rank by Data only reads Search Console${C.asks_analytics ? " and Analytics" : ""}. You pick which sites to add.</p><button class="go" type="button" id="c-g">Connect Google</button>${C.google_warns ? `<p>Google has not checked this app yet, so it may show a warning. To continue, press Advanced, then the link that starts with "Go to".</p>` : ""}</div>`,
          )
        : "") +
      card(
        "Accounts",
        `<div class="cells">${(C.google.map(account).join("") ||
          (C.can_connect_google
            ? ""
            : admin
              ? line(`${mark("google")}Google`, '<span class="muted">Upload the key file of your own Google bot</span>', `<button class="pill" type="button" id="a-key">${ico("key")}Upload key</button>`)
              : line(`${mark("google")}Google`, '<span class="muted">Connecting Google is not set up on this server.</span>'))) +
          line(
            `${mark("bing")}Bing`,
            b
              ? `${b.kind === "oauth" ? "Bing account" : "Key saved"}${told(
                  lb(!b.live ? "Access ended" : b.error ? "Problem" : "Connected", b.error || !b.live ? "w" : 1),
                  [b.sites.length ? count(b.sites.length, "site") : "No sites yet", b.last_ok ? `last checked ${date(b.last_ok)}` : ""].filter(Boolean).join(", "),
                  b.error,
                )}`
              : '<span class="muted">Queries and pages from Bing Webmaster Tools</span>',
            b
              ? `${b.live || !C.can_connect_bing ? "" : '<button class="pill" type="button" id="c-bo">Connect again</button>'}<details id="c-b"></details>`
              : C.can_connect_bing
                ? `<button class="pill" type="button" id="c-bo">${ico("plus")}Connect Bing</button><button class="lk" type="button" id="c-ba">Use an API key</button>`
                : `<button class="pill" type="button" id="c-ba">${ico("plus")}Add Bing key</button>`,
          )}</div>`,
      ) +
      (admin
        ? card(
            server ? "Google key on this server" : "Your Google bot",
            `<div class="cells">${(server ? line(
              `${mark("google")}In use`,
              admin.email ? `${esc(admin.email)}<span class="s">${count(admin.sites, "site")} read with it</span>` : '<span class="muted">No key on this server</span>',
              lb(admin.email ? "On" : "Off", !!admin.email),
            ) : "") +
              (first ? "" : line(`${ico("page")}Your own key file`, '<span class="muted">Reads the sites its address was given access to.</span>', `<button class="pill" type="button" id="a-key">${ico("key")}Upload key</button>`)) +
              line(`${ico("search")}New sites`, '<span class="muted">Adds every site your Google and Bing accounts can see.</span>', `<button class="pill" type="button" id="a-find"${C.google.some((g) => g.state === "connected") || b ? "" : " disabled"}>Find sites</button>`) +
              (server ? line(`${ico("users")}Move sites to you`, '<span class="muted">Sites read with this key switch to your own accounts.</span>', `<button class="pill" type="button" id="a-move"${C.google.some((g) => g.state === "connected") || b ? "" : " disabled"}>Use my access</button>`) : "")}</div>`,
          )
        : "") +
      (rows.length
        ? `<section class="card full" id="c-s"><div class="ch"><h3>Sites</h3><span class="sp"></span><div id="c-o" role="group" aria-label="Which sites"></div><div class="fbar"><input class="in" id="c-q" placeholder="Find a site" aria-label="Find a site" autocomplete="off" value="${esc(find)}"></div></div><div id="c-t"></div></section>`
        : "");
    if ($("c-g")) $("c-g").onclick = () => connect();
    if (none && C.can_connect_google) $("cta").hidden = true;
    const each = (sel, fn) => $("bd").querySelectorAll(sel).forEach(fn);
    each("[data-add]", (x) => (x.onclick = () => choose(+x.dataset.add)));
    each("[data-again]", (x) => (x.onclick = () => connect(x.dataset.again)));
    each("[data-g]", (el) => {
      const g = C.google.find((x) => x.id === +el.dataset.g);
      manage(
        el,
        g.email,
        (g.state === "connected" ? [["test", "Test"]] : []).concat(
          g.kind === "oauth" && g.state === "connected" ? [["again", "Connect again"]] : [],
          [["off", g.kind === "oauth" ? "Disconnect" : "Delete key"]],
        ),
        (k) =>
          k === "test"
            ? test("google", g.id)
            : k === "again"
              ? connect(g.id)
              : sure(
                  g.kind === "oauth" ? `Disconnect ${esc(g.email)}?` : "Delete this key?",
                  g.sites.length ? `${count(g.sites.length, "site")} will stop getting new numbers. What is stored stays.` : "",
                  g.kind === "oauth" ? "Disconnect" : "Delete",
                  (_, d) => cut("google", g.id, d),
                ),
      );
    });
    if ($("c-b"))
      manage(
        $("c-b"),
        "Bing",
        (b.live ? [["test", "Test"]] : []).concat(
          C.can_connect_bing && b.live ? [["in", b.kind === "oauth" ? "Connect again" : "Connect with Bing"]] : [],
          [
            ["key", b.kind === "oauth" ? "Use an API key" : "Replace Bing key"],
            ["off", b.kind === "oauth" ? "Disconnect" : "Remove"],
          ],
        ),
        (k) =>
          k === "test"
            ? test("bing", b.id)
            : k === "in"
              ? bingIn()
            : k === "key"
              ? bing()
              : sure(b.kind === "oauth" ? "Disconnect Bing?" : "Remove the Bing key?", b.sites.length ? `${count(b.sites.length, "site")} will stop getting Bing numbers. What is stored stays.` : "", b.kind === "oauth" ? "Disconnect" : "Remove", (_, d) => cut("bing", b.id, d)),
      );
    if ($("c-ba")) $("c-ba").onclick = bing;
    if ($("c-bo")) $("c-bo").onclick = bingIn;
    if (admin) ours();
    if (rows.length) {
      $("c-q").oninput = (e) => {
        find = e.target.value;
        shown = 50;
        table();
      };
      table();
    }
  }
  async function test(kind, id) {
    try {
      const r = await api(`account/connections/${kind}/${id}/`, { body: {} });
      toast(r.message, !r.works);
      load();
    } catch (e) {
      bad(e);
    }
  }
  async function cut(kind, id, d) {
    const account = kind === "bing" && C.bing.kind === "oauth";
    const r = await api(`account/connections/${kind}/${id}/`, { method: "DELETE" });
    d.close();
    props = null;
    await load();
    if (r.revoked === false) {
      $("wn").innerHTML =
        'Disconnected, and the access stored here is deleted. Google did not confirm it, so also remove Rank by Data on <a class="lk at0" href="https://myaccount.google.com/connections" target="_blank" rel="noopener">your Google account page</a>.';
      $("wn").hidden = false;
    } else toast(account ? "Disconnected. Also remove Rank by Data in your Bing account settings." : "Disconnected");
  }
  function bing() {
    form(
      C.bing && C.bing.kind === "key" ? "Replace Bing key" : C.can_connect_bing ? "Use an API key" : "Add Bing key",
      '<ol><li>Open <a class="lk at0" href="https://www.bing.com/webmasters" target="_blank" rel="noopener">Bing Webmaster Tools</a>.</li><li>Go to Settings, API access, then API key.</li><li>Copy the key and paste it here.</li></ol><label>Key<input class="in" type="password" name="key" autocomplete="off" spellcheck="false" required></label>',
      C.bing && C.bing.kind === "key" ? "Save" : "Add",
      async (f, d) => {
        const r = await api("account/connections/bing/", { body: { key: f.key.value } });
        await load();
        if (!r.works) throw new Error(r.message);
        d.close();
        const got = r.added.length + r.linked.length;
        toast(got ? `${count(got, "site")} connected to Bing` : r.message);
        $("wn").textContent = r.errors.join(" ");
        $("wn").hidden = !r.errors.length;
      },
    ).key.focus();
  }
  function ours() {
    const done = (r) => {
      const got = [
        r.created && r.created.length ? `${count(r.created.length, "site")} added` : "",
        r.linked && r.linked.length ? `${count(r.linked.length, "site")} updated` : "",
      ].filter(Boolean);
      toast(got.join(", ") || (r.errors && r.errors[0]) || "Nothing new", !got.length && r.errors && r.errors.length);
    };
    $("a-key").onclick = () => {
      const f = form(
        "Upload key",
        '<ol><li>In Google Cloud, make a service account and download its JSON key.</li><li>Give its email address access in Search Console and Analytics.</li><li>Upload the file here.</li></ol><label>Key file<input class="in" type="file" name="file" accept=".json,application/json" style="padding:4px 8px" required></label>',
        "Upload",
        async (g, d) => {
          const r = await api("account/google-key/", { body: { key: await g.file.files[0].text() } });
          props = null;
          await load();
          if (!r.works) throw new Error(r.message);
          d.close();
          toast(r.message);
        },
      );
      f.file.focus();
    };
    $("a-find").onclick = async (e) => {
      e.target.disabled = true;
      try {
        done(await api("account/find-sites/", { body: {} }));
        load();
      } catch (x) {
        bad(x);
        e.target.disabled = false;
      }
    };
    if ($("a-move")) $("a-move").onclick = () =>
      sure("Use your own access?", "Only sites your accounts can see will switch.", "Switch", async (_, d) => {
        const r = await api("account/use-my-access/", { body: {} });
        d.close();
        toast(r.attached.length ? `${count(r.attached.length, "site")} switched` : "Nothing to switch");
        load();
      });
  }

  // profiles have Search Console only
  const gap = (s) => over(s) || !s.google || (!K.isSocial(s.domain) && less(s)),
    less = (s) => !s.has_analytics || !s.bing || s.bing_ended || !s.clarity;
  function table() {
    const q = find.trim().toLowerCase(),
      hit = rows.filter((s) => (only === "all" || gap(s)) && (!q || s.domain.includes(q) || s.name.toLowerCase().includes(q))),
      part = hit.slice(0, shown),
      no = '<span class="lb">None</span>',
      ended = lb("Access ended", "w"),
      on = (m, text) => `<span class="src">${m}${text || '<span class="w0">Connected</span>'}</span>`,
      SC = mark("searchconsole"),
      GA = mark("ga4"),
      BING = mark("bing"),
      CLARITY = ico("clarity"),
      // phones: four marks in one cell
      all4 = (s) =>
        [
          ["Search Console", SC, s.google && !over(s)],
          ["Bing", BING, s.bing && !s.bing_ended],
          ["Analytics", GA, s.has_analytics && !over(s)],
          ["Clarity", CLARITY, s.clarity && !s.clarity.problem],
        ]
          .slice(0, K.isSocial(s.domain) ? 1 : 4)
          .map(([name, m, ok]) => `<span class="${ok ? "" : "no1"}">${m}<span class="sr">${name} ${ok ? "connected" : "missing"}</span></span>`)
          .join(""),
      many = C.google.length + (admin ? 1 : 0) > 1;
    seg(
      $("c-o"),
      [
        ["all", "All"],
        ["gap", "Something missing"],
      ],
      only,
      (k) => {
        only = k;
        shown = 50;
        table();
      },
    );
    $("c-t").innerHTML = part.length
      ? `<div class="tw"><table class="tb"><thead><tr><th>Site</th><th class="l"><span class="src hs">${SC}Search Console</span><span class="ph">Connected</span></th><th class="l hs"><span class="src">${BING}Bing</span></th><th class="l hs"><span class="src">${GA}Analytics</span></th><th class="l hs"><span class="src">${CLARITY}Clarity</span></th><th><span class="sr">Edit</span></th></tr></thead><tbody>${part
          .map(
            (s) =>
              `<tr><td><span class="nm0">${K.fav(s.domain)}<span class="t">${esc(K.nm(s.domain, s.name))}</span></span></td><td class="l"><span class="hs">${
                s.search
                  ? `<span data-tip="${esc(s.search.name)}, ${covers(s.search).toLowerCase()}${many && s.account ? `|${esc(s.account.email)}` : ""}">${over(s) ? ended : on(SC, `<span class="t">${covers(s.search)}</span>`)}</span>`
                  : s.google
                    ? on(SC)
                    : no
              }</span><span class="ph all4">${all4(s)}</span></td><td class="l hs">${K.isSocial(s.domain) ? "" : s.bing_ended ? ended : s.bing ? on(BING) : no}</td><td class="l hs">${
                K.isSocial(s.domain) ? "" : !s.has_analytics ? no : over(s) ? ended : on(GA, `<span class="t" data-ga="${esc(s.analytics)}">Connected</span>`)
              }</td><td class="l hs">${
                K.isSocial(s.domain) ? "" : s.clarity ? (s.clarity.problem ? lb("Problem", "w") : on(CLARITY)) : no
              }</td><td>${s.can_edit ? `<button class="pill" type="button" data-e="${esc(s.domain)}" aria-label="Edit ${esc(K.nm(s.domain, s.name))}">Edit</button>` : ""}</td></tr>`,
          )
          .join("")}</tbody></table></div><div class="cf">${num(part.length)} of ${count(hit.length, "site")}<span class="sp"></span>${
          hit.length > part.length ? '<button class="lk" type="button" id="c-m">Show more</button>' : ""
        }</div>`
      : empty(only === "gap" && !q ? "<b>Nothing is missing</b>" : "<b>No matches</b>Try another name.");
    if ($("c-m"))
      $("c-m").onclick = () => {
        shown += 100;
        table();
      };
    $("c-t")
      .querySelectorAll("[data-e]")
      .forEach((b) => (b.onclick = () => edit(rows.find((s) => s.domain === b.dataset.e))));
    // names come from Google, later
    names().then((m) =>
      document.querySelectorAll("[data-ga]").forEach((el) => {
        const name = m.get(el.dataset.ga);
        if (name) el.textContent = el.title = name;
      }),
    );
  }

  // nothing to pick for Bing
  const bingLine = (s) =>
    `<div><div class="muted" style="font-size:13px;margin-bottom:6px">Bing</div><div class="st1"><span>${
      s.bing ? "From your Bing account" : C.bing ? "Not in your Bing account" : "Add your Bing key under Accounts"
    }</span>${lb(s.bing_ended ? "Access ended" : s.bing ? "Connected" : "Not connected", s.bing_ended ? "w" : s.bing)}</div></div>`;
  async function edit(s) {
    const social = K.isSocial(s.domain);
    const f = form(
      esc(K.nm(s.domain, s.name)),
      `<div id="d-g">${K.skel(social ? 2 : 4)}</div><div class="two0"${social ? " hidden" : ""}><div class="muted" style="font-size:13px;margin-bottom:6px">Clarity</div>${
        s.clarity
          ? `<div class="st1"><span>Project ${esc(s.clarity.project)}</span>${lb(s.clarity.problem ? "Problem" : "Connected", s.clarity.problem ? "w" : 1)}<button class="lk at0" type="button" id="d-cx">Remove</button></div>`
          : '<details class="clr"><summary class="lk at0">Connect Clarity</summary><div class="form0" style="margin-top:10px"><ol><li>In Clarity, open this site, then Settings, Data export.</li><li>Make a token and paste it here with the project ID from the address bar.</li></ol><label>Project ID<input class="in" name="project" autocomplete="off" spellcheck="false" maxlength="40"></label><label>Token<input class="in" type="password" name="token" autocomplete="off" spellcheck="false"></label></div></details>'
      }</div>`,
      "Save",
      save,
      { wide: 1 },
    );
    let list = [],
      acc,
      ga = s.analytics,
      ready = false;
    const words = s.domain.split(".")[0].toLowerCase().replace(/[^a-z0-9]/g, ""),
      like = (p) => {
        const n = p.name.toLowerCase();
        return n.includes(s.domain) ? 2 : n.replace(/[^a-z0-9]/g, "").includes(words) ? 1 : 0;
      };
    if ($("d-cx"))
      $("d-cx").onclick = async () => {
        try {
          await K.api(`s/${s.domain}/clarity/connection/`, { method: "DELETE" });
          f.closest("dialog").close();
          toast("Clarity removed");
          load();
        } catch (e) {
          bad(e);
        }
      };
    // a new property replaces what is stored
    const lost = (search) =>
      [
        s.search && search && search !== s.search.id ? "Search Console" : "",
        s.analytics && ga !== s.analytics ? "Analytics" : "",
      ].filter(Boolean);
    let agreed = "";
    const b = f.querySelector(".end > :last-child");
    f.addEventListener("change", () => {
      agreed = "";
      b.textContent = "Save";
    });
    async function save(g, d) {
      const search = g.search ? g.search.value : "",
        moved = String(acc && acc.id) !== String(s.account ? s.account.id : ""),
        body = {},
        // Google down: keep what is stored
        lost0 = acc && acc.errors.length && !g.search.value;
      if (lost0 && moved) throw new Error("Google did not answer for this account. Try again in a minute.");
      if (ready && !lost0) {
        if (moved || search !== (s.search ? s.search.id : "")) body.search_console = search;
        if (moved || ga !== s.analytics) body.analytics_property = ga;
      }
      if (body.search_console === "") {
        if (s.search) throw new Error(`${acc.email} cannot read ${K.nm(s.domain, s.name)} in Search Console. Pick another account.`);
        delete body.search_console;
      }
      const gone = Object.keys(body).length ? lost(search) : [],
        key = JSON.stringify(body);
      if (gone.length && agreed !== key) {
        const more = body.search_console || ga;
        agreed = key;
        b.textContent = more ? "Delete and import" : "Delete";
        throw new Error(
          `The ${gone.join(" and ")} numbers stored for ${K.nm(s.domain, s.name)} will be deleted.${more ? " Then the new property is imported." : ""}`,
        );
      }
      let said = "Saved";
      if (Object.keys(body).length) {
        const r = await api(...(acc.id === "server" ? [`s/${s.domain}/our-key/`, { method: "PATCH", body }] : [`account/sites/${s.domain}/`, { method: "PATCH", body: { ...body, google_account: acc.id } }]));
        if (r.changed) said = "Saved. New numbers are coming in.";
      }
      if (g.token && (g.token.value.trim() || g.project.value.trim())) await api(`s/${s.domain}/clarity/connection/`, { body: { project_id: g.project.value.trim(), token: g.token.value.trim() } });
      d.close();
      toast(said);
      load();
    }
    const draw = () => {
      const mine = acc.search_console.filter((p) => p.domain === s.domain),
        now = s.search && String(acc.id) === String(s.account && s.account.id) ? s.search.id : "";
      $("d-g").innerHTML = `<div class="form0" style="gap:14px">${
        list.length > 1
          ? `<label>Google account<select class="in" name="account">${list.map((a) => `<option value="${a.id}" data-logo="google"${a === acc ? " selected" : ""}>${esc(a.email)}</option>`).join("")}</select></label>`
          : ""
      }<label>Search Console<select class="in" name="search">${mine.length ? "" : `<option value="">${acc.errors.length && s.search ? esc(s.search.name || K.nm(s.domain, s.name)) : acc.errors.length ? "Google did not answer" : "Not in this Google account"}</option>`}${mine
        .map((p) => `<option value="${esc(p.id)}" data-logo="searchconsole"${p.id === now ? " selected" : ""}>${esc(p.name)}, ${covers(p).toLowerCase()}</option>`)
        .join("")}</select></label>${social ? "" : bingLine(s)}<div${social ? " hidden" : ""}><label for="d-q">Analytics</label>${
        acc.analytics.length
          ? `<input class="in" id="d-q" placeholder="Find a property" autocomplete="off" style="margin:5px 0 8px"><div class="pk" id="d-a" style="max-height:208px"></div>`
          : `<div style="margin-top:4px" class="muted">${acc.errors.length ? "Google did not answer. Your Analytics choice stays as it is." : acc.analytics_allowed ? "No Analytics properties in this Google account" : !C.asks_analytics ? "Analytics is switched off on this server." : "This Google account did not allow Analytics. Connect it again and tick Analytics."}</div>`
      }</div>${acc.errors.length ? `<div class="muted">${acc.errors.map(esc).join("<br>")}</div>` : ""}</div>`;
      if (f.account) K.form.choose(f.account, "Google account");
      K.form.choose(f.search, "Search Console");
      if (f.account)
        f.account.onchange = () => {
          acc = list.find((a) => String(a.id) === f.account.value);
          ga = acc.analytics.some((p) => p.id === ga) ? ga : "";
          draw();
        };
      if ($("d-a")) {
        const fill = () => {
          const q = $("d-q").value.trim().toLowerCase(),
            // best names first
            hits = acc.analytics
              .filter((p) => !q || p.name.toLowerCase().includes(q))
              .sort((a, b) => (b.id === s.analytics) - (a.id === s.analytics) || like(b) - like(a));
          $("d-a").innerHTML =
            (q ? "" : `<label><input type="radio" name="ga" value=""${ga ? "" : " checked"}><span class="t">None</span></label>`) +
            (hits
              .slice(0, 60)
              .map((p) => `<label><input type="radio" name="ga" value="${esc(p.id)}"${p.id === ga ? " checked" : ""}><span class="t">${esc(p.name)}</span><span class="sp"></span><span class="muted t">${p.account && p.account !== p.name ? esc(p.account) : ""}</span></label>`)
              .join("") || '<div class="muted" style="padding:9px">No matches</div>');
          $("d-a").querySelectorAll("input").forEach((x) => (x.onchange = () => (ga = x.value)));
        };
        $("d-q").oninput = fill;
        $("d-q").onkeydown = (e) => e.key === "Enter" && e.preventDefault();
        fill();
      }
    };
    try {
      list = await search();
      if (!$("d-g") || !f.isConnected) return;
      acc = list.find((a) => s.account && String(a.id) === String(s.account.id)) || list.find((a) => a.search_console.some((p) => p.domain === s.domain)) || list[0];
      if (!acc) $("d-g").innerHTML = `<div class="muted">Connect Google first, then pick what this site reads.</div>${social ? "" : bingLine(s)}`;
      else {
        draw();
        ready = true;
      }
    } catch (e) {
      props = null;
      if ($("d-g")) $("d-g").innerHTML = `<div class="muted">${esc(e.message)}</div>${bingLine(s)}`;
    }
  }

  const WHY = { added: "Added", taken: "Added by someone else", removed: "In the trash" },
    MORE = { link: "Connect again", analytics: "Adds Analytics" };
  async function choose(id) {
    const g = C.google.find((x) => x.id === id);
    if (!g) return;
    const f = form(
        "Add sites",
        `<div class="muted">From ${esc(g.email)}</div><div id="s-l">${K.skel(5)}</div>`,
        "Add sites",
        async (_, d) => {
          const team = $("s-t") && +$("s-t").value,
            r = await api(`account/connections/google/${id}/sites/`, { body: { sites: [...on], ...(team ? { team } : {}) } });
          d.close();
          const got = r.added.length + r.linked.length + r.analytics.length;
          toast(got ? `${count(got, "site")} added. The numbers are coming in.` : "Nothing was added", !got);
          props = null;
          load();
        },
        { wide: 1 },
      ),
      b = f.querySelector(".end > :last-child"),
      on = new Set();
    b.disabled = true;
    let r;
    try {
      r = await api(`account/connections/google/${id}/sites/`);
    } catch (e) {
      if ($("s-l")) $("s-l").innerHTML = `<div class="muted">${esc(e.message)}</div>`;
      return;
    }
    if (!$("s-l")) return;
    const open = r.sites.filter((s) => s.pickable);
    if (!r.sites.length) {
      $("s-l").innerHTML = empty(r.errors.length ? esc(r.errors[0]) : "<b>No sites here</b>This Google account has no sites in Search Console.");
      return;
    }
    $("s-l").innerHTML = `${
      r.teams.length ? `<label>Who are these sites for<select class="in" id="s-t"><option value="">Just me</option>${r.teams.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select></label>` : ""
    }<div class="fbar" style="margin-bottom:9px"><input class="in" id="s-q" placeholder="Find a site" aria-label="Find a site" autocomplete="off"><span class="sp"></span>${
      open.length > 1 ? '<button class="lk" type="button" id="s-a"></button>' : ""
    }</div><div class="pk" id="s-r"></div>`;
    const say = () => {
      b.textContent = on.size ? `Add ${count(on.size, "site")}` : "Add sites";
      b.disabled = !on.size;
      if ($("s-a")) $("s-a").textContent = on.size === open.length ? "Clear" : `Select all ${num(open.length)}`;
    };
    const fill = () => {
      const q = $("s-q").value.trim().toLowerCase(),
        hit = r.sites
          .filter((s) => (s.name || s.domain).toLowerCase().includes(q))
          .sort((x, y) => !!x.platform - !!y.platform || y.pickable - x.pickable),
        first = hit.find((s) => s.platform);
      $("s-r").innerHTML =
        hit
          .map(
            (s) =>
              `${s === first ? '<div class="muted sg0">Social profiles</div>' : ""}<label${s.pickable ? "" : ' class="no"'}><input type="checkbox" value="${esc(s.domain)}"${on.has(s.domain) || s.state === "added" ? " checked" : ""}${s.pickable ? "" : " disabled"}>${s.platform ? K.plat(s.platform) : ""}<span class="t">${esc(K.nm(s.domain, s.name))}</span><span class="sp"></span><span class="muted">${WHY[s.state] || MORE[s.state] || (s.analytics ? "With Analytics" : "")}</span></label>`,
          )
          .join("") || '<div class="muted" style="padding:9px">No matches</div>';
      $("s-r")
        .querySelectorAll("input")
        .forEach(
          (x) =>
            (x.onchange = () => {
              x.checked ? on.add(x.value) : on.delete(x.value);
              say();
            }),
        );
    };
    $("s-q").oninput = () => {
      fill();
      say();
    };
    $("s-q").onkeydown = (e) => e.key === "Enter" && e.preventDefault();
    if ($("s-a"))
      $("s-a").onclick = () => {
        const every = on.size === open.length;
        on.clear();
        if (!every) open.forEach((s) => on.add(s.domain));
        fill();
        say();
      };
    fill();
    say();
  }

  const start = () => {
    wait(7);
    load().then(() => {
      const pick = +asked.get("choose"),
        one = rows.find((s) => s.domain === asked.get("site"));
      // only the first time
      asked.delete("choose");
      K.address(location.pathname + (asked.toString() ? `?${asked}` : ""));
      if (pick) choose(pick);
      else if (one && one.can_edit) edit(one);
    }, (e) => fail(e, start));
  };
  start();
})();
