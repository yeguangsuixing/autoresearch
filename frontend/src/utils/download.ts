/** 默认导出文件名（清洗后为空时回退） */
export const DEFAULT_DOWNLOAD_FILENAME = 'conversation.md'

/**
 * 清洗下载文件名：去掉路径（只保留最后一段）、替换文件系统非法字符、去掉开头点与结尾点/空格。
 * 结果为空时回退 fallback。
 */
export function sanitizeFilename(name: string | null | undefined, fallback = DEFAULT_DOWNLOAD_FILENAME): string {
  const raw = String(name ?? '').trim()
  const base = raw.split(/[\\/]/).filter(Boolean).pop() || ''
  const cleaned = base
    .replace(/[<>:"|?*\u0000-\u001f\u007f]/g, '_')
    .replace(/^\.+/, '')
    .replace(/[. ]+$/, '')
    .trim()
  return cleaned || fallback
}

/**
 * 通过 Blob + 临时 <a download> 下载文本文件。
 * 无论点击是否异常，都会在 finally 中移除临时节点并 revoke ObjectURL。
 */
export function downloadTextFile(
  filename: string,
  content: string,
  mime = 'text/markdown;charset=utf-8',
): void {
  const safeName = sanitizeFilename(filename)
  const blob = new Blob([String(content ?? '')], { type: mime })
  const url = URL.createObjectURL(blob)
  let anchor: HTMLAnchorElement | null = null
  try {
    anchor = document.createElement('a')
    anchor.href = url
    anchor.download = safeName
    anchor.rel = 'noopener'
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
  } finally {
    try {
      if (anchor && anchor.parentNode) anchor.parentNode.removeChild(anchor)
    } finally {
      URL.revokeObjectURL(url)
    }
  }
}
