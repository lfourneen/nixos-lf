// Survey both margins before picking a station. Keep it fixed on the
// sheet while scrolling, and include its number in the surveyed area.
export function radarSite(map, relief) {
  const {width, height, gutter, header, cities} = map;
  let best;
  function consider(left, top, size, compact = false) {
    const w = compact ? size + 42 : size;
    const h = compact ? size : size + 17;
    const margin = compact ? 28 : 66;
    const x = left + w / 2, y = top + h / 2;
    if (left < 11 || left + w > width - 11 || top + h > height - 13) return;
    if (cities.some(city => Math.abs(x - city.x) < Math.max(16, city.radius) + w / 2 + margin &&
      Math.abs(y - city.y) < city.h + h / 2 + margin + 24)) return;
    const ground = relief(map, x, y, w, h);
    if (!ground) return;
    const score = ground.range + (112 - size) * .8;
    if (!best || score < best.score) best = {x, y, w, h, size, compact, margin, ground, score};
  }

  for (const size of [112, 90, 66, 48, 42]) {
    if (size + 26 > gutter) continue;
    const start = (gutter + 10 - size) / 2;
    const offsets = start > 52 ? [start, 24, gutter - size - 14] : [start];
    for (const offset of offsets) {
      for (const left of [offset, width - offset - size]) {
        for (let y = header + 42; y + size + 30 <= height; y += 22) {
          consider(Math.round(left), y, size);
        }
      }
    }
    if (best?.ground.range < 16) break;
  }
  if (!best) {
    for (let x = width - 106; x >= 28; x -= 24) {
      consider(x, header + 7, 32, true);
    }
  }
  if (best) {
    best.scan = {
      x: best.x + (best.size - best.w) / 2,
      y: best.y + (best.size - best.h) / 2,
      radius: Math.max(240, Math.min(680, Math.min(width, height) * .56)),
    };
  }
  return best;
}

export function placeRadar(element, map, reserve) {
  const site = map.station;
  if (!site || !reserve(site.x, site.y, site.w, site.h)) {
    element.hidden = true;
    return;
  }
  const {scan, size, compact} = site;
  element.style.left = scan.x - size / 2 + "px";
  element.style.top = scan.y - size / 2 + "px";
  element.style.setProperty("--site", size + "px");
  element.style.setProperty("--range", scan.radius + "px");
  // Start the original 0.55 rad/s sweep facing into the map. Reduced
  // motion keeps this same in-frame bearing.
  const direction = compact ? (scan.x > map.width / 2 ? Math.PI : 0) :
    Math.atan2(map.height * .62 - scan.y, map.width / 2 - scan.x);
  element.style.setProperty("--bearing", direction + Math.PI / 2 + .36 + "rad");
  element.classList.toggle("compact", compact);
  element.hidden = false;
}
