import { createRouter, createWebHashHistory, createWebHistory } from 'vue-router'
import { getToken } from '../api/client'

const routes = [
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue'), meta: { public: true, title: '登录' } },
  { path: '/', name: 'overview', component: () => import('../views/OverviewView.vue'), meta: { title: '全局总览' } },
  { path: '/projects', name: 'projects', component: () => import('../views/ProjectsView.vue'), meta: { title: '项目中心' } },
  { path: '/projects/:id', name: 'project', component: () => import('../views/ProjectView.vue'), meta: { title: '项目档案' } },
  { path: '/environments', name: 'environments', component: () => import('../views/EnvironmentsView.vue'), meta: { title: '运行环境' } },
  { path: '/evals', name: 'evals', component: () => import('../views/EvalSetsView.vue'), meta: { title: '评测集与基准' } },
  { path: '/chat/:draftId', name: 'chat', component: () => import('../views/ChatView.vue'), meta: { title: '项目工作区' } },
  { path: '/goals/:id', name: 'goal', component: () => import('../views/ResearchView.vue'), meta: { title: '研究详情' } },
  { path: '/goals/:id/compare', name: 'goal-compare', component: () => import('../views/ExperimentCompareView.vue'), meta: { title: '实验并排对比' } },
  { path: '/experiments/:id/progress', name: 'experiment-progress', component: () => import('../views/ExperimentProgressView.vue'), meta: { title: '实验进度详情图' } },
  { path: '/goals/:goalId/experiments/:expId/progress', name: 'goal-experiment-progress', component: () => import('../views/ExperimentProgressView.vue'), meta: { title: '实验进度详情图' } },
  { path: '/storage', name: 'storage', component: () => import('../views/StorageView.vue'), meta: { title: '存储管理' } },
  { path: '/ops', name: 'ops', component: () => import('../views/OpsView.vue'), meta: { title: '运维平台' } },
  { path: '/quality', name: 'quality', component: () => import('../views/QualityView.vue'), meta: { title: '质量观测' } },
  { path: '/evolution', name: 'evolution', component: () => import('../views/EvolutionView.vue'), meta: { title: '自进化提案' } },
  { path: '/wiki', name: 'wiki', component: () => import('../views/WikiView.vue'), meta: { title: '接入文档' } },
  { path: '/admin', name: 'admin', component: () => import('../views/AdminView.vue'), meta: { title: '账号管理' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

// 桌面端（Electron 加载 file:// 或自定义协议）必须用 hash 路由；网页版保持 history 模式
const useHashHistory =
  typeof window !== 'undefined' &&
  (window.location.protocol === 'file:' || Boolean((window as any).__ORBIT_DESKTOP__))

const router = createRouter({
  history: useHashHistory ? createWebHashHistory() : createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  },
})

router.beforeEach((to) => {
  const token = getToken()
  if (!to.meta.public && !token) return { path: '/login' }
  if (to.path === '/login' && token) return { path: '/' }
  return true
})

export default router
