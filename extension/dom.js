export function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k in node) node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...kids.flat().filter((k) => k != null && k !== false));
  return node;
}

export function svg(tag, props = {}, ...kids) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) node.setAttribute(k, v);
  node.append(...kids.flat().filter(Boolean));
  return node;
}

export function pick(label, options, now, onPick) {
  const box = el("div", { className: "seg", role: "group", ariaLabel: label });
  const draw = (at) => {
    for (const b of box.children) b.ariaPressed = String(b.value === at);
  };
  for (const [value, text] of options) {
    box.append(el("button", { type: "button", value, onclick: () => (draw(value), onPick(value)) }, text));
  }
  draw(now);
  return box;
}
