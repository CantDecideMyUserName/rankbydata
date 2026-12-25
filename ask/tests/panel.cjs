const { chromium } = require(process.env.PLAYWRIGHT);
const [, , root, cookie, shots, domain] = process.argv;
const seen = {},
  log = [];
(async () => {
  const b = await chromium.launch({ channel: "chrome", headless: true }),
    c = await b.newContext({ viewport: { width: 1440, height: 900 } });
  await c.addCookies([{ name: "rbd_sessionid", value: cookie, url: `${root}/` }]);
  const p = await c.newPage(),
    errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("response", (r) => r.status() > 399 && log.push(`${r.status()} ${new URL(r.url()).pathname}`));
  p.setDefaultTimeout(15000);
  const text = (s) => p.textContent(s),
    snap = (n) => shots && p.screenshot({ path: `${shots}/real-${n}.png` }),
    ask = async (q) => (await p.fill("#a-q", q), await p.press("#a-q", "Enter")),
    busy = () => p.waitForSelector('#a-log[aria-busy="true"]'),
    done = () => p.waitForSelector('#a-log[aria-busy="false"]'),
    left = (n) => p.waitForFunction((n) => document.querySelector("#a-foot").textContent.includes(n), `${n} free`),
    last = () => text(".ai:last-child"),
    key = (method, data) =>
      p.evaluate(
        async ([method, data]) => {
          const r = await fetch(`${K.boot.base}api/ai-key/`, {
            method,
            headers: { "Content-Type": "application/json", "X-CSRFToken": K.boot.csrf },
            body: JSON.stringify(data || {}),
          });
          return (await r.json()).ok;
        },
        [method, data],
      ),
    open = async () => {
      await p.goto(`${root}/${domain}/today/`);
      await p.click("[data-ask]");
      await p.waitForSelector("#a-form:not([hidden])");
    };

  await open();
  seen.consent = await text("#a-note");
  await snap("1-consent");
  await ask("What should I fix first?");
  seen.sent_early = await p.locator(".me").count();
  await p.click("#a-yes");
  await busy();
  await p.waitForFunction(() => /Test answer/.test(document.querySelector(".ai").textContent));
  await p.waitForSelector(".from");
  await done();
  await left(2);
  seen.answer = await last();
  seen.source = await p.getAttribute(".from a", "href");
  await snap("2-answer");

  // stop, then ask again at once
  await ask("Why did clicks change?");
  await p.waitForFunction(() => /Test answer/.test(document.querySelector(".ai:last-child").textContent));
  await p.click("#a-go");
  await done();
  seen.stopped = await last();
  await ask("Write a client update");
  await p.waitForFunction(() => document.querySelectorAll(".from").length === 2);
  await done();
  seen.again = await last();

  await p.waitForFunction(() => /free/.test(document.querySelector("#a-foot").textContent + document.querySelector("#a-note").textContent));
  for (let n = 0; n < 3 && !(await p.locator("#a-note a.go").count()); n++) {
    // a refusal is over in a frame
    await ask("Why did clicks change?");
    await done();
    await p.waitForTimeout(400);
  }
  seen.used = await text("#a-note");
  await snap("3-used");

  seen.saved = await key("PUT", { provider: "claude", key: "sk-ant-local-test-0000000001" });
  await open();
  seen.own = await text("#a-foot");
  await ask("Why did clicks change?");
  await p.waitForSelector(".from");
  await done();
  await snap("4-own");
  for (const trouble of ["credit", "down"]) {
    await key("PUT", { provider: "claude", key: `sk-ant-local-test-0000000001-${trouble}` });
    await open();
    await ask("Why did clicks change?");
    await p.waitForSelector(".ai .warn");
    seen[trouble] = await text(".ai .warn");
    await snap(`5-${trouble}`);
  }
  await key("DELETE");

  const page = new URL(seen.source, root).href;
  seen.source_status = (await c.request.get(page)).status();
  if (shots) {
    await p.goto(page);
    await p.waitForLoadState("networkidle");
    await snap("6-source");
  }
  seen.errors = errors;
  seen.log = log;
  await b.close();
  console.log(JSON.stringify(seen));
  process.exit(0);
})().catch((e) => {
  console.log(JSON.stringify({ ...seen, crash: e.message, log }));
  process.exit(1);
});
