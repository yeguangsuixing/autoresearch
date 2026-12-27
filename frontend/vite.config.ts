import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

/**
 * 把第三方依赖拆成独立 vendor chunk，便于长期缓存（业务代码变更不会使依赖缓存失效）。
 *
 * 采用按路径前缀匹配，而不是按包名整包归组：
 * mermaid 通过动态 import() 按图表类型自行拆成大量小 chunk（cynefin / sequenceDiagram / katex …），
 * 若把 mermaid 整包强制合并会破坏按需加载并触发循环 chunk 警告，因此 mermaid / katex / cytoscape
 * 等保持 Rollup 的自动拆分。
 */
const ELEMENT_PLUS_DEPS = [
  '/node_modules/@vueuse/core/',
  '/node_modules/@vueuse/shared/',
  '/node_modules/@ctrl/tinycolor/',
  '/node_modules/@floating-ui/',
  '/node_modules/@popperjs/',
  '/node_modules/lodash-es/',
  '/node_modules/async-validator/',
  '/node_modules/dayjs/',
  '/node_modules/memoize-one/',
  '/node_modules/normalize-wheel-es/',
  '/node_modules/escape-html/',
]

function manualChunks(id: string): string | undefined {
  if (!id.includes('node_modules')) return undefined
  const p = id.split('\\').join('/')
  if (!p.includes('/node_modules/')) return undefined
  if (p.includes('/node_modules/vue/') || p.includes('/node_modules/vue-router/') || p.includes('/node_modules/pinia/')) {
    return 'vendor-vue'
  }
  if (p.includes('/node_modules/@vue/') && !p.includes('/node_modules/@vueuse/')) return 'vendor-vue'
  if (p.includes('/node_modules/element-plus/') || p.includes('/node_modules/@element-plus/')) return 'vendor-element-plus'
  if (ELEMENT_PLUS_DEPS.some((prefix) => p.includes(prefix))) return 'vendor-element-plus'
  // highlight.js / markdown-it 不放进 manualChunks：它们只被懒加载视图引用，交给 Rollup 自动拆成按需加载的共享 chunk；
  // 强行命名 vendor chunk 会把 Rollup 的 CJS interop 辅助函数（element-plus/dayjs 也会用）hoist 进该懒 chunk，
  // 反而让入口静态依赖它，导致 highlight.js 被首屏加载。
  return undefined
}

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
  build: {
    rollupOptions: {
      output: { manualChunks },
    },
    // Rollup 默认 500kB 警告阈值；拆分 vendor 后仍超限说明存在未治理的大 chunk，应继续拆分而非只调高上限。
    // 当前最大 vendor chunk（element-plus 及依赖）在 800kB 以下；mermaid 的独立图表 chunk 保持自动拆分。
    chunkSizeWarningLimit: 800,
  },
})
