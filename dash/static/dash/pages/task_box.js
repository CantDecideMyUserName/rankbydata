(function () {
  const { $, esc, api, dialog, toast } = K;
  const at = (d, id) => `s/${encodeURIComponent(d)}/tasks/${id ? `${id}/` : ""}`,
    MAIL = { sent: "They get an email.", not_sent: "The email could not be sent.", off: "They have these emails turned off." },
    told = (r) => {
      const p = r.item.person;
      return p && !p.you && r.mail ? ` It went to ${p.name}. ${MAIL[r.mail]}` : "";
    },
    people = (d) => api(at(d));
  const who = (list, on) =>
    `<option value="">Nobody yet</option>${list.map((p) => `<option value="${p.id}"${on === p.id ? " selected" : ""}>${esc(p.name)}${p.you ? ", you" : ""}</option>`).join("")}`;
  const about = (t) => (t.page ? t.page.key : t.query || "");
  // a path or address, or a query
  const split = (text) => {
    const v = text.trim(),
      page = /^(\/|https?:\/\/)/i.test(v);
    return { page: page ? v : "", query: page ? "" : v };
  };
  function box(o) {
    const t = o.task || {},
      from = o.from,
      keep = from || t.source,
      sites = o.sites;
    let site = o.site || (sites && sites[0]);
    const d = dialog(
        "task",
        "sm",
        `<form class="fm" autocomplete="off"><h3>${t.id ? "Edit task" : "New task"}</h3>${
          sites
            ? `<label>Site<select class="in" name="site">${sites.map((s) => `<option${s === site ? " selected" : ""}>${esc(s)}</option>`).join("")}</select></label>`
            : ""
        }<label>What to do<input class="in" name="title" maxlength="200" required value="${esc(t.title || o.title || "")}" placeholder="Rewrite the title"></label>${
          keep
            ? o.about || about(t)
              ? `<div class="muted ab0">${esc(o.about || about(t))}</div>`
              : ""
            : `<label>Page or query<input class="in" name="about" maxlength="2000" value="${esc(about(t))}" placeholder="/pricing/ or a query"></label>`
        }<div class="tw0"><label>Who does it<select class="in" name="person"><option value="">Nobody yet</option></select></label><label>Due<input class="in" type="date" name="due" value="${esc(t.due || "")}"></label></div><label>Note<textarea class="in" name="note" rows="3" maxlength="2000">${esc(t.note || "")}</textarea></label><div class="er" role="alert"></div><div class="end"><button class="pill" type="button" data-close>Cancel</button><button class="go">${t.id ? "Save" : "Create"}</button></div></form>`,
      ),
      f = d.querySelector("form"),
      go = f.querySelector(".go");
    const load = async () => {
      try {
        const r = await people(site);
        if (!f.isConnected) return;
        f.person.innerHTML = who(r.people, t.person ? t.person.id : null);
      } catch (e) {
        toast(e.message, 1);
      }
    };
    load();
    if (sites)
      f.site.onchange = () => {
        site = f.site.value;
        load();
      };
    if (!t.title && !o.title) f.title.focus();
    f.oninput = () => (f.querySelector(".er").textContent = "");
    f.onsubmit = async (e) => {
      e.preventDefault();
      go.disabled = true;
      const body = {
        title: f.title.value,
        note: f.note.value,
        due: f.due.value || null,
        person: +f.person.value || null,
        ...(keep ? {} : split(f.about.value)),
        ...(from && !t.id ? from : {}),
      };
      try {
        const r = await api(at(site, t.id), { method: t.id ? "PATCH" : "POST", body });
        d.close();
        toast(`${t.id ? "Saved." : "Task created."}${told(r)}`);
        if (o.then) o.then(r.item);
      } catch (x) {
        go.disabled = false;
        if (f.isConnected) f.querySelector(".er").textContent = x.message;
      }
    };
    return d;
  }
  // short name of an opportunity
  const DO = { striking: "Answer more queries on", cannibal: "Make one page rank:", decay: "Update", ctr: "Rewrite the title of", lowvalue: "Improve or remove" },
    titleOf = (it) => `${it.new_page ? "Write a page for" : DO[it.kind]} ${K.taskName(it).replace(/^\/$/, "the home page")}`.slice(0, 200);
  K.task = { box, at, told, titleOf, href: (d, id) => `${K.boot.base}${d}/tasks/${id ? `?task=${id}` : ""}` };
})();
