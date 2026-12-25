(function () {
  const { $, api, day, esc, qs, sapi, seg, site, toast } = K;
  const { bad, sure } = K.form;
  const { hint, swt } = K.clientView;
  const STATE = {
    sending: "sending now",
    unsure: "stopped while sending",
    retry: "not sent yet, trying again",
    failed: "could not be sent",
    waiting: "waiting",
    stopped: "stopped these emails",
    full: "daily email limit reached, goes out tomorrow",
    skipped: "not sent, the daily email limit was reached",
  };
  let R = [],
    D,
    now = null,
    F,
    note = "",
    saved = "";
  const send = (p, method, body) => sapi(`report-emails/${p}`, {}, { method, body, state: false }),
    want = () => ({
      every: F.every,
      day: F.day,
      range: F.range,
      cmp: F.cmp,
      options: F.options,
      subject: F.subject,
      message: F.message,
      attach: F.attach,
      on: F.on,
      ask: F.ask,
      emails: F.to.split(/[\s,;]+/).filter(Boolean),
    }),
    mark = () => JSON.stringify(want()),
    dirty = () => mark() !== saved,
    held = () => D.edit && now && now.held,
    reply = (what) => send(`${now.id}/answer/`, "POST", { do: what, period: now.held.period, note }),
    weekday = (iso) => new Date(`${iso}T12:00`).toLocaleDateString("en-GB", { weekday: "long" }),
    nth = (n) => (n === 31 ? "the last day" : `the ${n}${n % 10 === 1 && n !== 11 ? "st" : n % 10 === 2 && n !== 12 ? "nd" : n % 10 === 3 && n !== 13 ? "rd" : "th"}`),
    name = (r) =>
      `${r.every === "weekly" ? `Every ${D.days[r.day]}` : `Every month on ${nth(r.day)}`}, ${D.ranges.find((x) => x[0] === r.range)[1].split(",")[0].toLowerCase()}`,
    fresh = () => ({
      every: "weekly",
      day: 0,
      range: "28d",
      cmp: "prev",
      options: { show: D.sections.filter((c) => c.id !== "tracked").map((c) => c.id), notes: false, fixed: false },
      subject: "",
      message: "",
      attach: true,
      on: true,
      ask: false,
      to: "",
    }),
    form = (r) => Object.assign(JSON.parse(JSON.stringify(r)), { to: r.emails.join("\n") });
  const { preview, soon } = K.clientView(async () => {
    const r =
      held() && !dirty() ? await reply("look") : await api(`s/${site}/report-emails/preview/`, { body: Object.assign(want(), { emails: [] }) });
    $("see").innerHTML = `<span class="muted">${esc(r.from)}</span> ${esc(r.subject)}`;
    $("see").title = r.subject;
    return r;
  }, 720);
  const list = (id, all, on, label) =>
    `<select class="in" id="${id}" aria-label="${label}">${all
      .map(([k, l]) => `<option value="${k}"${String(k) === String(on) ? " selected" : ""}>${esc(l)}</option>`)
      .join("")}</select>`;

  const CLOSED = { skipped: "Skipped", no_answer: "No answer, so it was not sent" };
  function last(r) {
    if (r.closed)
      return `<dt>Last</dt><dd>${day(r.closed.start)} to ${day(r.closed.end)}<span class="s">${CLOSED[r.closed.state]}</span></dd>`;
    if (!r.last) return "";
    const L = r.last.rows,
      ok = L.filter((x) => x.state === "sent").length,
      dates = `${day(r.last.start)} to ${day(r.last.end)}`;
    return `<dt>Last</dt><dd>${dates}<span class="s">Sent to ${ok} of ${L.length}</span>${L.filter((x) => x.state !== "sent")
      .map((x) => `<span class="s">${x.email ? `${esc(x.email)}, ` : ""}${STATE[x.state]}</span>`)
      .join("")}</dd>`;
  }
  function head() {
    const off = D.mail.ready ? "" : `<p class="muted" style="margin:8px 0 0">${esc(D.mail.title)}. No report goes out until then.</p>`;
    if (!now)
      return `<h2>New report</h2><div class="muted">${
        D.setup.ready ? "Goes out on its own, on the day you pick." : esc(D.setup.body || D.setup.title)
      }</div>${off}`;
    const wait = { late: "Waiting for Google's numbers", no_data: "Waiting for data" }[now.waiting];
    return `<h2>Report</h2><dl><dt>Next</dt><dd>${
      !now.on ? "Off" : wait || (now.next ? `${weekday(now.next)} ${day(now.next)}` : "-")
    }</dd>${last(now)}</dl>${off}`;
  }
  // a finished report, waiting for an answer
  const hold = () => {
    const h = held();
    return h
      ? `<section id="r-ok"><h2>Ready to send</h2><div class="muted">${day(h.start)} to ${day(h.end)}, to ${h.people} ${
          h.people === 1 ? "person" : "people"
        }. Send it by ${day(h.until)}, or it is not sent.</div><label class="lbl" for="r-note" style="margin-top:14px">A note on top</label><textarea class="in ta0" id="r-note" rows="3" maxlength="600" placeholder="Hi Anna, a good month. More visits from the new guide.">${esc(
          note,
        )}</textarea><div class="ok0"><button class="go" type="button" id="r-send">Send</button><button class="pill" type="button" id="r-skip">Skip</button><a class="pill" href="${esc(
          h.open,
        )}" target="_blank" rel="noopener">${K.ico("external")}Full report</a></div></section>`
      : "";
  };
  async function decide(what, b) {
    const n = now.held.people;
    b.disabled = true;
    try {
      const r = (await reply(what)).report;
      R = R.map((x) => (x.id === r.id ? r : x));
      now = r;
      note = "";
      toast(what === "send" ? `Sending to ${n} ${n === 1 ? "person" : "people"}` : "Skipped");
      choose();
    } catch (e) {
      bad(e);
      if (e.code === "answered") return start();
      b.disabled = false;
    }
  }
  function paint() {
    const o = F.options,
      week = F.every === "weekly";
    $("opt").innerHTML = `${
      R.length
        ? `<section class="who1"><label class="muted" for="r-one">Report</label><select class="in" id="r-one">${R.map(
            (r) => `<option value="${r.id}"${now && r.id === now.id ? " selected" : ""}>${esc(name(r))}</option>`,
          ).join("")}${D.edit ? `<option value="new"${now ? "" : " selected"}>New report</option>` : ""}</select></section>`
        : ""
    }${hold()}<section id="r-hd">${head()}</section><section><div class="hd0"><h2>When</h2><div id="r-every" role="group" aria-label="How often"></div></div>${list(
      "r-day",
      week ? D.days.map((d, i) => [i, d]) : Array.from({ length: 31 }, (_, i) => [i + 1, i === 30 ? "Last day of the month" : `Day ${i + 1}`]),
      F.day,
      "Day",
    )}</section><section><h2>Dates</h2><div class="two0">${list("r-range", D.ranges, F.range, "Dates")}<label class="muted" for="r-cmp">Compared with</label>${list(
      "r-cmp",
      D.compares,
      F.cmp,
      "Compared with",
    )}</div><p class="muted" id="r-late" style="margin:8px 0 0"></p></section><section><label class="lbl" for="r-to">To</label><textarea class="in ta0" id="r-to" rows="3" spellcheck="false" placeholder="anna@client.com" ${
      D.edit ? "" : "disabled"
    }>${esc(D.edit || !now ? F.to : `${now.people} people`)}</textarea><p class="muted" style="margin:8px 0 0">One address on each line.</p>${
      now && now.stopped.length ? `<p class="muted" style="margin:4px 0 0">${now.stopped.map(esc).join(", ")} stopped these emails.</p>` : ""
    }</section><section><label class="lbl" for="r-sub">Subject</label><input class="in" id="r-sub" maxlength="120" autocomplete="off" placeholder="Site name and dates" value="${esc(
      F.subject,
    )}"><label class="lbl" for="r-msg" style="margin-top:14px">Your message</label><textarea class="in ta0" id="r-msg" rows="4" maxlength="600" placeholder="Hi Anna, here are the numbers for this week.">${esc(
      F.message,
    )}</textarea>${swt("attach", "Attach the PDF", F.attach)}${swt("ask", "Wait for my OK", F.ask, "You get an email when it is ready, and you send it")}${now ? swt("on", "Send this report", F.on, "Off also closes the links in old emails") : ""}</section><section><h2>Show</h2>${swt(
      "all",
      "Numbers and chart",
      true,
      "Always shown",
      true,
    )}${D.sections.map((c) => swt(c.id, esc(c.label), c.ready && o.show.includes(c.id), hint(c), !c.ready)).join("")}</section><section><h2>Your client can</h2>${swt(
      "dates",
      "Change the dates",
      !o.fixed,
      "On the full report",
    )}${swt("notes", "See your notes", o.notes, "On the chart")}</section>${
      now && D.edit ? '<section><button class="pill" type="button" id="r-off">Delete</button></section>' : ""
    }`;
    every();
    late();
    wire();
    look();
  }
  const late = () => ($("r-late").textContent = D.whole.includes(F.range) ? "Goes out when Google has every day, 2 to 3 days later." : "");
  const every = () =>
    seg(
      $("r-every"),
      [
        ["weekly", "Weekly"],
        ["monthly", "Monthly"],
      ],
      F.every,
      (k) => {
        F.day = k === "weekly" ? 0 : 1;
        F.every = k;
        paint();
      },
    );
  function wire() {
    const on = (id, key, act, turn) =>
      $(id) &&
      ($(id).oninput = (e) => {
        F[key] = turn ? turn(e.target.value) : e.target.value;
        look();
        if (act) act();
      });
    if ($("r-ok")) {
      $("r-note").oninput = (e) => {
        note = e.target.value;
        soon();
      };
      $("r-send").onclick = (e) => decide("send", e.target);
      $("r-skip").onclick = () =>
        sure("Skip this report?", "It is not sent. The next one comes on its usual day.", "Skip", async (b, d) => {
          d.close();
          await decide("skip", $("r-skip"));
        });
    }
    if ($("r-one")) $("r-one").onchange = (e) => K.set({ r: e.target.value });
    on("r-day", "day", null, Number);
    on("r-range", "range", () => (late(), soon()));
    on("r-cmp", "cmp", soon);
    on("r-to", "to");
    on("r-sub", "subject", soon);
    on("r-msg", "message", soon);
    $("opt")
      .querySelectorAll("[data-k]")
      .forEach(
        (b) =>
          (b.onchange = () => {
            const k = b.dataset.k,
              o = F.options;
            if (k === "attach" || k === "on" || k === "ask") F[k] = b.checked;
            else if (k === "dates") o.fixed = !b.checked;
            else if (k === "notes") o.notes = b.checked;
            else o.show = D.sections.map((c) => c.id).filter((id) => (id === k ? b.checked : o.show.includes(id)));
            look();
            soon();
          }),
      );
    if ($("r-off"))
      $("r-off").onclick = () =>
        sure("Delete this report?", "It is not sent again. Links in old emails stop working.", "Delete", async (_, d) => {
          await send(`${now.id}/`, "DELETE");
          d.close();
          R = R.filter((r) => r.id !== now.id);
          toast("Deleted");
          saved = mark();
          K.set({ r: null });
        });
  }
  function look() {
    const b = $("cta");
    // one green button at a time
    b.hidden = !D.edit || (held() && !dirty());
    if ($("r-send")) $("r-send").className = dirty() ? "pill" : "go";
    b.textContent = now ? "Save" : "Start sending";
    b.disabled = now ? !dirty() : !D.setup.ready;
    $("test").hidden = !D.edit;
    $("test").disabled = !(D.mail.ready && D.setup.ready);
  }
  function choose() {
    const id = qs.get("r");
    now = id === "new" ? null : R.find((r) => String(r.id) === id) || R.find((r) => r.held) || R[0] || null;
    F = now ? form(now) : fresh();
    saved = mark();
    paint();
    preview();
  }
  $("cta").onclick = async () => {
    const b = want();
    if (!b.emails.length) {
      $("r-to").focus();
      return toast("Add the email of at least one person", 1);
    }
    $("cta").disabled = true;
    try {
      const r = (now ? await send(`${now.id}/`, "PATCH", b) : await send("", "POST", b)).report,
        made = !now;
      R = R.some((x) => x.id === r.id) ? R.map((x) => (x.id === r.id ? r : x)) : R.concat(r);
      now = r;
      F = form(r);
      saved = mark();
      if (made) {
        qs.set("r", r.id);
        K.address(`${location.pathname}?${qs}`);
        scrollTo({ top: 0 });
      }
      toast(!r.on ? "Saved. It is off." : r.next ? `Saved. Next on ${weekday(r.next)} ${day(r.next)}` : "Saved");
      paint();
    } catch (e) {
      bad(e);
      look();
    }
  };
  $("test").onclick = async () => {
    $("test").disabled = true;
    try {
      const r = await send("test/", "POST", Object.assign(want(), { emails: [] }));
      toast(`Sent to ${r.to}`);
    } catch (e) {
      bad(e);
    }
    look();
  };
  let live = false;
  async function start() {
    try {
      D = await send("", "GET");
    } catch (e) {
      $("opt").innerHTML = "<section></section>";
      K.failed($("opt").firstChild, e, () => location.reload());
      $("fr").innerHTML = "";
      return;
    }
    R = D.reports;
    choose();
    if (!live) K.on((ch) => "r" in ch && ((note = ""), choose()));
    live = true;
  }
  addEventListener("beforeunload", (e) => F && now && dirty() && e.preventDefault());
  start();
})();
