// Offline Playwright checks. Use --webgl on a WebGL 2 capable Firefox
// display (including Xvfb with Mesa) or --canvas with headless Chromium.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium, firefox} = require("playwright");

const assets = path.resolve(__dirname, "../../../system/programs/mihomo/webui/static");
const webgl = process.argv.includes("--webgl");
const csp = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'";

async function optics(page) {
  const {capture, escape, maxError} = await page.evaluate(async () => {
    const {photonTable} = await import("/space-remnants.js");
    const {angles, table, escape, impactStep, angleStep} = photonTable(64);
    // Check capture on the inner side of the photon sphere and the
    // first integral (du/dφ)² + u²(1 - 2u) = b⁻² along escaping rays.
    const rows = [5.3, 6, 10, 20, 30].map(b => Math.round(b / impactStep));
    let maxError = 0;
    for (const row of rows) {
      const b = row * impactStep;
      for (let col = 1; col < angles - 1; col++) {
        const i = row * angles + col;
        if (!table[i + 1]) break;
        const u = table[i];
        const v = (table[i + 1] - table[i - 1]) / (2 * angleStep);
        maxError = Math.max(maxError, Math.abs(b * b * (v * v + u * u * (1 - 2 * u)) - 1));
      }
    }
    return {capture: escape[Math.round(5.19 / impactStep)], escape: rows.map(i => escape[i]), maxError};
  });
  assert.equal(capture, 0);
  assert.ok(escape.every((angle, i) => angle > 0 && (!i || angle < escape[i - 1])));
  assert.ok(maxError < .0001, String(maxError));
  console.log("Escape angles and maximum relative error", escape, maxError);
}

// Render the same view with black and white far fields. Exclusion zones
// must be independent of every background pixel, even in gaps in the rings.
async function occlusion(page) {
  const results = await page.evaluate(async () => {
    const {spaceGL} = await import("/space-gl.js");
    const {solarPositions} = await import("/space-planets.js");
    const canvas = document.createElement("canvas");
    const w = canvas.width = 720, h = canvas.height = 420;
    const seed = 10302, time = 3.6;
    const orbit = solarPositions(seed)(time);
    const inSystem = (x, y) => {
      if (Math.hypot(x, y) < .35) return true;
      for (let i = 0; i < orbit.length; i += 4) {
        const radius = orbit[i + 3] * (i === 20 ? 2.36 : 1.2);
        if (Math.hypot(x - orbit[i], y - orbit[i + 1]) <= radius) return true;
      }
      return false;
    };
    const masks = {
      "red-giant": (x, y) => Math.hypot(x, y) < .82,
      "black-hole": (x, y) => Math.hypot(x, y) < 1.14,
      "neutron-star": (x, y) => Math.hypot(x, y) < .71,
      "solar-system": inSystem,
      saturn: (x, y) => {
        const c = Math.cos(.373), s = Math.sin(.373);
        return Math.hypot(x, y) < .51 || Math.hypot(c * x - s * y, (s * x + c * y) / .361) < 1.18;
      },
    };
    const results = [];
    for (const [id, mask] of Object.entries(masks)) {
      const renderer = spaceGL(canvas, {id, seed});
      const gl = canvas.getContext("webgl2");
      const view = {x: w / 2, y: h / 2, unit: 195, ratio: 1, roll: 0, sinPitch: .07};
      renderer.draw(time, view);
      // Replace only uSky, leaving the material, camera and time intact.
      const sample = (value, at = time) => {
        const pixels = new Uint8Array(w * h * 4).fill(value);
        gl.activeTexture(gl.TEXTURE1);
        gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
        renderer.draw(at, view);
        gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
        return pixels;
      };
      const black = sample(0), white = sample(255);
      // At a fixed camera and with the sky disabled, check the visible
      // atmosphere and unobscured ring plane separately over two seconds.
      const later = id === "saturn" ? sample(0, time + .6) : null;
      const motion = {globe: [0, 0], rings: [0, 0]};
      let covered = 0, leaks = 0, changed = 0;
      for (let i = 0; i < w * h; i++) {
        const x = (i % w + .5 - view.x) / view.unit;
        const y = (view.y - Math.floor(i / w) - .5) / view.unit;
        const offset = i * 4;
        if (later) {
          const c = Math.cos(.373), s = Math.sin(.373);
          const u = (c * x - s * y) / .498, v = (s * x + c * y) / .498;
          const r = Math.hypot(u, v / .361);
          const part = Math.hypot(u, v) < .8 && (v < 0 || r < 1) ? motion.globe
            : Math.hypot(u, v) > 1.05 && r > 1.54 && r < 1.94 ? motion.rings : null;
          if (part) {
            part[0]++;
            if (Math.abs(black[offset+1] - later[offset+1]) >= 6) part[1]++;
          }
        }
        const differs = Math.abs(black[offset] - white[offset]) > 1
          || Math.abs(black[offset + 1] - white[offset + 1]) > 1
          || Math.abs(black[offset + 2] - white[offset + 2]) > 1;
        if (mask(x, y)) {
          covered++;
          if (differs) leaks++;
        } else if (differs) changed++;
      }
      const fraction = ([count, moved]) => moved / count;
      results.push({id, covered, changed, leaks, error: gl.getError(),
        ...(later && {globe: fraction(motion.globe), rings: fraction(motion.rings)})});
      renderer.dispose();
    }
    return results;
  });
  for (const row of results) {
    assert.ok(row.covered > 1000 && row.changed > 1000 && !row.leaks && !row.error, JSON.stringify(row));
  }
  console.table(results);
  const saturn = results.find(row => row.id === "saturn");
  assert.ok(saturn.globe > .18 && saturn.rings > .32, "both Saturn and the rings must rotate");
}

async function check(browser) {
  const page = await browser.newPage({
    viewport: {width: 960, height: 600}, deviceScaleFactor: 1.5, reducedMotion: "reduce",
  });
  page.setDefaultTimeout(18000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.text().startsWith("Space ")) errors.push(message.text());
  });
  await page.addInitScript(useGL => {
    sessionStorage.setItem("mihomo-space-scenes", JSON.stringify({remaining: ["saturn"]}));
    if (!useGL) {
      const original = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (kind, options) {
        return kind === "webgl2" ? null : original.call(this, kind, options);
      };
    }
  }, webgl);
  const language = webgl ? "zh" : "en";
  const index = fs.readFileSync(path.join(assets, "index.html"), "utf8")
    .replace("<html ", '<html data-background="space" data-language="' + language + '" ');
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === "http://console.invalid") {
      if (url.pathname === "/") return route.fulfill({contentType: "text/html", body: index, headers: {"Content-Security-Policy": csp}});
      if (url.pathname.startsWith("/api/")) return route.fulfill({json: {ok: true, result: {}}});
      const file = path.join(assets, path.basename(url.pathname));
      if (fs.existsSync(file)) return route.fulfill({path: file});
      if (url.pathname === "/favicon.ico") return route.fulfill({status: 204});
    }
    errors.push(url.pathname);
    return route.abort();
  });

  await page.goto("http://console.invalid/");
  await optics(page);
  if (webgl) await occlusion(page);
  await page.click("#space-open");
  const stage = page.locator("#space-viewer[open] .space-stage[data-ready=true]");
  const frame = () => stage.evaluate(element => {
    const canvas = element.querySelector("canvas");
    const preview = document.querySelector(".space-preview");
    const {data} = preview.getContext("2d").getImageData(0, 0, preview.width, preview.height);
    let light = 0, dark = 0;
    for (let i = 0; i < data.length; i += 4) {
      const peak = Math.max(data[i], data[i + 1], data[i + 2]);
      if (peak > 115) light++;
      if (peak < 50) dark++;
    }
    const expectedWidth = Math.round(element.getBoundingClientRect().width * devicePixelRatio);
    const error = element.dataset.renderer === "webgl2" ? canvas.getContext("webgl2").getError() : 0;
    return {...element.dataset, width: canvas.width, expectedWidth, error, light, dark};
  });
  const current = () => stage.getAttribute("data-scene");
  const seen = new Set();
  assert.equal(await current(), "saturn");
  assert.equal(await page.textContent("#space-name"), webgl ? "土星" : "Saturn");
  for (let i = 0; i < 7; i++) {
    const result = await frame();
    assert.equal(result.renderer, webgl ? "webgl2" : "canvas", errors.join("\n"));
    assert.equal(result.error, 0, result.scene);
    assert.equal(result.width, result.expectedWidth);
    assert.ok(result.light > 16 && result.dark > 16, JSON.stringify(result));
    console.log(result.renderer, result.scene, result.width, "pixels across");
    seen.add(result.scene);
    const lensControl = webgl && result.scene === "black-hole";
    assert.equal(await page.isVisible("#space-angle"), lensControl);
    if (lensControl) {
      await page.focus("#space-angle");
      await page.keyboard.press("ArrowRight");
      assert.equal(await page.inputValue("#space-angle"), "5");
      await page.keyboard.press("End");
      assert.equal(await page.textContent("#space-degrees"), "65°");
      const tilted = await frame();
      assert.equal(tilted.scene, "black-hole");
      assert.equal(tilted.error, 0);
      assert.ok(tilted.light > result.light * 1.2, JSON.stringify(tilted));
    }
    await page.click("#space-next");
  }
  assert.equal(seen.size, 7);
  assert.equal(await current(), "saturn");
  if (webgl) {
    const restored = await stage.evaluate(async element => {
      const canvas = element.querySelector("canvas");
      const loss = canvas.getContext("webgl2").getExtension("WEBGL_lose_context");
      if (!loss) return false;
      await new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error("Context did not recover")), 8000);
        canvas.addEventListener("webglcontextrestored", () => {
          clearTimeout(timeout);
          resolve();
        }, {once: true});
        canvas.addEventListener("webglcontextlost", () => setTimeout(() => loss.restoreContext(), 50), {once: true});
        loss.loseContext();
      });
      return true;
    });
    if (restored) {
      const recovered = await frame();
      assert.equal(recovered.renderer, "webgl2");
      assert.ok(recovered.light > 16 && recovered.error === 0);
      console.log("WebGL context restored");
    }
  }
  await page.keyboard.press("ArrowLeft");
  assert.notEqual(await current(), "saturn");
  await page.keyboard.press("ArrowRight");
  assert.equal(await current(), "saturn");

  console.log("Cycling and arrow keys passed");
  // Resize the real scene container. This also works under virtual X11
  // displays where Firefox cannot resize its outer window at fractional DPI.
  await page.locator("#space-viewer").evaluate(dialog => {
    dialog.style.width = "390px";
    dialog.style.height = "844px";
  });
  await page.waitForFunction(() => {
    const stage = document.querySelector(".space-stage");
    const height = stage.getBoundingClientRect().height;
    return height > 830 && stage.querySelector("canvas").height === Math.round(height * devicePixelRatio);
  });
  const mobile = await frame();
  assert.equal(mobile.width, mobile.expectedWidth);
  console.log("Portrait view", mobile.width);
  const snapshot = () => page.screenshot({clip: {x: 20, y: 42, width: 330, height: 480}});
  const still = await snapshot();
  await page.waitForTimeout(250);
  assert.ok(still.equals(await snapshot()), "reduced motion should keep a still frame");
  console.log("Still frame verified");
  await page.emulateMedia({reducedMotion: "no-preference"});
  await page.waitForTimeout(700);
  await page.emulateMedia({reducedMotion: "reduce"});
  assert.ok(!still.equals(await snapshot()), "animation should resume");
  console.log("Animation resumed");
  await page.keyboard.press("Escape");
  await page.waitForSelector("#space-viewer", {state: "hidden"});
  await page.waitForSelector(".vessel-stage .space-stage[data-scene=saturn]");
  await page.evaluate(() => { document.documentElement.dataset.background = "terrain"; });
  assert.equal(await page.isVisible("#space-open"), false);
  await page.waitForFunction(() => document.querySelector(".space-scene").width === 1);
  await page.evaluate(() => { document.documentElement.dataset.background = "space"; });
  await page.waitForSelector(".space-stage[data-ready=true][data-scene=saturn]");
  assert.deepEqual(errors, []);
  console.log(mobile.renderer, "preview, resizing and motion passed");
}

(async () => {
  const browser = webgl
    ? await firefox.launch({headless: false, firefoxUserPrefs: {"webgl.force-enabled": true}})
    : await chromium.launch();
  try {
    await check(browser);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
