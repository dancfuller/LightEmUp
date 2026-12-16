// 30-minute time slots for the night-window dropdowns: { value:"HH:MM", label:"h:MM AM/PM" }.
const NIGHT_TIME_OPTIONS = Array.from({ length: 48 }, (_, i) => {
  const h = Math.floor(i / 2), m = i % 2 ? 30 : 0;
  const value = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  const h12 = h % 12 === 0 ? 12 : h % 12;
  const label = `${h12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
  return { value, label };
});

// ─── Settings → Power Recovery ────────────────────────────────────────────────
// After a power outage the Pi reboots and (on a genuine fresh boot) the backend
// either replays the last-known lighting or, overnight, forces everything off —
// see _apply_power_recovery in main.py. This card just persists the preference;
// it auto-saves each change (no Save button, per the save-consistency audit).
function PowerRecoveryCard({ settings, onChange, isMobile }) {
  const mode = settings.mode || "resume_unless_night";
  const nightStart = settings.night_start || "22:00";
  const nightEnd = settings.night_end || "07:00";

  // The window is wall-clock local time — the hub compares it against its own
  // local clock, which follows DST automatically (10 PM is always 10 PM). Surface
  // the browser's zone so the user knows there's no UTC/offset surprise. The hub
  // sits on the same LAN in the same house, so its zone matches the browser's.
  let tzLabel = "";
  try {
    const tzName = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    const parts = new Date().toLocaleTimeString("en-US", { timeZoneName: "short" }).split(" ");
    const tzAbbr = parts[parts.length - 1] || "";
    tzLabel = [tzAbbr, tzName].filter(Boolean).join(" · ");
  } catch (e) { /* older browser — just omit the zone */ }

  const MODES = [
    { value: "resume_unless_night", title: "Resume Lighting Unless Overnight",
      desc: "During the day, put each light back to the last look LightEmUp set on it — a light it has never set is left however it comes back on. If power is restored overnight, keep every light off." },
    { value: "resume_always", title: "Resume Previous Lighting",
      desc: "Always put each light back to the last look LightEmUp set on it, whatever the time. A light it has never set is left however it comes back on." },
    { value: "off", title: "Do Nothing",
      desc: "Leave the lights however they come back on after power returns." },
  ];

  const timeSelect = (value, onPick) => (
    <select value={value} onChange={(e) => onPick(e.target.value)}
      style={{
        padding: "6px 8px", borderRadius: 8, border: "1px solid #334155",
        background: "#0f172a", color: "#e2e8f0", fontSize: 13, fontWeight: 600,
        cursor: "pointer", outline: "none",
      }}>
      {NIGHT_TIME_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  );

  return (
    <div style={{ background: "#1e293b", borderRadius: 16, padding: isMobile ? 16 : 20, border: "1px solid #334155", marginBottom: 16 }}>
      <h3 style={{ fontSize: 15, fontWeight: 600, color: "#e2e8f0", margin: 0, marginBottom: 6 }}>Power Recovery</h3>
      <div style={{ fontSize: 12, color: "#64748b", marginBottom: 12, lineHeight: 1.5 }}>
        After a power outage, when the hub reboots it can bring your lights back gracefully instead of blasting them all on — especially in the middle of the night. A normal restart or reboot leaves your lights exactly as they were (your lights don't lose power when the hub reboots); only a real power outage triggers the rules below. (Lightning storms are never resumed.)
      </div>

      {/* The honest caveat, learned from a real outage. This feature reads as
          "the hub restores my lights" until you watch it happen and see the
          lights snap on by themselves a minute before the hub can say anything.
          Better to state the gap here than to let it be discovered as a bug —
          and the fix is in the lights' own apps, which the user has to be told
          about because nothing in LightEmUp can reach that setting. */}
      <div style={{
        fontSize: 12, color: "#94a3b8", lineHeight: 1.55, marginBottom: 14,
        background: "rgba(251,191,36,0.07)", border: "1px solid rgba(251,191,36,0.25)",
        borderRadius: 10, padding: isMobile ? 10 : 12,
      }}>
        <div style={{ color: "#fbbf24", fontWeight: 700, marginBottom: 4 }}>
          This can't be perfect on its own
        </div>
        The instant power returns, your lights do whatever their <em>own</em> hardware is set to do
        — usually snapping to full brightness — and they do it immediately. The hub can't say anything
        until it has finished booting and reconnected, a minute or two later. So the real sequence is:
        lights come back by themselves → hub boots → the rule below is applied.
        <div style={{ marginTop: 8 }}>
          <strong style={{ color: "#e2e8f0" }}>To close the gap:</strong> in the Hue and Govee apps,
          set each light's power-on behavior to come back <strong style={{ color: "#e2e8f0" }}>off</strong>
          {" "}(Hue calls it "Power-on behavior"; Govee has a similar per-device setting). Then the lights
          wait in the dark and LightEmUp performs the whole recovery. If a light only offers
          "last state", that's the next best thing.
        </div>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {MODES.map(m => {
          const active = mode === m.value;
          return (
            <button key={m.value} onClick={() => onChange({ mode: m.value })}
              style={{
                textAlign: "left", padding: isMobile ? 12 : 14, borderRadius: 12, cursor: "pointer",
                border: `1px solid ${active ? "#6366f1" : "#334155"}`,
                background: active ? "rgba(99,102,241,0.12)" : "transparent",
              }}>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span style={{
                  width: 16, height: 16, borderRadius: "50%", flexShrink: 0,
                  border: `2px solid ${active ? "#818cf8" : "#475569"}`,
                  background: active ? "#6366f1" : "transparent",
                  boxShadow: active ? "inset 0 0 0 3px #1e293b" : "none",
                }} />
                <span style={{ fontSize: 13, fontWeight: 700, color: active ? "#c7d2fe" : "#e2e8f0" }}>{m.title}</span>
              </div>
              <div style={{ fontSize: 12, color: "#94a3b8", marginTop: 4, marginLeft: 24, lineHeight: 1.4 }}>{m.desc}</div>
            </button>
          );
        })}
      </div>

      {mode === "resume_unless_night" && (
        <div style={{ marginTop: 14, paddingTop: 14, borderTop: "1px solid #334155" }}>
          <div style={{ fontSize: 11, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.5, marginBottom: 8 }}>Overnight window — outage stays off</div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span style={{ fontSize: 13, color: "#94a3b8" }}>From</span>
            {timeSelect(nightStart, (v) => onChange({ night_start: v }))}
            <span style={{ fontSize: 13, color: "#94a3b8" }}>to</span>
            {timeSelect(nightEnd, (v) => onChange({ night_end: v }))}
          </div>
          <div style={{ fontSize: 11, color: "#64748b", marginTop: 8, lineHeight: 1.5 }}>
            🕓 Your local time{tzLabel ? ` (${tzLabel})` : ""}. Adjusts automatically for daylight saving.
          </div>
        </div>
      )}
    </div>
  );
}

// ─── Settings → Leave it when someone else changes it (v3.71.0) ──────────────
// After LightEmUp sets a room's Hue lights it reads them back a few times and
// re-sends any that didn't take. The bridge can't say WHO changed a light, so an
// Alexa "turn the bedroom lights off" right after the sunset schedule read as a
// missed command and got switched back on (backend `_hue_leave_alone`). On here
// = a change that reached every light in the room is left alone; a partial miss
// is still fixed. Only rooms with Hue lights are listed: Govee is checked within
// seconds, too fast to meet a person.
function LeaveChangesCard({ rooms, value, onChange, isMobile }) {
  const names = Object.keys(rooms || {})
    .filter(r => ((rooms[r] || {}).hue_light_ids || []).length > 0)
    .sort((a, b) => a.localeCompare(b));
  return (
    <div style={{ background: "#1e293b", borderRadius: 16, padding: isMobile ? 16 : 20, border: "1px solid #334155", marginBottom: 16 }}>
      <h3 style={{ fontSize: 15, fontWeight: 600, color: "#e2e8f0", margin: 0, marginBottom: 6 }}>Leave It When Someone Else Changes It</h3>
      <div style={{ fontSize: 12, color: "#64748b", marginBottom: 12, lineHeight: 1.5 }}>
        After LightEmUp sets a room, it checks its Hue lights a few times over the next few minutes and
        re-sends to any that didn't take. The Hue bridge can't tell it who changed a light, so turning a room
        off with Alexa, Google or the Hue app right after a schedule can look like a missed command, and the
        lights come back on. Turn this on for a room and a change that reaches <strong style={{ color: "#94a3b8" }}>every</strong> light
        in it is left alone. A light that alone missed the command is still fixed.
        <div style={{ marginTop: 6 }}>
          In every room, LightEmUp re-sends at most once to a room someone keeps changing back.
        </div>
      </div>
      {names.length === 0 ? (
        <div style={{ fontSize: 12, color: "#64748b" }}>No rooms with Hue lights yet.</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          {names.map(r => {
            const on = !!(value || {})[r];
            const count = ((rooms[r] || {}).hue_light_ids || []).length;
            return (
              <div key={r} style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap",
                                    padding: "8px 10px", borderRadius: 10, background: "#0f172a",
                                    border: `1px solid ${on ? "rgba(99,102,241,0.5)" : "#1e293b"}` }}>
                <span style={{ flex: "1 1 140px", fontSize: 13, fontWeight: 600, color: "#e2e8f0" }}>
                  {r}
                  <span style={{ fontSize: 11, fontWeight: 500, color: "#64748b", marginLeft: 6 }}>
                    {count} Hue light{count === 1 ? "" : "s"}
                  </span>
                </span>
                <button onClick={() => onChange(r, !on)}
                  aria-pressed={on}
                  title={on ? "On: a change to every light here is left alone" : "Off: every light that differs is re-sent"}
                  style={{
                    padding: "6px 14px", borderRadius: 8, border: "none", cursor: "pointer",
                    fontSize: 12, fontWeight: 700, minWidth: 56,
                    background: on ? "#6366f1" : "#334155", color: on ? "#fff" : "#94a3b8",
                  }}>{on ? "On" : "Off"}</button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ─── Govee status check (v3.65.0) ────────────────────────────────────────────
// Settings → Govee Devices: how often the Pi re-reads every Govee light in the
// background, so a room Alexa or Google Home switched shows right the moment the
// app opens. The check itself runs on the Pi (main.py _govee_status_loop).
function GoveeStatusCheck({ isMobile }) {
  const [info, setInfo] = useState(null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    api("/govee/status-refresh").then(setInfo).catch(() => setErr("Couldn't load"));
  }, []);
  if (!info) return err ? <div style={{ fontSize: 11, color: "#f87171", marginBottom: 10 }}>{err}</div> : null;
  const change = (minutes) => {
    const prev = info.minutes;
    setInfo(i => ({ ...i, minutes }));
    setErr(null);
    api("/govee/status-refresh", { method: "POST", body: JSON.stringify({ minutes }) })
      .catch(e => { setInfo(i => ({ ...i, minutes: prev })); setErr(`Not saved: ${e.message}`); });
  };
  const last = info.last;
  let summary = null;
  if (last?.skipped) summary = `Last check skipped (${last.skipped}).`;
  else if (last) {
    const bits = [`${last.read} read`];
    bits.push(last.changed.length ? `${last.changed.length} had changed (${last.changed.join(", ")})` : "none had changed");
    if (last.missed?.length) bits.push(`${last.missed.length} didn't take LightEmUp's last command (${last.missed.join(", ")})`);
    if (last.silent.length) bits.push(`${last.silent.length} didn't answer`);
    summary = `Last check ${relativeTime(last.at)}: ${bits.join(" · ")}.`;
  }
  return (
    <div style={{ background: "#0f172a", border: "1px solid #334155", borderRadius: 10, padding: isMobile ? 10 : 12, marginBottom: 12 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={{ fontSize: 13, color: "#e2e8f0", fontWeight: 600 }}>Check status</span>
        <select
          value={info.minutes}
          onChange={e => change(Number(e.target.value))}
          aria-label="How often to check Govee status"
          style={{ background: "#1e293b", color: "#e2e8f0", border: "1px solid #334155", borderRadius: 6, padding: "4px 8px", fontSize: 12 }}
        >
          {info.choices.map(m => (
            <option key={m} value={m}>{m === 0 ? "Off" : m === 60 ? "every hour" : `every ${m} min`}</option>
          ))}
        </select>
      </div>
      <div style={{ fontSize: 11, color: "#94a3b8", marginTop: 6, lineHeight: 1.5 }}>
        Alexa, Google Home and the Govee app change these lights without telling
        LightEmUp. The Pi reads each one in the background so the app opens showing
        what's really on.
        {err && <span style={{ color: "#f87171" }}> {err}</span>}
      </div>
      {summary && <div style={{ fontSize: 11, color: "#64748b", marginTop: 4 }}>{summary}</div>}
    </div>
  );
}

// ─── Settings → AiDot Lights (v3.76.0) ───────────────────────────────────────
// An AiDot light's local key comes from the AiDot account, so the card starts with
// a one-time sign-in. The password goes to the Pi, which passes it to AiDot once
// and keeps only the lights' keys. Then each light gets a Room select (like Kasa:
// in no room, nothing but its own controls ever touch it), On/Off and Rename.
// Calibrated brightness choices: the light's own level at 100% here (100 = off).
const AIDOT_CAP_CHOICES = [100, 75, 60, 50, 40, 35, 30, 25, 20, 15, 10];
// Calibrated colors (v3.78.0): how much of the colors cap a pure green or blue gets.
const AIDOT_TONE_CHOICES = [100, 85, 70, 60, 50, 40, 30, 25, 20, 15, 10];

// The share of the colors cap a color gets: mirrors _aidot_hue_share on the Pi
// (only to say in the caption what the light is at; the Pi does the scaling).
function aidotHueShare(rgb, green, blue) {
  const [r, g, b] = [rgb.r, rgb.g, rgb.b].map(c => Math.max(0, Math.min(255, c | 0)));
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
  if (mx === 0 || mx === mn) return 1;
  const d = mx - mn, sat = d / mx;
  const hue = mx === r ? ((60 * (g - b) / d) % 360 + 360) % 360 : mx === g ? 60 * (b - r) / d + 120 : 60 * (r - g) / d + 240;
  const hs = [0, 60, 120, 240, 280, 360], sh = [1, 1, green / 100, blue / 100, blue / 100, 1];
  let share = 1;
  for (let i = 0; i < hs.length - 1; i++) {
    if (hue >= hs[i] && hue <= hs[i + 1]) { share = sh[i] + (sh[i + 1] - sh[i]) * (hue - hs[i]) / (hs[i + 1] - hs[i]); break; }
  }
  return 1 - sat * (1 - share);
}

// One light's ◐ calibration under its Settings row: a cap for whites (the v3.76.1
// setting), a cap for colors, and how far green and blue are toned down from the
// colors cap. All on the light's own level; every level shown or sent elsewhere
// stays in the app's 1–100. Each change re-sends the light's level when it's on.
function AidotCalibration({ k, name, on, onMaxLevel, onColorCal }) {
  const cap = k.max_level || 100;
  const cc = k.color_cal || { max_level: cap, green: 100, blue: 100 };
  const withCur = (list, v) => list.includes(v) ? list : [...list, v].sort((a, b) => b - a);
  const sel = { padding: "3px 6px", borderRadius: 6, border: "1px solid #334155", background: "#0f172a", color: "#e2e8f0", fontSize: 11 };
  const pick = (label, value, list, fmt, onPick, aria) => (
    <label style={{ display: "inline-flex", alignItems: "center", gap: 4, whiteSpace: "nowrap" }}>
      <span>{label}</span>
      <select value={value} onChange={(e) => onPick(Number(e.target.value))} aria-label={`${aria} for ${name}`} style={sel}>
        {withCur(list, value).map(c => <option key={c} value={c}>{fmt(c)}</option>)}
      </select>
    </label>
  );
  const calibrated = cap < 100 || cc.max_level < 100 || cc.green < 100 || cc.blue < 100;
  const lvl = k.state?.brightness;
  const st = k.state || {};
  const showingColor = !!st.color && !st.color_temp;
  const own = (c) => Math.max(1, Math.round(lvl * c / 100));
  let now = " The light is off, so these apply to the next level it's given.";
  if (on && lvl) {
    now = showingColor
      ? ` ${name} is showing a color at ${lvl}% here, so it's at ${own(cc.max_level * aidotHueShare(st.color, cc.green, cc.blue))}% of its own range.`
      : ` ${name} is showing a white at ${lvl}% here, so it's at ${own(cap)}% of its own range.`;
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, padding: "4px 0 8px 16px",
                  borderBottom: "1px solid rgba(51,65,85,0.4)", fontSize: 11, color: "#94a3b8" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <span style={{ color: calibrated ? "#fbbf24" : "#94a3b8", fontWeight: 600 }}>◐ Calibrated brightness</span>
        {pick("Whites", cap, AIDOT_CAP_CHOICES, c => c === 100 ? "Off" : `${c}%`, v => onMaxLevel(k.slug, v), "Calibrated brightness for whites")}
        {pick("Colors", cc.max_level, AIDOT_CAP_CHOICES, c => c === 100 ? "Off" : `${c}%`, v => onColorCal(k.slug, { max_level: v }), "Calibrated brightness for colors")}
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <span style={{ color: cc.green < 100 || cc.blue < 100 ? "#fbbf24" : "#94a3b8", fontWeight: 600 }}>◐ Tone down</span>
        {pick("Green", cc.green, AIDOT_TONE_CHOICES, c => c === 100 ? "Off" : `${c}%`, v => onColorCal(k.slug, { green: v }), "Green toned to")}
        {pick("Blue", cc.blue, AIDOT_TONE_CHOICES, c => c === 100 ? "Off" : `${c}%`, v => onColorCal(k.slug, { blue: v }), "Blue toned to")}
      </div>
      <span style={{ color: "#64748b", lineHeight: 1.4 }}>
        Whites and Colors choose how bright 100% here is, as a share of this light's own maximum.
        Green and Blue are a share of the Colors level, for colors that look brighter than the rest
        next to the Hue lights; cyan and violet fall in between, and pale colors are toned less.{now}
      </span>
    </div>
  );
}

function AidotSettingsCard({ devices, signedIn, scanning, rooms, nicknames, staleDevices, isMobile,
                             onRescan, onSignIn, onSignOut, onAssign, onCommand, onForget, onMaxLevel, onColorCal, onNicknameChange }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [showForm, setShowForm] = useState(false);
  const formOpen = !signedIn || showForm;
  const submit = async (e) => {
    e?.preventDefault?.();
    if (!email.trim() || !password) return;
    setBusy(true); setError(null);
    const err = await onSignIn(email.trim(), password);
    setBusy(false);
    if (err) { setError(err); return; }
    setPassword(""); setShowForm(false);
  };
  const field = { padding: "8px 10px", borderRadius: 8, border: "1px solid #334155", background: "#0f172a",
                  color: "#f1f5f9", fontSize: 16, flex: "1 1 180px", minWidth: 0 };
  return (
    <div id="settings-aidot" style={{ background: "#1e293b", borderRadius: 16, padding: isMobile ? 16 : 20, border: "1px solid #334155", marginBottom: 16 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6, gap: 8, flexWrap: "wrap" }}>
        <h3 style={{ fontSize: 15, fontWeight: 600, color: "#e2e8f0", margin: 0 }}>AiDot Lights</h3>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          {signedIn && !showForm && (
            <button onClick={() => setShowForm(true)}
              style={{ padding: "4px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: "pointer" }}
            >Sign in again</button>
          )}
          {devices.length > 0 && (
            <button onClick={onRescan} disabled={scanning}
              style={{ padding: "4px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: scanning ? "#475569" : "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: scanning ? "wait" : "pointer" }}
            >{scanning ? "Scanning…" : "Re-scan"}</button>
          )}
        </div>
      </div>
      <div style={{ fontSize: 12, color: "#64748b", marginBottom: 10, lineHeight: 1.5 }}>
        A light in a room follows the room's power, level, whites, colors, scenes and palettes.
        Control is local. Signing in only fetches each light's key, once, and
        the password isn't kept. Sign in again after adding a light in the AiDot app.
      </div>
      {formOpen && (
        <form onSubmit={submit} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
          <input type="email" autoComplete="username" placeholder="AiDot email" value={email}
            onChange={(e) => setEmail(e.target.value)} style={field} aria-label="AiDot email" />
          <input type="password" autoComplete="current-password" placeholder="AiDot password" value={password}
            onChange={(e) => setPassword(e.target.value)} style={field} aria-label="AiDot password" />
          <button type="submit" disabled={busy || !email.trim() || !password}
            style={{ padding: "8px 16px", borderRadius: 8, border: "none", fontSize: 13, fontWeight: 700,
                     background: busy || !email.trim() || !password ? "#334155" : "#6366f1",
                     color: busy || !email.trim() || !password ? "#94a3b8" : "#fff",
                     cursor: busy ? "wait" : "pointer" }}>{busy ? "Signing in…" : "Sign in"}</button>
          {signedIn && (
            <button type="button" onClick={() => { setShowForm(false); setError(null); }}
              style={{ padding: "8px 12px", borderRadius: 8, border: "1px solid #334155", background: "transparent", color: "#94a3b8", fontSize: 12, cursor: "pointer" }}>Cancel</button>
          )}
          {error && <div style={{ flex: "1 1 100%", fontSize: 12, color: "#f87171" }}>{error}</div>}
        </form>
      )}
      {devices.length === 0 ? (
        <div style={{ fontSize: 12, color: "#64748b", fontStyle: "italic" }}>
          {scanning ? "Looking for AiDot lights…" : signedIn ? "No AiDot lights on the account" : "Sign in to add your AiDot lights"}
        </div>
      ) : sortLightsByName(devices, nicknames).map(k => {
        const dk = `aidot:${k.slug}`;
        const roomOf = Object.keys(rooms).find(r => (rooms[r].aidot_devices || []).includes(k.slug)) || "";
        const on = !!k.state?.on;
        const cap = k.max_level || 100;
        const caps = AIDOT_CAP_CHOICES.includes(cap) ? AIDOT_CAP_CHOICES : [...AIDOT_CAP_CHOICES, cap].sort((a, b) => b - a);
        return (
          <React.Fragment key={dk}>
          <SettingsDeviceRow
            deviceKey={dk} nickname={nicknames?.[dk]} friendlyName={k.name}
            meta={[k.model, k.ip].filter(Boolean).join(" · ")}
            statusColor={!k.has_key ? "#fbbf24" : k.responding ? "#4ade80" : "#f87171"}
            statusLabel={!k.has_key ? "no key: sign in" : k.responding ? null : (() => {
              const st = (staleDevices?.devices || []).find(d => d.key === dk);
              return st ? `gone ${st.days} days` : "not responding";
            })()}
            flashBody={null} onNicknameChange={onNicknameChange} isMobile={isMobile}
            extra={<>
              <select value={roomOf} onChange={(e) => onAssign(k.slug, e.target.value)}
                aria-label={`Room for ${nicknames?.[dk] || k.name}`}
                style={{ padding: "3px 6px", borderRadius: 6, border: "1px solid #334155", background: "#0f172a", color: roomOf ? "#e2e8f0" : "#94a3b8", fontSize: 11, maxWidth: 150 }}>
                <option value="">No room</option>
                {Object.keys(rooms).sort((a, b) => a.localeCompare(b)).map(r => <option key={r} value={r}>{r}</option>)}
              </select>
              <button onClick={() => onCommand(k, { on: !on })} aria-pressed={on} disabled={!k.has_key}
                style={{ padding: "3px 10px", borderRadius: 6, border: "none", fontSize: 11, fontWeight: 700, minWidth: 42, cursor: k.has_key ? "pointer" : "not-allowed",
                         background: on ? "#6366f1" : "#334155", color: on ? "#fff" : "#94a3b8" }}>{on ? "On" : "Off"}</button>
              {!k.responding && (
                <button onClick={() => { if (confirm(`Forget "${nicknames?.[dk] || k.name}"? It leaves its room and Favorites. Signing in again brings it back if it's still on the account.`)) onForget(k.slug); }}
                  title="Forget this light"
                  style={{ padding: "3px 8px", borderRadius: 6, border: "1px solid #7f1d1d", background: "transparent", color: "#f87171", fontSize: 12, fontWeight: 700, cursor: "pointer", lineHeight: 1 }}>×</button>
              )}
            </>}
          />
          {k.has_key && (
            <AidotCalibration k={k} name={nicknames?.[dk] || k.name} on={on}
              onMaxLevel={onMaxLevel} onColorCal={onColorCal} />
          )}
          </React.Fragment>
        );
      })}
      {signedIn && (
        <div style={{ marginTop: 10, fontSize: 11, color: "#64748b" }}>
          <button onClick={() => { if (confirm("Remove every AiDot key from the Pi? The lights stay listed but can't be controlled until you sign in again.")) onSignOut(); }}
            style={{ background: "none", border: "none", padding: 0, color: "#94a3b8", textDecoration: "underline", fontSize: 11, cursor: "pointer" }}>
            Remove the keys (sign out)</button>
        </div>
      )}
    </div>
  );
}

// ─── Settings device row ─────────────────────────────────────────────────────
// One device line in Settings → Hue Bridge / Govee Devices. Shows status,
// display name, a Flash button to physically locate the device (POST
// /identify), and inline nickname editing (reuses the same nickname API as the
// light cards). `flashBody` is the /identify payload ({light_id} or {ip}); pass
// null to hide Flash (e.g. unreachable/missing devices).
function SettingsDeviceRow({ deviceKey, nickname, friendlyName, meta, statusColor, statusOpacity, statusLabel, flashBody, onNicknameChange, isMobile, dim, italicName, extra, segmentCount, sceneAddressValue, onSceneAddressChange, highlight, whiteCalibrated, colorCalibrated, onColorCalibratedChange }) {
  const [editing, setEditing] = useState(false);
  const [val, setVal] = useState(nickname || "");
  const [flashing, setFlashing] = useState(false);
  const displayName = nickname || friendlyName;

  const startEdit = () => { setVal(nickname || ""); setEditing(true); };
  const saveEdit = () => { onNicknameChange(deviceKey, val.trim()); setEditing(false); };
  const clearNick = () => { onNicknameChange(deviceKey, ""); setEditing(false); };

  const flash = async () => {
    if (!flashBody || flashing) return;
    setFlashing(true);
    try { await api("/identify", { method: "POST", body: JSON.stringify(flashBody) }); }
    catch (e) { console.error("Flash failed:", e); }
    finally { setFlashing(false); }
  };

  const btn = (label, onClick, opts = {}) => (
    <button onClick={onClick} disabled={opts.disabled} title={opts.title}
      style={{
        padding: "3px 10px", borderRadius: 6, fontSize: 11, fontWeight: 600,
        border: `1px solid ${opts.border || "#334155"}`, background: "transparent",
        color: opts.disabled ? "#475569" : (opts.color || "#a5b4fc"),
        cursor: opts.disabled ? "wait" : "pointer", whiteSpace: "nowrap",
      }}>{label}</button>
  );

  return (
    <div id={`settings-device-${deviceKey}`} style={{
      padding: "7px 0", borderBottom: "1px solid rgba(51,65,85,0.4)",
      opacity: dim ? 0.6 : 1,
      /* Arrived here from a light's ◐ badge: mark the row it meant. */
      background: highlight ? "rgba(251,191,36,0.12)" : "transparent",
      transition: "background 0.8s",
    }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span style={{
          width: 6, height: 6, borderRadius: "50%", flexShrink: 0,
          background: statusColor, opacity: statusOpacity ?? 0.8,
        }} />
        <span style={{ color: italicName ? "#94a3b8" : "#e2e8f0", fontStyle: italicName ? "italic" : "normal", fontWeight: 600, fontSize: 13, flex: "1 1 auto", minWidth: 0 }}>{displayName}</span>
        {statusLabel && (
          <span style={{ color: statusColor, fontSize: 10, flexShrink: 0 }}>{statusLabel}</span>
        )}
        {flashBody && btn(flashing ? "Flashing…" : "⚡ Flash", flash, { disabled: flashing, title: "Flash this light to locate it" })}
        {btn(nickname ? "✎ Rename" : "✎ Name", startEdit, { title: "Set a nickname" })}
        {extra}
      </div>
      {editing && (
        <div style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 6, flexWrap: "wrap" }}>
          <input type="text" value={val} autoFocus
            onChange={(e) => setVal(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") saveEdit(); if (e.key === "Escape") setEditing(false); }}
            placeholder="Enter a nickname…"
            style={{
              flex: "1 1 160px", padding: "5px 9px", borderRadius: 6, minWidth: 0,
              border: "1px solid #6366f1", background: "#0f172a",
              color: "#f1f5f9", fontSize: 13, fontWeight: 600, outline: "none",
            }} />
          <button onClick={saveEdit} style={{ padding: "5px 10px", borderRadius: 6, border: "none", background: "#6366f1", color: "#fff", fontSize: 12, fontWeight: 600, cursor: "pointer" }}>Save</button>
          {nickname && <button onClick={clearNick} title="Remove nickname" style={{ padding: "5px 10px", borderRadius: 6, border: "1px solid #475569", background: "transparent", color: "#94a3b8", fontSize: 12, cursor: "pointer" }}>Clear</button>}
          <button onClick={() => setEditing(false)} style={{ padding: "5px 10px", borderRadius: 6, border: "1px solid #475569", background: "transparent", color: "#94a3b8", fontSize: 12, cursor: "pointer" }}>Cancel</button>
        </div>
      )}
      {/* Scene addressing, for segmented devices only — one segment has nothing
          to spread a palette across. Its own line rather than crammed into the
          header row, which already carries Flash + Rename and wraps badly on a
          phone. This is the SAME stored value the room's Scenes panel edits
          (config `govee_scene_address`), not a separate default. */}
      {segmentCount > 1 && onSceneAddressChange && (
        <div style={{
          display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap",
          marginTop: 6, marginLeft: 14,
        }}>
          <span style={{ fontSize: 11, color: "#94a3b8", fontWeight: 600 }}>Scenes paint this</span>
          <SceneAddressToggle
            value={sceneAddressValue} count={segmentCount} isMobile={isMobile} small
            onChange={onSceneAddressChange} />
          <span style={{ fontSize: 10, color: "#64748b" }}>
            {segmentCount} segments · also in the room's Scenes panel
          </span>
        </div>
      )}
      {/* Color calibration (v3.69.0) is per light, on or off here. The tones
          were measured on the Hex Lights; the note says so for any other light. */}
      {onColorCalibratedChange && (
        <div style={{ marginTop: 6, marginLeft: 14 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span style={{ fontSize: 11, color: "#94a3b8", fontWeight: 600 }}>&#x25D0; Calibrated colors</span>
            <div style={{ display: "flex", gap: 2, background: "#0f172a", borderRadius: 6, padding: 2, border: "1px solid #1e293b" }}>
              {[[true, "On"], [false, "Off"]].map(([on, label]) => (
                <button key={label} onClick={() => on !== !!colorCalibrated && onColorCalibratedChange(on)}
                  aria-pressed={on === !!colorCalibrated}
                  style={{
                    padding: "2px 10px", borderRadius: 5, border: "none", fontSize: 11, fontWeight: 600,
                    cursor: "pointer",
                    background: on === !!colorCalibrated ? (on ? "#b45309" : "#334155") : "transparent",
                    color: on === !!colorCalibrated ? "#fff" : "#64748b",
                  }}>{label}</button>
              ))}
            </div>
          </div>
          {colorCalibrated && <div style={{ fontSize: 10, color: "#64748b", marginTop: 3, lineHeight: 1.4 }}>
            Some colors are brighter than others on this light, so green, blue and violet are
            toned down to match the Hue lights. Measured on the Hex Lights. Takes effect on the
            next color sent.
          </div>}
        </div>
      )}
      {whiteCalibrated && (
        <div style={{ fontSize: 10, color: "#64748b", marginTop: 4, marginLeft: 14, lineHeight: 1.4 }}>
          <span style={{ color: "#94a3b8", fontWeight: 600 }}>&#x25D0; White balance calibrated</span>
          {" "}— its whites are corrected to match the Hue lights. Change it in{" "}
          <button onClick={() => document.getElementById("settings-white-calibration")?.scrollIntoView({ block: "start", behavior: "smooth" })}
            style={{ padding: 0, background: "none", border: "none", color: "#a5b4fc", fontSize: 10, fontWeight: 600, cursor: "pointer" }}>
            White Calibration ↓</button>
        </div>
      )}
      {meta && (
        <div style={{ color: "#475569", fontSize: 11, fontFamily: "monospace", marginTop: 3, marginLeft: 14 }}>{meta}</div>
      )}
    </div>
  );
}

// Rooms that still list Hue lights the bridge doesn't have — almost always a
// light that was re-paired and came back with a new id, leaving the old one in
// every room, layout and record forever, permanently "unknown" to the divergence
// check. Detection is automatic; REMOVAL is one click and never silent, because
// the failure mode of getting this wrong is deleting a working room. The backend
// re-checks the bridge on the call and refuses if it can't read it (v3.23.0).
function PhantomHueCard({ phantoms, onRemove, isMobile }) {
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null);
  const rooms = Object.entries(phantoms?.phantoms || {});
  if (!phantoms?.ok || rooms.length === 0) return null;

  const all = rooms.flatMap(([, ids]) => ids.map(p => p.light_id));
  const go = async () => {
    setBusy(true);
    try { setDone(await onRemove(all)); }
    catch (e) { setDone({ error: e?.message || "failed" }); }
    setBusy(false);
  };

  return (
    <div style={{
      marginTop: 10, padding: isMobile ? 10 : 12, borderRadius: 10,
      background: "rgba(69,45,16,0.35)", border: "1px solid #7c5312",
    }}>
      <div style={{ fontSize: 12, fontWeight: 700, color: "#fbbf24", marginBottom: 4 }}>
        {all.length} light{all.length === 1 ? "" : "s"} in your rooms no longer exist on the bridge
      </div>
      <div style={{ fontSize: 11, color: "#cbd5e1", lineHeight: 1.5, marginBottom: 8 }}>
        Usually a light that was re-paired and came back with a new ID. It can never be
        reached, and it makes its room permanently unverifiable. Removing it clears it from
        the room, the map, its nickname and the "Now showing" record — the physical light
        isn't touched.
      </div>
      {rooms.map(([room, ids]) => (
        <div key={room} style={{ fontSize: 11, color: "#94a3b8", marginBottom: 3 }}>
          <strong style={{ color: "#e2e8f0" }}>{room}</strong>
          {" — "}
          {ids.map(p => `${p.nickname || "unnamed"} (ID ${p.light_id}${
            p.days != null ? `, gone ${p.days} day${p.days === 1 ? "" : "s"}` : ""})`).join(", ")}
        </div>
      ))}
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 8 }}>
        <button onClick={go} disabled={busy} style={{
          padding: "5px 12px", borderRadius: 7, border: "1px solid #7c5312",
          background: "transparent", color: busy ? "#64748b" : "#fbbf24",
          fontSize: 12, fontWeight: 700, cursor: busy ? "wait" : "pointer",
        }}>{busy ? "Removing…" : `Remove ${all.length === 1 ? "it" : "them"}`}</button>
        {done && (
          <span style={{ fontSize: 11, color: done.error ? "#f87171" : "#4ade80" }}>
            {done.error ? `Couldn't remove — ${done.error}`
                        : `Removed ${(done.removed || []).join(", ")}`}
          </span>
        )}
      </div>
    </div>
  );
}

// ─── Main App ───────────────────────────────────────────────────────────────

function App() {
  const isMobile = useIsMobile();
  const [config, setConfig] = useState(null);
  const [hueLights, setHueLights] = useState([]);
  const [hueGroups, setHueGroups] = useState([]);
  const [goveeDevices, setGoveeDevices] = useState([]);
  // Kasa switches (v3.72.0): every one the Pi knows, each read live. Only those
  // in a room's kasa_devices are lights; the rest are listed in Settings only.
  const [kasaDevices, setKasaDevices] = useState([]);
  const [kasaScanning, setKasaScanning] = useState(false);
  const refreshKasa = useCallback((scan = false) => {
    if (scan) setKasaScanning(true);
    return api(`/kasa/devices${scan ? "?scan=true" : ""}`)
      .then(d => setKasaDevices(d.devices || []))
      .catch(e => console.warn("Kasa refresh failed:", e))
      .finally(() => { if (scan) setKasaScanning(false); });
  }, []);
  // Forget a switch that's gone (v3.73.0): out of every room, nickname and
  // Favorites. A re-scan brings it back if it's still on the network.
  const forgetKasa = useCallback((slug) => {
    trackUse("act", { s: "settings", a: "kasa-forget", key: `kasa:${slug}` });
    setKasaDevices(prev => prev.filter(d => d.slug !== slug));
    // The same removals the Pi makes, so the page agrees without a reload (the
    // Pi's own config event carries this page's id and is ignored as an echo).
    setRooms(prev => Object.fromEntries(Object.entries(prev).map(([n, r]) =>
      [n, (r.kasa_devices || []).includes(slug)
        ? { ...r, kasa_devices: r.kasa_devices.filter(s => s !== slug) } : r])));
    setFavoriteLights(prev => prev.filter(k => k !== `kasa:${slug}`));
    api(`/kasa/${slug}`, { method: "DELETE" })
      .catch(e => console.error("Kasa forget error:", e));
  }, []);
  const controlKasa = useCallback((dev, on) => {
    trackUse("act", { s: "light", a: on ? "on" : "off", key: `kasa:${dev.slug}` });
    setKasaDevices(prev => prev.map(d => d.slug === dev.slug ? { ...d, state: { ...d.state, on } } : d));
    api("/kasa/control", { method: "POST", body: JSON.stringify({ slug: dev.slug, on }) })
      .then(r => { if (!r?.success) refreshKasa(); })
      .catch(e => { console.error("Kasa control error:", e); refreshKasa(); });
  }, [refreshKasa]);
  // AiDot lights (v3.76.0): every one the Pi knows, each read live (a logged-in TCP
  // round trip each, so loaded apart from the first paint like Kasa). In a room's
  // aidot_devices they're lights; the rest are listed in Settings only.
  const [aidotDevices, setAidotDevices] = useState([]);
  const [aidotSignedIn, setAidotSignedIn] = useState(false);
  const [aidotScanning, setAidotScanning] = useState(false);
  const refreshAidot = useCallback((scan = false) => {
    if (scan) setAidotScanning(true);
    return api(`/aidot/devices${scan ? "?scan=true" : ""}`)
      .then(d => { setAidotDevices(d.devices || []); setAidotSignedIn(!!d.signed_in); })
      .catch(e => console.warn("AiDot refresh failed:", e))
      .finally(() => { if (scan) setAidotScanning(false); });
  }, []);
  const forgetAidot = useCallback((slug) => {
    trackUse("act", { s: "settings", a: "aidot-forget", key: `aidot:${slug}` });
    setAidotDevices(prev => prev.filter(d => d.slug !== slug));
    setRooms(prev => Object.fromEntries(Object.entries(prev).map(([n, r]) =>
      [n, (r.aidot_devices || []).includes(slug)
        ? { ...r, aidot_devices: r.aidot_devices.filter(s => s !== slug) } : r])));
    setFavoriteLights(prev => prev.filter(k => k !== `aidot:${slug}`));
    api(`/aidot/${slug}`, { method: "DELETE" })
      .catch(e => console.error("AiDot forget error:", e));
  }, []);
  // cmd: {on} | {brightness} | {r,g,b} | {color_temp_kelvin} (+ on). Optimistic.
  const controlAidot = useCallback((dev, cmd) => {
    trackUse("act", { s: "light", a: usageCmdKind(cmd), key: `aidot:${dev.slug}` });
    setAidotDevices(prev => prev.map(d => {
      if (d.slug !== dev.slug) return d;
      const s = { ...d.state };
      if (cmd.on !== undefined) s.on = cmd.on;
      if (cmd.brightness !== undefined) s.brightness = cmd.brightness;
      if (cmd.r !== undefined) { s.color = { r: cmd.r, g: cmd.g, b: cmd.b }; s.color_temp = null; }
      if (cmd.color_temp_kelvin !== undefined) { s.color_temp = cmd.color_temp_kelvin; s.color = null; }
      return { ...d, state: s };
    }));
    api("/aidot/control", { method: "POST", body: JSON.stringify({ slug: dev.slug, ...cmd }) })
      .then(r => { if (!r?.success) refreshAidot(); })
      .catch(e => { console.error("AiDot control error:", e); refreshAidot(); });
  }, [refreshAidot]);
  // Sign in ONCE for the lights' keys. Resolves to null on success or the Pi's reason.
  const aidotSignIn = useCallback((email, password) => {
    trackUse("act", { s: "settings", a: "aidot-signin" });
    return api("/aidot/signin", { method: "POST", body: JSON.stringify({ email, password }) })
      .then(() => refreshAidot(true).then(() => null))
      .catch(e => e?.message || "Sign-in failed");
  }, [refreshAidot]);
  // Calibrated brightness (v3.76.1): the light's own level at 100% here. The Pi
  // re-sends the current level under the new cap when the light is on.
  const setAidotMaxLevel = useCallback((slug, maxLevel) => {
    trackUse("act", { s: "settings", a: "aidot-max-level", key: `aidot:${slug}`, detail: { max: maxLevel } });
    setAidotDevices(prev => prev.map(d => d.slug === slug ? { ...d, max_level: maxLevel } : d));
    api("/aidot/max-level", { method: "POST", body: JSON.stringify({ slug, max_level: maxLevel }) })
      .catch(e => { console.error("AiDot calibration error:", e); refreshAidot(); });
  }, [refreshAidot]);
  // Calibrated colors (v3.78.0): the colors cap and the green / blue tone-down.
  const setAidotColorCal = useCallback((slug, patch) => {
    trackUse("act", { s: "settings", a: "aidot-color-cal", key: `aidot:${slug}`, detail: patch });
    setAidotDevices(prev => prev.map(d => d.slug === slug
      ? { ...d, color_cal: { ...(d.color_cal || { max_level: d.max_level || 100, green: 100, blue: 100 }), ...patch } } : d));
    api("/aidot/color-calibration", { method: "POST", body: JSON.stringify({ slug, ...patch }) })
      .catch(e => { console.error("AiDot color calibration error:", e); refreshAidot(); });
  }, [refreshAidot]);
  const aidotSignOut = useCallback(() => {
    trackUse("act", { s: "settings", a: "aidot-signout" });
    api("/aidot/signout", { method: "POST" })
      .then(() => refreshAidot())
      .catch(e => console.error("AiDot sign-out error:", e));
  }, [refreshAidot]);
  // missingGovee: devices we've seen before that are not in the latest scan.
  // Surfaced in Settings → Govee Devices as grayed-out rows with an X
  // (forget) button. Re-scan is the section's main Re-scan button.
  const [missingGovee, setMissingGovee] = useState([]);
  const [rescanning, setRescanning] = useState(false);
  const [hueRescanning, setHueRescanning] = useState(false);
  const [rooms, setRooms] = useState({});
  const [loading, setLoading] = useState(true);
  // Progressive status shown on the initial loading screen. Govee LAN discovery
  // dominates the wait (network broadcast + sequential per-device state queries),
  // so we narrate the phases to make the wait feel shorter and explain the pause.
  const [loadingStatus, setLoadingStatus] = useState("Connecting to the hub…");
  const [error, setError] = useState(null);
  const [activeTab, setActiveTabRaw] = useState("rooms");
  // A tab is a new page, so it opens at ITS top — the scroll offset belongs to the
  // page you left, not the one you arrived on. This bites hardest on the in-copy
  // links (v3.28.1): the Schedules zones note sits near the bottom, so following it
  // used to drop you into the middle of Assign Rooms with no sign of what happened.
  // Wrapped here rather than at each link, so a future call site can't forget.
  const setActiveTab = useCallback(tab => {
    trackUse("open", { s: `tab:${tab}` });
    setActiveTabRaw(tab);
    window.scrollTo({ top: 0, behavior: "auto" });
  }, []);
  const [newRoomName, setNewRoomName] = useState("");
  const [showHueSetup, setShowHueSetup] = useState(false);
  const [showLogs, setShowLogs] = useState(false);
  const [versionInfo, setVersionInfo] = useState(null);
  // Favorites live in backend config (loaded in loadAll); [] until then.
  const [favoriteColors, setFavoriteColors] = useState([]);
  // Favorite LIGHTS — device keys pinned to the strip at the top of Rooms and
  // All Lights. Ordered: the array order is the render order, so starring
  // appends rather than sorting. Distinct from favoriteColors above; the two
  // are unrelated despite the shared word.
  const [favoriteLights, setFavoriteLights] = useState([]);
  const [nicknames, setNicknames] = useState({});
  const [refreshing, setRefreshing] = useState(false);
  const [lightningActiveRooms, setLightningActiveRooms] = useState([]);
  // Room lightshows run on the Pi; this is just the mirror. `patterns` is the
  // backend's catalog (names + blurbs), served rather than duplicated in JS so
  // the description in the panel is the one the math implements.
  const [lightshows, setLightshows] = useState({});
  const [lightshowPatterns, setLightshowPatterns] = useState([]);

  // Land a LIVE Govee scan without letting it undo a newer command (v3.59.1).
  // The scan reads each device in turn and takes ~5 s. Reported: open a fresh
  // session, press the Living Room off within those seconds, and the room
  // toggle flipped back ON a moment later with the lights correctly off — the
  // first-load scan had read the Govee lights BEFORE the off and replaced the
  // devices when it finished. Same race the Hue minute-refresh already guards
  // with apiLastWriteAt. If this page sent anything while the scan ran, keep the
  // devices' current on/off/color/level and take only what the scan is
  // authoritative for: who answered (`responding`, `state.reachable`), the
  // current IP, and any device the app didn't have yet.
  const applyGoveeScan = useCallback((d, startedAt) => {
    setMissingGovee(d.missing || []);
    const scanned = d.devices || [];
    if (apiLastWriteAt() <= startedAt) {
      setGoveeDevices(scanned);
      return;
    }
    const live = new Map(scanned.map(x => [goveeSlug(x), x]));
    setGoveeDevices(prev => {
      const have = new Set(prev.map(goveeSlug));
      const merged = prev.map(p => {
        const l = live.get(goveeSlug(p));
        if (!l) return p;
        return { ...l, state: { ...(l.state || {}), ...(p.state || {}),
                                reachable: l.state?.reachable ?? p.state?.reachable } };
      });
      scanned.forEach(x => { if (!have.has(goveeSlug(x))) merged.push(x); });
      return merged;
    });
  }, []);
  // Each pattern's animated preview (v3.56.0). Fetched ONCE: /api/lightshow is
  // re-read on every frame of every running show, and these never change.
  const [lightshowPreviews, setLightshowPreviews] = useState({});
  useEffect(() => {
    api("/lightshow/previews")
      .then(r => setLightshowPreviews(r?.previews || {}))
      .catch(e => console.warn("Lightshow previews failed:", e));
  }, []);
  const patternsWithPreviews = lightshowPatterns.map(p =>
    lightshowPreviews[p.key] ? { ...p, preview: lightshowPreviews[p.key] } : p);
  const [segmentInfo, setSegmentInfo] = useState({ sku_table: {}, configured_counts: {}, segment_mode: {} });
  // segmentState: server-side last-known per-segment colors for any Govee
  // device currently in segment mode. Shape: { ip: { segIdx: {r,g,b} } }.
  // Used by LightCard and RoomMap so the UI reflects segments instead of
  // showing a stale whole-device color.
  const [segmentState, setSegmentState] = useState({});
  const [roomLayouts, setRoomLayouts] = useState({});
  const [fixtures, setFixtures] = useState({});
  const [roomColorState, setRoomColorState] = useState({});
  // What each room was last set to (backend-recorded, incl. schedule fires) —
  // drives the "Now showing" strip in each room header.
  const [roomLastApplied, setRoomLastApplied] = useState({});
  // room name → device keys EXCLUDED from that room's looks (v3.59.0). The
  // backend owns the rule (looks skip them; power and schedules don't; the room
  // going off clears them) — this is only the display copy.
  const [roomExcluded, setRoomExcluded] = useState({});
  // Rooms whose Hue re-checks leave a change to every light alone (v3.71.0).
  const [roomLeaveChanges, setRoomLeaveChanges] = useState({});
  // Whether each room STILL looks like that. LightEmUp isn't the only controller
  // (Hue app, Govee app, Google Home routines), so the record can go stale; the
  // backend proves divergence where it can and says "unknown" where it can't.
  const [roomStatus, setRoomStatus] = useState({});
  const [ctCorrection, setCtCorrection] = useState({});
  // ctRgb: RGB-space white calibration (takes precedence over ctCorrection).
  const [ctRgb, setCtRgb] = useState({});
  // Govee slug → true: "Calibrated" for color (v3.69.0) — some colors are
  // brighter than others on this light, so the Pi tones those down as it sends them.
  const [colorCalibrated, setColorCalibrated] = useState({});
  // device key → { white, color }: what each light is calibrated for. Drives the
  // ◐ badge anywhere a device name is shown, and the card's note saying which.
  const calibration = {};
  for (const k of Object.keys({ ...ctCorrection, ...ctRgb })) calibration[k] = { white: true };
  for (const [s, on] of Object.entries(colorCalibrated)) {
    if (on) calibration[`govee:${s}`] = { ...calibration[`govee:${s}`], color: true };
  }
  // Tapping a ◐ badge opens Settings where that calibration is changed: a light
  // calibrated for color goes to its row in Govee Devices (the On/Off), one
  // calibrated for white balance only goes to White Calibration. { key, id }, held
  // until the Settings tab has rendered the target.
  const [settingsFocus, setSettingsFocus] = useState(null);
  // deviceModes: persisted LightCard preference per device_key.
  // "whole" or "segments". Loaded from config, updated on toggle.
  const [deviceModes, setDeviceModes] = useState({});
  // segmentFillModes: how each segment-mode device is filled by room
  // scenes — "follow" (default), "solid" (all segments one color), or
  // "shades" (tonal shades of one color). Persisted per device_key.
  const [segmentFillModes, setSegmentFillModes] = useState({});
  // sceneAddress: per Govee device, does a room scene paint it per SEGMENT or as
  // ONE color ("segments" | "whole", absent = segments). Keyed by bare govee
  // slug. Set in the Scenes panel and read by the SCHEDULER too, which is the
  // whole point — before v3.18.0 the browser kept this choice to itself and a
  // scheduled palette addressed the same device differently.
  const [sceneAddress, setSceneAddress] = useState({});
  // Hue ids our rooms list that the bridge no longer has. Checked on every load;
  // shown in Settings, removed only on an explicit click.
  const [huePhantoms, setHuePhantoms] = useState({ ok: false, phantoms: {} });
  // Devices (Hue OR Govee) missing long enough to be worth deleting, not merely
  // offline right now. Drives the header's third badge.
  const [staleDevices, setStaleDevices] = useState({ count: 0, devices: [], threshold_days: 5 });
  // pickerStyle: "huebar" (default) or "wheel". Provided via context to
  // every ColorPicker so the user's choice applies everywhere.
  const [pickerStyle, setPickerStyle] = useState("huebar");
  // Saturation floor for the generated-shade modes only (gradient, tonal), so
  // shades derived from one base color don't drift near-white. Explicit-color
  // modes (palette, custom, beacon, presets) apply verbatim. Default on at 35%.
  const [minSatEnabled, setMinSatEnabled] = useState(true);
  const [minSatPct, setMinSatPct] = useState(35);
  // Power-recovery: how a fresh boot after a power outage treats the lights.
  // mode "resume_unless_night" (default) resumes during the day but stays off
  // in the [night_start, night_end) window; "resume_always" always resumes;
  // "off" leaves the lights however they came back. Applied on the Pi's next
  // boot only — editing here just persists the preference.
  const [powerRecovery, setPowerRecovery] = useState({
    mode: "resume_unless_night", night_start: "22:00", night_end: "07:00",
  });
  // Time-based schedules + the lat/lng sun-relative triggers need.
  const [schedules, setSchedules] = useState([]);
  const [location, setLocation] = useState({});
  // Zones: named groups of rooms, used as scheduling targets.
  const [zones, setZones] = useState({});
  // A look captured by "Schedule this look" in a room's Scenes panel, handed to
  // the Schedules tab to pre-fill a new schedule: {room, plan}. Cleared once
  // the editor consumes it.
  const [pendingScheduleScene, setPendingScheduleScene] = useState(null);

  const updateFavorites = (newFavs) => {
    setFavoriteColors(newFavs);  // optimistic; backend is the source of truth
    api("/favorites", { method: "POST", body: JSON.stringify({ favorites: newFavs }) })
      .catch(e => console.warn("Failed to save favorites:", e));
  };

  // Star / unstar one light. Toggling APPENDS to the end rather than inserting
  // by device order, so the strip reads in the order they were pinned — which is
  // roughly "most wanted first" for whoever built the list.
  const toggleFavoriteLight = (deviceKey) => {
    trackUse("act", { s: "favorites", a: "pin-toggle", key: deviceKey });
    setFavoriteLights(prev => {
      const next = prev.includes(deviceKey)
        ? prev.filter(k => k !== deviceKey)
        : [...prev, deviceKey];
      api("/favorite-lights", { method: "POST", body: JSON.stringify({ favorite_lights: next }) })
        .catch(e => console.warn("Failed to save favorite lights:", e));
      return next;   // optimistic; backend is the source of truth
    });
  };

  const updateNickname = async (deviceKey, nickname) => {
    setNicknames(prev => ({ ...prev, [deviceKey]: nickname }));
    try {
      await api("/nicknames", {
        method: "POST",
        body: JSON.stringify({ device_key: deviceKey, nickname }),
      });
    } catch (e) {
      console.error("Failed to save nickname:", e);
    }
  };

  // Create an empty room from the Rooms tab. Persists immediately (the Rooms
  // tab has no separate Save step, unlike Assign Rooms). Returns true on
  // success so the caller can clear its input. Rejects blank/duplicate names.
  const addRoom = async (rawName) => {
    const name = (rawName || "").trim();
    if (!name || rooms[name]) return false;
    setRooms(prev => ({ ...prev, [name]: { hue_light_ids: [], govee_devices: [] } }));
    try {
      await api("/rooms", {
        method: "POST",
        body: JSON.stringify({ name, hue_light_ids: [], govee_devices: [] }),
      });
    } catch (e) {
      console.error("Failed to create room:", e);
    }
    return true;
  };

  // Assign Rooms edits (assign/move/remove a device) must PERSIST IMMEDIATELY.
  // Previously they only updated local state and relied on a "Save Rooms" click;
  // any background config refresh (SSE from another session, a scene finishing)
  // ran loadAll()→setRooms(cfg.rooms) and silently wiped the unsaved assignment —
  // while nicknames (which POST on change) survived. Persist each change like a
  // nickname so there's no unsaved window to clobber.
  const handleRoomsChange = useCallback(async (updated) => {
    setRooms(updated);
    try {
      await Promise.all(Object.entries(updated).map(([name, room]) =>
        api("/rooms", {
          method: "POST",
          body: JSON.stringify({
            name,
            hue_light_ids: room.hue_light_ids || [],
            govee_devices: room.govee_devices || [],
            kasa_devices: room.kasa_devices || [],
            aidot_devices: room.aidot_devices || [],
          }),
        })
      ));
    } catch (e) {
      console.error("Failed to persist room assignment:", e);
    }
  }, []);

  // Put a Kasa switch in a room, move it, or take it out of every room ("" = none).
  // A switch in no room is never driven by a room, zone, schedule or All off
  // (v3.72.0), which is what keeps the printer's outlet out of it.
  const assignKasa = useCallback((slug, roomName) => {
    trackUse("act", { s: "settings", a: "kasa-room", room: roomName || undefined, key: `kasa:${slug}` });
    const updated = JSON.parse(JSON.stringify(rooms));
    Object.values(updated).forEach(r => {
      if ((r.kasa_devices || []).includes(slug)) r.kasa_devices = r.kasa_devices.filter(s => s !== slug);
    });
    if (roomName && updated[roomName]) {
      updated[roomName].kasa_devices = [...(updated[roomName].kasa_devices || []), slug];
    }
    handleRoomsChange(updated);
  }, [rooms, handleRoomsChange]);

  // The same for an AiDot light (v3.76.0).
  const assignAidot = useCallback((slug, roomName) => {
    trackUse("act", { s: "settings", a: "aidot-room", room: roomName || undefined, key: `aidot:${slug}` });
    const updated = JSON.parse(JSON.stringify(rooms));
    Object.values(updated).forEach(r => {
      if ((r.aidot_devices || []).includes(slug)) r.aidot_devices = r.aidot_devices.filter(s => s !== slug);
    });
    if (roomName && updated[roomName]) {
      updated[roomName].aidot_devices = [...(updated[roomName].aidot_devices || []), slug];
    }
    handleRoomsChange(updated);
  }, [rooms, handleRoomsChange]);

  // Devices in no room yet — the pool the Rooms tab's "Assign lights" picker
  // offers, and the same set Assign Rooms computes for its own picker.
  const unassignedDevices = (() => {
    const hueTaken = new Set(), goveeTaken = new Set();
    Object.values(rooms || {}).forEach(r => {
      (r.hue_light_ids || []).forEach(id => hueTaken.add(id));
      (r.govee_devices || []).forEach(s => goveeTaken.add(s));
    });
    return [
      ...hueLights.filter(l => !hueTaken.has(l.id)),
      ...goveeDevices.filter(d => !goveeTaken.has(goveeSlug(d))),
    ];
  })();

  // Add devices to a room from anywhere. Mirrors addDevicesToRoom in
  // room-assignment.js and goes through the same handleRoomsChange, so the two
  // entry points can't diverge in what "assigned" means.
  const assignDevicesToRoom = useCallback((roomName, devices) => {
    const updated = JSON.parse(JSON.stringify(rooms));
    if (!updated[roomName]) updated[roomName] = { hue_light_ids: [], govee_devices: [] };
    for (const d of devices) {
      if (d.type === "hue") {
        if (!(updated[roomName].hue_light_ids || []).includes(d.id)) {
          updated[roomName].hue_light_ids = [...(updated[roomName].hue_light_ids || []), d.id];
        }
      } else {
        const slug = goveeSlug(d);
        if (!(updated[roomName].govee_devices || []).includes(slug)) {
          updated[roomName].govee_devices = [...(updated[roomName].govee_devices || []), slug];
        }
      }
    }
    handleRoomsChange(updated);
  }, [rooms, handleRoomsChange]);

  const loadAll = useCallback(async (isFirst = false) => {
    // Only the first load drives the full-screen loader; SSE refetches are silent.
    const status = isFirst ? setLoadingStatus : () => {};
    try {
      const cfg = await api("/config");
      status("Loading your rooms and settings…");
      setConfig(cfg);
      setRooms(cfg.rooms || {});
      setNicknames(cfg.nicknames || {});
      setRoomLayouts(cfg.room_layouts || {});
      setFixtures(cfg.fixtures || {});
      setRoomColorState(cfg.room_color_state || {});
      setRoomLastApplied(cfg.room_last_applied || {});
      setRoomExcluded(cfg.room_excluded || {});
      setRoomLeaveChanges(cfg.room_leave_changes || {});
      setCtCorrection(cfg.ct_correction || {});
      setCtRgb(cfg.ct_rgb || {});
      setColorCalibrated(cfg.govee_color_calibrated || {});
      setDeviceModes(cfg.device_modes || {});
      setSegmentFillModes(cfg.segment_fill_modes || {});
      setSceneAddress(cfg.govee_scene_address || {});
      if (Array.isArray(cfg.favorites)) setFavoriteColors(cfg.favorites);
      if (Array.isArray(cfg.favorite_lights)) setFavoriteLights(cfg.favorite_lights);
      setPickerStyle(cfg.ui_prefs?.color_picker_style === "wheel" ? "wheel" : "huebar");
      if (cfg.ui_prefs?.min_saturation_enabled !== undefined) {
        setMinSatEnabled(!!cfg.ui_prefs.min_saturation_enabled);
      }
      if (typeof cfg.ui_prefs?.min_saturation_pct === "number") {
        setMinSatPct(cfg.ui_prefs.min_saturation_pct);
      }
      if (cfg.power_recovery && Object.keys(cfg.power_recovery).length) {
        setPowerRecovery(pr => ({ ...pr, ...cfg.power_recovery }));
      }
      setSchedules(cfg.schedules || []);
      setLocation(cfg.location || {});
      setZones(cfg.zones || {});
      // Fire-and-forget: a bridge read, and a failure just means "don't offer to
      // prune" — never a reason to hold up the page or show an error.
      // Order matters: /hue/phantoms is what advances the Hue missing-since
      // clock, so ask it first and read the staleness it just updated.
      api("/hue/phantoms")
        .then(setHuePhantoms)
        .catch(() => setHuePhantoms({ ok: false, phantoms: {} }))
        .then(() => api("/devices/stale"))
        .then(s => s && setStaleDevices(s))
        .catch(() => {});

      // Fast initial paint: the CACHED Govee list (no LAN scan) plus the other
      // quick calls. The slow live scan (6–15s of UDP broadcast + per-device
      // state reads) is deferred to a background refresh after paint (below), so
      // the UI is interactive in roughly a config round-trip instead of stalling
      // on discovery.
      status("Loading your lights…");
      const promises = [
        api("/discover/govee/cached").catch(() => ({ devices: [], missing: [] })),
        api("/scenes/lightning/status").catch(() => ({ active: [] })),
        api("/govee/segment-info").catch(() => ({ sku_table: {}, configured_counts: {}, segment_mode: {} })),
        api("/govee/segment-state").catch(() => ({ state: {} })),
        // Has anything else changed these rooms since we set them? One bridge
        // read serves every room; failure just means "unknown", never a wrong
        // claim either way.
        api("/rooms/status").catch(() => ({ rooms: {} })),
        api("/lightshow").catch(() => ({ shows: {}, patterns: [] })),
      ];

      if (cfg.hue_paired) {
        promises.push(
          api("/hue/lights").catch(() => ({ lights: [] })),
          api("/hue/groups").catch(() => ({ groups: [] })),
        );
      }

      const results = await Promise.all(promises);
      // Devices arrive render-ready: the backend overlays the last color/temp it
      // set onto each Govee device (LAN devStatus doesn't report color reliably)
      // and returns segment state already in the UI's shape. The frontend just
      // paints what it's given — no client-side merging or reshaping.
      setGoveeDevices(results[0].devices || []);
      setMissingGovee(results[0].missing || []);
      setLightningActiveRooms(results[1].active || []);
      setSegmentInfo(results[2]);
      setSegmentState(results[3]?.state || {});
      setRoomStatus(results[4]?.rooms || {});
      setLightshows(results[5]?.shows || {});
      setLightshowPatterns(results[5]?.patterns || []);

      if (cfg.hue_paired) {
        setHueLights(results[6]?.lights || []);
        setHueGroups(results[7]?.groups || []);
      }
    } catch (e) {
      setError(e.message);
    }
    setLoading(false);
    // Kasa switches are read live, apart from the paint: a silent one costs a
    // 2s timeout, which must never hold up the page. The first load also
    // broadcasts, to find a switch whose IP moved (v3.72.0).
    refreshKasa(isFirst);
    refreshAidot(isFirst);    // AiDot the same way (v3.76.0)

    // The paint above used the CACHED Govee list (instant). On first load,
    // refresh reachability + live device state with the real LAN scan in the
    // background — not awaited, since it takes several seconds and must never
    // block the UI. Results replace the cached devices when they land.
    if (isFirst) {
      const scanStartedAt = Date.now();
      api("/discover/govee")
        .then(d => applyGoveeScan(d, scanStartedAt))
        .catch(e => console.warn("Background Govee refresh failed:", e));
    }
  }, []);

  useEffect(() => { loadAll(true); }, [loadAll]);

  // Live sync across open sessions. The server broadcasts lightweight
  // "what changed" signals over SSE; we don't trust the payload to carry
  // full state, we just refetch. Events tagged with our own CLIENT_ID are
  // ignored (we already applied them optimistically). A burst of events is
  // coalesced into one debounced loadAll() so rapid room/segment edits
  // elsewhere don't trigger a refetch storm here.
  const syncTimer = useRef(null);
  useEffect(() => {
    let es;
    try {
      es = new EventSource(`${API}/events`);
    } catch (e) {
      console.warn("SSE unavailable:", e);
      return;
    }
    es.onmessage = (e) => {
      let evt;
      try { evt = JSON.parse(e.data); } catch { return; }
      if (!evt) return;
      // Backend-driven scene apply: re-broadcast progress so the color panel
      // (any open session) can show it. Not a data change → no refetch here.
      if (evt.type === "scene_apply") {
        window.dispatchEvent(new CustomEvent("lightemup-scene-apply", { detail: evt }));
        return;
      }
      // A running lightshow emits one of these at the end of every frame,
      // forever. A full loadAll() on each would have every open browser refetch
      // the bridge, the phantom list and the room-status sweep twice a minute
      // for as long as a show is running — so this does a LIGHTS-ONLY refresh:
      // the show status plus whatever the frame just changed.
      if (evt.type === "lightshow") {
        refreshLightshows();
        return;
      }
      if (evt.source === CLIENT_ID) return;
      if (syncTimer.current) clearTimeout(syncTimer.current);
      syncTimer.current = setTimeout(() => { loadAll(); }, 400);
    };
    // EventSource reconnects by itself. Still down after 8s (longer than a deploy's
    // restart) means the Pi can't be reached: say so (v3.68.7, ReachBanner).
    let downTimer = null;
    es.onopen = () => { clearTimeout(downTimer); downTimer = null; setApiReach(true); };
    es.onerror = () => {
      if (downTimer) return;
      downTimer = setTimeout(() => {
        downTimer = null;
        if (es.readyState !== EventSource.OPEN) setApiReach(false);
      }, 8000);
    };
    return () => {
      if (syncTimer.current) clearTimeout(syncTimer.current);
      clearTimeout(downTimer);
      es.close();
    };
  }, [loadAll]);

  // While the Pi can't be reached, check every 8s, and re-read everything the
  // moment it answers: whatever was tapped meanwhile never happened.
  const reachOk = useApiReach();
  useEffect(() => {
    if (reachOk) return;
    const t = setInterval(() => {
      api("/version").then(() => loadAll()).catch(() => {});
    }, 8000);
    return () => clearInterval(t);
  }, [reachOk, loadAll]);

  // Fetch version once on boot — cheap, doesn't change without a restart.
  useEffect(() => {
    api("/version").then(setVersionInfo).catch(() => {});
  }, []);

  // ─── Lightshows ───────────────────────────────────────────────────────
  // Cheap refresh for the every-frame event: no /hue/phantoms, no
  // /devices/stale, no /rooms/status (all bridge or sweep work), and the CACHED
  // Govee list rather than a LAN scan.
  const refreshLightshows = useCallback(async () => {
    try {
      const [ls, gv, seg] = await Promise.all([
        api("/lightshow"),
        api("/discover/govee/cached").catch(() => null),
        api("/govee/segment-state").catch(() => null),
      ]);
      setLightshows(ls.shows || {});
      if (ls.patterns?.length) setLightshowPatterns(ls.patterns);
      if (gv?.devices) setGoveeDevices(gv.devices);
      if (seg?.state) setSegmentState(seg.state);
      api("/hue/lights").then(h => h?.lights && setHueLights(h.lights)).catch(() => {});
    } catch (e) {
      console.warn("Lightshow refresh failed:", e);
    }
  }, []);

  // Other controllers change these lights too — Google, the Hue and Govee apps —
  // and SSE only carries changes LightEmUp itself made. So a phone that sat in a
  // pocket for an hour showed an hour-old house, and the sliders acted on it: a
  // light Google had switched on still read "off", and dragging its level saved
  // it for a power-on that never came (v3.50.0). Refresh everything when the page
  // comes back into view, and re-read the Hue lights once a minute while it is in
  // view (one bridge GET). Govee is kept current by the Pi's background status
  // check (v3.65.0), which sends a "govee" event when it finds a change.
  const refreshHueLights = useCallback(() => {
    api("/hue/lights").then(h => h?.lights && setHueLights(h.lights)).catch(() => {});
  }, []);
  useEffect(() => {
    let hiddenAt = document.visibilityState === "hidden" ? Date.now() : null;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") { hiddenAt = Date.now(); return; }
      if (hiddenAt !== null && Date.now() - hiddenAt > 5000) loadAll();
      hiddenAt = null;
    };
    document.addEventListener("visibilitychange", onVisibility);
    const timer = setInterval(() => {
      // Not within 5s of a command from this page: see apiLastWriteAt (utils.js).
      if (document.visibilityState === "visible" && Date.now() - apiLastWriteAt() > 5000) {
        refreshHueLights();
      }
    }, 60000);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      clearInterval(timer);
    };
  }, [loadAll, refreshHueLights]);

  // The backend answers with the full recomputed status (cell count, step cost,
  // the interval it will actually use), so take its word rather than patching
  // local state optimistically — the derived numbers are the point.
  const saveLightshow = useCallback(async (room, patch) => {
    trackUse("act", {
      s: "lightshow", room,
      a: patch.enabled === true ? "start" : patch.enabled === false ? "stop" : "edit",
      detail: { fields: Object.keys(patch).slice(0, 6).join(",") },
    });
    try {
      const res = await api("/lightshow", {
        method: "POST", body: JSON.stringify({ room, ...patch }),
      });
      setLightshows(prev => ({ ...prev, [room]: res.show }));
    } catch (e) {
      console.warn("Lightshow save failed:", e);
    }
  }, []);

  const stepLightshow = useCallback(async (room) => {
    trackUse("act", { s: "lightshow", room, a: "next-step" });
    try {
      await api("/lightshow/step", { method: "POST", body: JSON.stringify({ room }) });
    } catch (e) {
      console.warn("Lightshow step failed:", e);
    }
  }, []);

  const updatePickerStyle = useCallback(async (style) => {
    setPickerStyle(style);
    try {
      await api("/ui-prefs", {
        method: "POST",
        body: JSON.stringify({ color_picker_style: style }),
      });
    } catch (e) {
      console.warn("Failed to save picker style:", e);
    }
  }, []);

  const updateMinSat = useCallback(async (enabled, pct) => {
    trackUse("act", { s: "prefs", a: "min-saturation" });
    setMinSatEnabled(enabled);
    setMinSatPct(pct);
    try {
      await api("/ui-prefs", {
        method: "POST",
        body: JSON.stringify({ min_saturation_enabled: enabled, min_saturation_pct: pct }),
      });
    } catch (e) {
      console.warn("Failed to save min saturation:", e);
    }
  }, []);

  // Auto-persist power-recovery settings (no Save button — see save-consistency
  // audit). Optimistic: update local state now, POST in the background.
  const updatePowerRecovery = useCallback(async (patch) => {
    setPowerRecovery(prev => ({ ...prev, ...patch }));
    try {
      await api("/power-recovery", { method: "POST", body: JSON.stringify(patch) });
    } catch (e) {
      console.warn("Failed to save power recovery settings:", e);
    }
  }, []);

  const updateLeaveChanges = useCallback(async (roomName, enabled) => {
    trackUse("act", { s: "settings", a: "leave-changes", room: roomName, detail: { on: enabled } });
    setRoomLeaveChanges(prev => {
      const next = { ...prev };
      if (enabled) next[roomName] = true; else delete next[roomName];
      return next;
    });
    try {
      await api("/rooms/leave-changes", { method: "POST",
        body: JSON.stringify({ room_name: roomName, enabled }) });
    } catch (e) {
      console.warn("Failed to save leave-changes:", e);
    }
  }, []);

  // ─── Schedules ────────────────────────────────────────────────────────
  // Unlike most control actions these are NOT fire-and-forget: the backend
  // mints the id and is the record of truth for the list, so we take its
  // response. Failures surface (a schedule that silently didn't save is worse
  // than a slow save — it just never fires).
  const saveSchedule = useCallback(async (sched) => {
    const onlyToggle = sched.id && Object.keys(sched).every(k => k === "id" || k === "enabled");
    trackUse("act", { s: "schedules", a: !sched.id ? "create" : onlyToggle ? "toggle" : "edit",
                     detail: { type: sched.action?.type } });
    const res = await api("/schedules", { method: "POST", body: JSON.stringify(sched) });
    setSchedules(prev => {
      const saved = res.schedule;
      const idx = prev.findIndex(s => s.id === saved.id);
      if (idx < 0) return [...prev, saved];
      const next = [...prev];
      next[idx] = saved;
      return next;
    });
    return res.schedule;
  }, []);

  const deleteSchedule = useCallback(async (id) => {
    trackUse("act", { s: "schedules", a: "delete" });
    setSchedules(prev => prev.filter(s => s.id !== id));   // optimistic
    try {
      await api(`/schedules/${id}`, { method: "DELETE" });
    } catch (e) {
      console.warn("Failed to delete schedule:", e);
      loadAll();   // resync — the row is still there server-side
    }
  }, [loadAll]);

  const updateLocation = useCallback(async (lat, lng) => {
    setLocation({ lat, lng });
    try {
      await api("/location", { method: "POST", body: JSON.stringify({ lat, lng }) });
    } catch (e) {
      console.warn("Failed to save location:", e);
    }
  }, []);

  // "Schedule this look" from a room's Scenes panel: stash the captured plan
  // and jump to the Schedules tab with the editor pre-filled.
  const handleScheduleLook = useCallback((roomName, plan) => {
    setPendingScheduleScene({ room: roomName, plan });
    setActiveTab("schedules");
  }, []);

  // ─── Zones ────────────────────────────────────────────────────────────
  // Backend owns the zones dict (drops unknown rooms), so take its response.
  const saveZone = useCallback(async (name, rooms) => {
    const res = await api("/zones", { method: "POST", body: JSON.stringify({ name, rooms }) });
    setZones(prev => ({ ...prev, [name]: { rooms: res.zone.rooms } }));
  }, []);

  // Renaming has to go through its own endpoint: POST /zones upserts by name, so
  // saving under a new one would leave the old zone behind and orphan any
  // schedule targeting it. Returns false (rather than throwing) so the editor can
  // stay open and show why — a name collision is a normal thing to hit.
  const renameZone = useCallback(async (oldName, newName) => {
    try {
      await api("/zones/rename", {
        method: "POST", body: JSON.stringify({ old_name: oldName, new_name: newName }),
      });
      await loadAll();
      return true;
    } catch (e) {
      console.warn("Zone rename failed:", e);
      return e.message || "Rename failed";
    }
  }, [loadAll]);

  // Live zone control — the "all downstairs off" button. Goes through
  // /api/zones/control so a zone press and a zone SCHEDULE take the identical
  // backend path; each member room's "Now showing" is credited to the zone.
  const controlZone = useCallback(async (name, action) => {
    // `zone` is a top-level field (v3.51.2): inside `detail` it never reached the
    // summary's per-target breakdown.
    trackUse("act", { s: "zone", a: action?.on === false ? "off" : action?.on === true ? "on" : (action?.type || "other"),
                     zone: name });
    try {
      await api("/zones/control", {
        method: "POST",
        body: JSON.stringify({ zone_name: name, ...action }),
      });
      await loadAll();     // rooms changed en masse — resync rather than guess
    } catch (e) {
      console.warn("Zone control failed:", e);
    }
  }, [loadAll]);

  const deleteZone = useCallback(async (name) => {
    setZones(prev => { const next = { ...prev }; delete next[name]; return next; });   // optimistic
    try {
      await api(`/zones/${encodeURIComponent(name)}`, { method: "DELETE" });
    } catch (e) {
      console.warn("Failed to delete zone:", e);
      loadAll();
    }
  }, [loadAll]);

  // Safe room rename — migrates every reference server-side, so just resync from
  // the response's config event (loadAll) rather than patching many local maps.
  const renameRoom = useCallback(async (oldName, newName) => {
    await api("/rooms/rename", {
      method: "POST", body: JSON.stringify({ old_name: oldName, new_name: newName }),
    });
    await loadAll();
  }, [loadAll]);

  // Bulk-shaped: the Scenes panel's "set all" and a single device button are the
  // same call. Optimistic like every other control — a failed save logs and the
  // next config refresh puts the truth back.
  const removeHuePhantoms = useCallback(async (lightIds) => {
    const res = await api("/hue/phantoms/remove", {
      method: "POST", body: JSON.stringify({ light_ids: lightIds }),
    });
    await loadAll();
    return res;
  }, [loadAll]);

  const updateSceneAddress = useCallback(async (modes) => {
    setSceneAddress(prev => ({ ...prev, ...modes }));
    try {
      await api("/govee/scene-address", {
        method: "POST",
        body: JSON.stringify({ modes }),
      });
    } catch (e) {
      console.warn("Failed to save scene addressing:", e);
    }
  }, []);

  const updateColorCalibration = useCallback(async (slug, enabled) => {
    setColorCalibrated(prev => {
      const next = { ...prev };
      if (enabled) next[slug] = true; else delete next[slug];
      return next;
    });
    try {
      await api("/govee/color-calibration", {
        method: "POST",
        body: JSON.stringify({ slug, enabled }),
      });
    } catch (e) {
      console.warn("Failed to save color calibration:", e);
    }
  }, []);

  const openCalibration = (deviceKey) => {
    const id = calibration[deviceKey]?.color ? `settings-device-${deviceKey}` : "settings-white-calibration";
    setActiveTab("settings");
    setSettingsFocus({ key: deviceKey, id });
  };

  // setActiveTab scrolls to the top first; once the row exists, bring it to the
  // middle of the screen and let its highlight fade.
  useEffect(() => {
    if (activeTab !== "settings" || !settingsFocus) return;
    const raf = requestAnimationFrame(() => {
      document.getElementById(settingsFocus.id)
        ?.scrollIntoView({ block: "center", behavior: "smooth" });
    });
    const t = setTimeout(() => setSettingsFocus(null), 2500);
    return () => { cancelAnimationFrame(raf); clearTimeout(t); };
  }, [activeTab, settingsFocus]);

  const updateSegmentFillMode = useCallback(async (deviceKey, mode) => {
    setSegmentFillModes(prev => ({ ...prev, [deviceKey]: mode }));
    try {
      await api("/segment-fill-modes", {
        method: "POST",
        body: JSON.stringify({ device_key: deviceKey, mode }),
      });
    } catch (e) {
      console.warn("Failed to save segment fill mode:", e);
    }
  }, []);

  // Manually set a Govee device's real segment count (its physical panel count).
  // Govee's API doesn't report this reliably — a Glide Hexa returns the line's
  // 15-segment max regardless of how many hexagons are connected — so it's a
  // user-set override. Optimistically updates configured_counts (keyed by slug,
  // matching every count consumer) then persists.
  const updateSegmentCount = useCallback((device, count) => {
    const slug = goveeSlug(device);
    setSegmentInfo(prev => ({
      ...prev,
      configured_counts: { ...(prev.configured_counts || {}), [slug]: count },
    }));
    api("/govee/segment-count", {
      method: "POST",
      body: JSON.stringify({ ip: device.ip, mac: device.mac, count }),
    }).catch(e => console.warn("Failed to save segment count:", e));
  }, []);

  const updateDeviceMode = useCallback(async (deviceKey, mode) => {
    setDeviceModes(prev => ({ ...prev, [deviceKey]: mode }));
    try {
      await api("/device-modes", {
        method: "POST",
        body: JSON.stringify({ device_key: deviceKey, mode }),
      });
    } catch (e) {
      console.warn("Failed to save device mode:", e);
    }
  }, []);

  const updateDeviceModesBulk = useCallback(async (modes) => {
    if (!modes || Object.keys(modes).length === 0) return;
    setDeviceModes(prev => ({ ...prev, ...modes }));
    try {
      await api("/device-modes/bulk", {
        method: "POST",
        body: JSON.stringify({ modes }),
      });
    } catch (e) {
      console.warn("Failed to save device modes bulk:", e);
    }
  }, []);

  const rescanGovee = useCallback(async () => {
    setRescanning(true);
    try {
      const scanStartedAt = Date.now();
      const data = await api("/discover/govee");
      applyGoveeScan(data, scanStartedAt);
    } catch (e) {
      console.warn("Govee rescan failed:", e);
    } finally {
      setRescanning(false);
    }
  }, []);

  // Re-read the Hue lights from the bridge. Unlike Govee there is nothing to
  // "discover" — the bridge already knows every paired light — but a light on a
  // wall switch goes `reachable: false` when the switch is cut and comes back
  // when it's restored, and the app only learns that by asking again. This is
  // the targeted version of the header's ↻ (which reloads everything): one
  // bridge round-trip, so it's cheap enough to press repeatedly while waiting
  // for a light to rejoin the mesh.
  const rescanHue = useCallback(async () => {
    setHueRescanning(true);
    try {
      const [lights, groups] = await Promise.all([
        api("/hue/lights").catch(() => ({ lights: [] })),
        api("/hue/groups").catch(() => ({ groups: [] })),
      ]);
      setHueLights(lights.lights || []);
      setHueGroups(groups.groups || []);
    } catch (e) {
      console.warn("Hue re-scan failed:", e);
    } finally {
      setHueRescanning(false);
    }
  }, []);

  // "Set here" — put back the look LightEmUp recorded, after something else
  // (usually a Google Home routine forcing a plain color temperature) has
  // changed the room. A scene replays asynchronously server-side, so wait a
  // moment before resyncing or the status would still read as diverged.
  const reapplyRoom = useCallback(async (roomName) => {
    trackUse("act", { s: "room", room: roomName, a: "set-here" });
    try {
      const res = await api("/rooms/reapply", {
        method: "POST", body: JSON.stringify({ room_name: roomName }),
      });
      await new Promise(r => setTimeout(r, res && res.async ? 3000 : 800));
      await loadAll();
    } catch (e) {
      console.warn("Re-apply failed:", e);
    }
  }, [loadAll]);

  // One handler for the offline badge on any card — each vendor's "check again"
  // means something different (ask the bridge vs re-scan the LAN), so dispatch on
  // the device type rather than making every call site know.
  const recheckDevice = useCallback((light) => (
    light?.type === "hue" ? rescanHue() : rescanGovee()
  ), [rescanHue, rescanGovee]);

  const forgetGoveeDevice = useCallback(async (mac) => {
    try {
      await api(`/govee/known/${encodeURIComponent(mac)}`, { method: "DELETE" });
      setMissingGovee(prev => prev.filter(d => d.mac !== mac));
    } catch (e) {
      console.warn("Failed to forget device:", e);
    }
  }, []);

  const refreshSegmentState = useCallback(async () => {
    try {
      const data = await api("/govee/segment-state");
      setSegmentState(data?.state || {});
    } catch (e) {
      console.warn("Failed to refresh segment state:", e);
    }
  }, []);

  // Reload segment info when toggled from LightningPanel
  useEffect(() => {
    const handler = () => {
      api("/govee/segment-info")
        .then(data => setSegmentInfo(data))
        .catch(() => {});
    };
    window.addEventListener("lightemup-reload-segments", handler);
    return () => window.removeEventListener("lightemup-reload-segments", handler);
  }, []);

  const startLightning = async (roomName) => {
    trackUse("act", { s: "lightning", room: roomName, a: "start" });
    try {
      await api("/scenes/lightning/start", {
        method: "POST",
        body: JSON.stringify({ room_name: roomName }),
      });
      setLightningActiveRooms(prev => [...prev, roomName]);
    } catch (e) {
      console.error("Failed to start lightning:", e);
    }
  };

  const stopLightning = async (roomName) => {
    trackUse("act", { s: "lightning", room: roomName, a: "stop" });
    try {
      await api("/scenes/lightning/stop", {
        method: "POST",
        body: JSON.stringify({ room_name: roomName }),
      });
      setLightningActiveRooms(prev => prev.filter(r => r !== roomName));
    } catch (e) {
      console.error("Failed to stop lightning:", e);
    }
  };

  const refreshState = async () => {
    setRefreshing(true);
    // The button says "Refresh all device states", and Govee's live state only
    // comes from a LAN scan, which loadAll skips after the first load (v3.51.6).
    // The scan takes several seconds, so it runs in the background and the Govee
    // list updates when it lands; the spinner covers the quick part.
    rescanGovee();
    refreshKasa(true);      // broadcast too: a moved or new Kasa switch (v3.73.0)
    refreshAidot(true);
    try {
      await loadAll();
    } finally {
      setRefreshing(false);
    }
  };

  const controlHueLight = async (light, cmd) => {
    trackUse("act", { s: "light", a: usageCmdKind(cmd), key: `hue:${light.id}` });
    api("/hue/light", {
      method: "POST",
      body: JSON.stringify({ light_id: light.id, ...cmd }),
    }).then(res => {
      // We showed it as off but the bridge says it's on (someone switched it on
      // since our last refresh), so the level went to the light instead of being
      // saved. Re-read, so the card stops showing it as off.
      if (cmd.defer && res?.was_on) refreshHueLights();
    }).catch(e => console.error("Hue control error:", e));
    setHueLights(prev => prev.map(l => {
      if (l.id === light.id) {
        const stateUpdate = {};
        if (cmd.on !== undefined) stateUpdate.on = cmd.on;
        if (cmd.brightness !== undefined) stateUpdate.brightness = cmd.brightness;
        if (cmd.r !== undefined) stateUpdate.color = { r: cmd.r, g: cmd.g, b: cmd.b };
        if (cmd.color_temp !== undefined) { stateUpdate.color_temp = cmd.color_temp; stateUpdate.color = null; }
        return { ...l, state: { ...l.state, ...stateUpdate } };
      }
      return l;
    }));
  };

  const controlGoveeDevice = async (device, cmd) => {
    trackUse("act", { s: "light", a: usageCmdKind(cmd), key: `govee:${goveeSlug(device)}` });
    api("/govee/control", {
      method: "POST",
      body: JSON.stringify({ ip: device.ip, mac: device.mac, ...cmd }),
    }).catch(e => console.error("Govee control error:", e));
    setGoveeDevices(prev => prev.map(d => {
      if (d.ip === device.ip) {
        const stateUpdate = {};
        if (cmd.on !== undefined) stateUpdate.on = cmd.on;
        if (cmd.brightness !== undefined) stateUpdate.brightness = cmd.brightness;
        if (cmd.r !== undefined) stateUpdate.color = { r: cmd.r, g: cmd.g, b: cmd.b };
        if (cmd.color_temp_kelvin !== undefined) { stateUpdate.color_temp = cmd.color_temp_kelvin; stateUpdate.color = null; }
        return { ...d, state: { ...d.state, ...stateUpdate } };
      }
      return d;
    }));
  };

  // Drive EVERY discovered light at once (the global All On / Off / Soft White
  // bar). Vendor commands differ: Hue takes color_temp in mireds, Govee takes
  // color_temp_kelvin — so pass each its own cmd. Fire-and-forget per device.
  // "All lights off" goes through ONE backend call (v3.43.0). It used to fan out
  // from here, one request per device, all in the same tick — the biggest burst
  // this app can aim at a bridge with a ~10 command/second ceiling, and with no
  // verify behind any of it. The backend drives each room through control_room
  // (pacing, "Now showing", Hue read-back, Govee power verify) and then the
  // devices in no room, with the verifies coalesced into one pass for the house.
  // The optimistic paint stays local and instant, exactly as before.
  const controlAll = (on) => {
    trackUse("act", { s: "live", a: on ? "all-on" : "all-off" });
    api("/all/control", { method: "POST", body: JSON.stringify({ on }) })
      .catch(e => console.error("All-lights control error:", e));
    setHueLights(prev => prev.map(l => ({ ...l, state: { ...l.state, on } })));
    setGoveeDevices(prev => prev.map(d => ({ ...d, state: { ...d.state, on } })));
    // Only Kasa switches IN A ROOM are lights; the rest (a printer) are left alone.
    const inRoom = new Set(Object.values(rooms).flatMap(r => r.kasa_devices || []));
    setKasaDevices(prev => prev.map(d => inRoom.has(d.slug) ? { ...d, state: { ...d.state, on } } : d));
    const aidotIn = new Set(Object.values(rooms).flatMap(r => r.aidot_devices || []));
    setAidotDevices(prev => prev.map(d => aidotIn.has(d.slug) ? { ...d, state: { ...d.state, on } } : d));
  };

  // Soft White / Cool White for one room. Same reasoning: the room header used to
  // issue one PUT per light from the browser, bypassing the staggering, the
  // verify, the ct_rgb white calibration and the "Now showing" record (which it
  // then had to POST separately to make up for). `_apply_room_white` on the Pi
  // already did all of that for the scheduler — this just points the buttons at it,
  // so a scheduled 2700K and pressing Soft White are finally the same code path.
  // `brightness` (%) is 100 for the header shortcuts; the Whole Room panel's
  // White passes the room's own level (v3.62.2).
  const roomWhite = async (roomName, kelvin, brightness = 100) => {
    trackUse("act", { s: "room", room: roomName,
      a: brightness !== 100 ? "white" : kelvin <= 3500 ? "soft-white" : "cool-white" });
    api("/rooms/white", {
      method: "POST",
      body: JSON.stringify({ room_name: roomName, kelvin, brightness }),
    }).catch(e => console.error("Room white error:", e));

    const room = rooms[roomName] || {};
    const skip = new Set(roomExcluded[roomName] || []);
    const hueIds = new Set((room.hue_light_ids || []).filter(id => !skip.has(`hue:${id}`)));
    const goveeSlugs = new Set((room.govee_devices || []).filter(s => !skip.has(`govee:${s}`)));
    const bri254 = Math.max(1, Math.round(brightness * 254 / 100));
    if (hueIds.size > 0) {
      setHueLights(prev => prev.map(l => hueIds.has(l.id)
        ? { ...l, state: { ...l.state, on: true, brightness: bri254 } } : l));
    }
    if (goveeSlugs.size > 0) {
      setGoveeDevices(prev => prev.map(d => goveeSlugs.has(goveeSlug(d))
        ? { ...d, state: { ...d.state, on: true, brightness } } : d));
    }
    const kasaSlugs = new Set(room.kasa_devices || []);
    if (kasaSlugs.size > 0) {
      setKasaDevices(prev => prev.map(d => kasaSlugs.has(d.slug)
        ? { ...d, state: { ...d.state, on: true } } : d));
    }
    const aidotSlugs = new Set((room.aidot_devices || []).filter(s => !skip.has(`aidot:${s}`)));
    if (aidotSlugs.size > 0) {
      setAidotDevices(prev => prev.map(d => aidotSlugs.has(d.slug)
        ? { ...d, state: { ...d.state, on: true, brightness, color_temp: kelvin, color: null } } : d));
    }
  };

  // Exclude one light from its room's looks, or return it (v3.59.0). Optimistic;
  // the server answers with the room's list, which is then the truth.
  const setLightExcluded = useCallback((roomName, key, excluded) => {
    trackUse("act", { s: "room", room: roomName, a: excluded ? "exclude" : "include", key });
    setRoomExcluded(prev => {
      const cur = (prev[roomName] || []).filter(k => k !== key);
      return { ...prev, [roomName]: excluded ? [...cur, key] : cur };
    });
    api("/rooms/exclude", {
      method: "POST", body: JSON.stringify({ room_name: roomName, key, excluded }),
    }).then(res => setRoomExcluded(prev => ({ ...prev, [roomName]: res.excluded || [] })))
      .catch(e => console.error("Exclude failed:", e));
  }, []);
  const releaseExcluded = useCallback((roomName) => {
    trackUse("act", { s: "room", room: roomName, a: "release-excluded" });
    setRoomExcluded(prev => ({ ...prev, [roomName]: [] }));
    api("/rooms/exclude/clear", { method: "POST", body: JSON.stringify({ room_name: roomName }) })
      .catch(e => console.error("Release failed:", e));
  }, []);

  const controlRoom = async (roomName, cmd) => {
    // cmd can be { on: bool } or { on, brightness, r, g, b }
    trackUse("act", { s: "room", room: roomName, a: usageCmdKind(cmd) });
    // Mirror the backend's rule for the optimistic update (v3.59.0): a LOOK (a
    // color or a level) leaves excluded lights alone; turning the room off
    // reaches them and clears the exclusions.
    const carriesLook = cmd.r !== undefined || cmd.brightness !== undefined;
    const skipKeys = new Set(carriesLook ? (roomExcluded[roomName] || []) : []);
    if (cmd.on === false) setRoomExcluded(prev => ({ ...prev, [roomName]: [] }));
    api("/rooms/control", {
      method: "POST",
      body: JSON.stringify({ room_name: roomName, ...cmd }),
    }).then(res => {
      // The same stale "off" for a room: some of its Hue lights were on and took
      // the level now (see controlHueLight).
      if (cmd.defer && res?.live?.length) refreshHueLights();
    }).catch(e => console.error("Room control error:", e));

    // Optimistic update for all devices in this room
    const room = rooms[roomName] || {};
    const hueIds = new Set(room.hue_light_ids || []);
    const goveeSlugs = new Set(room.govee_devices || []);

    if (hueIds.size > 0) {
      setHueLights(prev => prev.map(l => {
        if (!hueIds.has(l.id) || skipKeys.has(`hue:${l.id}`)) return l;
        const stateUpdate = {};
        if (cmd.on !== undefined) stateUpdate.on = cmd.on;
        if (cmd.brightness !== undefined) stateUpdate.brightness = Math.round(cmd.brightness * 254 / 100);
        return { ...l, state: { ...l.state, ...stateUpdate } };
      }));
    }

    if (goveeSlugs.size > 0) {
      setGoveeDevices(prev => prev.map(d => {
        if (!goveeSlugs.has(goveeSlug(d)) || skipKeys.has(`govee:${goveeSlug(d)}`)) return d;
        const stateUpdate = {};
        if (cmd.on !== undefined) stateUpdate.on = cmd.on;
        if (cmd.brightness !== undefined) stateUpdate.brightness = cmd.brightness;
        if (cmd.r !== undefined) stateUpdate.color = { r: cmd.r, g: cmd.g, b: cmd.b };
        return { ...d, state: { ...d.state, ...stateUpdate } };
      }));
    }

    // Kasa switches follow the room's power: on, off, or a color (v3.72.0).
    const kasaOn = cmd.on === false ? false : (cmd.on || cmd.r !== undefined) ? true : null;
    const kasaSlugs = new Set(room.kasa_devices || []);
    if (kasaOn !== null && kasaSlugs.size > 0) {
      setKasaDevices(prev => prev.map(d => kasaSlugs.has(d.slug)
        ? { ...d, state: { ...d.state, on: kasaOn } } : d));
    }
    // AiDot lights take the whole command (v3.76.0); a color turns them on, and a
    // level on one that's off is kept for its next power-on, as the Pi does.
    const aidotSlugs = new Set(room.aidot_devices || []);
    if (aidotSlugs.size > 0) {
      setAidotDevices(prev => prev.map(d => {
        if (!aidotSlugs.has(d.slug) || skipKeys.has(`aidot:${d.slug}`) || cmd.defer) return d;
        const st = { ...d.state };
        if (cmd.on !== undefined) st.on = cmd.on;
        if (cmd.r !== undefined) { st.on = true; st.color = { r: cmd.r, g: cmd.g, b: cmd.b }; st.color_temp = null; }
        if (cmd.brightness !== undefined && (st.on || cmd.on)) st.brightness = cmd.brightness;
        return { ...d, state: st };
      }));
    }
  };

  const handleLayoutChange = (roomName, layout) => {
    // Recorded only after a touch INSIDE the full-window editor (v3.51.2): a
    // layout fitted to its contents when the editor opens lands here too, and
    // that isn't anyone editing anything.
    if (usageTouchedWithin("room:map-editor")) {
      trackUse("act", { s: "room:map", a: "edit", room: roomName });
    }
    setRoomLayouts(prev => ({ ...prev, [roomName]: layout }));
  };

  // Fixtures: each device_key belongs to at most one fixture. Optimistic
  // local update mirrors the backend's strip-from-other-fixtures behavior.
  // On failure we roll back so the UI matches disk and surface a banner —
  // a silent failure here is how fixtures vanished after a refresh before.
  const upsertFixture = async (fixtureId, name, members) => {
    let snapshot;
    setFixtures(prev => {
      snapshot = prev;
      const next = {};
      const incoming = new Set(members);
      Object.entries(prev).forEach(([fid, fix]) => {
        if (fid === fixtureId) return;
        const kept = (fix.members || []).filter(m => !incoming.has(m));
        if (kept.length > 0) next[fid] = { ...fix, members: kept };
      });
      next[fixtureId] = { name, members };
      return next;
    });
    try {
      await api("/fixtures", {
        method: "POST",
        body: JSON.stringify({ fixture_id: fixtureId, name, members }),
      });
    } catch (e) {
      console.error("Failed to save fixture:", e);
      setFixtures(snapshot);
      setError(`Failed to save fixture "${name}" — change rolled back. (${e.message})`);
    }
  };

  const deleteFixture = async (fixtureId) => {
    let snapshot;
    setFixtures(prev => {
      snapshot = prev;
      const next = { ...prev };
      delete next[fixtureId];
      return next;
    });
    try {
      await api(`/fixtures/${encodeURIComponent(fixtureId)}`, { method: "DELETE" });
    } catch (e) {
      console.error("Failed to delete fixture:", e);
      setFixtures(snapshot);
      const fixName = snapshot?.[fixtureId]?.name || fixtureId;
      setError(`Failed to delete fixture "${fixName}" — change rolled back. (${e.message})`);
    }
  };

  if (loading) {
    return (
      <div style={{
        minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center",
        background: "#0a0f1e", color: "#94a3b8", fontFamily: "'Geist', -apple-system, sans-serif",
      }}>
        <div style={{ textAlign: "center", padding: "0 24px" }}>
          {/* Uses the global `pulse` keyframe (index.html), identical to the static
              pre-mount loader in #root, so the React takeover is a seamless handoff. */}
          <div style={{ fontSize: 48, marginBottom: 14, animation: "pulse 1.4s ease-in-out infinite" }}>🔆</div>
          <div style={{ fontSize: 18, fontWeight: 700, color: "#e2e8f0", marginBottom: 8 }}>LightEmUp</div>
          <div style={{ fontSize: 13, color: "#94a3b8", minHeight: 18, transition: "opacity 0.2s" }}>{loadingStatus}</div>
        </div>
      </div>
    );
  }

  const getRoomLights = (roomName) => {
    const room = rooms[roomName] || {};
    return {
      hue: hueLights.filter(l => (room.hue_light_ids || []).includes(l.id)),
      govee: goveeDevices.filter(d => (room.govee_devices || []).includes(goveeSlug(d))),
    };
  };

  // Every light in a room, by name, for a schedule aimed at one light (v3.73.0).
  const scheduleLights = sortLightsByName([
    ...hueLights, ...goveeDevices,
    ...kasaDevices.filter(k => Object.values(rooms).some(r => (r.kasa_devices || []).includes(k.slug))),
    ...aidotDevices.filter(k => Object.values(rooms).some(r => (r.aidot_devices || []).includes(k.slug))),
  ], nicknames)
    .map(l => ({ key: deviceKey(l), name: getDeviceDisplayName(l, nicknames).nickname
                 || getDeviceDisplayName(l, nicknames).friendlyName }))
    .map(l => ({ ...l, room: Object.keys(rooms).find(r => {
      const rm = rooms[r], [kind, id] = [l.key.split(":")[0], l.key.slice(l.key.indexOf(":") + 1)];
      return kind === "hue" ? (rm.hue_light_ids || []).includes(id)
        : kind === "govee" ? (rm.govee_devices || []).includes(id)
        : kind === "aidot" ? (rm.aidot_devices || []).includes(id)
        : (rm.kasa_devices || []).includes(id);
    }) }))
    .filter(l => l.room);
  // Kasa switches in some room: those are lights; the rest are Settings-only (v3.72.0).
  const kasaInRoom = new Set(Object.values(rooms).flatMap(r => r.kasa_devices || []));
  const aidotInRoom = new Set(Object.values(rooms).flatMap(r => r.aidot_devices || []));   // v3.76.0
  const unassignedHue = hueLights.filter(l => !Object.values(rooms).some(r => (r.hue_light_ids || []).includes(l.id)));
  const unassignedGovee = goveeDevices.filter(d => !Object.values(rooms).some(r => (r.govee_devices || []).includes(goveeSlug(d))));

  // device_key → room name, for the room caption on a card.
  const deviceRoomMap = {};
  Object.entries(rooms).forEach(([rn, room]) => {
    (room.hue_light_ids || []).forEach(id => { deviceRoomMap[`hue:${id}`] = rn; });
    (room.govee_devices || []).forEach(slug => { deviceRoomMap[`govee:${slug}`] = rn; });
    (room.kasa_devices || []).forEach(slug => { deviceRoomMap[`kasa:${slug}`] = rn; });
    (room.aidot_devices || []).forEach(slug => { deviceRoomMap[`aidot:${slug}`] = rn; });
  });

  // ONE place that assembles a LightCard's props (v3.33.0). All Lights and the
  // Favorites strip both render through it, so an expanded favorite behaves
  // identically to the same light in the grid — there's no second prop list to
  // fall behind (the Govee segment context below is exactly the sort of thing a
  // copy would miss).
  const renderLightCard = (light) => {
    // A Kasa switch (v3.73.0) is On/Off only: its own small card, same star.
    if (light.type === "kasa") {
      const key = `kasa:${light.slug}`;
      return (
        <KasaLightCard key={key} device={light}
          nickname={nicknames?.[key]} onNicknameChange={updateNickname}
          onControl={controlKasa}
          isFavorite={favoriteLights.includes(key)}
          onToggleFavorite={() => toggleFavoriteLight(key)} />
      );
    }
    if (light.type === "aidot") {        // v3.76.0
      const key = `aidot:${light.slug}`;
      return (
        <AidotLightCard key={key} device={light}
          nickname={nicknames?.[key]} onNicknameChange={updateNickname}
          onCommand={controlAidot}
          favorites={favoriteColors} onFavoritesChange={updateFavorites}
          isFavorite={favoriteLights.includes(key)}
          onToggleFavorite={() => toggleFavoriteLight(key)} />
      );
    }
    if (light.type === "hue") {
      const key = `hue:${light.id}`;
      return (
        <LightCard key={`hue-${light.id}`} light={light} onControl={controlHueLight}
          favorites={favoriteColors} onFavoritesChange={updateFavorites}
          nicknames={nicknames} onNicknameChange={updateNickname}
          onRecheck={recheckDevice}
          isFavorite={favoriteLights.includes(key)}
          onToggleFavorite={() => toggleFavoriteLight(key)}
          roomName={deviceRoomMap[key]} />
      );
    }
    // Pass the same segment context the room view uses, so segmented (hexa)
    // lights stay in segment mode here. Without it the card falls back to
    // whole-light brightness, which can't take on a device showing segments
    // (needs a power-cycle) and wipes the applied palette. With it, brightness
    // scales segments in place.
    const devKey = `govee:${goveeSlug(light)}`;
    const persistedEntry = light.ip && segmentState ? segmentState[light.ip] : null;
    const segColors = {};
    if (persistedEntry?.colors) {
      Object.entries(persistedEntry.colors).forEach(([k, v]) => { segColors[parseInt(k)] = v; });
    }
    return (
      <LightCard key={`govee-${goveeSlug(light)}`} light={light}
        onControl={(l, cmd) => {
          controlGoveeDevice(l, cmd);
          if (refreshSegmentState && (cmd.r !== undefined || cmd.on === false)) {
            setTimeout(refreshSegmentState, 200);
          }
        }}
        favorites={favoriteColors} onFavoritesChange={updateFavorites}
        nicknames={nicknames} onNicknameChange={updateNickname}
        onRecheck={recheckDevice}
        isFavorite={favoriteLights.includes(devKey)}
        onToggleFavorite={() => toggleFavoriteLight(devKey)}
        roomName={deviceRoomMap[devKey]}
        segmentInfo={segmentInfo}
        segmentColors={Object.keys(segColors).length > 0 ? segColors : null}
        segmentBrightness={persistedEntry?.brightness}
        onSegmentStateRefresh={refreshSegmentState}
        controlMode={deviceModes?.[devKey]}
        onControlModeChange={(m) => updateDeviceMode && updateDeviceMode(devKey, m)}
        segmentFillMode={segmentFillModes?.[devKey]}
        onSegmentFillModeChange={(m) => updateSegmentFillMode && updateSegmentFillMode(devKey, m)}
        onSegmentCountChange={updateSegmentCount}
        calibration={calibration} onOpenCalibration={openCalibration} />
    );
  };

  return (
    <PickerStyleContext.Provider value={pickerStyle}>
    <div style={{
      minHeight: "100vh",
      background: "linear-gradient(180deg, #0a0f1e 0%, #0f172a 50%, #0a0f1e 100%)",
      fontFamily: "'Geist', -apple-system, sans-serif", color: "#f8fafc",
    }}>
      <header style={{
        padding: isMobile ? "12px 14px" : "20px 24px", borderBottom: "1px solid #1e293b",
        display: "flex", justifyContent: "space-between", alignItems: "center",
        flexWrap: "wrap", gap: 8,
        position: "sticky", top: 0, background: "rgba(10,15,30,0.95)",
        backdropFilter: "blur(12px)", zIndex: 100,
      }}>
        <ReachBanner onRetry={() => loadAll()} isMobile={isMobile} />
        <div style={{ display: "flex", alignItems: "center", gap: isMobile ? 8 : 12 }}>
          <span style={{ fontSize: isMobile ? 22 : 28 }}>🔆</span>
          <h1 style={{ fontSize: isMobile ? 18 : 22, fontWeight: 800, margin: 0, letterSpacing: -0.5 }}>LightEmUp</h1>
          <button
            onClick={refreshState}
            disabled={refreshing}
            title="Refresh all device states"
            style={{
              width: 32, height: 32, borderRadius: "50%", border: "1px solid #334155",
              background: refreshing ? "rgba(99,102,241,0.15)" : "transparent",
              color: refreshing ? "#a5b4fc" : "#64748b",
              cursor: refreshing ? "default" : "pointer",
              display: "flex", alignItems: "center", justifyContent: "center",
              fontSize: 16, transition: "all 0.2s",
              animation: refreshing ? "spin 1s linear infinite" : "none",
            }}
          >
            ↻
          </button>
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <button
            onClick={() => config?.hue_paired ? setActiveTab("settings") : setShowHueSetup(true)}
            style={{
              display: "inline-flex", alignItems: "center", gap: 6,
              padding: "4px 12px", borderRadius: 20, border: "none", cursor: "pointer",
              background: config?.hue_paired ? "rgba(74,222,128,0.15)" : "rgba(248,113,113,0.15)",
              color: config?.hue_paired ? "#4ade80" : "#f87171",
              fontSize: 12, fontWeight: 600, letterSpacing: 0.5,
            }}
            title={config?.hue_paired ? "Hue Bridge connected" : "Click to set up Hue Bridge"}
          >
            <span style={{
              width: 7, height: 7, borderRadius: "50%",
              background: config?.hue_paired ? "#4ade80" : "#f87171",
              boxShadow: config?.hue_paired ? "0 0 6px #4ade80" : "none",
            }} />
            Hue {config?.hue_paired ? "" : "(Setup)"}
          </button>
          {(() => {
            // Three states for the Govee badge:
            //   missing > 0  → amber: some known devices didn't answer
            //   found > 0    → green: all known devices online
            //   none         → red:   nothing on the network
            const found = goveeDevices.length;
            const missing = missingGovee.length;
            const known = found + missing;
            const state = missing > 0 ? "missing" : (found > 0 ? "ok" : "none");
            const palette = {
              ok:      { bg: "rgba(74,222,128,0.15)",  fg: "#4ade80", dot: "#4ade80", glow: "0 0 6px #4ade80" },
              missing: { bg: "rgba(251,191,36,0.18)",  fg: "#fbbf24", dot: "#fbbf24", glow: "0 0 6px #fbbf24" },
              none:    { bg: "rgba(248,113,113,0.15)", fg: "#f87171", dot: "#f87171", glow: "none" },
            }[state];
            const label = state === "missing" ? `Govee (${found}/${known})` : `Govee (${found})`;
            const titleText = state === "missing"
              ? `${found} of ${known} known Govee devices online — ${missing} missing`
              : (state === "ok" ? `${found} Govee devices found` : "Click to open Govee settings");
            return (
              <button
                onClick={() => setActiveTab("settings")}
                style={{
                  display: "inline-flex", alignItems: "center", gap: 6,
                  padding: "4px 12px", borderRadius: 20, border: "none", cursor: "pointer",
                  background: palette.bg, color: palette.fg,
                  fontSize: 12, fontWeight: 600, letterSpacing: 0.5,
                }}
                title={titleText}
              >
                <span style={{
                  width: 7, height: 7, borderRadius: "50%",
                  background: palette.dot, boxShadow: palette.glow,
                  animation: state === "missing" ? "pulse 1.8s ease-in-out infinite" : "none",
                }} />
                {label}
                {state === "missing" && (
                  <span style={{
                    marginLeft: 2, padding: "0 6px", borderRadius: 8,
                    background: "rgba(251,191,36,0.25)", color: "#fbbf24",
                    fontSize: 10, fontWeight: 700,
                  }}>!{missing}</span>
                )}
              </button>
            );
          })()}
          {(() => {
            // Kasa (v3.73.0), the same three states as Govee: every known switch
            // answering (green), some silent (amber, with the count), none (red).
            // Every switch the Pi knows counts, in a room or not: this is "is the
            // hardware there?", not "is it a light?".
            const known = kasaDevices.length;
            if (!known && !kasaScanning) return null;
            const found = kasaDevices.filter(k => k.responding !== false).length;
            const missing = known - found;
            const state = missing > 0 ? (found > 0 ? "missing" : "none") : "ok";
            const pal = {
              ok:      { bg: "rgba(74,222,128,0.15)",  fg: "#4ade80", glow: "0 0 6px #4ade80" },
              missing: { bg: "rgba(251,191,36,0.18)",  fg: "#fbbf24", glow: "0 0 6px #fbbf24" },
              none:    { bg: "rgba(248,113,113,0.15)", fg: "#f87171", glow: "none" },
            }[state];
            const silent = kasaDevices.filter(k => k.responding === false)
              .map(k => nicknames?.[`kasa:${k.slug}`] || k.name);
            return (
              <button onClick={() => setActiveTab("settings")}
                title={missing ? `${found} of ${known} Kasa switches answering — not answering: ${silent.join(", ")}`
                               : `${found} Kasa switch${found === 1 ? "" : "es"} answering — open Settings`}
                style={{
                  display: "inline-flex", alignItems: "center", gap: 6,
                  padding: "4px 12px", borderRadius: 20, border: "none", cursor: "pointer",
                  background: pal.bg, color: pal.fg, fontSize: 12, fontWeight: 600, letterSpacing: 0.5,
                }}>
                <span style={{ width: 7, height: 7, borderRadius: "50%", background: pal.fg, boxShadow: pal.glow,
                               animation: state === "missing" ? "pulse 1.8s ease-in-out infinite" : "none" }} />
                {missing ? `Kasa (${found}/${known})` : `Kasa (${found})`}
              </button>
            );
          })()}
          {(() => {
            // AiDot (v3.76.0): the same three states, over every light the Pi knows.
            const known = aidotDevices.length;
            if (!known && !aidotScanning) return null;
            const found = aidotDevices.filter(k => k.responding !== false).length;
            const missing = known - found;
            const state = missing > 0 ? (found > 0 ? "missing" : "none") : "ok";
            const pal = {
              ok:      { bg: "rgba(74,222,128,0.15)",  fg: "#4ade80", glow: "0 0 6px #4ade80" },
              missing: { bg: "rgba(251,191,36,0.18)",  fg: "#fbbf24", glow: "0 0 6px #fbbf24" },
              none:    { bg: "rgba(248,113,113,0.15)", fg: "#f87171", glow: "none" },
            }[state];
            const silent = aidotDevices.filter(k => k.responding === false)
              .map(k => nicknames?.[`aidot:${k.slug}`] || k.name);
            return (
              <button onClick={() => setActiveTab("settings")}
                title={missing ? `${found} of ${known} AiDot lights answering — not answering: ${silent.join(", ")}`
                               : `${found} AiDot light${found === 1 ? "" : "s"} answering — open Settings`}
                style={{
                  display: "inline-flex", alignItems: "center", gap: 6,
                  padding: "4px 12px", borderRadius: 20, border: "none", cursor: "pointer",
                  background: pal.bg, color: pal.fg, fontSize: 12, fontWeight: 600, letterSpacing: 0.5,
                }}>
                <span style={{ width: 7, height: 7, borderRadius: "50%", background: pal.fg, boxShadow: pal.glow,
                               animation: state === "missing" ? "pulse 1.8s ease-in-out infinite" : "none" }} />
                {missing ? `AiDot (${found}/${known})` : `AiDot (${found})`}
              </button>
            );
          })()}
          {/* A THIRD state, distinct from "not responding" (v3.23.1). The Hue and
              Govee badges answer "is it online right now?", which flickers — a
              light on a flipped switch is missing every evening and back every
              morning, and an amber badge for that is noise you learn to ignore.
              This one only appears once something has been gone for
              STALE_MISSING_DAYS, which is a different claim: not "offline" but
              "probably gone for good, and still cluttering your rooms". Because
              it's rare, it's allowed to be loud, and it leads straight to the
              place that removes it. */}
          {staleDevices?.count > 0 && (
            <button
              onClick={() => setActiveTab("settings")}
              title={`Missing ${staleDevices.threshold_days}+ days: ${
                staleDevices.devices.map(d => `${d.name} (${d.days}d${d.room ? `, ${d.room}` : ""})`).join(", ")
              } — open Settings to remove`}
              style={{
                display: "inline-flex", alignItems: "center", gap: 6,
                padding: "4px 12px", borderRadius: 20, cursor: "pointer",
                border: "1px solid #b45309", background: "rgba(180,83,9,0.25)",
                color: "#fdba74", fontSize: 12, fontWeight: 700, letterSpacing: 0.3,
              }}
            >
              <span style={{ fontSize: 11 }}>⚠</span>
              {staleDevices.count} gone {staleDevices.threshold_days}+ days
            </button>
          )}
        </div>
      </header>

      <nav style={{ display: "flex", gap: 4, padding: isMobile ? "8px 10px" : "12px 24px", borderBottom: "1px solid #1e293b", flexWrap: "wrap", overflowX: "auto" }}>
        {["rooms", "all lights", "schedules", "assign rooms", "settings"].map(tab => (
          <button
            key={tab} onClick={() => setActiveTab(tab)}
            style={{
              padding: isMobile ? "7px 12px" : "8px 20px", borderRadius: 8, border: "none",
              background: activeTab === tab ? "#6366f1" : "transparent",
              color: activeTab === tab ? "#fff" : "#64748b",
              fontSize: isMobile ? 12 : 13, fontWeight: 600, cursor: "pointer",
              textTransform: "capitalize", transition: "all 0.2s",
              whiteSpace: "nowrap",
            }}
          >{tab}</button>
        ))}
        {/* LightEmUp Express (v3.64.1): a plain link, not a tab — it's its own
            page, the one people pin to a phone's home screen. Its "Open the app ›"
            comes back here. */}
        <a
          href="/express"
          title="LightEmUp Express — big buttons for your home screen"
          style={{
            padding: isMobile ? "7px 12px" : "8px 20px", borderRadius: 8,
            color: "#64748b", fontSize: isMobile ? 12 : 13, fontWeight: 600,
            textDecoration: "none", whiteSpace: "nowrap", transition: "all 0.2s",
          }}
        >Express ›</a>
      </nav>

      {/* Global master control — only "All Off" is globally useful; you rarely
          want to turn on every outside light + every empty room at once. The
          "on" shortcuts (Soft/Cool White) live per-room in each RoomSection
          header, where they actually make sense.
          ZONES sit here too (v3.15.0): "all downstairs off" is a panic button,
          and a panic button has to be reachable from wherever you already are —
          this bar renders on every tab. Zones with no members render nothing. */}
      {/* The strip needs to announce ITSELF, not just its buttons (v3.19.1).
          Sitting flush under the tabs with only sub-labels ("All Lights",
          "Zones"), it read as the top of whatever page you were on — land on
          Schedules and the first thing you see is an unexplained row of on/off
          controls that has nothing to do with scheduling. "LIVE" names what
          separates it from every page below: these act on the house right now.
          The tint + inset border make it chrome rather than content. */}
      <div data-usage-surface="live" style={{
        padding: isMobile ? "8px 10px" : "9px 24px",
        background: "rgba(2,6,23,0.55)",
        borderBottom: "1px solid #1e293b",
        display: "flex", gap: isMobile ? 6 : 8, flexWrap: "wrap", alignItems: "center",
      }}>
        <span
          title="Acts on your lights right now — always here, on every tab"
          style={{
            display: "inline-flex", alignItems: "center", gap: 5,
            fontSize: 10, color: "#94a3b8", fontWeight: 800,
            textTransform: "uppercase", letterSpacing: 0.8,
            padding: "3px 8px", borderRadius: 999,
            border: "1px solid #334155", background: "rgba(148,163,184,0.08)",
            marginRight: 2, whiteSpace: "nowrap",
          }}>
          <span style={{
            width: 6, height: 6, borderRadius: 3, background: "#4ade80", flexShrink: 0,
          }} />
          Live
        </span>
        <button
          onClick={() => controlAll(false)}
          title="Turn every light in the house off"
          style={{ padding: isMobile ? "6px 12px" : "7px 16px", borderRadius: 8, border: "1px solid #334155", background: "transparent", color: "#e2e8f0", fontSize: isMobile ? 12 : 13, fontWeight: 700, cursor: "pointer", whiteSpace: "nowrap" }}
        >All lights off</button>
        <ZoneBar zones={zones} onControl={controlZone} isMobile={isMobile} />
      </div>

      {/* Ask (v3.60.0): say or type what the lights should do. Chrome like the
          Live bar above it, so it's on every tab; renders nothing until an
          Anthropic key is saved in Settings. */}
      <AskBar enabled={!!config?.anthropic_api_key_set} onDone={() => loadAll()} isMobile={isMobile} />

      {/* Favorites is APP CHROME, not page content (v3.35.0). It started inside
          the Rooms and All Lights tabs, which made it a sub-section of a page
          and meant it vanished the moment you went anywhere else — while the
          whole reason it exists is to be the shortest path to a few specific
          lights. It now sits directly under the Live bar, on every tab, for the
          same reason that bar does: a control you reach for constantly has to
          be reachable from wherever you already are.
          Renders nothing at all when nothing is pinned (bar the one-line hint on
          All Lights), so it costs nothing for anyone not using it. */}
      <FavoriteLightsBar
        favoriteKeys={favoriteLights}
        hueLights={hueLights} goveeDevices={goveeDevices} kasaDevices={kasaDevices}
        aidotDevices={aidotDevices}
        nicknames={nicknames} deviceRoomMap={deviceRoomMap}
        onControlHue={controlHueLight} onControlGovee={controlGoveeDevice}
        onControlKasa={controlKasa} onControlAidot={controlAidot}
        onToggleFavorite={toggleFavoriteLight}
        renderCard={renderLightCard}
        showEmptyHint={activeTab === "all lights"}
        isMobile={isMobile}
      />

      {/* A storm is started out of curiosity and then wanted OFF immediately
          (v3.51.0). Its Stop used to live inside that room's drawer — several
          taps away from wherever you were standing, and invisible from every
          other tab. This is fixed to the bottom of the screen for as long as any
          storm runs, and renders nothing when none does. */}
      <StormStopBar rooms={lightningActiveRooms} onStop={stopLightning} isMobile={isMobile} />

      <main data-usage-surface={`tab:${activeTab}`}
        style={{ padding: isMobile ? 12 : 24, maxWidth: 1200, margin: "0 auto" }}>
        {error && (
          <div style={{
            padding: 16, borderRadius: 12,
            background: "rgba(248,113,113,0.1)", border: "1px solid rgba(248,113,113,0.3)",
            color: "#f87171", marginBottom: 24,
          }}>{error}</div>
        )}

        {activeTab === "rooms" && (
          <>
            {/* Add-room control — top of the Rooms tab so a new room can be
                created without detouring through Assign Rooms. */}
            <div style={{
              display: "flex", gap: 8, marginBottom: isMobile ? 14 : 20,
              flexWrap: "wrap", alignItems: "center",
            }}>
              <input
                type="text" value={newRoomName}
                onChange={(e) => setNewRoomName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") addRoom(newRoomName).then(ok => { if (ok) setNewRoomName(""); });
                }}
                placeholder="New room name…"
                style={{
                  flex: "1 1 200px", minWidth: 0,
                  padding: isMobile ? "9px 12px" : "10px 14px", borderRadius: 10,
                  border: "1px solid #334155", background: "#0f172a",
                  color: "#f1f5f9", fontSize: isMobile ? 14 : 14, outline: "none",
                }}
              />
              <button
                onClick={() => addRoom(newRoomName).then(ok => { if (ok) setNewRoomName(""); })}
                disabled={!newRoomName.trim() || !!rooms[newRoomName.trim()]}
                style={{
                  padding: isMobile ? "9px 16px" : "10px 20px", borderRadius: 10, border: "none",
                  background: (!newRoomName.trim() || !!rooms[newRoomName.trim()]) ? "#334155" : "#6366f1",
                  color: (!newRoomName.trim() || !!rooms[newRoomName.trim()]) ? "#64748b" : "#fff",
                  fontSize: isMobile ? 13 : 14, fontWeight: 600,
                  cursor: (!newRoomName.trim() || !!rooms[newRoomName.trim()]) ? "default" : "pointer",
                  whiteSpace: "nowrap",
                }}
              >+ Add Room</button>
              {!!newRoomName.trim() && !!rooms[newRoomName.trim()] && (
                <span style={{ fontSize: 12, color: "#f87171", flex: "1 1 100%" }}>
                  A room named "{newRoomName.trim()}" already exists.
                </span>
              )}
            </div>
            {Object.keys(rooms).map(roomName => {
              const { hue, govee } = getRoomLights(roomName);
              return (
                <RoomSection key={roomName} name={roomName}
                  hueLights={hue} goveeDevices={govee}
                  onControlHue={controlHueLight} onControlGovee={controlGoveeDevice}
                  onControlRoom={controlRoom}
                  favorites={favoriteColors} onFavoritesChange={updateFavorites}
                  nicknames={nicknames} onNicknameChange={updateNickname}
                  lightningActive={lightningActiveRooms.includes(roomName)}
                  onLightningStart={() => startLightning(roomName)}
                  onLightningStop={() => stopLightning(roomName)}
                  segmentInfo={segmentInfo}
                  segmentState={segmentState}
                  onSegmentStateRefresh={refreshSegmentState}
                  deviceModes={deviceModes}
                  onDeviceModeChange={updateDeviceMode}
                  sceneAddress={sceneAddress}
                  onSceneAddressChange={updateSceneAddress}
                  unassignedDevices={unassignedDevices}
                  onAssignDevices={assignDevicesToRoom}
                  onNavigate={setActiveTab}
                  onDeviceModesBulkChange={updateDeviceModesBulk}
                  segmentFillModes={segmentFillModes}
                  onSegmentFillModeChange={updateSegmentFillMode}
                  onSegmentCountChange={updateSegmentCount}
                  roomLayouts={roomLayouts}
                  onLayoutChange={handleLayoutChange}
                  fixtures={fixtures}
                  onFixtureUpsert={upsertFixture}
                  onFixtureDelete={deleteFixture}
                  minSatEnabled={minSatEnabled}
                  minSatPct={minSatPct}
                  savedColorState={roomColorState[roomName]}
                  lastApplied={roomLastApplied[roomName]}
                  excluded={roomExcluded[roomName] || []}
                  onToggleExclude={(key, ex) => setLightExcluded(roomName, key, ex)}
                  onReleaseExcluded={() => releaseExcluded(roomName)}
                  lastStatus={roomStatus[roomName]}
                  onReapply={reapplyRoom}
                  calibration={calibration} onOpenCalibration={openCalibration}
                  onRecheck={recheckDevice}
                  onScheduleLook={handleScheduleLook}
                  onRoomWhite={roomWhite}
                  lightshow={lightshows[roomName]}
                  lightshowPatterns={patternsWithPreviews}
                  onLightshowSave={saveLightshow}
                  onLightshowStep={stepLightshow}
                  kasaLights={[...kasaDevices.filter(k => (rooms[roomName]?.kasa_devices || []).includes(k.slug)),
                               ...aidotDevices.filter(k => (rooms[roomName]?.aidot_devices || []).includes(k.slug))]}
                  onControlKasa={controlKasa}
                  onControlAidot={controlAidot}
                  renderKasaCard={renderLightCard}
                />
              );
            })}
            {(unassignedHue.length > 0 || unassignedGovee.length > 0) && (
              <RoomSection name="Unassigned"
                hueLights={unassignedHue} goveeDevices={unassignedGovee}
                onControlHue={controlHueLight} onControlGovee={controlGoveeDevice}
                onControlRoom={(_, cmd) => {
                  // "Unassigned" is not a backend room, so /rooms/control can't
                  // target it — drive its devices directly instead (was a no-op,
                  // which made the On/Off toggle here do nothing).
                  unassignedHue.forEach(l => controlHueLight(l, cmd));
                  unassignedGovee.forEach(d => controlGoveeDevice(d, cmd));
                }}
                favorites={favoriteColors} onFavoritesChange={updateFavorites}
                nicknames={nicknames} onNicknameChange={updateNickname}
                calibration={calibration} onOpenCalibration={openCalibration}
                onRecheck={recheckDevice}
              />
            )}
          </>
        )}

        {activeTab === "all lights" && (
          <div style={{ display: "grid", gridTemplateColumns: isMobile ? "1fr" : "repeat(auto-fill, minmax(260px, 1fr))", gap: 12 }}>
            {sortLightsByName([...hueLights, ...goveeDevices, ...kasaDevices.filter(k => kasaInRoom.has(k.slug)),
                              ...aidotDevices.filter(k => aidotInRoom.has(k.slug))], nicknames)
              .map(l => renderLightCard(l))}
          </div>
        )}

        {activeTab === "schedules" && (
          <SchedulesTab
            schedules={schedules}
            rooms={Object.keys(rooms)}
            zones={zones}
            location={location}
            favorites={favoriteColors}
            onFavoritesChange={updateFavorites}
            onSave={saveSchedule}
            onDelete={deleteSchedule}
            onSaveZone={saveZone}
            onDeleteZone={deleteZone}
            pendingScene={pendingScheduleScene}
            onConsumePending={() => setPendingScheduleScene(null)}
            onNavigate={setActiveTab}
            lights={scheduleLights}
          />
        )}

        {activeTab === "assign rooms" && (
          <>
          {/* Zones group ROOMS the way rooms group devices, so membership is
              edited on the same organizational tab rather than under Schedules. */}
          <ZoneManager
            zones={zones} rooms={Object.keys(rooms)}
            onSaveZone={saveZone} onDeleteZone={deleteZone}
            onRenameZone={renameZone} isMobile={isMobile} />
          <RoomAssignment
            hueLights={hueLights} goveeDevices={goveeDevices}
            rooms={rooms} onRoomsChange={handleRoomsChange}
            onRenameRoom={renameRoom}
            nicknames={nicknames} onNicknameChange={updateNickname}
            onControlHue={controlHueLight} onControlGovee={controlGoveeDevice}
            favorites={favoriteColors} onFavoritesChange={updateFavorites}
            segmentInfo={segmentInfo} segmentState={segmentState}
            roomLayouts={roomLayouts} onLayoutChange={handleLayoutChange}
            fixtures={fixtures} onFixtureUpsert={upsertFixture} onFixtureDelete={deleteFixture}
          />
          </>
        )}

        {activeTab === "settings" && (
          <div style={{ maxWidth: 700 }}>
            <h2 style={{ fontSize: 20, fontWeight: 700, marginBottom: 20 }}>Configuration</h2>

            {/* Hue Bridge */}
            <div style={{ background: "#1e293b", borderRadius: 16, padding: 20, border: "1px solid #334155", marginBottom: 16 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                <h3 style={{ fontSize: 15, fontWeight: 600, color: "#e2e8f0", margin: 0 }}>Hue Bridge</h3>
                <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <span style={{
                    display: "inline-flex", alignItems: "center", gap: 5, fontSize: 12, color: "#94a3b8",
                  }}>
                    <span style={{
                      width: 6, height: 6, borderRadius: "50%",
                      background: config?.hue_paired ? "#4ade80" : "#f87171",
                      boxShadow: config?.hue_paired ? "0 0 4px #4ade80" : "none",
                    }} />
                    {config?.hue_paired ? "Paired" : "Not paired"}
                  </span>
                  {/* Parity with the Govee section. A light on a wall switch
                      reports unreachable while the switch is off; when it's
                      restored the bridge sees it immediately but the app won't
                      until it asks again. */}
                  {config?.hue_paired && (
                    <button
                      onClick={rescanHue} disabled={hueRescanning}
                      title="Re-check which Hue lights the bridge can reach"
                      style={{ padding: "4px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: hueRescanning ? "#475569" : "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: hueRescanning ? "wait" : "pointer" }}
                    >{hueRescanning ? "Checking…" : "Re-scan"}</button>
                  )}
                  <button onClick={() => setShowHueSetup(true)}
                    style={{ padding: "4px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: "pointer" }}
                  >{config?.hue_paired ? "Re-pair" : "Set up"}</button>
                </div>
              </div>
              <div style={{ fontSize: 12, color: "#64748b", marginBottom: 10 }}>
                IP: {config?.hue_bridge_ip || "Not found"}
                {config?.hue_username && <span style={{ marginLeft: 12 }}>User: {config.hue_username.slice(0, 12)}...</span>}
              </div>
              {hueLights.length > 0 ? (
                <div style={{ borderTop: "1px solid #334155", paddingTop: 10 }}>
                  {/* Call out unreachable lights the way the Govee section calls
                      out non-responding ones — otherwise the only clue is a small
                      badge partway down the list. */}
                  {(() => {
                    const out = hueLights.filter(l => l.state?.reachable === false).length;
                    return (
                      <div style={{ fontSize: 11, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.5, marginBottom: 6 }}>
                        {hueLights.length - out} of {hueLights.length} reachable
                        {out > 0 && (
                          <span style={{ color: "#f87171", marginLeft: 8 }}>
                            · {out} unreachable — check the wall switch, then Re-scan
                          </span>
                        )}
                      </div>
                    );
                  })()}
                  {sortLightsByName(hueLights, nicknames).map(light => {
                    const dk = `hue:${light.id}`;
                    const friendlyName = light.product_name || light.name || light.model || `Light ${light.id}`;
                    const model = light.product_name || light.model || "Unknown";
                    const reachable = light.state?.reachable !== false;
                    return (
                      <SettingsDeviceRow key={light.id}
                        deviceKey={dk} nickname={nicknames?.[dk]} friendlyName={friendlyName}
                        meta={`${model} · ID ${light.id}`}
                        statusColor={reachable ? "#4ade80" : "#f87171"}
                        statusOpacity={reachable ? 0.8 : 0.5}
                        statusLabel={reachable ? null : "unreachable"}
                        flashBody={reachable ? { light_id: String(light.id) } : null}
                        onNicknameChange={updateNickname} isMobile={isMobile}
                      />
                    );
                  })}
                  <PhantomHueCard phantoms={huePhantoms} onRemove={removeHuePhantoms}
                    isMobile={isMobile} />
                </div>
              ) : config?.hue_paired ? (
                <div style={{ fontSize: 12, color: "#64748b", fontStyle: "italic" }}>No lights found — try refreshing</div>
              ) : null}
            </div>

            {/* Govee Devices */}
            <div style={{ background: "#1e293b", borderRadius: 16, padding: 20, border: "1px solid #334155", marginBottom: 16 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                <h3 style={{ fontSize: 15, fontWeight: 600, color: "#e2e8f0", margin: 0 }}>Govee Devices</h3>
                <button
                  onClick={rescanGovee} disabled={rescanning}
                  style={{ padding: "4px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: rescanning ? "#475569" : "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: rescanning ? "wait" : "pointer" }}
                >{rescanning ? "Scanning…" : "Re-scan"}</button>
              </div>
              <GoveeStatusCheck isMobile={isMobile} />
              {(goveeDevices.length > 0 || missingGovee.length > 0) ? (
                <div>
                  <div style={{ fontSize: 11, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.5, marginBottom: 6 }}>
                    {goveeDevices.filter(d => d.responding !== false).length} responding via LAN
                    {missingGovee.length > 0 && (
                      <span style={{ color: "#f87171", marginLeft: 8 }}>· {missingGovee.length} not responding</span>
                    )}
                  </div>
                  {sortLightsByName(goveeDevices.filter(d => d.responding !== false), nicknames).map(device => {
                    const dk = `govee:${goveeSlug(device)}`;
                    const friendlyName = GOVEE_SKU_NAMES[device.sku] || device.name || device.sku || "Unknown";
                    const meta = [device.sku, device.ip, device.mac].filter(Boolean).join(" · ");
                    return (
                      <SettingsDeviceRow key={device.ip}
                        deviceKey={dk} nickname={nicknames?.[dk]} friendlyName={friendlyName}
                        meta={meta}
                        statusColor="#4ade80" statusOpacity={0.8}
                        statusLabel={calibration?.[dk] ? "◐ calibrated" : null}
                        highlight={settingsFocus?.id === `settings-device-${dk}`}
                        whiteCalibrated={!!calibration?.[dk]?.white}
                        colorCalibrated={!!calibration?.[dk]?.color}
                        onColorCalibratedChange={(on) => updateColorCalibration(goveeSlug(device), on)}
                        flashBody={{ ip: device.ip, mac: device.mac }}
                        onNicknameChange={updateNickname} isMobile={isMobile}
                        /* Segmented devices get their scene addressing here, so
                           it can be set once per light while you're configuring
                           devices rather than only from inside a room's Scenes
                           panel. Same stored value either way. */
                        segmentCount={goveeSegmentCount(device, segmentInfo)}
                        sceneAddressValue={sceneAddress?.[goveeSlug(device)]}
                        onSceneAddressChange={(mode) => updateSceneAddress({ [goveeSlug(device)]: mode })}
                      />
                    );
                  })}
                  {/* Missing devices — grayed out, red status dot, with
                      "X" (forget) and a re-scan affordance. */}
                  {missingGovee.map(device => {
                    const dk = `govee:${goveeSlug(device)}`;
                    const friendlyName = GOVEE_SKU_NAMES[device.sku] || device.name || device.sku || "Unknown";
                    const name = nicknames?.[dk] || friendlyName;
                    /* Why it's silent, when the Pi could tell (v3.75.0): the
                       reason replaces the address line, since it names the
                       address the light is really at. */
                    const why = device.silent_reason;
                    const meta = why?.text
                      ? `${device.sku ? device.sku + " · " : ""}${why.text}`
                      : [device.sku, device.ip, (device.mac && device.mac !== device.ip) ? device.mac : null].filter(Boolean).join(" · ");
                    return (
                      <SettingsDeviceRow key={device.mac}
                        deviceKey={dk} nickname={nicknames?.[dk]} friendlyName={friendlyName}
                        meta={meta} italicName dim
                        statusColor={why?.state === "lan_off" ? "#fbbf24" : "#f87171"} statusOpacity={1}
                        /* "not responding" is a snapshot; how LONG is the part
                           that tells you whether to wait or to delete it. */
                        statusLabel={(() => {
                          if (why?.state === "lan_off") return "LAN Control off";
                          const st = staleDevices.devices.find(d => d.key === dk);
                          return st ? `gone ${st.days} days` : "not responding";
                        })()}
                        flashBody={null}
                        onNicknameChange={updateNickname} isMobile={isMobile}
                        extra={
                          <>
                            <button onClick={rescanGovee} disabled={rescanning}
                              style={{ padding: "3px 9px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: rescanning ? "#475569" : "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: rescanning ? "wait" : "pointer", whiteSpace: "nowrap" }}
                              title="Re-scan for this device">Re-scan</button>
                            <button onClick={() => { if (confirm(`Remove "${name}" from known devices? Re-scanning will bring it back if it comes online.`)) forgetGoveeDevice(device.mac); }}
                              style={{ padding: "3px 8px", borderRadius: 6, border: "1px solid #7f1d1d", background: "transparent", color: "#f87171", fontSize: 12, fontWeight: 700, cursor: "pointer", lineHeight: 1 }}
                              title="Forget this device">×</button>
                          </>
                        }
                      />
                    );
                  })}
                </div>
              ) : (
                <div style={{ fontSize: 12, color: "#64748b", fontStyle: "italic" }}>No devices found — enable LAN Control in Govee Home app and re-scan</div>
              )}
            </div>

            {/* Kasa switches (v3.72.0): a switch is a light only once it's in a
                room. In no room, nothing but its own button here ever touches it. */}
            <div style={{ background: "#1e293b", borderRadius: 16, padding: isMobile ? 16 : 20, border: "1px solid #334155", marginBottom: 16 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <h3 style={{ fontSize: 15, fontWeight: 600, color: "#e2e8f0", margin: 0 }}>Kasa Switches</h3>
                <button onClick={() => refreshKasa(true)} disabled={kasaScanning}
                  style={{ padding: "4px 12px", borderRadius: 6, border: "1px solid #334155", background: "transparent", color: kasaScanning ? "#475569" : "#a5b4fc", fontSize: 11, fontWeight: 600, cursor: kasaScanning ? "wait" : "pointer" }}
                >{kasaScanning ? "Scanning…" : "Re-scan"}</button>
              </div>
              <div style={{ fontSize: 12, color: "#64748b", marginBottom: 10, lineHeight: 1.5 }}>
                A switch in a room is one of its lights, with On/Off only: it comes on when the room is turned on
                or set to a look, and goes off with the room. A switch in no room is never touched by rooms,
                zones, schedules or All lights off.
              </div>
              {kasaDevices.length === 0 ? (
                <div style={{ fontSize: 12, color: "#64748b", fontStyle: "italic" }}>
                  {kasaScanning ? "Looking for Kasa switches…" : "No Kasa switches found — re-scan"}
                </div>
              ) : sortLightsByName(kasaDevices, nicknames).map(k => {
                const dk = `kasa:${k.slug}`;
                const roomOf = Object.keys(rooms).find(r => (rooms[r].kasa_devices || []).includes(k.slug)) || "";
                const on = !!k.state?.on;
                return (
                  <SettingsDeviceRow key={dk}
                    deviceKey={dk} nickname={nicknames?.[dk]} friendlyName={k.name}
                    statusColor={k.responding ? "#4ade80" : "#f87171"}
                    statusLabel={k.responding ? null : (() => {
                      const st = staleDevices.devices.find(d => d.key === dk);
                      return st ? `gone ${st.days} days` : "not responding";
                    })()}
                    flashBody={null} onNicknameChange={updateNickname} isMobile={isMobile}
                    extra={<>
                      <select value={roomOf} onChange={(e) => assignKasa(k.slug, e.target.value)}
                        aria-label={`Room for ${nicknames?.[dk] || k.name}`}
                        style={{ padding: "3px 6px", borderRadius: 6, border: "1px solid #334155", background: "#0f172a", color: roomOf ? "#e2e8f0" : "#94a3b8", fontSize: 11, maxWidth: 150 }}>
                        <option value="">No room</option>
                        {Object.keys(rooms).sort((a, b) => a.localeCompare(b)).map(r => <option key={r} value={r}>{r}</option>)}
                      </select>
                      <button onClick={() => controlKasa(k, !on)} aria-pressed={on}
                        style={{ padding: "3px 10px", borderRadius: 6, border: "none", fontSize: 11, fontWeight: 700, minWidth: 42, cursor: "pointer",
                                 background: on ? "#6366f1" : "#334155", color: on ? "#fff" : "#94a3b8" }}>{on ? "On" : "Off"}</button>
                      {!k.responding && (
                        <button onClick={() => { if (confirm(`Forget "${nicknames?.[dk] || k.name}"? It leaves its room and Favorites. Re-scanning brings it back if it's still on the network.`)) forgetKasa(k.slug); }}
                          title="Forget this switch"
                          style={{ padding: "3px 8px", borderRadius: 6, border: "1px solid #7f1d1d", background: "transparent", color: "#f87171", fontSize: 12, fontWeight: 700, cursor: "pointer", lineHeight: 1 }}>×</button>
                      )}
                    </>}
                  />
                );
              })}
            </div>

            <AidotSettingsCard
              devices={aidotDevices} signedIn={aidotSignedIn} scanning={aidotScanning}
              rooms={rooms} nicknames={nicknames} staleDevices={staleDevices} isMobile={isMobile}
              onRescan={() => refreshAidot(true)} onSignIn={aidotSignIn} onSignOut={aidotSignOut}
              onAssign={assignAidot} onCommand={controlAidot} onForget={forgetAidot}
              onMaxLevel={setAidotMaxLevel} onColorCal={setAidotColorCal} onNicknameChange={updateNickname} />

            <CTCalibrationPanel
              hueLights={hueLights} goveeDevices={goveeDevices}
              nicknames={nicknames} ctRgb={ctRgb}
              onControlHue={controlHueLight} onControlGovee={controlGoveeDevice}
              onSaved={setCtRgb}
              highlight={settingsFocus?.id === "settings-white-calibration"}
              focusKey={settingsFocus?.id === "settings-white-calibration" ? settingsFocus.key : null}
            />

            {/* UI preferences */}
            <div style={{ background: "#1e293b", borderRadius: 16, padding: 20, border: "1px solid #334155", marginBottom: 16 }}>
              <h3 style={{ fontSize: 15, fontWeight: 600, marginBottom: 12, color: "#e2e8f0" }}>Interface</h3>
              <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <span style={{ fontSize: 12, color: "#94a3b8", fontWeight: 600 }}>Color selection:</span>
                <div style={{ display: "flex", gap: 4, background: "#0f172a", borderRadius: 8, padding: 3, border: "1px solid #1e293b" }}>
                  {[
                    { key: "huebar", label: "Hue Bar" },
                    { key: "wheel", label: "Color Wheel" },
                  ].map(opt => (
                    <button key={opt.key}
                      onClick={() => updatePickerStyle(opt.key)}
                      style={{
                        padding: "6px 12px", borderRadius: 6, border: "none",
                        background: pickerStyle === opt.key ? "#6366f1" : "transparent",
                        color: pickerStyle === opt.key ? "#fff" : "#94a3b8",
                        fontSize: 12, fontWeight: 600, cursor: "pointer",
                      }}
                    >{opt.label}</button>
                  ))}
                </div>
              </div>
              <div style={{ fontSize: 11, color: "#64748b", marginTop: 8 }}>
                Hue Bar is compact and skips low-saturation grays. Color Wheel covers the full HSL space if you need pastel/desaturated colors.
              </div>

              {/* Minimum saturation floor for generated colors */}
              <div style={{ marginTop: 16, paddingTop: 14, borderTop: "1px solid #1e293b" }}>
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  <span style={{ fontSize: 12, color: "#94a3b8", fontWeight: 600 }}>Minimum saturation:</span>
                  <button
                    onClick={() => updateMinSat(!minSatEnabled, minSatPct)}
                    style={{
                      width: 40, height: 22, borderRadius: 11, border: "none",
                      background: minSatEnabled ? "#6366f1" : "#334155",
                      cursor: "pointer", position: "relative", transition: "background 0.2s",
                    }}
                    title={minSatEnabled ? "Disable saturation floor" : "Enable saturation floor"}
                  >
                    <div style={{
                      width: 16, height: 16, borderRadius: 8, background: "#fff",
                      position: "absolute", top: 3,
                      left: minSatEnabled ? 21 : 3, transition: "left 0.2s",
                    }} />
                  </button>
                  <span style={{ fontSize: 12, color: "#e2e8f0", fontWeight: 700, minWidth: 36, textAlign: "right" }}>
                    {minSatPct}%
                  </span>
                </div>
                {minSatEnabled && (
                  <div style={{ marginTop: 10 }}>
                    <input
                      type="range" min={0} max={100} value={minSatPct}
                      onChange={(e) => updateMinSat(true, parseInt(e.target.value))}
                      style={{ width: "100%", cursor: "pointer" }}
                    />
                  </div>
                )}
                <div style={{ fontSize: 11, color: "#64748b", marginTop: 8 }}>
                  When enabled, the generated-shade modes (Gradient and Tonal) push their colors toward this minimum perceptual saturation (S × (1 − 2·|L − ½|), the HSV-style measure), keeping washed-out near-white shades out. Palette, Custom, Beacon, and the Teams/NCAA/Flags modes apply the colors you pick verbatim.
                </div>
              </div>
            </div>

            <DeliveryHealthCard isMobile={isMobile} />
            <UsageLogCard isMobile={isMobile} />
            <AskCard isMobile={isMobile} onKeyChanged={() => loadAll()} />
            <ExpressCard rooms={rooms} zones={zones} isMobile={isMobile} />
            <PowerRecoveryCard settings={powerRecovery} onChange={updatePowerRecovery} isMobile={isMobile} />
            <LeaveChangesCard rooms={rooms} value={roomLeaveChanges} onChange={updateLeaveChanges} isMobile={isMobile} />

            <LocationCard location={location} onChange={updateLocation} isMobile={isMobile} />

            <BackupRestoreCard onImported={() => loadAll()} isMobile={isMobile} />

            <div style={{ background: "#1e293b", borderRadius: 16, padding: 20, border: "1px solid #334155", marginBottom: 16 }}>
              <h3 style={{ fontSize: 15, fontWeight: 600, marginBottom: 12, color: "#e2e8f0" }}>About</h3>
              <div style={{ fontSize: 13, color: "#94a3b8" }}>
                LightEmUp {versionInfo?.display || "(loading...)"}
              </div>
              <div style={{ fontSize: 13, color: "#64748b", marginTop: 4 }}>Hue (Zigbee) + Govee (LAN) unified controller</div>
            </div>
            <div style={{ background: "#1e293b", borderRadius: 16, padding: 20, border: "1px solid #334155" }}>
              <h3 style={{ fontSize: 15, fontWeight: 600, marginBottom: 12, color: "#e2e8f0" }}>Server</h3>
              <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
                <button
                  onClick={() => setShowLogs(true)}
                  style={{
                    padding: "10px 20px", borderRadius: 10, border: "1px solid #334155",
                    background: "transparent", color: "#a5b4fc", fontSize: 13,
                    fontWeight: 600, cursor: "pointer",
                  }}
                >View Logs</button>
                <button
                  onClick={async () => {
                    if (!confirm("Restart the LightEmUp server? The page will reconnect automatically.")) return;
                    try { await api("/server/restart", { method: "POST" }); } catch {}
                    // Poll until server is back up, then reload
                    const poll = setInterval(async () => {
                      try {
                        const r = await fetch(API + "/config");
                        if (r.ok) { clearInterval(poll); window.location.reload(); }
                      } catch {}
                    }, 1000);
                  }}
                  style={{
                    padding: "10px 20px", borderRadius: 10, border: "none",
                    background: "#334155", color: "#f1f5f9", fontSize: 13,
                    fontWeight: 600, cursor: "pointer",
                  }}
                >Restart Server</button>
                <button
                  onClick={async () => {
                    if (!confirm("Shut down the LightEmUp server? You will need to relaunch it manually.")) return;
                    try { await api("/server/shutdown", { method: "POST" }); } catch {}
                  }}
                  style={{
                    padding: "10px 20px", borderRadius: 10, border: "1px solid #dc2626",
                    background: "transparent", color: "#f87171", fontSize: 13,
                    fontWeight: 600, cursor: "pointer",
                  }}
                >Stop Server</button>
              </div>
            </div>
          </div>
        )}
      {/* Server Logs Modal */}
      {showLogs && (
        <ServerLogs onClose={() => setShowLogs(false)} />
      )}

      {/* Hue Setup Modal */}
      {showHueSetup && (
        <div style={{
          position: "fixed", inset: 0, zIndex: 1000,
          background: "rgba(0,0,0,0.6)", backdropFilter: "blur(4px)",
          display: "flex", alignItems: "center", justifyContent: "center",
          padding: 16,
        }} onClick={() => setShowHueSetup(false)}>
          <div onClick={(e) => e.stopPropagation()} style={{ width: "100%", maxWidth: 480 }}>
            <SetupWizard onComplete={() => { setShowHueSetup(false); loadAll(); }} />
            <div style={{ textAlign: "center", marginTop: 12 }}>
              <button
                onClick={() => setShowHueSetup(false)}
                style={{
                  padding: "8px 24px", borderRadius: 10, border: "1px solid #334155",
                  background: "transparent", color: "#94a3b8", fontSize: 13,
                  fontWeight: 600, cursor: "pointer",
                }}
              >Close</button>
            </div>
          </div>
        </div>
      )}

      {/* Global footer — version + commit date on every tab, not just Settings. */}
      <footer style={{
        marginTop: isMobile ? 24 : 36, paddingTop: 14, paddingBottom: 6,
        borderTop: "1px solid #1e293b", textAlign: "center",
        fontSize: 11, color: "#475569",
      }}>
        LightEmUp {versionInfo?.display || "(loading…)"}
      </footer>
      </main>
    </div>
    </PickerStyleContext.Provider>
  );
}

const root = ReactDOM.createRoot(document.getElementById('root'));
root.render(React.createElement(App));
