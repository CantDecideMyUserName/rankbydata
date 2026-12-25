import { el } from "./dom.js";

const LOOKS_RIGHT = /^rtk_[\w-]{20,120}$/;

export async function headers() {
  const { key } = await chrome.storage.local.get("key");
  return key ? { Authorization: `Bearer ${key}` } : null;
}

// gives back an undo
export async function save(key) {
  const { key: old } = await chrome.storage.local.get("key");
  await chrome.storage.local.set({ key });
  return () => (old ? chrome.storage.local.set({ key: old }) : forget());
}

export const forget = () => chrome.storage.local.remove("key");

// one form row, returns its reader
export function ask(saved, keysPage) {
  const input = el("input", {
    className: "in", id: "key", type: "password", autocomplete: "off", spellcheck: false,
    placeholder: saved ? "Saved. Paste a new one to change it" : "rtk_",
  });
  const link = el("a", { href: "#", onclick: (e) => (e.preventDefault(), keysPage()) }, "Open my keys");
  const row = el("div", { className: "fr" },
    el("label", { htmlFor: "key" }, "Key"),
    input,
    el("p", { className: "hint" }, "Make a key in your account and paste it here. Pick Read and change to add notes from Chrome. ", link),
  );
  const read = () => {
    const key = input.value.trim();
    if (!key && saved) return null;
    if (!LOOKS_RIGHT.test(key)) throw new Error("Paste the whole key. It starts with rtk_.");
    return key;
  };
  return { row, read };
}
