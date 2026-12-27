(function () {
  const { $, all, api, boot, empty, esc, ico, kpis, mark, num, seg, toast } = K;
  const { bad, card, choose, code, copy, count, date, fail, form, line, link, manage, sure, track, wait, when } = K.form;
  const S = {};
  // on: true, or "w" for a problem
  const lb = (text, on) => `<span class="lb${on ? ` ${on === "w" ? on : "p"}` : ""}">${text}</span>`,
    warn = (html) => {
      $("wn").innerHTML = html;
      $("wn").hidden = !html;
    },
    again = () => open().catch((e) => fail(e, again));

  S.profile = async () => {
    wait(6);
    const [a, c, x] = await Promise.all([
        api("account/"),
        api("account/connections/").catch(() => null),
        api("account/export/").catch(() => null),
      ]),
      who = a.email || a.confirm_text;
    $("p-who").textContent = who;
    kpis($("kp"), [
      ["Sites", num(a.counts.sites)],
      ["Google accounts", c ? num(c.google.filter((g) => g.state !== "off").length) : "-"],
      ["Keys for AI apps", num(a.counts.keys)],
      ["Joined", date(a.joined)],
    ]);
    $("bd").innerHTML =
      card(
        "Login",
        line(
          `${ico("tag")}Username`,
          esc(who),
          "",
        ) +
          line(
            `${ico("key")}Password`,
            '<span class="muted">You choose a new one here.</span>',
            `<button class="pill" type="button" id="p-pw">Change</button>`,
          ) +
          line(`${ico("desktop")}This browser`, '<span class="muted">You are logged in.</span>', `<button class="pill" type="button" id="p-out">Log out</button>`),
        "",
        "half",
      ) +
      `<div class="half col0">${card(`${ico("table")}Your data`, '<div id="p-x"></div>')}${a.can_delete
        ? card(
            "",
            line(
              `${ico("trash")}Delete account`,
              '<span class="muted">Your sites, their numbers and your keys are deleted, and the access to your Google account ends.</span>',
              `<button class="pill" type="button" id="p-del">Delete</button>`,
            ),
          )
        : ""}</div>`;
    $("p-out").onclick = () => $("lo").submit();
    $("p-pw").onclick = ownPassword;
    if ($("p-del")) $("p-del").onclick = () => leave(a);
    exported(x && x.export);
  };
  function ownPassword() {
    form(
      "Change your password",
      '<label>Password now<input class="in" type="password" name="current" autocomplete="current-password" required></label><label>New password<input class="in" type="password" name="password" autocomplete="new-password" minlength="8" required></label>',
      "Change password",
      async (f, d) => {
        await api("account/password/", { body: { current: f.current.value, password: f.password.value } });
        d.close();
        toast("Password changed");
      },
    ).current.focus();
  }
  function leave(a) {
    form(
      "Delete your account",
      `<div class="muted">This cannot be undone.</div><label>Type ${esc(a.confirm_text)}<input class="in" name="confirm" autocomplete="off" spellcheck="false" required></label><label>Your password<input class="in" type="password" name="password" autocomplete="current-password" required></label>`,
      "Delete account",
      async (f) => {
        const r = await api("account/delete/", { body: { confirm: f.confirm.value, password: f.password.value } });
        location.href = r.next;
      },
      { dark: 1 },
    ).confirm.focus();
  }
  let looking;
  function exported(x) {
    if (!$("p-x")) return;
    const working = x && x.state === "working",
      ready = x && x.state === "ready";
    $("p-x").innerHTML = line(
      `${ico("download")}Download`,
      `<span class="muted">${
        working
          ? "Getting your file ready. You can leave this page."
          : ready
            ? `Made ${date(x.asked)}, kept until ${date(x.expires)}`
            : x && x.state === "failed"
              ? "The last file could not be made. Try again."
              : "Everything stored about you and your sites, in one file."
      }</span>`,
      working
        ? `<span class="wait">${ico("refresh")}Working</span>`
        : `${ready ? `<a class="pill" href="${esc(x.url)}">Download</a>` : ""}<button class="pill" type="button" id="p-make">${ready ? "Make a new one" : "Make the file"}</button>`,
    );
    if ($("p-make"))
      $("p-make").onclick = async (e) => {
        e.target.disabled = true;
        try {
          exported((await api("account/export/", { body: {} })).export);
        } catch (z) {
          bad(z);
          e.target.disabled = false;
        }
      };
    clearTimeout(looking);
    if (working) looking = setTimeout(() => api("account/export/").then((r) => exported(r.export), () => exported(x)), 4000);
  }

  // maker comes before the slash
  const MAKERS = {
    anthropic: ["claude", "Anthropic"],
    deepseek: ["deepseek", "DeepSeek"],
    google: ["gemini", "Google"],
    minimax: ["minimax", "MiniMax"],
    mistralai: ["mistral", "Mistral AI"],
    moonshotai: ["kimi", "Moonshot AI"],
    openai: ["openai", "OpenAI"],
    qwen: ["qwen", "Qwen"],
    "x-ai": ["grok", "xAI"],
    "z-ai": ["zai", "Z.ai"],
  };
  const maker = (p, model) => {
    const by = model.includes("/") && model.split("/")[0];
    return by ? MAKERS[by] || ["", by] : [p.id, ""];
  };
  S.ai = async () => {
    wait(5);
    paintAi(await api("ai-key/"));
  };
  function paintAi(r) {
    const { key, providers, free } = r,
      name = (id) => (providers.find((p) => p.id === id) || {}).label || id,
      own = key && providers.find((p) => p.id === key.provider),
      used = free && free.left === 0,
      ask = free && !free.agreed && !key && !used;
    const them = free && (name(free.provider) || "the AI company"),
      host = free && providers.find((p) => p.label === free.provider),
      saved = own && own.models.find((m) => m.id === key.model);
    const first = free
      ? card(
          free.limit == null ? "Ask AI" : `${ico("chat")}Free questions`,
          `<div class="box">${
            free.limit == null
              ? `<p>Ask AI is on for you, with ${esc(them)}.</p>`
              : `<div class="big0"><strong>${num(free.left)}</strong><span class="muted">of ${count(free.limit, "question")} left</span></div><span class="pb"><i style="width:${free.limit ? (100 * free.left) / free.limit : 0}%"></i></span>`
          }${used && !key ? `<p>You have used your free questions. Add your own key to ask more.</p>` : ""}${
            free.limit == null
              ? ""
              : `<p>Your questions and your sites' data are sent to ${esc(them)} to write the answers.${K.policy("lk at0")}</p>${
                  free.agreed
                    ? `<div class="ac">${lb(typeof free.agreed === "string" ? `You agreed on ${date(free.agreed)}` : "You agreed", 1)}<button class="pill" type="button" id="i-no">Stop sending data</button></div>`
                    : used
                      ? ""
                      : `<div class="ac"><button class="${ask ? "go" : "pill"}" type="button" id="i-yes">Agree</button></div>`
                }`
          }</div>`,
          `<span class="sp"></span>${host ? mark(host.id) : ico("chat")}`,
        )
      : key
        ? ""
        : card(`${ico("chat")}Ask AI`, `<div class="box"><p>Add your own key to use Ask AI.</p></div>`, `<span class="sp"></span>${lb("Off")}`);
    const inUse = key
      ? card(
          `${ico("check")}In use`,
          `<div class="box"><div class="use">${mark(key.provider)}<div><b>${esc(name(key.provider))}</b>, key ${esc(key.hint)}<span class="s">${esc(saved ? saved.label : key.model)}</span><span class="s">Added ${date(key.added)}</span></div></div>${
            key.last_error ? `<p class="prob"><b>Last problem</b>${esc(key.last_error)}</p>` : ""
          }<div class="ac"><button class="pill" type="button" id="i-del">Remove</button></div></div>`,
          `<span class="sp"></span>${lb(key.last_error ? "Problem" : "On", key.last_error ? "w" : 1)}`,
        )
      : "";
    let to = own ? own.id : providers.length ? providers[0].id : "";
    $("bd").innerHTML = `<div class="full duo"><div class="col0">${inUse}${first}</div><form class="card" id="i-f" autocomplete="off"><div class="ch"><h3>${ico("key")}Your own key</h3><span class="sp"></span>${
      key ? lb("Key saved", 1) : lb("No key yet")
    }</div><div class="fds"><div class="fd"><span class="fl0">Company</span><div class="co" id="i-p" role="group" aria-label="Company"></div></div><div class="pair"><div class="fd"><label class="fl0" for="i-m">Model</label><select class="in" id="i-m" name="model"></select><input class="in" id="i-o" name="other" aria-label="Model name" autocomplete="off" spellcheck="false" maxlength="100" hidden></div><div class="fd"><div class="fl0"><label for="i-k">${
      key ? "New key" : "Key"
    }</label><span class="sp"></span><span id="i-g"></span></div><input class="in" id="i-k" name="key" type="password" autocomplete="off" spellcheck="false"></div></div><p class="s" id="i-h"></p><div class="act"><button class="${ask ? "pill" : "go"}" id="i-s">${key ? "Save" : "Add key"}</button><span id="i-e" role="alert"></span></div></div></form></div>`;
    const f = $("i-f"),
      say = (text, wrong) => {
        $("i-e").textContent = text;
        $("i-e").className = wrong ? "wrong" : "";
      };
    let face;
    const pick = () => {
      const p = providers.find((x) => x.id === to);
      $("i-p").innerHTML = providers
        .map(
          (x) =>
            `<button type="button" data-v="${esc(x.id)}" aria-pressed="${x.id === to}">${mark(x.id)}<span class="t">${esc(x.label)}<small>${
              key && key.provider === x.id ? "In use" : count(x.models.length, "model")
            }</small></span></button>`,
        )
        .join("");
      if (!p) return;
      const same = key && key.provider === to,
        own = same && !p.models.some((m) => m.id === key.model);
      f.model.innerHTML =
        p.models
          .map((m) => {
            const [logo, by] = maker(p, m.id);
            return `<option value="${esc(m.id)}" data-logo="${esc(logo)}"${by ? ` data-note="${esc(by)}"` : ""}${same && key.model === m.id ? " selected" : ""}>${esc(m.label)}</option>`;
          })
          .join("") + (p.any_model ? `<option value="" data-last="1" data-icon="edit"${own ? " selected" : ""}>Another model</option>` : "");
      f.other.value = own ? key.model : "";
      f.other.placeholder = p.models.length ? `Model name, like ${p.models[0].id}` : "Model name";
      f.model.onchange = (e) => {
        f.other.hidden = !!f.model.value;
        f.other.required = !f.model.value;
        if (e && !f.model.value) f.other.focus();
      };
      f.model.onchange();
      face ? face() : (face = choose(f.model, "Model"));
      f.key.required = !same;
      f.key.placeholder = same ? "Leave empty to keep the key you have" : "Paste your key";
      $("i-g").innerHTML = p.help_url ? `<a class="lk at0" href="${esc(p.help_url)}" target="_blank" rel="noopener">Where to get a key</a>` : "";
      $("i-h").textContent = `Your questions and site data then go to ${p.label}, on your account there.${p.note ? ` ${p.note}` : ""}`;
    };
    $("i-p").onclick = (e) => {
      const b = e.target.closest("[data-v]");
      if (!b || b.dataset.v === to) return;
      to = b.dataset.v;
      f.key.value = "";
      say("");
      pick();
      $("i-p").querySelector(`[data-v="${to}"]`).focus();
    };
    pick();
    f.onsubmit = async (e) => {
      e.preventDefault();
      $("i-s").disabled = true;
      say("Checking the key");
      try {
        paintAi(await full("PUT", { provider: to, key: f.key.value.trim(), model: f.model.value || f.other.value.trim() || undefined }));
        toast("Saved");
      } catch (x) {
        say(x.message, 1);
        $("i-s").disabled = false;
      }
    };
    const full = async (method, body, p) => {
      await api(p || "ai-key/", { method, body });
      return api("ai-key/");
    };
    const on = (id, fn) => $(id) && ($(id).onclick = fn);
    on("i-yes", async (e) => {
      e.target.disabled = true;
      try {
        paintAi(await full("POST", { provider: free.provider }, "ai-key/agree/"));
        toast("Ask AI is on");
      } catch (x) {
        bad(x);
        // the company changed meanwhile
        if (x.code === "ai_consent_needed" || x.code === "no_ai_key") again();
        else e.target.disabled = false;
      }
    });
    on("i-no", () =>
      sure("Stop sending data?", "Free questions stop until you agree again.", "Stop", async (_, d) => {
        const z = await full("DELETE", undefined, "ai-key/agree/");
        d.close();
        paintAi(z);
      }),
    );
    on("i-del", () =>
      sure("Remove your key?", "The key is deleted. Ask AI goes back to your free questions, if you have any left.", "Remove", async (_, d) => {
        const z = await full("DELETE");
        d.close();
        paintAi(z);
        toast("Removed");
      }),
    );
  }

  const LEVELS = {
    read: ["Read only", "Reports, settings and lists"],
    change: ["Read and change", "Also notes, topics, keywords and alerts"],
    full: ["Full admin", "Also users, connections, syncs and keys"],
  };
  let fresh = "",
    app = "claude",
    way = "key";
  S.keys = async () => {
    wait(6);
    const r = await api("api-keys/"),
      live = r.items.filter((k) => !k.revoked),
      ended = r.items.length - live.length,
      url = r.mcp_url,
      groups = url ? window.aiApps(url, fresh, r.sign_in === true) : [],
      choices = (list) => list.map((x) => `<option value="${x.id}"${x.id === app ? " selected" : ""}>${x.name}</option>`).join("");
    $("bd").innerHTML =
      (fresh
        ? card("Your new key", `<div class="box"><p>Copy it now. It is shown only once.</p>${code("k-new", fresh)}</div>`)
        : "") +
      card(
        "",
        live.length
          ? `<div class="tw open"><table class="tb"><thead><tr><th>Name</th><th class="l hs">Starts with</th><th class="l">Access</th><th class="l hs">Sites</th><th class="hs">Made</th><th class="hs">Last used</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${live
              .map(
                (k, i) =>
                  `<tr><td class="who"><span class="t" title="${esc(k.name)}">${esc(k.name)}</span>${k.via === "app" ? `<span class="s">Signed in, ${esc(k.app_host)}</span>` : ""}</td><td class="l hs muted">${k.via === "app" ? "" : esc(k.prefix)}</td><td class="l">${lb(LEVELS[k.level][0], k.level !== "read")}</td><td class="l hs"${
                    k.limited && k.sites.length > 1 ? ` data-tip="${esc(k.sites.map((d) => K.nm(d)).join("|"))}"` : ""
                  }>${k.limited ? (k.sites.length === 1 ? esc(K.nm(k.sites[0])) : count(k.sites.length, "site")) : "All sites"}</td><td class="hs">${date(k.created)}</td><td class="hs">${k.last_used ? date(k.last_used) : '<span class="muted">Never</span>'}</td><td><details data-i="${i}"></details></td></tr>`,
              )
              .join("")}</tbody></table></div><div class="cf">${count(live.length, "key")}${ended ? `, ${num(ended)} revoked` : ""}</div>`
          : empty("<b>No keys yet</b>Press New key to connect an AI app."),
      ) +
      card(
        "Connect an app",
        url
          ? line(
              "Your app",
              `<select class="in" id="k-app">${groups.map((g) => (g.title ? `<optgroup label="${g.title}">${choices(g.apps)}</optgroup>` : choices(g.apps))).join("")}</select>`,
              "",
              "k-app",
            ) + '<div class="box" id="k-how"></div>'
          : empty(esc(r.setup.body || r.setup.title)),
      ) +
      (r.log.length
        ? card(
            boot.admin ? "Admin calls" : "What your apps did",
            `<div class="tw"><table class="tb"><thead><tr><th>When</th><th class="l">Call</th><th class="l hs">Asked for</th><th>Result</th></tr></thead><tbody>${r.log
              .map((c) => {
                const said = Object.entries(c.args || {})
                  .map(([k, v]) => `${k.replace(/_/g, " ")}: ${typeof v === "object" ? JSON.stringify(v).replace(/[[\]{}"]/g, "") : v}`)
                  .join(", ");
                return `<tr><td>${when(c.created)}</td><td class="l">${esc(c.tool.replace(/_/g, " "))}</td><td class="l hs two muted">${esc(said)}${c.error ? `<span class="s">${esc(c.error)}</span>` : ""}</td><td>${lb({ done: "Done", preview: "Asked first", error: "Error" }[c.status] || esc(c.status), c.status === "error" ? "w" : c.status === "done")}</td></tr>`;
              })
              .join("")}</tbody></table></div><div class="cf">Limits: ${num(r.limits.minute)} calls a minute and ${num(r.limits.day)} a day, for all your keys together</div>`,
          )
        : "");
    copy($("bd"));
    const steps = () => {
      const x = groups.flatMap((g) => g.apps).find((g) => g.id === app),
        w = x.ways.find((v) => v.id === way) || x.ways[0],
        blank = w && /YOUR_KEY/.test(w.code + w.steps.join());
      $("k-how").innerHTML =
        x.notes.map((n) => `<p>${n}</p>`).join("") +
        (x.ways.length > 1 ? '<div><div id="k-way" role="group" aria-label="How to connect"></div></div>' : "") +
        (w ? `<ol class="stp" id="k-st">${w.steps.map((t) => `<li>${t}</li>`).join("")}</ol>${code("k-c", w.code)}` : "") +
        (blank ? '<p class="muted">Put your key where it says YOUR_KEY.</p>' : "");
      copy($("k-how"));
      if (x.ways.length > 1)
        seg(
          $("k-way"),
          x.ways.map((v) => [v.id, v.label]),
          w.id,
          (k) => {
            way = k;
            steps();
            $("k-way").querySelector(`[data-k="${k}"]`).focus();
          },
        );
    };
    if (url) {
      $("k-app").onchange = (e) => {
        app = e.target.value;
        steps();
      };
      choose($("k-app"), "Your app");
      steps();
    }
    const act = (k, body, d, said) =>
      api(`api-keys/${k.id}/`, { method: "PATCH", body }).then(() => {
        d.close();
        toast(said || "Saved");
        again();
      });
    const levels = (now, list = r.levels) =>
        `<div class="pt" role="radiogroup" aria-label="Access">${list
          .map((l) => `<label><input type="radio" name="level" value="${l}"${l === now ? " checked" : ""}><span>${LEVELS[l][0]}<span class="s">${LEVELS[l][1]}</span></span></label>`)
          .join("")}</div>`,
      sites = (some) =>
        `<div><label class="ck"><input type="checkbox" name="every"${some ? "" : " checked"}>All my sites, also ones I add later</label></div><div class="pk" id="k-s"${some ? "" : " hidden"}></div>`;
    const siteList = async (f, mine) => {
      f.every.onchange = () => ($("k-s").hidden = f.every.checked);
      const list = (await K.sites()) || [];
      if (!$("k-s")) return;
      $("k-s").innerHTML =
        list.map((s) => `<label><input type="checkbox" name="site" value="${esc(s.domain)}"${mine.includes(s.domain) ? " checked" : ""}>${K.fav(s.domain)}<span class="t">${esc(K.nm(s.domain))}</span></label>`).join("") ||
        '<div class="none muted" style="padding:9px">No sites yet</div>';
    };
    const picked = (f) => {
      if (f.every.checked) return [];
      const got = [...f.querySelectorAll('[name="site"]:checked')].map((x) => x.value);
      if (!got.length) throw new Error("Pick at least one site.");
      return got;
    };
    const make = () => {
      const f = form(
        "New key",
        `<label>Name<input class="in" name="name" maxlength="80" required placeholder="My laptop"></label>${levels("read")}${sites(false)}`,
        "Create",
        async (g, d) => {
          const z = await api("api-keys/", { body: { name: g.name.value.trim(), level: g.level.value, sites: picked(g) } });
          fresh = z.key;
          d.close();
          await S.keys();
          scrollTo({ top: 0 });
        },
      );
      siteList(f, []).catch(bad);
      f.name.focus();
    };
    $("cta").disabled = false;
    $("cta").onclick = make;
    $("bd")
      .querySelectorAll("details[data-i]")
      .forEach((el) => {
        const k = live[el.dataset.i];
        manage(
          el,
          k.name,
          [
            ["name", "Rename"],
            ["level", "Change access"],
            ["sites", "Choose sites"],
            ["revoke", k.via === "app" ? "Disconnect" : "Revoke"],
          ],
          (what) => {
            if (what === "name")
              form(k.via === "app" ? "Rename app" : "Rename key", `<label>Name<input class="in" name="name" maxlength="80" required value="${esc(k.name)}"></label>`, "Save", (f, d) => act(k, { name: f.name.value.trim() }, d)).name.select();
            if (what === "level") form("Change access", levels(k.level, k.via === "app" ? r.app_levels : r.levels), "Save", (f, d) => act(k, { level: f.level.value }, d));
            if (what === "sites") {
              const mine = k.limited ? k.sites : [],
                f = form(k.via === "app" ? "Sites this app can read" : "Sites this key can read", sites(k.limited), "Save", (g, d) => act(k, { sites: picked(g) }, d));
              siteList(f, mine).catch(bad);
            }
            if (what === "revoke")
              sure(...(k.via === "app" ? [`Disconnect ${esc(k.name)}?`, "It stops reading your data now. To use it again, sign in from the app.", "Disconnect"] : [`Revoke ${esc(k.name)}?`, "Apps using this key stop working now.", "Revoke"]), async (_, d) => {
                await api(`api-keys/${k.id}/`, { method: "DELETE" });
                d.close();
                fresh = "";
                toast(k.via === "app" ? "Disconnected" : "Revoked");
                again();
              });
          },
        );
      });
  };

  const MAILS = [
    ["weekly_indexing", "Weekly indexing report", "Every Monday: pages Google added or dropped", "indexing"],
    ["drop_alerts", "Drop alerts", "When clicks or positions drop on a site with alerts on", "trendDown"],
    ["page_changes", "Page changes", "When a page changes, breaks or is hidden from Google, on a site with page changes on", "edit"],
    ["site_checks", "Site checks", "When a site is down or back, or its certificate or domain runs out", "sites"],
    ["tasks", "New tasks", "When someone gives you a task", "check"],
  ];
  let person = "",
    self = 0;
  S.emails = async () => {
    wait(6);
    const q = person ? `?user=${person}` : "",
      p = await api(`email/prefs/${q}`),
      mine = !person;
    if (mine) self = p.user.id;
    $("bd").innerHTML = `<form class="full duo" id="e-f" autocomplete="off"><div class="col0">${card(
      `${ico("users")}Send to`,
      `${
        p.users && p.users.length > 1
          ? line(
              "Person",
              `<select class="in" id="e-u">${p.users.map((u) => `<option value="${u.id}"${u.id === p.user.id ? " selected" : ""}>${esc(u.username)}</option>`).join("")}</select>`,
              "",
              "e-u",
            )
          : ""
      }${line(
        "Email",
        `<input class="in" id="e-a" type="email" name="email" maxlength="254" value="${esc(p.user.email)}">${p.email_confirmed ? "" : '<span class="s">Not confirmed yet. Open the link that was sent to it.</span>'}`,
        "",
        "e-a",
      )}`,
      mine ? '<span class="sp"></span><button class="pill" type="button" id="e-t">Send a test</button>' : "",
    )}</div><div class="col0">${card(
      `${ico("alert")}Emails`,
      MAILS.map(([k, l, t, i]) => line(ico(i) + l, `<span class="muted">${t}</span>`, `<button class="pill" type="button" data-see="${k}">Preview</button><input type="checkbox" role="switch" class="swt" name="${k}" aria-label="${l}">`)).join(""),
      '<span class="sp"></span><div id="e-m" role="group" aria-label="Emails"></div>',
    )}${card(
      "",
      line(`${ico("settings")}Which drops count`, '<span class="muted">Each site has its own limits, on its Alerts page.</span>', `<a class="pill" href="${all("alerts/")}">Open Alerts</a>`),
    )}</div></form>`;
    if ($("e-u")) choose($("e-u"), "Person");
    const f = $("e-f");
    let mode = p.mode;
    const draw = () => {
      seg(
        $("e-m"),
        [
          ["all", "All"],
          ["custom", "Choose"],
          ["none", "None"],
        ],
        mode,
        (m) => {
          if (m === "custom" && mode !== "custom") MAILS.forEach(([k]) => (p[k] = mode === "all" ? true : p[k]));
          mode = m;
          draw();
          look();
        },
      );
      MAILS.forEach(([k]) => (f[k].checked = mode === "all" || (mode === "custom" && p[k])));
    };
    let look = () => {};
    MAILS.forEach(([k]) =>
      f[k].addEventListener("change", () => {
        MAILS.forEach(([j]) => (p[j] = f[j].checked));
        mode = MAILS.every(([j]) => p[j]) ? "all" : MAILS.some(([j]) => p[j]) ? "custom" : "none";
        draw();
      }),
    );
    draw();
    look = track(
      f,
      () => ({ mode, ...(mode === "custom" ? Object.fromEntries(MAILS.map(([k]) => [k, f[k].checked])) : {}), email: f.email.value.trim() }),
      async (body) => {
        await api(`email/prefs/${q}`, { method: "PUT", body });
        toast("Saved");
      },
    );
    if ($("e-u"))
      $("e-u").onchange = (e) => {
        e.stopPropagation();
        person = +e.target.value === self ? "" : e.target.value;
        again();
      };
    if ($("e-t"))
      $("e-t").onclick = async (e) => {
        e.target.disabled = true;
        try {
          toast(`Sent to ${(await api("email/test/", { body: {} })).to}`);
        } catch (x) {
          bad(x);
        }
        e.target.disabled = false;
      };
    f.querySelectorAll("[data-see]").forEach((b) => (b.onclick = () => see(b.dataset.see)));
  };
  async function see(kind) {
    const d = K.dialog(
      "mail",
      "sm w",
      `<div class="fm"><h3>${MAILS.find((m) => m[0] === kind)[1]}</h3><iframe class="mailv" title="Email preview" sandbox="allow-popups allow-popups-to-escape-sandbox"></iframe><div class="end"><button class="pill" type="button" data-close>Close</button></div></div>`,
    );
    try {
      const r = await fetch(`${boot.base}api/email/preview/${kind}/`);
      if (!r.ok) throw new Error("Could not load the preview");
      d.querySelector("iframe").srcdoc = (await r.text()).replace("</head>", '<base target="_blank"></head>');
    } catch (e) {
      d.close();
      bad(e);
    }
  }

  S.users = async () => {
    wait(5);
    paintUsers((await api("account/users/")).users);
  };
  function paintUsers(list) {
    const act = (u, action, more) => api(`account/users/${u.id}/`, { body: { action, ...more } }).then((r) => paintUsers(r.users));
    $("bd").innerHTML = card(
      "",
      `<div class="tw open"><table class="tb"><thead><tr><th>Name</th><th class="l">Role</th><th class="l hs">Sees</th><th class="hs">Joined</th><th class="hs">Last login</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${list
        .map(
          (u, i) =>
            `<tr${u.active ? "" : ' class="off"'}><td class="who"><span class="st0"><span class="t" title="${esc(u.name)}">${esc(u.name)}</span>${u.me ? '<span class="muted">you</span>' : ""}${u.active ? "" : lb("Off")}</span></td><td class="l"><span class="lb ${u.admin ? "p" : "me0"}">${u.admin ? "Admin" : "Member"}</span></td><td class="l hs muted">${
              u.admin ? "All sites" : u.shared.length ? esc(u.shared.map((d) => K.nm(d)).join(", ")) : "Nothing yet"
            }</td><td class="hs">${date(u.joined)}</td><td class="hs">${u.last_seen ? date(u.last_seen) : '<span class="muted">Never</span>'}</td><td>${u.can_reset || u.can_change ? `<details data-i="${i}"></details>` : ""}</td></tr>`,
        )
        .join("")}</tbody></table></div><div class="cf">${count(list.length, "user")}</div>`,
    );
    $("bd")
      .querySelectorAll("details[data-i]")
      .forEach((el) => {
        const u = list[el.dataset.i],
          items = (u.can_reset ? [["reset", "New password"]] : []).concat(
            u.can_change
              ? [
                  [u.admin ? "demote" : "promote", u.admin ? "Remove admin" : "Make admin"],
                  [u.active ? "deactivate" : "reactivate", u.active ? "Switch off" : "Switch on"],
                ]
              : [],
          );
        manage(el, u.name, items, (k) => {
          const go = async (_, d) => {
            await act(u, k);
            if (d) d.close();
            toast("Saved");
          };
          if (k === "reset")
            form(
              `New password for ${esc(u.name)}`,
              '<label>Password<input class="in" type="password" name="password" autocomplete="new-password" required></label>',
              "Set password",
              async (f, d) => {
                await act(u, "reset", { password: f.password.value });
                d.close();
                toast("Password changed");
              },
            ).password.focus();
          else if (k === "deactivate") sure(`Switch off ${esc(u.name)}?`, "They can no longer log in.", "Switch off", go);
          else if (k === "promote") sure(`Make ${esc(u.name)} an admin?`, "Admins see every site and all settings.", "Make admin", go);
          else go().catch(bad);
        });
      });
    $("cta").onclick = () =>
      form(
        "Add user",
        '<label>Username<input class="in" name="name" maxlength="150" autocomplete="off" required></label><label>Password<input class="in" type="password" name="password" autocomplete="new-password" required></label><label class="ck"><input type="checkbox" name="admin">Admin, sees every site</label>',
        "Add",
        async (f, d) => {
          const name = f.name.value.trim();
          const r = await api("account/users/", { body: { name, password: f.password.value, admin: f.admin.checked } });
          d.close();
          paintUsers(r.users);
          toast(`Added ${name}`);
        },
      ).name.focus();
  }

  S.trash = async () => {
    wait(4);
    paintTrash((await api("account/trash/")).sites);
  };
  function paintTrash(list) {
    $("bd").innerHTML = card(
      "",
      list.length
        ? `<div class="tw"><table class="tb"><thead><tr><th>Site</th><th class="hs">Removed</th><th class="l hs">By</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${list
            .map(
              (s) =>
                `<tr><td><span class="st0">${K.fav(s.domain)}<span class="t">${esc(K.nm(s.domain, s.name))}</span></span></td><td class="hs">${date(s.deleted)}</td><td class="l hs muted">${esc(s.by)}</td><td><span class="rt"><button class="pill" type="button" data-back="${s.id}">Put back</button><button class="pill" type="button" data-gone="${s.id}">Delete</button></span></td></tr>`,
            )
            .join("")}</tbody></table></div>`
        : `<div class="cx0">${ico("trash")}<h3>The trash is empty</h3><p>Sites you remove show up here. You can put them back.</p></div>`,
    );
    const at = (b, k) => list.find((s) => s.id === +b.dataset[k]);
    $("bd")
      .querySelectorAll("[data-back]")
      .forEach(
        (b) =>
          (b.onclick = async () => {
            b.disabled = true;
            try {
              const r = await api(`account/trash/${b.dataset.back}/`, { body: {} });
              toast(r.message);
              paintTrash(r.sites);
            } catch (e) {
              bad(e);
              b.disabled = false;
            }
          }),
      );
    $("bd")
      .querySelectorAll("[data-gone]")
      .forEach(
        (b) =>
          (b.onclick = () => {
            const s = at(b, "gone"),
              name = K.nm(s.domain, s.name);
            form(
              `Delete ${esc(name)} for good?`,
              `<div class="muted">All its stored data is deleted. This cannot be undone.</div><label>Type ${esc(name)}<input class="in" name="confirm" required spellcheck="false"></label>`,
              "Delete for good",
              async (f, d) => {
                if (f.confirm.value.trim().toLowerCase() !== name.toLowerCase()) throw new Error(`Type ${name} exactly.`);
                const r = await api(`account/trash/${s.id}/`, { method: "DELETE" });
                d.close();
                toast(r.message);
                paintTrash(r.sites);
              },
              { dark: 1 },
            ).confirm.focus();
          }),
      );
  }

  const open = S[K.section] || S.profile;
  again();
})();
