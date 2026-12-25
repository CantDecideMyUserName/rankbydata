(() => {
  "use strict";
  const { $, esc, num, ico, day, mid, path, sapi, seg, go, toast, empty, skel } = K,
    F = K.form;
  const el = $("inow"),
    bd = el.querySelector(".bd"),
    cf = el.querySelector(".cf"),
    call = (p, o, q) => sapi(`indexnow/${p || ""}`, q || {}, { state: false, ...o }),
    many = (n, one, more) => `${num(n)} ${n === 1 ? one : more}`;
  let S,
    page = 1,
    polls = 0,
    timer;
  const local = (s) => {
    const d = new Date(s);
    return `${day(d.toLocaleDateString("sv-SE"), d.getFullYear() !== new Date().getFullYear())}, ${d.toTimeString().slice(0, 5)}`;
  };
  const engines = () => `${S.engines.slice(0, -1).join(", ")} and ${S.engines.slice(-1)}`;
  const HINT = "<b>Google does not take part.</b> Telling the others is a hint: each one decides if and when it reads the page.";
  const WHERE = [
      ["wp", "WordPress"],
      ["host", "Web host"],
      ["cf", "Cloudflare"],
      ["wix", "Wix, Duda"],
    ],
    HELP = {
      wp: "The folder that holds the file wp-config.php. Open it with the file manager of your web host. If a plugin such as Rank Math, AIOSEO or SEOPress already sends these messages, you do not need this.",
      host: "The folder that holds the files of your site. In cPanel, open File Manager, then the folder public_html.",
      cf: "The file goes on your web host, the same as without Cloudflare. If the check is stopped, turn off Bot Fight Mode in Cloudflare or add a Skip rule for the address of the file.",
      wix: "Nothing to do. Wix, Duda and the site builder of GoDaddy tell these search engines by themselves.",
    };
  let where = "wp";

  function download() {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([S.file.text], { type: "text/plain" }));
    a.download = S.file.name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const busy = async (b, act) => {
    const was = b.innerHTML;
    b.disabled = true;
    b.textContent = "Checking";
    try {
      return await act();
    } finally {
      b.innerHTML = was;
      b.disabled = false;
    }
  };
  const turnOn = async () => {
    const was = S.on;
    try {
      await call("", { method: "PUT", body: { on: true } });
      toast(was ? "The file is there" : "Turned on");
    } finally {
      load();
    }
  };
  const help = () => {
    seg($("in-w"), WHERE, where, (v) => {
      where = v;
      help();
    });
    $("in-h").textContent = HELP[where];
  };
  function setup() {
    const f = F.form(
      "Put one small file on your site",
      `<p class="muted" style="margin:0">It shows the search engines that the messages come from you. Nothing is sent before the file is there.</p><ol><li><i>1</i><b>Download the file</b><div><button class="pill" type="button" id="in-dl">${ico(
        "download",
      )}Download the file</button></div><details><summary>Make it by hand</summary><p class="muted">A text file with this name</p>${F.code("in-name", S.file.name)}<p class="muted">that holds only this text</p>${F.code(
        "in-text",
        S.file.text,
      )}</details></li><li><i>2</i><b>Put it in the main folder of your site</b><div id="in-w" role="group" aria-label="Where your site runs"></div><p class="muted" id="in-h"></p></li><li><i>3</i><b>Press the green button</b><p class="muted">The file must open at <a href="${esc(
        S.file.url,
      )}" target="_blank" rel="noopener">${esc(S.file.url)}</a></p></li></ol>`,
      S.on ? "Check the file" : "Check and turn on",
      (form, d) => busy(form.querySelector(".end .go"), () => turnOn().then(() => d.close())),
      { wide: 1 },
    );
    f.classList.add("inf");
    F.copy(f);
    help();
    $("in-dl").onclick = download;
  }
  const some = (a) => `${a.slice(0, 5).join(", ")}${a.length > 5 ? ` and ${num(a.length - 5)} more` : ""}`;
  function byHand() {
    const f = F.form(
      "Send addresses",
      `<p class="muted" style="margin:0">Pages of ${esc(K.site)} that are new, changed or removed. A page goes out once a day at most.</p><label>Addresses, one per line<textarea class="in" name="urls" rows="6" required placeholder="${esc(
        S.file.url.replace(S.file.name, "page"),
      )}"></textarea></label>`,
      "Send",
      async (form, d) => {
        const r = (await call("send/", { method: "POST", body: { urls: form.urls.value } })).result,
          no = [];
        if (r.today.length) no.push(`${many(r.today.length, "page was", "pages were")} already sent in the last day.`);
        if (r.hidden.length) no.push(`Hidden from search engines, so not sent: ${some(r.hidden.map(path))}.`);
        if (r.outside.length) no.push(`Not on this site: ${some(r.outside)}.`);
        if (!r.added) throw new Error(no.join(" "));
        d.close();
        toast(`${many(r.added, "page", "pages")} on the way${no.length ? `. ${no.join(" ").replace(/\.$/, "")}` : ""}`);
        page = 1;
        polls = 10;
        load();
      },
    );
    f.classList.add("sdf");
  }
  function off() {
    F.sure("Turn off?", "New and changed pages are no longer sent. Pages that wait now are not sent either.", "Turn off", async (f, d) => {
      await call("", { method: "PUT", body: { on: false } });
      d.close();
      load();
    });
  }

  const LABEL = { waiting: "Waiting", refused: "Refused", dropped: "Not sent" };
  function answer(r) {
    if (r.state === "waiting") return r.answer ? `Waiting. ${esc(r.answer)}` : "Waiting";
    if (r.state === "sent") return esc(r.answer);
    return esc(r.answer || LABEL[r.state]);
  }
  function log() {
    const L = S.log;
    cf.hidden = !L.total;
    if (!L.total)
      return empty(
        S.watching
          ? "Nothing sent yet. The next new, changed or removed page shows here"
          : S.sitemaps
            ? "Nothing sent yet. The next new page in your sitemaps shows here"
            : "Nothing is found by itself yet. Watch your site for changes, or turn on index checks",
        S.watching || S.sitemaps ? "" : `<a class="pill" href="${go("competitors/")}">Watch your site</a>`,
      );
    cf.innerHTML =
      L.pages > 1
        ? `<span>Page ${num(L.page)} of ${num(L.pages)}</span><button class="pill" type="button"${L.page < 2 ? " disabled" : ""}>Back</button><button class="pill" type="button"${
            L.page >= L.pages ? " disabled" : ""
          }>Next</button>`
        : `<span class="ct">${many(L.total, "page", "pages")}</span>`;
    cf.querySelectorAll("button").forEach(
      (b, i) =>
        (b.onclick = () => {
          page = L.page + (i ? 1 : -1);
          load();
        }),
    );
    return K.table(
      [["Page", "pg"], ["What happened", "l hs"], ["Sent", "l hs"], ["Their answer", "l hs"]],
      L.rows.map((r) => [
        `<span title="${esc(r.url)}">${mid(path(r.url))}</span><small>${esc(r.why)} · ${r.sent && r.state !== "waiting" ? `${local(r.sent)} · ` : ""}${answer(r)}</small>`,
        esc(r.why),
        r.sent && r.state !== "waiting" ? local(r.sent) : `<span class="muted">Found ${local(r.found)}</span>`,
        r.code ? `<span data-tip="${esc(`Answer code ${r.code}`)}">${answer(r)}</span>` : answer(r),
      ]),
    );
  }
  const steps = () =>
    S.can_edit
      ? `<button class="${S.on ? "pill" : "go"}" type="button" id="in-again">Check again</button><button class="pill" type="button" id="in-set">Show the steps</button>`
      : "";
  function draw() {
    const waits = !S.on && S.problem,
      ready = !S.on && !S.problem && S.checked,
      lb = $("in-on");
    lb.hidden = !S.on && !waits;
    lb.className = `lb ${S.problem ? "w" : "p"}`;
    lb.textContent = waits ? "Waiting for the file" : S.problem ? "Problem" : "On";
    $("in-off").hidden = $("in-send").hidden = !S.on || !S.can_edit;
    if (!S.on) {
      cf.hidden = true;
      bd.innerHTML = waits
        ? `<div class="warn"><p>${esc(S.problem)}</p><p class="muted">Last checked ${local(S.checked)}</p></div><div class="acts">${steps()}</div><div class="tx"><p>Nothing is sent before the file is there. ${HINT}</p></div>`
        : `<div class="tx"><p>When a check finds a page that is new, changed, moved or removed, ${engines()} are told within minutes. They share one free service for this, called IndexNow.</p><p>${HINT}</p></div><div class="acts">${
            S.can_edit ? `<button class="go" type="button" id="in-${ready ? "again" : "set"}">${ready ? "Turn on" : "Set up"}</button>` : ""
          }</div>`;
    } else {
      $("in-send").innerHTML = `${ico("arrowRight")}Send addresses`;
      $("in-send").onclick = byHand;
      $("in-off").onclick = off;
      // short waits need no words
      const next = S.waiting && S.next && new Date(S.next) - Date.now() > 9e5;
      bd.innerHTML = `${S.problem ? `<div class="warn"><p>${esc(S.problem)}</p><div class="acts">${steps()}</div></div>` : ""}${
        S.sending ? "" : '<p class="warn">Sending is off on this server, so pages stay in the list.</p>'
      }<div class="nums"><span><b>${num(S.sent)}</b>sent</span><span><b>${num(S.waiting)}</b>waiting</span><span>On since ${local(
        S.since,
      )}</span>${next ? `<span>Next try ${local(S.next)}</span>` : ""}</div><div class="tx"><p>Goes to ${engines()}. ${HINT}</p><p>Not sent: the same small edit on many pages, such as a new footer, a page that only had an error for a while, and pages that are hidden from search engines.</p>${
        !S.watching && S.sitemaps
          ? `<p>Only new pages in your sitemaps are found now. <a href="${go("competitors/")}">Watch your site</a> to send changed and removed pages too.</p>`
          : ""
      }</div>${log()}`;
    }
    if ($("in-set")) $("in-set").onclick = setup;
    if ($("in-again")) $("in-again").onclick = (e) => busy(e.currentTarget, turnOn).catch((x) => toast(x.message, 1));
  }
  async function load() {
    clearTimeout(timer);
    try {
      S = await call("", {}, { p: page });
    } catch (e) {
      bd.innerHTML = empty(esc(e.message));
      return;
    }
    draw();
    if (S.on && S.sending && S.waiting && polls-- > 0) timer = setTimeout(load, 3000);
  }
  bd.innerHTML = skel(2);
  load();
})();
