(function () {
  const { $, all, api, esc, ico, kpis, num, toast } = K;
  const { bad, card, code, copy, count, date, fail, form, line, manage, sure, wait, when } = K.form;
  const DISCORD =
    "M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189Z";
  const svg = (box, body) => `<svg class="i" viewBox="0 0 ${box} ${box}" aria-hidden="true">${body}</svg>`;
  const LOGO = {
    slack: svg(
      122.8,
      '<path fill="#e01e5a" d="M25.8 77.6c0 7.1-5.8 12.9-12.9 12.9S0 84.7 0 77.6s5.8-12.9 12.9-12.9h12.9v12.9zm6.5 0c0-7.1 5.8-12.9 12.9-12.9s12.9 5.8 12.9 12.9v32.3c0 7.1-5.8 12.9-12.9 12.9s-12.9-5.8-12.9-12.9V77.6z"/><path fill="#36c5f0" d="M45.2 25.8c-7.1 0-12.9-5.8-12.9-12.9S38.1 0 45.2 0s12.9 5.8 12.9 12.9v12.9H45.2zm0 6.5c7.1 0 12.9 5.8 12.9 12.9s-5.8 12.9-12.9 12.9H12.9C5.8 58.1 0 52.3 0 45.2s5.8-12.9 12.9-12.9h32.3z"/><path fill="#2eb67d" d="M97 45.2c0-7.1 5.8-12.9 12.9-12.9s12.9 5.8 12.9 12.9-5.8 12.9-12.9 12.9H97V45.2zm-6.5 0c0 7.1-5.8 12.9-12.9 12.9s-12.9-5.8-12.9-12.9V12.9C64.7 5.8 70.5 0 77.6 0s12.9 5.8 12.9 12.9v32.3z"/><path fill="#ecb22e" d="M77.6 97c7.1 0 12.9 5.8 12.9 12.9s-5.8 12.9-12.9 12.9-12.9-5.8-12.9-12.9V97h12.9zm0-6.5c-7.1 0-12.9-5.8-12.9-12.9s5.8-12.9 12.9-12.9h32.3c7.1 0 12.9 5.8 12.9 12.9s-5.8 12.9-12.9 12.9H77.6z"/>',
    ),
    teams: svg(
      24,
      '<circle cx="20" cy="7.2" r="2.3" fill="#5059c9"/><path fill="#5059c9" d="M16.6 10.4h6c.8 0 1.4.6 1.4 1.4v4.6a3.6 3.6 0 01-5 3.3z"/><circle cx="13.4" cy="5" r="3.2" fill="#7b83eb"/><path fill="#7b83eb" d="M8 9.6h9.6c.8 0 1.4.6 1.4 1.4v6.2a5.7 5.7 0 01-11 2z"/><rect y="6.6" width="12.6" height="12.6" rx="1.4" fill="#4b53bc"/><path fill="#fff" d="M9.6 9.6v1.5H7.1v6H5.5v-6H3V9.6z"/>',
    ),
    discord: svg(24, `<path fill="#5865f2" d="${DISCORD}"/>`),
    telegram: svg(
      24,
      '<circle cx="12" cy="12" r="12" fill="#26a5e4"/><path fill="#fff" d="M5.43 11.87c3.5-1.52 5.83-2.53 7-3.01 3.33-1.39 4.03-1.63 4.48-1.64.1 0 .32.02.47.14.12.1.15.23.17.33.02.1.04.31.02.47-.18 1.9-.96 6.5-1.36 8.63-.17.9-.5 1.2-.82 1.23-.7.07-1.23-.46-1.9-.9-1.06-.69-1.65-1.12-2.68-1.8-1.19-.78-.42-1.21.26-1.91.18-.18 3.25-2.98 3.31-3.23.01-.03.01-.15-.06-.21s-.17-.04-.25-.02c-.11.02-1.79 1.14-5.06 3.34-.48.33-.91.49-1.3.48-.43-.01-1.25-.24-1.87-.44-.75-.24-1.35-.37-1.3-.79.03-.22.33-.44.89-.67z"/>',
    ),
    webhook: ico("plug"),
  };
  const ext = (text, href) => `<a class="lk at0" href="${href}" target="_blank" rel="noopener">${text}</a>`;
  const KIND = {
    slack: {
      name: "Slack",
      about: "A message in a Slack channel",
      eg: "https://hooks.slack.com/services/...",
      call: "SEO alerts in Slack",
      how: [
        `Open ${ext("your Slack apps", "https://api.slack.com/apps")} and make a new app for your workspace.`,
        "Turn on Incoming Webhooks and press Add New Webhook.",
        "Pick the channel, allow it, then copy the webhook address.",
      ],
    },
    teams: {
      name: "Microsoft Teams",
      about: "A card in a Teams channel",
      eg: "https://....environment.api.powerplatform.com/...",
      call: "SEO alerts in Teams",
      how: [
        "In Teams, open the menu next to the channel name and choose Workflows.",
        "Pick Send webhook alerts to a channel. Leave it open to anyone, not only your organisation.",
        "Save it and copy the address it gives you.",
      ],
    },
    discord: {
      name: "Discord",
      about: "A message in a Discord channel",
      eg: "https://discord.com/api/webhooks/...",
      call: "SEO alerts in Discord",
      how: ["Open the channel settings in Discord, then Integrations.", "Press Webhooks, then New Webhook.", "Press Copy Webhook URL."],
    },
    telegram: {
      name: "Telegram",
      about: "A message in a Telegram chat, group or channel",
      call: "SEO alerts in Telegram",
      how: [
        `In Telegram, open ${ext("@BotFather", "https://t.me/BotFather")}, send /newbot and copy the token it gives you.`,
        "For yourself, open your new bot and press Start. For a group, add the bot and send /start@ with the bot's name. For a channel, add the bot as an admin and post something.",
        "Paste the token, press Find chats and pick the chat.",
      ],
    },
    webhook: {
      name: "Webhook",
      about: "Signed data to your own address",
      eg: "https://example.com/alerts",
      call: "My server",
      how: ["Paste a public https address that accepts a POST request.", "A signing secret is shown once. Use it to check that a message is from Rank by Data."],
    },
  };
  const ALERT = {
    drops: ["Drop alerts", "Clicks or positions dropped"],
    pages: ["Page changes", "Your page changed, broke or is hidden from Google"],
    competitors: ["Competitor changes", "A competitor changed a page"],
    indexing: ["Weekly indexing report", "Pages Google added or dropped, every Monday"],
    uptime: ["Site checks", "Your site is down or back, or its certificate or domain runs out"],
  };
  const STATE = { sent: "Sent", failed: "Failed", waiting: "Waiting", unsure: "Not sure", skipped: "Not sent" };
  let D,
    told = [],
    only = "",
    asked = 0;

  document.querySelector(".askb").insertAdjacentHTML("beforebegin", `<button class="go" id="cta" type="button" disabled>${ico("plus")}Add place</button>`);
  $("cta").onclick = () => add("slack");

  const lb = (text, on) => `<span class="lb${on ? " p" : ""}">${text}</span>`;
  const gets = (c) => (c.alerts.length === Object.keys(ALERT).length ? "Every alert" : c.alerts.map((a) => ALERT[a][0]).join(", "));
  const where = (c) => (!c.limited ? "All sites" : c.sites.length === 1 ? esc(K.nm(c.sites[0])) : c.sites.length ? count(c.sites.length, "site") : "No sites left");
  const state = (c) => (c.off ? lb("Switched off") : c.paused ? lb("Paused") : lb("On", 1));
  const reload = () => load().catch((e) => fail(e, reload));

  async function load() {
    const mine = ++asked;
    const [d, l] = await Promise.all([api("channels/"), api(`channels/deliveries/${only ? `?channel=${only}` : ""}`)]);
    if (mine !== asked) return;
    D = d;
    told = l.items;
    paint();
  }

  function paint() {
    const list = D.items,
      off = list.filter((c) => c.off);
    $("cta").disabled = false;
    $("cta").hidden = !list.length;
    $("wn").hidden = !off.length;
    $("wn").textContent = off.map((c) => `Alerts to ${c.name} are switched off: ${c.off_note.replace(/\.$/, "")}.`).join(" ");
    $("kp").innerHTML = "";
    if (list.length) {
      const last = list.map((c) => c.last_ok).filter(Boolean).sort().pop();
      kpis($("kp"), [
        ["Places", num(list.length)],
        ["Sent, 30 days", num(D.stats.sent)],
        ["Failed, 30 days", num(D.stats.failed)],
        ["Last sent", last ? date(last) : "Never"],
      ]);
    }
    $("bd").innerHTML = (list.length ? places(list) + history(list) : start()) + fires();
    $("bd")
      .querySelectorAll("[data-kind]")
      .forEach((b) => (b.onclick = () => add(b.dataset.kind)));
    $("bd")
      .querySelectorAll("details[data-c]")
      .forEach((el) => tools(el, list.find((c) => c.id === +el.dataset.c)));
    if ($("h-c"))
      $("h-c").onchange = (e) => {
        only = e.target.value;
        reload();
      };
  }

  const start = () =>
    card(
      "Send alerts to",
      Object.entries(KIND)
        .map(([k, v]) => line(`${LOGO[k]}${v.name}`, `<span class="muted">${v.about}</span>`, `<button class="pill" type="button" data-kind="${k}">${ico("plus")}Add</button>`))
        .join(""),
    );

  const places = (list) =>
    card(
      "",
      `<div class="tw open"><table class="tb"><thead><tr><th>Name</th><th class="l hs">Alerts</th><th class="l hs">Sites</th><th class="hs">Last sent</th><th class="l">State</th><th><span class="sr">Actions</span></th></tr></thead><tbody>${list
        .map(
          (c) =>
            `<tr><td class="who" style="width:44%"><span class="nm0">${LOGO[c.kind]}<span style="min-width:0"><span class="t" style="display:block" title="${esc(c.name)}">${esc(c.name)}</span><span class="s hs" style="font-weight:400">${esc(c.hint)}</span></span></span></td><td class="l hs two" style="min-width:110px">${gets(c)}</td><td class="l hs"${
              c.sites.length > 1 ? ` data-tip="${esc(c.sites.slice(0, 20).join("|"))}"` : ""
            }>${where(c)}</td><td class="hs">${c.last_ok ? date(c.last_ok) : '<span class="muted">Never</span>'}</td><td class="l">${state(c)}</td><td><details data-c="${c.id}"></details></td></tr>`,
        )
        .join("")}</tbody></table></div>`,
    );

  const history = (list) =>
    card(
      "Last deliveries",
      told.length
        ? `<div class="tw"><table class="tb logs"><thead><tr><th class="l">Alert</th><th class="l hs">To</th><th class="l hs">When</th><th>Result</th></tr></thead><tbody>${told
            .map((d) => {
              const c = list.find((x) => x.id === d.channel);
              const why = d.why ? `<span class="s">${esc(d.why)}${d.next ? `. Next try ${when(d.next)}` : ""}</span>` : "";
              const phone = `<span class="ph"><span class="s">${c ? `${esc(c.name)}, ` : ""}${when(d.created)}</span></span>`;
              return `<tr><td class="l two">${esc(d.title)}${phone}${why}</td><td class="l hs">${c ? esc(c.name) : ""}</td><td class="l hs">${when(d.created)}</td><td>${
                d.state === "unsure" ? `<span data-tip="It may have arrived. It is not sent twice.">${lb(STATE.unsure)}</span>` : lb(STATE[d.state], d.state === "sent")
              }</td></tr>`;
            })
            .join("")}</tbody></table></div>`
        : K.empty("<b>Nothing sent yet</b>", "<span>Send a test from Manage.</span>"),
      list.length > 1
        ? `<span class="sp"></span><select class="in" id="h-c" aria-label="Which place" style="width:auto"><option value="">All places</option>${list
            .map((c) => `<option value="${c.id}"${String(c.id) === only ? " selected" : ""}>${esc(c.name)}</option>`)
            .join("")}</select>`
        : "",
    );

  const fires = () => {
    const n = D.sites.length;
    return card(
      "Which alerts are on",
      n
        ? Object.entries(ALERT)
            .map(([k, [name, about]]) => line(name, `<span class="muted">${about}</span>`, D.watched[k] ? lb(D.watched[k] === n && n > 1 ? "All sites" : `On for ${count(D.watched[k], "site")}`, 1) : lb("Off")))
            .join("") + `<div class="cf"><span>Alerts are switched on for each site.</span><a class="lk" href="${all("alerts/")}">Open Alerts</a></div>`
        : K.empty("<b>No sites yet</b>", `<span>Add a site first, then switch its alerts on.</span><a class="pill" href="${all("account/connections/")}">Connections</a>`),
    );
  };

  const kinds = (now) =>
    `<div class="pt" role="radiogroup" aria-label="Where to send" style="grid-template-columns:repeat(auto-fit,minmax(200px,1fr))">${Object.entries(KIND)
      .map(([k, v]) => `<label><input type="radio" name="kind" value="${k}"${k === now ? " checked" : ""}>${LOGO[k]}<span>${v.name}</span></label>`)
      .join("")}</div>`;
  const picks = (on) =>
    `<div><div class="muted" style="font-size:13px;margin-bottom:5px">Alerts</div><div class="pk" role="group" aria-label="Alerts">${Object.entries(ALERT)
      .map(([k, [name, about]]) => `<label><input type="checkbox" name="alert" value="${k}"${on.includes(k) ? " checked" : ""}><span class="t">${name}</span><span class="muted hs">${about}</span></label>`)
      .join("")}</div></div>`;
  const sites = (c) =>
    `<div><label class="ck"><input type="checkbox" name="every"${c && c.limited ? "" : " checked"}>All sites, also ones added later</label></div><div class="pk" id="c-s"${c && c.limited ? "" : " hidden"}>${
      [...D.sites]
        .sort((a, b) => (c ? c.sites.includes(b.domain) - c.sites.includes(a.domain) : 0))
        .map((s) => `<label><input type="checkbox" name="site" value="${esc(s.domain)}"${c && c.sites.includes(s.domain) ? " checked" : ""}>${K.fav(s.domain)}<span class="t">${esc(K.nm(s.domain))}</span></label>`)
        .join("") || '<div class="none muted" style="padding:9px">No sites yet</div>'
    }</div>`;
  const read = (f) => {
    const on = (n) => [...f.querySelectorAll(`[name="${n}"]:checked`)].map((x) => x.value),
      alerts = on("alert"),
      some = f.every.checked ? [] : on("site");
    if (!alerts.length) throw new Error("Pick at least one kind of alert.");
    if (!f.every.checked && !some.length) throw new Error("Pick at least one site.");
    return { name: f.name.value.trim(), alerts, sites: some };
  };
  const listen = (f) => (f.every.onchange = () => ($("c-s").hidden = f.every.checked));
  const nameIn = (value, hint) => `<label>Name<input class="in" name="name" maxlength="80" required value="${esc(value)}" placeholder="${esc(hint)}"></label>`;
  const addressIn = (k) => `<label>Address<input class="in" name="address" maxlength="2000" required spellcheck="false" autocomplete="off" placeholder="${esc(KIND[k].eg)}"></label>`;
  const botIn = (saved) =>
    `<label>Bot token${saved ? " (empty keeps the one you have)" : ""}<input class="in" name="token" maxlength="80"${saved ? "" : " required"} spellcheck="false" autocomplete="off" placeholder="123456:ABC-DEF1234ghIkl"></label><div><button class="pill" type="button" id="c-find">${ico("search")}Find chats</button><div id="c-chats" aria-live="polite"></div></div>`;
  const place = (f) => {
    if (!f.elements.token) return { address: f.elements.address.value.trim() };
    const chat = f.querySelector("[name=chat]:checked");
    if (!chat) throw new Error("Press Find chats and pick one.");
    return { token: f.elements.token.value.trim(), chat: chat.value };
  };
  // a token can be saved already
  const finds = (f, saved) => {
    const b = $("c-find"),
      box = $("c-chats"),
      er = f.querySelector(".er");
    const find = async () => {
      const token = f.elements.token.value.trim();
      er.textContent = box.innerHTML = "";
      b.disabled = true;
      try {
        const r = await api("channels/telegram/", { body: token || !saved ? { token } : { channel: saved.id } });
        if (!box.isConnected) return;
        box.innerHTML = r.chats.length
          ? `<div class="pk" role="radiogroup" aria-label="Chat" style="margin-top:10px">${r.chats
              .map((c, i) => `<label><input type="radio" name="chat" value="${esc(c.id)}"${i ? "" : " checked"}><span class="t">${esc(c.title)}</span><span class="muted">${esc(c.type)}</span></label>`)
              .join("")}</div>`
          : `<div class="muted" style="margin-top:10px">No chats yet. Send /start to @${esc(r.bot)}, or /start@${esc(r.bot)} in a group, then press Find chats again.</div>`;
      } catch (e) {
        if (box.isConnected) er.textContent = e.message;
      }
      b.disabled = false;
    };
    b.onclick = find;
    f.elements.token.oninput = () => (box.innerHTML = "");
    f.elements.token.onkeydown = (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      if (!b.disabled) find();
    };
  };

  function add(kind) {
    const f = form(
      "Add place",
      `${kinds(kind)}<ol class="stp" id="c-how"></ol><div id="c-at" style="display:grid;grid-template-columns:minmax(0,1fr);gap:14px"></div>${nameIn("", KIND[kind].call)}${picks(Object.keys(ALERT))}${sites()}`,
      "Add",
      async (g, d) => {
        const r = await api("channels/", { body: { kind: g.kind.value, ...place(g), ...read(g) } });
        d.close();
        reload();
        added(r);
      },
      { wide: 1 },
    );
    const paintHow = () => {
      const k = KIND[f.kind.value];
      $("c-how").innerHTML = k.how.map((x) => `<li>${x}</li>`).join("");
      f.elements.name.placeholder = k.call;
      if (f.kind.value === "telegram") {
        $("c-at").innerHTML = botIn();
        finds(f);
      } else {
        const had = f.elements.address ? f.elements.address.value : "";
        $("c-at").innerHTML = addressIn(f.kind.value);
        f.elements.address.value = had;
      }
    };
    f.querySelectorAll("[name=kind]").forEach((x) => (x.onchange = paintHow));
    paintHow();
    listen(f);
    (f.elements.token || f.elements.address).focus();
  }

  const secret = (text) => `<div class="muted">Your signing secret. Copy it now, it is shown once.</div>${code("c-key", text)}`;
  function added(r) {
    const c = r.item,
      d = form(`${esc(c.name)} is added`, `${r.signing ? secret(r.signing) : ""}<div class="muted">Send a test to see that it arrives.</div>`, "Send a test", async (_, box) => {
        await test(c);
        box.close();
      });
    d.querySelector("[data-close]").textContent = "Close";
    copy(d);
  }

  async function test(c) {
    const { delivery } = await api(`channels/${c.id}/test/`, { body: {} });
    reload();
    if (delivery.state !== "sent") throw new Error(`${delivery.why || "The test did not arrive"}.`.replace(/\.\.$/, "."));
    toast(`Test sent to ${c.name}`);
  }

  function tools(el, c) {
    const save = (body, said) =>
      api(`channels/${c.id}/`, { method: "PATCH", body }).then(() => {
        toast(said || "Saved");
        reload();
      });
    manage(
      el,
      c.name,
      [["test", "Send a test"], c.off ? ["on", "Switch on again"] : c.paused ? ["on", "Resume"] : ["pause", "Pause"], ["edit", "Edit place"], ["address", c.kind === "telegram" ? "Change chat" : "Change address"]].concat(
        c.kind === "webhook" ? [["key", "New signing secret"]] : [],
        [["off", "Remove"]],
      ),
      (k) => {
        if (k === "test") test(c).catch(bad);
        if (k === "pause") save({ paused: true }, "Paused").catch(bad);
        if (k === "on") save({ paused: false }, "Switched on").catch(bad);
        if (k === "edit")
          listen(
            form("Edit place", `${nameIn(c.name, "")}${picks(c.alerts)}${sites(c)}`, "Save", async (f, d) => {
              await save(read(f));
              d.close();
            }, { wide: 1 }),
          );
        if (k === "address") {
          const bot = c.kind === "telegram";
          const f = form(
            bot ? "Change chat" : "Change address",
            `<div class="muted">Now: ${esc(c.hint)}</div><ol class="stp">${KIND[c.kind].how.slice(0, c.kind === "webhook" ? 1 : 3).map((x) => `<li>${x}</li>`).join("")}</ol>${bot ? botIn(c) : addressIn(c.kind)}`,
            "Save",
            async (g, d) => {
              await save(place(g));
              d.close();
            },
            { wide: 1 },
          );
          if (bot) finds(f, c);
          (f.elements.token || f.elements.address).focus();
        }
        if (k === "key")
          sure("New signing secret?", "The old one stops working now.", "Create", async (_, d) => {
            const r = await api(`channels/${c.id}/signing/`, { body: {} });
            d.close();
            const f = form("New signing secret", secret(r.signing), "Done", async (_x, box) => box.close());
            f.querySelector("[data-close]").hidden = true;
            copy(f);
          });
        if (k === "off")
          sure(`Remove ${esc(c.name)}?`, "Alerts stop going there. Its delivery list goes too.", "Remove", async (_, d) => {
            await api(`channels/${c.id}/`, { method: "DELETE" });
            if (only === String(c.id)) only = "";
            d.close();
            toast("Removed");
            reload();
          });
      },
    );
  }

  wait(4);
  reload();
})();
