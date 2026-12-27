(function () {
  const { $, all, api, boot, dialog, esc, ico, nm, site, toast } = K;
  const IDEAS = [
    ["trendDown", "Why did clicks change?"],
    ["target", "What should I fix first?"],
    ["page", "Write a client update"],
  ];
  const STOPS = ["no_ai_key", "ai_consent_needed", "free_used_up"];
  // turns: {role, text, status, sources, error, stopped, live}
  let box,
    key,
    keyError,
    turns = [],
    about = site,
    stop = null;

  const inline = (s) =>
    esc(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
      // link text only
      .replace(/!?\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)/g, "$1");
  const cells = (l) =>
    l
      .trim()
      .replace(/^\||\|$/g, "")
      .split("|");
  const KIND = [
    ["ul", /^\s*[-*•]\s+/],
    ["ol", /^\s*\d+[.)]\s+/],
    ["table", /^\s*\|/],
    ["h4", /^#+\s+/],
  ];
  function rich(text) {
    const parts = [];
    text.split("\n").forEach((l) => {
      const [kind, mark] = KIND.find(([, r]) => r.test(l)) || [l.trim() ? "p" : ""],
        last = parts[parts.length - 1],
        line = kind === "table" ? l : mark ? l.replace(mark, "") : l;
      if (last && last.kind === kind && kind !== "h4") last.lines.push(line);
      else parts.push({ kind, lines: [line], from: kind === "ol" ? parseInt(l.trim(), 10) : 0 });
    });
    const table = (lines) => {
      const rows = lines.filter((l) => !/^[\s|:-]+$/.test(l)).map(cells),
        tr = (r, t) => `<tr>${r.map((c) => `<${t}>${inline(c.trim())}</${t}>`).join("")}</tr>`;
      return `<div class="fs"><table><thead>${tr(rows[0] || [], "th")}</thead><tbody>${rows
        .slice(1)
        .map((r) => tr(r, "td"))
        .join("")}</tbody></table></div>`;
    };
    return parts
      .filter((p) => p.kind)
      .map((p) =>
        p.kind === "table"
          ? table(p.lines)
          : p.kind === "p" || p.kind === "h4"
            ? `<${p.kind}>${p.lines.map(inline).join("<br>")}</${p.kind}>`
            : `<${p.kind}${p.from > 1 ? ` start="${p.from}"` : ""}>${p.lines.map((l) => `<li>${inline(l)}</li>`).join("")}</${p.kind}>`,
      )
      .join("");
  }

  // web address or a page here
  const safe = (h) => {
    h = String(h || "");
    if (/^https?:\/\//.test(h)) return h;
    return /^\/(?![/\\])/.test(h) ? (h.startsWith(boot.base) ? h : boot.base + h.slice(1)) : "";
  };
  const source = (s) => {
    const h = safe(s.href);
    return h
      ? `<a href="${esc(h)}"${h[0] === "/" ? "" : ' target="_blank" rel="noopener noreferrer"'}>${esc(s.label)}</a>`
      : `<span>${esc(s.label)}</span>`;
  };
  const keyLink = (t, cls) => `<a class="${cls}" href="${all("account/ai/")}">${t}</a>`;
  function turn(t, i) {
    if (t.role === "user") return `<div class="me">${esc(t.text)}</div>`;
    const wait =
      t.live && `<div class="wait" role="status">${ico("refresh")}${esc(t.status || "Reading your data")}</div>`;
    const err =
      t.error &&
      `<div class="warn"><span>${esc(t.error.message)}</span>${
        /key/.test(t.error.code || "")
          ? keyLink("Check your key", "lk")
          : `<button class="lk" data-again="${i}">Try again</button>`
      }</div>`;
    const from =
      t.sources && t.sources.length ? `<div class="from"><span>From</span>${t.sources.map(source).join("")}</div>` : "";
    const copy =
      !t.live && t.text ? `<button class="ib" data-copy="${i}" aria-label="Copy answer">${ico("copy")}</button>` : "";
    return `<div class="ai">${rich(t.text)}${wait || ""}${t.stopped ? '<p class="muted">Stopped</p>' : ""}${err || ""}${from}${copy}</div>`;
  }

  const label = (id) => ((key.providers || []).find((p) => p.id === id) || {}).label || id;
  // off, own, consent, free, used, none
  function mode() {
    if (key.off) return "off";
    const f = key.free;
    if (key.key) return "own";
    if (!f) return "none";
    if (f.left === 0) return "used";
    return f.agreed ? "free" : "consent";
  }
  const gate = (text, act) => `<div class="em"><span>${text}</span>${act || ""}</div>`;
  function start() {
    if (keyError) return gate(esc(keyError), '<button class="pill" data-check>Try again</button>');
    if (!key) return K.skel(3);
    return `<div class="qs">${IDEAS.map(([i, t]) => `<button data-idea>${ico(i)}${t}</button>`).join("")}</div>`;
  }
  // line above the question box
  function line(now) {
    if (now === "off") return `<span>${esc(key.off)}</span>`;
    if (now === "consent")
      return `<span>Your question and this site's data are sent to ${esc(label(key.free.provider))} to write the answer.${K.policy()}</span><button class="go" type="button" id="a-yes">Agree</button>`;
    if (now === "used") return `<span>You have used your free questions</span>${keyLink("Add your own key", "go")}`;
    if (now === "none") return `<span>Add your own AI key to ask questions</span>${keyLink("Add your own key", "go")}`;
    if (now === "own" && key.key.last_error)
      return `<span>Your key did not work last time. ${esc(key.key.last_error)}</span>${keyLink("Check your key", "lk")}`;
    return "";
  }
  function foot(now) {
    if (now === "own")
      return `<span class="t">${esc([label(key.key.provider), key.key.hint].filter(Boolean).join(", "))}</span>`;
    if (now !== "free") return "";
    const n = key.free.left;
    return `${n == null ? "" : `<span>${n} free question${n === 1 ? "" : "s"} left</span>`}${key.team ? "" : keyLink("Add your own key", "lk")}`;
  }
  function draw() {
    if (!box) return;
    const log = $("a-log"),
      low = log.scrollHeight - log.scrollTop - log.clientHeight < 60,
      now = key ? mode() : "",
      can = now === "own" || now === "free";
    log.innerHTML = turns.length ? turns.map(turn).join("") : start();
    log.setAttribute("aria-busy", !!stop);
    // stop once the question is on top
    const last = turns.length > 1 && log.children[turns.length - 2];
    if (low)
      log.scrollTop = last
        ? Math.min(log.scrollHeight, last.getBoundingClientRect().top - log.getBoundingClientRect().top + log.scrollTop - 12)
        : log.scrollHeight;
    $("a-new").hidden = !turns.length;
    $("a-form").hidden = !now;
    const note = now ? line(now) : "";
    if ($("a-note").dataset.now !== note) {
      $("a-note").innerHTML = $("a-note").dataset.now = note;
      if ($("a-yes")) $("a-yes").onclick = agree;
    }
    $("a-note").hidden = !note;
    $("a-foot").innerHTML = now ? foot(now) : "";
    $("a-go").hidden = !can && !stop;
    $("a-go").textContent = stop ? "Stop" : "Ask";
    $("a-go").classList.toggle("go", !stop);
    $("a-go").classList.toggle("pill", !!stop);
  }
  let frame;
  const soon = () => (frame = frame || requestAnimationFrame(() => ((frame = 0), draw())));

  async function check() {
    keyError = "";
    draw();
    try {
      key = await api("ai-key/" + (site ? "?site=" + encodeURIComponent(site) : ""));
    } catch (e) {
      // keep what is already known
      if (!key) keyError = e.message;
    }
    draw();
  }
  async function agree() {
    $("a-yes").disabled = true;
    try {
      await api("ai-key/agree/", { method: "POST" });
      key.free.agreed = true;
      draw();
      $("a-q").focus();
      if (typed()) send();
    } catch (e) {
      toast(e.message, 1);
      if ($("a-yes")) $("a-yes").disabled = false;
    }
  }

  // unsent question survives a page change
  const typed = () => $("a-q").value.trim();
  const type = (q) => {
    $("a-q").value = q;
    try {
      sessionStorage.setItem("ask", q);
    } catch (e) {
      // storage may be off
    }
  };
  const typedBefore = () => {
    try {
      return sessionStorage.getItem("ask") || "";
    } catch (e) {
      return "";
    }
  };

  const parse = (l) => {
    try {
      return JSON.parse(l);
    } catch (e) {
      throw new Error("Could not read the answer");
    }
  };
  async function read(body, each) {
    const reader = body.getReader(),
      text = new TextDecoder();
    let rest = "";
    for (;;) {
      const { done, value } = await reader.read();
      rest += done ? text.decode() + "\n" : text.decode(value, { stream: true });
      const lines = rest.split("\n");
      rest = lines.pop();
      lines.forEach((l) => l.trim() && each(parse(l)));
      if (done) return;
    }
  }

  async function ask(question) {
    if (stop || !question || !about) return;
    // answered questions only
    const good = turns.filter((t, i) => (t.role === "user" ? turns[i + 1] : t).text && !(turns[i + 1] || t).error),
      history = good.map((t) => ({ role: t.role, text: t.text })),
      me = { role: "assistant", text: "", live: true },
      mine = (stop = new AbortController());
    turns.push({ role: "user", text: question }, me);
    draw();
    $("a-log").scrollTop = $("a-log").scrollHeight;
    let ended = false;
    try {
      const r = await fetch(`${boot.base}api/s/${about}/ask/`, {
        method: "POST",
        signal: mine.signal,
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson", "X-CSRFToken": boot.csrf },
        body: JSON.stringify({ question, history }),
      });
      if (!r.ok) {
        const { error = {} } = await r.json().catch(() => ({}));
        if (r.status === 401) return K.leave();
        throw Object.assign(new Error(error.message || "Could not get an answer"), { code: error.code });
      }
      await read(r.body, (x) => {
        if (x.type === "status") me.status = x.text;
        if (x.type === "text") me.text += x.text;
        if (x.type === "done") me.sources = x.sources;
        if (x.type === "error") me.error = { code: x.code, message: x.message };
        ended = ended || x.type === "done" || x.type === "error";
        soon();
      });
      if (!ended) me.error = { message: "The answer ended early" };
    } catch (e) {
      if (mine.signal.aborted) me.stopped = true;
      else if (STOPS.includes(e.code)) {
        // hand the question back
        turns.splice(turns.indexOf(me) - 1, 2);
        if (!typed()) type(question);
        if (e.code === "free_used_up" && key.free) key.free.left = 0;
        if (e.code === "ai_consent_needed" && key.free) key.free.agreed = false;
        if (e.code === "no_ai_key") key.key = key.free = null;
      } else me.error = { code: e.code, message: e instanceof TypeError ? "Could not reach Rank by Data" : e.message };
    }
    me.live = false;
    if (stop === mine) stop = null;
    draw();
    if (key && !key.key) check();
  }

  const clear = () => {
    if (stop) stop.abort();
    stop = null;
    turns = [];
    draw();
  };
  function send() {
    const q = typed();
    if (stop) return stop.abort();
    if (!q) return $("a-q").focus();
    const next = $("a-yes") || $("a-note").querySelector("a.go");
    // agree or add a key first
    if (next) return next.focus();
    type("");
    ask(q);
  }

  async function open() {
    if (box) {
      box.showModal();
      K.opened(box, () => box.close());
      return check();
    }
    box = dialog(
      "ask",
      "dr",
      `<div class="dw"><div class="ch"><h3>Ask AI</h3>${
        site
          ? `<span class="muted t">${esc(nm(site))}</span>`
          : '<select class="in" id="a-site" aria-label="Site"></select>'
      }<span class="sp"></span><button class="ib" type="button" id="a-new" data-tip="New chat" aria-label="New chat" hidden>${ico("edit")}</button><button class="ib" type="button" data-close aria-label="Close">${ico(
        "close",
      )}</button></div><div class="log" id="a-log" role="log"></div><form class="bx" id="a-form" hidden><div class="say" id="a-note" hidden></div><textarea id="a-q" rows="3" maxlength="4000" placeholder="Ask about this site" aria-label="Question"></textarea><div class="ft"><div id="a-foot"></div><button class="go" id="a-go">Ask</button></div></form></div>`,
    );
    box.setAttribute("aria-label", "Ask AI");
    $("a-new").onclick = () => (clear(), $("a-q").focus());
    $("a-form").onsubmit = (e) => (e.preventDefault(), send());
    $("a-q").value = typedBefore();
    $("a-q").oninput = () => type($("a-q").value);
    $("a-q").onkeydown = (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      e.preventDefault();
      if (!stop) send();
    };
    $("a-log").onclick = (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if ("idea" in b.dataset) {
        type(b.textContent);
        send();
      }
      if ("check" in b.dataset) check();
      if (b.dataset.copy)
        navigator.clipboard.writeText(turns[b.dataset.copy].text).then(
          () => toast("Copied"),
          () => toast("Could not copy", 1),
        );
      if (b.dataset.again) {
        const [q] = turns.splice(b.dataset.again - 1, 2);
        ask(q.text);
      }
    };
    if (!site) {
      const pick = $("a-site");
      K.sites().then(
        (rows) => {
          pick.innerHTML = rows.map((s) => `<option value="${esc(s.domain)}">${esc(nm(s.domain, s.name))}</option>`).join("");
          about = pick.value;
        },
        (e) => toast(e.message, 1),
      );
      pick.onchange = () => (clear(), (about = pick.value));
    }
    return check();
  }
  document.querySelectorAll("[data-ask]").forEach((b) => (b.onclick = open));
  // K.ask("...") opens and asks
  K.ask = async (question) => {
    await open();
    if (!question || !key) return;
    type(question);
    send();
  };
})();
