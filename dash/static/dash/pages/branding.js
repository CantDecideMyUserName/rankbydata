(function () {
  const { $, all, api, empty, esc, qs, seg, set, toast } = K;
  const { bad, card, line, fail, track, wait } = K.form;
  const DOTS = ["#1D4FD8", "#0F766E", "#15803D", "#B45309", "#DC2626", "#BE185D", "#7C3AED", "#1B1D22"],
    WIDE = 1040,
    BOX = [1280, 480];
  let D,
    sites = [],
    site = "",
    own = true,
    vars = {},
    timer,
    shown = "",
    usual;
  const addr = () => (site ? `s/${site}/report-design/` : "report-design/"),
    picked = () => sites.find((s) => s.domain === site);
  // any picture becomes a small PNG
  function shrink(file) {
    return new Promise((ok, no) => {
      const src = URL.createObjectURL(file),
        im = new Image();
      im.onload = () => {
        const w = im.naturalWidth || BOX[0],
          h = im.naturalHeight || BOX[1],
          k = file.type === "image/svg+xml" ? Math.min(BOX[0] / w, BOX[1] / h) : Math.min(1, BOX[0] / w, BOX[1] / h),
          c = document.createElement("canvas");
        c.width = Math.max(1, Math.round(w * k));
        c.height = Math.max(1, Math.round(h * k));
        c.getContext("2d").drawImage(im, 0, 0, c.width, c.height);
        URL.revokeObjectURL(src);
        ok(c.toDataURL("image/png"));
      };
      im.onerror = () => no(new Error("Use a PNG, JPG, WebP or SVG picture."));
      im.src = src;
    });
  }
  const read = () => ({
    own,
    on: $("d-on").checked,
    name: $("d-name").value.trim(),
    color: $("d-hex").value.trim().toUpperCase(),
    footer: $("d-foot").value.trim(),
    logo: D.logo || null,
  });

  function logoBox() {
    $("logo").firstElementChild.innerHTML = D.logo ? `<img src="${esc(D.logo)}" alt="Your logo">` : "No logo yet";
    $("lo-no").hidden = !D.logo;
    $("lo-w").textContent = D.logo && D.logo_light ? "This logo is almost white, so it does not show on a white page. Use a darker one." : "";
  }
  async function take(file) {
    if (!file) return;
    try {
      D.logo = await shrink(file);
      D.logo_light = false;
      logoBox();
      changed();
    } catch (e) {
      bad(e);
    }
  }
  const changed = () => $("f").dispatchEvent(new Event("change", { bubbles: true }));

  // the page follows the form
  function dress() {
    const f = $("fr").querySelector("iframe"),
      d = f && f.contentDocument,
      top = d && d.querySelector(".top");
    if (!top) return;
    d.querySelectorAll("#look, .who0, .cut, .end0").forEach((x) => x.remove());
    const v = read();
    d.documentElement.toggleAttribute("data-own", v.on);
    if (!v.on) return;
    const s = d.createElement("style");
    s.id = "look";
    s.textContent = `html[data-look]{${Object.entries(vars).map(([k, c]) => `${k}:${c};`).join("")}}`;
    d.head.append(s);
    top.insertAdjacentHTML(
      "afterbegin",
      `<span class="who0">${v.logo ? `<img src="${esc(v.logo)}" alt="">` : `<strong class="t">${esc(v.name)}</strong>`}</span><span class="cut"></span>`,
    );
    d.getElementById("main").insertAdjacentHTML(
      "beforeend",
      `<footer class="end0"><strong>${esc(v.name)}</strong>${v.footer ? `<span>${esc(v.footer)}</span>` : ""}</footer>`,
    );
  }
  function colors() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const hex = $("d-hex").value.trim();
      try {
        const r = await api(`report-design/colors/?color=${encodeURIComponent(hex)}`);
        vars = r.vars;
        $("d-pick").value = r.color.toLowerCase();
        $("dots").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.c === r.color));
        $("co-w").textContent =
          vars["--p"] === r.color ? "" : "Too light to read on white, so text and lines use a darker shade of it.";
        dress();
      } catch (e) {
        if (e.code === "bad_input") $("co-w").textContent = "Type a colour like #1D4FD8.";
        else bad(e);
      }
    }, 160);
  }
  function fit() {
    const box = $("fr"),
      f = box.querySelector("iframe");
    if (!f) return;
    const s = Math.min(1, box.clientWidth / WIDE);
    Object.assign(f.style, { width: `${Math.max(WIDE, box.clientWidth)}px`, height: `${box.clientHeight / s}px`, transform: `scale(${s})` });
  }
  async function preview() {
    const d = site || shown || (sites[0] || {}).domain;
    if (!d) {
      $("fr").innerHTML = empty("Add a site to see its report here", `<a class="pill" href="${all("setup/")}">Add sites</a>`);
      return;
    }
    shown = d;
    try {
      const r = await api(`s/${d}/share/preview/`, { body: { params: "", options: {} } });
      if (shown !== d) return;
      $("fr").innerHTML = '<iframe title="What your client sees"></iframe>';
      const f = $("fr").firstChild;
      f.onload = dress;
      f.src = r.url;
      fit();
    } catch (e) {
      K.failed($("fr"), e, preview);
    }
  }

  function paint() {
    const locked = site && !own;
    $("hold").innerHTML = `<form id="f">${card(
      "",
      (sites.length > 1
        ? line(
            "For",
            `<select class="in" id="d-site"><option value="">All sites</option>${sites
              .map((s) => `<option value="${esc(s.domain)}"${s.domain === site ? " selected" : ""}>${esc(K.nm(s.domain))}${s.own ? ", own design" : ""}</option>`)
              .join("")}</select>`,
            "",
            "d-site",
          )
        : "") +
        (site ? line("Design", '<div id="d-own" role="group" aria-label="Design"></div>') : "") +
        `<fieldset${locked ? " disabled" : ""}>` +
        line("Use my design", "", `<input type="checkbox" role="switch" class="swt" id="d-on"${D.on ? " checked" : ""}>`, "d-on") +
        `<div class="cn hi"><div>Logo</div><div><div class="logo" id="logo"><span></span><div class="bs"><button class="pill" type="button" id="lo-up">Upload</button><button class="pill" type="button" id="lo-no" hidden>Remove</button></div><input type="file" id="lo-f" accept="image/png,image/jpeg,image/webp,image/svg+xml" aria-label="Logo" hidden></div><p class="hint" id="lo-w"></p></div></div>` +
        line("Name", `<input class="in" id="d-name" maxlength="60" autocomplete="organization" placeholder="Your company" value="${esc(D.name)}">`, "", "d-name") +
        `<div class="cn hi"><label for="d-hex">Colour</label><div><div class="co0"><input type="color" id="d-pick" aria-label="Pick a colour" value="${esc(D.color.toLowerCase())}"><input class="in" id="d-hex" maxlength="7" spellcheck="false" autocomplete="off" value="${esc(D.color)}"></div><div class="dots" id="dots">${DOTS.map(
          (c) => `<button type="button" style="--c:${c}" data-c="${c}" aria-label="${c}" aria-pressed="${c === D.color}"></button>`,
        ).join("")}</div><p class="hint" id="co-w"></p></div></div>` +
        line("Last line", `<input class="in" id="d-foot" maxlength="160" placeholder="hello@yourcompany.com" value="${esc(D.footer)}">`, "", "d-foot") +
        "</fieldset>",
    )}</form><section class="card pv"><div class="ch"><h3>What your client sees</h3><span class="sp"></span></div><div class="fr" id="fr"></div></section>`;
    logoBox();
    if ($("d-site"))
      $("d-site").onchange = (e) => {
        e.stopPropagation();
        set({ s: e.target.value || null });
      };
    if (site)
      seg(
        $("d-own"),
        [
          ["", "Same as all sites"],
          ["own", "Its own"],
        ],
        own ? "own" : "",
        (k) => {
          D = Object.assign({}, k ? read() : usual);
          own = !!k;
          paint();
          changed();
        },
      );
    $("lo-up").onclick = () => $("lo-f").click();
    $("lo-f").onchange = (e) => {
      e.stopPropagation();
      take(e.target.files[0]);
      e.target.value = "";
    };
    $("lo-no").onclick = () => {
      D.logo = null;
      logoBox();
      changed();
    };
    ["dragover", "dragleave", "drop"].forEach((k) =>
      $("logo").addEventListener(k, (e) => {
        e.preventDefault();
        $("logo").classList.toggle("over", k === "dragover");
        if (k === "drop" && !locked) take(e.dataTransfer.files[0]);
      }),
    );
    $("d-pick").oninput = (e) => {
      $("d-hex").value = e.target.value.toUpperCase();
      colors();
    };
    $("d-hex").oninput = colors;
    $("dots").onclick = (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      $("d-hex").value = b.dataset.c;
      colors();
      changed();
    };
    ["input", "change"].forEach((k) => $("f").addEventListener(k, dress));
    colors();
    preview();
  }
  const save = async (v) => {
    if (site && !v.own) await api(addr(), { method: "DELETE" });
    else {
      const b = { on: v.on, name: v.name, color: v.color, footer: v.footer };
      if (v.logo !== saved.logo) b.logo = v.logo;
      await api(addr(), { method: "PUT", body: b });
    }
    toast("Saved");
    load();
  };
  let saved = {};
  async function load() {
    const [u, one] = await Promise.all([api("report-design/"), site ? api(addr()) : null]);
    sites = u.sites;
    usual = one ? one.usual : u.design;
    D = (one || u).design;
    own = one ? one.own : true;
    vars = D.vars;
    // survives a repaint of the form
    $("bd").innerHTML = '<div class="full rd" id="hold"></div>';
    paint();
    saved = read();
    track($("hold"), read, save);
  }
  const open = () => {
    site = qs.get("s") || "";
    wait(6);
    return load().catch((e) => fail(e, open));
  };
  K.on(open);
  K.resize(fit);
  open();
})();
