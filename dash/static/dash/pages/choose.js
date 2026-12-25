(function () {
  const { esc, ico } = K,
    logos = new URL("../logos/", document.currentScript.src).href,
    FILES = {
      google: "../../accounts/google.svg",
      bing: "../../accounts/bing.svg",
      ...Object.fromEntries(
        "searchconsole ga4 claude openai gemini deepseek openrouter grok mistral kimi qwen zai minimax".split(" ").map((n) => [n, `${n}.svg`]),
      ),
    };
  // no logo file: plain icon
  K.mark = (name, icon) => (FILES[name] ? `<span class="lo" aria-hidden="true"><img src="${logos}${FILES[name]}" alt=""></span>` : ico(icon || "bot"));

  // <option> takes data-logo, data-note, data-last
  K.form.choose = (sel, label) => {
    const box = document.createElement("div");
    box.className = "sel";
    box.innerHTML = `<button class="in" type="button" role="combobox" aria-haspopup="listbox" aria-expanded="false" aria-label="${esc(label)}"></button>`;
    sel.before(box);
    box.prepend(sel);
    sel.classList.remove("in");
    sel.classList.add("sr");
    sel.tabIndex = -1;
    sel.setAttribute("aria-hidden", "true");
    sel.setAttribute("aria-label", label);
    const btn = box.querySelector("button"),
      draw = () => {
        const o = sel.selectedOptions[0];
        btn.innerHTML = `${o ? K.drop.face(o) : '<span class="t"></span>'}${ico("chevronDown")}`;
      };
    let was = false;
    // the press already closed it
    btn.addEventListener("pointerdown", () => (was = K.drop.isOpen()));
    btn.addEventListener("click", () => {
      if (!was) K.drop(sel, btn);
      was = false;
    });
    btn.addEventListener("keydown", (e) => {
      const letter = e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.metaKey && !e.altKey;
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && !letter) return;
      e.preventDefault();
      K.drop(sel, btn, letter ? e.key : "");
    });
    // label moves focus, opens nothing
    [...(sel.labels || [])].forEach((l) =>
      l.addEventListener("click", (e) => {
        if (box.contains(e.target)) return;
        e.preventDefault();
        btn.focus();
      }),
    );
    sel.addEventListener("change", draw);
    draw();
    return draw;
  };
})();
