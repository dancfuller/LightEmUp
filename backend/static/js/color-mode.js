// ─── Color Mode Panel ──────────────────────────────────────────────────────
// Room-level color scheme control. Reads device positions from room layout.
// Modes: Gradient (directional shades of one color), Tonal (random tonal
// variations), Palette (distinct colors, no adjacent duplicates),
// Beacon (one color, brightness falls off with distance from a chosen source).

// Apply per-entry brightness when present (Beacon), else full color.
function dimRgbCss(c) {
  const f = (c.brightness ?? 100) / 100;
  return `rgb(${Math.round(c.r * f)},${Math.round(c.g * f)},${Math.round(c.b * f)})`;
}

// ─── Preset color helpers (Teams / NCAA / Flags modes) ──────────────────────
// hexToRgb lives in utils.js (shared with the manual hex entry in ColorPicker).
// Near-black guard: these modes skip black so a "team color" of black doesn't
// just leave a light off-looking. Judge by the BRIGHTEST channel, not luminance:
// blue contributes almost nothing to luminance, so a luminance test wrongly
// dropped dark-but-vivid colors like navy (#041E42, Penn State) — which a light
// renders fine. Only true black (every channel dark) is unshowable.
function isNearBlack(c) {
  return c && Math.max(c.r, c.g, c.b) < 40;
}
// Convert a preset's hex list into usable RGB entries, dropping near-black.
// Falls back to the raw set if everything was filtered (e.g. an all-black flag).
function presetColors(hexes) {
  const rgb = (hexes || []).map(hexToRgb).filter(Boolean);
  const kept = rgb.filter(c => !isNearBlack(c));
  return kept.length ? kept : rgb;
}

// Colors left OUT of a preset scene (v3.48.0). Palette can drop a color by
// editing its own working copy, but a team's or a flag's hex list is fixed data —
// so "remove" here is an EXCLUSION of indices into presetColors(), stored per
// mode together with the name it was made against. An exclusion made for the
// Bears therefore never leaks onto the Packers: switching teams just stops it
// applying, and switching back finds it again. Indices, not colors, because two
// entries can share a hex and the user removed one specific swatch.
function presetExclusion(excluded, kind, name) {
  const e = excluded?.[kind];
  return e && e.name === name && Array.isArray(e.idx) ? e.idx : [];
}
// Never returns an empty set — the picker already refuses to leave the last
// color out, and this holds the line if a stored exclusion ever disagrees.
function keepPresetColors(colors, idx) {
  if (!idx?.length) return colors;
  const kept = colors.filter((_, i) => !idx.includes(i));
  return kept.length ? kept : colors;
}

// ─── Palette extension ────────────────────────────────────────────────────
// Extend a palette of N colors to targetLen (up to 24) by generating variations
// (lighter, darker, hue-shifted) of the first 8 colors. Deterministic so repeated
// calls produce the same output for the same seed.
function extendPalette(baseColors, targetLen) {
  if (baseColors.length >= targetLen) return baseColors.slice(0, targetLen);
  const result = [...baseColors];
  if (baseColors.length === 0) {
    while (result.length < targetLen) result.push({ r: 128, g: 128, b: 128 });
    return result;
  }
  // Seed pool = first up to 8 entries (the "original" palette)
  const seedLen = Math.min(8, baseColors.length);
  const seed = baseColors.slice(0, seedLen);
  while (result.length < targetLen) {
    const i = result.length;
    const src = seed[i % seedLen];
    const round = Math.floor(i / seedLen); // 0 never generated (already present), 1+ extends
    const { h, s, l } = rgbToHsl(src.r, src.g, src.b);
    let newH = h, newS = s, newL = l;
    if (round === 1) {
      // Lighter, slightly desaturated tint
      newL = Math.min(0.82, l + 0.18);
      newS = Math.max(0.35, s * 0.88);
    } else if (round === 2) {
      // Darker, slightly more saturated shade
      newL = Math.max(0.18, l - 0.18);
      newS = Math.min(1, s * 1.12);
    } else {
      // Hue-shifted fallback for 24+ slots
      newH = ((h + (round - 2) * 0.06) % 1 + 1) % 1;
      newL = Math.max(0.25, Math.min(0.75, l + (round % 2 === 0 ? 0.08 : -0.08)));
    }
    result.push(hslToRgb(newH, newS, newL));
  }
  return result;
}

// ─── Cyclic palette ordering ──────────────────────────────────────────────
// ─── Strip cycling (v3.21.0) ────────────────────────────────────────────────
// A segmented device is ONE physical run and the eye reads it in segment order,
// so with N distinct colors it should cycle cleanly — ABABABA for two, ABCABCA
// for three — no matter what else happens to sit near it in the room.
//
// It didn't. Segments were just more entries in the room's positional walk, so
// any OTHER light landing in the same row band stole a column index and flipped
// the parity part-way along: a Triple Lamp at y=7, between hexa panels at y=8,
// turned ABABABA into ABBABAB — one panel matching its neighbour, mid-run.
// Holding each strip out of the walk and cycling it on its own segIndex makes
// the pattern a property of the LIGHT rather than of its neighbours.
//
// DISCRETE-COLOR MODES ONLY (palette / custom / teams / ncaa / flags). Gradient,
// Tonal and Beacon are spatial by design — a gradient sweeping across a laid-out
// hexa row must follow position, and forcing a cycle would destroy it.
//
// The trade: a strip's cycle now wins over harmony with its neighbours, so a
// panel can match the lamp beside it. For a run that reads as one object that's
// the right call, but it IS a change of priority, not a free win.
//
// FLOOR PLANS ONLY (v3.48.2). v3.21.0 applied this to LINES too, reasoning that
// "a lamp interleaved by x shifts everything after it". On a line that shift is
// exactly right — position IS the order — and splitting produced the one thing
// a line must never show: two neighbors the same color wherever a strip met a
// loose light. Exterior Front, LA Rams (two colors): Lampost blue → Outdoor A
// blue, Outdoor D gold → Garage gold. Every strip alternated within itself and
// the loose lights alternated among themselves; nothing alternated ACROSS the
// seam. A line is walked once, end to end, by lineOrder below.
function splitStrips(placed) {
  const loose = [], strips = {};
  (placed || []).forEach(d => {
    if (d.parentKey !== undefined && d.segIndex !== undefined) {
      (strips[d.parentKey] ||= []).push(d);
    } else loose.push(d);
  });
  // Segment order is the run's own order — that's the direction the eye travels,
  // and it holds even if the segments were dropped on the map out of sequence.
  Object.values(strips).forEach(segs => segs.sort((a, b) => a.segIndex - b.segIndex));
  return { loose, strips };
}

// Lay a clean cycle down each strip. `pick(cyclePos, phase)` returns the entry
// for that position; `phase` is unwrapped so callers that advance a shade on
// each wrap (Custom/preset "Create shades") can keep doing so.
// The per-device seeded offset means Shuffle still re-rolls which color a strip
// opens on, and two strips in one room don't lock-step.
function assignStrips(strips, N, seedKey, pick) {
  const out = {};
  if (N <= 0) return out;
  Object.entries(strips).forEach(([parentKey, segs]) => {
    const offset = Math.floor(seededRng(`${seedKey}|${parentKey}`)() * N);
    segs.forEach((d, i) => {
      const phase = i + offset;
      out[d.key] = pick(((phase % N) + N) % N, phase);
    });
  });
  return out;
}

// ONE left-to-right walk down a LINE (v3.48.2) — every whole device AND every
// segment, in the order they physically sit, so a two-color scene is ABABABA
// from end to end regardless of which entries happen to be segments. This is
// the same key the preview swatches sort by, on purpose: the order the colors
// are DEALT in and the order they're SHOWN in must be one order, or the preview
// displays repeats the dealer never meant.
//   - a laid-out entry (every whole device, every dragged-out segment) sits at
//     its OWN position, so segments interleave with lamps exactly as on the map;
//   - a SYNTHETIC segment (a strip never dragged out) collapses to its parent's
//     spot, so the strip stays contiguous and in index order;
//   - ties break by device, then segment index.
function lineOrder(placed, devices) {
  const posOf = (d) => (d.synthetic && devices?.[d.parentKey]) ? devices[d.parentKey] : d;
  return [...(placed || [])].sort((a, b) => {
    const pa = posOf(a), pb = posOf(b);
    if (pa.x !== pb.x) return pa.x - pb.x;
    if (pa.y !== pb.y) return pa.y - pb.y;
    const ka = a.parentKey ?? a.key, kb = b.parentKey ?? b.key;
    if (ka !== kb) return ka < kb ? -1 : 1;
    return (a.segIndex ?? -1) - (b.segIndex ?? -1);
  });
}

// Order palette-color indices so consecutive positions in a repeating cycle
// (…A B C A B C…) are as perceptually distinct as possible — a greedy
// "farthest-next" walk over hue/lightness/saturation. Used by Palette mode on
// LINEAR layouts, where colors are laid down as a positional cycle: this decides
// which color is A, which is B, etc. so a 4+ color palette doesn't seat two
// look-alikes next to each other. For N ≤ 3 every cyclic order is equivalent, so
// it returns the identity order untouched.
function orderPaletteForCycle(cols) {
  const n = cols.length;
  const identity = cols.map((_, i) => i);
  if (n <= 3) return identity;
  const H = cols.map(c => rgbToHsl(c.r, c.g, c.b));
  const dist = (i, j) => {
    let dh = Math.abs(H[i].h - H[j].h);
    if (dh > 0.5) dh = 1 - dh;
    return dh * 2 + Math.abs(H[i].l - H[j].l) + Math.abs(H[i].s - H[j].s) * 0.3;
  };
  const used = new Set([0]);
  const seq = [0];
  while (seq.length < n) {
    const last = seq[seq.length - 1];
    let best = -1, bestD = -Infinity;
    for (let i = 0; i < n; i++) {
      if (used.has(i)) continue;
      const d = dist(last, i);
      if (d > bestD) { bestD = d; best = i; }
    }
    used.add(best);
    seq.push(best);
  }
  return seq;
}

// Display names for the spatial modes, used to name an applied look for the room
// header's "Now showing" strip (see describeLook in buildScenePlan). The mode keys
// themselves are internal ("beacon"), so don't render those to the user directly.
// "Custom" said nothing — every mode here is a custom look. The distinction that
// matters is WHERE the colors come from: Palette draws from the curated library,
// this one uses colors you picked yourself. Hence "My Colors" (v3.22.0). The
// mode KEY stays "custom" so stored room_color_state keeps working.
const MODE_LOOK_NAMES = {
  palette: "Palette",
  gradient: "Gradient",
  tonal: "Tonal",
  custom: "My Colors",
  beacon: "Beacon",
};

// ─── Gradient Direction Picker with Mini Map ──────────────────────────────
function GradientDirectionPicker({ direction, onDirectionChange, availableDirections, placedLights, layout, preview, lightMap, nicknames, isLinear }) {
  const isMobile = useIsMobile();
  if (!layout || placedLights.length === 0) return null;

  const boundary = layout.boundary || {};
  const bw = isLinear ? (boundary.length || 20) : (boundary.width || 12);
  const bh = isLinear ? 3 : (boundary.height || 10);

  // Mini map sizing — scale to fit within a max width, keep aspect ratio
  const maxW = isMobile ? 220 : 280;
  const maxH = isLinear ? 48 : (isMobile ? 130 : 160);
  const aspect = bw / bh;
  let mapW, mapH;
  if (aspect > maxW / maxH) {
    mapW = maxW;
    mapH = maxW / aspect;
  } else {
    mapH = maxH;
    mapW = maxH * aspect;
  }
  const scale = mapW / bw;

  // Direction arrow geometry (in SVG coords)
  const pad = 8;
  const cx = mapW / 2, cy = mapH / 2;
  const arrowDefs = {
    "left-right": { x1: pad, y1: cy, x2: mapW - pad, y2: cy },
    "right-left": { x1: mapW - pad, y1: cy, x2: pad, y2: cy },
    "top-bottom": { x1: cx, y1: pad, x2: cx, y2: mapH - pad },
    "bottom-top": { x1: cx, y1: mapH - pad, x2: cx, y2: pad },
    "center-out": null,
  };

  const dirLabels = {
    "left-right": "\u2192",
    "right-left": "\u2190",
    "top-bottom": "\u2193",
    "bottom-top": "\u2191",
    "center-out": "\u25CE",
  };

  const dirNames = {
    "left-right": "Left to right",
    "right-left": "Right to left",
    "top-bottom": "Top to bottom",
    "bottom-top": "Bottom to top",
    "center-out": "Center outward",
  };

  const btnStyle = (active) => ({
    padding: "4px 10px", borderRadius: 6, border: "1px solid #334155",
    background: active ? "rgba(52,211,153,0.15)" : "transparent",
    color: active ? "#34d399" : "#64748b", fontSize: 11, fontWeight: 600, cursor: "pointer",
    whiteSpace: "nowrap",
  });

  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>Direction:</div>
      <div style={{ display: "flex", flexDirection: isMobile ? "column" : "row", gap: 12, alignItems: "flex-start" }}>
        {/* Mini map */}
        <div style={{
          background: "#0f172a", borderRadius: 8, border: "1px solid #1e293b",
          padding: 6, flexShrink: 0,
        }}>
          <svg width={mapW + 12} height={mapH + 12} viewBox={`-6 -6 ${mapW + 12} ${mapH + 12}`}>
            {/* Room boundary */}
            <rect x={0} y={0} width={mapW} height={mapH} rx={4}
              fill="none" stroke="#334155" strokeWidth={1} strokeDasharray="4,3" />

            {/* Device dots with preview colors */}
            {placedLights.map(d => {
              const dx = d.x * scale;
              const dy = isLinear ? mapH / 2 : d.y * scale;
              const previewColor = preview?.[d.key];
              const fill = previewColor
                ? `rgb(${previewColor.r},${previewColor.g},${previewColor.b})`
                : "#64748b";
              const segMatch = d.key.match(/^(.+):seg(\d+)$/);
              const lookupKey = segMatch ? segMatch[1] : d.key;
              const baseName = getDeviceLabel(lightMap[lookupKey], nicknames);
              const segLtr = segMatch ? String.fromCharCode(65 + parseInt(segMatch[2])) : null;
              const label = segMatch ? `${baseName.split(" ")[0]} ${segLtr}` : baseName;
              return (
                <g key={d.key}>
                  <circle cx={dx} cy={dy} r={5} fill={fill}
                    stroke="rgba(255,255,255,0.2)" strokeWidth={1} />
                  <title>{label}</title>
                </g>
              );
            })}

            {/* Direction arrow or radial rings */}
            {direction === "center-out" ? (
              <>
                <circle cx={cx} cy={cy} r={Math.min(mapW, mapH) * 0.15} fill="none" stroke="#34d399" strokeWidth={1} opacity={0.4} strokeDasharray="3,2" />
                <circle cx={cx} cy={cy} r={Math.min(mapW, mapH) * 0.35} fill="none" stroke="#34d399" strokeWidth={1} opacity={0.3} strokeDasharray="3,2" />
                <circle cx={cx} cy={cy} r={Math.min(mapW, mapH) * 0.5} fill="none" stroke="#34d399" strokeWidth={1} opacity={0.2} strokeDasharray="3,2" />
                <circle cx={cx} cy={cy} r={3} fill="#34d399" opacity={0.8} />
              </>
            ) : arrowDefs[direction] ? (() => {
              const a = arrowDefs[direction];
              return (
                <>
                  <defs>
                    <marker id="cm-arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">
                      <polygon points="0 0, 8 3, 0 6" fill="#34d399" />
                    </marker>
                  </defs>
                  <line x1={a.x1} y1={a.y1} x2={a.x2} y2={a.y2}
                    stroke="#34d399" strokeWidth={1.5} strokeDasharray="6,3" opacity={0.6}
                    markerEnd="url(#cm-arrow)" />
                  {/* Dark/Light labels — offset beside the arrow for vertical, above for horizontal */}
                  {direction.includes("top") || direction.includes("bottom") ? (
                    <>
                      <text x={a.x1 + 10} y={a.y1 + 3} textAnchor="start" fill="#34d399" fontSize={7} opacity={0.7} fontFamily="sans-serif">dark</text>
                      <text x={a.x2 + 10} y={a.y2 + 3} textAnchor="start" fill="#34d399" fontSize={7} opacity={0.7} fontFamily="sans-serif">light</text>
                    </>
                  ) : (
                    <>
                      <text x={a.x1} y={a.y1 - 6} textAnchor="middle" fill="#34d399" fontSize={7} opacity={0.7} fontFamily="sans-serif">dark</text>
                      <text x={a.x2} y={a.y2 - 6} textAnchor="middle" fill="#34d399" fontSize={7} opacity={0.7} fontFamily="sans-serif">light</text>
                    </>
                  )}
                </>
              );
            })() : null}
          </svg>
        </div>

        {/* Direction buttons */}
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          {availableDirections.map(key => (
            <button key={key} onClick={() => onDirectionChange(key)}
              style={btnStyle(direction === key)}
              title={dirNames[key]}
            >
              <span style={{ marginRight: 4 }}>{dirLabels[key]}</span>
              {dirNames[key]}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

// ─── Beacon Source Picker with Mini Map ───────────────────────────────────
// Click a light on the mini-map to set it as the beacon source.
function BeaconSourcePicker({ sourceKey, onSourceChange, placedLights, layout, preview, lightMap, nicknames, isLinear }) {
  const isMobile = useIsMobile();
  if (!layout || placedLights.length === 0) return null;

  const boundary = layout.boundary || {};
  const bw = isLinear ? (boundary.length || 20) : (boundary.width || 12);
  const bh = isLinear ? 3 : (boundary.height || 10);

  const maxW = isMobile ? 220 : 280;
  const maxH = isLinear ? 48 : (isMobile ? 130 : 160);
  const aspect = bw / bh;
  let mapW, mapH;
  if (aspect > maxW / maxH) {
    mapW = maxW;
    mapH = maxW / aspect;
  } else {
    mapH = maxH;
    mapW = maxH * aspect;
  }
  const scale = mapW / bw;

  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>
        Source light (click to change):
      </div>
      <div style={{
        background: "#0f172a", borderRadius: 8, border: "1px solid #1e293b",
        padding: 6, display: "inline-block",
      }}>
        <svg width={mapW + 12} height={mapH + 12} viewBox={`-6 -6 ${mapW + 12} ${mapH + 12}`}>
          <rect x={0} y={0} width={mapW} height={mapH} rx={4}
            fill="none" stroke="#334155" strokeWidth={1} strokeDasharray="4,3" />
          {placedLights.map(d => {
            const dx = d.x * scale;
            const dy = isLinear ? mapH / 2 : d.y * scale;
            const previewColor = preview?.[d.key];
            const fill = previewColor ? dimRgbCss(previewColor) : "#64748b";
            const isSource = d.key === sourceKey;
            const segMatch = d.key.match(/^(.+):seg(\d+)$/);
            const lookupKey = segMatch ? segMatch[1] : d.key;
            const baseName = getDeviceLabel(lightMap[lookupKey], nicknames);
            const segLtr = segMatch ? String.fromCharCode(65 + parseInt(segMatch[2])) : null;
            const label = segMatch ? `${baseName} ${segLtr}` : baseName;
            return (
              <g key={d.key} style={{ cursor: "pointer" }} onClick={() => onSourceChange(d.key)}>
                {isSource && (
                  <circle cx={dx} cy={dy} r={11} fill="none" stroke="#34d399"
                    strokeWidth={1} opacity={0.5} strokeDasharray="2,2" />
                )}
                <circle cx={dx} cy={dy} r={isSource ? 7 : 5}
                  fill={fill}
                  stroke={isSource ? "#34d399" : "rgba(255,255,255,0.2)"}
                  strokeWidth={isSource ? 2 : 1} />
                <title>{label}{isSource ? " (source)" : ""}</title>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

// Boost an RGB color so its *effective* saturation is at least minS (0..1).
// HSL saturation alone is misleading: HSL(240, 100%, 90%) is technically
// 100% saturated but reads as washed-out pale blue. We measure effective
// saturation as S × (1 − 2·|L − ½|) — equivalent to HSV saturation when
// the color is bright — so the floor filters out near-white shades the way
// a user would expect. When the floor isn't met we set S=1 and pull L
// toward 0.5 just far enough to satisfy it, preserving the original side
// of 0.5 (so a "darker" shade stays darker, just less black).
function clampSaturation(c, minS) {
  if (!c) return c;
  const { h, s, l } = rgbToHsl(c.r, c.g, c.b);
  const eff = s * (1 - 2 * Math.abs(l - 0.5));
  if (eff >= minS) return c;
  const maxLDelta = (1 - minS) / 2; // distance from 0.5 that still passes at S=1
  const newL = l >= 0.5
    ? Math.min(l, 0.5 + maxLDelta)
    : Math.max(l, 0.5 - maxLDelta);
  const boosted = hslToRgb(h, 1.0, newL);
  return { ...c, r: boosted.r, g: boosted.g, b: boosted.b };
}

function applyMinSat(preview, enabled, pct) {
  if (!preview || !enabled) return preview;
  const minS = Math.max(0, Math.min(1, (pct || 0) / 100));
  const out = {};
  // White (color-temperature) entries are intentionally low-saturation; never
  // clamp them back toward vivid color. They carry a `kelvin`.
  Object.entries(preview).forEach(([k, v]) => { out[k] = v.kelvin != null ? v : clampSaturation(v, minS); });
  return out;
}

// Apply per-device segment fill overrides: "follow" (default — no change),
// "solid" (all segments of this device get the first segment's color), or
// "shades" (tonal shades of one base color). Operates on the preview so
// the previewed map matches what gets sent on Apply.
function applySegmentFillModes(preview, fillModes) {
  if (!preview || !fillModes) return preview;
  const out = { ...preview };
  const byParent = {};
  Object.entries(preview).forEach(([key, color]) => {
    const m = key.match(/^(.+):seg(\d+)$/);
    if (!m) return;
    (byParent[m[1]] ||= []).push({ key, idx: parseInt(m[2]), color });
  });
  Object.entries(byParent).forEach(([parent, segs]) => {
    const mode = fillModes[parent] || "follow";
    if (mode === "follow") return;
    segs.sort((a, b) => a.idx - b.idx);
    const base = segs[0].color;
    if (mode === "solid") {
      segs.forEach(s => { out[s.key] = { ...s.color, r: base.r, g: base.g, b: base.b }; });
    } else if (mode === "shades") {
      const shades = generateTonalShades(base.r, base.g, base.b, segs.length);
      segs.forEach((s, i) => {
        out[s.key] = { ...s.color, r: shades[i].r, g: shades[i].g, b: shades[i].b };
      });
    }
  });
  return out;
}

// Shades/exact toggle, shared by Custom and the preset modes. "shades" expands
// each base color into a tonal range; "exact" uses the colors as-is.
function ShadeToggle({ value, onChange }) {
  return (
    <div style={{
      display: "flex", gap: 4, marginBottom: 12,
      background: "#0f172a", borderRadius: 8, padding: 3, border: "1px solid #1e293b",
    }}>
      {[
        { key: "shades", label: "Create shades" },
        { key: "exact", label: "Use exact colors" },
      ].map(opt => (
        <button key={opt.key}
          onClick={() => onChange(opt.key)}
          style={{
            flex: 1, padding: "6px 10px", borderRadius: 6, border: "none",
            background: value === opt.key ? "#6366f1" : "transparent",
            color: value === opt.key ? "#fff" : "#94a3b8",
            fontSize: 11, fontWeight: 600, cursor: "pointer",
          }}
        >{opt.label}</button>
      ))}
    </div>
  );
}

// The "leave a color out" row (v3.48.0), shared by the room Scenes panel's preset
// modes (via PresetPicker) and every list mode of the per-light scene panel.
// `colors` is the FULL list; `excluded` holds indices currently out. A left-out
// color stays on screen, faded and dashed, because there is no + to get it back.
// Renders nothing for a single color — there's nothing to choose between.
function RemovableSwatches({ colors, excluded, onToggle, onReset }) {
  const list = colors || [];
  if (list.length < 2) return null;
  const out = (excluded || []).filter(i => i < list.length);
  const keptCount = list.length - out.length;
  return (
    <div style={{ marginBottom: 10 }}>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, marginBottom: 6, flexWrap: "wrap" }}>
        <span style={{ fontSize: 11, color: "#64748b" }}>
          {out.length
            ? `Using ${keptCount} of ${list.length} colors · tap a faded one to bring it back`
            : "Tap a color to leave it out"}
        </span>
        {out.length > 0 && onReset && (
          <button onClick={onReset} style={{
            background: "none", border: "none", padding: 0, cursor: "pointer",
            color: "#a5b4fc", fontSize: 11, textDecoration: "underline",
          }}>Use all colors</button>
        )}
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {list.map((c, i) => {
          const isOut = out.includes(i);
          // The last color in can't be taken out: a scene needs one.
          const last = !isOut && keptCount <= 1;
          const toggle = () => { if (!last) onToggle(i); };
          return (
            <div key={i} style={{ position: "relative" }}>
              {/* Same 32px swatch + corner × as the Palette block, so the two
                  read as one gesture; faded + dashed is the lightshow's OFF. */}
              <button onClick={toggle} disabled={last}
                title={isOut ? "Bring this color back"
                     : last ? "A scene needs at least one color"
                     : "Leave this color out"}
                style={{
                  width: 32, height: 32, borderRadius: 6, padding: 0,
                  cursor: last ? "default" : "pointer",
                  background: `rgb(${c.r},${c.g},${c.b})`,
                  opacity: isOut ? 0.22 : 1,
                  border: isOut ? "2px dashed #64748b" : "2px solid rgba(255,255,255,0.15)",
                }} />
              {!isOut && !last && (
                <button onClick={toggle} aria-label="Leave this color out"
                  style={{
                    position: "absolute", top: -6, right: -6,
                    width: 14, height: 14, borderRadius: "50%", border: "none",
                    background: "#475569", color: "#e2e8f0", fontSize: 9,
                    cursor: "pointer", display: "flex", alignItems: "center",
                    justifyContent: "center", lineHeight: 1, padding: 0,
                  }}>&times;</button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// Searchable single-select picker for the preset modes (Teams / NCAA / Flags).
// Filters items by name, previews the selected item's swatches, and lists each
// option with its color chips. Controlled: parent owns `value` (an item name).
//
// Pass `onToggleColor` and the selected item's swatches become the control for
// leaving colors out (v3.48.0): tap one to drop it, tap a faded one to bring it
// back. `excluded` is the list of indices currently out. Without it the picker
// renders its plain read-only swatches.
function PresetPicker({ items, value, onChange, placeholder, isMobile,
                        excluded, onToggleColor, onResetColors }) {
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const filtered = needle ? items.filter(it => it.name.toLowerCase().includes(needle)) : items;
  const selected = items.find(it => it.name === value);
  const selColors = selected ? presetColors(selected.colors) : [];
  const out = (excluded || []).filter(i => i < selColors.length);
  const editable = !!onToggleColor && selColors.length > 1;
  return (
    <div>
      {selected && (
        <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
          <span style={{ fontSize: isMobile ? 13 : 14, fontWeight: 700, color: "#e2e8f0" }}>{selected.name}</span>
          {selected.group && <span style={{ fontSize: 10, color: "#64748b" }}>{selected.group}</span>}
          {!editable && (
            <div style={{ display: "flex", gap: 4, marginLeft: "auto" }}>
              {selColors.map((c, i) => (
                <div key={i} style={{
                  width: 22, height: 22, borderRadius: 5,
                  background: `rgb(${c.r},${c.g},${c.b})`, border: "1px solid rgba(255,255,255,0.25)",
                }} />
              ))}
            </div>
          )}
        </div>
      )}
      {selected && editable && (
        <RemovableSwatches colors={selColors} excluded={out}
          onToggle={onToggleColor} onReset={onResetColors} />
      )}
      <input
        type="text" value={q} onChange={(e) => setQ(e.target.value)}
        placeholder={placeholder || "Search…"}
        style={{
          width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 8,
          border: "1px solid #334155", background: "#0f172a", color: "#e2e8f0",
          fontSize: 13, marginBottom: 6,
        }}
      />
      <div style={{
        maxHeight: 220, overflowY: "auto", border: "1px solid #1e293b",
        borderRadius: 8, background: "rgba(15,23,42,0.5)",
      }}>
        {filtered.length === 0 && (
          <div style={{ padding: 10, fontSize: 12, color: "#64748b" }}>No matches</div>
        )}
        {filtered.map(it => {
          const active = it.name === value;
          const sw = presetColors(it.colors);
          return (
            <button key={it.name} onClick={() => onChange(it.name)}
              style={{
                display: "flex", alignItems: "center", gap: 8, width: "100%",
                textAlign: "left", padding: "7px 10px", border: "none", cursor: "pointer",
                background: active ? "rgba(99,102,241,0.25)" : "transparent",
                color: active ? "#fff" : "#cbd5e1", fontSize: 12,
                borderBottom: "1px solid rgba(30,41,59,0.6)",
              }}>
              <div style={{ display: "flex", gap: 2, flexShrink: 0 }}>
                {sw.slice(0, 4).map((c, i) => (
                  <div key={i} style={{ width: 12, height: 12, borderRadius: 2, background: `rgb(${c.r},${c.g},${c.b})` }} />
                ))}
              </div>
              <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{it.name}</span>
              {it.group && <span style={{ fontSize: 10, color: "#64748b", flexShrink: 0 }}>{it.group}</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function ColorMode({ roomName, hueLights, goveeDevices, onControlHue, onControlGovee, favorites, onFavoritesChange, nicknames, segmentInfo, roomLayouts, fixtures, onApply, onScheduleLook, minSatEnabled, minSatPct, segmentFillModes, onSegmentFillModeChange, sceneAddress, onSceneAddressChange, savedColorState, lightshow, lightshowPatterns, onLightshowSave, lastApplied, excluded = [], aidotLights = [], onNavigateMap }) {
  const isMobile = useIsMobile();
  const [mode, setMode] = useState("palette"); // "palette" | "gradient" | "tonal" | "custom" | "beacon"
  // Color space: "color" (RGB, the default) or "white" (tunable color temperature).
  // In white mode every spatial mode operates in Kelvin and sends true white CT.
  const [colorSpace, setColorSpace] = useState("color");
  const [ctPreset, setCtPreset] = useState(0); // index into CT_PALETTES (palette mode)
  const [maxKelvin, setMaxKelvin] = useState(3000); // upper bound for gradient/beacon/custom
  // customColors: 1-4 user-chosen seed colors. Custom mode randomly
  // assigns each light a (seed, shade) pair with adjacency preference,
  // or — when customShadeMode === "exact" — assigns each light exactly
  // one of the seed colors with no shading.
  const [customColors, setCustomColors] = useState([{ r: 60, g: 100, b: 255 }]);
  const [editingCustomIdx, setEditingCustomIdx] = useState(null);
  // Which tab each My Colors seed shows — {seedIndex: "hue" | "rgb" | "fav"},
  // absent = "hue" — and which seed has its ★ Save label box open. View state
  // only; the colors are the same whichever tab set them.
  const [customTab, setCustomTab] = useState({});
  const [customSaving, setCustomSaving] = useState(null);
  const [customSaveLabel, setCustomSaveLabel] = useState("");
  const [customShadeMode, setCustomShadeMode] = useState("exact"); // "shades" | "exact"
  const [beaconSourceKey, setBeaconSourceKey] = useState(null);
  const [baseColor, setBaseColor] = useState({ r: 40, g: 180, b: 80 });
  // paletteColors = visible/active subset of paletteSource.
  // paletteSource = the "full palette" memory — preserved when count decreases
  // so increasing count restores original colors instead of regenerating them.
  const defaultPalette = [
    { r: 255, g: 60, b: 60 },
    { r: 255, g: 140, b: 30 },
    { r: 255, g: 220, b: 40 },
    { r: 60, g: 200, b: 80 },
    { r: 40, g: 200, b: 220 },
    { r: 60, g: 100, b: 255 },
    { r: 160, g: 60, b: 255 },
    { r: 255, g: 60, b: 180 },
  ];
  const [paletteColors, setPaletteColors] = useState(defaultPalette);
  const [paletteSource, setPaletteSource] = useState(defaultPalette);
  const [editingPaletteIdx, setEditingPaletteIdx] = useState(null);
  const [paletteCategory, setPaletteCategory] = useState("Featured");
  const [paletteSearch, setPaletteSearch] = useState("");
  const [direction, setDirection] = useState("left-right");
  const [brightness, setBrightness] = useState(100); // 0-100%
  const [preview, setPreview] = useState(null); // { deviceKey: {r,g,b}, ... }
  // Scene addressing is PER DEVICE (v3.18.0), persisted in config as
  // `govee_scene_address` and read by the scheduler too — so a scheduled palette
  // paints the room the same way pressing Apply does. It used to be one toggle
  // for the whole room, which meant a rope light you wanted as one color forced
  // the hexa panels to be one color as well.
  //
  // "segments" (default for any device with >1 segment) treats the device as N
  // entries, one per segment, each able to take its own color; "whole" treats it
  // as a single entry and sends one whole-device command. The map's per-device
  // expand badge still supplies real layout positions when present; otherwise
  // "segments" auto-clusters them around the device so gradient/beacon still
  // have spatial variation.
  const addressModeFor = (key) =>
    (sceneAddress?.[key.startsWith("govee:") ? key.slice(6) : key] === "whole")
      ? "whole" : "segments";

  // Target vendor filter: "all" | "hue" | "govee". Restricts which devices a
  // scene touches so e.g. a palette can be applied to Govee strips only without
  // disturbing the Hue bulbs. Default "all".
  const [targetVendor, setTargetVendor] = useState("all");

  // Deterministic assignment seed. The adjacency-aware color assignment is
  // randomized; seeding it (instead of Math.random) makes every client compute
  // the same device→color layout from the same palette, so a second session
  // matches the lights another device already set. "Shuffle" bumps this; it is
  // persisted in room_color_state so a re-roll syncs across sessions.
  const [shuffleSeed, setShuffleSeed] = useState(1);

  // Preset-mode selections (Teams / NCAA / Flags). Stored by name so they
  // survive data edits; default to the first entry so switching into the mode
  // immediately previews something.
  const [selectedTeam, setSelectedTeam] = useState(PRESET_TEAMS[0]?.name || null);
  const [selectedNcaa, setSelectedNcaa] = useState(PRESET_NCAA[0]?.name || null);
  const [selectedFlag, setSelectedFlag] = useState(PRESET_FLAGS[0]?.name || null);
  // Colors left out of each preset scene — see presetExclusion. Shape:
  // { teams: {name, idx:[…]}, ncaa: {…}, flags: {…} }, persisted with the rest
  // of the recipe in room_color_state so a second session opens onto the same set.
  const [presetExcluded, setPresetExcluded] = useState({});

  // Restore the last-applied selection for this room (display-only — pre-selects
  // the same mode/palette/brightness a previous LightEmUp session set, so a
  // second device opens onto accurate state). Seeds once per room; never
  // issues a control command.
  const seededRoom = useRef(null);
  useEffect(() => {
    const s = savedColorState;
    if (!s || seededRoom.current === roomName) return;
    seededRoom.current = roomName;
    if (s.mode) setMode(s.mode);
    if (s.color_space) setColorSpace(s.color_space);
    if (Array.isArray(s.palette_colors) && s.palette_colors.length) {
      setPaletteColors(s.palette_colors);
      // The palette this one was trimmed from (v3.51.6), so + regrows its own
      // colors after a reload instead of inventing tints of the ones left.
      setPaletteSource(Array.isArray(s.palette_source) && s.palette_source.length
        ? s.palette_source : s.palette_colors);
    }
    if (s.base_color) setBaseColor(s.base_color);
    if (typeof s.brightness === "number") setBrightness(s.brightness);
    if (s.direction) setDirection(s.direction);
    // s.address_segments is the pre-v3.18.0 room-level setting. It's deliberately
    // NOT restored: the backend migrated it into per-device govee_scene_address
    // at startup, and that map is now the only source of the answer.
    if (s.target_vendor) setTargetVendor(s.target_vendor);
    if (typeof s.shuffle_seed === "number") setShuffleSeed(s.shuffle_seed);
    if (s.selected_team) setSelectedTeam(s.selected_team);
    if (s.selected_ncaa) setSelectedNcaa(s.selected_ncaa);
    if (s.selected_flag) setSelectedFlag(s.selected_flag);
    if (s.preset_excluded && typeof s.preset_excluded === "object") setPresetExcluded(s.preset_excluded);
    if (Array.isArray(s.custom_colors) && s.custom_colors.length) setCustomColors(s.custom_colors);
    if (s.custom_shade_mode) setCustomShadeMode(s.custom_shade_mode);
    if (s.beacon_source_key) setBeaconSourceKey(s.beacon_source_key);
    if (typeof s.max_kelvin === "number") setMaxKelvin(s.max_kelvin);
    if (typeof s.ct_preset === "number") setCtPreset(s.ct_preset);
  }, [roomName, savedColorState]);

  // ─── What "Apply & animate" is about to do (v3.53.1) ─────────────────
  // It used to just say "animate" and inherit whatever pattern the room had
  // stored, which could be one nobody remembered choosing — press it on a
  // two-color scene with Accent stored and the room goes one color with a
  // single dot moving, which is Accent working correctly and looks like a bug.
  // Name the pattern, describe it, and let it be changed without leaving.
  const [animatePattern, setAnimatePattern] = useState(null);
  const animPatterns = (lightshowPatterns || [])
    .filter(p => (lightshow?.patterns || []).includes(p.key));
  const animKey = animatePattern || lightshow?.effective_pattern
    || (animPatterns[0] && animPatterns[0].key) || null;
  const animMeta = animPatterns.find(p => p.key === animKey) || null;
  const animBlurb = animMeta ? animMeta.blurb : "";
  // Apply progress state
  const [applying, setApplying] = useState(false);
  const [applyPhase, setApplyPhase] = useState(null); // "resetting" | "applying" | null
  const [applyTotal, setApplyTotal] = useState(0);
  const [applyDone, setApplyDone] = useState(0);
  const [applyEndAt, setApplyEndAt] = useState(0);
  const [tickNow, setTickNow] = useState(0);
  // Name of the device/segment currently being updated — surfaced as text
  // because rooms with many segments take 40s+ (1.8s stagger per cloud panel).
  const [applyLabel, setApplyLabel] = useState("");

  // Tick clock for the countdown while applying
  useEffect(() => {
    if (!applying) return;
    setTickNow(Date.now());
    const id = setInterval(() => setTickNow(Date.now()), 250);
    return () => clearInterval(id);
  }, [applying]);

  // Scene apply runs server-side (POST /scenes/room-apply); the backend owns the
  // timing and emits "scene_apply" SSE progress events. app.js re-broadcasts
  // those as a window event. Reflect them here so any open session — including
  // one that didn't start the apply — shows live progress. The apply keeps
  // running even if this panel unmounts or the browser closes.
  useEffect(() => {
    const onProgress = (e) => {
      const d = e.detail;
      // Scope, not room — see the same filter in room-section.js (v3.34.0).
      if (!d || (d.scope || d.room) !== roomName) return;
      if (d.active === false) {
        setApplying(false);
        setApplyPhase(null);
        setApplyLabel("");
        return;
      }
      setApplying(true);
      if (d.phase) setApplyPhase(d.phase);
      if (typeof d.total === "number") setApplyTotal(d.total);
      if (typeof d.done === "number") setApplyDone(d.done);
      if (d.label !== undefined) setApplyLabel(d.label || "");
      if (typeof d.end_at === "number") setApplyEndAt(d.end_at);
    };
    window.addEventListener("lightemup-scene-apply", onProgress);
    return () => window.removeEventListener("lightemup-scene-apply", onProgress);
  }, [roomName]);

  const secondsLeft = applying ? Math.max(0, Math.ceil((applyEndAt - tickNow) / 1000)) : 0;

  const allLights = [
    ...hueLights.map(l => ({ ...l, _controlFn: onControlHue })),
    ...goveeDevices.map(d => ({ ...d, _controlFn: onControlGovee })),
    // AiDot lights (v3.77.0) are ordinary scene lights: one color each. They
    // arrive with `capabilities` filled in by RoomSection (aidotSceneLights).
    ...aidotLights,
  ];

  const lightMap = {};
  allLights.forEach(l => { lightMap[deviceKey(l)] = l; });

  // Get the active layout for this room
  const layout = roomLayouts?.[roomName];
  // Declared HERE, above the useCallback dependency lists below that read it
  // during render (v3.64.0). It used to sit ~1300 lines further down, which only
  // worked because in-browser Babel turned `const` into `var`: those lists saw
  // `undefined` (the callbacks themselves run later and saw the real value).
  // Precompiled, `const` keeps its rules and reading it early throws.
  const isLinear = layout?.mode === "linear";
  const devices = layout?.devices || {};
  const segments = layout?.segments || {};
  const gridSize = layout?.grid_size || 40;

  // Build placed lights list. Three cases per device:
  //   device set to "segments" + map has expanded positions → use them
  //   device set to "segments" + no positions → auto-cluster N segments
  //     near the device position so gradient/beacon get spatial variation
  //   device set to "whole"                      → single entry at device pos
  // Which vendors have color-capable devices placed in this room — drives
  // whether the All/Hue/Govee filter is worth showing, and lets us fall back
  // to "all" if the saved filter targets a vendor that's no longer here.
  const placedVendors = { hue: false, govee: false };
  Object.keys(devices).forEach((key) => {
    const light = lightMap[key];
    if (!light?.capabilities?.has_color) return;
    if (key.startsWith("hue:")) placedVendors.hue = true;
    else if (key.startsWith("govee:")) placedVendors.govee = true;
  });
  const effectiveVendor =
    (targetVendor === "hue" && !placedVendors.hue) ||
    (targetVendor === "govee" && !placedVendors.govee)
      ? "all" : targetVendor;

  // Shared with Settings and mirrored by the backend's gv_segment_count — see
  // goveeSegmentCount in utils.js for why the two must agree.
  const segCountFor = (light) => goveeSegmentCount(light, segmentInfo);

  // Does the vendor filter let this device into the scene? AiDot lights only
  // join with "All" (the filter's choices are Hue and Govee).
  const inVendor = (key) =>
    effectiveVendor === "all"
    || (effectiveVendor === "hue" && key.startsWith("hue:"))
    || (effectiveVendor === "govee" && key.startsWith("govee:"));

  const placedColorLights = [];
  const placeEntries = (key, pos, unplaced = false) => {
    const light = lightMap[key];
    if (!light?.capabilities?.has_color) return;
    if (!inVendor(key)) return;
    const segData = unplaced ? null : segments[key];
    const segCountForDevice = segCountFor(light);
    const addressIndividual = addressModeFor(key) === "segments" && segCountForDevice > 1;

    if (addressIndividual && segData?.expanded && segData.positions) {
      // Layout-placed: use explicit positions.
      Object.entries(segData.positions).forEach(([si, sp]) => {
        placedColorLights.push({ key: `${key}:seg${si}`, x: sp.x, y: sp.y, parentKey: key, segIndex: parseInt(si) });
      });
    } else if (addressIndividual) {
      // Synthetic cluster: spread N segments horizontally over ~3 grid
      // units at the device's position. Just enough variation for
      // gradient/beacon to produce distinct shades.
      const spread = Math.min(3, segCountForDevice * 0.5);
      const step = segCountForDevice > 1 ? spread / (segCountForDevice - 1) : 0;
      for (let i = 0; i < segCountForDevice; i++) {
        placedColorLights.push({
          key: `${key}:seg${i}`,
          x: pos.x - spread / 2 + step * i,
          y: pos.y,
          parentKey: key,
          segIndex: i,
          synthetic: true,   // no real per-segment layout — see computePalette
          ...(unplaced ? { unplaced: true } : {}),
        });
      }
    } else {
      placedColorLights.push({ key, x: pos.x, y: pos.y, ...(unplaced ? { unplaced: true } : {}) });
    }
  };
  Object.entries(devices).forEach(([key, pos]) => placeEntries(key, pos));

  // Color lights in the room that aren't on the map (v3.77.0). A scene used to
  // skip them without a word, so every light added to a room got nothing from
  // Apply until someone laid it out. Now they always get a color:
  //   - nothing placed at all → they stand in a row (so every mode still works);
  //   - some placed → `fillUnplaced` gives each one of the look's colors after
  //     the placed lights are colored, the way the Pi deals unplaced lights last.
  const unplacedColorKeys = allLights
    .filter(l => l?.capabilities?.has_color)
    .map(l => deviceKey(l))
    .filter(k => !devices[k] && inVendor(k));
  const unplacedNames = unplacedColorKeys.map(k => getDeviceLabel(lightMap[k], nicknames));
  const nothingPlaced = placedColorLights.length === 0;
  if (nothingPlaced) unplacedColorKeys.forEach((k, i) => placeEntries(k, { x: i * 5, y: 0 }, true));

  const hasLayout = placedColorLights.length > 0;
  const hasColorLights = allLights.some(l => l?.capabilities?.has_color);

  // The segmented Govee devices placed in this room — one row each in the scene
  // addressing control. Driven off the LAYOUT (not the raw device list) so it
  // lists exactly the devices a scene here can actually paint.
  const segmentedDevicesInRoom = Object.keys(devices)
    .filter(k => k.startsWith("govee:"))
    .map(key => {
      const light = lightMap[key];
      return { key, light, slug: key.slice(6), count: segCountFor(light),
               name: nicknames?.[key] || light?.name
                     || (light?.sku ? GOVEE_SKU_NAMES?.[light.sku] : null) || key.slice(6) };
    })
    .filter(d => d.light?.capabilities?.has_color && d.count > 1)
    // Hidden while the filter is Hue-only (v3.51.6): they'd edit devices this
    // apply won't touch.
    .filter(() => effectiveVendor !== "hue");

  // key → its placed entry (own x/y + synthetic flag), for the preview sort.
  const placedByKey = {};
  placedColorLights.forEach(p => { placedByKey[p.key] = p; });

  // The palette is a *pool*, not a per-light list: with more colors than lights,
  // the assignment (computePalette) picks a distinct subset sized to the room
  // and Shuffle re-rolls which colors are used. So we deliberately DON'T trim
  // the palette down to the light/segment count — that would strand the rest of
  // the palette and make Shuffle cycle the same two colors. The room only ever
  // *shows* as many colors as it has lights; the extras stay in the shuffle pool.

  // ─── Adjacency graph (for palette mode) ─────────────────────────────
  // Two entries (lights or segments) are adjacent if any of:
  //   1. They're within the spatial threshold on the map — segments included.
  //      A segment constrains nearby segments of OTHER devices and nearby
  //      whole lights, so two strips placed side by side (and a strip next to
  //      a bulb) get distinct colors across their border. (Previously segments
  //      never spatially constrained non-mates, to keep a lone hexa's 7 panels
  //      from over-constraining the room; but that silently dropped the
  //      strip-to-strip / strip-to-bulb borders people actually want. A hexa
  //      sitting close to other lights now constrains them — if the palette is
  //      too small the graceful relax fallbacks below still resolve it.)
  //   2. They're segments of the same parent device (intra-device segments
  //      are mutually adjacent regardless of distance — siblings of one hexa
  //      must all be distinct).
  //   3. Their parent devices share a fixture (intra-fixture distinctness).
  //   4. One is spatially adjacent to a fixture-mate of the other (any
  //      fixture member "borrows" all its fixture-mates' adjacencies).
  const buildAdjacency = useCallback((entries) => {
    const threshold = 8; // grid units — roughly "touching" distance
    const adj = {};
    entries.forEach(e => { adj[e.key] = new Set(); });

    const parentKey = (k) => {
      const m = k.match(/^(.+):seg\d+$/);
      return m ? m[1] : k;
    };
    const isSegment = (k) => /:seg\d+$/.test(k);

    // 1. Spatial adjacency: any two entries within the threshold are adjacent,
    // segments included. (Same-parent segment pairs are also forced adjacent by
    // rule 1b below regardless of distance, so the spatial check is redundant
    // for them but harmless — the Set dedupes.)
    for (let i = 0; i < entries.length; i++) {
      for (let j = i + 1; j < entries.length; j++) {
        const ki = entries[i].key, kj = entries[j].key;
        const dx = entries[i].x - entries[j].x;
        const dy = entries[i].y - entries[j].y;
        const dist = Math.sqrt(dx * dx + dy * dy);
        if (dist < threshold) {
          adj[ki].add(kj);
          adj[kj].add(ki);
        }
      }
    }

    // 1b. Intra-device segments: every segment pair of the same parent is
    // adjacent, regardless of spatial distance, so the 7 hexa panels always
    // pick 7 distinct palette colors.
    const segByParent = {};
    entries.forEach(e => {
      if (isSegment(e.key)) (segByParent[parentKey(e.key)] ||= []).push(e.key);
    });
    Object.values(segByParent).forEach(siblings => {
      for (let i = 0; i < siblings.length; i++) {
        for (let j = i + 1; j < siblings.length; j++) {
          adj[siblings[i]].add(siblings[j]);
          adj[siblings[j]].add(siblings[i]);
        }
      }
    });

    // Map parent device key → fixture id, and fixture id → entry keys present
    // in this room's adjacency (so a fixture's segments inherit membership).
    const deviceToFixture = {};
    Object.entries(fixtures || {}).forEach(([fid, fix]) => {
      (fix.members || []).forEach(m => { deviceToFixture[m] = fid; });
    });
    const fixtureEntries = {};
    entries.forEach(e => {
      const fid = deviceToFixture[parentKey(e.key)];
      if (fid) (fixtureEntries[fid] ||= []).push(e.key);
    });

    // 2. Intra-fixture: every pair of fixture-mate entries is adjacent
    Object.values(fixtureEntries).forEach(members => {
      for (let i = 0; i < members.length; i++) {
        for (let j = i + 1; j < members.length; j++) {
          adj[members[i]].add(members[j]);
          adj[members[j]].add(members[i]);
        }
      }
    });

    // 3. Propagate: snapshot edges, then for each edge (X, Y) extend to all
    // of Y's fixture-mates and all of X's fixture-mates
    const edges = [];
    Object.entries(adj).forEach(([k, neighbors]) => {
      neighbors.forEach(n => { if (k < n) edges.push([k, n]); });
    });
    edges.forEach(([x, y]) => {
      const xFid = deviceToFixture[parentKey(x)];
      const yFid = deviceToFixture[parentKey(y)];
      if (yFid && fixtureEntries[yFid]) {
        fixtureEntries[yFid].forEach(yMate => {
          if (yMate !== x) { adj[x].add(yMate); adj[yMate].add(x); }
        });
      }
      if (xFid && fixtureEntries[xFid]) {
        fixtureEntries[xFid].forEach(xMate => {
          if (xMate !== y) { adj[y].add(xMate); adj[xMate].add(y); }
        });
      }
    });

    return adj;
  }, [fixtures]);

  // ─── Gradient mode: project devices along a direction vector ────────
  const computeGradient = useCallback(() => {
    if (placedColorLights.length === 0) return null;

    // Direction vectors
    const dirVectors = {
      "left-right": { dx: 1, dy: 0 },
      "right-left": { dx: -1, dy: 0 },
      "top-bottom": { dx: 0, dy: 1 },
      "bottom-top": { dx: 0, dy: -1 },
      "center-out": null, // special: radial
    };

    const count = placedColorLights.length;
    const shades = generateTonalShades(baseColor.r, baseColor.g, baseColor.b, count);

    let sorted;
    if (direction === "center-out") {
      // Radial: distance from centroid
      const cx = placedColorLights.reduce((s, d) => s + d.x, 0) / count;
      const cy = placedColorLights.reduce((s, d) => s + d.y, 0) / count;
      sorted = placedColorLights.map(d => ({
        key: d.key,
        proj: Math.sqrt((d.x - cx) ** 2 + (d.y - cy) ** 2),
      })).sort((a, b) => a.proj - b.proj);
    } else {
      const vec = dirVectors[direction];
      sorted = placedColorLights.map(d => ({
        key: d.key,
        proj: d.x * vec.dx + d.y * vec.dy,
      })).sort((a, b) => a.proj - b.proj);
    }

    const result = {};
    sorted.forEach((item, i) => { result[item.key] = shades[i]; });
    return result;
  }, [placedColorLights, baseColor, direction]);

  // ─── Palette mode: graph-coloring with global usage + perceptual spacing ──
  const computePalette = useCallback(() => {
    if (placedColorLights.length === 0 || paletteColors.length === 0) return null;

    // Look-alikes merged first (v3.61.0): two colors a bulb shows as one must not
    // count as "different" when neighbors are kept apart. See ledDistinct.
    const colors = ledDistinct(paletteColors);
    const N = colors.length;

    // LINEAR layouts: a clean positional cycle (ABCABC…) down the strip. This
    // beats graph-coloring here — in a compacted line every entry sits ~1 unit
    // from its neighbours, so the spatial adjacency graph (threshold 8) makes
    // each node adjacent to ~7 others each side; with a small palette (e.g. 3
    // colors) that graph is uncolorable and the relax fallbacks emit adjacent
    // repeats. The cycle instead guarantees distinct neighbours whenever N ≥ 2
    // (matching Custom/Teams/Flags). Palette colors are first ordered so
    // consecutive cycle positions are perceptually distinct — this is the
    // "respect adjacency when deciding which color is A/B/C" step, and matters
    // at N ≥ 4 (for N ≤ 3 every cyclic order is equivalent). Shuffle rotates the
    // starting phase, so short strips still re-roll which colors appear.
    const cycleOrder = orderPaletteForCycle(colors);
    const seedKey = `${roomName}|palette|${shuffleSeed}`;
    // A LINE is one walk, strips included — see lineOrder / splitStrips.
    if (isLinear) {
      const offset = Math.floor(seededRng(seedKey)() * N);
      const result = {};
      lineOrder(placedColorLights, devices).forEach((d, i) => {
        result[d.key] = colors[cycleOrder[(i + offset) % N]];
      });
      return result;
    }

    // On a floor plan each segmented device cycles on its own segIndex, out of
    // the graph — see splitStrips.
    const { loose, strips } = splitStrips(placedColorLights);
    const stripColors = assignStrips(strips, N, seedKey, (pos) => colors[cycleOrder[pos]]);

    // EVERY segmented device is held out of the graph, laid out or not (v3.21.0
    // — it used to be only the un-laid-out ones). Two reasons, and both are
    // real:
    //   - un-laid-out segments carry synthetic positions with no spatial meaning,
    //     so two strips dropped at the same corner produce ~30 mutually-adjacent
    //     nodes a small palette can't color, and the relax fallback then emits
    //     an arbitrary-looking assignment;
    //   - laid-out segments DO have meaning, but the graph colorer only promises
    //     "neighbours differ", not "the run alternates cleanly", so a nearby lamp
    //     could still break the pattern the strip is supposed to show.
    // Either way the strip is one object and gets one cycle.
    const anchored = loose;

    const rng = seededRng(seedKey);
    const adj = buildAdjacency(anchored);

    // Precompute HSL for each palette color
    const hsl = colors.map(c => rgbToHsl(c.r, c.g, c.b));

    // ─── One cost model for the whole assignment (v3.37.0) ────────────
    // The three phases below — greedy seed, swap pass, repair — used to judge
    // "conflict" three different and mutually inconsistent ways: a hard boolean
    // gate with two relax fallbacks, a 1-or-100 binary cost, and a
    // zero-violations-only rule. The disagreement is what shipped bad rooms.
    //
    // The binary cost was the worst of it: "identical color" and "0.13 apart"
    // priced the SAME, so on a 3-bulb fixture the optimizer was indifferent
    // between (crimson, crimson, yellow) and (orange, crimson, pink) and kept
    // whichever it happened to reach first. A person is not indifferent.
    //
    // All three phases now minimize ONE continuous penalty with one invariant:
    // **an exact repeat always costs more than any two distinct colors.** That
    // is what makes "three colors across three bulbs" win even when the palette
    // holds no perfect answer — which is the normal case, not the exception.
    const perceptualDist = (i, j) => {
      const a = hsl[i], b = hsl[j];
      let dh = Math.abs(a.h - b.h);
      if (dh > 0.5) dh = 1 - dh;
      const dl = Math.abs(a.l - b.l);
      const ds = Math.abs(a.s - b.s);
      // Hue is meaningless between near-greys — compare tone alone.
      if (Math.min(a.s, b.s) < 0.2) return dl + ds * 0.3;
      // Hue leads, but lightness genuinely separates two tones of one family.
      // The old metric CLAMPED any same-family pair below the conflict
      // threshold (Math.min(0.13, …) against a 0.15 gate), which declared a
      // deep crimson and a pale pink indistinguishable. They aren't — and that
      // clamp is why a four-color palette could collapse to two usable colors
      // and then fail to fill a three-bulb fixture at all.
      return dh * 2 + dl * 0.9 + ds * 0.35;
    };

    // Distance at which two colors read as comfortably different. Below it the
    // penalty rises smoothly to DISTINCT_CAP; there is no cliff to fall off.
    const COMFORT_DIST = 0.28;
    // Ceiling for a distinct-but-close pair. Strictly below the 1 charged for
    // an exact repeat — that gap IS the invariant.
    const DISTINCT_CAP = 0.8;
    const conflict = (ci, cj) => {
      if (ci === cj) return 1;
      const d = perceptualDist(ci, cj);
      if (d >= COMFORT_DIST) return 0;
      const t = (COMFORT_DIST - d) / COMFORT_DIST;
      return t * t * DISTINCT_CAP;
    };

    // ─── Which pairs must never match, as opposed to prefer not to ────
    //   - fixture mates: the user's explicit "one housing, several bulbs";
    //   - segment siblings: panels of one multi-segment device.
    // (Segmented devices are held out of this graph and cycled instead, so the
    // sibling case only bites on a linear layout. It stays because the rule is
    // about the relationship, not about which caller happens to hit it.)
    const parentKeyOf = (k) => {
      const m = k.match(/^(.+):seg\d+$/);
      return m ? m[1] : k;
    };
    const isSegmentKey = (k) => /:seg\d+$/.test(k);
    const keyToFixture = {};
    Object.entries(fixtures || {}).forEach(([fid, fix]) => {
      (fix.members || []).forEach(m => { keyToFixture[m] = fid; });
    });
    const mustBeDistinct = (a, b) => {
      if (a === b) return false;
      const pa = parentKeyOf(a), pb = parentKeyOf(b);
      if (isSegmentKey(a) && isSegmentKey(b) && pa === pb) return true;
      const fa = keyToFixture[pa];
      const fb = keyToFixture[pb];
      return !!(fa && fa === fb);
    };
    // A violation between mates outranks a merely-spatial one by this much.
    const FIXTURE_VIOL_COST = 100;
    // ...and costs MORE the closer the two mates sit on the map (v3.69.0). A
    // fixture's mates are all "must differ", so with fewer colors than bulbs (two
    // colors, the three-bulb Triple Lamp) every assignment breaks exactly one pair
    // and they all cost the same — the dealer was indifferent between red, green,
    // red and red, green, green, and shipped the second. Weighting by closeness
    // makes an unavoidable repeat land on the two bulbs farthest apart. Mates with
    // no position keep the flat cost.
    const posOf = {};
    anchored.forEach(d => { posOf[d.key] = d; });
    const mateWeight = (a, b) => {
      const pa = posOf[a], pb = posOf[b];
      if (!pa || !pb || pa.x == null || pb.x == null) return 1;
      return 1 + 1 / (1 + Math.hypot(pa.x - pb.x, pa.y - pb.y));
    };
    const pairCost = (a, b, ca, cb) =>
      (mustBeDistinct(a, b) ? FIXTURE_VIOL_COST * mateWeight(a, b) : 1) * conflict(ca, cb);

    // ─── Greedy seed: most-constrained entry first ────────────────────
    const sorted = [...anchored].sort((a, b) =>
      (adj[b.key]?.size || 0) - (adj[a.key]?.size || 0)
    );

    const usage = new Array(N).fill(0);
    const assignment = {};

    sorted.forEach(device => {
      const placed = [];
      adj[device.key]?.forEach(nk => {
        if (assignment[nk] !== undefined) placed.push([nk, assignment[nk]]);
      });
      // Score EVERY color, always. The old gate → relax-1 → relax-2 cascade
      // collapses into this: there is no candidate set that can come up empty,
      // and the worst case is simply the least-bad color rather than an
      // arbitrary one from the bottom of the ladder.
      let best = [], bestCost = Infinity, bestUse = Infinity;
      for (let i = 0; i < N; i++) {
        let cost = 0;
        for (const [nk, nIdx] of placed) cost += pairCost(device.key, nk, i, nIdx);
        // Usage balance is a TIE-BREAK, not a constraint. It used to be the
        // outer loop (pick the lowest-usage tier, THEN look at color), which is
        // how a well-balanced but ugly assignment beat a slightly lopsided
        // clean one.
        const better = cost < bestCost - 1e-9;
        const tied = Math.abs(cost - bestCost) < 1e-9;
        if (better || (tied && usage[i] < bestUse)) {
          bestCost = cost; bestUse = usage[i]; best = [i];
        } else if (tied && usage[i] === bestUse) {
          best.push(i);
        }
      }
      const chosen = best[Math.floor(rng() * best.length)];
      assignment[device.key] = chosen;
      usage[chosen]++;
    });

    // ─── Swap pass: exchange two entries' colors when it lowers the bill ──
    // The greedy pass is myopic — it can't undo an early choice that boxed in
    // a later one. Swapping preserves the color balance exactly, so it's the
    // cheap global fix to try first.
    const deltaSwap = (a, b) => {
      const ca = assignment[a], cb = assignment[b];
      if (ca === cb) return 0;
      let before = 0, after = 0;
      adj[a]?.forEach(nk => {
        if (nk === b) return;
        const cn = assignment[nk];
        if (cn === undefined) return;
        before += pairCost(a, nk, ca, cn);
        after += pairCost(a, nk, cb, cn);
      });
      adj[b]?.forEach(nk => {
        if (nk === a) return;
        const cn = assignment[nk];
        if (cn === undefined) return;
        before += pairCost(b, nk, cb, cn);
        after += pairCost(b, nk, ca, cn);
      });
      return after - before;
    };
    const deviceKeys = Object.keys(assignment);
    for (let iter = 0; iter < 100; iter++) {
      let bestSwap = null;
      let bestDelta = 0;
      for (let i = 0; i < deviceKeys.length; i++) {
        for (let j = i + 1; j < deviceKeys.length; j++) {
          const d = deltaSwap(deviceKeys[i], deviceKeys[j]);
          if (d < bestDelta) {
            bestDelta = d;
            bestSwap = [deviceKeys[i], deviceKeys[j]];
          }
        }
      }
      if (!bestSwap) break;
      const [a, b] = bestSwap;
      const tmp = assignment[a];
      assignment[a] = assignment[b];
      assignment[b] = tmp;
    }

    // ─── Repair pass: recolor a single entry when that lowers the bill ────
    // The old version only recolored when it found a color that violated
    // NOTHING, and otherwise left the violation untouched — so it did nothing
    // in precisely the rooms that needed it (an isolated fixture with a small
    // palette). Taking the least-bad color instead means it can always make
    // progress, and the strict-improvement test means it can never make things
    // worse. Unlike the swap pass this changes the color balance, which is why
    // it runs second.
    const costAt = (key, idx) => {
      let c = 0;
      (adj[key] || []).forEach(nk => {
        if (nk !== key && assignment[nk] !== undefined) {
          c += pairCost(key, nk, idx, assignment[nk]);
        }
      });
      return c;
    };
    for (let pass = 0; pass < 8; pass++) {
      let improved = false;
      for (const a of deviceKeys) {
        const cur = costAt(a, assignment[a]);
        if (cur === 0) continue;
        let bestIdx = assignment[a], bestCost = cur;
        for (let i = 0; i < N; i++) {
          if (i === assignment[a]) continue;
          const c = costAt(a, i);
          if (c < bestCost - 1e-9) { bestCost = c; bestIdx = i; }
        }
        if (bestIdx !== assignment[a]) {
          usage[assignment[a]]--;
          assignment[a] = bestIdx;
          usage[bestIdx]++;
          improved = true;
        }
      }
      if (!improved) break;
    }

    const result = {};
    Object.entries(assignment).forEach(([key, ci]) => {
      result[key] = colors[ci];
    });

    // Overlay every strip's own cycle (computed up front, shared with the
    // isLinear branch). Colors are pre-ordered so consecutive cycle positions
    // are perceptually distinct, which matters at N ≥ 4.
    return { ...result, ...stripColors };
  }, [placedColorLights, paletteColors, buildAdjacency, fixtures, roomName, shuffleSeed, isLinear]);

  // When no shade satisfies the gap, take the LEAST BAD one rather than the first
  // shuffled one (v3.51.1). On a strip every segment neighbors every other, so any
  // run longer than the number of gap-respecting shades ends up here — and "first
  // shuffled" could hand a segment the very shade its neighbor already has, which
  // is the one thing these modes promise can't happen. Furthest-from-any-neighbor
  // still can't give eight distinct shades to ten lights, but it never repeats
  // while a different shade is free, and it degrades by distance instead of luck.
  // `indices` is already shuffled, so ties break on the room's seed and Shuffle
  // still re-rolls the arrangement.
  function furthestShade(indices, neighborIndices) {
    const used = [...neighborIndices];
    if (!used.length) return indices[0];
    let best = indices[0], bestGap = -1;
    for (const idx of indices) {
      const gap = Math.min(...used.map(n => Math.abs(idx - n)));
      if (gap > bestGap) { best = idx; bestGap = gap; }
    }
    return best;
  }

  // ─── Tonal mode: 8 shades of one color, randomly assigned with adjacency gap ─
  const computeTonal = useCallback(() => {
    if (placedColorLights.length === 0) return null;
    const rng = seededRng(`${roomName}|tonal|${shuffleSeed}`);
    const shades = generateTonalShades(baseColor.r, baseColor.g, baseColor.b, 8);
    const adj = buildAdjacency(placedColorLights);

    // Sort most-constrained-first (most neighbors)
    const sorted = [...placedColorLights].sort((a, b) =>
      (adj[b.key]?.size || 0) - (adj[a.key]?.size || 0)
    );

    const assignment = {}; // key → shade index
    sorted.forEach(device => {
      const neighborIndices = new Set();
      adj[device.key]?.forEach(nk => {
        if (assignment[nk] !== undefined) neighborIndices.add(assignment[nk]);
      });

      // Shuffle shade indices, then pick the first that is ≥2 steps from every neighbor
      const indices = Array.from({ length: 8 }, (_, i) => i);
      for (let i = 7; i > 0; i--) {
        const j = Math.floor(rng() * (i + 1));
        [indices[i], indices[j]] = [indices[j], indices[i]];
      }

      let chosen = -1;
      for (const idx of indices) {
        const tooClose = [...neighborIndices].some(n => Math.abs(idx - n) < 2);
        if (!tooClose) { chosen = idx; break; }
      }
      if (chosen === -1) chosen = furthestShade(indices, neighborIndices);
      assignment[device.key] = chosen;
    });

    const result = {};
    Object.entries(assignment).forEach(([key, idx]) => { result[key] = shades[idx]; });
    return result;
  }, [placedColorLights, baseColor, buildAdjacency, roomName, shuffleSeed]);

  // ─── Beacon mode: one color, brightness falls off with distance from source ─
  const computeBeacon = useCallback(() => {
    if (placedColorLights.length === 0) return null;
    const source = placedColorLights.find(d => d.key === beaconSourceKey) || placedColorLights[0];

    const dists = placedColorLights.map(d => {
      if (isLinear) return Math.abs(d.x - source.x);
      const dx = d.x - source.x;
      const dy = d.y - source.y;
      return Math.sqrt(dx * dx + dy * dy);
    });
    const maxDist = Math.max(...dists, 0.0001);

    const result = {};
    placedColorLights.forEach((d, i) => {
      const t = dists[i] / maxDist; // 0 at source, 1 at far edge
      const bri = Math.round(brightness * (1 - t) + 5 * t);
      result[d.key] = { r: baseColor.r, g: baseColor.g, b: baseColor.b,
        brightness: Math.max(5, Math.min(100, bri)) };
    });
    return result;
  }, [placedColorLights, baseColor, beaconSourceKey, brightness, isLinear]);

  // ─── Custom mode: 1-4 seed colors, assigned as a simple repeating cycle.
  // Devices are ordered spatially and colored A,B,C,A,B,C… along that order
  // so the result reads as a clean repeating pattern (the thing people
  // actually expect from "use my 2-3 colors"). No adjacency graph here —
  // the positional cycle inherently keeps neighbors distinct:
  //   • Linear layouts sort left-to-right → ABABAB / ABCABC down the strip.
  //   • Floor plans sort row-major (top→bottom, then left→right) and shift
  //     each row by one so the pattern staggers into a checkerboard/diagonal
  //     instead of stacking the same color vertically.
  // "Shades" mode advances to a fresh tonal shade on each wrap of the
  // palette so repeats of a seed aren't identical. Shuffle rotates the
  // starting phase so a re-roll gives a different-but-still-repeating
  // proposal. ─────────────────────────────────────────────────────────
  const computeCustom = useCallback(() => {
    if (placedColorLights.length === 0 || customColors.length === 0) return null;
    const exact = customShadeMode === "exact";
    // Exact colors: merge look-alikes (v3.61.0, see ledDistinct). Shades mode is
    // left alone — its tonal steps of one color are the point of choosing it.
    const seeds = exact ? ledDistinct(customColors) : customColors;
    const M = seeds.length;
    const SHADES_PER_SEED = exact ? 1 : 4;

    // Each seed slot is either a color ({r,g,b}) or a white temperature
    // ({r,g,b,kelvin} — r/g/b is the kelvinToRGB approximation for display,
    // kelvin drives the real CT command on apply). In "exact" mode each seed
    // contributes only itself; in "shades" mode color slots get a tonal range
    // and white slots get a few temperature steps spanning ±~600K.
    const ctE = (k) => ({ ...kelvinToRGB(k), kelvin: k });
    const shadesBySeed = seeds.map(c => {
      const isWhite = c.kelvin != null;
      if (exact) return [isWhite ? ctE(c.kelvin) : c];
      if (isWhite) {
        const lo = Math.max(CT_MIN_K, c.kelvin - 600);
        const hi = Math.min(CT_MAX_K, c.kelvin + 600);
        return spreadKelvin(lo, hi, SHADES_PER_SEED).map(ctE);
      }
      return generateTonalShades(c.r, c.g, c.b, SHADES_PER_SEED);
    });

    const pick = (seedIdx, phase) =>
      shadesBySeed[seedIdx][exact ? 0 : Math.floor(phase / M) % SHADES_PER_SEED];

    // A LINE is one walk, strips included (lineOrder). Color 1 → the leftmost
    // light or segment with no rotation, as it has been since v2.19.7 — Shuffle
    // doesn't reorder a line.
    if (isLinear) {
      const result = {};
      lineOrder(placedColorLights, devices).forEach((d, i) => { result[d.key] = pick(i % M, i); });
      return result;
    }

    // On a floor plan, segmented devices cycle on their own segIndex and sit OUT
    // of the walk below — otherwise a lamp that happens to share their row band
    // steals a column and flips the run's parity part-way along (see splitStrips).
    const { loose, strips } = splitStrips(placedColorLights);
    const result = assignStrips(strips, M, `${roomName}|custom|${shuffleSeed}`, pick);

    // Spatial order. Floor plans bucket y into rows (devices roughly level
    // count as one row) so a row reads left-to-right before dropping down.
    const ROW = 1.5; // grid units that count as "the same row"
    const rowOf = (d) => (isLinear ? 0 : Math.round(d.y / ROW));
    const ordered = [...loose].sort((a, b) => {
      const ra = rowOf(a), rb = rowOf(b);
      if (ra !== rb) return ra - rb;
      if (a.x !== b.x) return a.x - b.x;
      return a.y - b.y;
    });

    // Shuffle rotates which color the cycle starts on — EXCEPT in a linear
    // layout, where custom colors map in order to the lights left-to-right
    // (color 1 → leftmost light/segment, color 2 → second, …). So the line
    // starts on color 0 with no rotation; Shuffle doesn't reorder it.
    const offset = isLinear ? 0 : Math.floor(seededRng(`${roomName}|custom|${shuffleSeed}`)() * M);

    let rowKey = null, rowNum = 0, col = 0;
    ordered.forEach((d) => {
      const r = rowOf(d);
      if (rowKey === null) rowKey = r;
      else if (r !== rowKey) { rowKey = r; rowNum++; col = 0; }
      // Per-row shift (rowNum) staggers the pattern in 2D so vertically
      // adjacent rows don't line up the same color.
      const phase = col + rowNum + offset;
      result[d.key] = pick(((phase % M) + M) % M, phase);
      col++;
    });
    return result;
  }, [placedColorLights, customColors, customShadeMode, roomName, shuffleSeed, isLinear]);

  // ─── Preset modes (Teams / NCAA / Flags) ────────────────────────────
  // Assign an array of exact colors across devices using the same spatial
  // repeating cycle as Custom mode (A,B,C,A,B,C…, row-staggered so neighbors
  // differ). Exact colors only — no shades. Shuffle rotates the start color.
  const cycleAssign = useCallback((colors, seedKey, shadeMode = "exact") => {
    if (placedColorLights.length === 0 || !colors || colors.length === 0) return null;
    const exact = shadeMode !== "shades";
    // Team / college / flag colors: merge look-alikes when exact (v3.61.0).
    if (exact) colors = ledDistinct(colors);
    const M = colors.length;
    const SHADES_PER_SEED = exact ? 1 : 4;
    // exact → each color is itself; shades → a tonal range per color, advanced
    // on each wrap of the cycle so repeats aren't identical (as in Custom mode).
    const shadesBySeed = colors.map(c =>
      exact ? [c] : generateTonalShades(c.r, c.g, c.b, SHADES_PER_SEED)
    );
    const pick = (seedIdx, phase) =>
      ({ ...shadesBySeed[seedIdx][exact ? 0 : Math.floor(phase / M) % SHADES_PER_SEED] });

    // Same rules as Palette and Custom: a LINE is one walk, strips included
    // (lineOrder)...
    if (isLinear) {
      const offset = Math.floor(seededRng(`${roomName}|${seedKey}|${shuffleSeed}`)() * M);
      const result = {};
      lineOrder(placedColorLights, devices).forEach((d, i) => {
        const phase = i + offset;
        result[d.key] = pick(((phase % M) + M) % M, phase);
      });
      return result;
    }

    // ...and on a floor plan a segmented device is one run and cycles on its own
    // segIndex, out of the room's walk.
    const { loose, strips } = splitStrips(placedColorLights);
    const result = assignStrips(strips, M, `${roomName}|${seedKey}|${shuffleSeed}`, pick);

    const ROW = 1.5;
    const rowOf = (d) => (isLinear ? 0 : Math.round(d.y / ROW));
    const ordered = [...loose].sort((a, b) => {
      const ra = rowOf(a), rb = rowOf(b);
      if (ra !== rb) return ra - rb;
      if (a.x !== b.x) return a.x - b.x;
      return a.y - b.y;
    });
    const offset = Math.floor(seededRng(`${roomName}|${seedKey}|${shuffleSeed}`)() * M);
    let rowKey = null, rowNum = 0, col = 0;
    ordered.forEach((d) => {
      const r = rowOf(d);
      if (rowKey === null) rowKey = r;
      else if (r !== rowKey) { rowKey = r; rowNum++; col = 0; }
      const phase = col + rowNum + offset;
      result[d.key] = pick(((phase % M) + M) % M, phase);
      col++;
    });
    return result;
  }, [placedColorLights, roomName, shuffleSeed, isLinear]);

  // The seed key deliberately ignores which colors are left out, so trimming a
  // color keeps the room's cycle phase instead of re-rolling the whole layout.
  const presetFor = (kind, entry, name) =>
    keepPresetColors(presetColors(entry.colors), presetExclusion(presetExcluded, kind, name));
  const computeTeams = useCallback(() => {
    const t = PRESET_TEAMS.find(x => x.name === selectedTeam);
    return t ? cycleAssign(presetFor("teams", t, selectedTeam), `teams|${selectedTeam}`, customShadeMode) : null;
  }, [cycleAssign, selectedTeam, customShadeMode, presetExcluded]);
  const computeNcaa = useCallback(() => {
    const t = PRESET_NCAA.find(x => x.name === selectedNcaa);
    return t ? cycleAssign(presetFor("ncaa", t, selectedNcaa), `ncaa|${selectedNcaa}`, customShadeMode) : null;
  }, [cycleAssign, selectedNcaa, customShadeMode, presetExcluded]);
  const computeFlags = useCallback(() => {
    const t = PRESET_FLAGS.find(x => x.name === selectedFlag);
    return t ? cycleAssign(presetFor("flags", t, selectedFlag), `flags|${selectedFlag}`, customShadeMode) : null;
  }, [cycleAssign, selectedFlag, customShadeMode, presetExcluded]);

  // ─── White (color-temperature) compute variants ─────────────────────
  // Entries carry { r, g, b, kelvin } — r/g/b is the display approximation
  // (kelvinToRGB), kelvin drives the real CT command on Apply.
  const ctEntry = (k) => ({ ...kelvinToRGB(k), kelvin: k });

  // Assign a pool of CT entries across devices, tonal-style: most-constrained
  // first, preferring a ≥gap index distance from already-assigned neighbors.
  const assignCTPool = useCallback((entries) => {
    if (placedColorLights.length === 0 || entries.length === 0) return null;
    const rng = seededRng(`${roomName}|ct|${shuffleSeed}`);
    const n = entries.length;
    const adj = buildAdjacency(placedColorLights);
    const sorted = [...placedColorLights].sort((a, b) =>
      (adj[b.key]?.size || 0) - (adj[a.key]?.size || 0));
    const gap = n >= 4 ? 2 : 1;
    const assignment = {};
    sorted.forEach(device => {
      const neighborIdx = new Set();
      adj[device.key]?.forEach(nk => {
        if (assignment[nk] !== undefined) neighborIdx.add(assignment[nk]);
      });
      const indices = Array.from({ length: n }, (_, i) => i);
      for (let i = n - 1; i > 0; i--) {
        const j = Math.floor(rng() * (i + 1));
        [indices[i], indices[j]] = [indices[j], indices[i]];
      }
      let chosen = indices.find(idx => ![...neighborIdx].some(nn => Math.abs(idx - nn) < gap));
      if (chosen === undefined) chosen = furthestShade(indices, neighborIdx);  // see computeTonal
      assignment[device.key] = chosen;
    });
    const result = {};
    Object.entries(assignment).forEach(([key, idx]) => { result[key] = { ...entries[idx] }; });
    return result;
  }, [placedColorLights, buildAdjacency, roomName, shuffleSeed]);

  // ─── Color-temperature (White) compute ──────────────────────────────────────
  // "Your scientists were so preoccupied with whether or not they could, they
  //  didn't stop to think if they should." — Dr. Ian Malcolm, Jurassic Park.
  // After all the hue/palette/adjacency machinery, it turns out a lot of people
  // just want plain tunable white. These mirror the RGB compute fns above but
  // emit Kelvin entries (kelvinToRGB approximation for display, real CT on apply).
  const computePaletteCT = useCallback(() => {
    const p = CT_PALETTES[ctPreset] || CT_PALETTES[0];
    const poolSize = Math.max(2, Math.min(6, placedColorLights.length));
    return assignCTPool(spreadKelvin(p.min, p.max, poolSize).map(ctEntry));
  }, [ctPreset, placedColorLights, assignCTPool]);

  const computeTonalCT = useCallback(() => {
    return assignCTPool(spreadKelvin(CT_MIN_K, CT_MAX_K, 8).map(ctEntry));
  }, [placedColorLights, assignCTPool]);

  const computeCustomCT = useCallback(() => {
    const poolSize = Math.max(2, Math.min(8, placedColorLights.length));
    return assignCTPool(spreadKelvin(CT_MIN_K, maxKelvin, poolSize).map(ctEntry));
  }, [maxKelvin, placedColorLights, assignCTPool]);

  const computeGradientCT = useCallback(() => {
    if (placedColorLights.length === 0) return null;
    const dirVectors = {
      "left-right": { dx: 1, dy: 0 }, "right-left": { dx: -1, dy: 0 },
      "top-bottom": { dx: 0, dy: 1 }, "bottom-top": { dx: 0, dy: -1 },
      "center-out": null,
    };
    const count = placedColorLights.length;
    const temps = spreadKelvin(CT_MIN_K, maxKelvin, count); // warm → maxKelvin across span
    let sorted;
    if (direction === "center-out") {
      const cx = placedColorLights.reduce((s, d) => s + d.x, 0) / count;
      const cy = placedColorLights.reduce((s, d) => s + d.y, 0) / count;
      sorted = placedColorLights.map(d => ({ key: d.key, proj: Math.sqrt((d.x - cx) ** 2 + (d.y - cy) ** 2) }))
        .sort((a, b) => a.proj - b.proj);
    } else {
      const vec = dirVectors[direction] || dirVectors["left-right"];
      sorted = placedColorLights.map(d => ({ key: d.key, proj: d.x * vec.dx + d.y * vec.dy }))
        .sort((a, b) => a.proj - b.proj);
    }
    const result = {};
    sorted.forEach((item, i) => { result[item.key] = ctEntry(temps[i]); });
    return result;
  }, [placedColorLights, maxKelvin, direction]);

  const computeBeaconCT = useCallback(() => {
    if (placedColorLights.length === 0) return null;
    const source = placedColorLights.find(d => d.key === beaconSourceKey) || placedColorLights[0];
    const dists = placedColorLights.map(d => {
      if (isLinear) return Math.abs(d.x - source.x);
      return Math.sqrt((d.x - source.x) ** 2 + (d.y - source.y) ** 2);
    });
    const maxDist = Math.max(...dists, 0.0001);
    const result = {};
    placedColorLights.forEach((d, i) => {
      const t = dists[i] / maxDist;
      const bri = Math.max(5, Math.min(100, Math.round(brightness * (1 - t) + 5 * t)));
      result[d.key] = { ...ctEntry(maxKelvin), brightness: bri };
    });
    return result;
  }, [placedColorLights, beaconSourceKey, brightness, maxKelvin, isLinear]);

  const computeForModeCT = () => {
    if (mode === "gradient") return computeGradientCT();
    if (mode === "tonal") return computeTonalCT();
    if (mode === "beacon") return computeBeaconCT();
    if (mode === "custom") return computeCustomCT();
    return computePaletteCT();
  };

  // Auto-pick a beacon source when entering Beacon mode or when the layout changes
  // and the current source is no longer placed.
  useEffect(() => {
    if (mode !== "beacon") return;
    const hasCurrent = beaconSourceKey && placedColorLights.some(d => d.key === beaconSourceKey);
    if (!hasCurrent && placedColorLights.length > 0) {
      setBeaconSourceKey(placedColorLights[0].key);
    }
  // The filter also changes which lights are placed (v3.51.6): without it a
  // Hue-only switch could leave Beacon pointing at a Govee light it no longer shows.
  }, [mode, layout, fixtures, placedColorLights.map(d => d.key).join("|")]);

  // ─── Generate preview ───────────────────────────────────────────────
  const computeForMode = () => {
    // Preset modes are exact-color only — they ignore the Color/White space.
    if (mode === "teams") return computeTeams();
    if (mode === "ncaa") return computeNcaa();
    if (mode === "flags") return computeFlags();
    if (colorSpace === "white") return computeForModeCT();
    if (mode === "gradient") return computeGradient();
    if (mode === "tonal") return computeTonal();
    if (mode === "beacon") return computeBeacon();
    if (mode === "custom") return computeCustom();
    return computePalette();
  };
  const pipeline = (raw) => {
    // Order matters: clamp saturation first (so per-device overrides start from
    // clean colors), then apply per-device fill mode.
    //
    // The min-saturation floor only applies to the GENERATED-shade modes (tonal,
    // gradient): it exists to stop shades derived from one base color from
    // drifting near-white. It must NOT touch colors the user explicitly chose and
    // can see as swatches — palette, custom, beacon, and the preset team/flag
    // modes apply VERBATIM so "what you see is what gets set". (White entries are
    // intentionally low-saturation; applyMinSat already leaves those alone.)
    const generatedShades = mode === "tonal" || mode === "gradient";
    const sat = generatedShades ? applyMinSat(raw, minSatEnabled, minSatPct) : raw;
    return applySegmentFillModes(fillUnplaced(sat), segmentFillModes);
  };

  // Lights not on the room map get the look's colors too (v3.77.0), once the
  // placed lights are colored: each takes the color FEWEST lights have (ties by
  // the room's shuffle seed), so it adds to the room rather than repeating its
  // busiest color, and never a color a fixture mate already has if there's
  // another. A segmented light set to "segments" cycles those colors along its
  // segments. Position plays no part, which is what the panel's note says.
  const fillUnplaced = (pv) => {
    if (!pv || nothingPlaced || unplacedColorKeys.length === 0) return pv;
    const out = { ...pv };
    const sig = (c) => c.kelvin != null ? `k${c.kelvin}` : `${c.r},${c.g},${c.b}`;
    const pool = new Map();   // sig → { color, n }
    Object.values(out).forEach(c => {
      const s = sig(c);
      if (!pool.has(s)) pool.set(s, { color: c, n: 0 });
      pool.get(s).n++;
    });
    if (pool.size === 0) return pv;
    const rng = seededRng(`${roomName}|unplaced|${shuffleSeed}`);
    const tie = new Map([...pool.keys()].map(s => [s, rng()]));
    const mateColors = (key) => {
      const sigs = new Set();
      Object.values(fixtures || {}).forEach(fx => {
        const m = fx.members || [];
        if (!m.includes(key)) return;
        m.forEach(o => { if (o !== key && out[o]) sigs.add(sig(out[o])); });
      });
      return sigs;
    };
    const ranked = (avoid) => [...pool.entries()]
      .sort(([sa, a], [sb, b]) =>
        (avoid.has(sa) - avoid.has(sb)) || (a.n - b.n) || (tie.get(sa) - tie.get(sb)))
      .map(([s, v]) => [s, v]);
    unplacedColorKeys.forEach(key => {
      const light = lightMap[key];
      const n = segCountFor(light);
      if (addressModeFor(key) === "segments" && n > 1) {
        const order = ranked(new Set());
        for (let i = 0; i < n; i++) {
          const [s, v] = order[i % order.length];
          out[`${key}:seg${i}`] = { ...v.color };
          v.n++;
        }
      } else {
        const [s, v] = ranked(mateColors(key))[0];
        out[key] = { ...v.color };
        v.n++;
      }
    });
    return out;
  };
  const generatePreview = () => {
    setPreview(pipeline(computeForMode()));
  };

  // Auto-generate preview when inputs change
  useEffect(() => {
    if (!hasLayout) return;
    setPreview(pipeline(computeForMode()));
  }, [mode, colorSpace, ctPreset, maxKelvin, baseColor, direction, paletteColors, customColors, customShadeMode, hasLayout, layout, fixtures, beaconSourceKey, brightness, sceneAddress, minSatEnabled, minSatPct, segmentFillModes, shuffleSeed, targetVendor, selectedTeam, selectedNcaa, selectedFlag, presetExcluded, unplacedColorKeys.join("|")]);

  // Human-readable name for a preview key ("hue:5", "govee:ip", "govee:ip:seg3")
  // used in the live apply-progress label.
  const nameForKey = (key) => {
    const m = key.match(/^(.+):seg(\d+)$/);
    const parentKey = m ? m[1] : key;
    const light = lightMap[parentKey];
    const base = nicknames?.[parentKey] || light?.name
      || (light?.sku ? GOVEE_SKU_NAMES?.[light.sku] : null) || parentKey;
    if (!m) return base;
    // Hexa panels say "panel"; everything else (globe/string, outdoor spots,
    // rope) is a strip of "segments".
    const unit = light?.sku === "H6061" ? "panel" : "segment";
    return `${base} · ${unit} ${parseInt(m[2]) + 1}`;
  };

  // Hexa panels say "panel"; everything else is a strip of "segments" — the
  // same distinction nameForKey draws for the apply-progress label.
  const unitFor = (light) => (light?.sku === "H6061" ? "panel" : "segment");

  // Which devices is THIS preview painting segment-by-segment, and how is each
  // one's Scene fill set? Derived from the preview's OWN keys rather than from
  // config, so it already respects per-device scene addressing — a device set to
  // "Whole light" has no :segN keys and correctly doesn't show up here.
  const sceneFillRows = (() => {
    const counts = {};
    Object.keys(preview || {}).forEach(k => {
      const m = k.match(/^(.+):seg\d+$/);
      if (m) counts[m[1]] = (counts[m[1]] || 0) + 1;
    });
    return Object.entries(counts).map(([key, count]) => ({
      key, count,
      unit: unitFor(lightMap[key]),
      name: getDeviceLabel(lightMap[key], nicknames),
      mode: segmentFillModes?.[key] || "follow",
    })).sort((a, b) => a.name.localeCompare(b.name));
  })();
  const fillModeFor = (k) => SCENE_FILL_MODES.find(o => o.key === k) || SCENE_FILL_MODES[0];

  // Cancel a running server-side apply for this room.
  const cancelApply = () => {
    api("/scenes/room-apply/cancel", {
      method: "POST",
      body: JSON.stringify({ room: roomName }),
      headers: { "Content-Type": "application/json" },
    }).catch(e => console.warn("[ColorMode] cancel failed:", e));
    setApplying(false);
    setApplyPhase(null);
    setApplyLabel("");
  };

  // ─── Apply colors to lights ─────────────────────────────────────────
  // The frontend resolves the preview into a plan and POSTs it once; the
  // BACKEND owns all the timing (base color → hold → staggered Govee whole-
  // device and cloud_v2 segment batches) in a background task. So you can close
  // the browser right after pressing Apply and the lights still fill in. Live
  // progress arrives back over SSE (see the scene_apply effect above).
  //
  // buildScenePlan() resolves the current preview into that plan and is the
  // SINGLE source of it: Apply POSTs it, and "Schedule this look" snapshots it.
  // Returns null when there's nothing to apply.
  //
  // Every Govee entry carries its `mac` alongside the live `ip`. A snapshot
  // stored in a schedule can sit for weeks, and Govee IPs are DHCP — so the
  // scheduler re-resolves ip from mac at fire time (backend
  // `_freshen_scene_payload`). Without the mac a router reboot silently breaks
  // saved scenes, exactly the failure MAC-keying fixed in v3.0.0. Hue entries
  // key by the stable `light_id` and need nothing extra.
  const buildScenePlan = () => {
    if (!preview) return null;
    const entries = Object.entries(preview);

    // Group preview entries by destination so the backend can schedule each:
    //   Hue (REST, fast), Govee whole-device (LAN), Govee segments split by
    //   protocol — razer (one bulk LAN packet) vs cloud_v2 (rate-limited V2 API).
    const segmentEntries = entries.filter(([key]) => /^govee:.+:seg\d+$/.test(key));
    const hueEntries = entries.filter(([key]) => key.startsWith("hue:"));
    const goveeEntries = entries.filter(([key]) => /^govee:[^:]+$/.test(key));
    const aidotEntries = entries.filter(([key]) => key.startsWith("aidot:"));

    const segGroups = {};
    segmentEntries.forEach(([key, color]) => {
      const m = key.match(/^(govee:[^:]+):seg(\d+)$/);
      if (!m) return;
      (segGroups[m[1]] ||= []).push({ idx: parseInt(m[2]), color });
    });
    const razerGroups = [], cloudGroups = [];
    Object.entries(segGroups).forEach(([parent, segs]) => {
      const light = lightMap[parent];
      const proto = light?.sku && segmentInfo?.sku_table?.[light.sku]?.protocol;
      if (proto === "razer") razerGroups.push({ parent, light, segs });
      else cloudGroups.push({ parent, light, segs });
    });

    if (hueEntries.length + goveeEntries.length + segmentEntries.length + aidotEntries.length === 0) return null;

    // ─── Build the plan (the backend owns all timing) ───────────────────
    // Phase-1 base color: seed each cloud device with one of ITS OWN scene
    // colors (the middle segment), sent fast whole-device, so the strip looks
    // like the scene immediately while segments fill in (no blue-white flash).
    const base_seeds = [];
    cloudGroups.forEach(({ light, segs }) => {
      if (!light) return;
      const seed = (segs[Math.floor(segs.length / 2)] || segs[0])?.color;
      if (!seed) { base_seeds.push({ ip: light.ip, mac: light.mac, r: 255, g: 255, b: 255 }); return; }
      base_seeds.push(seed.kelvin != null
        ? { ip: light.ip, mac: light.mac, color_temp_kelvin: seed.kelvin, brightness: seed.brightness ?? brightness }
        : { ip: light.ip, mac: light.mac, r: seed.r, g: seed.g, b: seed.b, brightness: seed.brightness ?? brightness });
    });

    // Hue: RGB, or true CT (mireds) for tunable-white lights in white mode.
    const hue = [];
    hueEntries.forEach(([key, color]) => {
      const light = lightMap[key];
      if (!light) return;
      const bri = Math.round((color.brightness ?? brightness) * 254 / 100);
      hue.push(color.kelvin != null && light.capabilities?.has_color_temp
        ? { light_id: key.slice(4), on: true, color_temp: kelvinToMired(color.kelvin), brightness: bri, label: nameForKey(key) }
        : { light_id: key.slice(4), on: true, r: color.r, g: color.g, b: color.b, brightness: bri, label: nameForKey(key) });
    });

    // Govee whole-device: RGB or color_temp_kelvin (server resolves ct_rgb).
    const govee_whole = [];
    goveeEntries.forEach(([key, color]) => {
      const light = lightMap[key];
      if (!light) return;
      govee_whole.push(color.kelvin != null
        ? { ip: light.ip, mac: light.mac, on: true, color_temp_kelvin: color.kelvin, brightness: color.brightness ?? brightness, label: nameForKey(key) }
        : { ip: light.ip, mac: light.mac, on: true, r: color.r, g: color.g, b: color.b, brightness: color.brightness ?? brightness, label: nameForKey(key) });
    });

    // Razer: one bulk packet per device, full N segments (missing → black).
    // Per-entry (beacon) dimming folded into RGB; device brightness sent apart.
    const razer = [];
    razerGroups.forEach(({ parent, light, segs }) => {
      if (!light) return;
      const segCountFromInfo = segmentInfo?.sku_table?.[light.sku]?.count || segs.length;
      const colors = Array.from({ length: segCountFromInfo }, () => [0, 0, 0]);
      segs.forEach(({ idx, color }) => {
        const f = color.brightness !== undefined ? color.brightness / 100 : 1;
        colors[idx] = [Math.round(color.r * f), Math.round(color.g * f), Math.round(color.b * f)];
      });
      razer.push({ ip: light.ip, mac: light.mac, sku: light.sku, colors, brightness, label: nameForKey(parent) });
    });

    // Cloud_v2: batch segments by color so each distinct color is ONE V2 call.
    const cloud = [];
    cloudGroups.forEach(({ parent, light, segs }) => {
      if (!light) return;
      const byColor = new Map();
      segs.forEach(({ idx, color }) => {
        const f = color.brightness !== undefined ? color.brightness / 100 : 1;
        const rr = Math.round(color.r * f), gg = Math.round(color.g * f), bb = Math.round(color.b * f);
        // Calibrated CT only when the segment isn't dimmed (f === 1); a dimmed
        // beacon segment must send the pre-scaled RGB.
        const useKelvin = color.kelvin != null && f === 1;
        const ckey = useKelvin ? `k${color.kelvin}` : `${rr},${gg},${bb}`;
        if (!byColor.has(ckey)) byColor.set(ckey, { segments: [], r: rr, g: gg, b: bb, color_temp_kelvin: useKelvin ? color.kelvin : undefined });
        byColor.get(ckey).segments.push(idx);
      });
      cloud.push({
        ip: light.ip, sku: light.sku, device_mac: light.mac,
        unit: light.sku === "H6061" ? "panel" : "segment",
        label: nameForKey(parent),
        groups: [...byColor.values()],
      });
    });

    // AiDot (v3.77.0): one color or white each, over its local connection. The
    // Pi scales the level by the light's calibrated brightness.
    const aidot = [];
    aidotEntries.forEach(([key, color]) => {
      const light = lightMap[key];
      if (!light) return;
      aidot.push(color.kelvin != null
        ? { slug: key.slice(6), on: true, color_temp_kelvin: color.kelvin, brightness: color.brightness ?? brightness, label: nameForKey(key) }
        : { slug: key.slice(6), on: true, r: color.r, g: color.g, b: color.b, brightness: color.brightness ?? brightness, label: nameForKey(key) });
    });

    return { room: roomName, brightness, base_seeds, hue, govee_whole, razer, cloud, aidot,
             label: describeLook() };
  };

  // Human name for the look being applied, stored by the backend and shown in the
  // room header's "Now showing" strip. Only the browser knows what mode produced
  // these colors — the backend just receives resolved RGB — so the name has to
  // ride along with the plan. Lives inside buildScenePlan's scope so Apply and
  // "Schedule this look" always agree on the name.
  function describeLook() {
    if (mode === "teams") return selectedTeam || "Team colors";
    if (mode === "ncaa") return selectedNcaa || "College colors";
    if (mode === "flags") return selectedFlag || "Flag colors";
    if (colorSpace === "white") {
      // Palette-in-white uses a named CT range; the other modes sweep up to maxKelvin.
      if (mode === "palette") {
        const p = CT_PALETTES[ctPreset] || CT_PALETTES[0];
        return p ? `White · ${p.name}` : "White";
      }
      return `White · ${MODE_LOOK_NAMES[mode] || mode}`;
    }
    const base = MODE_LOOK_NAMES[mode] || mode;
    if (mode === "palette") return `${base} · ${paletteColors.length} colors`;
    // No color count for this mode: the strip renders every swatch beside the
    // label anyway (there are at most 4 seeds), and in "Create shades" the seed
    // count would actively mislead — 2 seeds can apply as 8 tonal variants.
    if (mode === "custom") return base;
    return base;
  }

  // `animate` starts a lightshow on this look once the apply lands (v3.52.0) —
  // "auto" lets the backend keep the room's existing pattern, or fall back to the
  // one its layout suits. The show reads the colors back off the room record, so
  // the animation is of THIS scene rather than a second palette chosen elsewhere.
  // Distinct colors in the resolved preview — what the show will have to work
  // with. A roles pattern (Accent / Comet / Sweep) spends one of them on the
  // background, so with two colors the room is nearly all one color.
  const previewColorCount = (() => {
    const seen = new Set();
    Object.values(preview || {}).forEach(c => {
      if (!c) return;
      const r = Array.isArray(c) ? c[0] : c.r;
      const g = Array.isArray(c) ? c[1] : c.g;
      const b = Array.isArray(c) ? c[2] : c.b;
      if ([r, g, b].every(v => typeof v === "number")) seen.add(`${r},${g},${b}`);
    });
    return seen.size;
  })();
  // The same distinct colors as a list, for the pattern preview to draw in.
  const previewPalette = (() => {
    const seen = new Map();
    Object.values(preview || {}).forEach(c => {
      if (!c || c.kelvin != null) return;
      const rgb = Array.isArray(c) ? c.slice(0, 3) : [c.r, c.g, c.b];
      if (rgb.every(v => typeof v === "number")) seen.set(rgb.join(","), rgb);
    });
    return [...seen.values()];
  })();

  // ─── Is the room ALREADY showing this look? (v3.56.0) ─────────────────
  // That decides what the animation button does. Showing it ⇒ "Start
  // animation": nothing is re-applied, the show just starts on what's on. Not
  // showing it ⇒ "Apply & animate". Re-applying a look the room already has is
  // a 30-second, visibly rate-limited repaint of every segmented light — the
  // thing nobody wants to sit through just to make a look move.
  // The BACKEND answers (POST /scenes/room-apply/check): it holds the record of
  // what was applied, compares this exact plan against it, and knows whether
  // anything has changed the room since. Asked again whenever the preview, the
  // room's record or the show's state changes.
  const planKey = preview ? JSON.stringify(buildScenePlan()) : null;
  const showRunning = !!lightshow?.running;
  const [lookState, setLookState] = useState(null);
  const [lookRecheck, setLookRecheck] = useState(0);
  const [animBusy, setAnimBusy] = useState(false);
  useEffect(() => {
    if (!planKey || applying) { setLookState(null); return; }
    let live = true;
    const t = setTimeout(() => {
      api("/scenes/room-apply/check", {
        method: "POST", body: planKey, headers: { "Content-Type": "application/json" },
      }).then(r => { if (live) setLookState(r); })
        .catch(() => { if (live) setLookState(null); });
    }, 400);
    return () => { live = false; clearTimeout(t); };
  }, [planKey, applying, showRunning, lastApplied?.at, lastApplied?.kind, lookRecheck]);

  // Animation ONLY. The backend checks again rather than trusting this button,
  // and refuses (409) if the room changed in the meantime — then we re-ask, and
  // the button becomes "Apply & animate".
  const startAnimationOnly = () => {
    const plan = buildScenePlan();
    if (!plan || !animKey || animBusy) return;
    trackUse("act", { s: "scenes", room: roomName, a: "animate-only",
                      detail: { mode, pattern: animKey } });
    setAnimBusy(true);
    api("/scenes/room-apply", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...plan, animate: animKey, animate_only: true }),
    }).catch(e => {
      console.warn("[ColorMode] animate-only refused:", e);
      setLookRecheck(n => n + 1);
    }).finally(() => setAnimBusy(false));
  };
  const stopAnimation = () => {
    if (!onLightshowSave) return;
    trackUse("act", { s: "scenes", room: roomName, a: "stop-animation" });
    onLightshowSave({ enabled: false });
  };
  // While a show runs, the pattern picker changes the RUNNING show.
  const pickPattern = (key) => {
    setAnimatePattern(key);
    if (showRunning && onLightshowSave) onLightshowSave({ pattern: key });
  };

  const applyColors = (animate = null) => {
    if (!preview || applying) return;
    const plan = buildScenePlan();
    if (!plan) return;
    trackUse("act", { s: "scenes", room: roomName, a: animate ? "apply-animate" : "apply",
                      detail: animate ? { mode, pattern: animate } : { mode } });
    const { base_seeds, hue, govee_whole, cloud } = plan;
    const applyCount = Object.keys(preview).length;

    // Optimistic local progress + rough ETA until the first SSE event lands
    // (matches the backend's estimate so the countdown doesn't jump).
    const cloudGroupCount = cloud.reduce((s, d) => s + d.groups.length, 0);
    const roughMs = (base_seeds.length ? 600 : 0) + (cloudGroupCount ? 2000 : 0)
      + Math.max(cloudGroupCount ? (cloudGroupCount - 1) * 1800 + 100 : 0,
                 govee_whole.length ? (govee_whole.length - 1) * 150 + 200 : 0,
                 hue.length ? 50 : 0);
    setApplying(true);
    setApplyPhase(base_seeds.length ? "resetting" : "applying");
    setApplyTotal(applyCount);
    setApplyDone(0);
    setApplyLabel("Starting…");
    setApplyEndAt(Date.now() + Math.max(roughMs, 300));
    setTickNow(Date.now());

    // One POST. The backend runs the staggered apply in a background task and
    // streams progress back over SSE — so the browser can be closed now.
    api("/scenes/room-apply", {
      method: "POST",
      body: JSON.stringify(animate ? { ...plan, animate } : plan),
      headers: { "Content-Type": "application/json" },
    }).catch(e => {
      console.warn("[ColorMode] room-apply failed:", e);
      setApplying(false); setApplyPhase(null); setApplyLabel("");
    });

    // Notify map so it updates dot colors and clears Identify active state.
    // The third arg is a display-only snapshot of the current selection so the
    // backend can pre-select the same palette/mode on another device.
    const colorStateSnapshot = {
      mode,
      color_space: colorSpace,
      palette_colors: paletteColors,
      palette_source: paletteSource,
      base_color: baseColor,
      brightness,
      direction,
      // address_segments is gone (v3.18.0) — scene addressing is per device in
      // govee_scene_address, not per room. The field stays in the backend model
      // so an older client's POST is still accepted, but nothing writes it now.
      shuffle_seed: shuffleSeed,
      target_vendor: targetVendor,
      selected_team: selectedTeam,
      selected_ncaa: selectedNcaa,
      selected_flag: selectedFlag,
      preset_excluded: presetExcluded,
      // Per-mode settings so custom/beacon/white/shade toggle rehydrate too.
      custom_colors: customColors,
      custom_shade_mode: customShadeMode,
      beacon_source_key: beaconSourceKey,
      max_kelvin: maxKelvin,
      ct_preset: ctPreset,
    };
    if (onApply) onApply(preview, colorStateSnapshot);
  };

  // ─── Palette color management ───────────────────────────────────────
  // Adding a color pulls from paletteSource first (restoring a previously
  // trimmed color). Only if source is exhausted do we generate a new one.
  const addPaletteColor = () => {
    if (paletteColors.length >= 24) return;
    const newCount = paletteColors.length + 1;
    if (paletteSource.length >= newCount) {
      setPaletteColors(paletteSource.slice(0, newCount));
    } else {
      const newSource = extendPalette(paletteSource, newCount);
      setPaletteSource(newSource);
      setPaletteColors(newSource.slice(0, newCount));
    }
  };

  // Explicit × removal on a swatch: drop from both visible and source
  // (user is explicitly discarding this color from memory).
  const removePaletteColor = (idx) => {
    if (paletteColors.length <= 2) return;
    setPaletteColors(prev => prev.filter((_, i) => i !== idx));
    setPaletteSource(prev => prev.filter((_, i) => i !== idx));
    if (editingPaletteIdx === idx) setEditingPaletteIdx(null);
    else if (editingPaletteIdx !== null && editingPaletteIdx > idx) setEditingPaletteIdx(editingPaletteIdx - 1);
  };

  // Stepper − removes only from the visible set, preserving source memory
  // so the user can grow back to the original palette.
  const removeLastPaletteColor = () => {
    if (paletteColors.length <= 2) return;
    const lastIdx = paletteColors.length - 1;
    setPaletteColors(prev => prev.slice(0, -1));
    if (editingPaletteIdx === lastIdx) setEditingPaletteIdx(null);
  };

  const updatePaletteColor = (idx, r, g, b) => {
    setPaletteColors(prev => prev.map((c, i) => i === idx ? { r, g, b } : c));
    setPaletteSource(prev => prev.map((c, i) => i === idx ? { r, g, b } : c));
  };

  // ─── Preset color exclusion (Teams / NCAA / Flags, v3.48.0) ─────────
  // Keyed by the name it was made against — see presetExclusion.
  const presetSelected = { teams: selectedTeam, ncaa: selectedNcaa, flags: selectedFlag };
  const togglePresetColor = (kind, i) => {
    const name = presetSelected[kind];
    setPresetExcluded(prev => {
      const cur = presetExclusion(prev, kind, name);
      const idx = cur.includes(i) ? cur.filter(x => x !== i) : [...cur, i];
      return { ...prev, [kind]: { name, idx } };
    });
  };
  const resetPresetColors = (kind) =>
    setPresetExcluded(prev => { const next = { ...prev }; delete next[kind]; return next; });
  const presetEditProps = (kind) => ({
    excluded: presetExclusion(presetExcluded, kind, presetSelected[kind]),
    onToggleColor: (i) => togglePresetColor(kind, i),
    onResetColors: () => resetPresetColors(kind),
  });

  // ─── Curated palette library ────────────────────────────────────────────────
  // The curated palettes live in backend/palette_library.json and reach the browser
  // via the GENERATED backend/static/js/palette-library.js. They moved out of
  // this file in v3.17.0 because the SCHEDULER needs them too ("at sunset, pick
  // a random Summer palette") and it fires on the Pi with no browser attached —
  // two copies of 808 colors would drift the first time someone added one.
  // To add a palette: edit the JSON, run `python tools/build-palette-library.py`,
  // and commit both files. Set `featured: true` to surface it in the default view.
  //
  // **List only genuinely distinct colors — never pad to a fixed count (v3.13.0).**
  // Every palette used to be exactly 8, so any theme with fewer real ideas was
  // filled out with tints of colors already present: "Watermelon" was 2 hues in
  // 8 slots (four reds, four greens), and an audit found near-duplicates in 152
  // of 160 palettes — "Fourth of July" even listed #f0f0f0 twice. Because the
  // palette is a POOL that the room draws from, those tints then showed up as
  // "one light is just a paler version of that other one".
  // A palette that is monochromatic BY DESIGN (Cranberry, Noir, Snowfall) is
  // fine — it's simply shorter now. Two colors of the same hue (within ~15°)
  // earn separate slots only with a real tonal gap (~0.15 lightness).
  const paletteLibrary = PALETTE_LIBRARY;

  // Build category list, with "Featured" and "All" pinned at the front.
  const paletteCategoryList = (() => {
    const seen = new Set();
    const ordered = [];
    paletteLibrary.forEach(p => {
      if (!seen.has(p.category)) {
        seen.add(p.category);
        ordered.push(p.category);
      }
    });
    return ["Featured", "All", ...ordered];
  })();

  // Preset modes (Teams/NCAA/Flags) are exact-color only — no Color/White space.
  const isPresetMode = mode === "teams" || mode === "ncaa" || mode === "flags";
  const availableDirections = isLinear
    ? ["left-right", "right-left", "center-out"]
    : ["left-right", "right-left", "top-bottom", "bottom-top", "center-out"];

  // Reset direction if current one isn't available for this layout mode
  useEffect(() => {
    if (!availableDirections.includes(direction)) {
      setDirection("left-right");
    }
  }, [isLinear]);

  const btnStyle = (active) => ({
    padding: "4px 12px", borderRadius: 6, border: "1px solid #334155",
    background: active ? "rgba(52,211,153,0.15)" : "transparent",
    color: active ? "#34d399" : "#64748b", fontSize: 11, fontWeight: 600, cursor: "pointer",
  });

  return (
    <div style={{
      background: "linear-gradient(135deg, #1e293b 0%, #172033 100%)",
      borderRadius: 16, padding: isMobile ? 14 : 20, marginBottom: 16,
      border: "1px solid #334155",
    }}>
      {/* Header with mode tabs */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
        <div style={{
          fontSize: 12, fontWeight: 600, color: "#34d399",
          textTransform: "uppercase", letterSpacing: 0.8,
        }}>
          Color Mode
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <button onClick={() => setMode("palette")} style={btnStyle(mode === "palette")}>
            Palette
          </button>
          <button onClick={() => setMode("gradient")} style={btnStyle(mode === "gradient")}>
            Gradient
          </button>
          <button onClick={() => setMode("tonal")} style={btnStyle(mode === "tonal")}>
            Tonal
          </button>
          <button onClick={() => setMode("custom")} style={btnStyle(mode === "custom")}
            title="Pick your own 1–4 colors, instead of choosing from the palette library">
            My Colors
          </button>
          <button onClick={() => setMode("beacon")} style={btnStyle(mode === "beacon")}>
            Beacon
          </button>
          <button onClick={() => setMode("teams")} style={btnStyle(mode === "teams")}>
            Teams
          </button>
          <button onClick={() => setMode("ncaa")} style={btnStyle(mode === "ncaa")}>
            NCAA
          </button>
          <button onClick={() => setMode("flags")} style={btnStyle(mode === "flags")}>
            Flags
          </button>
        </div>
      </div>

      {/* Color vs White (color temperature) toggle — hidden for preset modes,
          which are exact-color only. */}
      {!isPresetMode && (
      <div style={{
        display: "flex", gap: 4, marginBottom: 14,
        background: "#0f172a", borderRadius: 8, padding: 3,
        border: "1px solid #1e293b", maxWidth: 260,
      }}>
        {[
          { key: "color", label: "Color" },
          { key: "white", label: "White" },
        ].map(opt => (
          <button key={opt.key}
            onClick={() => setColorSpace(opt.key)}
            style={{
              flex: 1, padding: "6px 10px", borderRadius: 6, border: "none",
              background: colorSpace === opt.key ? "#6366f1" : "transparent",
              color: colorSpace === opt.key ? "#fff" : "#94a3b8",
              fontSize: 12, fontWeight: 600, cursor: "pointer",
            }}
          >{opt.label}</button>
        ))}
      </div>
      )}

      {/* Target vendor filter — only when the room has both Hue and Govee
          color devices, otherwise the choice is meaningless. Lets a scene
          apply to all devices, Hue only, or Govee only. */}
      {placedVendors.hue && placedVendors.govee && (
        <div style={{
          display: "flex", alignItems: "center", gap: 8, marginBottom: 14, flexWrap: "wrap",
        }}>
          <span style={{ fontSize: 11, color: "#94a3b8", fontWeight: 600 }}>Apply to:</span>
          <div style={{
            display: "flex", gap: 4, background: "#0f172a", borderRadius: 8,
            padding: 3, border: "1px solid #1e293b",
          }}>
            {[
              { key: "all", label: "All" },
              { key: "hue", label: "Hue only" },
              { key: "govee", label: "Govee only" },
            ].map(opt => (
              <button key={opt.key}
                onClick={() => {
                  trackUse("act", { s: "scenes", a: "vendor", room: roomName, detail: { vendor: opt.key } });
                  setTargetVendor(opt.key);
                }}
                style={{
                  padding: "6px 12px", borderRadius: 6, border: "none",
                  background: targetVendor === opt.key ? "#6366f1" : "transparent",
                  color: targetVendor === opt.key ? "#fff" : "#94a3b8",
                  fontSize: 12, fontWeight: 600, cursor: "pointer",
                }}
              >{opt.label}</button>
            ))}
          </div>
        </div>
      )}

      {/* Per-device scene addressing (v3.18.0). One row per segmented device in
          this room, because the right answer genuinely differs per device: hexa
          panels look good multicolored, while a rope light whose physical run
          isn't drawn on the map often looks better as one color. Shown only when
          the room HAS a segmented device — otherwise it's noise. */}
      {segmentedDevicesInRoom.length > 0 && (
        <div style={{
          marginBottom: 14, padding: "8px 10px", background: "rgba(15,23,42,0.5)",
          borderRadius: 8, border: "1px solid #1e293b",
        }}>
          <div style={{
            display: "flex", alignItems: "center", justifyContent: "space-between",
            gap: 8, flexWrap: "wrap", marginBottom: 8,
          }}>
            <span style={{ fontSize: 11, color: "#94a3b8", fontWeight: 600 }}>
              Scenes paint these
            </span>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <span style={{ fontSize: 10, color: "#64748b" }}>set all</span>
              {["segments", "whole"].map(m => (
                <button key={m}
                  onClick={() => onSceneAddressChange && onSceneAddressChange(
                    Object.fromEntries(segmentedDevicesInRoom.map(d => [d.slug, m])))}
                  style={{
                    padding: "3px 8px", borderRadius: 5, border: "1px solid #334155",
                    background: "transparent", color: "#94a3b8",
                    fontSize: 10, fontWeight: 600, cursor: "pointer",
                  }}>{m === "segments" ? "Segments" : "Whole"}</button>
              ))}
            </div>
          </div>
          {segmentedDevicesInRoom.map(d => (
            <div key={d.key} style={{
              display: "flex", alignItems: "center", justifyContent: "space-between",
              gap: 8, padding: "4px 0", flexWrap: "wrap",
            }}>
              <span style={{
                fontSize: 12, color: "#cbd5e1", flex: "1 1 120px", minWidth: 0,
                overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
              }}>
                {d.name}
                <span style={{ color: "#64748b", fontSize: 10 }}> · {d.count} segments</span>
              </span>
              <SceneAddressToggle
                value={addressModeFor(d.key)} count={d.count} isMobile={isMobile}
                onChange={(mode) => onSceneAddressChange && onSceneAddressChange({ [d.slug]: mode })} />

              {/* Scene fill, mirrored from the light's own card (v3.36.0). It
                  belongs on this row because it's the second half of the same
                  question — "Segments" decides whether the scene addresses the
                  device per segment, this decides what it paints there — and
                  because its EFFECT is only ever visible on this screen. A
                  device left on Solid renders as a run of identical preview
                  swatches, which read as the palette being broken rather than
                  as a setting doing its job. Only meaningful under Segments. */}
              {addressModeFor(d.key) === "segments" && (
                <div style={{
                  flex: "1 1 100%", display: "flex", flexWrap: "wrap",
                  alignItems: "center", gap: 6, marginTop: 2,
                }}>
                  <span style={{ fontSize: 10, color: "#64748b" }}>Fill</span>
                  <div style={{
                    display: "flex", gap: 3, background: "#0f172a", borderRadius: 6,
                    padding: 2, border: "1px solid #1e293b",
                  }}>
                    {SCENE_FILL_MODES.map(opt => {
                      const active = (segmentFillModes?.[d.key] || "follow") === opt.key;
                      return (
                        <button key={opt.key}
                          onClick={() => onSegmentFillModeChange && onSegmentFillModeChange(d.key, opt.key)}
                          disabled={!onSegmentFillModeChange}
                          title={opt.title}
                          style={{
                            padding: "3px 9px", borderRadius: 4, border: "none",
                            background: active ? "#6366f1" : "transparent",
                            color: active ? "#fff" : "#94a3b8",
                            fontSize: 10, fontWeight: 600,
                            cursor: onSegmentFillModeChange ? "pointer" : "default",
                          }}
                        >{opt.label}</button>
                      );
                    })}
                  </div>
                  <span style={{
                    fontSize: 10, flex: "1 1 150px", minWidth: 0, lineHeight: 1.35,
                    color: (segmentFillModes?.[d.key] || "follow") === "follow" ? "#64748b" : "#fbbf24",
                  }}>
                    {fillModeFor(segmentFillModes?.[d.key]).effect(d.count, unitFor(d.light))}
                  </span>
                </div>
              )}
            </div>
          ))}
          <div style={{ fontSize: 10, color: "#64748b", marginTop: 6 }}>
            One setting per light — also editable in <strong>Settings → Govee Devices</strong>,
            and used by scheduled palettes so a schedule paints the room the same way Apply does.
          </div>
        </div>
      )}

      {!hasColorLights && (
        <div style={{ fontSize: 12, color: "#64748b", padding: "12px 0" }}>
          This room has no color lights.
        </div>
      )}

      {/* Layout not finished: still let the user pick a palette/scene (it's
          saved), but warn that color separation needs the room laid out. */}
      {/* Lights not on the room map still get colors (v3.77.0); say which,
          and that their position plays no part, with a way to the map. */}
      {hasColorLights && unplacedColorKeys.length > 0 && (
        <div style={{
          fontSize: 12, color: "#fbbf24", marginBottom: 12, padding: "8px 12px",
          background: "rgba(251,191,36,0.1)", border: "1px solid rgba(251,191,36,0.3)",
          borderRadius: 8, lineHeight: 1.4,
        }}>
          {nothingPlaced
            ? <>None of this room's lights are on the room map, so colors go to them in no particular order. </>
            : <>Not on the room map: <strong>{unplacedNames.join(", ")}</strong>. {unplacedNames.length === 1 ? "It gets" : "They get"} one of the look's colors, but not by where {unplacedNames.length === 1 ? "it is" : "they are"}. </>}
          {onNavigateMap
            ? <button onClick={onNavigateMap} style={{
                background: "none", border: "none", padding: 0, cursor: "pointer",
                color: "#a5b4fc", textDecoration: "underline", fontSize: 12, fontWeight: 600,
              }}>Place {unplacedNames.length === 1 && !nothingPlaced ? "it" : "them"} in Room Map</button>
            : <>Place {unplacedNames.length === 1 && !nothingPlaced ? "it" : "them"} in Room Map to keep neighbors apart.</>}
        </div>
      )}

      {hasColorLights && (
        <>
          {/* ─── Gradient mode ───────────────────────────────────── */}
          {mode === "gradient" && (
            <div>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 8 }}>
                Shades of one color, distributed along a direction across your room layout.
              </div>

              {/* Direction picker with mini map */}
              <GradientDirectionPicker
                direction={direction}
                onDirectionChange={setDirection}
                availableDirections={availableDirections}
                placedLights={placedColorLights}
                layout={layout}
                preview={preview}
                lightMap={lightMap}
                nicknames={nicknames}
                isLinear={isLinear}
              />

              {/* Base color (Color mode) / max temperature (White mode) */}
              {colorSpace === "color" ? (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 11, color: "#64748b", marginBottom: 4 }}>Base color:</div>
                  <ColorPicker
                    size={120}
                    currentColor={baseColor}
                    onColorSelect={(r, g, b) => setBaseColor({ r, g, b })}
                    favorites={favorites}
                    onFavoritesChange={onFavoritesChange}
                    compact={true}
                  />
                </div>
              ) : (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>
                    Coolest temperature — the gradient runs from {CT_MIN_K}K up to this across the layout.
                  </div>
                  <ColorTempSlider kelvin={maxKelvin} onChange={setMaxKelvin} />
                </div>
              )}
            </div>
          )}

          {/* ─── Tonal mode ──────────────────────────────────────── */}
          {mode === "tonal" && (
            <div>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 10 }}>
                {colorSpace === "color"
                  ? "8 shades of one color, randomly assigned so no adjacent lights share a similar tone."
                  : `8 white temperatures across the full ${CT_MIN_K}K–${CT_MAX_K}K range, randomly assigned so no adjacent lights share a similar tone.`}
              </div>

              {/* Live swatch row showing the 8 generated shades */}
              <div style={{ marginBottom: 12 }}>
                <div style={{ fontSize: 11, color: "#64748b", marginBottom: 4 }}>Generated shades:</div>
                <div style={{ display: "flex", gap: 4 }}>
                  {(colorSpace === "color"
                    ? generateTonalShades(baseColor.r, baseColor.g, baseColor.b, 8)
                    : spreadKelvin(CT_MIN_K, CT_MAX_K, 8).map(kelvinToRGB)
                  ).map((c, i) => (
                    <div key={i} style={{
                      width: 24, height: 24, borderRadius: 5,
                      background: `rgb(${c.r},${c.g},${c.b})`,
                      border: "1px solid rgba(255,255,255,0.12)",
                    }} />
                  ))}
                </div>
              </div>

              {/* Base color picker (Color mode only — White uses the full range) */}
              {colorSpace === "color" && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 11, color: "#64748b", marginBottom: 4 }}>Base color:</div>
                  <ColorPicker
                    size={120}
                    currentColor={baseColor}
                    onColorSelect={(r, g, b) => setBaseColor({ r, g, b })}
                    favorites={favorites}
                    onFavoritesChange={onFavoritesChange}
                    compact={true}
                  />
                </div>
              )}
            </div>
          )}

          {/* ─── Palette mode ────────────────────────────────────── */}
          {mode === "palette" && (
            <div>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 8 }}>
                {colorSpace === "color"
                  ? "Distinct colors assigned to devices. Adjacent lights on the map won't share a color."
                  : "A band of white temperatures assigned across devices. Adjacent lights won't share a temperature."}
              </div>

              {/* White-mode: temperature-band presets, in CT_PALETTE_ORDER (the
                  saved value is the index into CT_PALETTES, not the position). */}
              {colorSpace === "white" && (
                <div style={{
                  display: "grid",
                  gridTemplateColumns: isMobile ? "repeat(2, 1fr)" : "repeat(auto-fill, minmax(96px, 1fr))",
                  gap: 6, marginBottom: 12,
                }}>
                  {CT_PALETTE_ORDER.map((i, pos) => {
                    const p = CT_PALETTES[i];
                    const active = ctPreset === i;
                    const lo = kelvinToRGB(p.min), hi = kelvinToRGB(p.max);
                    // Two to a row on a phone: an odd one out spans the row.
                    const spanRow = isMobile && pos === CT_PALETTE_ORDER.length - 1
                      && CT_PALETTE_ORDER.length % 2 === 1;
                    return (
                      <button key={p.name}
                        onClick={() => setCtPreset(i)}
                        style={{
                          gridColumn: spanRow ? "1 / -1" : undefined,
                          padding: "8px 8px", borderRadius: 8,
                          border: `1px solid ${active ? "#34d399" : "#334155"}`,
                          background: active ? "rgba(52,211,153,0.12)" : "rgba(15,23,42,0.4)",
                          cursor: "pointer", display: "flex", flexDirection: "column", gap: 6,
                        }}
                      >
                        <span style={{
                          height: 14, borderRadius: 3,
                          background: `linear-gradient(90deg, rgb(${lo.r},${lo.g},${lo.b}), rgb(${hi.r},${hi.g},${hi.b}))`,
                        }} />
                        <span style={{
                          fontSize: 10, fontWeight: 600,
                          color: active ? "#34d399" : "#cbd5e1",
                          whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
                        }}>{p.name}</span>
                        <span style={{ fontSize: 9, color: "#64748b" }}>{p.min}–{p.max}K</span>
                      </button>
                    );
                  })}
                </div>
              )}

              {/* Search + category filter + filtered grid */}
              {colorSpace === "color" && (<>
              <div style={{ marginBottom: 12 }}>
                <input
                  type="text"
                  value={paletteSearch}
                  onChange={(e) => setPaletteSearch(e.target.value)}
                  placeholder={`Search ${paletteLibrary.length} palettes…`}
                  style={{
                    width: "100%", boxSizing: "border-box",
                    padding: "6px 10px", borderRadius: 6,
                    border: "1px solid #334155", background: "rgba(15,23,42,0.6)",
                    color: "#e2e8f0", fontSize: 12, outline: "none", marginBottom: 8,
                  }}
                />

                {/* Category chip strip */}
                <div style={{
                  display: "flex", gap: 4, marginBottom: 8,
                  overflowX: isMobile ? "auto" : "visible",
                  flexWrap: isMobile ? "nowrap" : "wrap",
                  paddingBottom: isMobile ? 4 : 0,
                  WebkitOverflowScrolling: "touch",
                }}>
                  {paletteCategoryList.map((cat) => {
                    const active = cat === paletteCategory;
                    return (
                      <button key={cat}
                        onClick={() => setPaletteCategory(cat)}
                        style={{
                          padding: "3px 10px", borderRadius: 12,
                          border: `1px solid ${active ? "#34d399" : "#334155"}`,
                          background: active ? "rgba(52,211,153,0.15)" : "transparent",
                          color: active ? "#34d399" : "#94a3b8",
                          fontSize: 10, fontWeight: 600, cursor: "pointer",
                          whiteSpace: "nowrap", flexShrink: 0,
                        }}
                      >
                        {cat}
                      </button>
                    );
                  })}
                </div>

                {/* Filtered palette grid */}
                {(() => {
                  const q = paletteSearch.trim().toLowerCase();
                  const filtered = paletteLibrary.filter((p) => {
                    if (paletteCategory === "Featured" && !p.featured) return false;
                    if (paletteCategory !== "Featured" && paletteCategory !== "All" && !paletteInCategory(p, paletteCategory)) return false;
                    if (q && !p.name.toLowerCase().includes(q) && !p.category.toLowerCase().includes(q)) return false;
                    return true;
                  });
                  if (filtered.length === 0) {
                    return (
                      <div style={{ fontSize: 11, color: "#64748b", padding: "8px 0" }}>
                        No palettes match.
                      </div>
                    );
                  }
                  return (
                    <div style={{
                      display: "grid",
                      gridTemplateColumns: isMobile ? "repeat(2, 1fr)" : "repeat(auto-fill, minmax(140px, 1fr))",
                      gap: 6,
                      maxHeight: isMobile ? 280 : 340, overflowY: "auto",
                      paddingRight: 4,
                    }}>
                      {filtered.map((scheme) => (
                        <button key={`${scheme.category}:${scheme.name}`}
                          onClick={() => {
                            // Adopt the palette's OWN length. Each curated palette now
                            // lists exactly its distinct colors, so padding it back up
                            // to whatever count happened to be showing would call
                            // extendPalette — whose first move is a lighter tint of an
                            // existing color, re-creating precisely what the re-cut
                            // removed. The +/− stepper still grows it deliberately.
                            setPaletteSource([...scheme.colors]);
                            setPaletteColors([...scheme.colors]);
                            setEditingPaletteIdx(null);
                          }}
                          style={{
                            padding: "6px 8px", borderRadius: 6, border: "1px solid #334155",
                            background: "rgba(15,23,42,0.4)", cursor: "pointer",
                            display: "flex", flexDirection: "column", gap: 4, alignItems: "stretch",
                            textAlign: "left",
                          }}
                        >
                          <span style={{ display: "flex", gap: 0, height: 14, borderRadius: 3, overflow: "hidden" }}>
                            {scheme.colors.map((c, j) => (
                              <span key={j} style={{
                                flex: 1,
                                background: `rgb(${c.r},${c.g},${c.b})`,
                              }} />
                            ))}
                          </span>
                          <span style={{
                            fontSize: 10, color: "#cbd5e1", fontWeight: 500,
                            overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                          }}>{scheme.name}</span>
                        </button>
                      ))}
                    </div>
                  );
                })()}
              </div>

              {/* Color count stepper */}
              <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10 }}>
                <span style={{ fontSize: 11, color: "#64748b" }}>Colors:</span>
                <button
                  onClick={removeLastPaletteColor}
                  disabled={paletteColors.length <= 2}
                  style={{
                    width: 24, height: 24, borderRadius: 6, border: "1px solid #334155",
                    background: paletteColors.length <= 2 ? "transparent" : "rgba(255,255,255,0.05)",
                    color: paletteColors.length <= 2 ? "#334155" : "#94a3b8",
                    fontSize: 16, lineHeight: 1, cursor: paletteColors.length <= 2 ? "default" : "pointer",
                    display: "flex", alignItems: "center", justifyContent: "center", padding: 0,
                  }}
                >−</button>
                <span style={{ fontSize: 14, fontWeight: 700, color: "#f1f5f9", minWidth: 22, textAlign: "center" }}>
                  {paletteColors.length}
                </span>
                <button
                  onClick={addPaletteColor}
                  disabled={paletteColors.length >= 24}
                  style={{
                    width: 24, height: 24, borderRadius: 6, border: "1px solid #334155",
                    background: paletteColors.length >= 24 ? "transparent" : "rgba(255,255,255,0.05)",
                    color: paletteColors.length >= 24 ? "#334155" : "#94a3b8",
                    fontSize: 16, lineHeight: 1, cursor: paletteColors.length >= 24 ? "default" : "pointer",
                    display: "flex", alignItems: "center", justifyContent: "center", padding: 0,
                  }}
                >+</button>
              </div>

              {/* The two ways to lose a color behave differently, and the preset
                  modes' faded, tap-to-restore swatches make it look reversible
                  everywhere — so say it (v3.51.6). */}
              <div style={{ fontSize: 10, color: "#64748b", marginBottom: 6, lineHeight: 1.4 }}>
                − hides the last color and + brings it back; × removes that color for good.
              </div>
              {/* Editable palette swatches */}
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginBottom: 12 }}>
                {paletteColors.map((c, i) => (
                  <div key={i} style={{ position: "relative" }}>
                    <div
                      onClick={() => setEditingPaletteIdx(editingPaletteIdx === i ? null : i)}
                      style={{
                        width: 32, height: 32, borderRadius: 6, cursor: "pointer",
                        background: `rgb(${c.r},${c.g},${c.b})`,
                        border: editingPaletteIdx === i ? "2px solid #34d399" : "2px solid rgba(255,255,255,0.15)",
                        transition: "border 0.15s",
                      }}
                    />
                    {paletteColors.length > 2 && (
                      <button onClick={(e) => { e.stopPropagation(); removePaletteColor(i); }}
                        style={{
                          position: "absolute", top: -6, right: -6,
                          width: 14, height: 14, borderRadius: "50%", border: "none",
                          background: "#475569", color: "#e2e8f0", fontSize: 9,
                          cursor: "pointer", display: "flex", alignItems: "center", justifyContent: "center",
                          lineHeight: 1, padding: 0,
                        }}
                      >&times;</button>
                    )}
                  </div>
                ))}
              </div>

              {/* Inline color picker for selected swatch */}
              {editingPaletteIdx !== null && editingPaletteIdx < paletteColors.length && (
                <div style={{ marginBottom: 12 }}>
                  <ColorPicker
                    size={120}
                    currentColor={paletteColors[editingPaletteIdx]}
                    onColorSelect={(r, g, b) => updatePaletteColor(editingPaletteIdx, r, g, b)}
                    favorites={favorites}
                    onFavoritesChange={onFavoritesChange}
                    compact={true}
                  />
                </div>
              )}
              </>)}
            </div>
          )}

          {/* ─── Custom mode ─────────────────────────────────────── */}
          {mode === "custom" && (
            <div>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 10 }}>
                {colorSpace === "color"
                  ? "1-4 of your own colors. Lights are randomly assigned a seed so neighbors prefer different families. Shuffle to re-roll."
                  : `Temperatures at or below your chosen maximum, spread from ${CT_MIN_K}K and assigned so neighbors differ.`}
              </div>

              {colorSpace === "white" && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>
                    Maximum temperature:
                  </div>
                  <ColorTempSlider kelvin={maxKelvin} onChange={setMaxKelvin} />
                </div>
              )}

              {/* Exact vs Shades toggle */}
              {colorSpace === "color" && (<>
              <div style={{
                display: "flex", gap: 4, marginBottom: 12,
                background: "#0f172a", borderRadius: 8, padding: 3,
                border: "1px solid #1e293b",
              }}>
                {[
                  { key: "shades", label: "Create shades" },
                  { key: "exact", label: "Use exact seed colors" },
                ].map(opt => (
                  <button key={opt.key}
                    onClick={() => setCustomShadeMode(opt.key)}
                    style={{
                      flex: 1, padding: "6px 10px", borderRadius: 6, border: "none",
                      background: customShadeMode === opt.key ? "#6366f1" : "transparent",
                      color: customShadeMode === opt.key ? "#fff" : "#94a3b8",
                      fontSize: 11, fontWeight: 600, cursor: "pointer",
                    }}
                  >{opt.label}</button>
                ))}
              </div>

              {/* Color slots — each is a Color (hue) or White (temperature)
                  selector, so one scene can mix vivid colors and white shades. */}
              <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>
                Seed colors ({customColors.length} of 4):
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 12 }}>
                {customColors.map((c, idx) => {
                  const isWhite = c.kelvin != null;
                  const setSlot = (next) =>
                    setCustomColors(prev => prev.map((cc, i) => i === idx ? next : cc));
                  return (
                  <div key={idx} style={{
                    display: "flex", flexDirection: "column", gap: 6,
                    background: "#0f172a", border: "1px solid #1e293b",
                    borderRadius: 8, padding: 8,
                  }}>
                    {/* Header row: swatch | Color/White toggle | readout | × */}
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <div style={{
                        width: 24, height: 24, borderRadius: 6, flexShrink: 0,
                        background: `rgb(${c.r},${c.g},${c.b})`,
                        border: "1px solid rgba(255,255,255,0.2)",
                      }} />
                      <div style={{ display: "flex", gap: 3, background: "#1e293b", borderRadius: 6, padding: 2 }}>
                        {[{ k: "color", l: "Color" }, { k: "white", l: "White" }].map(opt => {
                          const active = (opt.k === "white") === isWhite;
                          return (
                            <button key={opt.k}
                              onClick={() => {
                                if (opt.k === "white" && !isWhite) setSlot({ ...kelvinToRGB(3000), kelvin: 3000 });
                                else if (opt.k === "color" && isWhite) { const { kelvin, ...rgb } = c; setSlot(rgb); }
                              }}
                              style={{
                                padding: "3px 10px", borderRadius: 4, border: "none",
                                background: active ? "#6366f1" : "transparent",
                                color: active ? "#fff" : "#94a3b8",
                                fontSize: 10, fontWeight: 600, cursor: "pointer",
                              }}
                            >{opt.l}</button>
                          );
                        })}
                      </div>
                      <span style={{
                        marginLeft: "auto", fontSize: 10, color: "#94a3b8",
                        fontFamily: "monospace", flexShrink: 0,
                      }}>{isWhite ? `${c.kelvin}K` : `R:${c.r} G:${c.g} B:${c.b}`}</span>
                      {idx > 0 && (
                        <button
                          onClick={() => {
                            setCustomColors(prev => prev.filter((_, i) => i !== idx));
                            // The seeds after this one move up a place; so does
                            // which tab each of them shows.
                            setCustomTab(prev => {
                              const next = {};
                              Object.entries(prev).forEach(([k, v]) => {
                                const i = Number(k);
                                if (i !== idx) next[i > idx ? i - 1 : i] = v;
                              });
                              return next;
                            });
                            setCustomSaving(null);
                          }}
                          style={{
                            width: 22, height: 22, borderRadius: 11,
                            background: "transparent", color: "#f87171",
                            border: "1px solid #7f1d1d", cursor: "pointer",
                            fontSize: 12, fontWeight: 700, lineHeight: 1,
                            padding: 0, flexShrink: 0,
                          }}
                          title="Remove this color for good (pick it again to add it back)"
                        >×</button>
                      )}
                    </div>
                    {/* Selector: hue bar (color) or temperature slider (white) */}
                    {isWhite ? (
                      <ColorTempSlider
                        kelvin={c.kelvin}
                        onChange={(k) => setSlot({ ...kelvinToRGB(k), kelvin: k })}
                      />
                    ) : (() => {
                      // Hue | RGB | Favorites + ★ Save — the same set every
                      // ColorPicker offers (RGB v3.56.3, Favorites + Save v3.57.0).
                      // The hue bar only reaches fully saturated colors, so RGB is
                      // how an exact color gets in; Save puts it in the app's
                      // favorites (config, synced across devices) so it can be
                      // picked again here, or in any other color picker.
                      const tab = customTab[idx] || "hue";
                      const favs = favorites || [];
                      const saved = favs.some(f => f.r === c.r && f.g === c.g && f.b === c.b);
                      const setTab = (k) => setCustomTab(prev => ({ ...prev, [idx]: k }));
                      const tabBtn = (k, l) => (
                        <button key={k} onClick={() => setTab(k)}
                          style={{
                            padding: isMobile ? "5px 12px" : "3px 10px", borderRadius: 4, border: "none",
                            background: tab === k ? "#6366f1" : "transparent",
                            color: tab === k ? "#fff" : "#94a3b8",
                            fontSize: 10, fontWeight: 600, cursor: "pointer", whiteSpace: "nowrap",
                          }}
                        >{l}</button>
                      );
                      const saveFav = () => {
                        if (!onFavoritesChange || saved) return;
                        const label = customSaveLabel.trim() || `${c.r},${c.g},${c.b}`;
                        onFavoritesChange([...favs, { r: c.r, g: c.g, b: c.b, label }]);
                        setCustomSaving(null);
                        setCustomSaveLabel("");
                      };
                      return (<>
                        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                          <div style={{
                            display: "flex", gap: 3, background: "#1e293b", borderRadius: 6, padding: 2,
                          }}>
                            {tabBtn("hue", "Hue")}
                            {tabBtn("rgb", "RGB")}
                            {tabBtn("fav", `Favorites${favs.length ? ` (${favs.length})` : ""}`)}
                          </div>
                          {onFavoritesChange && (
                            <button
                              onClick={() => { setCustomSaving(idx); setCustomSaveLabel(""); }}
                              disabled={saved}
                              title={saved ? "This exact color is already in your favorites"
                                           : "Save this color to your favorites"}
                              style={{
                                marginLeft: "auto",
                                padding: isMobile ? "5px 10px" : "3px 8px", borderRadius: 6, border: "none",
                                background: saved ? "transparent" : "rgba(99,102,241,0.15)",
                                color: saved ? "#64748b" : "#a5b4fc",
                                fontSize: 10, fontWeight: 600, whiteSpace: "nowrap",
                                cursor: saved ? "default" : "pointer",
                              }}
                            >{saved ? "★ Saved" : "★ Save"}</button>
                          )}
                        </div>
                        {customSaving === idx && !saved && (
                          <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                            <input
                              type="text" value={customSaveLabel} autoFocus
                              onChange={(e) => setCustomSaveLabel(e.target.value)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter") saveFav();
                                if (e.key === "Escape") setCustomSaving(null);
                              }}
                              placeholder="Label (optional)…"
                              style={{
                                flex: "1 1 140px", minWidth: 0, padding: "6px 10px", borderRadius: 8,
                                border: "1px solid #334155", background: "#1e293b",
                                color: "#f1f5f9", fontSize: 12, outline: "none",
                              }}
                            />
                            <button onClick={saveFav} style={{
                              padding: "6px 12px", borderRadius: 8, border: "none",
                              background: "#6366f1", color: "#fff",
                              fontSize: 11, fontWeight: 600, cursor: "pointer",
                            }}>Add</button>
                            <button onClick={() => setCustomSaving(null)} style={{
                              padding: "6px 10px", borderRadius: 8, border: "1px solid #334155",
                              background: "transparent", color: "#94a3b8",
                              fontSize: 11, fontWeight: 600, cursor: "pointer",
                            }}>Cancel</button>
                          </div>
                        )}
                        {tab === "rgb" ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                            {[["r", "R", "#f87171"], ["g", "G", "#4ade80"], ["b", "B", "#60a5fa"]].map(([ch, label, tint]) => (
                              <RgbSliderInput key={ch} label={label} value={c[ch]} color={tint}
                                // Functional update: the slider commits on a
                                // throttle, and a closure over `c` would drop a
                                // channel changed in between.
                                onChange={(v) => setCustomColors(prev => prev.map((cc, i) =>
                                  i === idx ? { r: cc.r, g: cc.g, b: cc.b, [ch]: v } : cc))} />
                            ))}
                            <div style={{ height: 1, background: "#1e293b", margin: "2px 0" }} />
                            <HexColorInput value={c} onChange={({ r, g, b }) => setSlot({ r, g, b })} />
                          </div>
                        ) : tab === "fav" ? (
                          favs.length === 0 ? (
                            <div style={{
                              padding: 12, textAlign: "center", color: "#64748b", fontSize: 11,
                              borderRadius: 8, border: "1px dashed #334155",
                            }}>No favorites yet. Pick a color and tap ★ Save.</div>
                          ) : (
                            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                              {favs.map((f, fi) => {
                                const on = f.r === c.r && f.g === c.g && f.b === c.b;
                                return (
                                  <button key={fi} onClick={() => setSlot({ r: f.r, g: f.g, b: f.b })}
                                    title={`${f.label} · ${rgbToHex(f.r, f.g, f.b)}`}
                                    style={{
                                      display: "flex", alignItems: "center", gap: 6,
                                      padding: "4px 8px 4px 4px", borderRadius: 8, cursor: "pointer",
                                      border: `1px solid ${on ? "#6366f1" : "#334155"}`,
                                      background: on ? "rgba(99,102,241,0.14)" : "#0a0f1e",
                                      maxWidth: "100%",
                                    }}>
                                    <span style={{
                                      width: 20, height: 20, borderRadius: 5, flexShrink: 0,
                                      background: `rgb(${f.r},${f.g},${f.b})`,
                                      border: "1px solid rgba(255,255,255,0.15)",
                                    }} />
                                    <span style={{
                                      fontSize: 11, color: on ? "#c7d2fe" : "#cbd5e1", fontWeight: 600,
                                      whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
                                    }}>{f.label}</span>
                                  </button>
                                );
                              })}
                            </div>
                          )
                        ) : (
                          <HueBar currentColor={c} onChange={(rgb) => setSlot(rgb)} />
                        )}
                      </>);
                    })()}
                  </div>
                  );
                })}
                {customColors.length < 4 && (
                  <button
                    onClick={() => {
                      const last = customColors[customColors.length - 1];
                      setCustomColors(prev => [...prev, { ...last }]);
                    }}
                    style={{
                      alignSelf: "flex-start",
                      padding: "5px 12px", borderRadius: 6,
                      background: "transparent", color: "#a5b4fc",
                      border: "1px dashed #475569", cursor: "pointer",
                      fontSize: 11, fontWeight: 600,
                    }}
                  >+ Add color</button>
                )}
              </div>
              </>)}
            </div>
          )}

          {/* ─── Beacon mode ─────────────────────────────────────── */}
          {mode === "beacon" && (
            <div>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 10 }}>
                {colorSpace === "color"
                  ? "One color radiating from a single source. Brightness falls off with distance, down to 5% at the far extent."
                  : "One white temperature radiating from a single source. Brightness falls off with distance, down to 5% at the far extent."}
              </div>

              <BeaconSourcePicker
                sourceKey={beaconSourceKey}
                onSourceChange={setBeaconSourceKey}
                placedLights={placedColorLights}
                layout={layout}
                preview={preview}
                lightMap={lightMap}
                nicknames={nicknames}
                isLinear={isLinear}
              />

              {colorSpace === "color" ? (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 11, color: "#64748b", marginBottom: 4 }}>Color:</div>
                  <ColorPicker
                    size={120}
                    currentColor={baseColor}
                    onColorSelect={(r, g, b) => setBaseColor({ r, g, b })}
                    favorites={favorites}
                    onFavoritesChange={onFavoritesChange}
                    compact={true}
                  />
                </div>
              ) : (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>Temperature:</div>
                  <ColorTempSlider kelvin={maxKelvin} onChange={setMaxKelvin} />
                </div>
              )}
            </div>
          )}

          {/* ─── Teams mode ──────────────────────────────────────── */}
          {mode === "teams" && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 10 }}>
                Pick a pro team (NFL · NBA · MLB · NHL); its colors fill the room in a repeating pattern. Shuffle rotates the pattern.
              </div>
              <ShadeToggle value={customShadeMode} onChange={setCustomShadeMode} />
              <PresetPicker items={PRESET_TEAMS} value={selectedTeam} onChange={setSelectedTeam} placeholder="Search teams…" isMobile={isMobile} {...presetEditProps("teams")} />
            </div>
          )}

          {/* ─── NCAA mode ───────────────────────────────────────── */}
          {mode === "ncaa" && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 10 }}>
                Pick a Power 5 program (SEC · Big Ten · Big 12 · ACC · Pac-12); its colors fill the room in a repeating pattern.
              </div>
              <ShadeToggle value={customShadeMode} onChange={setCustomShadeMode} />
              <PresetPicker items={PRESET_NCAA} value={selectedNcaa} onChange={setSelectedNcaa} placeholder="Search schools…" isMobile={isMobile} {...presetEditProps("ncaa")} />
            </div>
          )}

          {/* ─── Flags mode ──────────────────────────────────────── */}
          {mode === "flags" && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ fontSize: 11, color: "#94a3b8", marginBottom: 10 }}>
                Pick a country; its flag colors fill the room in a repeating pattern (black is skipped).
              </div>
              <ShadeToggle value={customShadeMode} onChange={setCustomShadeMode} />
              <PresetPicker items={PRESET_FLAGS} value={selectedFlag} onChange={setSelectedFlag} placeholder="Search countries…" isMobile={isMobile} {...presetEditProps("flags")} />
            </div>
          )}

          {/* ─── Preview swatches ────────────────────────────────── */}
          {preview && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ fontSize: 11, color: "#64748b", marginBottom: 6 }}>Preview:</div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {Object.entries(preview)
                  .sort(([aKey], [bKey]) => {
                    // Order the swatches to match the physical run of lights.
                    // A LAID-OUT entry (every whole device, and any individually
                    // placed segment) sorts by its OWN position — on a linear
                    // strip that's the true left-to-right order, and segments
                    // interleave with whole devices exactly as they do on the
                    // map. A SYNTHETIC segment (a segmented device whose segments
                    // were never dragged out — they'd otherwise share an
                    // x-coordinate and interleave meaninglessly) collapses to its
                    // parent's spot so the strip stays contiguous and in index
                    // order. Then break ties by device, then segment index.
                    const parentOf = (k) => { const m = k.match(/^(.+):seg\d+$/); return m ? m[1] : k; };
                    const segOf = (k) => { const m = k.match(/:seg(\d+)$/); return m ? parseInt(m[1]) : -1; };
                    const posOf = (k) => {
                      const p = placedByKey[k];
                      if (p && p.synthetic) return devices[parentOf(k)] || p;
                      // Not on the map (v3.77.0): after every placed light.
                      return p || devices[parentOf(k)] || { x: 1e9, y: 1e9 };
                    };
                    const pa = posOf(aKey), pb = posOf(bKey);
                    if (pa.x !== pb.x) return pa.x - pb.x;
                    if (pa.y !== pb.y) return pa.y - pb.y;
                    const apk = parentOf(aKey), bpk = parentOf(bKey);
                    if (apk !== bpk) return apk < bpk ? -1 : 1;
                    return segOf(aKey) - segOf(bKey);
                  })
                  .map(([key, c]) => {
                    const sm = key.match(/^(.+):seg(\d+)$/);
                    const lk = sm ? sm[1] : key;
                    // A segment whose device overrides Scene fill isn't showing
                    // the color the palette picked for it — outline it in amber
                    // so a run of identical swatches is visibly deliberate.
                    const filled = !!sm && (segmentFillModes?.[lk] || "follow") !== "follow";
                    // EXCLUDED (v3.59.0): Apply will skip this light — the backend
                    // drops it from the plan — so show it faded and say so.
                    const isExcluded = excluded.includes(lk);
                    const bn = getDeviceLabel(lightMap[lk], nicknames);
                    const letter = sm ? String.fromCharCode(65 + parseInt(sm[2])) : null;
                    const label = sm ? `${bn.split(" ")[0]} ${letter}` : bn;
                    return (
                      <div key={key} title={(sm
                        ? `${bn} — Segment ${letter}${filled ? ` (Scene fill: ${fillModeFor(segmentFillModes[lk]).label})` : ""}`
                        : bn) + (isExcluded ? " — excluded: keeps its current look" : "")}
                        style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 3, cursor: "default",
                                 opacity: isExcluded ? 0.3 : 1 }}>
                        <div style={{ position: "relative", width: 40, height: 40 }}>
                          <div style={{
                            width: 40, height: 40, borderRadius: sm ? 6 : 8,
                            background: dimRgbCss(c),
                            border: sm
                              ? `2px dashed ${filled ? "rgba(251,191,36,0.75)" : "rgba(255,255,255,0.4)"}`
                              : "1px solid rgba(255,255,255,0.2)",
                          }} />
                          {c.brightness !== undefined && (
                            <span style={{
                              position: "absolute", top: 1, left: 3,
                              fontSize: 9, fontWeight: 700, color: "rgba(255,255,255,0.85)",
                              textShadow: "0 0 3px rgba(0,0,0,0.8)",
                            }}>{Math.round(c.brightness)}%</span>
                          )}
                          {sm && (
                            <span style={{
                              position: "absolute", bottom: 2, right: 4,
                              fontSize: 11, fontWeight: 800, color: "rgba(255,255,255,0.9)",
                              textShadow: "0 0 4px rgba(0,0,0,0.8)",
                            }}>{letter}</span>
                          )}
                        </div>
                        <span style={{ fontSize: 9, color: "#94a3b8", maxWidth: 46, textAlign: "center", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {isExcluded ? "excluded" : label}
                        </span>
                      </div>
                    );
                  })}
              </div>
              {(() => {
                const n = new Set(Object.keys(preview)
                  .map(k => { const m = k.match(/^(.+):seg\d+$/); return m ? m[1] : k; })
                  .filter(k => excluded.includes(k))).size;
                return n > 0 && (
                  <div style={{ fontSize: 11, color: "#94a3b8", marginTop: 6, lineHeight: 1.4 }}>
                    {n} excluded {n === 1 ? "light keeps its" : "lights keep their"} current look —
                    Apply skips {n === 1 ? "it" : "them"}. Release them in the room header.
                  </div>
                );
              })()}
              {/* The swatches can't speak for themselves: fifteen identical ones
                  look like a broken palette until you know a per-device setting
                  did that. Name the devices and point back at the control. */}
              {sceneFillRows.some(r => r.mode !== "follow") && (
                <div style={{ fontSize: 10, color: "#fbbf24", marginTop: 6, lineHeight: 1.4 }}>
                  Amber outline — <strong>Scene fill</strong> is overriding the palette's
                  per-segment colors on{" "}
                  {sceneFillRows.filter(r => r.mode !== "follow")
                    .map(r => `${r.name} (${fillModeFor(r.mode).label})`).join(", ")}.
                  Change it under <strong>Scenes paint these</strong> above.
                </div>
              )}
            </div>
          )}

          {/* ─── Brightness slider ─────────────────────────────────── */}
          <div style={{ marginBottom: 12 }}>
            <Slider
              label={mode === "beacon" ? "Source brightness" : "Brightness"}
              value={brightness} min={0} max={100}
              onChange={(val) => setBrightness(val)}
              color="#fbbf24" unit="%"
            />
          </div>

          {/* ─── Action buttons ──────────────────────────────────── */}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <button onClick={() => {
                // Gradient/beacon are deterministic (spatial) — just regenerate.
                // Palette/tonal/custom re-roll by bumping the seed, which also
                // syncs the new layout to other sessions on Apply.
                if (mode === "gradient" || mode === "beacon") generatePreview();
                else setShuffleSeed(s => s + 1);
              }}
              disabled={applying}
              style={{
                padding: "6px 16px", borderRadius: 8, border: "1px solid #334155",
                background: "transparent", color: applying ? "#475569" : "#94a3b8",
                fontSize: 12, fontWeight: 600, cursor: applying ? "not-allowed" : "pointer",
              }}
            >{mode === "gradient" || mode === "beacon" ? "Preview" : "Shuffle"}</button>
            <button onClick={() => applyColors()}
              disabled={!preview || applying}
              style={{
                padding: "6px 16px", borderRadius: 8, border: "none",
                background: applying ? "#fbbf24" : (preview ? "#34d399" : "#334155"),
                color: applying || preview ? "#0f172a" : "#64748b",
                fontSize: 12, fontWeight: 600,
                cursor: applying ? "wait" : (preview ? "pointer" : "default"),
                minWidth: applying ? 170 : 80,
                position: "relative", overflow: "hidden",
                transition: "background 0.2s",
              }}
            >
              {applying ? (
                <>
                  <span style={{ position: "relative", zIndex: 1 }}>
                    {applyPhase === "resetting" ? "Resetting" : "Applying"} {applyDone}/{applyTotal}{secondsLeft > 0 ? ` · ${secondsLeft}s` : "…"}
                  </span>
                  <div style={{
                    position: "absolute", left: 0, bottom: 0, height: 3,
                    width: `${applyTotal > 0 ? (applyDone / applyTotal) * 100 : 0}%`,
                    background: "#0f172a", transition: "width 0.2s ease",
                  }} />
                </>
              ) : "Apply"}
            </button>
            {/* The light show line (v3.52.0, reworked v3.56.0). The words are
                "light show" and "light show mode" throughout — never "animate",
                which read as a fourth thing next to Apply. First you choose the
                mode (labelled like the palette selector), then ONE button names
                what it will do:
                  - Apply & Start Light Show — colors + brightness, then the show
                  - Start Light Show — the show only; the room already shows this
                    look (the backend said so), nothing re-applied
                  - Stop Light Show  — a show is running in this room
                Labels never shorten on a phone: a bare "Animate" beside "Apply"
                hid which of these it was. Its own line (flex-basis 100%). */}
            {!applying && animKey && (() => {
              const running = showRunning;
              const showing = !running && !!lookState?.showing;
              const held = lightshow?.held || [];
              const nothingMoves = lightshow && lightshow.cells === 0;
              const reasonText = running ? null
                : showing
                  ? "This room is already showing this look, so only the light show starts — nothing is re-applied."
                  : !lookState ? "Applies this look first, then starts the light show."
                  : lookState.reason === "different"
                    ? "The room isn't showing this exact look (it was changed or shuffled since), so it's applied first, then the light show starts."
                  : lookState.reason === "changed_since"
                    ? "Something outside LightEmUp has changed this room since, so the look is applied again first."
                  : lookState.reason === "not_applied"
                    ? "Part of this look didn't take last time, so it's applied again first."
                  : lookState.reason === "other_look" && lookState.current_label
                    ? `The room is showing ${lookState.current_label} right now, so this look is applied first.`
                  : "Applies this look first, then starts the light show.";
              const btn = (label, onClick, { filled = false, danger = false, disabled = false } = {}) => (
                <button onClick={onClick} disabled={disabled}
                  style={{
                    padding: isMobile ? "8px 14px" : "6px 14px", borderRadius: 8,
                    border: `1px solid ${disabled ? "#334155" : danger ? "#ef4444" : "#a78bfa"}`,
                    background: disabled ? "transparent" : filled ? "#a78bfa" : "transparent",
                    color: disabled ? "#64748b" : danger ? "#f87171" : filled ? "#1e1b4b" : "#a78bfa",
                    fontSize: 12, fontWeight: 700, whiteSpace: "nowrap",
                    cursor: disabled ? "default" : "pointer",
                  }}>{label}</button>
              );
              return (
                <div style={{
                  flex: "1 1 100%", display: "flex", flexDirection: "column", gap: 6,
                  marginTop: 4, paddingTop: 10, borderTop: "1px solid #1e293b",
                }}>
                  {animPatterns.length > 1 && (
                    <>
                      <label htmlFor={`ls-mode-${roomName}`} style={{
                        fontSize: 11, fontWeight: 700, letterSpacing: 0.4, color: "#94a3b8",
                      }}>
                        {running ? "✨ Light Show running · change its mode" : "Choose Light Show Mode"}
                      </label>
                      <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                        <select id={`ls-mode-${roomName}`} value={animKey}
                          onChange={(e) => pickPattern(e.target.value)}
                          style={{
                            flex: isMobile ? "1 1 140px" : "0 1 200px",
                            padding: "7px 8px", borderRadius: 8, border: "1px solid #334155",
                            background: "#0f172a", color: "#e2e8f0",
                            fontSize: 12, fontWeight: 700, cursor: "pointer",
                          }}>
                          {animPatterns.map(p => (
                            <option key={p.key} value={p.key}>{p.name}</option>
                          ))}
                        </select>
                        <PatternPreview preview={animMeta?.preview} colors={previewPalette}
                          width={isMobile ? 84 : 112} />
                      </div>
                    </>
                  )}
                  {animBlurb && (
                    <div style={{ fontSize: 11, color: "#64748b", lineHeight: 1.45 }}>
                      {animBlurb}
                      {animMeta?.roles && previewColorCount > 0 && previewColorCount < 3 && (
                        <span style={{ color: "#fbbf24" }}>
                          {" "}This look has {previewColorCount === 1 ? "one color" : "two colors"},
                          and this mode spends one of them on the background — so most of the
                          room will sit on that single color.
                        </span>
                      )}
                    </div>
                  )}
                  {/* Segmented lights sit light shows out by default (v3.56.0) —
                      said here, before anyone presses anything, rather than
                      discovered as "that light never moves". */}
                  {nothingMoves ? (
                    <div style={{ fontSize: 11, color: "#fbbf24", lineHeight: 1.45 }}>
                      Every light in this room is a segmented light, and those hold still
                      during a light show — so there's nothing to move. Change that under
                      Segmented lights in the Light Show panel.
                    </div>
                  ) : held.length > 0 && (
                    <div style={{ fontSize: 11, color: "#64748b", lineHeight: 1.45 }}>
                      <span style={{ color: "#94a3b8" }}>
                        {held.map(h => h.label).join(", ")}
                      </span>
                      {held.length === 1 ? " holds" : " hold"} still and
                      {held.length === 1 ? " keeps" : " keep"} this look — segmented lights change one
                      color at a time, so they flash in a light show. Change that in the Light Show panel.
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 2 }}>
                    {running
                      ? btn("Stop Light Show", stopAnimation, { danger: true, disabled: !onLightshowSave })
                      : showing
                        ? btn(animBusy ? "Starting…" : "Start Light Show", startAnimationOnly,
                              { filled: true, disabled: animBusy || nothingMoves })
                        : btn("Apply & Start Light Show", () => applyColors(animKey),
                              { disabled: !preview || nothingMoves })}
                  </div>
                  {reasonText && (
                    <div style={{ fontSize: 11, color: showing ? "#a7f3d0" : "#94a3b8", lineHeight: 1.45 }}>
                      {reasonText}
                    </div>
                  )}
                  {/* The last light show stopped ITSELF — something outside
                      LightEmUp changed the room (v3.56.1). */}
                  {!running && lightshow?.stopped_reason && (
                    <div style={{ fontSize: 11, color: "#fbbf24", lineHeight: 1.45 }}>
                      The last light show stopped by itself: {lightshow.stopped_reason}.
                    </div>
                  )}
                </div>
              );
            })()}
            {applying && (
              <button onClick={cancelApply}
                style={{
                  padding: "6px 16px", borderRadius: 8, border: "1px solid #ef4444",
                  background: "transparent", color: "#f87171",
                  fontSize: 12, fontWeight: 700, cursor: "pointer",
                }}
              >Cancel</button>
            )}
            {/* Capture this exact resolved look as a schedulable snapshot. The
                scene math lives only here in the browser, so a schedule stores
                the plan rather than the settings that produced it. */}
            {onScheduleLook && (
              <button onClick={() => {
                  const plan = buildScenePlan();
                  if (plan) onScheduleLook(plan);
                }}
                disabled={!preview || applying}
                title="Save this look as a schedule you can run at a set time"
                style={{
                  padding: "6px 16px", borderRadius: 8, border: "1px solid #6366f1",
                  background: "transparent",
                  color: !preview || applying ? "#475569" : "#a5b4fc",
                  fontSize: 12, fontWeight: 600,
                  cursor: !preview || applying ? "not-allowed" : "pointer",
                }}
              >{isMobile ? "⏰ Schedule" : "⏰ Schedule this look"}</button>
            )}
          </div>

          {/* Live progress label — which device/segment is updating right now.
              Helps when a many-segment room takes 40s+ to apply. */}
          {applying && applyLabel && (
            <div style={{
              marginTop: 8, fontSize: 11, color: "#94a3b8",
              whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
            }}>
              Updating <span style={{ color: "#e2e8f0", fontWeight: 600 }}>{applyLabel}</span>
            </div>
          )}
        </>
      )}
    </div>
  );
}
