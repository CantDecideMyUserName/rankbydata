// what the client sees, beside the choices
(function () {
  const { $, go, seg } = K,
    WIDE = 1280,
    EMPTY = {
      clusters: ["No topics yet", "topics/"],
      groups: ["", ""],
      branded: ["No brand words yet", "settings/brand/"],
      tracked: ["No tracked keywords yet", "keywords/"],
    };
  K.clientView = (ask, wide = WIDE) => {
    let size = "wide",
      shot = 0,
      timer;
    const files = () => [...document.querySelectorAll(".sh0 [data-file]")];
    function fit() {
      const box = $("fr"),
        f = box.querySelector("iframe");
      box.classList.toggle("ph", size === "phone");
      if (!f) return;
      const w = box.clientWidth,
        s = size === "phone" ? 1 : Math.min(1, w / wide);
      f.style.width = `${size === "phone" ? w : Math.max(wide, w)}px`;
      f.style.height = `${box.clientHeight / s}px`;
      f.style.transform = `scale(${s})`;
    }
    async function preview() {
      const me = ++shot;
      let r;
      try {
        r = await ask();
      } catch (e) {
        if (me !== shot) return;
        K.failed($("fr"), e, preview);
        if ($("big")) $("big").hidden = true;
        files().forEach((a) => (a.hidden = true));
        return;
      }
      if (me !== shot || !r) return;
      K.note(r);
      if (r.url) {
        $("big").href = r.url;
        $("big").hidden = false;
      }
      files().forEach((a) => {
        a.href = `${r.url}report.${a.dataset.file}`;
        a.hidden = false;
      });
      let f = $("fr").querySelector("iframe");
      if (!f) {
        $("fr").innerHTML = '<iframe title="What your client sees"></iframe>';
        f = $("fr").firstChild;
        fit();
      }
      if (r.html) {
        f.setAttribute("sandbox", "");
        f.srcdoc = r.html;
        return;
      }
      // same address, so force a reload
      f.src = `${r.url}?n=${me}`;
    }
    const soon = () => {
      clearTimeout(timer);
      timer = setTimeout(preview, 350);
    };
    const device = () =>
      seg(
        $("dev"),
        [
          ["wide", "Computer"],
          ["phone", "Phone"],
        ],
        size,
        (k) => {
          size = k;
          device();
          fit();
        },
      );
    device();
    K.resize(fit);
    return { preview, soon };
  };
  K.clientView.swt = (id, label, on, hint, off) =>
    `<div class="row${off ? " off" : ""}"><label for="s-${id}">${label}${hint ? `<span class="s">${hint}</span>` : ""}</label><input type="checkbox" role="switch" class="swt" id="s-${id}" data-k="${id}"${on ? " checked" : ""}${off ? " disabled" : ""}></div>`;
  K.clientView.hint = (c) =>
    !c.ready && EMPTY[c.id][0]
      ? `${EMPTY[c.id][0]}. <a class="lk at0" href="${go(EMPTY[c.id][1])}">Add</a>`
      : c.auto
        ? "The folders of the site"
        : "";
})();
