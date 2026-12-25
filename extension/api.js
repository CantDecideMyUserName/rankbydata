import { headers } from "./key.js";

export const HOME = "http://127.0.0.1:8000";
const FRESH = 24 * 3600e3;
const RECHECK = 60e3;

export class Problem extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

export async function address() {
  return (await chrome.storage.local.get({ address: HOME })).address;
}

export function cleanAddress(raw) {
  let url;
  try {
    url = new URL(raw.trim());
  } catch {
    throw new Error("Type the full address, like https://rank.example.com/dashboard.");
  }
  const local = ["localhost", "127.0.0.1"].includes(url.hostname);
  if (url.protocol !== "https:" && !(local && url.protocol === "http:")) throw new Error("The address must start with https://.");
  return url.origin + url.pathname.replace(/\/+$/, "");
}

export async function call(path, { params, body } = {}) {
  const key = await headers();
  if (!key) throw new Problem("no_key", "Add your key to start.");
  const base = await address();
  const url = new URL(`${base}/api/extension/${path}/`);
  for (const [k, v] of Object.entries(params || {})) if (v) url.searchParams.set(k, v);
  let res, data;
  try {
    res = await fetch(url, {
      method: body ? "POST" : "GET",
      headers: body ? { ...key, "Content-Type": "application/json" } : key,
      body: body && JSON.stringify(body),
      credentials: "omit",
      cache: "no-store",
      // the key stays here
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal: AbortSignal.timeout(25e3),
    });
    data = await res.json();
  } catch (e) {
    if (e.name === "TimeoutError") throw new Problem("slow", "Rank by Data took too long. Try again.");
    throw new Problem("offline", `No answer from ${new URL(base).host}.`);
  }
  if (!data.ok) throw new Problem(data.error?.code || "failed", data.error?.message || "That did not work. Try again.");
  return data;
}

export async function siteList(newest = false) {
  const { list } = await chrome.storage.local.get("list");
  const age = list ? Date.now() - list.at : Infinity;
  if (age < (newest ? RECHECK : FRESH)) return list;
  const got = await call("sites");
  const next = { at: Date.now(), sites: got.sites, can_write: got.can_write };
  await chrome.storage.local.set({ list: next });
  return next;
}

export async function inApp(link) {
  const base = await address();
  const url = new URL(link, base);
  return url.origin === new URL(base).origin ? url.href : base;
}

export const open = (url) => chrome.tabs.create({ url });
