const { chromium } = require(process.env.PLAYWRIGHT);
const [, , root, cookie, shots, red, blue] = process.argv;
const seen = {},
  log = [];
(async () => {
  const b = await chromium.launch({ channel: "chrome", headless: true }),
    c = await b.newContext({ viewport: { width: 1440, height: 900 } });
  await c.addCookies([{ name: "rbd_sessionid", value: cookie, url: `${root}/` }]);
  const p = await c.newPage(),
    errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("response", (r) => r.status() > 399 && log.push(`${r.status()} ${r.url()}`));
  p.on("dialog", (d) => (errors.push(`dialog ${d.message()}`), d.dismiss()));
  p.setDefaultTimeout(30000);
  const text = async (s) => (await p.textContent(s)).trim(),
    where = () => p.evaluate(() => decodeURIComponent(location.search)),
    side = (s, q) => `#duo-d [data-side="${s}"] ${q}`,
    names = () => p.locator("#duo b").allTextContents(),
    ready = () => p.waitForFunction(() => document.querySelector("#duo-queries .rw .vv") && !document.querySelector(".old")),
    normal = () =>
      p.waitForFunction(
        () => !document.querySelector("#duo, .old, #b-cmp[hidden]") && document.querySelector("#queries .rw .vv"),
      ),
    state = async () => [await where(), (await p.locator("#duo").count()) > 0, await p.isVisible("#b-cmp")],
    pick = async (s, dim, n) => {
      await p.click(side(s, `[data-dim="${dim}"]`));
      await p.locator(side(s, ".vl button")).nth(n).click();
      await p.waitForSelector(side(s, ".cp"));
    },
    snap = (n) => shots && p.screenshot({ path: `${shots}/compare-${n}.png`, fullPage: true });
  const open = async () => {
    await p.click("#b-f summary");
    seen.entry = await text("[data-two]");
    await p.click("[data-two]");
    await p.waitForSelector("#duo-d[open]");
  };
  const at = `${root}/mine.example/google/`;

  await p.goto(`${at}?f=cluster:${red}`);
  await normal();
  await open();
  seen.first = await p.locator(side("a", ".cp .t")).allTextContents();
  const L = await (async () => {
    await p.click(side("b", '[data-dim="cluster"]'));
    return p.locator(side("b", ".vl button")).allTextContents();
  })();
  const mine = L.indexOf("Red"),
    other = 1 - mine;
  await p.click(side("b", "[data-b]"));
  await pick("b", "cluster", mine);
  seen.same = await text("#duo-d [role=status]");
  seen.same_go = await p.isDisabled("[data-go]");
  await p.click(side("b", "[data-x]"));
  await p.click(side("b", '[data-dim="query"]'));
  await p.click(side("b", '[data-v="regex"]'));
  await p.fill(side("b", "[name=val]"), "(");
  await p.press(side("b", "[name=val]"), "Enter");
  await p.waitForFunction((s) => document.querySelector(s).textContent, side("b", ".bad"));
  seen.regex = await text(side("b", ".bad"));
  seen.regex_other = await text(side("a", ".bad"));
  seen.typed = await p.inputValue(side("b", "[name=val]"));
  await snap("dialog");
  await p.click(side("b", "[data-b]"));
  await pick("b", "cluster", other);
  await p.click("[data-go]");
  await ready();
  seen.address = await where();
  seen.names = await names();
  seen.numbers = await p.evaluate(() =>
    Object.fromEntries(
      [...document.querySelectorAll("#kp .k")].map((k) => [
        k.querySelector(".l").textContent.trim().toLowerCase().split(" ")[0],
        [...k.querySelectorAll("strong, .dl")].map((x) => x.textContent.trim()),
      ]),
    ),
  );
  seen.dashed = await p.locator("#plot .pv").count();
  seen.full = await p.locator("#plot path[stroke][fill=none]:not(.pv)").count();
  seen.cards = await p.evaluate(() => [...document.querySelectorAll(".wrap > *")].filter((x) => x.offsetHeight).map((x) => x.id));
  seen.dates_compare = await p.isVisible("#b-cmp");
  const rows = () =>
    p.$$eval("#duo-queries .rw", (R) => R.map((r) => [r.querySelector(".nm").title, ...[...r.querySelectorAll(".vv")].map((x) => x.textContent.trim())]));
  seen.queries = await rows();
  await p.click('#duo-queries [data-s="d"]');
  await p.click('#duo-queries [data-s="d"]');
  seen.by_difference = (await rows()).map((r) => r[0]);
  seen.images = await p.locator('img[src="x"]').count();
  await snap("page");

  await p.click('[data-a="swap"]');
  await p.waitForFunction(() => document.querySelector("#duo b").textContent !== "Red");
  await ready();
  seen.swapped = await names();
  await p.reload();
  await ready();
  seen.reload = await names();
  await p.goBack();
  await p.waitForFunction(() => document.querySelector("#duo b").textContent === "Red");
  await ready();
  seen.back = await names();
  await p.goBack();
  await normal();
  seen.back_again = await state();
  await p.goForward();
  await ready();
  await p.click('[data-a="stop"]');
  await normal();
  seen.stopped = await state();

  await open();
  await pick("a", "saved", 0);
  await pick("b", "device", 0);
  await p.click("[data-go]");
  await p.waitForSelector("#duo");
  seen.saved = await where();
  seen.saved_names = await names();

  await p.goto(`${at}?f1=cluster:${red}&f2=group:1`);
  await ready();
  seen.twins = await names();
  await p.goto(`${at}?f1=cluster:9999&f2=cluster:${red}`);
  await p.waitForSelector("[data-edit]");
  seen.gone = await text("#plot");
  await p.goto(`${at}?f1=cluster:${red}`);
  await p.waitForSelector("[data-edit]");
  seen.half = await text("#plot");

  await p.setViewportSize({ width: 375, height: 812 });
  await p.goto(`${at}?f1=cluster:${red}&f2=cluster:${blue}&m=clicks,impressions,ctr,position`);
  await ready();
  seen.overflow = await p.$$eval("#duo *, #kp *, #cc *, .duo-t *", (E) =>
    E.filter((x) => !x.closest("svg") && x.getBoundingClientRect().right > innerWidth + 1).map((x) => x.className || x.tagName),
  );
  await snap("phone");
  await b.close();
  console.log(JSON.stringify({ ...seen, errors }));
})().catch((e) => {
  console.log(JSON.stringify({ ...seen, crash: String(e).slice(0, 900), log: log.slice(-8) }));
  process.exit(1);
});
