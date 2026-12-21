// Offline browser checks. Run with Node and Playwright's Chromium installed.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright");

const assets = path.resolve(__dirname, "../../../system/programs/mihomo/webui/static");
const ids = ["a", "b", "c"].map((c) => c.repeat(64));
const nodes = ["Aurora", "Gemini", "Orion"].map((name, i) => ({name, id: ids[i], type: "Vless", delay: 23}));
const leaves = nodes.map(({name, type, delay}) => ({name, type, delay}));
const appGroup = "Route / <Apps>";
const index = fs.readFileSync(path.join(assets, "index.html"), "utf8");

async function checkPairing(page, width, language) {
  const plate = page.locator(".pair-art");
  await plate.waitFor();
  await page.waitForFunction(() => {
    const canvas = document.querySelector(".pair-diagram");
    return canvas && canvas.width >= 2 * canvas.clientWidth - 1;
  });
  const {color, aligned, ink, fits} = await plate.evaluate((art, mobile) => {
    const form = document.querySelector(".pair-panel").getBoundingClientRect();
    const box = art.getBoundingClientRect();
    const canvas = art.querySelector("canvas");
    const {data} = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height);
    let lines = 0;
    for (let i = 3; i < data.length; i += 4) if (data[i] > 80) lines++;
    return {
      color: getComputedStyle(art).backgroundColor,
      aligned: Math.abs(form.width - box.width) < 1 && (mobile ? box.top >= form.bottom :
        box.left >= form.right && box.top === form.top && box.height === form.height),
      ink: lines / (canvas.width * canvas.height),
      fits: document.documentElement.scrollWidth <= innerWidth,
    };
  }, width === 375);
  assert.equal(color, language === "zh" ? "rgb(20, 208, 208)" : "rgb(255, 245, 0)");
  assert.ok(aligned && fits && ink > .035 && ink < .3, JSON.stringify({aligned, fits, ink}));
  await page.locator("#pair-code").fill("p".repeat(32));
  await page.locator("#pair-form button").click();
  await plate.waitFor({state: "hidden"});
  assert.equal(await page.locator("#pair-code").inputValue(), "");
}

async function checkOverview(page, fixed) {
  await page.locator('nav a[href="#overview"]').click();
  await page.waitForSelector("#view-overview");
  await page.evaluate(light => {
    Object.assign(document.documentElement.dataset, {
      background: "space", appearance: light ? "light" : "dark", palette: light ? "wuling" : "valley",
    });
    document.querySelector("#overview-source-active").textContent = "Primary-".repeat(8);
    document.querySelector("#source-rollback").hidden = false;
  }, fixed);
  await page.waitForSelector("#space-open");
  assert.deepEqual(await page.locator(".session-area > *").evaluateAll(items =>
    items.map(item => item.id || item.className)), ["space-open", "reload", "session-pill"]);
  await page.waitForFunction(() => {
    const cards = document.querySelectorAll(".card-draft");
    return cards.length === 2 && [...cards].every(canvas => canvas.width >= 2 * canvas.getBoundingClientRect().width);
  });
  const result = await page.evaluate(() => {
    const panels = [...document.querySelectorAll(".panel[data-draft]")];
    const cards = panels.map(panel => {
      const art = panel.querySelector(".card-draft"), area = art.getBoundingClientRect();
      const labels = [...panel.querySelectorAll("h2,dt,dd,a,p:not([hidden])")];
      const {data} = art.getContext("2d").getImageData(0, 0, art.width, art.height);
      // Long source names add vertical padding. Measure the drawing plane
      // alone and reject both missing outlines and large painted faces.
      const scale = Math.min(art.width / 260, art.height / 240);
      const pixels = 260 * 240 * scale * scale;
      let visible = 0, opaque = 0;
      for (let i = 3; i < data.length; i += 4) {
        if (data[i] > 60) visible++;
        if (data[i] > 200) opaque++;
      }
      return area.width > 90 && visible > pixels * .09 && visible < pixels * .34 && opaque < pixels * .12 &&
        labels.every(label => label.getBoundingClientRect().right <= area.left + 1);
    });
    const canvas = document.querySelector(".hero-vessel");
    const ship = canvas.getBoundingClientRect();
    // Ignore the faint reticle and measure the actual ship, including the
    // left side under the title. Reject a blank canvas or solid silhouette.
    const {width, height} = canvas;
    const {data} = canvas.getContext("2d").getImageData(0, 0, width, height);
    let left = width, right = 0, ink = 0;
    for (let i = 3; i < data.length; i += 4) {
      if (data[i] <= 110) continue;
      const x = (i >> 2) % width;
      left = Math.min(left, x);
      right = Math.max(right, x);
      ink++;
    }
    const fraction = ink / (width * height);
    const title = document.querySelector("#mode-title").getBoundingClientRect();
    return {cards, instruments: panels.map(p => p.dataset.draft),
      drawn: left < width * .3 && right > width * .8 && fraction > .015 && fraction < .32,
      fullWidth: ship.width >= document.querySelector(".hero-main").clientWidth - 1,
      behindTitle: ship.top <= title.top && ship.bottom >= title.bottom,
      fits: document.documentElement.scrollWidth <= innerWidth};
  });
  assert.deepEqual(result, {cards: [true, true], instruments: ["arm", "antenna"],
    drawn: true, fullWidth: true, behindTitle: true, fits: true});
}

async function checkInstrumentMotion(page) {
  const cards = page.locator(".card-draft");
  await page.locator("#view-overview .panels").scrollIntoViewIfNeeded();
  // Hash the linkage separately from its fixed mount, excluding the signal
  // arcs. A blinking indicator alone should not count as mechanical motion.
  const sample = () => cards.evaluateAll(items => items.map(canvas => {
    const scale = Math.min(canvas.width / 260, canvas.height / 240);
    const digest = (x, y, w, h) => {
      const {data} = canvas.getContext("2d").getImageData(canvas.width / 2 + (x - 130) * scale,
        canvas.height / 2 + (y - 120) * scale, w * scale, h * scale);
      let hash = 0;
      for (let i = 3; i < data.length; i += 4) hash = Math.imul(hash, 31) + data[i] | 0;
      return hash;
    };
    return {moving: digest(30, 74, 180, 77), base: digest(120, 202, 60, 16)};
  }));
  async function expectMotion(active) {
    const start = await sample();
    await page.waitForTimeout(380);
    const end = await sample();
    assert.deepEqual(end.map((item, i) => item.moving !== start[i].moving), [active, active]);
    assert.deepEqual(end.map(item => item.base), start.map(item => item.base));
  }
  await expectMotion(false);
  await page.emulateMedia({reducedMotion: "no-preference"});
  await expectMotion(true);
  await page.emulateMedia({reducedMotion: "reduce"});
  await page.waitForTimeout(100);
  await expectMotion(false);
}

async function check(browser, {fixed, language, width}) {
  const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: "reduce"});
  page.setDefaultTimeout(8500);
  const errors = [], calls = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const status = {mode: "proxy", ready: true, routing_applied: fixed ? "proxy-only" : "rules",
    routing_epoch: 1, speed_binding: ids[0], node_source: ids[0], egress_requested: fixed ? ids[1] : null};
  const groups = [
    {name: "lf-remote", selected: "Orion", members: leaves},
    {name: "lf-dns", selected: "Aurora", members: leaves},
    {name: appGroup, selected: "Gemini", members: [...leaves.slice(0, 2), {name: "DIRECT", type: "Direct"}]},
  ];
  const sources = {selected: "test", active_source: "test", sources: []};
  const rule = {group: appGroup, node: "Gemini", delay: 23};
  if (!fixed) {
    status.last_proxy_health = {ok: true};
    status.application_health = {at: 1700000000, checks: {"rules-https": "failed", "strict-https": "passed"}};
  }
  await page.addInitScript(paired => {
    sessionStorage.setItem("mihomo-space-scenes", JSON.stringify({remaining: ["saturn"]}));
    if (paired) localStorage.setItem("mihomo-ui-session", JSON.stringify({token: "x".repeat(40), expiresAt: Date.now() + 60000}));
  }, fixed);
  let hold = null, single = null, holdSources = null;
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    assert.equal(url.origin, "http://console.invalid");
    const name = url.pathname;
    if (name === "/") {
      const palette = language === "zh" ? "wuling" : "valley";
      const html = index.replace('data-palette="valley"', 'data-palette="' + palette + '"')
        .replace("<html ", '<html data-background="space" data-language="' + language + '" ');
      return route.fulfill({contentType: "text/html", body: html});
    }
    if (!name.startsWith("/api/")) return route.fulfill({path: path.join(assets, path.basename(name))});
    if (name === "/api/sources" && holdSources) await holdSources;
    let result = {
      "/api/pair": {token: "x".repeat(40), expires_in: 60},
      "/api/status": status, "/api/nodes": {groups, leaves},
      "/api/egress": {binding: ids[2], nodes}, "/api/sources": sources,
      "/api/rule-egress": rule,
    }[name];
    if (name === "/api/rule-egress" && !rule.group) {
      return route.fulfill({status: 503, json: {ok: false, error: "controller-unavailable"}});
    }
    if (name === "/api/action") {
      const body = route.request().postDataJSON();
      calls.push(body);
      if (body.action === "nodes.use") {
        groups[2].selected = rule.node = body.name;
        return route.fulfill({json: {ok: true, result: {selected: body.name}}});
      }
      if (body.action === "nodes.delay") {
        return route.fulfill({json: {ok: true, result: {delay: body.name === "Orion" ? null : 32}}});
      }
      if (hold) await hold;
      if (body.action === "nodes.delay-group") {
        return route.fulfill({json: {ok: true, result: {delays: {Aurora: 41, Gemini: null}}}});
      }
      result = single ? single[body.direction] : body.direction === "upload" && (body.id === ids[0] || body.name === "Aurora")
        ? {status: "timeout"} : {status: "ok", mbps: 16.75, setup_ms: 34};
    }
    await route.fulfill({json: {ok: true, result}}).catch(() => {});
  });
  try {
    await page.goto("http://console.invalid/#nodes");
    if (!fixed) await checkPairing(page, width, language);
    const cn = language === "zh";
    const all = page.locator("#speed-all-nodes");
    await page.waitForSelector("#speed-all-nodes:enabled");
    const picker = page.locator("#node-group");
    if (fixed) {
      assert(await picker.isHidden());
      assert(await page.locator("#node-checks").isHidden());
    } else {
      await page.waitForFunction(name => document.querySelector("#node-group").value === name, appGroup);
      assert.match(await picker.locator("option:checked").innerText(), cn ? /默认应用出口/ : /Default app egress/);
      assert.match(await picker.locator('[value="lf-remote"]').innerText(), cn ? /严格入口与健康探测/ : /Strict inlet and health checks/);
      assert.equal(await picker.locator('[value="lf-dns"]').count(), 0);
      assert.match(await page.locator("#node-checks").innerText(), cn
        ? /核心探测 已通过.*桌面 HTTPS 未通过.*严格入口 HTTPS 已通过/
        : /Core probe Passed.*Desktop HTTPS Failed.*Strict HTTPS Passed/);
      assert((await page.locator("#current-egress-meta").textContent()).includes(appGroup));
    }
    const first = page.locator("#node-list .data-row").first();
    const speed = first.locator("button").first();
    const buttons = await first.locator("button").allTextContents();
    assert.deepEqual(buttons.slice(0, 2), cn ? ["测速", "测延迟"] : ["Speed", "Latency"]);
    assert.equal(await all.evaluate((b) => b.nextElementSibling.id), "test-all-nodes");
    assert.equal(await page.locator("#test-all-nodes").innerText(), cn ? "全部测延迟" : "Test all latencies");
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.locator("#node-filter").fill("Aurora");
    await all.click();
    const copy = await page.locator("#confirmation-copy").textContent();
    assert.match(copy, /4\.5 MiB/);
    assert.match(copy, /speed\.cloudflare\.com/);
    assert.equal(calls.length, 0);
    await page.locator('#confirmation [value="continue"]').click();
    await page.waitForFunction(() => document.querySelector(".speed-values strong"));
    await page.waitForSelector("#speed-progress", {state: "hidden"});
    assert.equal(calls.length, 6);
    for (let i = 0; i < 6; i++) {
      const node = nodes[Math.floor(i / 2)];
      assert.deepEqual(calls[i], {action: "speed.measure", generation: ids[0], sample: "batch",
        direction: i % 2 ? "upload" : "download", ...(fixed ? {id: node.id, binding: ids[2]} : {name: node.name})});
    }
    assert.match(await first.innerText(), cn ? /超时/ : /Timed out/);
    await page.locator("#node-filter").fill("");
    assert.match(await page.locator("#node-list .data-row").nth(1).innerText(), /16\.75 Mbps/);
    if (!fixed) {
      assert(await page.locator("#node-list .data-row").nth(2).locator("button").first().isDisabled());
      await page.locator("#node-group").selectOption("");
      assert.match(await page.locator("#node-list .data-row").nth(2).innerText(), /16\.75 Mbps/);
    }
    single = {download: {status: "timeout"}, upload: {status: "failed", reason: "tls"}};
    await speed.click();
    await page.waitForFunction(() => /TLS/.test(document.querySelector("#notice").textContent));
    assert.match(await page.locator("#notice").innerText(), cn ? /下载 · 超时\s+上传 · TLS 握手失败/ : /Download · Timed out\s+Upload · TLS handshake failed/);
    assert.doesNotMatch(await first.innerText(), /Mbps/);
    single = {download: {status: "ok", reason: "budget", bytes: 262144, mbps: 0.46, setup_ms: 123},
      upload: {status: "failed", reason: "rate-limit"}};
    await speed.click();
    await page.waitForFunction(() => /256 KiB/.test(document.querySelector("#notice").textContent));
    assert.match(await first.innerText(), /0\.46 Mbps/);
    assert.match(await first.innerText(), cn ? /短样本 256 KiB/ : /Short sample 256 KiB/);
    assert.match(await first.innerText(), cn ? /限流/ : /rate limit/);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    let release;
    hold = new Promise((resolve) => { release = resolve; });
    await speed.click();
    await page.waitForSelector("#cancel-speed");
    await page.waitForFunction(() => document.querySelector("#speed-progress").hidden === false);
    assert(await page.locator("#proxy-toggle").isEnabled());
    await page.locator("#cancel-speed").click();
    release();
    await page.waitForSelector("#speed-progress", {state: "hidden"});
    assert.match(await first.innerText(), cn ? /已取消/ : /Cancelled/);
    assert.equal(calls.length, 11);
    assert(calls.slice(6).every(call => call.sample === "single"));
    status.speed_binding = ids[2];
    await page.locator("#reload").click();
    await page.waitForFunction(() => !document.querySelector(".speed-values strong"));
    if (!fixed) {
      const advanced = page.locator("#node-advanced");
      await advanced.check();
      await picker.selectOption("lf-dns");
      assert.match(await page.locator("#node-group-help").innerText(), cn ? /自动尝试/ : /automatically tries/);
      await page.evaluate(() => refresh());
      assert.equal(await picker.inputValue(), "lf-dns");
      await advanced.uncheck();
      assert.equal(await picker.inputValue(), appGroup);
      await picker.selectOption("lf-remote");
      status.speed_binding = ids[1];
      await page.evaluate(() => refresh());
      assert.equal(await picker.inputValue(), "lf-remote");
      // A new source can reuse group names and return its catalog before
      // the source list. No previous manual selection should appear in it.
      let releaseSources;
      holdSources = new Promise(resolve => { releaseSources = resolve; });
      sources.selected = sources.active_source = "alternate";
      status.node_source = ids[1];
      const switched = page.evaluate(() => refresh());
      await page.waitForFunction(id => state.status.node_source === id && state.groups.length && state.ruleEgress, ids[1]);
      const earlyChoice = await picker.inputValue();
      releaseSources();
      await switched;
      assert.equal(earlyChoice, appGroup);
      assert.equal(await picker.inputValue(), appGroup);
      assert.equal(calls.length, 11);
      await first.locator("button").last().click();
      await page.waitForFunction(() => document.querySelector("#current-egress").textContent === "Aurora");
      assert.deepEqual(calls.slice(11), [{action: "nodes.use", group: appGroup, name: "Aurora"}]);
      const message = await page.locator("#notice").innerText();
      assert(message.includes(appGroup) && message.includes("Aurora"));
      assert.match(message, cn ? /已有连接/ : /Existing connections/);
      for (const target of ["Auto", "Aurora", null]) {
        rule.group = target;
        await page.evaluate(() => refresh());
        assert.equal(await picker.inputValue(), "");
        assert.equal(await first.locator("button").count(), 2);
        assert(await page.locator("#node-group-help").isVisible());
      }
      rule.group = appGroup;
      await page.evaluate(() => refresh());
      assert.equal(await picker.inputValue(), appGroup);
      assert.equal(calls.length, 12);
      const healthy = {...status};
      status.application_health = {...status.application_health, recovered_at: 1700000000};
      status.last_proxy_health = {ok: true, dns_switched_at: 1700000000, remote_recovered_at: 1700000000};
      await page.evaluate(() => refresh({full: false}));
      assert.match(await page.locator("#node-checks").innerText(), cn
        ? /已自动切换 lf-dns.*已自动切换 lf-remote.*已自动切换默认应用节点/
        : /lf-dns switched automatically.*lf-remote switched automatically.*default application node switched automatically/);
      status.application_health = {...status.application_health, exit_check: "unobserved", alternatives_ok: 1};
      status.last_proxy_health = {ok: false, reason: "rules-degraded", failure_stages: ["mixed-request", "remote-outage"]};
      await page.evaluate(() => refresh());
      assert.match(await page.locator("#mode-title").textContent(), cn ? /远端连接异常/ : /Remote connection degraded/);
      assert.match(await page.locator("#node-checks").innerText(), cn ? /MATCH 缺少有效的出口基准/ : /MATCH kept.*no fresh/);
      Object.assign(status, {mode: "blocked", ready: false, speed_binding: null,
        routing_requested: "rules", node_generation: ids[1],
        source_fetch: {result: "retrying", phase: "pin-addresses"},
        last_proxy_health: {ok: false, data_plane_ok: false, managed_dns_ok: true, alternatives_ok: 2, exit_check: "different",
          failure_stages: ["mixed-request", "leaf-unavailable"]}});
      await page.evaluate(() => refresh());
      assert.equal(await picker.inputValue(), appGroup);
      assert.match(await page.locator("#source-detail").textContent(), cn ? /重试.*节点地址/ : /retrying.*node address/);
      assert.match(await page.locator("#node-checks").innerText(), /MATCH Aurora.*lf-remote Orion.*lf-dns Aurora/);
      assert.match(await page.locator("#node-checks").innerText(), cn ? /2 个备选.*出口 IP 不一致/ : /2 alternatives.*exit IPs differ/);
      assert.doesNotMatch(await first.innerText(), /23 ms/);
      await page.locator("#test-paths").click();
      await page.waitForFunction(() => document.querySelector("#node-checks").innerText.includes("MATCH Aurora 32 ms"));
      assert.match(await page.locator("#node-checks").innerText(), /lf-remote Orion ×.*lf-dns Aurora 32 ms/);
      assert.deepEqual(calls.slice(12).map(call => call.name).sort(), ["Aurora", "Orion"]);
      assert(calls.slice(12).every(call => call.recovery));
      assert(await all.isDisabled());
      assert(await page.locator("#node-list .data-row").last().locator("button").nth(1).isDisabled());
      hold = new Promise(resolve => { release = resolve; });
      await page.locator("#test-all-nodes").click();
      await page.waitForSelector("#test-all-nodes:disabled");
      assert(await page.locator("#proxy-toggle").isEnabled());
      const second = page.locator("#node-list .data-row").nth(1);
      await second.locator("button").last().click();
      await page.waitForFunction(() => document.querySelector("#current-egress").textContent === "Gemini");
      assert.deepEqual(calls.slice(14), [{action: "nodes.delay-group", group: appGroup, recovery: true},
        {action: "nodes.use", group: appGroup, name: "Gemini"}]);
      release();
      await page.waitForSelector("#test-all-nodes:enabled");
      assert.match(await first.innerText(), /41 ms/);
      assert.match(await second.innerText(), cn ? /未响应/ : /No response/);
      await page.evaluate(() => refresh());
      assert.match(await first.innerText(), /41 ms/);
      status.node_generation = ids[2];
      await page.evaluate(() => refresh());
      assert.doesNotMatch(await first.innerText(), /41 ms/);
      Object.assign(status, healthy);
      await page.evaluate(() => refresh());
    }
    await checkOverview(page, fixed);
    if (!fixed && language === "en") await checkInstrumentMotion(page);
    assert.deepEqual(errors, []);
    console.log(language, width, status.routing_applied, "passed");
  } finally {
    if (errors.length) console.error(errors);
    await page.close();
  }
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (const fixed of [false, true]) for (const language of ["zh", "en"]) {
      for (const width of [1440, 375]) await check(browser, {fixed, language, width});
    }
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
