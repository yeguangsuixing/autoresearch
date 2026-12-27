import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ElOption, ElSelect } from 'element-plus/es/components/select/index'
import 'element-plus/theme-chalk/base.css'
import 'element-plus/theme-chalk/el-overlay.css'
import 'element-plus/theme-chalk/el-dialog.css'
import 'element-plus/theme-chalk/el-select.css'
import 'element-plus/theme-chalk/el-option.css'
import 'element-plus/theme-chalk/el-message.css'
import 'element-plus/theme-chalk/el-message-box.css'
import 'element-plus/theme-chalk/el-button.css'
import 'element-plus/theme-chalk/el-input.css'
import App from './App.vue'
import router from './router'
import './styles/main.css'
import { initMermaidBlocks } from './utils/mermaidRender'
import { installClientErrorReporting } from './utils/clientErrors'

const app = createApp(App)
// 全局扫描 v-html 内容里的 mermaid 占位块（各对话框 / 流式气泡 / 报告 / 约束描述等）
initMermaidBlocks()
// 前端运行时错误上报：写入运维事件（错误热点）、60 秒内同消息去重
installClientErrorReporting()
app.use(createPinia())
app.use(router)
app.component('ElDialog', ElDialog)
app.component('ElSelect', ElSelect)
app.component('ElOption', ElOption)
app.mount('#app')
