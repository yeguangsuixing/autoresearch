import { computed, getCurrentInstance, onBeforeUnmount, ref, type Ref } from 'vue'
import { apiErrorDetail, uploadChatFile } from '../api/client'
import { MAX_CHAT_ATTACHMENTS, MAX_CHAT_ATTACHMENT_BYTES, type ChatAttachment } from '../api/types'

/** 与后端 uploads.EXT_MIME 白名单一致的扩展名（不含 .markdown，后端虽有但界面不强制列出） */
export const CHAT_ATTACHMENT_EXTS = [
  '.png', '.jpg', '.jpeg', '.webp', '.gif',
  '.txt', '.md', '.json', '.csv', '.log', '.ini', '.cfg', '.yaml', '.yml', '.toml',
  '.py', '.js', '.jsx', '.ts', '.tsx', '.css', '.html', '.sh', '.sql',
  '.c', '.h', '.cpp', '.java', '.go', '.rs',
]

/** 与后端 uploads.ALLOWED_MIMES 一致的 MIME（扩展名缺失但声明了受支持 MIME 时后端也接受） */
export const CHAT_ATTACHMENT_MIMES = [
  'image/png', 'image/jpeg', 'image/webp', 'image/gif',
  'text/plain', 'text/markdown', 'application/json', 'text/csv', 'text/yaml',
  'text/x-toml', 'text/x-python', 'text/javascript', 'text/typescript', 'text/css',
  'text/html', 'text/x-shellscript', 'text/x-c', 'text/x-c++', 'text/x-java',
  'text/x-go', 'text/x-rust',
]

/** 文件选择框的 accept 属性（图片 + 文本 / 代码白名单） */
export const CHAT_ATTACHMENT_ACCEPT = '.png,.jpg,.jpeg,.webp,.gif,.txt,.md,.json,.csv,.log,.ini,.cfg,.yaml,.yml,.toml,.py,.js,.jsx,.ts,.tsx,.css,.html,.sh,.sql,.c,.h,.cpp,.java,.go,.rs'

const EXT_SET = new Set(CHAT_ATTACHMENT_EXTS)
const MIME_SET = new Set(CHAT_ATTACHMENT_MIMES)

/** 取文件名小写扩展名（含点）；无扩展名返回空串 */
export function chatAttachmentExt(filename: string): string {
  const name = String(filename || '').trim().toLowerCase()
  const slash = Math.max(name.lastIndexOf('/'), name.lastIndexOf('\\'))
  const base = slash >= 0 ? name.slice(slash + 1) : name
  const dot = base.lastIndexOf('.')
  return dot > 0 ? base.slice(dot) : ''
}

/**
 * 前端预校验（与后端一致的错误文案，命中后不发起上传请求）：
 * - 扩展名不在白名单且声明的 MIME 也不受支持 → 415 文案
 * - 超过 10 MB → 413 文案
 * - 空文件 → 422 文案
 * 返回空串表示通过。
 */
export function validateChatAttachment(file: File | null | undefined): string {
  if (!file) return '文件内容为空'
  const ext = chatAttachmentExt(file.name || '')
  const declared = String(file.type || '').split(';')[0].trim().toLowerCase()
  if (!EXT_SET.has(ext) && !MIME_SET.has(declared)) {
    return '不支持的文件类型：仅支持图片（png/jpeg/webp/gif）与文本 / 代码文件（txt/md/json 及常见代码扩展名）'
  }
  const size = Number(file.size || 0)
  if (size > MAX_CHAT_ATTACHMENT_BYTES) {
    return `文件过大：单个附件不能超过 ${MAX_CHAT_ATTACHMENT_BYTES / (1024 * 1024)} MB`
  }
  if (size <= 0) return '文件内容为空'
  return ''
}

/** 从粘贴 / 拖拽事件里提取文件（兼容 clipboardData.files 与 items 两种形态） */
export function filesFromTransfer(transfer: any): File[] {
  const out: File[] = []
  if (!transfer) return out
  const files = transfer.files
  if (files && typeof files.length === 'number') {
    for (let i = 0; i < files.length; i++) {
      const f = files[i]
      if (f) out.push(f as File)
    }
  }
  if (!out.length && transfer.items && typeof transfer.items.length === 'number') {
    for (let i = 0; i < transfer.items.length; i++) {
      const item = transfer.items[i]
      if (!item || item.kind !== 'file' || typeof item.getAsFile !== 'function') continue
      const f = item.getAsFile()
      if (f) out.push(f as File)
    }
  }
  return out
}

export interface UseChatAttachments {
  /** 已上传成功、待随下一条消息发送的附件 */
  pending: Ref<ChatAttachment[]>
  /** 当前是否还有上传在飞 */
  uploading: Ref<boolean>
  /** 上传失败 / 预校验失败的最近一条错误（供 aria 提示，主要提示走 ElMessage） */
  uploadError: Ref<string>
  /** 拖拽文件悬停在输入区上方时为 true（用于高亮） */
  dragging: Ref<boolean>
  /** 待发送附件 id 列表（发送时作为 attachments 字段） */
  attachmentIds: Ref<number[]>
  addFiles: (files: File[] | FileList | null | undefined) => Promise<ChatAttachment[]>
  removeAttachment: (id: number) => void
  clear: () => void
  onFileChange: (e: Event) => void
  onPaste: (e: Event) => boolean
  onDragOver: (e: Event) => void
  onDragLeave: (e: Event) => void
  onDrop: (e: Event) => void
  dispose: () => void
}

async function toastError(msg: string): Promise<void> {
  if (!msg) return
  try {
    const mod: any = await import('element-plus/es/components/message/index')
    const ElMessage = mod?.ElMessage || mod?.default?.ElMessage || mod?.default
    if (ElMessage && typeof ElMessage.error === 'function') ElMessage.error(msg)
  } catch {
    /* 测试 / 无 element-plus 环境下静默降级 */
  }
}

/**
 * 对话附件选择 / 上传 / 预览的共享 composable（草稿、协调者、模型训练专家、实验 Agent 四类面板复用）：
 * - 选文件 / 粘贴图片 / 拖拽文件 → 前端预校验 → POST /api/v1/uploads → 进入待发送列表；
 * - 上传中计数、失败时用 ElMessage.error 显示后端 detail；
 * - 发送时用 attachmentIds 组成 `attachments: [...]`，发送成功后 clear()。
 */
export function useChatAttachments(): UseChatAttachments {
  const pending = ref<ChatAttachment[]>([])
  const uploadingCount = ref(0)
  const uploadError = ref('')
  const dragging = ref(false)
  const uploading = computed(() => uploadingCount.value > 0)
  const attachmentIds = computed(() => pending.value.map((a) => Number(a.id)))

  let epoch = 0
  let disposed = false

  function fail(msg: string) {
    uploadError.value = msg
    void toastError(msg)
  }

  async function addFiles(files: File[] | FileList | null | undefined): Promise<ChatAttachment[]> {
    const list: File[] = []
    if (files) {
      if (Array.isArray(files)) list.push(...files.filter(Boolean))
      else for (let i = 0; i < files.length; i++) {
        const f = files[i]
        if (f) list.push(f)
      }
    }
    const added: ChatAttachment[] = []
    for (const file of list) {
      if (disposed) break
      const invalid = validateChatAttachment(file)
      if (invalid) {
        fail(invalid)
        continue
      }
      if (pending.value.length + uploadingCount.value >= MAX_CHAT_ATTACHMENTS) {
        fail(`单条消息最多 ${MAX_CHAT_ATTACHMENTS} 个附件`)
        break
      }
      const myEpoch = epoch
      uploadingCount.value += 1
      try {
        const att = await uploadChatFile(file)
        if (disposed || myEpoch !== epoch) continue
        if (!att || typeof att !== 'object' || att.id === undefined || att.id === null) {
          fail('上传失败：服务端返回为空')
          continue
        }
        if (pending.value.length >= MAX_CHAT_ATTACHMENTS) {
          fail(`单条消息最多 ${MAX_CHAT_ATTACHMENTS} 个附件`)
          continue
        }
        uploadError.value = ''
        pending.value = [...pending.value, att]
        added.push(att)
      } catch (e) {
        if (disposed || myEpoch !== epoch) continue
        fail(apiErrorDetail(e, '附件上传失败'))
      } finally {
        if (!disposed) uploadingCount.value = Math.max(0, uploadingCount.value - 1)
      }
    }
    return added
  }

  function removeAttachment(id: number) {
    pending.value = pending.value.filter((a) => Number(a.id) !== Number(id))
  }

  function clear() {
    pending.value = []
    uploadError.value = ''
    dragging.value = false
  }

  function onFileChange(e: Event) {
    const el = e.target as HTMLInputElement | null
    const files = el?.files || null
    if (files && files.length) void addFiles(files)
    // 允许重复选择同一个文件：读取后清空 input
    if (el) el.value = ''
  }

  /** textarea paste：clipboardData 里有文件（如截图）时上传；返回是否发现文件 */
  function onPaste(e: Event): boolean {
    const files = filesFromTransfer((e as any)?.clipboardData)
    if (!files.length) return false
    void addFiles(files)
    return true
  }

  function onDragOver(e: Event) {
    const dt = (e as DragEvent).dataTransfer
    const types = dt && dt.types ? Array.from(dt.types as any) : []
    if (!dt || types.includes('Files') || dt.files?.length) {
      e.preventDefault?.()
      dragging.value = true
    }
  }

  function onDragLeave(_e: Event) {
    dragging.value = false
  }

  function onDrop(e: Event) {
    e.preventDefault?.()
    dragging.value = false
    const files = filesFromTransfer((e as DragEvent).dataTransfer)
    if (files.length) void addFiles(files)
  }

  function dispose() {
    disposed = true
    epoch += 1
    pending.value = []
    uploadError.value = ''
    dragging.value = false
    uploadingCount.value = 0
  }

  if (getCurrentInstance()) onBeforeUnmount(dispose)

  return {
    pending,
    uploading,
    uploadError,
    dragging,
    attachmentIds,
    addFiles,
    removeAttachment,
    clear,
    onFileChange,
    onPaste,
    onDragOver,
    onDragLeave,
    onDrop,
    dispose,
  }
}
