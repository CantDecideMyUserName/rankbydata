// shared by settings, account and share
(function () {
  const { $, day, esc, ico, dialog, toast, skel, empty, menu, num, path, sapi, site, table, tools } = K;
  const bad = (e) => toast(e.message, 1);
  const date = (iso) =>
      iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "-",
    when = (iso) =>
      iso ? `${date(iso)}, ${new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : "-",
    count = (n, one, many) => `${K.num(n)} ${n === 1 ? one : many || `${one}s`}`;
  const card = (title, body, more, cls) =>
    `<section class="card ${cls || "full"}">${
      title ? `<div class="ch"><h3>${title}</h3>${more || ""}</div>` : ""
    }${body}</section>`;
  const line = (label, content, end, id) =>
    `<div class="cn">${id ? `<label for="${id}">` : "<div>"}${label}${id ? "</label>" : "</div>"}<div>${content}</div>${
      end ? `<div class="e">${end}</div>` : ""
    }</div>`;
  const link = (text, href, more) => `<a class="lk in0" href="${href}"${more || ""}>${text}</a>`;
  const wait = (n) => ($("bd").innerHTML = card("", skel(n || 5)));
  const fail = (e, again) => {
    $("bd").innerHTML = card("", empty(esc(e.message), '<button class="pill" type="button" id="again">Try again</button>'));
    $("again").onclick = again;
  };
  // errors stay inside the open dialog
  const form = (title, body, yes, act, o) => {
    o = o || {};
    const d = dialog(
        "form",
        `sm${o.wide ? " w" : ""}`,
        `<form class="fm" autocomplete="off"><h3>${title}</h3>${body}<div class="er" role="alert"></div><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="${
          o.dark ? "dk" : "go"
        }">${yes}</button></div></form>`,
      ),
      f = d.querySelector("form"),
      b = f.querySelector(".end > :last-child");
    f.onsubmit = async (e) => {
      e.preventDefault();
      b.disabled = true;
      f.querySelector(".er").textContent = "";
      try {
        await act(f, d);
      } catch (x) {
        if (f.isConnected) f.querySelector(".er").textContent = x.message;
      }
      b.disabled = false;
    };
    f.addEventListener("input", () => (f.querySelector(".er").textContent = ""));
    return f;
  };
  const covers = (p) => (p.type === "domain" ? "The whole domain" : p.type === "profile" ? "Social profile" : "Only this address");
  const sure = (title, text, yes, act) =>
    form(title, text ? `<div class="muted">${text}</div>` : "", yes, act, { dark: 1 });
  const copy = (el) =>
    el.querySelectorAll("[data-copy]").forEach(
      (b) =>
        (b.onclick = async () => {
          try {
            await navigator.clipboard.writeText($(b.dataset.copy).textContent);
            toast("Copied");
          } catch (e) {
            toast("Could not copy", 1);
          }
        }),
    );
  const code = (id, text) =>
    `<div class="cd"><code id="${id}">${esc(text)}</code><button class="pill" type="button" data-copy="${id}">${ico(
      "copy",
    )}Copy</button></div>`;
  const manage = (el, who, items, pick) => {
    menu(el, "settings", "Manage", items, "", pick);
    el.classList.add("mg");
    el.querySelector(".pop").classList.add("r");
    el.querySelector("summary").setAttribute("aria-label", `Manage ${who}`);
  };
  // green button follows the form
  const track = (el, read, save) => {
    let was = JSON.stringify(read());
    const cta = $("cta"),
      look = () => (cta.disabled = JSON.stringify(read()) === was);
    el.addEventListener("input", look);
    el.addEventListener("change", look);
    el.addEventListener("submit", (e) => {
      e.preventDefault();
      if (!cta.disabled) cta.click();
    });
    cta.onclick = async () => {
      if (el.reportValidity && !el.reportValidity()) return;
      cta.disabled = true;
      try {
        await save(read());
        was = JSON.stringify(read());
      } catch (e) {
        bad(e);
      }
      look();
    };
    look();
    addEventListener("beforeunload", (e) => cta.disabled || e.preventDefault());
    return look;
  };
  // sitemaps, on Indexing and Settings
  const mapDay = (iso) => {
    if (!iso) return "Not yet";
    const d = new Date(iso);
    return day(d.toLocaleDateString("sv-SE"), d.getFullYear() !== new Date().getFullYear());
  };
  const send = (p, method, body) => sapi(`indexing/sitemaps/${p}`, {}, { method, body, state: false });
  const maps = (el, r, again) => {
    const custom = (s) => s.origin === "custom",
      // your own ones win
      shut = (s) => r.mode === "custom" && !custom(s),
      idle = (s) => !s.selected || shut(s);
    el.querySelector(".bd").innerHTML = r.items.length
      ? `<div class="tw open">${table(
          [["Sitemap"], ["Found in", "l hs"], ["Last read", "l hs"], ["Pages"], ["Use"], ['<span class="sr">Actions</span>', "ac0"]],
          r.items.map((s, i) => [
            `<span class="t" title="${esc(s.url)}" style="display:block">${esc(path(s.url))}</span>${
              s.last_error
                ? `<span class="muted">${esc(s.last_error.replace(/\s*[\u2013\u2014]\s*/g, ", "))}</span>`
                : idle(s)
                  ? '<span class="muted">Not used</span>'
                  : ""
            }`,
            custom(s) ? "Added by you" : esc(s.origin_label),
            mapDay(s.last_fetched),
            s.url_count == null ? "-" : num(s.url_count),
            `<span class="rt"><input type="checkbox" role="switch" class="swt" data-u="${i}" aria-label="Use ${esc(path(s.url))}"${idle(s) ? "" : " checked"}${shut(s) ? " disabled" : ""}></span>`,
            `<details class="dd" data-m="${i}"><summary class="ib" aria-label="Actions for ${esc(path(s.url))}" data-tip="Actions">${ico("more")}</summary><div class="pop r"><a class="o" href="${esc(s.url)}" target="_blank" rel="noopener">Open it</a>${
              custom(s) ? `<button class="o" type="button" data-x="${i}">Remove</button>` : ""
            }</div></details>`,
          ]),
        ).replace('class="tb"', 'class="tb sm1"')}</div>`
      : empty("<b>No sitemaps found yet</b>Add the address of yours.");
    el.querySelectorAll("[data-u]").forEach(
      (b) =>
        (b.onchange = () =>
          send(`${r.items[b.dataset.u].id}/`, "PATCH", { selected: b.checked }).then(
            () => {
              toast(b.checked ? "Used from the next check" : "Not used from the next check");
              again();
            },
            (e) => {
              b.checked = !b.checked;
              bad(e);
            },
          )),
    );
    el.querySelectorAll("[data-x]").forEach(
      (b) =>
        (b.onclick = () =>
          send(`${r.items[b.dataset.x].id}/`, "DELETE").then(() => {
            toast("Removed");
            again();
          }, bad)),
    );
    el.querySelector(".ct").textContent = r.items.length ? count(r.items.length, "sitemap") : "";
    tools(
      el,
      "Sitemaps",
      r.items.length
        ? () =>
            K.save(
              `${site}-sitemaps.csv`,
              [["sitemap", "pages", "last read", "found in", "used", "error"]].concat(
                r.items.map((s) => [
                  s.url,
                  s.url_count,
                  s.last_fetched ? new Date(s.last_fetched).toLocaleDateString("sv-SE") : "",
                  s.origin_label,
                  idle(s) ? "no" : "yes",
                  s.last_error,
                ]),
              ),
            )
        : null,
    );
  };
  const addMaps = (done) => {
    const q = form(
        "Add sitemaps",
        `<label>One address on each line<textarea class="in" name="urls" rows="4" required spellcheck="false" placeholder="https://${esc(site)}/sitemap.xml"></textarea></label><div class="muted">Once you add your own, only those are used.</div><div id="x-res" class="form0"></div>`,
        "Add",
        async (x, d) => {
          await send("", "POST", { urls: urls(x) }).catch((e) => {
            // says which ones failed
            if (e.status === 400) check();
            throw e;
          });
          d.close();
          toast("Added. They are read at the next check");
          done();
        },
      ),
      urls = (x) => x.urls.value.split(/[\s,]+/).filter(Boolean);
    q.querySelector(".end").insertAdjacentHTML("afterbegin", '<button type="button" class="pill" id="x-chk">Check</button><span class="sp"></span>');
    async function check() {
      $("x-res").innerHTML = '<span class="muted">Checking</span>';
      try {
        const z = await send("validate/", "POST", { urls: urls(q) });
        $("x-res").innerHTML = z.results
          .map(
            (r) =>
              `<div style="overflow-wrap:anywhere"><span class="lb s ${r.ok ? "p" : "w"}">${r.ok ? count(r.count, r.is_index ? "sitemap" : "page") : "Problem"}</span> ${esc(r.url)}${r.ok ? "" : `<div class="muted">${esc(r.error)}</div>`}</div>`,
          )
          .join("");
      } catch (e) {
        $("x-res").innerHTML = "";
        bad(e);
      }
    }
    $("x-chk").onclick = () => q.reportValidity() && check();
    q.urls.focus();
  };
  const now = document.querySelector(".sn [aria-current]");
  if (now) now.parentNode.scrollLeft = now.previousElementSibling ? now.offsetLeft - now.parentNode.offsetLeft - 60 : 0;
  K.form = { bad, covers, date, when, count, card, line, link, wait, fail, form, sure, copy, code, manage, track, maps, addMaps };
})();
