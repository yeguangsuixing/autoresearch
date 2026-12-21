<template>
  <div v-if="data">
    <h1>存储管理 <span v-if="!data.can_manage" class="tag gray">只读</span></h1>
    <section class="panel">
      <div class="between">
        <h2 style="margin: 0">企业磁盘 · 模拟容量</h2>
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
        <button data-testid="storage-lock" @click="act('toggle_lock')">{{ data.locked ? '解除锁定' : '锁定中间文件' }}</button>
        <button data-testid="storage-auto" @click="act('toggle_auto')">{{ data.auto ? '关闭自动清理' : '启用自动清理' }}</button>
        <button data-testid="storage-grow" class="primary" @click="act('grow')">模拟新增 80 GB</button>
        <button data-testid="storage-cleanup" @click="act('cleanup')">执行手动清理</button>
      </div>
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
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import { errText } from '../utils/format'

const data = ref<any | null>(null)

async function load() {
  try {
    data.value = await api.get('/storage')
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

async function act(action: string) {
  try {
    data.value = await api.post('/storage/actions', { action })
    ElMessage.success('存储操作已生效')
  } catch (e) {
    ElMessage.error(errText(e))
  }
}

onMounted(load)
</script>
