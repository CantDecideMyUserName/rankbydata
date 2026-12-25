(() => {
  "use strict";
  const { $, day, empty, esc, go, ico, num, sapi, toast } = K,
    el = $("upt"),
    bd = el.querySelector(".bd"),
    ch = el.querySelector(".ch"),
    small = "short" in el.dataset,
    HEAD = `<h3>${ico("sites")}Site checks</h3>`,
    call = (o) => sapi("uptime/", {}, { state: false, ...o });
  let U,
    timer,
    polls = 0;
  const local = (s) => {
      const d = new Date(s);
      return `${day(d.toLocaleDateString("sv-SE"), d.getFullYear() !== new Date().getFullYear())}, ${d.toTimeString().slice(0, 5)}`;
    },
    ago = (s) => {
      const m = Math.round((Date.now() - new Date(s)) / 60000),
        h = Math.round(m / 60);
      return m < 1 ? "just now" : m < 60 ? `${m} ${m === 1 ? "minute" : "minutes"} ago` : h < 6 ? `${h} ${h === 1 ? "hour" : "hours"} ago` : local(s);
    },
    left = (n) => (n < 0 ? "Has run out" : n === 0 ? "Runs out today" : `${num(n)} ${n === 1 ? "day" : "days"} left`),
    box = (title, big, lines, icon) =>
      `<div><h4>${title}</h4><strong>${icon ? ico(icon) : ""}${big}</strong>${lines
        .filter(Boolean)
        .map((l) => `<p>${l}</p>`)
        .join("")}</div>`;

  // big word, icon, lines
  function home() {
    const { checks, answered } = U.tally,
      last = `Checked ${ago(U.checked)}, ${U.pace}`,
      sum = checks > 1 ? `${num(answered)} of ${num(checks)} checks answered in the last 30 days` : "",
      now = U.outages.rows[0];
    if (!U.checked) return ["Checking now", "", "The first check can take a few minutes"];
    if (U.late) return ["Not checked lately", "", `Last checked ${local(U.checked)}, it was ${U.state === "down" ? "down" : "up"} then`, sum];
    if (U.state === "down")
      return ["Down", "alert", esc(U.reason), last, now ? `First bad check ${local(now.start)}` : "", U.answered ? `Last good answer ${local(U.answered)}` : ""];
    if (U.failed) return ["Checking again", "", esc(U.reason), "A second check decides, within 20 minutes", `Checked ${ago(U.checked)}`];
    return ["Up", "check", last, sum, "An outage between two checks can be missed"];
  }
  function until(title, x, more) {
    if (x.end)
      return box(title, left(x.days), [`Last day ${day(x.end.slice(0, 10), 1)}${more ? `, ${esc(more)}` : ""}`, esc(x.note)], x.days <= 14 ? "alert" : "");
    return box(title, x.checked ? "No date" : "Checking now", [esc(x.note)]);
  }
  function mails() {
    const e = U.email,
      off = !e.ready ? "Emails are off on this server" : e.none ? "These emails are off in Account, Emails" : e.address ? "" : "Add your email address in Account, Emails",
      on = U.emails && !e.none;
    return `<div class="em1"><input type="checkbox" class="usw" role="switch" id="up-m"${on ? " checked" : ""}><label for="up-m">Email me</label><span class="muted">${
      off && !(e.none && e.ready && !U.emails) ? esc(off) : "When it goes down, when it is back, and before something runs out"
    }</span><span class="sp"></span>${
      small ? `<a class="lk" href="${go("alerts/")}">See it in Alerts</a>` : ""
    }${U.can_edit ? '<button class="lk" type="button" id="up-off">Turn off</button>' : ""}</div>`;
  }
  function outages() {
    const o = U.outages;
    if (!o.total) return "";
    return `<div class="ou"><h4>Times it was down${o.total > o.rows.length ? `, last ${o.rows.length} of ${num(o.total)}` : ""}</h4>${o.rows
      .map(
        (r) =>
          `<div><span>${local(r.start)}</span><span>${r.end ? esc(r.lasted) : `${esc(r.lasted)} so far`}</span><span class="muted">${esc(r.reason)}</span></div>`,
      )
      .join("")}</div>`;
  }
  async function put(body, said) {
    try {
      U = await call({ method: "PUT", body });
      polls = 30;
      draw();
      toast(said);
    } catch (e) {
      draw();
      toast(e.message, 1);
    }
  }
  function draw() {
    clearTimeout(timer);
    if (!U.on) {
      bd.innerHTML = `<p class="tx">Your home page is opened every 4 hours. You get an email when it is down, when it is back, and before your certificate or domain runs out. An outage shorter than 4 hours can be missed.</p>`;
      ch.innerHTML = `${HEAD}<span class="sp"></span>${
        U.can_edit ? '<button class="pill" type="button" id="up-on">Turn on</button>' : '<span class="muted">Off</span>'
      }`;
      if ($("up-on"))
        $("up-on").onclick = () => {
          $("up-on").disabled = true;
          put({ on: true }, "Site checks are on");
        };
      return;
    }
    const [word, icon, ...lines] = home();
    ch.innerHTML = HEAD;
    bd.innerHTML = `${small ? `<p class="tx">${[word, ...lines.slice(0, 2)].filter(Boolean).join(". ")}</p>` : `<div class="c3">${box("Your site", word, lines, icon)}${until("Certificate", U.certificate, U.certificate.by)}${until("Domain", U.domain, U.domain.name)}</div>${outages()}`}${mails()}`;
    $("up-m").onchange = (e) => put({ emails: e.target.checked }, e.target.checked ? "Emails are on" : "Emails are off");
    if ($("up-off")) $("up-off").onclick = () => put({ on: false }, "Turned off");
    // trouble comes first
    if (!small && U.state === "down" && $("wrap")) $("wrap").prepend(el);
    if (!U.checked && polls-- > 0) timer = setTimeout(load, 3000);
  }
  async function load() {
    try {
      U = await call();
    } catch (e) {
      bd.innerHTML = empty(esc(e.message));
      return;
    }
    draw();
  }
  if (!small && $("pgs")) {
    $("pgs").after(el);
    $("upw").remove();
  }
  polls = 30;
  load();
})();
