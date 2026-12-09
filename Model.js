.pragma library

function sanitizePlainText(value, maxLen) {
  var limit = maxLen || 96
  var text = String(value === undefined || value === null ? "" : value)
  // Neutralize markup-shaped characters and control chars before passing to any shared sink
  text = text.replace(/[\u0000-\u001F\u007F<>]/g, " ").replace(/\s+/g, " ").trim()
  if (text.length > limit) text = text.slice(0, limit - 1) + "…"
  return text
}

function clampPercent(val) {
  if (val === undefined || val === null || isNaN(Number(val))) return null
  var n = Math.round(Number(val))
  if (n < 0) n = 0
  if (n > 100) n = 100
  return n
}

function parseStateLine(raw) {
  var trimmed = String(raw || "").trim()
  if (!trimmed) return null
  try {
    var obj = JSON.parse(trimmed)
    if (!obj || typeof obj !== "object") return null
    var leftObj = obj.left && typeof obj.left === "object" ? obj.left : {}
    var rightObj = obj.right && typeof obj.right === "object" ? obj.right : {}
    var caseObj = obj.case && typeof obj.case === "object" ? obj.case : {}
    var featObj = obj.features && typeof obj.features === "object" ? obj.features : {}

    return {
      barVisible: obj.barVisible === true || (obj.barVisible === undefined && obj.found === true && obj.connected === true),
      found: obj.found === true,
      address: sanitizePlainText(obj.address || "", 32),
      name: sanitizePlainText(obj.name || "realme Buds Air 5", 48),
      connected: obj.connected === true,
      rfcommReady: obj.rfcommReady === true,
      bluezBattery: clampPercent(obj.bluezBattery),
      firmware: sanitizePlainText(obj.firmware || "", 40),
      codec: sanitizePlainText(obj.codec || "", 16),
      left: {
        battery: clampPercent(leftObj.battery),
        charging: leftObj.charging === true,
        wear: sanitizePlainText(leftObj.wear || "unknown", 24)
      },
      right: {
        battery: clampPercent(rightObj.battery),
        charging: rightObj.charging === true,
        wear: sanitizePlainText(rightObj.wear || "unknown", 24)
      },
      caseInfo: {
        battery: clampPercent(caseObj.battery),
        charging: caseObj.charging === true,
        lidOpen: caseObj.lidOpen === true
      },
      ancMode: sanitizePlainText(obj.ancMode || "off", 24),
      lastAncSubmode: sanitizePlainText(obj.lastAncSubmode || "anc_deep", 24),
      eqPreset: Math.max(0, Math.min(3, Math.round(Number(obj.eqPreset || 0)))),
      features: {
        wear_detection: featObj.wear_detection === true,
        game_mode: featObj.game_mode === true,
        vocal_enhance: featObj.vocal_enhance === true,
        dual_connection: featObj.dual_connection === true,
        wind_reduction: featObj.wind_reduction === true,
        bass_wave: featObj.bass_wave === true
      },
      finding: obj.finding === true,
      error: sanitizePlainText(obj.error || "", 120)
    }
  } catch (e) {
    return null
  }
}

function topAncGroup(ancMode) {
  var m = String(ancMode || "off")
  if (m === "transparency") return "transparency"
  if (m.indexOf("anc_") === 0) return "anc"
  return "off"
}

function formatBarLabel(state, showPercentage) {
  if (!showPercentage || !state || !state.connected) return ""
  var l = state.left ? state.left.battery : null
  var r = state.right ? state.right.battery : null
  var c = state.caseInfo ? state.caseInfo.battery : null
  var parts = []
  if (l !== null) parts.push("L " + l + "%")
  if (r !== null) parts.push("R " + r + "%")
  if (c !== null) parts.push("C " + c + "%")
  if (parts.length) return parts.join(" · ")
  if (state.bluezBattery !== null) return state.bluezBattery + "%"
  return ""
}

function formatTooltip(state, ancLabel, leftLabel, rightLabel, caseLabel) {
  if (!state || !state.connected) {
    return (state && state.name ? state.name : "realme Buds Air 5") + " · Disconnected"
  }
  var parts = [state.name || "realme Buds Air 5"]
  var l = state.left ? state.left.battery : null
  var r = state.right ? state.right.battery : null
  var c = state.caseInfo ? state.caseInfo.battery : null
  if (l !== null) parts.push(leftLabel + " " + l + "%")
  if (r !== null) parts.push(rightLabel + " " + r + "%")
  if (c !== null) parts.push(caseLabel + " " + c + "%")
  else if (l === null && r === null && state.bluezBattery !== null) parts.push(state.bluezBattery + "%")
  if (ancLabel) parts.push(ancLabel)
  return sanitizePlainText(parts.join(" · "), 140)
}
