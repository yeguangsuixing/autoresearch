// API 客户端按领域拆分：核心请求/SSE 在 ./core，领域接口在 ./endpoints/*。
// 此处统一重导出，保持既有 `../api/client` 导入路径不变。
export * from './core'
export * from './endpoints/platform'
export * from './endpoints/chat'
export * from './endpoints/tools'
export * from './endpoints/ops'
export * from './endpoints/wiki'
export * from './endpoints/director'
