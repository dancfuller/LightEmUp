// ─── Light Card Component ───────────────────────────────────────────────────

function LightCard({ light, onControl, favorites, onFavoritesChange, nicknames, onNicknameChange, roomName, segmentColors, segmentInfo, segmentBrightness, onSegmentStateRefresh, controlMode, onControlModeChange, segmentFillMode, onSegmentFillModeChange, onSegmentCountChange, calibration, onOpenCalibration, onRecheck, isFavorite, onToggleFavorite, excluded, onToggleExclude }) {
  const isMobile = useIsMobile();
  // An UNKNOWN level is unknown for both vendors (v3.51.6). It read as 0% for Hue
  // and 50% for Govee: two different, confident numbers for the same "we don't
  // know". It rests at 0 and the label says "—" until someone moves it. (Hue
  // levels are 1–254, so a Hue 0 means the bridge reported none.)
  const brightnessKnown = light.type === "hue"
    ? !!light.state?.brightness : light.state?.brightness != null;
  const deviceBrightness = !brightnessKnown ? 0
    : light.type === "hue" ? Math.round(light.state.brightness / 254 * 100)
    : light.state.brightness;
  // When the device is in segment mode, the device's own brightness state
  // is meaningless (razer packets carry brightness inline as RGB scale).
  // Prefer the server-stored segment brightness so the slider reflects
  // what the segments are actually showing.
  const initialBrightness = segmentBrightness != null ? segmentBrightness : deviceBrightness;
  const [brightness, setBrightness] = useState(initialBrightness);
  const [brightnessTouched, setBrightnessTouched] = useState(false);
  const [lightColor, setLightColor] = useState(() => getInitialColor(light));
  const [editing, setEditing] = useState(false);
  const [editValue, setEditValue] = useState("");
  // controlMode comes from the parent (persisted per device_key). Falls
  // back to "segments" when the server already has segment state for this
  // device, else "whole". The toggle is purely a UI switch — flipping it
  // doesn't push anything to the device. The device only changes when
  // the user actually adjusts a control.
  const supportsSegments = light.type !== "hue" && (segmentInfo?.sku_table?.[light.sku]?.count || 0) > 0;
  const hasInitialSegmentState = segmentColors && Object.keys(segmentColors).length > 0;
  const effectiveMode = controlMode || (hasInitialSegmentState ? "segments" : "whole");
  const setControlMode = (m) => onControlModeChange && onControlModeChange(m);
  const [selectedSegment, setSelectedSegment] = useState(0);
  const [showScene, setShowScene] = useState(false);
  const [showInfo, setShowInfo] = useState(false);
  // Scene-apply progress for THIS device, so the card can report it in its own
  // header — the mirror of the room header's "Applying…" strip. A segmented
  // apply takes 13+ seconds and the panel's footer is a long way down a tall
  // card (further still on a phone), so the status has to exist somewhere you
  // can see while the panel is scrolled past or closed. Hook is unconditional
  // per the rules of hooks; only segmented Govee devices ever render it.
  const sceneScopeKey = light.type === "hue" ? null : `govee:${goveeSlug(light)}`;
  const [sceneProgress] = useSceneProgress(sceneScopeKey);
  // Color vs tunable-white control. Default "color" (color-first UX).
  const [colorMode, setColorMode] = useState("color");
  // Seed the white slider from the device's reported CT when available.
  const seededKelvin = (() => {
    const ct = light.state?.color_temp;
    if (light.type === "hue") return ct ? Math.round(1000000 / ct) : 2700; // mireds → K
    return ct && ct > 0 ? ct : 2700; // Govee reports Kelvin directly
  })();
  const [whiteKelvin, setWhiteKelvin] = useState(seededKelvin);

  // Sync state when light prop or segment brightness changes
  useEffect(() => {
    setBrightness(segmentBrightness != null ? segmentBrightness : deviceBrightness);
    const c = getInitialColor(light);
    if (c) setLightColor(c);
  }, [light.state?.on, light.state?.brightness, light.state?.hue, light.state?.saturation, light.state?.xy, light.state?.color?.r, light.state?.color?.g, light.state?.color?.b, segmentBrightness]);
  const isOn = light.state?.on ?? false;
  const isReachable = light.state?.reachable ?? true;
  // Why a silent Govee light is silent, from the Pi's status check (v3.75.0):
  // lan_off / quiet / off_network. Only present while it's silent.
  const silentWhy = !isReachable ? light.silent_reason : null;
  const [rechecking, setRechecking] = useState(false);
  const hasColor = light.capabilities?.has_color;
  // Any color light can offer a White (color-temperature) mode. Lights with
  // native tunable white (Hue extended-color, Govee LAN) send a true CT command;
  // color-only lights (e.g. Hue "color lamp") approximate white via RGB.
  const supportsCT = hasColor;
  const nativeCT = light.type === "hue"
    ? !!light.capabilities?.has_color_temp
    : hasColor; // most Govee LAN color devices accept colorTemInKelvin

  // Segment display: show a per-segment color strip when segment colors have been applied.
  // The per-device CONFIGURED count wins — it's the user telling us how many
  // segments this physical device actually has (e.g. a 7-panel Glide Hexa, whose
  // SKU default is the product line's 15-segment max). The SKU table is only the
  // fallback when nothing's been configured. This matches room-map, room-section
  // and the segment debug panel; light-card was the outlier that rendered 15 boxes
  // for a device laid out + scened as 7 (v3.5.2 fix).
  const configuredSegCount = light.ip && segmentInfo?.configured_counts?.[goveeSlug(light)];
  const skuSegCount = light.sku && segmentInfo?.sku_table?.[light.sku]?.count;
  const segCount = configuredSegCount || skuSegCount || 0;
  const hasSegmentColors = segCount > 0 && segmentColors && Object.keys(segmentColors).length > 0;

  const deviceKey = light.type === "hue" ? `hue:${light.id}` : `govee:${goveeSlug(light)}`;
  const nickname = nicknames?.[deviceKey] || "";
  const friendlyName = light.type === "hue"
    ? (light.product_name || light.name || light.model || `Light ${light.id}`)
    : (GOVEE_SKU_NAMES[light.sku] || light.name || light.sku || "Govee Device");
  const modelLine = light.type === "hue"
    ? `Hue · ${light.product_name || light.model}`
    : `Govee · ${light.sku}`;
  const displayName = nickname || friendlyName;
  // What this light is calibrated for (v3.69.0 adds color): white balance (the
  // Globe Lights) and/or colors (the Hex Lights). One badge, one note per kind.
  const cal = light.type !== "hue" ? calibration?.[deviceKey] : null;
  const isCalibrated = !!(cal?.white || cal?.color);
  const calibrationNotes = [
    cal?.white && "White balance: its whites are corrected to match the Hue lights.",
    cal?.color && "Colors: some colors are brighter than others on this light, so green, blue and violet are toned down to match the Hue lights.",
  ].filter(Boolean);
  const dotColor = (hasColor && lightColor)
    ? `rgb(${lightColor.r},${lightColor.g},${lightColor.b})`
    : "#fbbf24";

  const startEdit = () => {
    setEditValue(nickname);
    setEditing(true);
  };

  const saveEdit = () => {
    const val = editValue.trim();
    // Blur fires on every dismissal, so skip the POST when nothing changed.
    if (onNicknameChange && val !== nickname) {
      onNicknameChange(deviceKey, val);
    }
    setEditing(false);
  };

  const clearNickname = () => {
    if (onNicknameChange) {
      onNicknameChange(deviceKey, "");
    }
  };

  return (
    <div style={{
      background: isOn
        ? "linear-gradient(135deg, #2c3a55 0%, #1a2438 100%)"
        : "linear-gradient(135deg, #0c1322 0%, #060a14 100%)",
      borderRadius: 16, padding: isMobile ? 14 : 20,
      // An EXCLUDED light (v3.59.0) wears a dashed border, so a card that will
      // ignore the room's next look says so before you press anything.
      border: excluded ? "1px dashed #64748b" : isOn ? "1px solid #4f5d7a" : "1px solid #1e293b",
      boxShadow: isOn ? "0 0 0 1px rgba(99,102,241,0.18), 0 6px 18px rgba(99,102,241,0.10)" : "none",
      opacity: isReachable ? 1 : 0.5, transition: "all 0.2s ease",
    }}>
      {/* Slim header: status dot + display name + power toggle */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <span style={{
          width: 12, height: 12, borderRadius: "50%", flexShrink: 0,
          background: isOn ? dotColor : "#1e293b",
          boxShadow: isOn ? `0 0 8px ${dotColor}` : "none",
          border: isOn ? "none" : "1px solid #334155",
        }} />
        {/* The NAME ITSELF is the rename affordance (v3.10.0). Renaming used to
            live only inside the "Hue/Govee details" disclosure, whose label
            promises model/IP metadata — so nobody found it and it felt like
            Settings was the only place to rename. Clicking the title is the
            universal pattern, and it matches room rename in Assign Rooms. */}
        {editing ? (
          <div style={{ flex: 1, minWidth: 0, display: "flex", gap: 6, alignItems: "center" }}>
            <input
              type="text" value={editValue}
              onChange={(e) => setEditValue(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") saveEdit(); if (e.key === "Escape") setEditing(false); }}
              onBlur={saveEdit}
              // Select the whole name on open so typing REPLACES it — the
              // rename-a-file behavior people expect. Without this the caret
              // lands at the end and typing appends to the old name.
              onFocus={(e) => e.target.select()}
              placeholder={friendlyName}
              autoFocus
              style={{
                flex: 1, minWidth: 0, padding: "3px 8px", borderRadius: 6,
                border: "1px solid #6366f1", background: "#0f172a",
                color: "#f1f5f9", fontSize: 14, fontWeight: 700, outline: "none",
              }}
            />
            {nickname && (
              <button onMouseDown={(e) => { e.preventDefault(); clearNickname(); setEditing(false); }}
                title="Reset to the default name"
                style={{
                  flexShrink: 0, background: "none", border: "none", cursor: "pointer",
                  color: "#64748b", fontSize: 13, lineHeight: 1, padding: "0 2px",
                }}>&#x2715;</button>
            )}
          </div>
        ) : (
          <button
            onClick={startEdit}
            title="Click to rename"
            style={{
              flex: 1, minWidth: 0, display: "flex", alignItems: "center", gap: 6,
              background: "none", border: "none", padding: 0, cursor: "pointer",
              textAlign: "left", font: "inherit",
            }}
          >
            <span style={{
              minWidth: 0, fontSize: 14, fontWeight: 700,
              color: isOn ? "#f8fafc" : "#94a3b8",
              whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
            }}>{displayName}</span>
            <span style={{ flexShrink: 0, fontSize: 11, color: "#475569", lineHeight: 1 }}>&#x270E;</span>
          </button>
        )}
        {/* Star = pin this light to the Favorites strip at the top of Rooms and
            All Lights (v3.33.0). It sits ON the card because that's where you
            are when you notice you keep hunting for this light — the same
            idiom as click-the-name-to-rename. Optional, so call sites that
            don't manage favorites render no star at all. */}
        {onToggleFavorite && (
          <button
            onClick={(e) => { e.stopPropagation(); onToggleFavorite(); }}
            title={isFavorite ? "Remove from Favorites" : "Pin to Favorites (top of the page)"}
            aria-pressed={!!isFavorite}
            style={{
              flexShrink: 0, background: "none", border: "none", padding: "0 2px",
              cursor: "pointer", lineHeight: 1,
              fontSize: 15, color: isFavorite ? "#fbbf24" : "#475569",
            }}
          >{isFavorite ? "★" : "☆"}</button>
        )}
        {/* Tapping it opens Settings at this light, where calibration is turned on or off. */}
        {isCalibrated && (
          <button
            onClick={(e) => { e.stopPropagation(); onOpenCalibration?.(deviceKey); }}
            title={`Calibrated\n${calibrationNotes.join("\n")}${onOpenCalibration ? "\nTap to change it in Settings" : ""}`}
            aria-label="Calibrated — open in Settings"
            style={{
              flexShrink: 0, fontSize: 13, color: "#fbbf24", lineHeight: 1, padding: "0 2px",
              background: "none", border: "none", cursor: onOpenCalibration ? "pointer" : "default",
            }}>&#x25D0;</button>
        )}
        {/* The OFFLINE badge is itself the recheck control. A Hue light on a wall
            switch reports unreachable while the switch is off; flip it back and the
            bridge sees it at once, but the app only finds out when it asks again.
            Putting the action on the badge means the fix sits exactly where the
            problem is visible — same idiom as click-the-name-to-rename — instead of
            making you hunt for a button in Settings. Falls back to a plain label
            when no handler was passed. */}
        {!isReachable && (onRecheck ? (
          <button
            onClick={(e) => { e.stopPropagation(); setRechecking(true); Promise.resolve(onRecheck(light)).finally(() => setRechecking(false)); }}
            disabled={rechecking}
            title={light.type === "hue"
              ? "Ask the bridge again — use this after switching the light back on at the wall"
              : (silentWhy?.text ? `${silentWhy.text}\nTap to re-scan` : "Re-scan the LAN for this device")}
            style={{
              fontSize: 9, color: "#f87171", fontWeight: 700, textTransform: "uppercase",
              flexShrink: 0, background: "rgba(248,113,113,0.12)",
              border: "1px solid rgba(248,113,113,0.35)", borderRadius: 6,
              padding: "2px 6px", cursor: rechecking ? "wait" : "pointer",
              display: "inline-flex", alignItems: "center", gap: 4, lineHeight: 1.4,
            }}
          >{silentWhy?.state === "lan_off" ? "LAN off" : "offline"} <span style={{ fontSize: 10 }}>{rechecking ? "…" : "↻"}</span></button>
        ) : (
          <span title={silentWhy?.text || undefined}
            style={{ fontSize: 9, color: "#f87171", fontWeight: 700, textTransform: "uppercase", flexShrink: 0 }}>
            {silentWhy?.state === "lan_off" ? "LAN off" : "offline"}</span>
        ))}
        <button
          onClick={() => onControl(light, { on: !isOn })}
          style={{
            width: 44, height: 26, borderRadius: 13, border: "none", flexShrink: 0,
            background: isOn ? "#6366f1" : "#334155",
            cursor: "pointer", position: "relative", transition: "background 0.2s",
          }}
        >
          <div style={{
            width: 20, height: 20, borderRadius: "50%", background: "#fff",
            position: "absolute", top: 3, left: isOn ? 21 : 3, transition: "left 0.2s ease",
          }} />
        </button>
      </div>

      {/* Why it's silent, when the Pi could tell (v3.75.0). "Offline" alone sent
          people to the wall switch for a bulb that had power and was refusing
          local control, which only the Govee app can fix. */}
      {silentWhy?.text && (
        <div style={{
          marginTop: -4, marginBottom: 10, padding: isMobile ? "7px 10px" : "6px 10px",
          borderRadius: 8, fontSize: isMobile ? 11 : 12, lineHeight: 1.4,
          background: silentWhy.state === "lan_off" ? "rgba(251,191,36,0.10)" : "rgba(248,113,113,0.08)",
          border: `1px solid ${silentWhy.state === "lan_off" ? "rgba(251,191,36,0.35)" : "rgba(248,113,113,0.3)"}`,
          color: silentWhy.state === "lan_off" ? "#fcd34d" : "#fca5a5",
        }}>{silentWhy.text}</div>
      )}

      {/* Exclude from the room's looks (v3.59.0). Only where the card sits in a
          ROOM (the room view passes onToggleExclude; All Lights and Favorites
          don't, since there's no room look there to be excluded from). Its own
          row: the header is already name + star + power. */}
      {onToggleExclude && (
        <div style={{
          display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap",
          marginTop: -4, marginBottom: 10,
        }}>
          <button onClick={(e) => { e.stopPropagation(); onToggleExclude(); }}
            aria-pressed={!!excluded}
            title={excluded
              ? "Include this light in the room's looks again"
              : "Exclude: keep this light as it is when the room's look changes (power and schedules still reach it)"}
            style={{
              padding: isMobile ? "5px 10px" : "3px 9px", borderRadius: 6, cursor: "pointer",
              border: `1px solid ${excluded ? "#94a3b8" : "#334155"}`,
              background: excluded ? "rgba(148,163,184,0.16)" : "transparent",
              color: excluded ? "#e2e8f0" : "#64748b",
              fontSize: 11, fontWeight: 600, whiteSpace: "nowrap",
            }}>{excluded ? "Excluded ✓" : "Exclude"}</button>
          {excluded && (
            <span style={{ fontSize: 11, color: "#94a3b8", lineHeight: 1.35, flex: "1 1 160px", minWidth: 0 }}>
              Keeps its look when the room changes.
            </span>
          )}
        </div>
      )}

      {/* Live scene status, directly under the name. Deliberately OUTSIDE the
          scene panel and outside the segments gate — it's the one thing about
          this card that changes on its own, and it stays useful when the panel
          is shut. Same intent as the room header's "Applying…" strip. */}
      {sceneProgress.active && (
        <div style={{
          marginBottom: 10, padding: "7px 9px", borderRadius: 8,
          background: "rgba(99,102,241,0.12)", border: "1px solid #4f5d7a",
        }}>
          <div style={{
            fontSize: 9, fontWeight: 800, color: "#a5b4fc", letterSpacing: 0.5,
            textTransform: "uppercase", marginBottom: 4,
          }}>Applying scene</div>
          <SceneProgressBar progress={sceneProgress} compact />
        </div>
      )}

      {/* Whole / Segments mode toggle — outside the isOn gate so the user
          can switch modes while the light is off (e.g. set up segments
          before turning the device on). */}
      {supportsSegments && hasColor && (
        <div style={{
          display: "flex", gap: 4, marginBottom: 8,
          background: "#0f172a", borderRadius: 8, padding: 3,
          border: "1px solid #1e293b",
        }}>
          {["whole", "segments"].map(m => (
            <button
              key={m}
              onClick={() => setControlMode(m)}
              style={{
                flex: 1, padding: "6px 10px", borderRadius: 6, border: "none",
                background: effectiveMode === m ? "#6366f1" : "transparent",
                color: effectiveMode === m ? "#fff" : "#94a3b8",
                fontSize: 11, fontWeight: 600, cursor: "pointer",
              }}
            >{m === "whole" ? "Whole light" : "Segments"}</button>
          ))}
        </div>
      )}

      {/* Scene fill — controls how room scenes paint this device's
          segments. Only meaningful when in Segments mode. */}
      {supportsSegments && hasColor && effectiveMode === "segments" && (
        <div style={{ marginBottom: 12 }}>
          <div style={{ fontSize: 10, color: "#64748b", marginBottom: 4 }}>Scene fill:</div>
          <div style={{
            display: "flex", gap: 3, background: "#0f172a", borderRadius: 8,
            padding: 3, border: "1px solid #1e293b",
          }}>
            {SCENE_FILL_MODES.map(opt => {
              const active = (segmentFillMode || "follow") === opt.key;
              return (
                <button key={opt.key}
                  onClick={() => onSegmentFillModeChange && onSegmentFillModeChange(opt.key)}
                  title={opt.title}
                  style={{
                    flex: 1, padding: "5px 8px", borderRadius: 5, border: "none",
                    background: active ? "#6366f1" : "transparent",
                    color: active ? "#fff" : "#94a3b8",
                    fontSize: 10, fontWeight: 600, cursor: "pointer",
                  }}
                >{opt.label}</button>
              );
            })}
          </div>
        </div>
      )}

      <Slider
            label="Brightness" value={brightness} min={0} max={100}
            valueLabel={!brightnessKnown && segmentBrightness == null && !brightnessTouched ? "—" : undefined}
            onChange={(v) => {
              setBrightnessTouched(true);
              setBrightness(v);
              if (light.type === "hue") {
                // With the light off, remember the level for its next power-on
                // instead of sending it — see room-section's applyRoomBrightness.
                onControl(light, { brightness: Math.round(v * 254 / 100),
                                   ...(light.state?.on ? {} : { defer: true }) });
              } else if (effectiveMode === "segments" && supportsSegments) {
                // Segment mode: scale segment colors via the segments
                // brightness endpoint so per-segment colors are preserved.
                api("/govee/segments-brightness", {
                  method: "POST",
                  body: JSON.stringify({
                    ip: light.ip, sku: light.sku, brightness: v,
                    device_mac: light.mac,
                  }),
                  headers: { "Content-Type": "application/json" },
                }).catch(e => console.warn("[LightCard] segments-brightness failed:", e));
              } else {
                // Whole-light mode: standard LAN brightness. This clears
                // server segment state via the control endpoint.
                onControl(light, { brightness: v,
                                   ...(light.state?.on ? {} : { defer: true }) });
              }
            }}
            color="#fbbf24" unit="%"
          />

          {hasColor && effectiveMode === "whole" && (
            <div>
              {supportsCT && (
                <div style={{
                  display: "flex", gap: 4, marginBottom: 10,
                  background: "#0f172a", borderRadius: 6, padding: 3,
                }}>
                  {[
                    { key: "color", label: "Color" },
                    { key: "white", label: "White" },
                  ].map(opt => {
                    const active = colorMode === opt.key;
                    return (
                      <button key={opt.key}
                        onClick={() => setColorMode(opt.key)}
                        style={{
                          flex: 1, padding: "5px 8px", borderRadius: 5, border: "none",
                          background: active ? "#6366f1" : "transparent",
                          color: active ? "#fff" : "#94a3b8",
                          fontSize: 11, fontWeight: 600, cursor: "pointer",
                        }}
                      >{opt.label}</button>
                    );
                  })}
                </div>
              )}
              {colorMode === "white" && supportsCT ? (
                <ColorTempSlider
                  kelvin={whiteKelvin}
                  onChange={(k) => {
                    setWhiteKelvin(k);
                    if (!nativeCT) {
                      const rgb = kelvinToRGB(k);
                      setLightColor(rgb);
                      onControl(light, { on: true, ...rgb });
                    } else if (light.type === "hue") {
                      onControl(light, { on: true, color_temp: kelvinToMired(k) });
                    } else {
                      onControl(light, { on: true, color_temp_kelvin: k });
                    }
                  }}
                />
              ) : (
                <ColorPicker
                  size={130}
                  compact={true}
                  sourceLabel={displayName}
                  currentColor={lightColor}
                  onColorSelect={(r, g, b) => {
                    setLightColor({ r, g, b });
                    onControl(light, { r, g, b });
                  }}
                  favorites={favorites}
                  onFavoritesChange={onFavoritesChange}
                />
              )}
            </div>
          )}

          {hasColor && effectiveMode === "segments" && supportsSegments && (
            <div>
              {/* Segment-count stepper: Govee's API doesn't report the real panel
                  count (a Glide Hexa returns the line's 15-segment max no matter how
                  many hexagons are attached), so let the user set their actual count.
                  Drives configured_counts, which every count consumer respects. */}
              {onSegmentCountChange && (
                <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                  <span style={{ fontSize: 10, color: "#64748b" }}>Segments on this device:</span>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <button
                      onClick={() => onSegmentCountChange(light, Math.max(1, segCount - 1))}
                      disabled={segCount <= 1}
                      title="One fewer segment"
                      style={{ width: 24, height: 24, borderRadius: 6, border: "1px solid #334155", background: "transparent", color: segCount <= 1 ? "#475569" : "#a5b4fc", fontSize: 16, fontWeight: 700, cursor: segCount <= 1 ? "default" : "pointer", lineHeight: 1, padding: 0 }}
                    >−</button>
                    <span style={{ fontSize: 13, fontWeight: 700, color: "#e2e8f0", minWidth: 18, textAlign: "center" }}>{segCount}</span>
                    <button
                      onClick={() => onSegmentCountChange(light, Math.min(30, segCount + 1))}
                      disabled={segCount >= 30}
                      title="One more segment"
                      style={{ width: 24, height: 24, borderRadius: 6, border: "1px solid #334155", background: "transparent", color: segCount >= 30 ? "#475569" : "#a5b4fc", fontSize: 16, fontWeight: 700, cursor: segCount >= 30 ? "default" : "pointer", lineHeight: 1, padding: 0 }}
                    >+</button>
                  </div>
                  <span style={{ fontSize: 9, color: "#475569" }}>match your actual panel count</span>
                </div>
              )}
              {/* Scenes for ONE light (v3.34.0). Everything below this button
                  paints a single segment at a time, which is minutes of work
                  for a 7-panel rainbow — and the palette/teams/flags libraries
                  were room-only until now. Sits above the per-segment editor
                  because it's the faster answer to the same question. */}
              {segCount > 1 && (
                <button
                  onClick={() => {
                    if (!showScene) trackUse("open", { s: "light-scene", key: deviceKey });
                    setShowScene(!showScene);
                  }}
                  style={{
                    width: "100%", marginBottom: 8, padding: "7px 10px", borderRadius: 8,
                    border: `1px solid ${showScene ? "#6366f1" : "#334155"}`,
                    background: showScene ? "rgba(99,102,241,0.18)" : "transparent",
                    color: showScene ? "#c7d2fe" : "#a5b4fc",
                    fontSize: 11, fontWeight: 700, cursor: "pointer",
                    display: "flex", alignItems: "center", justifyContent: "center", gap: 6,
                  }}
                >
                  <span>&#127752;</span>
                  {showScene ? "Hide scenes" : "Scenes — rainbow, palettes, teams…"}
                </button>
              )}
              {showScene && segCount > 1 && (
                <LightScenePanel
                  light={light} segCount={segCount}
                  segmentColors={segmentColors} segmentInfo={segmentInfo}
                  segmentBrightness={segmentBrightness}
                  nicknames={nicknames} roomName={roomName} favorites={favorites}
                  onClose={() => setShowScene(false)}
                  onApplied={onSegmentStateRefresh}
                />
              )}
              <div style={{ fontSize: 10, color: "#64748b", marginBottom: 6 }}>
                Tap a segment to edit, then pick a color below
              </div>
              <div style={{ display: "flex", gap: 5, flexWrap: "wrap", marginBottom: 10 }}>
                {Array.from({ length: segCount }, (_, i) => {
                  const c = segmentColors?.[i];
                  const isSel = i === selectedSegment;
                  return (
                    <button key={i}
                      onClick={() => setSelectedSegment(i)}
                      style={{
                        display: "flex", flexDirection: "column", alignItems: "center", gap: 2,
                        background: "transparent", border: "none", cursor: "pointer", padding: 0,
                      }}
                    >
                      <div style={{
                        width: 26, height: 26, borderRadius: 6,
                        background: c ? `rgb(${c.r},${c.g},${c.b})` : "#1e293b",
                        border: isSel ? "2px solid #a5b4fc" : "1px solid rgba(255,255,255,0.15)",
                        boxShadow: isSel ? "0 0 8px rgba(165,180,252,0.55)" : "none",
                        transition: "all 0.12s",
                      }} />
                      <span style={{
                        fontSize: 9, fontWeight: isSel ? 700 : 500,
                        color: isSel ? "#a5b4fc" : "#64748b",
                      }}>
                        {String.fromCharCode(65 + i)}
                      </span>
                    </button>
                  );
                })}
              </div>
              <ColorPicker
                size={130}
                compact={true}
                sourceLabel={`${displayName} · Segment ${String.fromCharCode(65 + selectedSegment)}`}
                currentColor={segmentColors?.[selectedSegment] || lightColor}
                onColorSelect={(r, g, b) => {
                  api("/govee/segment-control", {
                    method: "POST",
                    body: JSON.stringify({
                      ip: light.ip, sku: light.sku, device_mac: light.mac,
                      segment_idx: selectedSegment, r, g, b,
                    }),
                    headers: { "Content-Type": "application/json" },
                  })
                    .then(() => onSegmentStateRefresh && onSegmentStateRefresh())
                    .catch(e => console.warn("[LightCard] segment-control failed:", e));
                }}
                favorites={favorites}
                onFavoritesChange={onFavoritesChange}
              />
            </div>
          )}

      {/* Details disclosure: model/IP/MAC metadata only. Nickname editing moved
          OUT of here (v3.10.0) — it lived behind a label promising hardware
          details, so it was effectively undiscoverable. Rename is now the card
          title itself. Don't put naming back in here. */}
      <button
        onClick={() => setShowInfo(!showInfo)}
        style={{
          marginTop: 12, background: "none", border: "none", cursor: "pointer", padding: 0,
          color: "#475569", fontSize: 10, fontWeight: 600,
          display: "flex", alignItems: "center", gap: 4,
        }}
      >
        <span style={{ transform: showInfo ? "rotate(90deg)" : "none", transition: "transform .15s", display: "inline-block" }}>&#x25B8;</span>
        {light.type === "hue" ? "Hue" : "Govee"} details
      </button>
      {showInfo && (
        <div style={{ marginTop: 8, borderTop: "1px solid rgba(51,65,85,0.5)", paddingTop: 8 }}>
          {/* Permanent friendly name + model line. When a nickname is set, this
              is where you can still see the real device name underneath it. */}
          <div style={{ fontSize: 12, fontWeight: 600, color: "#cbd5e1" }}>{friendlyName}</div>
          <div style={{ fontSize: 11, color: "#64748b", marginTop: 2 }}>
            {modelLine}
            {roomName && <span style={{ color: "#6366f1", marginLeft: 6 }}>&middot; {roomName}</span>}
          </div>
          {light.ip && <div style={{ fontSize: 10, color: "#475569", marginTop: 1, fontFamily: "monospace" }}>{light.ip}</div>}
          {light.mac && <div style={{ fontSize: 10, color: "#475569", marginTop: 1, fontFamily: "monospace" }}>{light.mac}</div>}
          {/* Spelled out here as well as in the ◐ badge's tooltip: a phone has no hover. */}
          {isCalibrated && (
            <div style={{ marginTop: 8 }}>
              <div style={{ fontSize: 11, fontWeight: 700, color: "#fbbf24" }}>
                &#x25D0; Calibrated
                {onOpenCalibration && (
                  <button onClick={(e) => { e.stopPropagation(); onOpenCalibration(deviceKey); }} style={{
                    marginLeft: 8, padding: 0, background: "none", border: "none",
                    color: "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: "pointer",
                  }}>Change in Settings →</button>
                )}
              </div>
              {calibrationNotes.map(n => (
                <div key={n} style={{ fontSize: 11, color: "#94a3b8", marginTop: 2, lineHeight: 1.4 }}>{n}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// A Kasa switch as a light (v3.72.0): it only turns on and off, so the card is
// the LightCard's header and nothing more — name (click to rename), power, and
// a line saying what it is. No level, no color: a switch can't do either, and a
// disabled slider would only promise something it can't keep.
function KasaLightCard(props) {
  const { device } = props;
  return (
    <HeaderLightCard {...props} deviceKey={`kasa:${device.slug}`}
      offlineTitle="The switch didn't answer on the network"
      subtitle={<>On/Off only · Kasa {device.model ? device.model.replace(/\(.*\)$/, "") : "switch"}
        {" · "}follows the room's power</>} />
  );
}

// The LightCard's header as a card of its own: name (click to rename), star,
// power, a line saying what it is, and an optional body. Kasa switches render it
// bare; AiDot lights add their level and color controls as `children` (v3.76.0).
function HeaderLightCard({ device, deviceKey, nickname, onNicknameChange, onControl, isFavorite,
                           onToggleFavorite, subtitle, offlineTitle, children }) {
  const isMobile = useIsMobile();
  const [editing, setEditing] = useState(false);
  const [editValue, setEditValue] = useState("");
  const isOn = !!device.state?.on;
  const reachable = device.state?.reachable !== false;
  const displayName = nickname || device.name;
  const saveEdit = () => {
    const v = editValue.trim();
    if (v !== (nickname || "")) onNicknameChange?.(deviceKey, v);
    setEditing(false);
  };
  return (
    <div style={{
      background: isOn
        ? "linear-gradient(135deg, #2c3a55 0%, #1a2438 100%)"
        : "linear-gradient(135deg, #0c1322 0%, #060a14 100%)",
      borderRadius: 16, padding: isMobile ? 14 : 20,
      border: isOn ? "1px solid #4f5d7a" : "1px solid #1e293b",
      boxShadow: isOn ? "0 0 0 1px rgba(99,102,241,0.18), 0 6px 18px rgba(99,102,241,0.10)" : "none",
      opacity: reachable ? 1 : 0.5, transition: "all 0.2s ease",
    }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <span style={{
          width: 12, height: 12, borderRadius: "50%", flexShrink: 0,
          background: isOn ? "#fbbf24" : "#1e293b",
          boxShadow: isOn ? "0 0 8px #fbbf24" : "none",
          border: isOn ? "none" : "1px solid #334155",
        }} />
        {editing ? (
          <input type="text" value={editValue} autoFocus
            onChange={(e) => setEditValue(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") saveEdit(); if (e.key === "Escape") setEditing(false); }}
            onBlur={saveEdit} onFocus={(e) => e.target.select()}
            placeholder={device.name}
            style={{
              flex: 1, minWidth: 0, padding: "3px 8px", borderRadius: 6,
              border: "1px solid #6366f1", background: "#0f172a",
              color: "#f1f5f9", fontSize: 14, fontWeight: 700, outline: "none",
            }} />
        ) : (
          <button onClick={() => { setEditValue(displayName); setEditing(true); }} title="Click to rename"
            style={{
              flex: 1, minWidth: 0, display: "flex", alignItems: "center", gap: 6,
              background: "none", border: "none", padding: 0, cursor: "pointer",
              textAlign: "left", font: "inherit",
            }}>
            <span style={{
              minWidth: 0, fontSize: 14, fontWeight: 700, color: isOn ? "#f8fafc" : "#94a3b8",
              whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis",
            }}>{displayName}</span>
            <span style={{ flexShrink: 0, fontSize: 11, color: "#475569", lineHeight: 1 }}>&#x270E;</span>
          </button>
        )}
        {onToggleFavorite && (
          <button onClick={(e) => { e.stopPropagation(); onToggleFavorite(); }}
            title={isFavorite ? "Remove from Favorites" : "Pin to Favorites (top of the page)"}
            aria-pressed={!!isFavorite}
            style={{ flexShrink: 0, background: "none", border: "none", padding: "0 2px", cursor: "pointer",
                     lineHeight: 1, fontSize: 15, color: isFavorite ? "#fbbf24" : "#475569" }}
          >{isFavorite ? "★" : "☆"}</button>
        )}
        {!reachable && (
          <span title={offlineTitle}
            style={{ fontSize: 9, color: "#f87171", fontWeight: 700, textTransform: "uppercase", flexShrink: 0 }}>offline</span>
        )}
        <button onClick={() => onControl(device, !isOn)}
          aria-label={isOn ? `Turn ${displayName} off` : `Turn ${displayName} on`}
          style={{
            width: 44, height: 26, borderRadius: 13, border: "none", flexShrink: 0,
            background: isOn ? "#6366f1" : "#334155",
            cursor: "pointer", position: "relative", transition: "background 0.2s",
          }}>
          <div style={{
            width: 20, height: 20, borderRadius: "50%", background: "#fff",
            position: "absolute", top: 3, left: isOn ? 21 : 3, transition: "left 0.2s ease",
          }} />
        </button>
      </div>
      <div style={{ fontSize: 11, color: "#64748b", marginTop: 8, marginLeft: 22, lineHeight: 1.4 }}>
        {subtitle}
      </div>
      {children}
    </div>
  );
}

// An AiDot light (v3.76.0): power, level, a color and a white, over the light's own
// local protocol. `onCommand(device, cmd)` takes {on} | {brightness} | {r,g,b} |
// {color_temp_kelvin}. No segments, scenes or light shows yet: in a room it follows
// the room's power, level, whites and single colors, and a scene only turns it on.
function AidotLightCard({ device, nickname, onNicknameChange, onCommand, isFavorite, onToggleFavorite,
                          favorites, onFavoritesChange }) {
  const st = device.state || {};
  const [colorMode, setColorMode] = useState(st.color_temp && !st.color ? "white" : "color");
  const [color, setColor] = useState(st.color || { r: 255, g: 180, b: 100 });
  const [kelvin, setKelvin] = useState(st.color_temp || 2700);
  useEffect(() => { if (st.color) setColor(st.color); }, [st.color?.r, st.color?.g, st.color?.b]);
  useEffect(() => { if (st.color_temp) setKelvin(st.color_temp); }, [st.color_temp]);
  const displayName = nickname || device.name;
  const kmin = Math.max(CT_MIN_K, device.cct_min || 2700);
  const kmax = Math.min(CT_MAX_K, device.cct_max || 6500);
  const noKey = device.has_key === false;
  return (
    <HeaderLightCard device={device} deviceKey={`aidot:${device.slug}`} nickname={nickname}
      onNicknameChange={onNicknameChange} isFavorite={isFavorite} onToggleFavorite={onToggleFavorite}
      onControl={(d, on) => onCommand(d, { on })}
      offlineTitle="The light didn't answer on the network"
      subtitle={<>AiDot {device.name && device.name !== displayName ? device.name : "light"}
        {(() => {
          const cap = device.max_level || 100;
          const cc = device.color_cal || { max_level: cap, green: 100, blue: 100 };
          if (cap >= 100 && cc.max_level >= 100 && cc.green >= 100 && cc.blue >= 100) return null;
          const tone = cc.green < 100 || cc.blue < 100 ? `, green ${cc.green}% and blue ${cc.blue}% of that` : "";
          return (
            <span title={`Calibrated brightness: 100% here is ${cap}% of the light's own maximum for whites and ${cc.max_level}% for colors${tone}. Change it in Settings → AiDot Lights.`}
              style={{ color: "#fbbf24" }}>{" · "}◐ Calibrated</span>);
        })()}
        {" · "}follows its room's power, level, whites, colors and scenes</>}>
      {noKey ? (
        <div style={{ marginTop: 10, fontSize: 11, color: "#fcd34d", background: "rgba(251,191,36,0.10)",
                      borderRadius: 8, padding: "6px 10px", lineHeight: 1.4 }}>
          No key for this light: sign in to AiDot in Settings → AiDot Lights.
        </div>
      ) : (
        <div style={{ marginTop: 12 }}>
          <Slider label="Brightness" value={st.brightness ?? 100} min={1} max={100}
            valueLabel={st.brightness == null ? "—" : undefined}
            onChange={(v) => onCommand(device, { brightness: v })} color="#fbbf24" unit="%" />
          {(device.rgbw || device.cct) && (
            <div>
              {device.rgbw && device.cct && (
                <div style={{ display: "flex", gap: 4, marginBottom: 10, background: "#0f172a",
                              borderRadius: 6, padding: 3 }}>
                  {[{ key: "color", label: "Color" }, { key: "white", label: "White" }].map(opt => (
                    <button key={opt.key} onClick={() => setColorMode(opt.key)}
                      style={{ flex: 1, padding: "5px 8px", borderRadius: 5, border: "none",
                               background: colorMode === opt.key ? "#6366f1" : "transparent",
                               color: colorMode === opt.key ? "#fff" : "#94a3b8",
                               fontSize: 11, fontWeight: 600, cursor: "pointer" }}>{opt.label}</button>
                  ))}
                </div>
              )}
              {(colorMode === "white" || !device.rgbw) ? (
                <ColorTempSlider kelvin={Math.max(kmin, Math.min(kmax, kelvin))} min={kmin} max={kmax}
                  onChange={(k) => { setKelvin(k); onCommand(device, { on: true, color_temp_kelvin: k }); }} />
              ) : (
                <ColorPicker size={130} compact={true} sourceLabel={displayName} currentColor={color}
                  onColorSelect={(r, g, b) => { setColor({ r, g, b }); onCommand(device, { on: true, r, g, b }); }}
                  favorites={favorites} onFavoritesChange={onFavoritesChange} />
              )}
            </div>
          )}
        </div>
      )}
    </HeaderLightCard>
  );
}
