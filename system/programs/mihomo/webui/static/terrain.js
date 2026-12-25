import {TAU, fractal, noiseFrom, randomFrom} from "./space-render.js";
import {placeRadar, radarSite} from "./radar.js";

const root = document.documentElement;
const stage = document.querySelector(".vessel-stage");
const terrain = stage.querySelector(".terrain");
const survey = stage.querySelector(".survey");
const radar = stage.querySelector(".radar");
const preview = document.querySelector(".terrain-preview");
const seed = window.crypto?.getRandomValues(new Uint32Array(1))[0] ?? Date.now();
const INTERVAL = 50;
const GRID = 100;
const INSET = 10;
const id = n => String(n).padStart(2, "0");
const smooth = t => t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t);

function channel(width, height, header, noise) {
  const phase = TAU * noise(0, 0);
  const midline = Math.max(height * .59, (height + Math.min(header, height * .65)) / 2);
  const amplitude = Math.min((height - midline) / 3, width * .105);
  const center = x => midline + amplitude * (
    .94 * Math.sin(x / width * TAU * 1.08 + phase) + .29 * Math.sin(x / width * TAU * 2.51 - phase)
    + .14 * (noise(x / width * 9, 4) - .5));
  const slope = x => (center(x + 2) - center(x - 2)) / 4;
  const half = Math.min(10, width * .011, height * .016);
  const bank = x => half * (.49 + .41 * x / width + .24 * noise(x / 66, 7)) * Math.hypot(1, slope(x));
  return {center, slope, bank};
}

// Each bank has its own floodplain. Widen it into a low alluvial fan at
// each settlement, including the street plan and its label. The entire
// graded channel stays between two levels, even at the head of the valley.
function landform({width, height, center, slope, bank, cities}, noise) {
  const depth = Math.max(65, Math.min(height * .21, 260));
  const plains = cities.map(city => {
    const extent = Math.max(city.radius, 15);
    return x => 1 - smooth((Math.abs(x - city.x) - extent) / (1.6 * extent + 50));
  });

  function column(x) {
    const axis = center(x), half = bank(x);
    const shores = cities.map(({y, h, side}, i) => {
      const edge = half + 16 + 30 * noise(x / 93, 11 + side);
      const fan = (y - axis) * side + h + 32 + 12 * noise(x / 54, 17 + side);
      return edge + Math.max(0, fan - edge) * plains[i](x);
    });
    const bed = 135 - 17 * x / width;
    const scale = depth * Math.hypot(1, .65 * slope(x));
    return y => {
      const distance = Math.abs(y - axis);
      const plain = bed + Math.min(3, Math.max(0, distance - half) * .012);
      const run = distance - shores[y > axis ? 0 : 1];
      if (run <= 0) return plain;

      // Warp the valley flanks at several scales before contouring. Nearby
      // levels share the same spurs and gullies, down to the rocky edges.
      const spur = noise(x / 148, y / 208, 5) - .5;
      const rock = fractal(noise, x / 56, y / 56, 13, 4) - .5;
      const climb = run / scale * (1 + .7 * spur + .52 * rock);
      const ridge = 142 + 148 * noise(x / 240, y / 193, 2) + 29 * rock;
      return plain + ridge * (1 - Math.exp(-climb * climb));
    };
  }

  // Marching squares and site surveys both sample whole columns.
  let lastX, sample;
  return (x, y) => {
    if (x !== lastX) {
      lastX = x;
      sample = column(x);
    }
    return sample(y);
  };
}

// Survey the footprint of a site, including the space occupied by its ID.
// A point at the centre alone can miss a steep bank or a bend in the river.
function relief(map, x, y, w, h) {
  const nx = Math.ceil(w / 10), ny = Math.ceil(h / 10);
  let low = Infinity, high = -Infinity;
  for (let i = 0; i <= nx; i++) {
    const u = x - w / 2 + w * i / nx;
    if (Math.abs(map.center(u) - y) < h / 2 + map.bank(u) + 6) return null;
    for (let j = 0; j <= ny; j++) {
      const z = map.elevation(u, y - h / 2 + h * j / ny);
      low = Math.min(low, z);
      high = Math.max(high, z);
    }
  }
  return {low, high, range: high - low};
}

function isFlat(ground) {
  return ground && ground.range < 6 && Math.floor((ground.low - 2) / INTERVAL) === Math.floor((ground.high + 2) / INTERVAL);
}

// Cache sparse marginal codes with the terrain. Scrolling and changing
// palettes must not generate new text or move it to another patch of land.
function fieldCodes(map, seed) {
  const {gutter, width, height, header, center, station} = map;
  const columns = Math.floor((gutter - INSET) / 56);
  if (columns < 1) return [];
  const random = randomFrom(seed);
  const pick = chars => chars[Math.floor(random() * chars.length)];
  const letters = "ABCDEFGHJKLMNPQRSTUVWXYZ";
  const scan = station?.scan;
  const landmarks = map.cities.map(c => box(c.x, c.y + c.side * 10, c.radius * 2, c.h * 2 + 20));
  if (station) landmarks.push(box(station.x, station.y, station.w, station.h));
  const codes = [];
  for (const city of map.cities) {
    const sites = [];
    const roadOffset = city.y - center(city.x);
    for (let i = 0; i < columns; i++) {
      const inset = INSET + (i + .5) * (gutter - INSET) / columns;
      const x = Math.round(city.side > 0 ? inset : width - inset);
      for (let y = header + 64; y < height - 36; y += 14) {
        if (Math.abs(y - center(x) - roadOffset) < 22) continue;
        if (scan && Math.abs(Math.hypot(x - scan.x, y - scan.y) - scan.radius) < 22) continue;
        const slot = box(x, y, 36, 28);
        if (landmarks.some(zone => overlaps(slot, zone, 12))) continue;
        if (!isFlat(relief(map, x, y, 36, 16))) continue;
        sites.push({x, y, priority: random()});
      }
    }
    sites.sort((a, b) => b.priority - a.priority);
    let count = 0;
    for (const {x, y} of sites) {
      if (codes.some(c => Math.hypot(c.x - x, c.y - y) < 200)) continue;
      const tag = pick(letters) + pick("123456789") + (codes.length % 2 ? "*" : "_") +
        pick(letters + "_") + pick("0123456789");
      codes.push({x, y, tag});
      if (++count >= Math.min(3, Math.ceil(gutter / 160))) break;
    }
  }
  return codes;
}

// Grade the least sloping dry site into a bench before deriving any
// contour lines. Taper its shoulders out into the surrounding hillside.
function stationBench(map) {
  const {x, y, w, h, ground, margin} = map.station;
  const mid = (ground.low + ground.high) / 2;
  const base = Math.floor(mid / INTERVAL) * INTERVAL;
  // A site abutting the valley extends the low plain. A hillside site
  // blends out above the valley floor so its contours cannot cut the bank.
  const lowland = ground.low < 165;
  const level = lowland ? Math.min(mid, 142) : Math.max(base + 8, Math.min(mid, base + INTERVAL - 8));
  const original = map.elevation;
  return (u, v) => {
    const z = original(u, v);
    const dx = Math.max(0, Math.abs(u - x) - w / 2);
    const dy = Math.max(0, Math.abs(v - y) - h / 2);
    if (dx > margin || dy > margin) return z;
    const weight = lowland ? smooth((Math.abs(map.center(u) - v) - map.bank(u)) / 6) : smooth((z - 140) / 20);
    return z + (level - z) * weight * (1 - smooth((Math.hypot(dx, dy) - 6) / (margin - 6)));
  };
}

// March a single height field so adjacent contours never intersect.
function contours({width, height, elevation}) {
  const levels = new Map();
  const step = Math.max(4, Math.sqrt(width * height / 200000));
  const cols = Math.ceil(width / step), rows = Math.ceil(height / step);
  const dx = width / cols, dy = height / rows;
  const sample = col => Float32Array.from({length: rows + 1}, (_, j) => elevation(col * dx, j * dy));
  let left = sample(0);
  for (let i = 0; i < cols; i++) {
    const right = sample(i + 1);
    for (let j = 0; j < rows; j++) {
      const a = left[j], b = right[j], c = right[j + 1], d = left[j + 1];
      const low = Math.floor(Math.min(a, b, c, d) / INTERVAL) * INTERVAL;
      const high = Math.max(a, b, c, d);
      for (let z = low + INTERVAL; z <= high; z += INTERVAL) {
        const x = i * dx, y = j * dy;
        const hits = [];
        if ((a < z) !== (b < z)) hits.push([x + dx * (z - a) / (b - a), y]);
        if ((b < z) !== (c < z)) hits.push([x + dx, y + dy * (z - b) / (c - b)]);
        if ((d < z) !== (c < z)) hits.push([x + dx * (z - d) / (c - d), y + dy]);
        if ((a < z) !== (d < z)) hits.push([x, y + dy * (z - a) / (d - a)]);
        if (hits.length === 4 && ((a + b + c + d) / 4 >= z) !== (a >= z)) hits.unshift(hits.pop());
        if (!levels.has(z)) levels.set(z, new Path2D());
        const path = levels.get(z);
        for (let k = 0; k < hits.length; k += 2) {
          path.moveTo(...hits[k]);
          path.lineTo(...hits[k + 1]);
        }
      }
    }
    left = right;
  }
  return levels;
}

export function createMap(width, height, gutter, seed, header = 0) {
  const noise = noiseFrom(seed);
  const map = {width, height, gutter, header, ...channel(width, height, header, noise)};
  const {center, slope, bank} = map;
  const edge = (x, side) => center(x) + side * bank(x);
  const river = new Path2D();
  river.moveTo(-2, edge(-2, -1));
  for (let x = 0; x < width; x += 4) river.lineTo(x, edge(x, -1));
  river.lineTo(width + 2, edge(width + 2, -1));
  for (let x = width + 2; x > 0; x -= 4) river.lineTo(x, edge(x, 1));
  river.lineTo(-2, edge(-2, 1));
  river.closePath();
  map.river = river;

  // A crossing on a straight reach connects two cities on opposite banks.
  let bridgeX = width / 2;
  for (let x = width * .32; x < width * .68; x += 8) {
    if (Math.abs(slope(x)) < Math.abs(slope(bridgeX))) bridgeX = x;
  }
  const inset = gutter >= 28 ? (gutter + INSET) / 2 : width * .2;
  const radius = gutter >= 60 ? Math.min(78, height * .067, (gutter - INSET) * .41) : 0;
  map.bridge = {x: bridgeX, y: center(bridgeX), half: bank(bridgeX)};
  map.cities = [inset, width - inset].map((x, i) => {
    const side = i ? -1 : 1;
    const angle = Math.atan(slope(x)) * .75;
    const h = Math.max(6, radius * (.64 + .5 * Math.abs(Math.sin(angle))));
    // The outside of a bend can run much closer to a corner of the
    // street plan than to its centre. Set back the entire settlement.
    const extent = Math.max(6, radius);
    let offset = h + 27;
    for (let u = x - extent; u <= x + extent + 2; u += 2) {
      offset = Math.max(offset, (edge(u, side) - center(x)) * side + h + 12);
    }
    const y = center(x) + side * offset;
    return {x, y, side, angle, radius, h, code: "C-" + id(i + 1)};
  });
  map.elevation = landform(map, noise);
  map.station = radarSite(map, relief);
  if (map.station && !isFlat(map.station.ground)) {
    map.elevation = stationBench(map);
  }
  map.codes = fieldCodes(map, seed);
  map.levels = contours(map);
  return map;
}

function stroke(ctx, path, alpha, width = 1) {
  ctx.globalAlpha = alpha;
  ctx.lineWidth = width;
  ctx.stroke(path);
}

function grid(ctx, {width, height}) {
  const minor = new Path2D(), major = new Path2D(), marks = new Path2D();
  for (let x = INSET; x < width; x += GRID / 5) {
    const lines = (x - INSET) % GRID ? minor : major;
    lines.moveTo(x, 0);
    lines.lineTo(x, height);
  }
  for (let y = height - INSET; y > 0; y -= GRID / 5) {
    const lines = (height - INSET - y) % GRID ? minor : major;
    lines.moveTo(0, y);
    lines.lineTo(width, y);
  }
  for (let x = INSET; x < width; x += GRID) {
    for (let y = height - INSET; y > 0; y -= GRID) {
      marks.moveTo(x - 3, y);
      marks.lineTo(x + 3, y);
      marks.moveTo(x, y - 3);
      marks.lineTo(x, y + 3);
    }
  }
  stroke(ctx, minor, .034, .7);
  stroke(ctx, major, .073, 1);
  stroke(ctx, marks, .22);
}

function water(ctx, map) {
  const {river, width, center, slope} = map;
  ctx.save();
  ctx.globalAlpha = .065;
  ctx.fill(river);
  stroke(ctx, river, .33, 1.1);
  ctx.clip(river);
  const flow = new Path2D();
  for (let x = 0; x <= width; x += 4) flow.lineTo(x, center(x));
  ctx.setLineDash([5, 5]);
  stroke(ctx, flow, .29, .85);
  ctx.setLineDash([]);
  for (let x = 75; x < width; x += 160) {
    ctx.save();
    ctx.translate(x, center(x));
    ctx.rotate(Math.atan(slope(x)));
    stroke(ctx, new Path2D("M-5 -2.5L1 0L-5 2.5"), .43);
    ctx.restore();
  }
  ctx.restore();
}

function road(ctx, {cities, bridge, center}) {
  const path = new Path2D();
  for (const city of cities) {
    const {x, y, side} = city;
    const offset = y - center(x);
    path.moveTo(x, y);
    const turn = Math.min(Math.abs(offset) * .68, Math.abs(bridge.x - x) * .25);
    const approach = bridge.x - side * turn;
    for (let u = x; (approach - u) * side > 12; u += side * 12) {
      path.lineTo(u, center(u) + offset);
    }
    path.lineTo(approach, center(approach) + offset);
    path.quadraticCurveTo(bridge.x, bridge.y + offset, bridge.x, bridge.y + side * bridge.half);
  }
  ctx.save();
  ctx.setLineDash([8, 3, 2, 3]);
  stroke(ctx, path, .48, 1.1);
  ctx.setLineDash([]);
  ctx.translate(bridge.x, bridge.y);
  const r = bridge.half + 5;
  const span = new Path2D();
  span.rect(-3, -r, 6, 2 * r);
  for (const end of [-r, r]) {
    span.moveTo(-6, end);
    span.lineTo(6, end);
  }
  stroke(ctx, span, .6, 1.35);
  ctx.restore();
}

// On the river's broad bank the road follows a ring plan. The opposite
// bank has a narrower, rectilinear network. Both share a center symbol.
const plans = [
  {
    boundary: "M-72 -11L-45 -38H-19L-11 -46H21L32 -35H50L68 -17V13L37 44H9L-4 31H-34L-53 12H-72Z",
    avenues: "M-80 0H80M-39 38L41 -42M-50 -50L50 50M-30 -10L-17 -23H20L32 -11V10L18 24H-16L-30 10Z",
    streets: "M-54 -26V18M-42 -42V34M-19 -45V40M-9 -17V16M0 -50V48M21 -44V50M43 -36V41M54 -28V30M-45 -32H64M-62 -13H70M-49 12H66M-34 23H58M0 32H47",
  },
  {
    boundary: "M-74 -17H-58V-30H-16L-6 -40H25V-21H54L71 -4V26H51V41H10V32H-34V14H-57V1H-74Z",
    avenues: "M-80 -15H-30L0 0H80M-42 36L42 -36M15 -50V16L44 45M-17 -35V17H72",
    streets: "M-50 -38V20M-38 -36V24M-28 -33V35M-6 -43V34M5 -40V42M27 -38V44M38 -34V48M51 -25V39M62 -20V30M-67 -23H25M-77 -6H77M-45 6H75M-35 24H72M13 32H52",
  },
].map(plan => ({boundary: new Path2D(plan.boundary), avenues: new Path2D(plan.avenues), streets: new Path2D(plan.streets)}));

function cityPlan(ctx, {x, y, radius, angle, side}, paper) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.fillStyle = paper;
  if (radius) {
    ctx.save();
    const scale = radius / 75;
    const plan = plans[side > 0 ? 0 : 1];
    ctx.scale(scale, scale);
    ctx.globalAlpha = .88;
    ctx.fill(plan.boundary);
    stroke(ctx, plan.boundary, .44, 1 / scale);
    ctx.clip(plan.boundary);
    if (radius > 36) stroke(ctx, plan.streets, .26, .8 / scale);
    stroke(ctx, plan.avenues, .56, 1.15 / scale);
    ctx.restore();
  }
  const mark = new Path2D();
  mark.arc(0, 0, radius > 36 ? 5 : 3.5, 0, TAU);
  ctx.globalAlpha = 1;
  ctx.fill(mark);
  stroke(ctx, mark, .76, 1.3);
  ctx.restore();
}

function drawMap(ctx, map, palette) {
  ctx.save();
  ctx.strokeStyle = ctx.fillStyle = palette.ink;
  ctx.lineJoin = ctx.lineCap = "round";
  grid(ctx, map);
  const land = new Path2D();
  land.rect(0, 0, map.width, map.height);
  land.addPath(map.river);
  ctx.save();
  ctx.clip(land, "evenodd");
  for (const [z, path] of map.levels) {
    const major = z % (2 * INTERVAL) === 0;
    stroke(ctx, path, major ? .25 : .14, major ? 1.2 : .9);
  }
  ctx.restore();
  water(ctx, map);
  road(ctx, map);
  ctx.restore();
}

function box(x, y, width, height) {
  return {left: x - width / 2, right: x + width / 2, top: y - height / 2, bottom: y + height / 2};
}

function overlaps(a, b, gap) {
  return a.left < b.right + gap && a.right > b.left - gap && a.top < b.bottom + gap && a.bottom > b.top - gap;
}

const mast = document.querySelector(".mast");
const rail = document.querySelector(".rail");
const workspace = document.querySelector(".workspace");
const panels = document.querySelectorAll(".panel, .pair-art, .hero, .section-heading, .metrics, #notice");

function foreground(rect) {
  const nav = rail.getBoundingClientRect();
  const top = Math.ceil(Math.max(0, mast.getBoundingClientRect().bottom, nav.right > rect.left + 1 ? nav.bottom : 0));
  const occupied = [];
  let heading;
  for (const el of panels) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    // Account for the short slide up into the final layout on view changes.
    const slide = el.matches(".view-enter > *") ? getComputedStyle(el).transform : "none";
    const lift = slide === "none" ? 0 : new DOMMatrixReadOnly(slide).m42;
    const bounds = {left: r.left - rect.left, right: r.right - rect.left, top: r.top - lift, bottom: r.bottom};
    occupied.push(bounds);
    if (el.matches(".section-heading")) heading = bounds;
  }
  return {top, occupied, heading};
}

function annotate(ctx, map, rect, palette) {
  const {width, height, center, bank, gutter, bridge} = map;
  const {top, occupied, heading} = foreground(rect);
  const bottom = height - INSET;
  ctx.fillStyle = ctx.strokeStyle = palette.ink;
  ctx.font = '500 10px "IBM Plex Mono", "JetBrains Mono", monospace';
  ctx.textBaseline = "middle";
  ctx.textAlign = "center";
  ctx.lineJoin = "round";

  function reserve(x, y, w, h, gap = 5) {
    const slot = box(x, y, w, h);
    if (slot.left < INSET + 1 || slot.right > width - INSET - 1 || slot.top < top + 4 || slot.bottom > bottom - 3
      || occupied.some(other => overlaps(slot, other, gap))) return false;
    occupied.push(slot);
    return true;
  }
  function text(value, x, y, alpha, angle = 0) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.strokeStyle = palette.paper;
    ctx.lineWidth = 3;
    ctx.globalAlpha = .94;
    ctx.strokeText(value, 0, 0);
    ctx.globalAlpha = alpha;
    ctx.fillText(value, 0, 0);
    ctx.restore();
  }

  for (const city of map.cities) {
    const {x, y, radius, h, side, code} = city;
    const w = Math.max(12, 2 * radius);
    if (!isFlat(relief(map, x, y, w, 2 * h)) || !reserve(x, y, w, 2 * h, 3)) continue;
    cityPlan(ctx, city, palette.paper);
    const vertical = gutter >= 28 && gutter < 46;
    const length = ctx.measureText(code).width + 4;
    const labelW = vertical ? 12 : length, labelH = vertical ? length : 13;
    for (const direction of [side, -side]) {
      const cy = y + direction * (h + labelH / 2 + 6);
      if (!isFlat(relief(map, x, cy, labelW, labelH)) || !reserve(x, cy, labelW, labelH, 3)) continue;
      text(code, x, cy, .74, vertical ? -side * Math.PI / 2 : 0);
      break;
    }
  }
  placeRadar(radar, map, reserve);

  // Registration corners leave the edges clear of rulers and coordinates.
  const corners = new Path2D();
  for (const side of [1, -1]) {
    const x = side > 0 ? INSET : width - INSET;
    for (const edge of [1, -1]) {
      const y = edge > 0 ? top + 12 : bottom;
      corners.moveTo(x, y + edge * 16);
      corners.lineTo(x, y);
      corners.lineTo(x + side * 16, y);
    }
  }
  stroke(ctx, corners, .35);

  // Mark the A–A′ section through the valley at the open horizontal
  // strip next to the heading.
  if (heading) {
    const y = (heading.top + heading.bottom) / 2;
    const start = heading.right + 26, end = width - gutter - 12;
    if (end - start > 125 && reserve((start + end) / 2, y, end - start + 24, 26)) {
      ctx.save();
      const cut = new Path2D();
      cut.moveTo(start + 10, y);
      if (Math.abs(bridge.y - y) < bridge.half + 10 && bridge.x > start + 20 && bridge.x < end - 20) {
        cut.lineTo(bridge.x - 10, y);
        cut.moveTo(bridge.x + 10, y);
      }
      cut.lineTo(end - 10, y);
      ctx.setLineDash([12, 4, 2, 4]);
      stroke(ctx, cut, .34);
      ctx.setLineDash([]);
      text("A", start, y, .71);
      text("A′", end, y, .71);
      for (let x = INSET; x < end - 50; x += GRID) {
        if (x < start + 44 || Math.abs(center(x) - y) < bank(x) + 14) continue;
        ctx.fillStyle = palette.ink;
        ctx.globalAlpha = .54;
        ctx.fillRect(x - 1.5, y - 1.5, 3, 3);
      }
      ctx.restore();
    }
  }

  for (const {x, y, tag} of map.codes) {
    if (reserve(x, y, 36, 28, 9)) text(tag, x, y, .48);
  }

  // At most one control point per wide margin, on open, level ground.
  if (gutter < 180) return;
  const cross = new Path2D("M-5 0H5M0 -5V5");
  cross.moveTo(2, 0);
  cross.arc(0, 0, 2, 0, TAU);
  const leader = new Path2D("M4 -3L14 -13H52");
  for (const [index, city] of map.cities.entries()) {
    const x = city.x - 23;
    for (let y = map.header + 88; y < bottom - 32; y += 36) {
      if (!isFlat(relief(map, x + 24, y - 10, 66, 36)) || !reserve(x + 24, y - 10, 66, 36, 36)) continue;
      ctx.save();
      ctx.translate(x, y);
      stroke(ctx, cross, .56);
      stroke(ctx, leader, .35);
      text("P-" + id(index + 1), 33, -21, .56);
      ctx.restore();
      break;
    }
  }
}

function drawing(canvas, width, height, ratio) {
  const w = Math.ceil(width * ratio), h = Math.ceil(height * ratio);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return ctx;
}

let map, palette, ratio;
function render() {
  const style = getComputedStyle(root);
  const ink = style.getPropertyValue("--point-ink").trim();
  const paper = style.getPropertyValue("--sheet").trim();
  const changed = palette?.ink !== ink || palette.paper !== paper;
  if (changed) {
    palette = {ink, paper};
    // Crop around a crossing so the fine lines survive at swatch size.
    const {width, height} = preview;
    const sample = createMap(width * 2, height * 2, 0, 42);
    const ctx = drawing(preview, width, height, 1);
    ctx.translate(width / 2 - sample.bridge.x, height / 2 - sample.bridge.y);
    drawMap(ctx, sample, palette);
  }
  if (root.dataset.background === "space") {
    radar.hidden = true;
    if (map) {
      terrain.width = terrain.height = survey.width = survey.height = 1;
      map = null;
    }
    return;
  }

  const rect = stage.getBoundingClientRect();
  const {width, height} = rect;
  if (!width || !height) return;
  const area = workspace.getBoundingClientRect();
  const header = Math.round(area.top + scrollY);
  const gutter = Math.round(area.left - rect.left + parseFloat(getComputedStyle(workspace).paddingLeft));
  const dpr = Math.min(devicePixelRatio, 2, Math.sqrt(8388608 / (width * height)));
  const resized = !map || map.width !== width || map.height !== height || map.gutter !== gutter || map.header !== header;
  if (resized) map = createMap(width, height, gutter, seed, header);
  if (resized || changed || ratio !== dpr) {
    ratio = dpr;
    drawMap(drawing(terrain, width, height, ratio), map, palette);
  }
  annotate(drawing(survey, width, height, ratio), map, rect, palette);
}

let pending;
function schedule() {
  if (pending) return;
  pending = requestAnimationFrame(() => {
    pending = 0;
    render();
  });
}
const resize = new ResizeObserver(schedule);
for (const el of [stage, rail, mast, workspace, ...panels]) resize.observe(el);
new MutationObserver(schedule).observe(root, {attributes: true, attributeFilter: ["data-appearance", "data-background"]});
window.addEventListener("scroll", () => { if (map) schedule(); }, {passive: true});
window.addEventListener("resize", schedule);
workspace.addEventListener("animationend", event => { if (event.animationName === "view-sweep") schedule(); });
render();
