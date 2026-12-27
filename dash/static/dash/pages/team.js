(function () {
  const { $, api, all, esc, empty, fav, ico, kpis, num, qs, seg, set, table, toast } = K;
  const { bad, card, count, date, fail, form, line, manage, sure, wait } = K.form;
  const SPLIT = 12;
  let D = null,
    T = null,
    find = "";
  const lb = (text, on) => `<span class="lb${on ? " p" : ""}">${text}</span>`,
    role = (id) => (D.roles.find((r) => r.id === id) || {}).label || id,
    teams = () => [D.mine, ...D.joined.filter((j) => j.can_manage)],
    show = (d) => ((D = d), draw());

  const sitesOf = (p) =>
    p.all_sites
      ? "All sites"
      : p.sites.length + p.hidden_sites === 1 && p.sites.length
        ? esc(p.sites[0])
        : `<span data-tip="${esc(p.sites.slice(0, SPLIT).join(", ") + (p.sites.length > SPLIT ? " and more" : ""))}">${count(p.sites.length + p.hidden_sites, "site")}</span>`;

  // shared by invite and change
  function access(p) {
    const some = !p || !p.all_sites;
    return `<label>Role</label><div class="pt" id="t-r">${D.roles
      .map(
        (r) =>
          `<label><input type="radio" name="role" value="${r.id}"${(p ? p.role : "member") === r.id ? " checked" : ""}><span>${esc(r.label)}<span class="s">${esc(r.can)}</span></span></label>`,
      )
      .join("")}</div><label>Sites</label><div class="pt">${
      T.whole
        ? `<label><input type="radio" name="every" value="1"${some ? "" : " checked"}><span>All sites<span class="s">Sites added later too</span></span></label>`
        : ""
    }<label><input type="radio" name="every" value="0"${some ? " checked" : ""}><span>Only the sites you pick</span></label></div><div id="t-s"${some ? "" : " hidden"}><div class="fbar" style="margin-bottom:9px"><input class="in" id="t-q" placeholder="Find a site" aria-label="Find a site" autocomplete="off"><span class="sp"></span><span class="muted" id="t-n"></span></div><div class="pk" id="t-l"></div></div>`;
  }
  function wire(f, p) {
    const on = new Set(p ? p.sites : T.sites.length === 1 ? T.sites : []);
    const fill = () => {
      const q = $("t-q").value.trim().toLowerCase();
      $("t-l").innerHTML =
        T.sites
          .filter((s) => s.includes(q))
          .map(
            (s) =>
              `<label><input type="checkbox" value="${esc(s)}"${on.has(s) ? " checked" : ""}>${fav(s)}<span class="t">${esc(s)}</span></label>`,
          )
          .join("") || `<div class="muted" style="padding:9px">${T.sites.length ? "No matches" : "Add a site first"}</div>`;
      $("t-l")
        .querySelectorAll("input")
        .forEach((x) => (x.onchange = () => (x.checked ? on.add(x.value) : on.delete(x.value), say())));
    };
    const say = () => ($("t-n").textContent = on.size ? `${num(on.size)} picked` : "");
    f.querySelectorAll("[name=every]").forEach((x) => (x.onchange = () => ($("t-s").hidden = f.every.value === "1")));
    $("t-q").oninput = fill;
    $("t-q").onkeydown = (e) => e.key === "Enter" && e.preventDefault();
    fill();
    say();
    return () =>
      f.every.value === "1" ? { role: f.role.value, all_sites: true } : { role: f.role.value, all_sites: false, sites: [...on] };
  }

  function invite() {
    const f = form(
      T.mine ? "Invite someone" : `Invite someone to ${esc(T.label)}`,
      `<label>Email<input class="in" type="email" name="email" autocomplete="off" required placeholder="name@example.com"></label>${access()}`,
      "Send invite",
      async (_, d) => {
        const r = await api("team/invites/", { body: { email: f.email.value, ...(T.id ? { team: T.id } : {}), ...read() } });
        d.close();
        show(r);
        toast(`Invite sent to ${r.sent}`);
      },
      { wide: 1 },
    );
    const read = wire(f);
    f.email.focus();
  }
  function change(p) {
    const f = form(
      `Change ${esc(p.email)}`,
      access(p),
      "Save",
      async (_, d) => {
        const r = await api(`team/people/${p.id}/`, { method: "PATCH", body: read() });
        d.close();
        show(r);
        toast("Saved");
      },
      { wide: 1 },
    );
    const read = wire(f, p);
  }
  const act = (title, text, yes, path, o, done) =>
    sure(title, text, yes, async (_, d) => {
      const r = await api(path, o);
      d.close();
      show(r);
      toast(done);
    });

  const HEAD = [["Person"], ["Role", "l"], ["Sites", "l hs"], ["Joined", "hs"], ['<span class="sr">Actions</span>', "ac1"]];
  const who = (text, more) => `<div class="st0">${ico("users")}<span class="t">${esc(text)}</span>${more || ""}</div>`;
  function people() {
    const q = find.trim().toLowerCase(),
      rows = T.people.filter((p) => p.email.toLowerCase().includes(q)),
      owner = [who(T.owner, T.mine ? lb("You") : ""), "Owner", "All sites", "", ""];
    $("t-p").innerHTML = `<div class="tw open">${table(HEAD, [
      ...(q ? [] : [owner]),
      ...rows.map((p) => [
        who(p.email, p.you ? lb("You") : ""),
        role(p.role),
        sitesOf(p),
        date(p.joined),
        p.can_change && !p.you ? `<details data-p="${p.id}"></details>` : "",
      ]),
    ])}</div>${rows.length || !q ? "" : empty("<b>No matches</b>Try another email.")}${
      T.people.length
        ? ""
        : '<div class="cf"><span class="muted">Nobody else is here yet. Invite the people you work with.</span></div>'
    }`;
    $("t-p")
      .querySelectorAll("[data-p]")
      .forEach((el) => {
        const p = T.people.find((x) => x.id === +el.dataset.p);
        manage(el, p.email, [["edit", "Change role and sites"], null, ["out", "Remove"]], (k) =>
          k === "edit"
            ? change(p)
            : act(
                `Remove ${esc(p.email)}?`,
                `They cannot open ${T.mine ? "your" : "these"} sites from now on. Their keys, share links and alert emails for these sites stop, and their open tasks are nobody's.`,
                "Remove",
                `team/people/${p.id}/`,
                { method: "DELETE" },
                "Removed",
              ),
        );
      });
  }
  function invites() {
    return T.invites.length
      ? card(
          "Invites waiting",
          `<div class="tw open">${table(
            [["Email"], ["Role", "l"], ["Sites", "l hs"], ["Link", "l hs"], ['<span class="sr">Actions</span>', "ac1"]],
            T.invites.map((p) => [
              who(p.email),
              role(p.role),
              sitesOf(p),
              !p.sent ? lb("Not sent") : p.live ? `Works until ${date(p.expires)}` : lb("Expired"),
              p.can_change ? `<details data-inv="${p.id}"></details>` : "",
            ]),
          )}</div>`,
        )
      : "";
  }
  const CAN = [
    ["See every page and download the numbers", 4],
    ["Get their own alert emails", 4],
    ["Add notes, topics, sections, keywords and tasks", 3],
    ["Change brand words, competitors, sitemaps and share links", 2],
    ["Add their own sites to the team", 2],
    ["Invite people, change roles, remove people", 1],
  ];
  const yes = `<span class="ok0">${ico("check")}<span class="sr">Yes</span></span>`,
    no = '<span class="muted">-<span class="sr">No</span></span>';
  const roles = () =>
    card(
      "What each role can do",
      `<div class="tw">${table(
        [["Action", "wr0"], ...D.roles.map((r) => [esc(r.label), "c0"])],
        CAN.map(([text, n]) => [text, ...D.roles.map((_, i) => (i < n ? yes : no))]),
      )}</div><div class="cf"><span class="muted">Only the owner can open the Google, Bing and Clarity connections, and remove a site.</span></div>`,
    );
  function joined() {
    if (!D.joined.length) return "";
    return card(
      "Teams you are in",
      D.joined
        .map((j) =>
          line(
            `${ico("users")}<span class="t">${esc(j.label)}</span>`,
            `${role(j.role)}<span class="s">${j.all_sites ? `All sites, ${count(j.my_sites.length, "site")} now` : j.my_sites.length ? esc(j.my_sites.slice(0, 4).join(", ")) + (j.my_sites.length > 4 ? ` and ${j.my_sites.length - 4} more` : "") : "No sites yet"}${j.label === j.owner ? "" : `, owned by ${esc(j.owner)}`}</span>`,
            `${j.can_add ? `<button class="pill" type="button" data-give="${j.id}">${ico("plus")}Add your site</button>` : ""}<button class="pill" type="button" data-out="${j.place}">Leave</button>`,
          ),
        )
        .join(""),
    );
  }
  function given() {
    if (!T.added_sites.length) return "";
    return card(
      "Sites added by the team",
      T.added_sites
        .map((s) =>
          line(
            `${fav(s.site)}<span class="t">${esc(s.site)}</span>`,
            `<span class="muted">Connected by ${esc(s.by)}</span>`,
            T.mine ? `<button class="pill" type="button" data-take="${esc(s.site)}">Take out</button>` : "",
          ),
        )
        .join(""),
    );
  }
  function give(id) {
    const j = D.joined.find((x) => x.id === id),
      own = D.own_sites;
    const f = form(
      `Add your site to ${esc(j.label)}`,
      own.length
        ? `<div class="muted">People in the team who see all sites can open it. It comes back to you when you leave.</div><div class="pk">${own
            .map(
              (s) =>
                `<label${s.team ? ' class="no"' : ""}><input type="radio" name="site" value="${esc(s.domain)}"${s.team ? " disabled" : ""}>${fav(s.domain)}<span class="t">${esc(K.nm(s.domain))}</span><span class="sp"></span><span class="muted">${s.team === id ? "In this team" : s.team ? "In another team" : ""}</span></label>`,
            )
            .join("")}</div>`
        : '<div class="muted">Connect the Google account that can see your site, then pick this team in the list.</div>',
      own.length ? "Add" : "Connect Google",
      async (_, d) => {
        if (!own.length) return void (location.href = all("account/connections/"));
        if (!f.site || !f.site.value) throw new Error("Pick a site first.");
        const r = await api(`team/sites/${f.site.value}/`, { method: "PUT", body: { team: id } });
        d.close();
        show(r);
        toast("Site added");
      },
      { wide: 1 },
    );
  }

  function draw() {
    const list = teams();
    T = list.find((t) => String(t.id) === qs.get("team")) || list[0];
    $("wn").innerHTML = D.email_on ? "" : "Emails are off for now, so invites cannot be sent.";
    $("wn").hidden = D.email_on;
    $("cta").disabled = !D.email_on;
    $("cta").onclick = invite;
    kpis($("kp"), [
      ["People", num(T.people.length + 1)],
      ["Invites waiting", num(T.invites.length)],
      ["Sites", num(T.sites.length)],
      ["Teams you are in", num(D.joined.length)],
    ]);
    $("bd").innerHTML =
      (list.length > 1 ? `<div class="full" id="t-w" role="group" aria-label="Which team"></div>` : "") +
      card(
        "People",
        '<div id="t-p"></div>',
        T.people.length > 8
          ? `<span class="sp"></span><div class="fbar"><input class="in" id="t-f" placeholder="Find a person" aria-label="Find a person" autocomplete="off" value="${esc(find)}"></div>`
          : "",
      ) +
      invites() +
      given() +
      joined() +
      roles() +
      (T.mine
        ? card(
            "Team name",
            line(
              "Name",
              `<input class="in" id="t-nm" maxlength="60" aria-label="Team name" placeholder="${esc(T.owner)}" value="${esc(T.name)}">`,
              '<button class="pill" type="button" id="t-sv">Save</button>',
            ),
          )
        : "");
    people();
    const each = (sel, fn) => $("bd").querySelectorAll(sel).forEach((x) => (x.onclick = () => fn(x)));
    if ($("t-w"))
      seg($("t-w"), list.map((t) => [t.id, t.mine ? "Your team" : esc(t.label)]), T.id, (k) => {
        find = "";
        set({ team: k === "null" ? null : k });
        draw();
      });
    if ($("t-f")) $("t-f").oninput = (e) => ((find = e.target.value), people());
    $("bd")
      .querySelectorAll("[data-inv]")
      .forEach((el) => {
        const p = T.invites.find((x) => x.id === +el.dataset.inv);
        manage(el, p.email, [["again", "Send again"], null, ["out", "Cancel invite"]], async (k) => {
          if (k === "out")
            return act(`Cancel the invite to ${esc(p.email)}?`, "The link in the email stops working.", "Cancel invite", `team/invites/${p.id}/`, { method: "DELETE" }, "Invite cancelled");
          try {
            const r = await api(`team/invites/${p.id}/`, { method: "POST" });
            show(r);
            toast(`Invite sent to ${r.sent}`);
          } catch (e) {
            bad(e);
          }
        });
      });
    each("[data-give]", (x) => give(+x.dataset.give));
    each("[data-out]", (x) => {
      const j = D.joined.find((t) => t.place === +x.dataset.out);
      act(
        `Leave ${esc(j.label)}?`,
        "You cannot open their sites after this. Sites you added go back to you.",
        "Leave",
        `team/people/${j.place}/`,
        { method: "DELETE" },
        `You left ${j.label}`,
      );
    });
    each("[data-take]", (x) =>
      act(
        `Take ${esc(x.dataset.take)} out?`,
        "It goes back to the person who connected it. The rest of the team cannot open it.",
        "Take out",
        `team/sites/${x.dataset.take}/`,
        { method: "DELETE" },
        "Site taken out",
      ),
    );
    if ($("t-sv"))
      $("t-sv").onclick = async (e) => {
        e.target.disabled = true;
        try {
          show(await api("team/", { method: "PATCH", body: { name: $("t-nm").value } }));
          toast("Saved");
        } catch (x) {
          bad(x);
          e.target.disabled = false;
        }
      };
  }
  const start = () => {
    wait(6);
    api("team/").then(show, (e) => fail(e, start));
  };
  start();
})();
