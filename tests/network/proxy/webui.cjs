// Offline browser checks. Run with Node and Playwright's Chromium installed.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright");

const assets = path.resolve(__dirname, "../../../system/programs/mihomo/webui/static");
const ids = ["a", "b", "c"].map((c) => c.repeat(64));
const nodes = ["Aurora", "Gemini", "Orion"].map((name, i) => ({name, id: ids[i], type: "Vless", delay: 23}));
const tokyo = {country: "JP", region: "Tokyo", city: "Shibuya City"};
const reserve = "d".repeat(64);
const chainNodes = [...nodes.map(node => ({...node, source: "one", location: tokyo})),
  {name: "Dawn", id: reserve, source: "one", location: tokyo},
  {name: "Osaka", id: "e".repeat(64), source: "one", location: {country: "JP", region: "Osaka", city: "Osaka"}},
  {name: "Other supplier", id: "f".repeat(64), source: "two", location: tokyo},
  {name: "Unknown", id: "0".repeat(64), source: "one", location: null}];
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
      // alone and reject both sparse clouds and large painted faces.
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

async function checkPointClouds(page) {
  // Repaint the same pose in both palettes. Strong pixels should be neutral
  // except for a few signal points, including the exhaust at the left.
  const original = await page.getAttribute("html", "data-palette");
  for (const palette of [original === "valley" ? "wuling" : "valley", original]) {
    await page.evaluate(value => { document.documentElement.dataset.palette = value; }, palette);
    const colors = await page.locator(".hero-vessel, .card-draft").evaluateAll((canvases, yellow) =>
      canvases.map(canvas => {
        const {width, height} = canvas;
        const {data} = canvas.getContext("2d").getImageData(0, 0, width, height);
        let neutral = 0, signal = 0, stray = 0, left = 0;
        for (let i = 0; i < data.length; i += 4) {
          if (data[i + 3] < 128) continue;
          const r = data[i], g = data[i + 1], b = data[i + 2];
          if (Math.max(r, g, b) - Math.min(r, g, b) < 14) neutral++;
          else if ((yellow ? Math.min(r, g) - b : Math.min(g, b) - r) > 100) {
            signal++;
            if ((i >> 2) % width < width * .3) left++;
          } else stray++;
        }
        return {neutral, signal, stray, left};
      }), palette === "valley");
    assert.ok(colors[0].left > 10, JSON.stringify(colors[0]));
    for (const sample of colors) {
      assert.ok(sample.neutral > 8 * sample.signal && sample.signal > 10 && sample.stray < .01 * sample.neutral,
        JSON.stringify({palette, sample}));
    }
  }

  // Keep a point on the rotation axis. Its brightness must change even
  // though its screen position, depth and distance from other points do not.
  const [lit, shaded, again] = await page.evaluate(async () => {
    const {PointCloud, pointLayer} = await import("/points.js");
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 16;
    const ctx = canvas.getContext("2d");
    const layer = pointLayer(ctx, {ink: "#ffffff", accent: "#fff500", scale: 1, radius: 2, depth: 1});
    const part = new PointCloud(1, 42);
    part.dot([0, 0, 0], [0, -.8, .6]);
    return [0, 180, 0].map(angle => {
      layer.draw(part, new DOMMatrix().rotate(angle));
      layer.flush();
      return ctx.getImageData(8, 8, 1, 1).data[3];
    });
  });
  assert.ok(lit > shaded * 2 && lit === again, JSON.stringify({lit, shaded, again}));
}

async function checkTerrain(page) {
  const original = page.viewportSize();
  await page.setViewportSize({width: 1920, height: 1080});
  const sheet = await page.evaluate(async () => {
    scrollTo(0, 0);
    // Read the actual CAD labels without depending on font rasterization.
    const overlay = document.querySelector(".survey").getContext("2d");
    const labels = new Set();
    const draw = overlay.fillText;
    overlay.fillText = function (value, ...args) {
      labels.add(value);
      draw.call(this, value, ...args);
    };
    document.documentElement.dataset.background = "terrain";
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    delete overlay.fillText;
    const canvas = document.querySelector(".terrain");
    const {width, height} = canvas;
    const {data} = canvas.getContext("2d").getImageData(0, 0, width, height);
    let lines = 0, colored = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3] < 24) continue;
      lines++;
      if (data[i] !== data[i + 1] || data[i] !== data[i + 2]) colored++;
    }
    return {labels: [...labels], colored, coverage: lines / (width * height)};
  });
  assert.equal(sheet.colored, 0);
  assert.ok(sheet.coverage > .005 && sheet.coverage < .25, JSON.stringify(sheet));
  for (const label of ["C-01", "C-02", "A", "A′"]) assert.ok(sheet.labels.includes(label), JSON.stringify(sheet));
  const codes = sheet.labels.filter(label => !/^(?:[CP]-0[12]|A′?)$/.test(label));
  assert.ok(codes.length <= 4 && codes.every(code => /^[A-Z]\d[_*][A-Z_]\d$/.test(code)), JSON.stringify(codes));

  const land = await page.evaluate(async () => {
    const {createMap} = await import("/terrain.js");
    const map = createMap(1694, 1080, 283, 42, 176);
    const levels = [...map.levels.keys()];
    const first = Math.min(...levels);
    let previous = Infinity;
    for (let x = 0; x < map.width; x += 3) {
      const y = map.center(x), z = map.elevation(x, y);
      if (z >= previous) return "uphill channel";
      previous = z;
      for (const side of [-1, 1]) {
        // Masking the channel alone would leave contours running straight
        // into the water. Both banks must stay below the first contour.
        if (map.elevation(x, y + side * (map.bank(x) + 12)) >= first) return "contour at bank";
      }
    }
    const sites = map.cities.map(({x, y, radius, h}) => ({x, y, w: 2 * radius, h: 2 * h}));
    if (!map.station) return "missing radar station";
    if (!map.codes.length) return "missing field codes";
    const {scan} = map.station;
    for (const {x, y} of map.codes) {
      if (Math.abs(Math.hypot(x - scan.x, y - scan.y) - scan.radius) < 22) return "code on range ring";
      sites.push({x, y, w: 36, h: 16});
    }
    for (const {x, y, w, h} of [...sites, map.station]) {
      const heights = [];
      for (let i = -5; i <= 5; i++) for (let j = -5; j <= 5; j++) {
        const u = x + i * w / 10, v = y + j * h / 10;
        if (Math.abs(map.center(u) - v) <= map.bank(u)) return "site in water";
        heights.push(map.elevation(u, v));
      }
      const min = Math.min(...heights), max = Math.max(...heights);
      if (max - min > 6 || levels.some(z => z >= min && z <= max)) return "site on slope";
    }
    return levels.length > 1 && levels.every(z => z % 50 === 0);
  });
  assert.equal(land, true);

  const radar = page.locator(".radar");
  const originalPalette = await page.getAttribute("html", "data-palette");
  for (const palette of ["valley", "wuling", originalPalette]) {
    const beam = await radar.evaluate((station, value) => {
      document.documentElement.dataset.palette = value;
      const style = getComputedStyle(station, "::before");
      return {paint: style.backgroundImage, animation: style.animationName};
    }, palette);
    assert.equal(beam.animation, "none");
    assert.ok(beam.paint.includes(palette === "valley" ? "rgb(255, 245, 0)" : "rgb(20, 208, 208)"), beam.paint);
  }
  await page.emulateMedia({reducedMotion: "no-preference"});
  const start = await radar.evaluate(el => getComputedStyle(el, "::before").transform);
  await page.waitForFunction(angle =>
    getComputedStyle(document.querySelector(".radar"), "::before").transform !== angle, start);
  await page.emulateMedia({reducedMotion: "reduce"});

  for (const [width, height] of [[1920, 1080], [1440, 900], [1024, 768], [375, 810], [360, 544]]) {
    await page.setViewportSize({width, height});
    for (const scrolled of [false, true]) {
      const fits = await page.evaluate(async down => {
        scrollTo(0, down ? document.body.scrollHeight : 0);
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const radar = document.querySelector(".radar");
        if (radar.hidden) return down && innerWidth < 1160;
        const r = radar.getBoundingClientRect();
        const stage = document.querySelector(".vessel-stage").getBoundingClientRect();
        const radius = Math.max(240, Math.min(680, Math.min(stage.width, stage.height) * .56));
        if (Math.abs(parseFloat(getComputedStyle(radar, "::before").width) / 2 - radius) > 1) return false;
        const antenna = radar.querySelector(".radar-antenna");
        const dish = antenna.getBoundingClientRect();
        const ring = radar.querySelector(".radar-range circle");
        const edge = ring.getBoundingClientRect();
        const line = getComputedStyle(ring);
        if (line.strokeDasharray === "none" || parseFloat(line.strokeWidth) >= 1 ||
          Math.abs(edge.width / 2 - radius) > 1 || Math.abs(edge.height / 2 - radius) > 1 ||
          Math.abs(edge.left + radius - dish.left - dish.width / 2) > 1 ||
          Math.abs(edge.top + radius - dish.top - dish.height / 2) > 1) return false;
        const site = parseFloat(getComputedStyle(radar).getPropertyValue("--site"));
        if (Math.abs(antenna.getScreenCTM().a * 100 - site * 2 / 3) > .1 ||
          antenna.querySelector('circle:not([fill="currentColor"])')) return false;
        const cards = document.querySelectorAll(".rail, .mast, .hero, .metrics, .panel, .section-heading");
        return r.width > 0 && r.left >= stage.left && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight &&
          [...cards].every(card => {
            const b = card.getBoundingClientRect();
            return !b.width || r.right <= b.left || r.left >= b.right || r.bottom <= b.top || r.top >= b.bottom;
          });
      }, scrolled);
      assert.ok(fits, JSON.stringify({width, height, scrolled}));
    }
  }
  await page.setViewportSize(original);
  await page.evaluate(() => {
    scrollTo(0, 0);
    document.documentElement.dataset.background = "space";
  });
  await page.waitForFunction(() => document.querySelector(".radar").hidden &&
    [...document.querySelectorAll(".terrain, .survey")].every(canvas => canvas.width === 1));
}

async function checkInstrumentMotion(page) {
  const cards = page.locator(".card-draft");
  await page.locator("#view-overview .panels").scrollIntoViewIfNeeded();
  // Hash the linkage separately from its fixed mount, excluding the signal
  // pulses. A blinking indicator alone should not count as mechanical motion.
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

async function checkChainList(page, calls, status, pause) {
  const list = page.locator("#node-list");
  const rows = list.locator(".data-row");
  const filter = page.locator("#node-filter");
  const delay = page.locator("#test-all-nodes");
  const speed = page.locator("#speed-all-nodes");
  const toolbar = () => page.locator("#route-nodes .section-toolbar").evaluate(bar => {
    const {right, top} = bar.getBoundingClientRect();
    return [...bar.querySelectorAll("button:not([hidden])")].map(button => {
      const box = button.getBoundingClientRect();
      return [button.id, Math.round(right - box.right), Math.round(box.top - top)];
    });
  });
  const confirm = page.locator('#confirmation [value="continue"]');
  const pressed = () => page.waitForRequest(req => req.url().endsWith("/api/action"));
  const run = async () => {
    const offset = calls.length;
    await Promise.all([pressed(), confirm.click()]);
    await page.waitForFunction(() => !state.pathJob);
    return calls.slice(offset);
  };
  assert(await page.locator("#route-nodes").isVisible());
  assert(await page.locator("#browse-exit").isChecked());
  assert.equal(await rows.count(), chainNodes.length);
  assert(await rows.first().locator("[data-measure=delay]").isDisabled());
  assert(await rows.nth(2).locator("[data-measure=delay]").isEnabled());
  assert(await rows.nth(4).locator("[data-measure=web-delay]").isEnabled());
  const position = await toolbar();
  assert.deepEqual(position.map(([id]) => id), ["speed-all-nodes", "test-all-nodes", "reload-nodes"]);
  assert.equal(position.at(-1)[1], 0);
  assert(await page.locator("#node-group-wrapper").isHidden());
  const start = calls.length;
  await speed.click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /Aurora/);
  assert.match(await page.locator("#confirmation-copy").innerText(), /9 MiB/);
  await page.locator('#confirmation [value="cancel"]').click();
  assert.equal(calls.length, start);
  await delay.click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /DoH.*4\.5.*2\.5/);
  const measured = await run();
  assert.equal(measured.length, 1);
  assert.deepEqual(measured.flatMap(item => [item.exit, ...item.more]), chainNodes.slice(1).map(node => node.id));
  assert(measured.every(item => item.action === "speed.measure" && item.direction === "delay"
    && item.entry === ids[0] && item.generation === status.speed_binding && item.binding === ids[0]));
  assert.match(await rows.last().innerText(), /64 ms/);
  assert.match(await rows.nth(4).innerText(), /HTTPS 会话超时|HTTPS session timed out/);
  assert.match(await rows.nth(4).innerText(), /DoH 会话未建立|DoH session failed/);
  assert.doesNotMatch(await rows.nth(4).innerText(), /节点不可用|Node unavailable/);
  assert.match(await rows.nth(5).innerText(), /备用 DNS 目标|Backup DNS target/);
  assert.match(await rows.nth(4).innerText(), /证书验证失败|Certificate verification failed/);
  await rows.nth(4).locator("[data-measure=web-delay]").click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /delay\.fixture\.example/);
  const [web] = await run();
  assert.deepEqual(web, {action: "speed.measure", entry: ids[0], exit: chainNodes[4].id,
    direction: "web-delay", generation: status.speed_binding, binding: ids[0], sample: "batch"});
  assert.match(await rows.nth(4).innerText(), /delay\.fixture\.example · 78 ms/);
  assert.match(await rows.nth(4).innerText(), /HTTPS 会话超时|HTTPS session timed out/);
  assert.deepEqual(await toolbar(), position);
  if (page.viewportSize().width > 1000) {
    const positions = await rows.evaluateAll(items => items.map(item =>
      [...item.querySelectorAll(".data-actions button")].map(button => Math.round(button.getBoundingClientRect().right))));
    assert.equal(positions[0].length, 3);
    assert.deepEqual(positions[4], positions[0], "wrapped timeout moved the actions");
    const bodyShares = await rows.evaluateAll(items => items.map(item =>
      item.querySelector(".data-body").getBoundingClientRect().width / item.getBoundingClientRect().width));
    assert(bodyShares.every(share => share > .3), "long diagnostics squeezed node labels: " + bodyShares);
  }
  assert.doesNotMatch(await rows.nth(2).innerText(), /备用 DNS 目标|Backup DNS target/);
  assert(await list.evaluate(el => el.scrollWidth <= el.clientWidth));
  assert.match(await page.locator("#chain-exit-test").innerText(), /64 ms/);
  await speed.click();
  const transfers = await run();
  assert.deepEqual(transfers.map(item => [item.entry, item.exit, item.direction]).sort(),
    chainNodes.slice(1).flatMap(node => (node.id === reserve ? ["download"] : ["download", "upload"])
      .map(direction => [ids[0], node.id, direction])).sort());
  assert.match(await rows.nth(3).innerText(), /端点冲突|Endpoint conflict/);
  assert.doesNotMatch(await rows.nth(3).innerText(), /64 ms/);
  assert.match(await rows.last().innerText(), /Mbps/);
  await page.locator("#browse-identity").check();
  await filter.fill("two");
  assert.equal(await rows.count(), 1);
  await speed.click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /1\.5 MiB/);
  assert.deepEqual((await run()).map(item => [item.entry, item.exit, item.direction]), [
    [ids[0], chainNodes[5].id, "download"], [ids[0], chainNodes[5].id, "upload"],
  ]);
  assert.match(await rows.first().innerText(), /Mbps/);
  await filter.fill("");
  assert.equal(await page.locator("#chain-identity").inputValue(), ids[1]);
  await page.locator("#browse-entry").check();
  assert.deepEqual(await toolbar(), position);
  assert(await rows.nth(1).locator("[data-measure=delay]").isDisabled());
  assert(await rows.nth(2).locator("[data-measure=delay]").isDisabled());
  assert.doesNotMatch(await rows.nth(5).innerText(), /Mbps/);
  await delay.click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /5 .*入口|5 entries/);
  const entries = await run();
  assert.equal(entries.length, 1);
  assert.deepEqual(entries.flatMap(item => [item.entry, ...item.more]), chainNodes.filter((_, i) => ![1, 2].includes(i)).map(node => node.id));
  assert(entries.every(item => !("exit" in item)));
  assert.match(await page.locator("#chain-entry-backups").innerText(), /64 ms/);
  await page.locator("#chain-exit-test").getByText(/浏览节点|Browse nodes/).click();
  assert(await page.locator("#browse-exit").isChecked());
  assert.match(await rows.nth(5).innerText(), /Mbps/);
  await speed.click();
  const resume = pause();
  const offset = calls.length;
  await Promise.all([pressed(), confirm.click()]);
  await page.locator("#cancel-speed").click();
  resume();
  await page.evaluate(() => refresh());
  assert.equal(calls.length, offset + 3);
  assert(calls.slice(offset).every(item => item.direction === "download"));
  assert(await page.locator("#speed-progress").isHidden());
  assert(await delay.isEnabled());
  assert.equal(await page.locator("#chain-entry").inputValue(), ids[0]);
  assert.equal(await page.locator("#chain-exit").inputValue(), ids[2]);
  assert(await page.locator("#chain-save").isDisabled());
  assert(await list.evaluate(el => el.scrollWidth <= el.clientWidth));

  // Testing a row at the bottom of a long list must leave it in view.
  const original = chainNodes.length;
  for (let i = original; i < 144; i++) {
    chainNodes.push({...chainNodes[0], name: "Node " + i, id: i.toString(16).padStart(64, "0")});
  }
  await page.evaluate(() => refresh());
  assert.equal(await rows.count(), 144);
  await rows.last().locator("[data-measure=delay]").click();
  const [last] = await run();
  assert.equal(last.exit, chainNodes.at(-1).id);
  assert.match(await rows.last().innerText(), /64 ms/);
  assert(await list.evaluate(el => el.scrollTop > 0
    && el.lastElementChild.getBoundingClientRect().top < el.getBoundingClientRect().bottom));
  assert.equal(await page.locator("#chain-exit").inputValue(), ids[2]);
  const begin = calls.length;
  const resumeBatch = pause();
  await delay.click();
  await Promise.all([pressed(), confirm.click()]);
  await page.waitForFunction(() => state.pathJob?.running === 4);
  resumeBatch();
  await page.waitForFunction(() => !state.pathJob);
  const batches = calls.slice(begin);
  assert.equal(batches.length, 12);
  assert(batches.every(item => item.more.length <= 11 && item.direction === "delay"));
  assert.deepEqual(batches.flatMap(item => [item.exit, ...item.more]).sort(), chainNodes.slice(1).map(node => node.id).sort());
  chainNodes.length = original;
  await page.evaluate(() => refresh());
}

async function checkChain(page, calls, fixed, status, pause) {
  await page.locator('nav a[href="#routes"]').click();
  const enabled = page.locator("#chain-enabled");
  const save = page.locator("#chain-save");
  const single = page.locator("#egress-select");
  const rules = page.locator("#route-rules");
  const proxyOnly = page.locator("#route-fixed");
  await save.waitFor({state: "visible"});
  await page.waitForFunction(() => state.chainCatalog && !state.pending);
  assert.equal(await page.locator("#view-routes .panel").count(), 1);
  assert.equal(await page.locator("#view-routes [name=route-mode]").count(), 2);
  assert.equal(await page.locator(".route-submit button:visible").count(), 1);
  assert.equal(await page.locator('nav a[href="#nodes"], #view-nodes').count(), 0);
  assert(await page.locator("#route-nodes").isVisible());
  assert.equal(await proxyOnly.isChecked(), fixed);
  assert.equal(await rules.isChecked(), !fixed);
  assert.equal(await single.isVisible(), fixed);
  assert(await page.locator("#chain-pickers").isHidden());
  await rules.check();
  assert(await single.isHidden());
  assert.match(await page.locator("#route-explanation").innerText(), /DIRECT/);
  await proxyOnly.check();
  assert(await single.isVisible());
  assert.equal(await single.inputValue(), fixed ? ids[1] : "");
  assert(await save.isDisabled());
  await enabled.check();
  assert(await page.locator("#route-nodes").isVisible());
  assert(await page.locator("#browse-entry").isChecked());
  const rows = page.locator("#node-list .data-row");
  assert.equal(await rows.count(), chainNodes.length);
  assert(await page.locator("#speed-all-nodes").isEnabled());
  assert(await page.locator("#test-all-nodes").isEnabled());
  await rows.nth(5).locator("[data-measure=delay]").click();
  await page.locator('#confirmation [value="continue"]').click();
  await rows.nth(5).getByText("64 ms").waitFor();
  assert.equal(calls.at(-1).entry, chainNodes[5].id);
  assert(!("exit" in calls.at(-1)));
  assert.match(await rows.nth(5).innerText(), /64 ms/);
  assert.equal(await page.locator("#chain-entry").inputValue(), "");
  await page.locator("#browse-exit").check();
  assert(await page.locator("#test-all-nodes").isDisabled());
  await page.locator("#browse-entry").check();
  assert(await single.isHidden());
  await page.locator("#chain-entry-filter").fill("aur");
  assert.equal(await page.locator("#chain-entry option").count(), 2);
  await rows.first().locator("button").last().click();
  assert.equal(await page.locator("#chain-entry").inputValue(), ids[0]);
  await page.locator("#chain-exit").selectOption(ids[0]);
  assert(await page.locator("#chain-exit-test [data-measure=delay]").isDisabled());
  assert(await page.locator("#chain-entry-test [data-measure=delay]").isDisabled());
  assert(await save.isDisabled());
  await page.locator("#chain-exit").selectOption(ids[2]);
  const before = calls.length;
  const test = async (selector, kind, cancel = false) => {
    await page.locator(selector + " [data-measure=" + kind + "]").click();
    assert.match(await page.locator("#confirmation").innerText(), /本机公网 IP|public IP/);
    if (kind === "speed") assert.match(await page.locator("#confirmation").innerText(), /1\.5 MiB/);
    const started = !cancel && page.waitForRequest(req => req.url().endsWith("/api/action"));
    await page.locator('#confirmation [value="' + (cancel ? "cancel" : "continue") + '"]').click();
    if (!cancel) {
      await started;
      await page.waitForFunction(([selector, kind]) => !state.pathJob && document.querySelector(selector + " output").textContent
        .includes(kind === "speed" ? "Mbps" : " ms"), [selector, kind]);
    }
  };
  await test("#chain-entry-test", "delay", true);
  assert.equal(calls.length, before);
  await test("#chain-entry-test", "delay");
  assert.deepEqual(calls.at(-1), {action: "speed.measure", direction: "delay", entry: ids[0],
    sample: "batch", generation: status.speed_binding, binding: ids[2]});
  await test("#chain-exit-test", "speed");
  assert.deepEqual(calls.slice(before + 1), ["download", "upload"].map(direction =>
    ({action: "speed.measure", direction, entry: ids[0], exit: ids[2],
      sample: "batch", generation: status.speed_binding, binding: ids[2]})));
  assert.match(await page.locator("#chain-exit option:checked").innerText(), /Mbps/);
  await page.locator("#chain-entry-filter").fill("Gemini");
  assert.doesNotMatch(await page.locator("#chain-exit option:checked").innerText(), /Mbps/);
  await page.locator("#chain-entry-filter").fill("");
  await page.locator("#chain-entry").selectOption(ids[1]);
  assert.doesNotMatch(await page.locator("#chain-exit-picker").innerText(), /Mbps/);
  await page.locator("#chain-entry").selectOption(ids[0]);
  assert.match(await page.locator("#chain-exit-test").innerText(), /Mbps/);
  await page.locator("#chain-independent").check();
  assert(await save.isDisabled());
  await page.locator("#chain-identity").selectOption(ids[1]);
  await page.locator("#chain-separate").check();
  assert(await save.isDisabled());
  await page.locator("#chain-identity_entry").selectOption(ids[0]);
  assert(await save.isDisabled());
  await page.locator("#chain-identity_entry").selectOption(reserve);
  assert(await save.isEnabled());
  assert(await page.locator("#browse-identity_entry").isVisible());
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await test("#chain-identity-test", "delay");
  assert.equal(calls.at(-1).entry, reserve);
  assert.equal(calls.at(-1).exit, ids[1]);
  await page.locator("#browse-identity_entry").check();
  await page.locator("#chain-separate").uncheck();
  assert(await page.locator("#browse-exit").isChecked());
  assert(await page.locator("#chain-identity_entry-picker").isHidden());
  assert.doesNotMatch(await page.locator("#chain-identity-test").innerText(), / ms/);
  const backups = page.locator("#chain-entry-backup");
  assert.deepEqual(await backups.locator("option").evaluateAll(options => options.map(option => option.value)),
    ["", reserve, chainNodes[4].id]);
  assert(!await page.evaluate(() => sameServerCountry(state.chainCatalog.nodes[0],
    {source: "one", location: {country: "US", region: "California", city: "Los Angeles"}})));
  assert.match(await page.locator("#chain-entry-location").innerText(), /JP.*Tokyo.*Shibuya/);
  await backups.selectOption(reserve);
  await backups.selectOption(chainNodes[4].id);
  assert(await page.locator("#chain-exit-backup").isDisabled());
  await page.locator("#chain-entry-backups li > button").last().click();
  await page.locator("#chain-entry-backups li > button").click();
  assert(await page.locator("#chain-exit-backup").isEnabled());
  await backups.selectOption(reserve);
  assert(await single.isDisabled());
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await rules.check();
  if (!fixed) {
    await save.click();
    await page.locator('#confirmation [value="continue"]').click();
    await page.waitForFunction(() => /分流规则组|rule group/.test(document.querySelector("#notice").textContent));
    assert.doesNotMatch(await page.locator("#notice").innerText(), /来源或路由已更新|source or route changed/);
    assert.equal(calls.at(-1).mode, "rules");
    await proxyOnly.check();
  }
  await save.click();
  assert.match(await page.locator("#confirmation").innerText(), /Dawn/);
  assert.match(await page.locator("#confirmation").innerText(), /本机公网 IP|public IP/);
  await page.locator('#confirmation [value="continue"]').click();
  await page.waitForFunction(() => document.querySelector("#chain-identity-status").textContent.includes("Gemini"));
  assert.deepEqual(calls.at(-1), {action: "proxy.routing", mode: fixed ? "rules" : "proxy-only", binding: ids[2],
    chain: "on", entry: ids[0], exit: ids[2], identity: ids[1], entry_backup: [reserve]});
  await page.evaluate(() => refresh());
  await page.evaluate(() => refresh());
  assert.match(await page.locator("#chain-status").innerText(), /Aurora.*Orion/);
  assert.match(await page.locator("#chain-recovery").innerText(), /国家或地区不同|country or region mismatch/i);
  assert.match(await page.locator("#chain-recovery").innerText(), /下次重试|Next retry/);
  assert.match(await page.locator("#chain-checks").innerText(), /仅 IPv4 已核实|IPv4 only verified/);
  assert.match(await page.locator("#chain-entry-backups").innerText(), /Dawn/);
  assert.match(await page.locator("#chain-checks").innerText(), /IPv6 探测超时|IPv6 probe timed out/);
  assert.match(await page.locator("#chain-checks").innerText(), /不会改走直连|never retries over a direct connection/);
  assert.match(await page.locator("#chain-identity-status").innerText(), /当前已放行|Traffic allowed/);
  assert.match(await page.locator("#chain-checks").innerText(), /城市不一致|cities differ/);
  const previousFetch = status.source_fetch;
  const previousRefresh = status.profile_refresh;
  status.source_fetch = {result: "deferred", at: 1700000000};
  status.profile_refresh = {result: "restored"};
  await page.evaluate(() => refresh({full: false}));
  assert.match(await page.locator("#overview-source-schedule").textContent(), /双跳期间暂停|Paused while chaining/);
  assert.match(await page.locator("#overview-source-result").textContent(), /已恢复|restored/);
  assert.match(await page.locator("#source-schedule").textContent(), /切回单跳|Switch to a single hop/);
  assert.equal(await page.locator("#source-detail").textContent(), "");
  assert(await page.locator("#refresh-source").isDisabled());
  status.source_fetch = {result: "failed", at: 1700000000, http_status: 503};
  status.profile_refresh = {result: "fallback", reason: "authorization-required"};
  await page.evaluate(() => refresh({full: false}));
  assert.match(await page.locator("#source-detail").textContent(),
    /上次下载.*失败.*HTTP 503.*管理员授权|Last download.*failed.*HTTP 503.*operator authorization/);
  assert.match(await page.locator("#overview-source-schedule").textContent(), /双跳期间暂停|Paused while chaining/);
  status.source_fetch = previousFetch;
  status.profile_refresh = previousRefresh;
  status.chain_recovery = {result: "ready-ipv4", at: 1700000060};
  await page.evaluate(() => refresh());
  assert.match(await page.locator("#chain-recovery").innerText(), /已记录出口基准|Exit references ready/);
  assert.doesNotMatch(await page.locator("#chain-recovery").innerText(), /下次重试|Next retry/);
  assert.match(await page.locator("#chain-fault").innerText(), /Dawn/);
  assert.doesNotMatch(await page.locator("#chain-exit-test").innerText(), /Mbps/);
  await checkChainList(page, calls, status, pause);
  await test("#chain-entry-backups", "delay");
  assert.equal(calls.at(-1).entry, reserve);
  assert(!("exit" in calls.at(-1)));
  await test("#chain-identity-test", "speed");
  assert.equal(calls.at(-1).entry, ids[0]);
  assert.equal(calls.at(-1).exit, ids[1]);
  assert.equal(calls.at(-1).binding, ids[0]);
  // Replacing the core invalidates results and stops a batch before the next request.
  const release = pause();
  const first = page.waitForRequest(req => req.url().endsWith("/api/action"));
  const offset = calls.length;
  await page.locator("#speed-all-nodes").click();
  await page.locator('#confirmation [value="continue"]').click();
  assert.equal((await first).postDataJSON().direction, "download");
  status.speed_binding = status.speed_binding === ids[0] ? ids[1] : ids[0];
  await page.evaluate(() => refresh());
  release();
  assert(await page.locator("#speed-progress").isHidden());
  assert.equal(calls.length, offset + 3);
  assert(calls.slice(offset).every(item => item.direction === "download"));
  assert.doesNotMatch(await page.locator("#chain-identity option:checked").innerText(), /Mbps/);
  assert.doesNotMatch(await page.locator("#chain-entry-backups").innerText(), /64 ms/);
  const resume = pause();
  const started = page.waitForRequest(req => req.url().endsWith("/api/action"));
  await page.locator("#chain-exit-test [data-measure=speed]").click();
  await page.locator('#confirmation [value="continue"]').click();
  assert.equal((await started).postDataJSON().direction, "download");
  await page.locator("#chain-exit-test button").click();
  resume();
  await page.evaluate(() => refresh());
  assert.equal(calls.at(-1).direction, "download");
  assert.doesNotMatch(await page.locator("#chain-exit-test").innerText(), /Mbps/);
  assert.match(await page.locator("#chain-entry-location").innerText(), /首次实测|original observation/i);
  assert(await enabled.isChecked());
  assert.equal(await proxyOnly.isChecked(), !fixed);
  if (await page.locator('html[lang="en"]').count()) {
    assert.doesNotMatch(await page.locator(".route-editor").innerText(), /[\u4e00-\u9fff]/);
  }
  assert(await single.isHidden());
  assert(await save.isDisabled());
  assert.match(await page.locator("#route-live").innerText(), /双跳|Two hops/);
  assert.match(await page.locator("#route-live").innerText(), /MicroVM/);
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.locator("#chain-separate").check();
  await page.locator("#chain-identity_entry").selectOption(chainNodes[5].id);
  await save.click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /Other supplier.*Gemini/);
  await page.locator('#confirmation [value="continue"]').click();
  await page.waitForFunction(() => !state.pending && state.status.chain?.identity_entry);
  assert.equal(calls.at(-1).identity_entry, chainNodes[5].id);
  assert.match(await page.locator("#chain-identity-status").innerText(), /Other supplier.*Gemini/);
  assert(await save.isDisabled());
  await page.locator("#chain-separate").uncheck();
  await save.click();
  await page.locator('#confirmation [value="continue"]').click();
  await page.waitForFunction(() => !state.pending && !state.status.chain?.identity_entry);
  assert.equal(calls.at(-1).identity_entry, "follow");
  assert.match(await page.locator("#chain-identity-status").innerText(), /Aurora.*Gemini/);
  if (fixed) {
    Object.assign(status, {mode: "blocked", ready: false, identity_ready: false});
    await page.evaluate(() => refresh());
    assert.match(await page.locator("#mode-detail").textContent(), /双跳验证未通过|Chain verification failed/);
    assert(await page.locator("#recovery").isHidden());
    assert(await page.locator("#chain-entry-test [data-measure=delay]").isEnabled());
    assert.equal(await page.locator("[data-measure=web-delay]:visible").count(), 0);
    assert(await page.locator("#speed-all-nodes").isEnabled());
    assert(await page.locator("#test-all-nodes").isEnabled());
    assert(await page.locator("#node-list [data-measure]:enabled").count() > 0);
    assert(!await page.locator("#retry-route").evaluate(button => button.hidden));
    await page.evaluate(() => { state.action = "proxy.on"; setPending(true); });
    assert(await page.locator("#chain-entry-test [data-measure=speed]").isEnabled());
    assert(await save.isDisabled());
    await page.evaluate(() => { state.action = "proxy.off"; setPending(true); });
    assert(await page.locator("#test-all-nodes").isDisabled());
    await page.evaluate(() => { state.action = null; setPending(false); });
    await page.locator("#test-all-nodes").click();
    await page.locator('#confirmation [value="continue"]').click();
    await page.waitForFunction(() => !state.pathJob && state.pathSamples.size > 1);
    assert(await save.isEnabled());
  }
  const count = calls.length;
  await enabled.uncheck();
  assert.equal(await proxyOnly.isChecked(), !fixed);
  assert(await page.locator("#chain-pickers").isHidden());
  await proxyOnly.check();
  assert.equal(await single.inputValue(), fixed ? ids[1] : "");
  assert.equal(await save.isDisabled(), !fixed);
  assert.match(await save.innerText(), /返回固定出口|Return to Fixed egress/);
  await rules.check();
  assert(await single.isHidden());
  assert.match(await save.innerText(), /返回规则路由|Return to Rule routing/);
  assert.match(await page.locator("#route-live").innerText(), fixed ? /流量已阻断|Traffic blocked/ : /双跳|Two hops/);
  assert.match(await page.locator("#route-preview").innerText(), /单跳|Single hop/);
  await save.click();
  assert.match(await page.locator("#confirmation-copy").innerText(), /DIRECT/);
  await page.locator('#confirmation [value="cancel"]').click();
  assert.equal(calls.length, count);
  assert.match(await page.locator("#chain-status").innerText(), /Aurora.*Orion/);
  const wide = page.viewportSize().width > 600;
  const exit = wide ? (fixed ? ids[1] : null) : ids[0];
  if (exit) {
    await proxyOnly.check();
    if (!wide) await single.selectOption(exit);
  }
  await save.click();
  await page.locator('#confirmation [value="continue"]').click();
  await page.waitForFunction(() => !state.status.chain && !state.pending);
  assert.deepEqual(calls.at(-1), {action: "proxy.routing", mode: exit ? "proxy-only" : "rules", binding: ids[0],
    chain: "off", ...(exit ? {egress: exit} : {})});
  assert.equal(await single.isVisible(), Boolean(exit));
  assert.match(await page.locator("#route-live").innerText(), /单跳|Single hop/);
  assert.match(await page.locator("#overview-source-schedule").textContent(), /按计划检查|Scheduled/);
  assert.equal(await page.locator("#source-schedule").textContent(), "");
  assert(await page.locator("#refresh-source").isEnabled());
  status.source_schedule = "waiting-stable";
  await page.evaluate(() => refresh({full: false}));
  assert.match(await page.locator("#source-schedule").textContent(), /等待代理稳定|Waiting for a stable proxy/);

  // A regular single-hop edit must not send chain fields or reuse an old binding.
  await page.waitForFunction(() => state.chainCatalog && !state.chainCatalog.chain);
  if (exit) {
    await rules.check();
  } else {
    await proxyOnly.check();
    await single.selectOption(ids[1]);
  }
  await save.click();
  await page.locator('#confirmation [value="continue"]').click();
  await page.waitForFunction(expected => state.status.routing_applied === expected && !state.pending,
    exit ? "rules" : "proxy-only");
  assert.deepEqual(calls.at(-1), {action: "proxy.routing", ...(exit ? {mode: "rules"}
    : {mode: "proxy-only", binding: ids[2], egress: ids[1]})});
}

async function check(browser, {fixed, language, width}) {
  const page = await browser.newPage({viewport: {width, height: 900}, reducedMotion: "reduce"});
  page.setDefaultTimeout(8500);
  const errors = [], calls = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const status = {mode: "proxy", ready: true, source_schedule: "scheduled", delay_target: "delay.fixture.example", isolation_backend: "microvm", routing_applied: fixed ? "proxy-only" : "rules",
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
  let rejectStrict = false;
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
      "/api/egress": {binding: status.chain?.identity_entry ? ids[1] : status.chain ? ids[0] : ids[2], nodes}, "/api/sources": sources,
      "/api/chain": {binding: status.chain?.identity_entry ? ids[1] : status.chain ? ids[0] : ids[2], nodes: chainNodes, mode: status.routing_applied,
        observed: status.chain && {entry: tokyo},
        chain: status.chain, identity_entry_preference: status.chain?.identity_entry, identity_preference: status.chain?.identity, single_egress: fixed ? ids[1] : null},
      "/api/rule-egress": rule,
    }[name];
    if (name === "/api/rule-egress" && !rule.group) {
      return route.fulfill({status: 503, json: {ok: false, error: "controller-unavailable"}});
    }
    if (name === "/api/action") {
      const body = route.request().postDataJSON();
      calls.push(body);
      if (body.action === "proxy.routing") {
        if (!fixed && body.chain === "on" && body.mode === "rules") {
          return route.fulfill({status: 409, json: {ok: false, error: "ambiguous-chain-rules"}});
        }
        const {entry, exit, identity} = body;
        Object.assign(status, {mode: "proxy", ready: true,
          source_schedule: body.chain === "on" ? "paused-chain" : "scheduled",
          chain: body.chain === "on" ? {entry, exit, identity, backups: {entry: body.entry_backup},
            identity_entry: body.identity_entry === "follow" ? undefined : body.identity_entry} : null,
          routing_applied: body.mode, routing_requested: body.mode, egress_requested: exit || body.egress,
          identity_ready: true, chain_recovery: {role: "entry", result: "different", at: 1700000000, next_retry: 1700000060},
          chain_checks: {at: 1700000000, phase: "baseline", checks: {entry: "ok", exit: "ok-ipv4", identity: "ipv6-timeout"},
            city_issues: {entry: "family-mismatch"}},
          chain_fault: {at: 1699999900, role: "entry", issue: "unreachable", node: reserve},
          routing_epoch: status.routing_epoch + 1});
        return route.fulfill({json: {ok: true, result: {result: "applied"}}});
      }
      if (body.action === "nodes.use") {
        if (body.group === "lf-remote" && rejectStrict) {
          return route.fulfill({status: 503, json: {ok: false, error: "controller-unavailable"}});
        }
        groups.find(group => group.name === body.group).selected = body.name;
        if (body.group === appGroup) rule.node = body.name;
        return route.fulfill({json: {ok: true, result: {selected: body.name}}});
      }
      if (body.action === "nodes.delay") {
        return route.fulfill({json: {ok: true, result: body.name === "Orion" ?
          {delay: null, reason: "timeout", primary: "timeout", fallback: true} : {delay: 32}}});
      }
      if (hold) await hold;
      if (body.action === "speed.measure" && body.entry) {
        if (body.direction === "download" && body.exit === reserve) {
          return route.fulfill({status: 409, json: {ok: false, error: "overlapping-chain-endpoints"}});
        }
        if (body.direction === "web-delay") {
          return route.fulfill({json: {ok: true, result: {delay: 78}}});
        }
        if (body.direction !== "delay") {
          return route.fulfill({json: {ok: true, result: {status: "ok", mbps: 24.25, setup_ms: 43}}}).catch(() => {});
        }
      }
      if (body.action === "speed.measure" && body.direction === "delay") {
        const delay = id => id === chainNodes[4].id ? {delay: null, reason: "timeout", primary: "tls-certificate", fallback: true}
          : {delay: 64, fallback: id === chainNodes[5].id};
        const primary = body.exit || body.entry || body.id;
        const result = body.more ? {results: [primary, ...body.more].map(delay)} : delay(primary);
        return route.fulfill({json: {ok: true, result}}).catch(() => {});
      }
      if (body.action === "nodes.delay-group") {
        return route.fulfill({json: {ok: true, result: {delays: {Aurora: 41, Gemini: null},
          sessions: body.recovery ? {Aurora: {delay: 41}, Gemini: {delay: null, reason: "node-auth"},
            Orion: {delay: null, reason: "budget"}} : undefined}}});
      }
      result = single ? single[body.direction] : body.direction === "upload" && (body.id === ids[0] || body.name === "Aurora")
        ? {status: "timeout"} : {status: "ok", mbps: 16.75, setup_ms: 34};
    }
    await route.fulfill({json: {ok: true, result}}).catch(() => {});
  });
  try {
    await page.goto("http://console.invalid/#nodes");
    if (!fixed) await checkPairing(page, width, language);
    await page.waitForURL("**/#routes");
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
      const transfers = calls.filter(item => fixed ? item.id === node.id : item.name === node.name);
      assert.deepEqual(transfers[i % 2], {action: "speed.measure", generation: ids[0], sample: "batch",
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
      const earlierFetch = status.source_fetch;
      status.profile_refresh = {result: "fallback", reason: "authorization-required",
        selection_issues: {"lf-remote": "members-changed", MATCH: "default-changed"}};
      status.source_fetch = {result: "downloaded"};
      await page.evaluate(() => refresh());
      assert.match(await page.locator("#overview-source-result").textContent(), cn ? /管理员授权/ : /operator authorization/);
      assert.match(await page.locator("#source-detail").textContent(), cn
        ? /已下载.*管理员授权.*lf-remote.*组成员.*MATCH.*默认选择/
        : /downloaded.*operator authorization.*lf-remote.*membership.*MATCH.*default selection/);
      delete status.profile_refresh;
      status.source_fetch = {result: "downloaded", application: "exit-deferred", selection_issues: {MATCH: "choice-missing"}};
      await page.evaluate(() => refresh());
      assert.match(await page.locator("#source-detail").textContent(), cn ? /MATCH 原选择不在候选中/ : /MATCH selected member absent/);
      status.source_fetch = earlierFetch;
      await page.evaluate(() => refresh());
      assert.match(await page.locator("#node-checks").innerText(), /MATCH Aurora.*lf-remote Orion.*lf-dns Aurora/);
      assert.match(await page.locator("#node-checks").innerText(), cn ? /2 个备选.*出口国家或地区不同/ : /2 alternatives.*exit countries or regions differ/);
      Object.assign(status.last_proxy_health, {managed_dns_ok: false, data_plane_ok: true, dns_recovery: "cold-validator",
        dns_candidates_ok: 1, dns_survey_ok: 1, dns_survey_tested: 7, dns_survey_total: 119, failure_stages: ["validator-dns"]});
      await page.evaluate(() => refresh());
      assert.match(await page.locator("#node-checks").innerText(), cn
        ? /严格入口 HTTP 已通过.*受管 DNS 未通过.*DoH 会话已建立.*本轮有 1 个 DNS 备选.*近期 DNS 候选已测 7\/119/
        : /Strict HTTP Passed.*Managed DNS Failed.*DoH session established.*DNS alternatives.*round: 1.*Recent DNS sessions.*7\/119/);
      assert.match(await page.locator("#overview-transport").textContent(), cn ? /已通过/ : /Passed/);
      assert.match(await page.locator("#overview-managed-dns").textContent(), cn ? /未通过/ : /Failed/);
      assert.match(await page.locator("#node-group-help").innerText(), cn ? /切换并恢复.*lf-remote/ : /Switch & recover.*lf-remote/);
      const missing = await page.evaluate(() => failureSummary({...state.status, reason: "core-gone"}));
      assert.match(missing, cn ? /匹配的核心进程/ : /core matches/);
      assert.equal(await page.locator("#node-list .data-row").last().locator("button").count(), 3);
      assert.doesNotMatch(await first.innerText(), /23 ms/);
      await page.locator("#test-paths").click();
      await page.waitForFunction(() => /MATCH Aurora.*32 ms/.test(document.querySelector("#node-checks").innerText));
      assert.match(await page.locator("#node-checks").innerText(), /lf-remote Orion.*DoH.*lf-dns Aurora.*32 ms/);
      assert.match(await page.locator("#node-checks").innerText(), cn ? /DoH 会话未建立.*HTTPS 会话超时/ : /DoH session failed.*HTTPS session timed out/);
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
      await page.waitForFunction(() => document.querySelector("#node-checks").textContent.includes("lf-remote Gemini"));
      assert.deepEqual(calls.slice(14), [{action: "nodes.delay-group", group: appGroup, recovery: true},
        {action: "nodes.use", group: appGroup, name: "Gemini"},
        {action: "nodes.use", group: "lf-remote", name: "Gemini"}]);
      assert.equal(groups[1].selected, "Aurora");
      assert.match(await page.locator("#notice").innerText(), cn ? /完整验证通过后/ : /after full verification/);
      release();
      await page.waitForSelector("#test-all-nodes:enabled");
      assert.match(await first.innerText(), /41 ms/);
      assert.match(await second.innerText(), cn ? /节点拒绝认证/ : /Node rejected authentication/);
      await page.evaluate(() => refresh());
      assert.match(await first.innerText(), /41 ms/);
      await first.locator("button").nth(2).click();
      await page.waitForFunction(() => document.querySelector("#node-checks").textContent.includes("MATCH Aurora"));
      assert.equal(groups[0].selected, "Gemini");
      assert.deepEqual(calls.at(-1), {action: "nodes.use", group: appGroup, name: "Aurora"});
      await first.locator("button").last().click();
      await page.waitForFunction(() => document.querySelector("#node-checks").textContent.includes("lf-remote Aurora"));
      assert.deepEqual(calls.at(-1), {action: "nodes.use", group: "lf-remote", name: "Aurora"});
      rejectStrict = true;
      await second.locator("button").last().click();
      await page.waitForFunction(() => document.querySelector("#notice").dataset.kind === "error");
      assert.match(await page.locator("#notice").innerText(), cn ? /严格入口尚未确认/ : /strict selection is unconfirmed/);
      assert.equal(groups[2].selected, "Gemini");
      assert.equal(groups[0].selected, "Aurora");
      rejectStrict = false;
      for (const family of ["ipv4", "ipv6"]) {
        status.last_proxy_health.exit_check = family + "-unavailable";
        await page.evaluate(() => refresh());
        assert.match(await page.locator("#node-checks").innerText(), new RegExp("IPv" + family.at(-1)));
      }
      status.last_proxy_health.exit_check = "ready-ipv4";
      await page.evaluate(() => refresh());
      assert.match(await page.locator("#node-checks").innerText(), cn ? /仅核实了 IPv4/ : /over IPv4 only/);
      status.node_generation = ids[2];
      await page.evaluate(() => refresh());
      assert.doesNotMatch(await first.innerText(), /41 ms/);
      Object.assign(status, healthy);
      await page.evaluate(() => refresh());
    }
    // Separate row actions can be in flight at the same time, even in C.
    const beforeTests = {...status};
    Object.assign(status, {mode: "blocked", ready: false, speed_binding: ids[2],
      routing_requested: fixed ? "proxy-only" : "rules"});
    await page.evaluate(() => refresh());
    const offset = calls.length;
    hold = new Promise(resolve => { release = resolve; });
    await speed.click();
    const next = page.locator("#node-list .data-row").nth(1);
    await page.waitForFunction(() => state.speedJob?.busy.size === 1);
    assert(await next.locator("button").first().isEnabled());
    assert(await next.locator("button").nth(1).isEnabled());
    await next.locator("button").first().click();
    await page.waitForFunction(() => state.speedJob?.busy.size === 2);
    release();
    await page.waitForFunction(() => !state.speedJob);
    assert.deepEqual(calls.slice(offset).map(item => item.direction).sort(), ["download","download","upload","upload"]);
    if (fixed) {
      await page.locator("#test-all-nodes").click();
      await page.waitForFunction(() => !state.speedJob && state.exitDelays.size === 3);
      assert.match(await first.innerText(), /64 ms/);
    } else {
      await picker.selectOption("");
      await page.locator("#test-all-nodes").click();
      await page.waitForFunction(() => !state.delayJob && state.delays.has("Aurora"));
      assert.deepEqual(calls.at(-1), {action: "nodes.delay-group", group: "lf-remote", recovery: true});
      assert.match(await page.locator("#notice").innerText(), cn ? /本轮未测 1 个/ : /Skipped 1/);
      await picker.selectOption(appGroup);
    }
    await page.locator('nav a[href="#overview"]').click();
    await page.locator("#retry-route").click();
    assert.match(await page.locator("#confirmation-copy").innerText(), /验证通过前|stay blocked/);
    await page.locator('#confirmation [value="cancel"]').click();
    Object.assign(status, beforeTests);
    await page.evaluate(() => refresh());
    await checkOverview(page, fixed);
    if (language === "en") await checkPointClouds(page);
    if (language === "en" && width === 1440) await checkTerrain(page);
    if (!fixed && language === "en") await checkInstrumentMotion(page);
    await checkChain(page, calls, fixed, status, () => {
      let resume;
      hold = new Promise(resolve => { resume = resolve; });
      return resume;
    });
    assert.deepEqual(errors, []);
    console.log(language, width, fixed ? "proxy-only" : "rules", "passed");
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
