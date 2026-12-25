import { HOME, address, call, inApp, open, siteList } from "./api.js";
import { chart } from "./chart.js";
import { el, pick } from "./dom.js";
import { METRICS, day, delta, moved, today } from "./format.js";
import { icon } from "./icons.js";
import { headers } from "./key.js";
import { pageOf, siteOf } from "./sites.js";

const $ = (id) => document.getElementById(id);
const main = $("main"), foot = $("foot");
const RANGES = [["7d", "7 days"], ["28d", "28 days"], ["3m", "3 months"]];
const QUERIES = [["top", "Top"], ["growing", "Growing"], ["falling", "Falling"]];
const NO_QUERIES = { top: "No queries for this time.", growing: "No query gained clicks.", falling: "No query lost clicks." };
const view = { scope: "page", range: "28d", metric: "clicks", queries: "top" };
const kept = new Map();
let page, site, turn = 0;

const button = (cls, text, onclick, name) => el("button", { className: cls, type: "button", onclick }, name && icon(name), text);
const settings = () => chrome.runtime.openOptionsPage();
const remember = () => chrome.storage.local.set({ view: { range: view.range, metric: view.metric } });
const pathOf = (url) => {
  const u = new URL(url);
  const text = u.pathname + u.search;
  try {
    return decodeURI(text);
  } catch {
    return text;
  }
};

function head(name) {
  const gear = el("button", { className: "ib", type: "button", title: "Settings", ariaLabel: "Settings", onclick: settings }, icon("settings"));
  $("top").replaceChildren(el("div", { className: "bar" }, el("img", { src: "icons/logo.svg", alt: "" }), el("strong", { className: "t" }, name), gear));
}

function screen(title, text, ...buttons) {
  foot.hidden = true;
  main.replaceChildren(el("div", { className: "one" }, el("h1", {}, title), text && el("p", {}, text), ...buttons));
}

async function failed(e) {
  if (e.code === "no_key") {
    return screen("Connect Rank by Data", "Add a key from your account to see the numbers of the page you are on.", button("go", "Add your key", settings, "key"));
  }
  if (e.code === "key") return screen("This key does not work any more", "Make a new key in your account and paste it here.", button("go", "Change the key", settings, "key"));
  if (e.code === "not_found") {
    await chrome.storage.local.remove("list");
    return screen(`${site?.domain || "This site"} is not in your Rank by Data`);
  }
  const own = e.code === "offline" && (await address()) !== HOME;
  const hint = own ? `If you run it yourself, add this extension to EXTENSION_IDS there: ${chrome.runtime.id}` : "";
  screen(e.message || "That did not work.", hint, button("pill", "Try again", start));
}

function numbers(d) {
  const n = d.numbers;
  if (n.empty) return [el("p", { className: "none" }, n.empty)];
  const cells = el("div", { className: "kp" });
  const spot = el("div");
  const draw = () => {
    for (const c of cells.children) c.ariaPressed = String(c.value === view.metric);
    spot.replaceChildren(chart(n, view.metric));
  };
  for (const [key, m] of Object.entries(METRICS)) {
    const { now, before } = n.totals[key];
    cells.append(el("button", { type: "button", value: key, className: `c-${key}`, title: m.full(now), onclick: () => ((view.metric = key), remember(), draw()) },
      el("span", { className: "l" }, icon(key), m.label), el("strong", {}, m.show(now)), n.comparable ? delta(now, before, m.kind) : null));
  }
  if (!n.totals.impressions.now && !n.totals.impressions.before) {
    return [cells, el("p", { className: "none top" }, d.page ? "Google did not show this page in this time." : "No numbers for this time yet.")];
  }
  draw();
  return [cells, spot];
}

function queries(d) {
  const list = el("div", { className: "q" });
  const draw = () => {
    const rows = d.queries[view.queries];
    if (!rows.length) return list.replaceChildren(el("p", { className: "none" }, NO_QUERIES[view.queries]));
    const size = (r) => (view.queries === "top" ? r.clicks : Math.abs(r.change || 0));
    const most = Math.max(...rows.map(size), 1);
    list.replaceChildren(el("div", { className: "th" }, el("span"), el("span", {}, "Clicks"), el("span", {}, "Change"), el("span", {}, "Position")));
    for (const r of rows) {
      const bar = el("i");
      bar.style.width = `${(100 * size(r)) / most}%`;
      list.append(el("div", {}, el("span", { className: "n", title: r.query }, bar, el("b", { className: "t" }, r.query)),
        el("span", {}, METRICS.clicks.show(r.clicks)), el("span", {}, d.numbers.comparable ? moved(r.change) : "-"),
        el("span", {}, METRICS.position.show(r.position))));
    }
  };
  draw();
  const tabs = pick("Queries", QUERIES, view.queries, (v) => ((view.queries = v), draw()));
  return el("section", {}, el("div", { className: "hd" }, el("h2", {}, "Queries"), tabs), list);
}

const go = (text, link) => el("a", { href: "#", onclick: async (e) => (e.preventDefault(), open(await inApp(link))) }, text);

function state(d) {
  const i = d.index, c = d.changes;
  let title, text;
  if (i.off) [title, text] = ["Indexing is not checked for this site", go("Turn it on", d.links.indexing)];
  else if (!d.page) {
    title = i.checked ? `${i.indexed.toLocaleString("en-GB")} of ${i.checked.toLocaleString("en-GB")} checked pages are on Google` : "No page is checked on Google yet";
    text = go("See all pages", d.links.indexing);
  } else if (!i.status) [title, text] = ["Not in the sitemaps you check", go("Pick sitemaps", d.links.indexing)];
  else {
    title = i.status === "indexed" ? "On Google" : i.status === "pending" ? "Not checked on Google yet" : "Not on Google";
    const crawled = i.crawled && `Google visited ${day(i.crawled)}`;
    text = [i.status !== "indexed" && i.says, crawled, i.checked && `Checked ${day(i.checked)}`].filter(Boolean).join(". ");
  }
  const changed = c.last
    ? [el("b", {}, c.last.text), el("p", {}, d.page ? "Last page change" : pathOf(c.last.url))]
    : c.watched ? [el("b", {}, d.page ? "No change on this page yet" : "No page changes yet")]
    : [el("b", {}, d.page ? "Changes on this page are not recorded" : "Page changes are not recorded"), el("p", {}, go("Watch my site", d.links.changes))];
  return el("section", {},
    el("div", { className: "rw" }, Object.assign(icon("indexing"), { className: "i ix" }), el("div", {}, el("b", {}, title), text && el("p", {}, text))),
    el("div", { className: "rw" }, Object.assign(icon("edit"), { className: "i ch" }), el("div", {}, changed), c.last && el("time", {}, day(c.last.at))));
}

const noteRow = (n) => el("div", { className: "rw" }, el("div", {}, el("b", {}, n.title), el("p", {}, n.text ? `${n.on}. ${n.text}` : n.on)), el("time", {}, day(n.date)));

function notes(d) {
  const rows = el("div"), form = el("div");
  const draw = () => {
    if (d.notes.length) rows.replaceChildren(...d.notes.map(noteRow));
    else rows.replaceChildren(el("p", { className: "none" }, "No notes yet. Add one when you change something."));
  };
  draw();
  const box = el("section", {}, el("div", { className: "hd" }, el("h2", {}, "Notes"), go("See all", d.links.notes)), form, rows);
  const show = () => {
    if (!d.can_note) {
      form.replaceChildren(el("div", { className: "only" }, el("p", {}, "This key can only read. Use a key that can read and change to add notes."), button("pill", "Change the key", settings, "key")));
      return box.scrollIntoView();
    }
    if (form.firstChild) return form.querySelector("input").focus();
    const title = el("input", { className: "in", maxLength: 200, required: true, placeholder: "What changed?", ariaLabel: "Title" });
    const date = el("input", { className: "in", type: "date", value: today(), max: today(), required: true, ariaLabel: "Date" });
    const text = el("textarea", { className: "in", maxLength: 2000, placeholder: "Details, if you want", ariaLabel: "Details" });
    const say = el("span", { className: "t muted" }, d.page ? "For this page" : "For the whole site");
    const save = el("button", { className: "go", type: "submit" }, "Save note");
    const onsubmit = async (e) => {
      e.preventDefault();
      save.disabled = true;
      try {
        const made = await call("notes", { body: { site: d.site, page: d.page, title: title.value, date: date.value, text: text.value } });
        d.notes = [made.note, ...d.notes].sort((a, b) => b.date.localeCompare(a.date)).slice(0, 5);
        kept.clear();
        form.replaceChildren();
        draw();
      } catch (err) {
        say.className = "";
        say.textContent = err.message;
        save.disabled = false;
      }
    };
    form.replaceChildren(el("form", { className: "nt", onsubmit }, el("div", { className: "two" }, title, date), text,
      el("div", { className: "ft" }, say, button("pill", "Cancel", () => form.replaceChildren()), save)));
    box.scrollIntoView();
    title.focus({ preventScroll: true });
  };
  return { box, show };
}

function draw(d) {
  const n = d.numbers;
  const where = d.page ? pathOf(d.page) : d.site;
  $("where").replaceChildren(el("span", { className: "t", title: d.page || d.site }, where), el("span", {}, n.range ? `${day(n.range.start)} to ${day(n.range.end)}` : ""));
  const list = notes(d);
  main.replaceChildren(...numbers(d), n.empty ? "" : queries(d), state(d), list.box);
  main.scrollTop = 0;
  foot.replaceChildren(button("go", "Open in Rank by Data", async () => open(await inApp(d.links.open)), "external"), button("pill", "Add note", list.show, "note"));
  foot.hidden = false;
}

async function load() {
  const mine = ++turn;
  const name = `${view.scope} ${view.range}`;
  if (!kept.has(name)) {
    foot.hidden = true;
    main.replaceChildren(el("div", { className: "wait" }, ...[1, 2, 3].map(() => el("div", { className: "sk" }))));
    try {
      const params = { site: site.domain, range: view.range, page: view.scope === "page" ? page.href : "" };
      kept.set(name, await call("summary", { params }));
    } catch (e) {
      if (mine === turn) await failed(e);
      return;
    }
  }
  if (mine === turn) draw(kept.get(name));
}

async function start() {
  head("Rank by Data");
  kept.clear();
  try {
    if (!(await headers())) return failed({ code: "no_key" });
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    page = pageOf(tab?.url);
    const openApp = button("go", "Open Rank by Data", async () => open(await address()), "external");
    if (!page) return screen("Open a page of your site", "Then click the icon again.", openApp);
    // compared here, not on the server
    site = siteOf(page, (await siteList()).sites) || siteOf(page, (await siteList(true)).sites);
    if (!site) return screen(`${page.hostname} is not in your Rank by Data`, "", button("go", "Add a site", async () => open(`${await address()}/setup/`), "plus"));
  } catch (e) {
    return failed(e);
  }
  head(site.domain);
  $("top").append(
    el("div", { className: "pickers" },
      pick("Show", [["page", "This page"], ["site", "Whole site"]], view.scope, (v) => ((view.scope = v), load())),
      pick("Time", RANGES, view.range, (v) => ((view.range = v), remember(), load()))),
    el("div", { className: "where", id: "where" }, el("span", { className: "t" }, pathOf(page)), el("span")));
  await load();
}

// low screens cut the popup
document.body.style.maxHeight = `${Math.min(600, screen.availHeight - 140)}px`;
const saved = (await chrome.storage.local.get("view")).view || {};
if (RANGES.some(([r]) => r === saved.range)) view.range = saved.range;
if (saved.metric in METRICS) view.metric = saved.metric;
await start();
