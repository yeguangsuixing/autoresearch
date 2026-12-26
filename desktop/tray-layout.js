/**
 * 托盘快捷面板定位纯函数（可在 Node 中单测，不依赖 Electron）。
 *
 * computeTrayPanelPosition(trayBounds, panelSize, workArea) → { x, y }
 * - 托盘图标在屏幕下半部（常见底部任务栏）时面板显示在图标上方，否则显示在下方；
 * - 水平方向以托盘图标为中心，并保证完整落在屏幕工作区内；
 * - trayBounds 无效（0 宽高或全 0）时贴工作区右下角显示。
 */
function computeTrayPanelPosition(trayBounds, panelSize, workArea) {
  const margin = 8
  const wa = workArea && workArea.width > 0 && workArea.height > 0
    ? workArea
    : { x: 0, y: 0, width: 1920, height: 1080 }
  const pw = Math.max(1, Math.round(Number(panelSize && panelSize.width) || 360))
  const ph = Math.max(1, Math.round(Number(panelSize && panelSize.height) || 480))
  const tb = trayBounds || {}
  const tw = Number(tb.width) || 0
  const th = Number(tb.height) || 0
  const tx = Number(tb.x) || 0
  const ty = Number(tb.y) || 0

  // 托盘图标边界不可用（如部分 Linux 桌面）：贴右下角
  if (tw <= 0 || th <= 0 || (tx === 0 && ty === 0)) {
    return {
      x: Math.round(wa.x + wa.width - pw - 12),
      y: Math.round(wa.y + wa.height - ph - 12),
    }
  }

  const trayCenterX = tx + tw / 2
  const trayCenterY = ty + th / 2
  const screenCenterY = wa.y + wa.height / 2

  let x = Math.round(trayCenterX - pw / 2)
  let y
  if (trayCenterY >= screenCenterY) {
    y = Math.round(ty - ph - margin)
  } else {
    y = Math.round(ty + th + margin)
  }

  const minX = wa.x + margin
  const maxX = wa.x + wa.width - pw - margin
  const minY = wa.y + margin
  const maxY = wa.y + wa.height - ph - margin
  x = Math.min(Math.max(x, minX), Math.max(minX, maxX))
  y = Math.min(Math.max(y, minY), Math.max(minY, maxY))
  return { x, y }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { computeTrayPanelPosition }
}