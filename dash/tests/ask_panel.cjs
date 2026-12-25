const { chromium } = require(process.env.PLAYWRIGHT);
const [, , root, cookie, shots] = process.argv;
const seen = {},
  log = [];
(async () => {
  const b = await chromium.launch({ channel: "chrome", headless: true }),
    c = await b.newContext({ viewport: { width: 1440, height: 900 } });
  await c.addCookies([{ name: "rbd_sessionid", value: cookie, url: `${root}/` }]);
  const p = await c.newPage(),
    errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("console", (m) => m.type() === "error" && log.push(m.text()));
  p.on("response", (r) => r.status() > 399 && log.push(`${r.status()} ${r.url()}`));
  p.on("dialog", (d) => (errors.push(`dialog ${d.message()}`), d.dismiss()));
  p.setDefaultTimeout(30000);
  const text = (s) => p.textContent(s),
    shown = (s) => p.isVisible(s),
    ask = async (q) => (await p.fill("#a-q", q), await p.press("#a-q", "Enter")),
    done = () => p.waitForSelector('#a-log[aria-busy="false"]'),
    fake = async (to) => (await c.request.get(`${root}/api/fake/?to=${encodeURIComponent(JSON.stringify(to))}`)).json(),
    snap = (n) => shots && p.screenshot({ path: `${shots}/ask-${n}.png` });
  const open = async (path) => {
    await p.goto(`${root}/${path}`);
    await p.click("[data-ask]");
    await p.waitForSelector("#a-form:not([hidden])");
  };

  await open("mine.example/today/");
  seen.ideas = await p.locator("[data-idea]").count();
  seen.consent = await text("#a-note");
  seen.privacy = await p.getAttribute("#a-note a", "href");
  await ask("first question");
  seen.before_agree = (await fake({})).asked.length;
  seen.focus = await p.evaluate(() => document.activeElement.id);
  await snap("consent");
  await p.click("#a-yes");
  await p.waitForSelector(".from");
  await done();
  await p.waitForFunction(() => /8 free/.test(document.querySelector("#a-foot").textContent));
  seen.after_agree = (await fake({})).asked;
  seen.left = await text("#a-foot");
  seen.key_link = await p.getAttribute("#a-foot a", "href");
  seen.box = await p.inputValue("#a-q");
  seen.answer = await p.innerHTML(".ai");
  seen.links = await p.$$eval(".ai a", (a) => a.map((x) => x.getAttribute("href")));
  seen.images = await p.locator(".ai img").count();
  await snap("answer");

  await ask("second question");
  await p.waitForFunction(() => document.querySelectorAll(".from").length === 2);
  seen.history = (await fake({})).asked[1].history.map((h) => h.role + ":" + h.text.slice(0, 14));

  await ask("slow");
  await p.waitForFunction(() => /part 3/.test(document.querySelector(".ai:last-child").textContent));
  seen.while = await text("#a-go");
  await snap("streaming");
  await p.click("#a-go");
  await done();
  seen.stopped = await text(".ai:last-child");
  seen.button = await text("#a-go");

  await ask("cut");
  await done();
  seen.cut = await text(".ai:last-child .warn");

  await p.click("#ask [data-close]");
  await p.click("[data-ask]");
  seen.kept = await p.locator(".me").count();

  await fake({ free: { limit: 9, used: 9, left: 0, provider: "lab", agreed: true } });
  await ask("one more");
  await p.waitForSelector("#a-note a.go");
  seen.used = await text("#a-note");
  seen.typed = await p.inputValue("#a-q");
  seen.no_button = !(await shown("#a-go"));
  await snap("used");
  await p.reload();
  await p.click("[data-ask]");
  await p.waitForSelector("#a-form:not([hidden])");
  seen.typed_after_reload = await p.inputValue("#a-q");

  await fake({ key: { provider: "own", model: "m1", hint: "ends 4f2a", added: "2026-12-01", last_error: "" } });
  await open("mine.example/today/");
  seen.own = await text("#a-foot");
  seen.own_note = await shown("#a-note");
  await ask("badkey");
  await p.waitForSelector(".ai .warn");
  seen.bad_key = await text(".ai .warn");
  seen.bad_key_link = await p.getAttribute(".ai .warn a", "href");
  await snap("own");

  await fake({ key: null, free: null });
  await open("mine.example/today/");
  seen.none = await text("#a-note");

  await fake({ free: { limit: 9, used: 0, left: 9, provider: "lab", agreed: true }, asked: [] });
  await open("sites/");
  await p.waitForSelector("#a-site option", { state: "attached" });
  await p.selectOption("#a-site", "other.example");
  await ask("about the other one");
  await p.waitForSelector(".from");
  seen.other = (await fake({})).asked.map((a) => a.domain);
  await p.setViewportSize({ width: 375, height: 844 });
  seen.overflow = await p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  await snap("phone");

  seen.errors = errors;
  await b.close();
  console.log(JSON.stringify(seen));
  process.exit(0);
})().catch((e) => {
  console.log(JSON.stringify({ ...seen, crash: e.message, log }));
  process.exit(1);
});
