// ─── Room Map Components ───────────────────────────────────────────────────

const FURNITURE_TYPES = {
  door:   { label: "Door",   w: 1,   h: 1,   color: "#78716c" },
  window: { label: "Window", w: 2,   h: 0.6, color: "#7dd3fc" },
  couch:  { label: "Couch",  w: 3,   h: 2,   color: "#a78bfa" },
  table:  { label: "Table",  w: 2,   h: 3,   color: "#fbbf24" },
  tv:     { label: "TV",     w: 2.5, h: 0.6, color: "#64748b" },
  bed:    { label: "Bed",    w: 3,   h: 4,   color: "#f0abfc" },
  desk:   { label: "Desk",   w: 2,   h: 2,   color: "#fdba74" },
  label:  { label: "Label",  w: 1.5, h: 2,   color: "#475569" },
};

let _furnitureIdCounter = Date.now();
function nextFurnitureId() { return "f" + (++_furnitureIdCounter); }

function FurnitureItem({ item, gridSize, isEdit, isSelected, onSelect, onDragEnd, onRotate, onResize }) {
  const [dragging, setDragging] = useState(false);
  const [dragPos, setDragPos] = useState(null);
  const [resizing, setResizing] = useState(false);
  const [resizeSize, setResizeSize] = useState(null);
  const svgRef = useRef(null);

  const rot = item.rotation || 0;
  const w = item.w * gridSize;
  const h = item.h * gridSize;
  const cx = (item.x + 0.5) * gridSize;
  const cy = (item.y + 0.5) * gridSize;

  const dispCx = dragging && dragPos ? (dragPos.x + 0.5) * gridSize : cx;
  const dispCy = dragging && dragPos ? (dragPos.y + 0.5) * gridSize : cy;
  const dispW = resizing && resizeSize ? resizeSize.w * gridSize : w;
  const dispH = resizing && resizeSize ? resizeSize.h * gridSize : h;

  const typeDef = FURNITURE_TYPES[item.type] || FURNITURE_TYPES.label;
  const fillColor = typeDef.color;

  const startDrag = (e) => {
    if (!isEdit || resizing) return;
    e.stopPropagation();
    setDragging(true);
    svgRef.current = e.currentTarget.closest("svg");
  };

  const startResize = (e) => {
    if (!isEdit) return;
    e.stopPropagation();
    setResizing(true);
    svgRef.current = e.currentTarget.closest("svg");
  };

  // Drag movement
  useEffect(() => {
    if (!dragging) return;
    const svg = svgRef.current;
    if (!svg) return;
    const onMove = (e) => {
      const pt = svg.createSVGPoint();
      const src = e.touches ? e.touches[0] : e;
      pt.x = src.clientX; pt.y = src.clientY;
      const svgP = pt.matrixTransform(svg.getScreenCTM().inverse());
      setDragPos({ x: Math.round(svgP.x / gridSize - 0.5), y: Math.round(svgP.y / gridSize - 0.5) });
    };
    const onUp = () => {
      setDragging(false);
      if (dragPos && onDragEnd) onDragEnd(item.id, dragPos);
      setDragPos(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onUp);
    };
  }, [dragging, dragPos, item.id, gridSize, onDragEnd]);

  // Resize drag
  useEffect(() => {
    if (!resizing) return;
    const svg = svgRef.current;
    if (!svg) return;
    const onMove = (e) => {
      const pt = svg.createSVGPoint();
      const src = e.touches ? e.touches[0] : e;
      pt.x = src.clientX; pt.y = src.clientY;
      const svgP = pt.matrixTransform(svg.getScreenCTM().inverse());
      // Compute new size from drag position relative to item origin
      const originX = (item.x + 0.5) * gridSize;
      const originY = (item.y + 0.5) * gridSize;
      // Account for rotation
      let dx = svgP.x - originX;
      let dy = svgP.y - originY;
      if (rot === 90 || rot === 270) { [dx, dy] = [dy, -dx]; }
      if (rot === 180) { dx = -dx; dy = -dy; }
      const newW = Math.max(0.5, Math.round(dx / gridSize * 2) / 2);
      const newH = Math.max(0.3, Math.round(dy / gridSize * 2) / 2);
      setResizeSize({ w: newW, h: newH });
    };
    const onUp = () => {
      setResizing(false);
      if (resizeSize && onResize) onResize(item.id, resizeSize);
      setResizeSize(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onUp);
    };
  }, [resizing, resizeSize, item.id, item.x, item.y, rot, gridSize, onResize]);

  const transition = (dragging || resizing) ? "none" : "all 0.15s";

  return (
    <g
      transform={`rotate(${rot}, ${dispCx}, ${dispCy})`}
      style={{ cursor: isEdit ? "grab" : "default" }}
      onMouseDown={startDrag} onTouchStart={startDrag}
      onClick={(e) => { e.stopPropagation(); if (isEdit) onSelect(item.id); }}
    >
      <rect
        x={dispCx - dispW / 2} y={dispCy - dispH / 2}
        width={dispW} height={dispH}
        rx={3}
        fill={fillColor} opacity={isEdit ? 0.35 : 0.2}
        stroke={isSelected ? "#fff" : fillColor}
        strokeWidth={isSelected ? 2 : 1}
        strokeDasharray={item.type === "window" ? "4,2" : "none"}
        style={{ transition, pointerEvents: isEdit ? "auto" : "none" }}
      />
      {/* Window center line */}
      {item.type === "window" && (
        <line
          x1={dispCx - dispW / 2} y1={dispCy}
          x2={dispCx + dispW / 2} y2={dispCy}
          stroke={fillColor} strokeWidth={1} opacity={0.4}
          style={{ pointerEvents: "none" }}
        />
      )}
      <text
        x={dispCx} y={dispCy + 4}
        textAnchor="middle" fill={isEdit ? "#94a3b8" : "#475569"}
        fontSize={Math.min(10, dispW * 0.35)} fontFamily="sans-serif" fontWeight="600"
        style={{ pointerEvents: "none", userSelect: "none" }}
      >{item.label}</text>
      {/* Resize handle (edit + selected) */}
      {isEdit && isSelected && (
        <rect
          x={dispCx + dispW / 2 - 5} y={dispCy + dispH / 2 - 5}
          width={10} height={10} rx={2}
          fill="#6366f1" stroke="#fff" strokeWidth={1}
          style={{ cursor: "nwse-resize" }}
          onMouseDown={startResize} onTouchStart={startResize}
        />
      )}
    </g>
  );
}

function getDeviceColor(light) {
  // Always return the actual color regardless of on/off state.
  // On/off visual treatment is handled by the node components.
  const c = getInitialColor(light);
  if (c) return `rgb(${c.r},${c.g},${c.b})`;
  // Fallback: warm white for white-only bulbs, teal for Govee
  return light.type === "hue" ? "#c084fc" : "#34d399";
}

function getDeviceLabel(light, nicknames) {
  if (!light) return "";
  const key = deviceKey(light);
  if (nicknames?.[key]) return nicknames[key];
  return light.name || light.device || key;
}

function autoPlaceDevices(allLights, boundary, mode) {
  const devices = {};
  const n = allLights.length;
  if (n === 0) return devices;

  if (mode === "linear") {
    // Ensure enough length so pills (120px ~= 6 grid units at gs=20) don't overlap
    const minLen = n * 7 + 4;
    const len = Math.max(boundary.length || 30, minLen);
    const pad = 4;
    const usable = len - 2 * pad;
    const spacing = n > 1 ? usable / (n - 1) : 0;
    allLights.forEach((light, i) => {
      const key = deviceKey(light);
      devices[key] = { x: Math.round(pad + i * spacing), y: 0 };
    });
  } else {
    const w = boundary.width || 20;
    const h = boundary.height || 16;
    // Place on a grid with spacing to avoid pill overlap (pills are ~120px = 6 grid units wide)
    const pad = 3;
    const usableW = w - 2 * pad;
    const usableH = h - 2 * pad;
    const minSpacing = 7;
    const cols = Math.max(1, Math.floor(usableW / minSpacing) + 1);
    const rows = Math.max(1, Math.floor(usableH / minSpacing) + 1);
    // Generate candidate positions across the grid
    const candidates = [];
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        candidates.push({
          x: pad + Math.round(c * (usableW / Math.max(1, cols - 1)) || 0),
          y: pad + Math.round(r * (usableH / Math.max(1, rows - 1)) || 0),
        });
      }
    }
    // Shuffle candidates for random-looking placement
    for (let i = candidates.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [candidates[i], candidates[j]] = [candidates[j], candidates[i]];
    }
    // Assign devices to shuffled candidate positions
    allLights.forEach((light, i) => {
      const key = deviceKey(light);
      const pos = candidates[i % candidates.length];
      devices[key] = { x: pos.x, y: pos.y };
    });
  }
  return devices;
}

function autoPlaceSegments(devicePos, count, occupied, isLinear = false) {
  if (isLinear) {
    // In linear mode all nodes share y=0. Pillboxes are ~90px wide.
    // At default gridSize=40 that's ~2.25 grid units — require step≥3 to avoid overlap.
    const step = 3;

    // Build set of all occupied x values so we can enforce a gap, not just exact collision.
    const occupiedX = new Set();
    occupied.forEach(k => { const x = parseInt(k.split(",")[0]); occupiedX.add(x); });

    const isXFree = (x) => {
      if (x < 0) return false;
      for (const ox of occupiedX) { if (Math.abs(x - ox) < step) return false; }
      return true;
    };

    const positions = {};
    let placed = 0;
    // Alternate right then left from the parent device x
    for (let i = 1; placed < count && i < 200; i++) {
      for (const tx of [devicePos.x + i * step, devicePos.x - i * step]) {
        if (placed < count && isXFree(tx)) {
          positions[String(placed)] = { x: tx, y: 0 };
          occupiedX.add(tx);
          occupied.add(`${tx},0`);
          placed++;
        }
      }
    }
    return positions;
  }

  // 2D mode: ring algorithm
  const positions = {};
  let placed = 0;
  for (let ring = 1; placed < count; ring++) {
    for (let dx = -ring; dx <= ring && placed < count; dx++) {
      for (let dy = -ring; dy <= ring && placed < count; dy++) {
        if (Math.abs(dx) !== ring && Math.abs(dy) !== ring) continue;
        const pos = { x: devicePos.x + dx, y: devicePos.y + dy };
        const k = `${pos.x},${pos.y}`;
        if (!occupied.has(k)) {
          positions[String(placed)] = pos;
          occupied.add(k);
          placed++;
        }
      }
    }
  }
  return positions;
}

function wrapText(text, maxCharsPerLine) {
  const words = text.split(/\s+/);
  const lines = [];
  let current = "";
  for (const word of words) {
    if (current && (current.length + 1 + word.length) > maxCharsPerLine) {
      lines.push(current);
      current = word;
    } else {
      current = current ? current + " " + word : word;
    }
  }
  if (current) lines.push(current);
  return lines;
}

function DeviceNode({ deviceKey, pos, gridSize, light, nicknames, colorOverride, liveSegmentColors, isEdit, isSelected, onSelect, onDragEnd, onGrab, segmentInfo, segments, onToggleSegments, compact, legendNum, dotColor, isLinear, dotScale = 1 }) {
  const [dragging, setDragging] = useState(false);
  const [dragPos, setDragPos] = useState(null);
  const dragPosRef = useRef(null);
  const didDragRef = useRef(false);
  const svgRef = useRef(null);
  const dimFactor = colorOverride && colorOverride.brightness !== undefined ? colorOverride.brightness / 100 : 1;
  const color = colorOverride
    ? `rgb(${Math.round(colorOverride.r * dimFactor)},${Math.round(colorOverride.g * dimFactor)},${Math.round(colorOverride.b * dimFactor)})`
    : getDeviceColor(light);
  const label = getDeviceLabel(light, nicknames);
  const lines = wrapText(label, 14);
  const cx = pos.x * gridSize;
  const cy = pos.y * gridSize;
  const dotR = 10;

  // Pill dimensions — width tracks actual label length (5.5px/char at font-10)
  const maxLineLen = lines.reduce((m, l) => Math.max(m, l.length), 4);
  const pillW = Math.max(80, 30 + Math.ceil(maxLineLen * 5.5) + 16);
  const lineHeight = 13;
  const pillH = Math.max(28, 10 + lines.length * lineHeight);
  const pillX = cx - pillW / 2;
  const pillY = cy - pillH / 2;

  // Segment capability
  const sku = light.sku;
  const segInfo = sku && segmentInfo?.sku_table?.[sku];
  const configuredCount = light.ip && segmentInfo?.configured_counts?.[goveeSlug(light)];
  const segCount = configuredCount || segInfo?.count;
  const isExpanded = segments?.expanded;
  // Show the toggle whenever the device supports segments, even outside
  // edit mode — splitting a hexa into 7 controllable panels is a primary
  // discovery point for the feature.
  const canExpand = segCount > 0;

  const startDrag = (e) => {
    if (!isEdit) return;
    e.preventDefault();
    e.stopPropagation();
    didDragRef.current = false;
    setDragging(true);
    svgRef.current = e.currentTarget.closest("svg");
    if (onGrab) onGrab(deviceKey);
  };

  useEffect(() => {
    if (!dragging) return;
    const svg = svgRef.current;
    if (!svg) return;
    const onMove = (e) => {
      e.preventDefault();
      const pt = svg.createSVGPoint();
      const src = e.touches ? e.touches[0] : e;
      pt.x = src.clientX; pt.y = src.clientY;
      const svgP = pt.matrixTransform(svg.getScreenCTM().inverse());
      // Floor-plan devices render at cell CENTERS ((cell+0.5)*gridSize, where the
      // grid nodes are), so the stored cell is round(user - 0.5); linear devices
      // render at cell*gridSize. Store the cell, display at the node it maps to
      // (same units as `pos`) so the dot snaps under the cursor with no jump on drop.
      const gx = isLinear ? Math.round(svgP.x / gridSize) : Math.round(svgP.x / gridSize - 0.5);
      const gy = isLinear ? 0 : Math.round(svgP.y / gridSize - 0.5);
      dragPosRef.current = { x: gx, y: gy };
      didDragRef.current = true;
      setDragPos({ x: isLinear ? gx : gx + 0.5, y: isLinear ? 1.5 : gy + 0.5 });
    };
    const onUp = () => {
      const finalPos = dragPosRef.current;
      setDragging(false);
      setDragPos(null);
      dragPosRef.current = null;
      if (finalPos && onDragEnd) onDragEnd(deviceKey, finalPos);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onUp);
    };
  }, [dragging, deviceKey, gridSize, onDragEnd]);

  if (isExpanded && !isEdit) return null;

  const displayX = dragging && dragPos ? dragPos.x * gridSize : cx;
  const displayY = dragging && dragPos ? dragPos.y * gridSize : cy;
  const dpillX = displayX - pillW / 2;
  const dpillY = displayY - pillH / 2;
  const isOn = light.state?.on;
  const transition = dragging ? "none" : "transform 0.15s, opacity 0.3s";

  // Build tooltip
  const bri = light.type === "hue"
    ? Math.round((light.state?.brightness || 0) / 254 * 100)
    : (light.state?.brightness ?? 0);
  const col = getInitialColor(light);
  const tipLines = [
    label,
    isOn ? "On" : "Off",
    `Brightness: ${bri}%`,
  ];
  if (col) tipLines.push(`Color: R${col.r} G${col.g} B${col.b}`);
  const tooltip = tipLines.join("\n");

  // Compact mode (linear layout): a numbered colored dot instead of a named
  // pill — names live in the legend below the strip so many devices fit on one
  // row. The number matches the legend entry.
  if (compact) {
    // Size the dot as a fraction of a grid cell so it renders at a constant,
    // readable on-screen size once the full-window editor scales cells up.
    // dotScale < 1 when the light shares its spot with others (v3.77.0).
    const cdotR = gridSize * 0.36 * dotScale;
    const numFont = gridSize * 0.36 * dotScale;
    const badgeR = gridSize * 0.2 * dotScale;
    // Identification color (distinct per legend entry), not the light's real
    // color — many lights share a color, which is useless for telling them apart.
    const fill = dotColor || color;
    return (
      <g style={{ cursor: isEdit ? "grab" : "pointer", transition, userSelect: "none", WebkitUserSelect: "none" }}
        transform={`translate(${displayX - cx},${displayY - cy})`}
        onMouseDown={startDrag} onTouchStart={startDrag}
        onDragStart={(e) => e.preventDefault()}
        onClick={(e) => { e.stopPropagation(); if (!didDragRef.current) onSelect(deviceKey, e.shiftKey || e.ctrlKey || e.metaKey); }}
      >
        <title>{tooltip}</title>
        <circle cx={cx} cy={cy} r={cdotR}
          fill={fill} opacity={isOn ? 1 : 0.5}
          stroke={isSelected ? "#a5b4fc" : "rgba(255,255,255,0.35)"}
          strokeWidth={isSelected ? 2.5 : 1.5}
        />
        {legendNum != null && (
          <text x={cx} y={cy} textAnchor="middle" dominantBaseline="central"
            fill="#fff" stroke="rgba(0,0,0,0.65)" strokeWidth={numFont * 0.25} paintOrder="stroke"
            fontSize={numFont} fontFamily="sans-serif" fontWeight="800" pointerEvents="none"
          >{legendNum}</text>
        )}
        {canExpand && (
          <g onClick={(e) => { e.stopPropagation(); onToggleSegments(deviceKey); }} style={{ cursor: "pointer" }}>
            <title>{isExpanded ? "Collapse to one light" : `Split into ${segCount} segments`}</title>
            <circle cx={cx + cdotR - badgeR * 0.3} cy={cy - cdotR + badgeR * 0.3} r={badgeR}
              fill={isExpanded ? "#6366f1" : "#334155"} stroke={isExpanded ? "#a5b4fc" : "#64748b"} strokeWidth={1} />
            <text x={cx + cdotR - badgeR * 0.3} y={cy - cdotR + badgeR * 0.3} textAnchor="middle" dominantBaseline="central"
              fill={isExpanded ? "#fff" : "#a5b4fc"} fontSize={badgeR * 1.1} fontFamily="sans-serif" fontWeight="bold" pointerEvents="none"
            >{isExpanded ? "−" : String(segCount)}</text>
          </g>
        )}
      </g>
    );
  }

  return (
    <g style={{ cursor: isEdit ? "grab" : "pointer", transition, userSelect: "none", WebkitUserSelect: "none" }}
      transform={`translate(${displayX - cx},${displayY - cy})`}
      onMouseDown={startDrag} onTouchStart={startDrag}
      onDragStart={(e) => e.preventDefault()}
      onClick={(e) => { e.stopPropagation(); if (!didDragRef.current) onSelect(deviceKey, e.shiftKey || e.ctrlKey || e.metaKey); }}
    >
      <title>{tooltip}</title>
      {/* Pill background */}
      <rect x={pillX} y={pillY} width={pillW} height={pillH} rx={pillH / 2}
        fill={isOn ? "rgba(30,41,59,0.92)" : "rgba(15,23,42,0.85)"}
        stroke={isSelected ? "#a5b4fc" : isOn ? "rgba(255,255,255,0.12)" : "rgba(255,255,255,0.06)"}
        strokeWidth={isSelected ? 2 : 1}
        style={{ filter: isOn ? `drop-shadow(0 0 6px ${color}40)` : "none" }}
      />
      {/* Color dot. If the device is in segment mode (server-known segment
          colors), render a striped multi-color dot instead of a single
          fill — otherwise the user sees a stale whole-device color that
          doesn't match what the panels actually show. */}
      {liveSegmentColors && Object.keys(liveSegmentColors).length > 1 ? (() => {
        const segs = Object.keys(liveSegmentColors).map(k => parseInt(k)).sort((a, b) => a - b);
        const cxDot = pillX + 16;
        const cyDot = cy;
        // Use stroked horizontal stripes clipped to a circle via clipPath.
        const stripeH = (dotR * 2) / segs.length;
        const clipId = `segdot-${deviceKey.replace(/[^a-z0-9]/gi, "_")}`;
        return (
          <g opacity={isOn ? 1 : 0.35}>
            <defs>
              <clipPath id={clipId}>
                <circle cx={cxDot} cy={cyDot} r={dotR} />
              </clipPath>
            </defs>
            <g clipPath={`url(#${clipId})`}>
              {segs.map((segIdx, i) => {
                const c = liveSegmentColors[segIdx];
                return (
                  <rect key={segIdx}
                    x={cxDot - dotR} y={cyDot - dotR + i * stripeH}
                    width={dotR * 2} height={stripeH + 0.5}
                    fill={`rgb(${c.r},${c.g},${c.b})`}
                  />
                );
              })}
            </g>
            <circle cx={cxDot} cy={cyDot} r={dotR} fill="none"
              stroke={isOn ? "rgba(255,255,255,0.4)" : "rgba(255,255,255,0.1)"}
              strokeWidth={1.5} />
          </g>
        );
      })() : (
        <circle cx={pillX + 16} cy={cy} r={dotR}
          fill={color}
          opacity={isOn ? 1 : 0.35}
          stroke={isOn ? "rgba(255,255,255,0.3)" : "rgba(255,255,255,0.1)"}
          strokeWidth={1.5}
          style={{ filter: isOn ? `drop-shadow(0 0 4px ${color})` : "none" }}
        />
      )}
      {/* Off indicator on dot */}
      {!isOn && !liveSegmentColors && (
        <text x={pillX + 16} y={cy + 4} textAnchor="middle"
          fill="#94a3b8" fontSize={8} fontFamily="sans-serif" fontWeight="bold" pointerEvents="none"
        >OFF</text>
      )}
      {/* Multi-line label text */}
      {lines.map((line, i) => (
        <text key={i} x={pillX + 30} y={pillY + 12 + i * lineHeight}
          fill={isOn ? "#e2e8f0" : "#64748b"} fontSize={10} fontFamily="sans-serif"
          fontWeight={i === 0 ? "600" : "400"} pointerEvents="none"
          dominantBaseline="middle"
        >{line}</text>
      ))}
      {/* Segment expand/collapse badge. Visible whenever the device
          supports segments. Tooltip clarifies what it does on hover. */}
      {canExpand && (
        <g onClick={(e) => { e.stopPropagation(); onToggleSegments(deviceKey); }} style={{ cursor: "pointer" }}>
          <title>{isExpanded ? "Collapse to one light" : `Split into ${segCount} segments`}</title>
          <circle cx={pillX + pillW - 4} cy={pillY + 4} r={8}
            fill={isExpanded ? "#6366f1" : "#334155"}
            stroke={isExpanded ? "#a5b4fc" : "#64748b"} strokeWidth={1} />
          <text x={pillX + pillW - 4} y={pillY + 8} textAnchor="middle"
            fill={isExpanded ? "#fff" : "#a5b4fc"} fontSize={9} fontFamily="sans-serif" fontWeight="bold" pointerEvents="none"
          >{isExpanded ? "−" : String(segCount)}</text>
        </g>
      )}
    </g>
  );
}

// Convert segment index to letter label: 0→A, 1→B, etc.
function segLetter(idx) { return String.fromCharCode(65 + idx); }

// Distinct identification color for legend entry i. The map/legend colors are
// NOT the lights' real colors (many lights share a color — two green spotlights,
// etc., which is useless for telling them apart). Each entry (every device AND
// every segment) gets its own color from a curated max-contrast palette so
// neighbours are unmistakably different and the dot always matches its legend
// row. Ordered so consecutive entries jump across the wheel; all are dark
// enough for white number text. Cycles past its length (rare, and repeats land
// far apart on the strip).
const DISTINCT_COLORS = [
  "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#008d8d",
  "#f032e6", "#9a6324", "#808000", "#000075", "#d2691e", "#2e8b57",
  "#8b0000", "#483d8b", "#b8860b", "#005f73",
];
function distinctColor(i) { return DISTINCT_COLORS[((i % DISTINCT_COLORS.length) + DISTINCT_COLORS.length) % DISTINCT_COLORS.length]; }

// A line is an *ordering* — arbitrary gaps between devices (e.g. x=1,12,33,50
// over a length-52 strip) just make the map span far wider than the screen so
// most dots fall off the edge. Compact every entry (a placed device, or each
// segment of an expanded device) to consecutive positions 0,1,2… by their
// current left-to-right order, and shrink the boundary to match. Returns a new
// layout, or null when already compact (so it doesn't loop).
function compactLinearLayout(layout) {
  if (!layout || layout.mode !== "linear") return null;
  const devices = layout.devices || {};
  const segments = layout.segments || {};
  const entries = [];
  Object.entries(devices).forEach(([key, pos]) => {
    const seg = segments[key];
    if (seg?.expanded && seg.positions) {
      Object.entries(seg.positions).forEach(([si, sp]) => entries.push({ kind: "seg", key, si, x: sp.x }));
    } else {
      entries.push({ kind: "device", key, x: pos.x });
    }
  });
  if (entries.length === 0) return null;
  const xs = entries.map(e => e.x);
  // Compact target: positions 1..N (start at 1 so the first dot isn't clipped
  // at the left edge, which sits at x=0).
  const alreadyCompact = Math.min(...xs) === 1 && Math.max(...xs) === entries.length
    && new Set(xs).size === entries.length;
  if (alreadyCompact) return null;
  entries.sort((a, b) => a.x - b.x);
  const newDevices = { ...devices };
  const newSegments = { ...segments };
  entries.forEach((e, i) => {
    const x = i + 1;
    if (e.kind === "device") {
      newDevices[e.key] = { ...devices[e.key], x, y: 0 };
    } else {
      const seg = newSegments[e.key];
      newSegments[e.key] = { ...seg, positions: { ...seg.positions, [e.si]: { ...seg.positions[e.si], x, y: 0 } } };
    }
  });
  return {
    ...layout,
    devices: newDevices,
    segments: newSegments,
    boundary: { ...(layout.boundary || {}), type: "line", length: Math.max(entries.length + 2, 6) },
  };
}

// Floor-plan fit-to-content: crop wasted outer space. A 2D layout often sits in
// a corner of an over-large grid (or with big margins), so the map is huge and
// the legend gets pushed off-screen. Shift ALL content (devices, segments,
// furniture) so its bounding box starts one cell from the origin, and shrink the
// boundary to the content extent + a couple cells of drag room. This is a rigid
// translate — it does NOT collapse the gaps between devices, so it preserves the
// user's arrangement and leaves the open grid intact to drag into (packing would
// fight placement and re-collapse on every reopen). Returns a new layout, or
// null when already fit (so it doesn't loop).
function fitFloorPlanLayout(layout) {
  if (!layout || layout.mode === "linear") return null;
  const devices = layout.devices || {};
  const segments = layout.segments || {};
  const furniture = layout.furniture || [];
  const MARGIN = 1;      // shift the top-left of content this far from the origin
  const PAD = 3;         // extra empty cells beyond the content for drag room

  const pts = [];
  Object.entries(devices).forEach(([key, pos]) => {
    const seg = segments[key];
    if (seg?.expanded && seg.positions) Object.values(seg.positions).forEach(sp => pts.push([sp.x, sp.y]));
    else pts.push([pos.x, pos.y]);
  });
  furniture.forEach(f => { pts.push([f.x, f.y]); pts.push([f.x + (f.w || 1), f.y + (f.h || 1)]); });
  if (pts.length === 0) return null;

  const minX = Math.min(...pts.map(p => p[0]));
  const minY = Math.min(...pts.map(p => p[1]));
  const maxX = Math.max(...pts.map(p => p[0]));
  const maxY = Math.max(...pts.map(p => p[1]));
  const dx = MARGIN - Math.floor(minX);
  const dy = MARGIN - Math.floor(minY);
  const width = Math.max(Math.ceil(maxX - minX) + MARGIN + PAD, 8);
  const height = Math.max(Math.ceil(maxY - minY) + MARGIN + PAD, 8);

  const curW = layout.boundary?.width, curH = layout.boundary?.height;
  if (dx === 0 && dy === 0 && curW === width && curH === height) return null; // already fit

  const shift = (p) => ({ ...p, x: p.x + dx, y: p.y + dy });
  const newDevices = {};
  Object.entries(devices).forEach(([key, pos]) => { newDevices[key] = shift(pos); });
  const newSegments = {};
  Object.entries(segments).forEach(([key, seg]) => {
    if (seg?.expanded && seg.positions) {
      const np = {};
      Object.entries(seg.positions).forEach(([si, sp]) => { np[si] = shift(sp); });
      newSegments[key] = { ...seg, positions: np };
    } else {
      newSegments[key] = seg;
    }
  });
  const newFurniture = furniture.map(f => ({ ...f, x: f.x + dx, y: f.y + dy }));

  return {
    ...layout,
    devices: newDevices,
    segments: newSegments,
    furniture: newFurniture,
    boundary: { ...(layout.boundary || {}), width, height },
  };
}

function SegmentNode({ deviceKey, segIndex, pos, gridSize, light, nicknames, packLabel, colorOverride, isEdit, isSelected, onSelect, onDragEnd, onGrab, compact, legendNum, dotColor, isLinear }) {
  const [dragging, setDragging] = useState(false);
  const [dragPos, setDragPos] = useState(null);
  const dragPosRef = useRef(null);
  const didDragRef = useRef(false);
  const svgRef = useRef(null);
  const segDimFactor = colorOverride && colorOverride.brightness !== undefined ? colorOverride.brightness / 100 : 1;
  const color = colorOverride
    ? `rgb(${Math.round(colorOverride.r * segDimFactor)},${Math.round(colorOverride.g * segDimFactor)},${Math.round(colorOverride.b * segDimFactor)})`
    : getDeviceColor(light);
  const cx = pos.x * gridSize;
  const cy = pos.y * gridSize;

  // Pillbox dimensions — width tracks actual text content (dashed border = sub-device)
  const dotR = 6;
  const letter = segLetter(segIndex);
  const parentName = getDeviceLabel(light, nicknames);
  const shortName = (parentName.split(" ")[0] || "Seg").substring(0, 8);
  const subLabel = packLabel ? `${packLabel} seg ${letter}` : `seg ${letter}`;
  // Estimate text width: shortName at ~5.4px/char (font-9), subLabel at ~4.5px/char (font-7.5)
  const estimatedTextW = Math.max(shortName.length * 5.4, subLabel.length * 4.5);
  const pillW = Math.max(68, Math.ceil(24 + estimatedTextW + 8));
  const pillH = 26;
  const pillX = cx - pillW / 2;
  const pillY = cy - pillH / 2;

  const startDrag = (e) => {
    if (!isEdit) return;
    e.stopPropagation();
    didDragRef.current = false;
    setDragging(true);
    svgRef.current = e.currentTarget.closest("svg");
    if (onGrab) onGrab(deviceKey);
  };

  useEffect(() => {
    if (!dragging) return;
    const svg = svgRef.current;
    if (!svg) return;
    const onMove = (e) => {
      e.preventDefault();
      const pt = svg.createSVGPoint();
      const src = e.touches ? e.touches[0] : e;
      pt.x = src.clientX; pt.y = src.clientY;
      const svgP = pt.matrixTransform(svg.getScreenCTM().inverse());
      // Cell centers are at (cell+0.5)*gridSize in floor plan (see DeviceNode).
      const gx = isLinear ? Math.round(svgP.x / gridSize) : Math.round(svgP.x / gridSize - 0.5);
      const gy = isLinear ? 0 : Math.round(svgP.y / gridSize - 0.5);
      dragPosRef.current = { x: gx, y: gy };
      didDragRef.current = true;
      setDragPos({ x: isLinear ? gx : gx + 0.5, y: isLinear ? 1.5 : gy + 0.5 });
    };
    const onUp = () => {
      const finalPos = dragPosRef.current;
      setDragging(false);
      setDragPos(null);
      dragPosRef.current = null;
      if (finalPos && onDragEnd) onDragEnd(deviceKey, segIndex, finalPos);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onUp);
    return () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onUp);
    };
  }, [dragging, deviceKey, segIndex, gridSize, onDragEnd]);

  const dx = dragging && dragPos ? dragPos.x * gridSize : cx;
  const dy = dragging && dragPos ? dragPos.y * gridSize : cy;
  const isOn = light.state?.on;
  const transition = dragging ? "none" : "transform 0.15s, opacity 0.3s";

  // Contrast text color against the color dot
  const luminance = (parseInt(color.slice(1, 3), 16) * 0.299 + parseInt(color.slice(3, 5), 16) * 0.587 + parseInt(color.slice(5, 7), 16) * 0.114) / 255;
  const textColor = luminance > 0.55 ? "#1e293b" : "#f8fafc";

  // Compact mode: numbered dashed dot; name lives in the legend.
  if (compact) {
    const cdotR = gridSize * 0.32;
    const numFont = gridSize * 0.34;
    return (
      <g style={{ cursor: isEdit ? "grab" : "pointer", transform: `translate(${dx - cx}px, ${dy - cy}px)`, transition }}
        onMouseDown={startDrag} onTouchStart={startDrag}
        onClick={(e) => { e.stopPropagation(); if (!didDragRef.current) onSelect(deviceKey, segIndex); }}
      >
        <title>{`${parentName}${packLabel ? " " + packLabel : ""} — Segment ${letter}`}</title>
        <circle cx={cx} cy={cy} r={cdotR}
          fill={dotColor || color} opacity={isOn ? 1 : 0.5}
          stroke={isSelected ? "#a5b4fc" : "rgba(255,255,255,0.35)"} strokeWidth={isSelected ? 2.5 : 1.5}
          strokeDasharray="3,2"
        />
        {legendNum != null && (
          <text x={cx} y={cy} textAnchor="middle" dominantBaseline="central"
            fill="#fff" stroke="rgba(0,0,0,0.65)" strokeWidth={numFont * 0.25} paintOrder="stroke"
            fontSize={numFont} fontFamily="sans-serif" fontWeight="800" pointerEvents="none"
          >{legendNum}</text>
        )}
      </g>
    );
  }

  return (
    <g style={{ cursor: isEdit ? "grab" : "pointer", transform: `translate(${dx - cx}px, ${dy - cy}px)`, transition }}
      onMouseDown={startDrag} onTouchStart={startDrag}
      onClick={(e) => { e.stopPropagation(); if (!didDragRef.current) onSelect(deviceKey, segIndex); }}
    >
      <title>{(() => {
        const segBri = light.type === "hue"
          ? Math.round((light.state?.brightness || 0) / 254 * 100)
          : (light.state?.brightness ?? 0);
        const segCol = colorOverride || getInitialColor(light);
        const lines = [`${parentName}${packLabel ? " " + packLabel : ""} — Segment ${letter}`, isOn ? "On" : "Off", `Brightness: ${segBri}%`];
        if (segCol) lines.push(`Color: R${segCol.r} G${segCol.g} B${segCol.b}`);
        return lines.join("\n");
      })()}</title>
      {/* Pillbox background */}
      <rect x={pillX} y={pillY} width={pillW} height={pillH} rx={pillH / 2}
        fill="#1e293b"
        opacity={isOn ? 1 : 0.5}
        stroke={isSelected ? "#a5b4fc" : "#475569"}
        strokeWidth={isSelected ? 2 : 1}
        strokeDasharray="4,2"
      />
      {/* Color dot */}
      <circle cx={pillX + dotR + 5} cy={cy} r={dotR}
        fill={color}
        opacity={isOn ? 1 : 0.4}
        style={{ filter: isOn ? `drop-shadow(0 0 3px ${color})` : "none" }}
      />
      {/* Segment letter badge inside dot */}
      <text x={pillX + dotR + 5} y={cy + 3.5} textAnchor="middle"
        fill={textColor} fontSize={7} fontFamily="sans-serif" fontWeight="800"
        pointerEvents="none"
      >{letter}</text>
      {/* Short parent name */}
      <text x={pillX + dotR * 2 + 12} y={cy - 2} textAnchor="start"
        fill={isOn ? "#e2e8f0" : "#64748b"} fontSize={9} fontFamily="sans-serif" fontWeight="600"
        pointerEvents="none"
      >{shortName}</text>
      {/* "Seg X" sub-label with pack indicator */}
      <text x={pillX + dotR * 2 + 12} y={cy + 9} textAnchor="start"
        fill="#64748b" fontSize={7.5} fontFamily="sans-serif"
        pointerEvents="none"
      >{subLabel}</text>
    </g>
  );
}

function RoomMap({ roomName, hueLights, goveeDevices, aidotLights = [], onControlHue, onControlGovee, favorites, onFavoritesChange, nicknames, onNicknameChange, segmentInfo, segmentState, roomLayouts, onLayoutChange, appliedColors, fixtures, onFixtureUpsert, onFixtureDelete }) {
  const isMobile = useIsMobile();
  const [layout, setLayout] = useState(null);
  const [isEdit, setIsEdit] = useState(false);
  // The layout map opens in a full-window overlay (all devices, view + edit)
  // so it isn't crushed into the ~416px controls drawer. Collapsed, the drawer
  // shows a readable numbered legend + an "Open" launcher instead.
  const [expanded, setExpanded] = useState(false);
  // Frozen numbering order (array of legend keys). Numbers/colors are assigned by
  // index into this list and captured when the editor OPENS, so dragging/reordering
  // dots doesn't renumber them under you. Devices added while open get appended
  // numbers; reopening the editor re-freezes fresh. null → not yet frozen (render
  // falls back to the live spatial order). See the [expanded] effect below.
  const [numberOrder, setNumberOrder] = useState(null);
  const spatialOrderRef = useRef([]);
  // selectedDeviceKeys is the multi-select set of placed device keys (edit
  // mode allows shift/ctrl-click to add). The single-device action bar uses
  // selectedDeviceKeys[0] when length === 1.
  const [selectedDeviceKeys, setSelectedDeviceKeys] = useState([]);
  const [placingDevice, setPlacingDevice] = useState(null);
  // Furniture / landmarks
  const [selectedFurniture, setSelectedFurniture] = useState(null);
  const [placingFurniture, setPlacingFurniture] = useState(null); // furniture type string
  const [hoverGrid, setHoverGrid] = useState(null); // {x, y} grid pos for furniture ghost
  const [editingLandmark, setEditingLandmark] = useState(null); // index
  const [placingLandmark, setPlacingLandmark] = useState(false);
  // Scene presets
  const [presets, setPresets] = useState([]);
  const [presetName, setPresetName] = useState("");
  const [showPresetSave, setShowPresetSave] = useState(false);
  // Per-segment color overrides (keyed "govee:ip:segN") — set by Identify or ColorMode Apply
  const [segmentColorOverrides, setSegmentColorOverrides] = useState({});
  // Per-device color overrides (keyed by deviceKey) — set by Identify or ColorMode Apply
  const [deviceColorOverrides, setDeviceColorOverrides] = useState({});
  // Whether Identify has been run (drives button highlight)
  const [identifyActive, setIdentifyActive] = useState(false);

  // When ColorMode's Apply is pressed, update map dot colors and clear Identify highlight
  useEffect(() => {
    if (!appliedColors) return;
    const newSegOverrides = {};
    const newDevOverrides = {};
    Object.entries(appliedColors).forEach(([key, color]) => {
      if (/^govee:.+:seg\d+$/.test(key)) {
        newSegOverrides[key] = color;
      } else {
        newDevOverrides[key] = color;
      }
    });
    setSegmentColorOverrides(newSegOverrides);
    setDeviceColorOverrides(newDevOverrides);
    setIdentifyActive(false);
  }, [appliedColors]);

  // Flash on tap (v3.80.0): touching a dot in Edit mode blinks the real light once,
  // so you know which one you're holding. A phone fires touchstart AND an emulated
  // mousedown for one tap, hence the per-light quiet time. On again each time the
  // map is opened; it's for the evening someone is asleep, not a saved setting.
  const [flashOnTap, setFlashOnTap] = useState(true);
  const [flashNote, setFlashNote] = useState(null);
  const lastFlashRef = useRef({});
  const flashOnGrab = (key) => {
    const light = lightMap[key];
    if (!flashOnTap || !isEdit || !light) return;
    const now = Date.now();
    if (now - (lastFlashRef.current[key] || 0) < 1500) return;
    lastFlashRef.current[key] = now;
    setFlashNote(null);
    const target = light.type === "hue" ? { light_id: String(light.id) }
      : light.type === "aidot" ? { aidot: light.slug }
      : { ip: light.ip, mac: light.mac };
    api("/identify", { method: "POST", body: JSON.stringify({ ...target, quick: true }) })
      .then(r => {
        if (r?.success === false) setFlashNote(`${getDeviceLabel(light, nicknames)} didn't flash: ${r.reason}`);
      })
      .catch(e => console.warn("[RoomMap] Flash failed:", key, e));
  };

  const allLights = [
    ...hueLights.map(l => ({ ...l, _controlFn: onControlHue })),
    ...goveeDevices.map(d => ({ ...d, _controlFn: onControlGovee })),
    // AiDot lights (v3.77.0) are placed like any light; they carry their own
    // _controlFn and capabilities from RoomSection. No segments.
    ...aidotLights,
  ];

  const lightMap = {};
  allLights.forEach(l => {
    const key = deviceKey(l);
    lightMap[key] = l;
  });

  // Compute pack/disambiguation labels for segment pills
  // e.g. "(2pk)", "(4pk)", or "(2pk) #1"/"(2pk) #2" when two devices share a name+count
  const devicePackLabel = {};
  if (layout) {
    const layoutDevices = layout.devices || {};
    const deviceInfo = {};
    Object.keys(layoutDevices).forEach(key => {
      const light = lightMap[key];
      if (!light) return;
      const sku = light.sku;
      const segInfo = sku && segmentInfo?.sku_table?.[sku];
      const configuredCount = light.ip && segmentInfo?.configured_counts?.[goveeSlug(light)];
      const count = configuredCount || segInfo?.count || 0;
      deviceInfo[key] = { baseLabel: getDeviceLabel(light, nicknames), count };
    });
    const comboCount = {};
    Object.values(deviceInfo).forEach(({ baseLabel, count }) => {
      if (count === 0) return;
      const combo = `${baseLabel}|${count}`;
      comboCount[combo] = (comboCount[combo] || 0) + 1;
    });
    const comboIdx = {};
    Object.entries(deviceInfo).forEach(([key, { baseLabel, count }]) => {
      if (count === 0) { devicePackLabel[key] = ""; return; }
      const combo = `${baseLabel}|${count}`;
      const packStr = `(${count}pk)`;
      if (comboCount[combo] > 1) {
        if (!comboIdx[combo]) comboIdx[combo] = 1;
        devicePackLabel[key] = `${packStr} #${comboIdx[combo]++}`;
      } else {
        devicePackLabel[key] = packStr;
      }
    });
  }

  // Initialize layout
  useEffect(() => {
    const existing = roomLayouts?.[roomName];
    if (existing) {
      setLayout(existing);
    } else {
      const mode = "2d";
      const count = allLights.length;
      // Default to a generous room size so icons don't crowd each other
      const cols = Math.max(16, Math.ceil(Math.sqrt(count)) * 4 + 4);
      const rows = Math.max(12, Math.ceil(Math.sqrt(count)) * 3 + 4);
      const boundary = { type: "rectangle", width: cols, height: rows };
      const devices = autoPlaceDevices(allLights, boundary, mode);
      const newLayout = { grid_size: 40, mode, boundary, devices, segments: {}, furniture: [], landmarks: [] };
      setLayout(newLayout);
      // Auto-save the initial layout
      saveLayout(newLayout);
    }
  }, [roomName]);


  // Auto-save: debounce layout changes to backend
  const saveTimerRef = useRef(null);
  const saveLayout = useCallback(async (layoutToSave) => {
    if (!layoutToSave) return;
    try {
      await api("/room-layouts", {
        method: "POST",
        body: JSON.stringify({ room_name: roomName, ...layoutToSave }),
      });
      if (onLayoutChange) onLayoutChange(roomName, layoutToSave);
    } catch (e) {
      console.error("Failed to save layout:", e);
    }
  }, [roomName, onLayoutChange]);

  const updateLayout = (updater) => {
    setLayout(prev => {
      const next = typeof updater === "function" ? updater(prev) : updater;
      // Debounced auto-save
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      saveTimerRef.current = setTimeout(() => { saveTimerRef.current = null; saveLayout(next); }, 600);
      return next;
    });
  };

  // Another browser saved this room's layout (v3.51.4). The map read its layout
  // once, when it mounted, so a second open session kept the old one — and its next
  // auto-save wrote it back over the newer layout. Adopt a layout that arrives from
  // the server, unless a local edit is still waiting to save: then ours is newer.
  const incomingLayout = roomLayouts?.[roomName];
  useEffect(() => {
    if (!incomingLayout || !layout || saveTimerRef.current) return;
    if (JSON.stringify(incomingLayout) === JSON.stringify(layout)) return;
    setLayout(incomingLayout);
  }, [incomingLayout]);

  // On opening the editor, fit the layout to its content so the map isn't huge
  // and sparse: a line compacts to consecutive positions; a floor plan crops
  // empty margins and shifts to the origin. No-op if already fit, so it doesn't
  // loop or fight the user's drags.
  useEffect(() => {
    if (!expanded) return;
    const fixed = layout?.mode === "linear" ? compactLinearLayout(layout) : fitFloorPlanLayout(layout);
    if (fixed) updateLayout(() => fixed);
  }, [expanded, layout?.mode]);

  // Freeze the numbering order when the editor opens. Order-preserving compaction
  // (above) means the captured key order is stable whether we read it before or
  // after the fit, so we snapshot the current spatial order. Reopening re-freezes.
  useEffect(() => {
    if (expanded) setNumberOrder(spatialOrderRef.current);
  }, [expanded, layout?.mode]);

  // ─── Furniture / landmark logic ────────────────────────────────────────
  const addFurniture = (type, x, y) => {
    const def = FURNITURE_TYPES[type] || FURNITURE_TYPES.label;
    const item = { id: nextFurnitureId(), type, label: def.label, x, y, w: def.w, h: def.h, rotation: 0 };
    updateLayout(prev => ({
      ...prev,
      furniture: [...(prev.furniture || []), item],
    }));
  };

  const moveFurniture = (id, pos) => {
    updateLayout(prev => ({
      ...prev,
      furniture: (prev.furniture || []).map(f => f.id === id ? { ...f, x: pos.x, y: pos.y } : f),
    }));
  };

  const rotateFurniture = (id) => {
    updateLayout(prev => ({
      ...prev,
      furniture: (prev.furniture || []).map(f => f.id === id ? { ...f, rotation: ((f.rotation || 0) + 90) % 360 } : f),
    }));
  };

  const resizeFurniture = (id, size) => {
    updateLayout(prev => ({
      ...prev,
      furniture: (prev.furniture || []).map(f => f.id === id ? { ...f, w: size.w, h: size.h } : f),
    }));
  };

  const deleteFurniture = (id) => {
    updateLayout(prev => ({
      ...prev,
      furniture: (prev.furniture || []).filter(f => f.id !== id),
    }));
    setSelectedFurniture(null);
  };

  const renameFurniture = (id, newLabel) => {
    updateLayout(prev => ({
      ...prev,
      furniture: (prev.furniture || []).map(f => f.id === id ? { ...f, label: newLabel } : f),
    }));
  };

  const addLandmark = (x, label) => {
    updateLayout(prev => ({
      ...prev,
      landmarks: [...(prev.landmarks || []), { x, label }],
    }));
  };

  const moveLandmark = (index, newX) => {
    updateLayout(prev => ({
      ...prev,
      landmarks: (prev.landmarks || []).map((lm, i) => i === index ? { ...lm, x: newX } : lm),
    }));
  };

  const deleteLandmark = (index) => {
    updateLayout(prev => ({
      ...prev,
      landmarks: (prev.landmarks || []).filter((_, i) => i !== index),
    }));
    setEditingLandmark(null);
  };

  const renameLandmark = (index, newLabel) => {
    updateLayout(prev => ({
      ...prev,
      landmarks: (prev.landmarks || []).map((lm, i) => i === index ? { ...lm, label: newLabel } : lm),
    }));
  };


  // ─── Scene preset logic ────────────────────────────────────────────────
  // Load presets from config on mount
  useEffect(() => {
    api("/room-presets/" + encodeURIComponent(roomName))
      .then(data => setPresets(data.presets || []))
      .catch(() => setPresets([]));
  }, [roomName]);

  const captureCurrentState = () => {
    const snapshot = {};
    allLights.forEach(light => {
      const key = deviceKey(light);
      snapshot[key] = {
        on: light.state?.on || false,
        brightness: light.state?.brightness || 0,
        color: light.state?.color || getInitialColor(light) || null,
      };
    });
    return snapshot;
  };

  const savePreset = async (name) => {
    const snapshot = captureCurrentState();
    const newPreset = { name, snapshot, created: Date.now() };
    const updated = [...presets, newPreset];
    setPresets(updated);
    try {
      await api("/room-presets", {
        method: "POST",
        body: JSON.stringify({ room_name: roomName, presets: updated }),
      });
    } catch (e) {
      console.error("Failed to save preset:", e);
    }
  };

  const applyPreset = (preset) => {
    let goveeDelay = 0;
    Object.entries(preset.snapshot).forEach(([key, state]) => {
      const light = lightMap[key];
      if (!light) return;
      const cmd = {};
      if (state.on !== undefined) cmd.on = state.on;
      if (state.brightness !== undefined) {
        cmd.brightness = state.brightness;
      }
      if (state.color) {
        cmd.r = state.color.r;
        cmd.g = state.color.g;
        cmd.b = state.color.b;
      }
      if (light.type === "govee") {
        setTimeout(() => light._controlFn(light, cmd), goveeDelay);
        goveeDelay += 150;
      } else {
        light._controlFn(light, cmd);
      }
    });
  };

  // ─── Identify mode: assign each light/segment a unique color vs its neighbors ──
  const handleIdentify = () => {
    // Binary RGB palette — corners of the RGB cube, maximally distinct
    // Ordered so first 3 (primaries) and next 3 (secondaries) are assigned before white
    const palette = [
      { r: 255, g: 0,   b: 0   }, // red
      { r: 0,   g: 255, b: 0   }, // green
      { r: 0,   g: 0,   b: 255 }, // blue
      { r: 255, g: 255, b: 0   }, // yellow
      { r: 0,   g: 255, b: 255 }, // cyan
      { r: 255, g: 0,   b: 255 }, // magenta
      { r: 255, g: 255, b: 255 }, // white
    ];
    // Build flat list of all placed items (lights + expanded segments)
    const items = [];
    Object.entries(devices).forEach(([key, pos]) => {
      const light = lightMap[key];
      if (!light?.capabilities?.has_color) return;
      const segData = segments[key];
      if (segData?.expanded && segData.positions) {
        Object.entries(segData.positions).forEach(([si, sp]) => {
          items.push({ key: `${key}:seg${si}`, x: sp.x, y: sp.y, parentKey: key, segIndex: parseInt(si), light });
        });
      } else {
        items.push({ key, x: pos.x, y: pos.y, light });
      }
    });

    // Sort spatially so colors run left-to-right (linear) or row-major (2D)
    items.sort((a, b) => a.x !== b.x ? a.x - b.x : a.y - b.y);

    // Apply colors — collect overrides for immediate UI update
    const newSegOverrides = {};
    const newDevOverrides = {};
    let goveeDelay = 0;
    let segDelay = 0;
    items.forEach((item, i) => {
      const c = palette[i % palette.length];
      if (!c) return;
      if (item.segIndex !== undefined) {
        // Segment — use V2 API; also update local override so dot reflects the color
        newSegOverrides[item.key] = c;
        const cmd = { ip: item.light.ip, sku: item.light.sku, device_mac: item.light.mac, segment_idx: item.segIndex, r: c.r, g: c.g, b: c.b, brightness: 100 };
        setTimeout(() => {
          api("/govee/segment-control", { method: "POST", body: JSON.stringify(cmd), headers: { "Content-Type": "application/json" } })
            .catch(e => console.warn("[Identify] Segment control failed:", item.key, e));
        }, segDelay);
        segDelay += 1500;
      } else {
        // Whole device — update override so dot reflects the color immediately
        newDevOverrides[item.key] = c;
        const bri = item.light.type === "hue" ? Math.round(254) : 100;
        const cmd = { on: true, r: c.r, g: c.g, b: c.b, brightness: bri };
        if (item.light.type === "govee") {
          setTimeout(() => item.light._controlFn(item.light, cmd), goveeDelay);
          goveeDelay += 150;
        } else {
          item.light._controlFn(item.light, cmd);
        }
      }
    });
    if (Object.keys(newSegOverrides).length > 0) {
      setSegmentColorOverrides(prev => ({ ...prev, ...newSegOverrides }));
    }
    if (Object.keys(newDevOverrides).length > 0) {
      setDeviceColorOverrides(prev => ({ ...prev, ...newDevOverrides }));
    }
    setIdentifyActive(true);
  };

  const deletePreset = async (index) => {
    const updated = presets.filter((_, i) => i !== index);
    setPresets(updated);
    try {
      await api("/room-presets", {
        method: "POST",
        body: JSON.stringify({ room_name: roomName, presets: updated }),
      });
    } catch (e) {
      console.error("Failed to delete preset:", e);
    }
  };

  if (!layout) return null;

  const { grid_size: gridSize, mode, boundary, devices, segments } = layout;
  const isLinear = mode === "linear";
  const bw = isLinear ? (boundary.length || 20) : (boundary.width || 12);
  const bh = isLinear ? 3 : (boundary.height || 10);
  const svgW = (bw + 1) * gridSize;
  const svgH = (bh + 1) * gridSize;

  // Full-screen editor: on a phone the inline fit-to-width map shrinks every
  // node to an untappable size. When editing on mobile we pop the whole editor
  // into a fixed full-screen overlay and render the SVG at a fixed on-screen
  // cell size (FS_CELL px per grid unit) inside a pan/scroll area, so device
  // pills are big enough to drag. The viewBox stays in user units, so all the
  // getScreenCTM()-based click/drag math is unaffected by the display scale.
  const fullScreen = expanded;
  const FS_CELL = 66; // on-screen px per grid cell in the full-window editor
  const fsScale = FS_CELL / gridSize;

  // Placed & unplaced device keys
  const placedKeys = new Set(Object.keys(devices));
  const allKeys = allLights.map(l => deviceKey(l));
  const unplacedKeys = allKeys.filter(k => !placedKeys.has(k));

  // Handle grid click (for placing devices)
  const svgCoordsFromEvent = (e) => {
    const svg = e.currentTarget.closest ? e.currentTarget.closest("svg") || e.currentTarget : e.currentTarget;
    const pt = svg.createSVGPoint();
    pt.x = e.clientX; pt.y = e.clientY;
    return pt.matrixTransform(svg.getScreenCTM().inverse());
  };

  const handleSvgClick = (e) => {
    const svgP = svgCoordsFromEvent(e);
    const gx = Math.round(svgP.x / gridSize);
    const gy = isLinear ? 0 : Math.round(svgP.y / gridSize);
    if (placingDevice) {
      // A floor-plan device renders at its cell's CENTER, so the tapped cell is
      // round(p / grid - 0.5) — the rule dragging already uses (v2.19.5). Plain
      // round() put a tap in a cell's right or bottom half one cell over
      // (v3.51.6). A line has no offset.
      const cx = isLinear ? gx : Math.round(svgP.x / gridSize - 0.5);
      const cy = isLinear ? 0 : Math.round(svgP.y / gridSize - 0.5);
      updateLayout(prev => ({
        ...prev,
        devices: { ...prev.devices, [placingDevice]: { x: cx, y: cy } },
      }));
      setPlacingDevice(null);
    } else if (placingFurniture) {
      addFurniture(placingFurniture, gx, gy);
      setPlacingFurniture(null);
      setHoverGrid(null);
    } else if (placingLandmark) {
      const label = prompt("Landmark label:");
      if (label && label.trim()) {
        addLandmark(gx, label.trim());
      }
      setPlacingLandmark(false);
    } else {
      setSelectedDeviceKeys([]);
      setSelectedFurniture(null);
    }
  };

  const handleDragEnd = (deviceKey, newPos) => {
    const finalPos = isLinear ? { x: newPos.x, y: 0 } : newPos;
    updateLayout(prev => ({
      ...prev,
      devices: { ...prev.devices, [deviceKey]: finalPos },
    }));
  };

  const handleSegDragEnd = (deviceKey, segIndex, newPos) => {
    const finalPos = isLinear ? { x: newPos.x, y: 0 } : newPos;
    updateLayout(prev => ({
      ...prev,
      segments: {
        ...prev.segments,
        [deviceKey]: {
          ...prev.segments[deviceKey],
          positions: { ...prev.segments[deviceKey].positions, [String(segIndex)]: finalPos },
        },
      },
    }));
  };

  const handleToggleSegments = (deviceKey) => {
    updateLayout(prev => {
      const seg = prev.segments[deviceKey];
      if (seg?.expanded) {
        return { ...prev, segments: { ...prev.segments, [deviceKey]: { ...seg, expanded: false } } };
      }
      // Expand: auto-place segments
      const light = lightMap[deviceKey];
      const sku = light?.sku;
      const segInfo = sku && segmentInfo?.sku_table?.[sku];
      const configuredCount = light?.ip && segmentInfo?.configured_counts?.[goveeSlug(light)];
      const count = configuredCount || segInfo?.count || 0;
      if (count === 0) return prev;
      const devicePos = prev.devices[deviceKey];
      if (!devicePos) return prev;
      const occupied = new Set();
      Object.values(prev.devices).forEach(p => occupied.add(`${p.x},${p.y}`));
      Object.values(prev.segments).forEach(s => {
        if (s.expanded && s.positions) Object.values(s.positions).forEach(p => occupied.add(`${p.x},${p.y}`));
      });
      const positions = seg?.positions || autoPlaceSegments(devicePos, count, occupied, prev.mode === "linear");
      return { ...prev, segments: { ...prev.segments, [deviceKey]: { expanded: true, positions } } };
    });
  };

  const removeDevice = (deviceKey) => {
    updateLayout(prev => {
      const newDevices = { ...prev.devices };
      delete newDevices[deviceKey];
      const newSegments = { ...prev.segments };
      delete newSegments[deviceKey];
      return { ...prev, devices: newDevices, segments: newSegments };
    });
    setSelectedDeviceKeys(prev => prev.filter(k => k !== deviceKey));
  };

  // ─── Fixture selection handler ─────────────────────────────────────────
  // Click without modifier → single selection. Shift/Ctrl/Cmd-click in edit
  // mode → toggle the device in the multi-select set.
  const handleDeviceSelect = (deviceKey, additive) => {
    if (additive && isEdit) {
      setSelectedDeviceKeys(prev => prev.includes(deviceKey)
        ? prev.filter(k => k !== deviceKey)
        : [...prev, deviceKey]);
    } else {
      setSelectedDeviceKeys([deviceKey]);
    }
  };

  // Single-selection convenience (matches old `selectedDevice` for the
  // single-device action bar in non-edit mode).
  const selectedDevice = selectedDeviceKeys.length === 1 ? selectedDeviceKeys[0] : null;

  const toggleMode = () => {
    updateLayout(prev => {
      const newMode = prev.mode === "linear" ? "2d" : "linear";
      // Save current mode's state before switching
      const savedKey = prev.mode === "linear" ? "saved_linear" : "saved_2d";
      const saved = { ...prev, [savedKey]: undefined }; // current state to save
      const restoreKey = newMode === "linear" ? "saved_linear" : "saved_2d";
      const restored = prev[restoreKey];

      if (restored) {
        // Restore previously saved layout for this mode
        return { ...restored, mode: newMode, [savedKey]: { boundary: prev.boundary, devices: prev.devices, segments: prev.segments, furniture: prev.furniture, landmarks: prev.landmarks }, [restoreKey]: restored[restoreKey] };
      }

      // No saved state — create fresh layout for the new mode
      const deviceCount = Object.keys(prev.devices).length;
      const newBoundary = newMode === "linear"
        ? { type: "line", length: Math.max(30, deviceCount * 8) }
        : { type: "rectangle", width: Math.max(16, 20), height: Math.max(12, 16) };
      const newDevices = autoPlaceDevices(allLights, newBoundary, newMode);
      return {
        ...prev, mode: newMode, boundary: newBoundary, devices: newDevices,
        segments: {}, furniture: newMode === "2d" ? [] : prev.furniture, landmarks: newMode === "linear" ? [] : prev.landmarks,
        [savedKey]: { boundary: prev.boundary, devices: prev.devices, segments: prev.segments, furniture: prev.furniture, landmarks: prev.landmarks },
      };
    });
  };

  // Resize handlers — clamp devices to stay within new boundary
  const adjustSize = (dim, delta) => {
    updateLayout(prev => {
      if (prev.mode === "linear") {
        const newLen = Math.max(10, (prev.boundary.length || 30) + delta);
        const clampedDevices = {};
        Object.entries(prev.devices).forEach(([k, p]) => {
          clampedDevices[k] = { x: Math.min(p.x, newLen - 1), y: 0 };
        });
        return { ...prev, boundary: { ...prev.boundary, length: newLen }, devices: clampedDevices };
      }
      const newBoundary = { ...prev.boundary };
      if (dim === "w") newBoundary.width = Math.max(8, (newBoundary.width || 16) + delta);
      if (dim === "h") newBoundary.height = Math.max(6, (newBoundary.height || 12) + delta);
      const maxX = newBoundary.width - 1;
      const maxY = newBoundary.height - 1;
      const clampedDevices = {};
      Object.entries(prev.devices).forEach(([k, p]) => {
        clampedDevices[k] = { x: Math.min(p.x, maxX), y: Math.min(p.y, maxY) };
      });
      // Also clamp segments
      const clampedSegments = {};
      Object.entries(prev.segments || {}).forEach(([dk, seg]) => {
        if (seg.positions) {
          const newPositions = {};
          Object.entries(seg.positions).forEach(([si, sp]) => {
            newPositions[si] = { x: Math.min(sp.x, maxX), y: Math.min(sp.y, maxY) };
          });
          clampedSegments[dk] = { ...seg, positions: newPositions };
        } else {
          clampedSegments[dk] = seg;
        }
      });
      return { ...prev, boundary: newBoundary, devices: clampedDevices, segments: clampedSegments };
    });
  };

  // Selected device light object
  const selectedLight = selectedDevice ? lightMap[selectedDevice] : null;
  const selectedColor = selectedLight ? getInitialColor(selectedLight) : null;

  // Both layouts render as compact numbered colored dots + a legend that maps
  // each number to a device name (named pills get unwieldy with long names).
  // The number is the identifier; the color lets you glance-match a dot to its
  // legend row. Order spatially (row-major: top→bottom, then left→right) so the
  // numbers read naturally; for a line that collapses to left→right.
  const legend = [];
  Object.entries(devices).forEach(([key, pos]) => {
    const light = lightMap[key];
    if (!light) return;
    const seg = segments[key];
    if (seg?.expanded && seg.positions) {
      Object.entries(seg.positions).forEach(([si, sp]) => {
        legend.push({
          key: `${key}:seg${si}`, x: sp.x, y: isLinear ? 0 : sp.y,
          label: `${getDeviceLabel(light, nicknames)} ${segLetter(parseInt(si))}`,
          on: light.state?.on,
        });
      });
    } else {
      legend.push({
        key, x: pos.x, y: isLinear ? 0 : pos.y,
        label: getDeviceLabel(light, nicknames),
        on: light.state?.on,
      });
    }
  });
  // Spatial (default) numbering order: a line reads left→right by position; a floor
  // plan uses device insertion order (already stable under drag). Snapshot it into a
  // ref so the [expanded] effect can FREEZE it when the editor opens.
  const spatialOrder = (isLinear ? [...legend].sort((a, b) => a.x - b.x) : legend).map(e => e.key);
  spatialOrderRef.current = spatialOrder;
  // Number/color by index into the FROZEN order captured at open, so dragging or
  // reordering a dot doesn't renumber it under you. Existing keys keep their frozen
  // number; keys added while open are appended (in spatial order); closing +
  // reopening re-freezes fresh (effect above). Before the first freeze, fall back to
  // the live spatial order.
  let orderKeys;
  if (numberOrder) {
    const present = new Set(legend.map(e => e.key));
    const frozen = new Set(numberOrder);
    orderKeys = numberOrder.filter(k => present.has(k))
      .concat(spatialOrder.filter(k => !frozen.has(k)));
  } else {
    orderKeys = spatialOrder;
  }
  const legendNumByKey = {};
  const legendColorByKey = {};
  orderKeys.forEach((k, i) => { legendNumByKey[k] = i + 1; legendColorByKey[k] = distinctColor(i); });
  legend.forEach(e => { e.num = legendNumByKey[e.key]; e.color = legendColorByKey[e.key]; });
  // Legend rows read in numbered order (and stay put too, since numbers are frozen).
  legend.sort((a, b) => (a.num || 0) - (b.num || 0));

  // ─── Lights sharing one spot: a vertical stack (v3.77.0) ──────────────
  // The map is a floor plan, but some lights stand one above the other (the
  // Living Room's Stick Light directly over the Mumford Light). Their honest
  // position is the SAME spot, so the map allows it: drop one light onto
  // another and they stack. A stack draws as smaller dots one above the other in
  // a capsule, so neither hides the other, and the legend says who shares it.
  // For scenes a shared spot is simply distance 0: the two are neighbors, and
  // if they're also a fixture, mates are kept to different colors as usual.
  const stackAt = {};   // "x,y" → keys at that spot
  Object.entries(devices).forEach(([key, pos]) => {
    if (!lightMap[key] || segments[key]?.expanded) return;
    const cell = `${pos.x},${isLinear ? 0 : pos.y}`;
    (stackAt[cell] ||= []).push(key);
  });
  const STACK_STEP = 0.62;   // cells between stacked dots
  const STACK_SCALE = 0.8;   // stacked dots shrink so they don't touch
  const stackSlot = {};      // key → { i, n, keys }
  Object.values(stackAt).forEach(keys => {
    if (keys.length < 2) return;
    keys.sort((a, b) => (legendNumByKey[a] || 0) - (legendNumByKey[b] || 0));
    keys.forEach((k, i) => { stackSlot[k] = { i, n: keys.length, keys }; });
  });
  const stackOffset = (key) => {
    const s = stackSlot[key];
    return s ? (s.i - (s.n - 1) / 2) * STACK_STEP : 0;
  };
  legend.forEach(e => {
    const s = stackSlot[e.key];
    if (s) e.stackedWith = s.keys.filter(k => k !== e.key)
      .map(k => legendNumByKey[k]).filter(Boolean);
  });

  const body = (
    <div style={{ marginBottom: 16, ...(fullScreen ? { marginBottom: 0 } : {}) }}>
      {/* Toolbar */}
      <div style={{
        display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginBottom: 12,
      }}>
        {/* Edit⇄View mode toggle. Labelled by the mode it switches TO, and NOT
            "Done Editing" — that collided with the header's "Done" (which closes
            the whole editor), reading as two Done buttons. */}
        <button onClick={() => { setIsEdit(!isEdit); setPlacingDevice(null); setSelectedDeviceKeys([]); }}
          title={isEdit ? "Switch to view mode (tap a light to control it)" : "Switch to edit mode (drag to arrange)"}
          style={{
            padding: "5px 14px", borderRadius: 8, border: "1px solid #334155",
            background: isEdit ? "rgba(99,102,241,0.15)" : "transparent",
            color: isEdit ? "#a5b4fc" : "#94a3b8", fontSize: 12, fontWeight: 600, cursor: "pointer",
          }}
        >{isEdit ? "View Layout" : "Edit Layout"}</button>

        <button onClick={toggleMode}
          style={{
            padding: "5px 14px", borderRadius: 8, border: "1px solid #334155",
            background: "transparent", color: "#94a3b8", fontSize: 12, fontWeight: 600, cursor: "pointer",
          }}
        >{isLinear ? "Change to Floor Plan" : "Change to Linear"}</button>

        {!isEdit && (
          <button onClick={handleIdentify}
            title="Set each light/segment to a unique color so you can identify them by position"
            style={{
              padding: "5px 14px", borderRadius: 8, border: "1px solid #334155",
              background: identifyActive ? "rgba(245,158,11,0.12)" : "transparent",
              color: identifyActive ? "#f59e0b" : "#94a3b8",
              fontSize: 12, fontWeight: 600, cursor: "pointer",
            }}
          >Identify</button>
        )}


        {isEdit && (
          <button onClick={() => { setFlashOnTap(!flashOnTap); setFlashNote(null); }}
            aria-pressed={flashOnTap}
            title="Blink the real light once when you touch its dot"
            style={{
              padding: "5px 14px", borderRadius: 8,
              border: `1px solid ${flashOnTap ? "rgba(245,158,11,0.5)" : "#334155"}`,
              background: flashOnTap ? "rgba(245,158,11,0.12)" : "transparent",
              color: flashOnTap ? "#f59e0b" : "#94a3b8",
              fontSize: 12, fontWeight: 600, cursor: "pointer",
            }}
          >Flash on tap: {flashOnTap ? "On" : "Off"}</button>
        )}
        {isEdit && flashNote && (
          <span style={{ fontSize: 11, color: "#fbbf24" }}>{flashNote}</span>
        )}

        {isEdit && (
          <>
            <button onClick={() => adjustSize("w", 2)} style={{ padding: "5px 10px", borderRadius: 8, border: "1px solid #334155", background: "transparent", color: "#94a3b8", fontSize: 11, cursor: "pointer" }}>W+</button>
            <button onClick={() => adjustSize("w", -2)} style={{ padding: "5px 10px", borderRadius: 8, border: "1px solid #334155", background: "transparent", color: "#94a3b8", fontSize: 11, cursor: "pointer" }}>W-</button>
            {!isLinear && (
              <>
                <button onClick={() => adjustSize("h", 2)} style={{ padding: "5px 10px", borderRadius: 8, border: "1px solid #334155", background: "transparent", color: "#94a3b8", fontSize: 11, cursor: "pointer" }}>H+</button>
                <button onClick={() => adjustSize("h", -2)} style={{ padding: "5px 10px", borderRadius: 8, border: "1px solid #334155", background: "transparent", color: "#94a3b8", fontSize: 11, cursor: "pointer" }}>H-</button>
              </>
            )}
            <span style={{ fontSize: 11, color: "#64748b", marginLeft: 4 }}>Grid:</span>
            <input type="range" min={20} max={80} step={5} value={gridSize}
              onChange={(e) => updateLayout(prev => ({ ...prev, grid_size: parseInt(e.target.value) }))}
              style={{ width: 80, accentColor: "#6366f1" }}
            />
          </>
        )}

      </div>

      {/* Scene presets */}
      {!isEdit && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center", marginBottom: 10 }}>
          {presets.map((preset, i) => (
            <div key={i} style={{ display: "flex", alignItems: "center", gap: 0 }}>
              <button onClick={() => applyPreset(preset)}
                style={{
                  padding: "5px 12px", borderRadius: "8px 0 0 8px", border: "1px solid #334155",
                  background: "#1e293b", color: "#e2e8f0", fontSize: 11, fontWeight: 600, cursor: "pointer",
                }}
                title={`Apply "${preset.name}"`}
              >
                {/* Mini color swatches */}
                <span style={{ display: "inline-flex", gap: 2, marginRight: 6, verticalAlign: "middle" }}>
                  {Object.values(preset.snapshot).slice(0, 5).map((s, j) => (
                    <span key={j} style={{
                      width: 8, height: 8, borderRadius: 2, display: "inline-block",
                      background: s.color ? `rgb(${s.color.r},${s.color.g},${s.color.b})` : "#475569",
                      opacity: s.on ? 1 : 0.3,
                    }} />
                  ))}
                </span>
                {preset.name}
              </button>
              <button onClick={() => deletePreset(i)}
                style={{
                  padding: "5px 8px", borderRadius: "0 8px 8px 0", border: "1px solid #334155", borderLeft: "none",
                  background: "#1e293b", color: "#64748b", fontSize: 11, cursor: "pointer",
                }}
                title="Delete preset"
              >&times;</button>
            </div>
          ))}
          {showPresetSave ? (
            <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input
                type="text" value={presetName} onChange={(e) => setPresetName(e.target.value)}
                placeholder="Preset name..."
                autoFocus
                onKeyDown={(e) => { if (e.key === "Enter" && presetName.trim()) { savePreset(presetName.trim()); setPresetName(""); setShowPresetSave(false); } if (e.key === "Escape") setShowPresetSave(false); }}
                style={{
                  padding: "4px 10px", borderRadius: 6, border: "1px solid #334155",
                  background: "#0f172a", color: "#e2e8f0", fontSize: 11, width: 120, outline: "none",
                }}
              />
              <button onClick={() => { if (presetName.trim()) { savePreset(presetName.trim()); setPresetName(""); setShowPresetSave(false); } }}
                style={{
                  padding: "4px 10px", borderRadius: 6, border: "none",
                  background: "#6366f1", color: "#fff", fontSize: 11, fontWeight: 600, cursor: "pointer",
                }}>Save</button>
              <button onClick={() => setShowPresetSave(false)}
                style={{
                  padding: "4px 8px", borderRadius: 6, border: "1px solid #334155",
                  background: "transparent", color: "#64748b", fontSize: 11, cursor: "pointer",
                }}>&times;</button>
            </div>
          ) : (
            <button onClick={() => setShowPresetSave(true)}
              style={{
                padding: "5px 12px", borderRadius: 8, border: "1px dashed #334155",
                background: "transparent", color: "#64748b", fontSize: 11, cursor: "pointer",
              }}>+ Save Scene</button>
          )}
        </div>
      )}

      {/* Placing indicator */}
      {placingDevice && (
        <div style={{
          padding: "8px 14px", borderRadius: 8, marginBottom: 8,
          background: "rgba(99,102,241,0.15)", border: "1px solid rgba(99,102,241,0.3)",
          color: "#a5b4fc", fontSize: 12,
        }}>
          Tap a grid position to place <strong>{getDeviceLabel(lightMap[placingDevice], nicknames)}</strong>
          <button onClick={() => setPlacingDevice(null)} style={{
            marginLeft: 12, padding: "2px 8px", borderRadius: 6, border: "1px solid #6366f1",
            background: "transparent", color: "#a5b4fc", fontSize: 11, cursor: "pointer",
          }}>Cancel</button>
        </div>
      )}

      {/* SVG Map — always scale to fit the container so the whole room is
          visible without scrolling. The viewBox preserves the room's aspect
          ratio. touchAction is only blocked while editing (so drag gestures
          aren't hijacked by the browser); when viewing, the page scrolls
          normally. body has overflow-x:hidden so a wider-than-viewport map
          would be clipped silently — fit-to-width avoids that entirely. */}
      <div style={{
        borderRadius: 12, border: "1px solid #1e293b", background: "#0f172a",
        width: "100%", maxWidth: "100%",
        // Inline: clip to fit-width. Full-screen: the SVG is larger than the
        // viewport — pan horizontally here; vertical scroll is owned by the
        // overlay so we don't nest two vertical scrollers.
        overflowX: fullScreen ? "auto" : "hidden",
        overflowY: "hidden",
        WebkitOverflowScrolling: "touch",
        boxSizing: "border-box",
      }}>
        <svg
          width={fullScreen ? svgW * fsScale : "100%"}
          height={fullScreen ? svgH * fsScale : "auto"}
          viewBox={`0 0 ${svgW} ${svgH}`}
          preserveAspectRatio="xMidYMid meet"
          style={{
            display: "block",
            width: fullScreen ? `${svgW * fsScale}px` : "100%",
            height: fullScreen ? `${svgH * fsScale}px` : "auto",
            maxWidth: fullScreen ? "none" : "100%",
            // Full-screen edit: allow finger-panning the oversized canvas; an
            // active node drag still wins because its non-passive touchmove
            // preventDefaults. Inline edit blocks pan so drags aren't hijacked.
            touchAction: isEdit ? (fullScreen ? "pan-x pan-y" : "none") : "auto",
            cursor: placingFurniture ? "crosshair" : undefined,
          }}
          onClick={handleSvgClick}
          onMouseMove={(e) => {
            if (!placingFurniture) { setHoverGrid(null); return; }
            const svg = e.currentTarget;
            const pt = svg.createSVGPoint();
            pt.x = e.clientX; pt.y = e.clientY;
            const svgP = pt.matrixTransform(svg.getScreenCTM().inverse());
            setHoverGrid({ x: Math.round(svgP.x / gridSize - 0.5), y: Math.round(svgP.y / gridSize - 0.5) });
          }}
          onMouseLeave={() => setHoverGrid(null)}
        >
          {/* Room boundary */}
          {isLinear ? (
            <line x1={gridSize * 0.5} y1={gridSize * 1.5} x2={(bw + 0.5) * gridSize} y2={gridSize * 1.5}
              stroke="#334155" strokeWidth={2} strokeDasharray="6,4" />
          ) : (
            <rect x={gridSize * 0.5} y={gridSize * 0.5}
              width={bw * gridSize} height={bh * gridSize}
              fill="none" stroke="#334155" strokeWidth={2} strokeDasharray="6,4" rx={8}
            />
          )}

          {/* Grid dots */}
          {isLinear ? (
            Array.from({ length: bw + 1 }, (_, i) => (
              <circle key={`gd-${i}`} cx={(i + 0.5) * gridSize} cy={1.5 * gridSize} r={isEdit ? 2.5 : 1.5}
                fill={isEdit ? "#475569" : "#1e293b"} />
            ))
          ) : (
            Array.from({ length: bw + 1 }, (_, x) =>
              Array.from({ length: bh + 1 }, (_, y) => (
                <circle key={`gd-${x}-${y}`} cx={(x + 0.5) * gridSize} cy={(y + 0.5) * gridSize}
                  r={isEdit ? 2.5 : 1.5} fill={isEdit ? "#475569" : "#1e293b"} />
              ))
            )
          )}

          {/* Furniture items (2D mode) */}
          {!isLinear && (layout.furniture || []).map(item => (
            <FurnitureItem
              key={item.id} item={item} gridSize={gridSize}
              isEdit={isEdit} isSelected={selectedFurniture === item.id}
              onSelect={(id) => { setSelectedFurniture(id); setSelectedDeviceKeys([]); }}
              onDragEnd={moveFurniture}
              onRotate={rotateFurniture}
              onResize={resizeFurniture}
            />
          ))}

          {/* Landmarks (linear mode) */}
          {isLinear && (layout.landmarks || []).map((lm, i) => {
            const lx = (lm.x + 0.5) * gridSize;
            const above = i % 2 === 0;
            const ly = 1.5 * gridSize;
            return (
              <g key={`lm-${i}`}
                onClick={(e) => { e.stopPropagation(); if (isEdit) setEditingLandmark(i); }}
                style={{ cursor: isEdit ? "pointer" : "default" }}
              >
                <line x1={lx} y1={ly - 8} x2={lx} y2={ly + 8}
                  stroke="#64748b" strokeWidth={1.5} />
                <text x={lx} y={above ? ly - 14 : ly + 22}
                  textAnchor="middle" fill="#94a3b8"
                  fontSize={9} fontFamily="sans-serif" fontWeight="500"
                  style={{ pointerEvents: "none", userSelect: "none" }}
                >{lm.label}</text>
              </g>
            );
          })}

          {/* Fixture outlines — drawn BEHIND device nodes. A fixture is a
              group of physically-shared lights (e.g. a triple-bulb sconce);
              the dashed outline marks them as a unit and a label shows the
              name. The color-mode adjacency graph treats these as mutually
              adjacent so they never share a color in palette/tonal scenes. */}
          {fixtures && Object.entries(fixtures).map(([fid, fix]) => {
            const placedMembers = (fix.members || []).filter(m => devices[m]);
            if (placedMembers.length < 2) return null;
            let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
            placedMembers.forEach(m => {
              // If the device is expanded into segments, encompass the segments;
              // otherwise use the device's own position.
              const segData = segments[m];
              const points = (segData?.expanded && segData.positions)
                ? Object.values(segData.positions).map(sp => ({ x: sp.x, y: sp.y }))
                : [devices[m]];
              // A stacked member sits above/below its spot (v3.77.0); the outline
              // must cover where it's drawn, or the name lands on the top dot.
              const dy = (segData?.expanded && segData.positions) ? 0 : stackOffset(m);
              points.forEach(p => {
                const px = isLinear ? p.x : p.x + 0.5;
                const py = (isLinear ? 1.5 : p.y + 0.5) + dy;
                if (px < minX) minX = px; if (px > maxX) maxX = px;
                if (py < minY) minY = py; if (py > maxY) maxY = py;
              });
            });
            // Pad enough to encompass the pill bodies (pills are ~3 grid units wide at default gs)
            const padX = isLinear ? 1.6 : 1.8;
            const padY = isLinear ? 0.8 : 0.9;
            const rx = (minX - padX) * gridSize;
            const ry = (minY - padY) * gridSize;
            const rw = (maxX - minX + 2 * padX) * gridSize;
            const rh = (maxY - minY + 2 * padY) * gridSize;
            return (
              <g key={`fix-${fid}`} style={{ pointerEvents: "none" }}>
                <rect x={rx} y={ry} width={rw} height={rh} rx={14}
                  fill="rgba(168,85,247,0.05)"
                  stroke="rgba(168,85,247,0.55)" strokeWidth={1.5}
                  strokeDasharray="6,4"
                />
                <text x={rx + 10} y={ry + 13} fill="#c4b5fd"
                  fontSize={10} fontFamily="sans-serif" fontWeight="600"
                >{fix.name}</text>
              </g>
            );
          })}

          {/* Stacks (v3.77.0): a capsule behind lights that share one spot,
              so a stack reads as one place with lights above each other. */}
          {Object.entries(stackAt).filter(([, keys]) => keys.length > 1).map(([cell, keys]) => {
            const [sx, sy] = cell.split(",").map(Number);
            const cx = (isLinear ? sx : sx + 0.5) * gridSize;
            const cy = (isLinear ? 1.5 : sy + 0.5) * gridSize;
            const w = gridSize * 0.36 * STACK_SCALE * 2 + gridSize * 0.22;
            const h = (keys.length - 1) * STACK_STEP * gridSize + w;
            return (
              <g key={`stack-${cell}`} style={{ pointerEvents: "none" }}>
                <rect x={cx - w / 2} y={cy - h / 2} width={w} height={h} rx={w / 2}
                  fill="rgba(148,163,184,0.10)" stroke="rgba(148,163,184,0.55)"
                  strokeWidth={1.2} strokeDasharray="4,3" />
              </g>
            );
          })}

          {/* Device nodes */}
          {Object.entries(devices).map(([key, pos]) => {
            const light = lightMap[key];
            if (!light) return null;
            const dy = stackOffset(key);   // a stacked light sits above/below its mates
            const displayPos = isLinear ? { x: pos.x, y: 1.5 + dy } : { x: pos.x + 0.5, y: pos.y + 0.5 + dy };
            const segData = segments[key];
            if (segData?.expanded) {
              // Render segment nodes instead
              return Object.entries(segData.positions || {}).map(([si, sp]) => {
                const segDisplayPos = isLinear ? { x: sp.x, y: 1.5 } : { x: sp.x + 0.5, y: sp.y + 0.5 };
                return (
                  <SegmentNode
                    key={`${key}-seg-${si}`}
                    deviceKey={key} segIndex={parseInt(si)}
                    pos={segDisplayPos} gridSize={gridSize}
                    light={light} nicknames={nicknames}
                    packLabel={devicePackLabel[key] || ""}
                    colorOverride={segmentColorOverrides[`${key}:seg${si}`] || null}
                    isEdit={isEdit}
                    isSelected={selectedDeviceKeys.includes(key)}
                    onSelect={(dk) => handleDeviceSelect(dk, false)}
                    onDragEnd={handleSegDragEnd} onGrab={flashOnGrab}
                    compact isLinear={isLinear}
                    legendNum={legendNumByKey[`${key}:seg${si}`]}
                    dotColor={legendColorByKey[`${key}:seg${si}`]}
                  />
                );
              });
            }
            // If this device has server-known segment state (set via
            // ColorMode apply, persisting across reloads), surface those
            // colors to DeviceNode so it can render a striped dot instead
            // of the stale whole-device color.
            const liveSegColors = light.ip && segmentState?.[light.ip]?.colors ? segmentState[light.ip].colors : null;
            return (
              <DeviceNode
                key={key} deviceKey={key}
                pos={displayPos} gridSize={gridSize}
                light={light} nicknames={nicknames}
                colorOverride={deviceColorOverrides[key] || null}
                liveSegmentColors={liveSegColors}
                isEdit={isEdit} isSelected={selectedDeviceKeys.includes(key)}
                onSelect={handleDeviceSelect}
                onDragEnd={handleDragEnd} onGrab={flashOnGrab}
                segmentInfo={segmentInfo}
                segments={segData}
                onToggleSegments={handleToggleSegments}
                compact isLinear={isLinear}
                legendNum={legendNumByKey[key]}
                dotColor={legendColorByKey[key]}
                dotScale={stackSlot[key] ? STACK_SCALE : 1}
              />
            );
          })}


          {/* Ghost furniture preview while placing */}
          {placingFurniture && hoverGrid && (() => {
            const def = FURNITURE_TYPES[placingFurniture] || FURNITURE_TYPES.label;
            const gw = def.w * gridSize;
            const gh = def.h * gridSize;
            const gcx = (hoverGrid.x + 0.5) * gridSize;
            const gcy = (hoverGrid.y + 0.5) * gridSize;
            return (
              <g style={{ pointerEvents: "none" }}>
                <rect x={gcx - gw / 2} y={gcy - gh / 2} width={gw} height={gh} rx={3}
                  fill={def.color} opacity={0.3}
                  stroke={def.color} strokeWidth={2} strokeDasharray="4,3"
                />
                <text x={gcx} y={gcy + 4} textAnchor="middle"
                  fill="#e2e8f0" fontSize={Math.min(10, gw * 0.35)} fontFamily="sans-serif" fontWeight="600"
                >{def.label}</text>
              </g>
            );
          })()}
        </svg>
      </div>

      {/* Legend — maps each numbered dot to its device name (both layouts). */}
      {legend.length > 0 && (
        <div style={{
          display: "flex", flexWrap: "wrap", gap: isMobile ? 6 : 10,
          marginTop: 10, padding: "8px 10px",
          background: "rgba(15,23,42,0.5)", border: "1px solid #1e293b", borderRadius: 8,
        }}>
          {legend.map(e => (
            <div key={e.key} style={{
              display: "flex", alignItems: "center", gap: 6, fontSize: 11,
              color: "#cbd5e1", opacity: e.on === false ? 0.5 : 1,
            }}>
              <span style={{
                position: "relative", width: 18, height: 18, borderRadius: "50%",
                background: e.color, border: "1px solid rgba(255,255,255,0.25)", flexShrink: 0,
                display: "flex", alignItems: "center", justifyContent: "center",
              }}>
                <span style={{ fontSize: 9, fontWeight: 800, color: "#fff", textShadow: "0 0 2px rgba(0,0,0,0.85)" }}>{e.num}</span>
              </span>
              <span style={{ whiteSpace: "nowrap" }}>{e.label}{e.stackedWith?.length ? <span style={{ color: "#94a3b8", fontWeight: 400 }}> · stacked with {e.stackedWith.join(", ")}</span> : null}</span>
            </div>
          ))}
        </div>
      )}

      {/* Device Controls (view mode) */}
      {selectedLight && !isEdit && (
        <div style={{
          marginTop: 12, padding: 16, borderRadius: 12,
          background: "linear-gradient(135deg, #1e293b 0%, #172033 100%)",
          border: "1px solid #334155",
        }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
            <div>
              <div style={{ fontSize: 14, fontWeight: 700, color: "#f8fafc" }}>
                {getDeviceLabel(selectedLight, nicknames)}
              </div>
              <div style={{ fontSize: 11, color: "#64748b" }}>{selectedLight.name || selectedLight.device}</div>
            </div>
            <button onClick={() => {
              const isOn = selectedLight.state?.on;
              selectedLight._controlFn(selectedLight, { on: !isOn });
            }} style={{
              padding: "6px 16px", borderRadius: 8, border: "none",
              background: selectedLight.state?.on ? "#334155" : "#6366f1",
              color: "#f1f5f9", fontSize: 12, fontWeight: 600, cursor: "pointer",
            }}>{selectedLight.state?.on ? "Off" : "On"}</button>
          </div>
          <Slider
            label="Brightness"
            value={selectedLight.type === "hue" ? Math.round((selectedLight.state?.brightness || 0) * 100 / 254) : (selectedLight.state?.brightness || 0)}
            min={0} max={100}
            onChange={(val) => {
              const cmd = selectedLight.type === "hue" ? { brightness: Math.round(val * 254 / 100) } : { brightness: val };
              selectedLight._controlFn(selectedLight, { on: true, ...cmd });
            }}
            color="#fbbf24" unit="%"
          />
          {selectedLight.capabilities?.has_color && (
            <div style={{ marginTop: 4 }}>
              <ColorPicker
                size={140}
                sourceLabel={getDeviceLabel(selectedLight, nicknames)}
                currentColor={selectedColor}
                onColorSelect={(r, g, b) => {
                  if (selectedLight.type === "hue") {
                    selectedLight._controlFn(selectedLight, { on: true, r, g, b });
                  } else {
                    selectedLight._controlFn(selectedLight, { on: true, r, g, b });
                  }
                }}
                favorites={favorites}
                onFavoritesChange={onFavoritesChange}
              />
            </div>
          )}
        </div>
      )}

      {/* Edit mode: selected device actions (single or multi). Multi-select
          shows a "Group as fixture" / "Ungroup" button; single-select shows
          remove + (if in a fixture) the fixture name and Leave button. */}
      {isEdit && selectedDeviceKeys.length >= 1 && (() => {
        const keys = selectedDeviceKeys;
        // Determine fixture membership for each selected key
        const keyFixtureId = {};
        Object.entries(fixtures || {}).forEach(([fid, fix]) => {
          (fix.members || []).forEach(m => { keyFixtureId[m] = fid; });
        });
        const selectedFids = new Set(keys.map(k => keyFixtureId[k]).filter(Boolean));
        const allInSameFixture = keys.length >= 2
          && selectedFids.size === 1
          && keys.every(k => keyFixtureId[k]);
        const sharedFid = allInSameFixture ? [...selectedFids][0] : null;

        const groupAsFixture = () => {
          const defaultName = keys
            .map(k => getDeviceLabel(lightMap[k], nicknames).split(" ")[0])
            .filter((v, i, a) => a.indexOf(v) === i)
            .join(" / ") || "Fixture";
          const name = prompt("Name this fixture:", defaultName);
          if (!name || !name.trim()) return;
          const fid = "f-" + Date.now() + "-" + Math.floor(Math.random() * 10000);
          if (onFixtureUpsert) onFixtureUpsert(fid, name.trim(), keys);
        };

        const ungroup = () => {
          if (sharedFid && onFixtureDelete) onFixtureDelete(sharedFid);
        };

        const single = keys.length === 1 ? keys[0] : null;
        const singleLight = single ? lightMap[single] : null;
        const singleFid = single ? keyFixtureId[single] : null;
        const singleFixture = singleFid ? fixtures[singleFid] : null;

        const leaveFixture = () => {
          if (!singleFid || !singleFixture) return;
          const remaining = (singleFixture.members || []).filter(m => m !== single);
          if (remaining.length < 2) {
            // Fixture would have <2 members → delete the whole fixture
            if (onFixtureDelete) onFixtureDelete(singleFid);
          } else {
            if (onFixtureUpsert) onFixtureUpsert(singleFid, singleFixture.name, remaining);
          }
        };

        return (
          <div style={{
            marginTop: 8, padding: 10, borderRadius: 8,
            background: "#1e293b", border: "1px solid #334155",
            display: "flex", gap: 8, alignItems: "center", fontSize: 12, color: "#94a3b8",
            flexWrap: "wrap",
          }}>
            {single && singleLight ? (
              <span style={{ fontWeight: 600, color: "#e2e8f0" }}>{getDeviceLabel(singleLight, nicknames)}</span>
            ) : (
              <span style={{ fontWeight: 600, color: "#e2e8f0" }}>{keys.length} selected</span>
            )}

            {single && singleFixture && (
              <span style={{
                padding: "2px 8px", borderRadius: 6,
                background: "rgba(168,85,247,0.12)", color: "#c4b5fd",
                fontSize: 11, fontWeight: 600,
              }}>Fixture: {singleFixture.name}</span>
            )}

            {keys.length >= 2 && !allInSameFixture && (
              <button onClick={groupAsFixture} style={{
                padding: "4px 10px", borderRadius: 6, border: "1px solid #a855f7",
                background: "rgba(168,85,247,0.12)", color: "#c4b5fd",
                fontSize: 11, fontWeight: 600, cursor: "pointer",
              }}>Group as fixture</button>
            )}

            {keys.length >= 2 && allInSameFixture && (
              <button onClick={ungroup} style={{
                padding: "4px 10px", borderRadius: 6, border: "1px solid #a855f7",
                background: "transparent", color: "#c4b5fd",
                fontSize: 11, fontWeight: 600, cursor: "pointer",
              }}>Ungroup fixture</button>
            )}

            {single && singleFixture && (
              <button onClick={leaveFixture} style={{
                padding: "4px 10px", borderRadius: 6, border: "1px solid #475569",
                background: "transparent", color: "#94a3b8",
                fontSize: 11, fontWeight: 600, cursor: "pointer",
              }}>Leave fixture</button>
            )}

            {single && (
              <button onClick={() => removeDevice(single)} style={{
                padding: "4px 10px", borderRadius: 6, border: "1px solid #dc2626",
                background: "transparent", color: "#f87171", fontSize: 11, cursor: "pointer",
              }}>Remove from map</button>
            )}

            {keys.length >= 2 && (
              <span style={{ fontSize: 10, color: "#64748b" }}>
                Tip: Shift-click to add or remove from selection
              </span>
            )}
          </div>
        );
      })()}

      {/* Unplaced device palette (edit mode) */}
      {isEdit && unplacedKeys.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <div style={{ fontSize: 11, fontWeight: 600, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.8, marginBottom: 6 }}>
            Unplaced Devices
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {unplacedKeys.map(key => {
              const light = lightMap[key];
              if (!light) return null;
              return (
                <button key={key} onClick={() => { setPlacingDevice(key); flashOnGrab(key); }}
                  style={{
                    padding: "6px 12px", borderRadius: 8,
                    border: placingDevice === key ? "1px solid #6366f1" : "1px solid #334155",
                    background: placingDevice === key ? "rgba(99,102,241,0.15)" : "#1e293b",
                    color: placingDevice === key ? "#a5b4fc" : "#94a3b8",
                    fontSize: 11, cursor: "pointer",
                  }}
                >
                  <span style={{ width: 8, height: 8, borderRadius: "50%", display: "inline-block", marginRight: 6, background: getDeviceColor(light) }} />
                  {getDeviceLabel(light, nicknames)}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Furniture palette (edit mode, 2D only) — click to select, then click map to place */}
      {isEdit && !isLinear && (
        <div style={{ marginTop: 12 }}>
          <div style={{ fontSize: 11, fontWeight: 600, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.8, marginBottom: 6 }}>
            Add Reference Items
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
            {Object.entries(FURNITURE_TYPES).map(([type, def]) => (
              <button key={type}
                onClick={() => {
                  setPlacingFurniture(placingFurniture === type ? null : type);
                  setPlacingDevice(null); setPlacingLandmark(false); setHoverGrid(null);
                }}
                style={{
                  padding: "12px 16px", borderRadius: 10,
                  border: placingFurniture === type ? "1px solid #6366f1" : "1px solid #334155",
                  background: placingFurniture === type ? "rgba(99,102,241,0.15)" : "#1e293b",
                  color: placingFurniture === type ? "#a5b4fc" : "#94a3b8",
                  fontSize: 12, cursor: "pointer",
                  display: "inline-flex", alignItems: "center",
                }}
              >
                <span style={{ width: 10, height: 10, borderRadius: 3, display: "inline-block", marginRight: 8, background: def.color, opacity: 0.6 }} />
                {def.label}
              </button>
            ))}
          </div>
          {placingFurniture && (
            <div style={{
              marginTop: 6, padding: "6px 12px", borderRadius: 8,
              background: "rgba(99,102,241,0.1)", border: "1px solid rgba(99,102,241,0.2)",
              color: "#a5b4fc", fontSize: 11,
            }}>
              Move cursor over map and click to place <strong>{FURNITURE_TYPES[placingFurniture]?.label}</strong>
              <button onClick={() => { setPlacingFurniture(null); setHoverGrid(null); }} style={{
                marginLeft: 10, padding: "2px 8px", borderRadius: 6, border: "1px solid #6366f1",
                background: "transparent", color: "#a5b4fc", fontSize: 10, cursor: "pointer",
              }}>Cancel</button>
            </div>
          )}
        </div>
      )}

      {/* Selected furniture actions (edit mode) */}
      {isEdit && selectedFurniture && (layout.furniture || []).find(f => f.id === selectedFurniture) && (() => {
        const item = layout.furniture.find(f => f.id === selectedFurniture);
        return (
          <div style={{
            marginTop: 8, padding: 10, borderRadius: 8,
            background: "#1e293b", border: "1px solid #334155",
            display: "flex", gap: 8, alignItems: "center", fontSize: 12, color: "#94a3b8", flexWrap: "wrap",
          }}>
            <input type="text" value={item.label}
              onChange={(e) => renameFurniture(item.id, e.target.value)}
              style={{
                padding: "3px 8px", borderRadius: 6, border: "1px solid #334155",
                background: "#0f172a", color: "#e2e8f0", fontSize: 11, width: 100, outline: "none",
              }}
            />
            <button onClick={() => rotateFurniture(item.id)} style={{
              padding: "4px 10px", borderRadius: 6, border: "1px solid #334155",
              background: "transparent", color: "#94a3b8", fontSize: 11, cursor: "pointer",
            }}>Rotate 90&deg;</button>
            <span style={{ fontSize: 10, color: "#64748b" }}>
              {item.w.toFixed(1)}&times;{item.h.toFixed(1)}
            </span>
            <button onClick={() => deleteFurniture(item.id)} style={{
              padding: "4px 10px", borderRadius: 6, border: "1px solid #dc2626",
              background: "transparent", color: "#f87171", fontSize: 11, cursor: "pointer", marginLeft: "auto",
            }}>Delete</button>
          </div>
        );
      })()}

      {/* Landmark controls (edit mode, linear only) */}
      {isEdit && isLinear && (
        <div style={{ marginTop: 12 }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}>
            <div style={{ fontSize: 11, fontWeight: 600, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.8 }}>
              Landmarks
            </div>
            <button onClick={() => { setPlacingLandmark(true); setPlacingDevice(null); setPlacingFurniture(null); }}
              style={{
                padding: "4px 10px", borderRadius: 6,
                border: placingLandmark ? "1px solid #6366f1" : "1px solid #334155",
                background: placingLandmark ? "rgba(99,102,241,0.15)" : "transparent",
                color: placingLandmark ? "#a5b4fc" : "#94a3b8", fontSize: 11, cursor: "pointer",
              }}>+ Add</button>
          </div>
          {placingLandmark && (
            <div style={{
              marginBottom: 8, padding: "6px 12px", borderRadius: 8,
              background: "rgba(99,102,241,0.1)", border: "1px solid rgba(99,102,241,0.2)",
              color: "#a5b4fc", fontSize: 11,
            }}>
              Tap the line to place a landmark
              <button onClick={() => setPlacingLandmark(false)} style={{
                marginLeft: 10, padding: "2px 8px", borderRadius: 6, border: "1px solid #6366f1",
                background: "transparent", color: "#a5b4fc", fontSize: 10, cursor: "pointer",
              }}>Cancel</button>
            </div>
          )}
          {(layout.landmarks || []).length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
              {(layout.landmarks || []).map((lm, i) => (
                <div key={i} style={{ display: "flex", alignItems: "center", gap: 0 }}>
                  {editingLandmark === i ? (
                    <input type="text" defaultValue={lm.label} autoFocus
                      onBlur={(e) => { renameLandmark(i, e.target.value || lm.label); setEditingLandmark(null); }}
                      onKeyDown={(e) => { if (e.key === "Enter") { renameLandmark(i, e.target.value || lm.label); setEditingLandmark(null); } }}
                      style={{
                        padding: "3px 8px", borderRadius: "6px 0 0 6px", border: "1px solid #6366f1",
                        background: "#0f172a", color: "#e2e8f0", fontSize: 11, width: 80, outline: "none",
                      }}
                    />
                  ) : (
                    <button onClick={() => setEditingLandmark(i)}
                      style={{
                        padding: "4px 10px", borderRadius: "6px 0 0 6px", border: "1px solid #334155",
                        background: "#1e293b", color: "#e2e8f0", fontSize: 11, cursor: "pointer",
                      }}>{lm.label}</button>
                  )}
                  <button onClick={() => deleteLandmark(i)}
                    style={{
                      padding: "4px 6px", borderRadius: "0 6px 6px 0", border: "1px solid #334155", borderLeft: "none",
                      background: "#1e293b", color: "#64748b", fontSize: 10, cursor: "pointer",
                    }}>&times;</button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );

  if (!expanded) {
    // Collapsed drawer view: a readable numbered legend + a launcher button.
    // The actual (large) map and editing happen in the full-window overlay so
    // they aren't crushed into the ~416px controls drawer.
    return (
      <div style={{ marginBottom: 4 }}>
        {legend.length > 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: 10 }}>
            {legend.map(e => (
              <div key={e.key} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "#cbd5e1", opacity: e.on === false ? 0.55 : 1 }}>
                {/* Neutral badge here — this is just a device roster, so a colored
                    badge would falsely imply the light is set to that color. The
                    identification colors live in the full-window layout editor,
                    where they glance-match a dot to its legend row. */}
                <span style={{ width: 20, height: 20, borderRadius: "50%", background: "#334155", border: "1px solid #475569", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
                  <span style={{ fontSize: 10, fontWeight: 800, color: "#cbd5e1" }}>{e.num}</span>
                </span>
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{e.label}{e.stackedWith?.length ? <span style={{ color: "#94a3b8", fontWeight: 400 }}> · stacked with {e.stackedWith.join(", ")}</span> : null}</span>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ fontSize: 12, color: "#64748b", marginBottom: 10 }}>
            {allLights.some(l => l.capabilities?.has_color)
              ? "No layout yet — open the editor to place your lights."
              : "This room has no color lights."}
          </div>
        )}
        <button onClick={() => {
          // An act on the drawer (it was used) and an open of the editor (v3.51.2).
          trackUse("act", { s: "room:map", a: "open-editor", room: roomName });
          trackUse("open", { s: "room:map-editor", room: roomName });
          setExpanded(true); setIsEdit(true);
        }} style={{
          width: "100%", padding: "10px 14px", borderRadius: 10, border: "1px solid #334155",
          background: "rgba(99,102,241,0.15)", color: "#a5b4fc", fontSize: 13, fontWeight: 700, cursor: "pointer",
        }}>Open layout editor · {isLinear ? "Line" : "Floor Plan"}</button>
      </div>
    );
  }

  // Full-window layout editor (all devices): a fixed overlay with a sticky
  // header (room name + Done) above the scrollable map/legend/edit tools.
  return (
    <div data-usage-surface="room:map-editor" data-usage-room={roomName} style={{
      position: "fixed", inset: 0, zIndex: 1000, background: "#0b1220",
      display: "flex", flexDirection: "column",
      paddingTop: "env(safe-area-inset-top)", paddingBottom: "env(safe-area-inset-bottom)",
    }}>
      <div style={{
        display: "flex", alignItems: "center", gap: 10, padding: "10px 14px",
        borderBottom: "1px solid #1e293b", background: "#0f172a", flexShrink: 0,
      }}>
        <span style={{ fontSize: 15, fontWeight: 700, color: "#e2e8f0", flex: "1 1 auto", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {roomName} · {isLinear ? "Line" : "Floor Plan"} layout
        </span>
        <button
          onClick={() => { setExpanded(false); setPlacingDevice(null); setPlacingFurniture(null); setPlacingLandmark(false); setSelectedDeviceKeys([]); setSelectedFurniture(null); setHoverGrid(null); }}
          style={{
            padding: "8px 18px", borderRadius: 8, border: "none",
            background: "#6366f1", color: "#fff", fontSize: 14, fontWeight: 700, cursor: "pointer",
          }}
        >Done</button>
      </div>
      <div style={{ flex: "1 1 auto", minHeight: 0, overflowY: "auto", WebkitOverflowScrolling: "touch", padding: isMobile ? 12 : 20 }}>
        {body}
      </div>
    </div>
  );
}
