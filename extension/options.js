import { address, call, cleanAddress, open, siteList } from "./api.js";
import { el } from "./dom.js";
import { icon } from "./icons.js";
import { ask, forget, headers, save } from "./key.js";

const $ = (id) => document.getElementById(id);
let read;

function say(text) {
  $("say").textContent = text;
  $("say").hidden = !text;
}

async function typed() {
  return cleanAddress($("address").value);
}

async function draw() {
  const saved = Boolean(await headers());
  const field = ask(saved, async () => {
    try {
      open(`${await typed()}/account/keys/`);
    } catch (e) {
      say(e.message);
    }
  });
  read = field.read;
  $("how").replaceChildren(field.row);
  $("address").value = await address();
  $("off").hidden = !saved;
  $("sites").hidden = true;
  if (!saved) return;
  try {
    const list = await siteList(true);
    const n = list.sites.length;
    const items = list.sites.map((s) => el("li", {}, icon("sites"), el("span", { className: "t" }, s.domain)));
    $("sites").replaceChildren(
      el("h2", {}, n === 1 ? "1 site connected" : `${n} sites connected`),
      el("p", {}, list.can_write ? "This key can read and add notes." : "This key can read. To add notes, use a key that can read and change."),
      el("ul", { className: "sl" }, items));
    $("sites").hidden = false;
  } catch (e) {
    say(e.message);
  }
}

$("form").onsubmit = async (e) => {
  e.preventDefault();
  say("");
  $("save").disabled = true;
  let undo = () => {};
  const old = await address();
  try {
    const base = await typed();
    const key = read();
    // never send a key elsewhere
    if (base !== old && !key) throw new Error("Paste the key for this address too.");
    if (key) undo = await save(key);
    await chrome.storage.local.set({ address: base });
    await call("sites");
    await chrome.storage.local.remove("list");
    await draw();
    say("Connected. Open a page of your site and click the icon.");
  } catch (err) {
    await undo();
    await chrome.storage.local.set({ address: old });
    say(err.message);
  }
  $("save").disabled = false;
};

$("off").onclick = async () => {
  await forget();
  await chrome.storage.local.remove("list");
  await draw();
  say("Disconnected. The key is gone from Chrome.");
};

await draw();
