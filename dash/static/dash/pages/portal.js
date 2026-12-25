(function () {
  const { $, M, api, boot, chart, day, delta, empty, esc, ico, kpis, note, qs, short, skel, url } = K;
  const MS = ["clicks", "impressions", "ctr", "position"];
  let R,
    run = 0;
  if (!qs.has("range") && !qs.has("cmp")) new URLSearchParams(boot.query).forEach((v, k) => k !== "m" && qs.set(k, v));
  const had = (r) => !!r.compare && !(r.earliest && r.compare.end < r.earliest),
    span = (r, y) =>
      (r.start === r.end ? "" : `${day(r.start, r.start.slice(0, 4) !== r.end.slice(0, 4))} to `) +
      day(r.end, y || r.start.slice(0, 4) !== r.end.slice(0, 4)),
    was = (s, k) => (had(R) && s.comparable !== false && s.totals.prev ? delta(s.totals.cur[k], s.totals.prev[k], k) : "");
  $("kp").innerHTML = MS.map(
    (k) => `<div class="k"><div class="l">${M[k].l}</div><div class="v"><span class="sk" style="width:96px"></span></div></div>`,
  ).join("");
  $("plot").innerHTML = skel(0, "chart");
  $("sites").innerHTML = '<div class="sk fsk"></div>'.repeat(4);

  function spark(s) {
    const pv = had(R) && s.before ? s.before : [],
      hi = Math.max(1, ...s.clicks.concat(pv).map((v) => v || 0)),
      W = 400,
      H = 68,
      n = s.clicks.length,
      path = (a) =>
        a.map((v, i) => `${i ? "L" : "M"}${((W * i) / Math.max(1, n - 1)).toFixed(1)} ${(H - 2 - ((H - 6) * (v || 0)) / hi).toFixed(1)}`).join("");
    if (n < 2) return "";
    return `<svg class="sprk" viewBox="0 0 ${W} ${H}" width="100%" preserveAspectRatio="none" aria-hidden="true"><path d="${path(
      s.clicks,
    )}L${W} ${H}L0 ${H}Z" fill="var(--p)" opacity=".07"/>${
      pv.length ? `<path d="${path(pv)}" fill="none" stroke="var(--p)" stroke-opacity=".5" stroke-width="1.25" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>` : ""
    }<path d="${path(s.clicks)}" fill="none" stroke="var(--p)" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
  }
  function card(s) {
    const page = `${boot.base}s/${s.domain}/`,
      head = `<div class="a"><span class="fav" data-f="${esc(s.domain[0])}"><img src="${page}icon/" alt="" loading="lazy"></span><a class="t" href="${page}">${esc(
        s.name,
      )}</a>${ico("chevronRight")}</div>`;
    if (!s.has_data) return `<article class="card st">${head}${empty("No data in these dates")}</article>`;
    const t = s.totals.cur;
    return `<article class="card st">${head}<div class="b"><strong>${short(t.clicks)}</strong><span class="muted">clicks</span>${was(
      s,
      "clicks",
    )}</div>${spark(s)}<div class="f"><span>Impressions <b>${short(t.impressions)}</b></span><span>CTR <b>${M.ctr.s(
      t.ctr,
    )}</b></span><span>Position <b>${M.position.s(t.position)}</b> ${was(s, "position")}</span></div></article>`;
  }
  function draw() {
    if (!R || !R.totals || $("all").hidden) return;
    chart($("plot"), {
      buckets: R.buckets,
      prevBuckets: R.prev_buckets,
      cur: R.series.cur,
      prev: had(R) ? R.series.prev : null,
      metrics: ["clicks"],
    });
    $("lg").innerHTML = `<span style="--c:var(--p)"><i></i>Clicks, all sites</span>${
      had(R) ? `<span class="n"><i class="d"></i>${span(R.compare)}</span>` : ""
    }`;
  }
  function links() {
    document.querySelectorAll(".st .a a").forEach(K.keepDates);
  }
  async function load() {
    const me = ++run;
    $("plot").classList.add("old");
    let r;
    try {
      r = await api(url("sites/"));
    } catch (e) {
      if (me !== run || e.status === 401) return;
      if (e.status === 404) return location.reload();
      $("plot").classList.remove("old");
      $("kp").innerHTML = "";
      $("all").hidden = true;
      K.failed($("sites"), e, () => location.reload());
      return;
    }
    if (me !== run) return;
    R = r;
    $("plot").classList.remove("old");
    K.bar(Object.assign({ search_types: [] }, R), { filters: false });
    $("sub").textContent = `${span(R.range, 1)}${had(R) ? `, compared with ${span(R.compare)}` : ""}`;
    if ($("to")) $("to").textContent = R.through ? `Data to ${day(R.through)}` : "";
    note({ warnings: R.warnings });
    const t = R.totals;
    kpis(
      $("kp"),
      MS.map((k) => [
        M[k].l,
        t ? M[k].s(t.cur[k]) : "-",
        t && had(R) && t.prev ? delta(t.cur[k], t.prev[k], k) : "",
        k === "position" ? "Average position, 1 is best" : "",
      ]),
    );
    if (!t) $("all").hidden = true;
    draw();
    $("sites").innerHTML = R.sites.map(card).join("");
    links();
  }
  K.on(load);
  K.resize(draw);
  load();
})();
