<template>
  <div v-if="data">
    <h1>存储管理 <span v-if="!data.can_manage" class="tag gray">只读</span></h1>
    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">
          企业磁盘
          <span v-if="data.simulated === true" class="tag gray" data-testid="storage-simulated">模拟容量</span>
        </h2>
        <span class="tag gray">{{ data.can_manage ? '企业管理员可操作' : '仅企业管理员可操作' }}</span>
      </div>
      <div class="row" style="margin: 10px 0">
        <span class="bar" style="width: 100%; max-width: 720px; height: 10px">
          <span :style="{ width: Math.min(100, (data.used_gb / data.capacity_gb) * 100) + '%' }" />
        </span>
        <b data-testid="storage-used">{{ data.used_gb }} / {{ data.capacity_gb }} GB</b>
      </div>
      <p>保护基准、最佳、运行恢复点及被引用的模型。只回收未锁定的过期中间文件。</p>
      <div class="row">
        <span v-if="data.locked" class="tag fail">中间文件已锁定</span>
        <span v-if="data.auto" class="tag run">自动清理已开启</span>
        <span v-if="data.used_gb >= data.capacity_gb * 0.85" class="em warn">存储水位达到 85% 预警阈值</span>
      </div>
      <div v-if="data.can_manage" class="row" style="margin-top: 10px">
        <button data-testid="storage-lock" :disabled="!actionSupported('toggle_lock')" @click="act('toggle_lock')">{{ data.locked ? '解除锁定' : '锁定中间文件' }}</button>
        <button data-testid="storage-auto" :disabled="!actionSupported('toggle_auto')" @click="act('toggle_auto')">{{ data.auto ? '关闭自动清理' : '启用自动清理' }}</button>
        <button data-testid="storage-grow" class="primary" :disabled="!growSupported" @click="act('grow')">{{ growLabel }}</button>
        <button data-testid="storage-cleanup" :disabled="!actionSupported('cleanup')" @click="act('cleanup')">执行手动清理</button>
      </div>
      <p v-if="data.can_manage && growNote" class="muted" data-testid="storage-grow-note" style="margin: 4px 0 0">{{ growNote }}</p>
      <p style="font-size: 12px" class="muted">达到 85% 自动回收到 70%；中间文件锁定时停止回收，受保护的 Checkpoint 不会被删除。</p>
      <div class="scroll">
        <table>
          <thead><tr><th>资产组</th><th>占用 GB</th><th>策略</th></tr></thead>
          <tbody>
            <tr><td>数据及受保护成果（含 {{ data.protected_checkpoints }} 个 Checkpoint）</td><td>{{ data.protected_gb }}</td><td><span class="tag best">禁止删除</span></td></tr>
            <tr><td>过期中间 Checkpoint</td><td>{{ data.reclaimable_gb }}</td><td><span class="tag" :class="data.locked ? 'fail' : 'gray'">{{ data.locked ? '已锁定' : '可回收' }}</span></td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>Checkpoint 引用保护</h2>
      <p>共保护 {{ data.protected_sources }} 份来源权重，已被后续实验复用 {{ data.reuse_count }} 次。</p>
      <div class="scroll">
        <table>
          <thead><tr><th>项目</th><th>目标</th><th>受保护来源权重</th><th>复用次数</th></tr></thead>
          <tbody>
            <tr v-for="p in data.protection" :key="p.goal_id">
              <td>{{ p.project_name }}</td>
              <td>{{ p.goal_name }}</td>
              <td>{{ p.protected_sources }} 份</td>
              <td>{{ p.reuse_count }} 次</td>
            </tr>
            <tr v-if="!data.protection.length"><td colspan="4" class="empty">暂无受保护的复用权重</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <h2>清理记录</h2>
      <div v-if="data.events.length" data-testid="storage-events">
        <p v-for="(e, i) in data.events" :key="i" style="margin: 4px 0">{{ e }}</p>
      </div>
      <p v-else class="muted">暂无清理记录</p>
    </section>
  </div>
  <div v-else class="empty">加载存储信息中…</div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import { errText } from '../utils/format'

const data = ref<any | null>(null)

/** 后端可选返回的可用操作列表；缺省时按操作语义保守判断 */
const actionList = computed<string[] | null>(() => {
  const d: any = data.value
  if (!d) return null
  if (Array.isArray(d.available_actions)) return d.available_actions.map(String)
  if (Array.isArray(d.actions)) return d.actions.map(String)
  return null
})

function actionSupported(action: string): boolean {
  const d: any = data.value
  if (!d) return false
  const list = actionList.value
  if (list) return list.includes(action)
  if (action === 'grow') return d.simulated === true || d.grow_supported === true
  return true
}

const growSupported = computed(() => actionSupported('grow'))
const growLabel = computed(() => {
  const d: any = data.value
  if (!d) return '新增容量'
  const gb = Number(d.grow_gb)
  if (Number.isFinite(gb) && gb > 0) return `扩容 ${gb} GB`
  return d.simulated === true ? '模拟新增容量（示意）' : '新增容量'
})
const growNote = computed(() => {
  const d: any = data.value
  if (!d || growSupported.value) return ''
  return '未接入真实磁盘采集，无法新增容量'
})

async function load() {
  try {
    data.value = await api.get('/storage')
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function act(action: string) {
  if (!actionSupported(action)) return
  try {
    const res: any = await api.post('/storage/actions', { action })
    if (res && typeof res === 'object') {
      if (res.storage && typeof res.storage === 'object') data.value = { ...(data.value || {}), ...res.storage }
      else if (res.capacity_gb !== undefined || res.used_gb !== undefined) data.value = { ...(data.value || {}), ...res }
    }
    if (res && res.ok === false) {
      ElMessage.error(String(res.error || res.message || '存储操作失败'))
      return
    }
    // 仅按接口返回的文案提示；没有返回消息时不虚构“已生效”成功文案
    if (res && typeof res.message === 'string' && res.message) {
      ElMessage.success(res.message)
      return
    }
    if (res && res.simulated === true) {
      ElMessage.success('模拟操作已执行（未变更真实磁盘）')
    }
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

onMounted(load)
</script>
