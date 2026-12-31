<template>
  <el-dialog
    :model-value="modelValue"
    :title="forced ? '首次登录：请修改密码' : '修改密码'"
    width="min(420px, 94vw)"
    :close-on-click-modal="!forced"
    :close-on-press-escape="!forced"
    :show-close="!forced"
    @update:model-value="onVisible"
  >
    <p v-if="forced" class="muted" data-testid="pwd-forced-note" style="margin: 0 0 10px">
      管理员为你设置了临时密码，请设置新密码后继续使用。
    </p>
    <form autocomplete="off" @submit.prevent="submit">
      <label>
        原密码
        <input v-model="form.old" type="password" autocomplete="current-password" data-testid="pwd-old" />
      </label>
      <label>
        新密码
        <input v-model="form.next" type="password" autocomplete="new-password" data-testid="pwd-new" placeholder="至少 8 位，含字母和数字" />
      </label>
      <label>
        确认新密码
        <input v-model="form.confirm" type="password" autocomplete="new-password" data-testid="pwd-confirm" />
      </label>
      <p v-if="error" class="failure-box" role="alert" data-testid="pwd-error">{{ error }}</p>
      <div class="between" style="margin-top: 12px; gap: 8px">
        <small class="muted">修改后其他设备需使用新密码重新登录。</small>
        <div class="row" style="gap: 8px">
          <button v-if="!forced" type="button" class="small" data-testid="pwd-cancel" @click="close">取消</button>
          <button type="submit" class="primary small" data-testid="pwd-submit" :disabled="saving">
            {{ saving ? '提交中…' : '保存' }}
          </button>
        </div>
      </div>
    </form>
  </el-dialog>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { api } from '../api/client'
import { useAuthStore } from '../stores/auth'
import { errText } from '../utils/format'

const props = defineProps<{ modelValue: boolean; forced?: boolean }>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()
const auth = useAuthStore()

const form = reactive({ old: '', next: '', confirm: '' })
const error = ref('')
const saving = ref(false)

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      form.old = ''
      form.next = ''
      form.confirm = ''
      error.value = ''
      saving.value = false
    }
  },
  { immediate: true },
)

function onVisible(v: boolean) {
  if (!v) close()
}

function close() {
  if (saving.value) return
  // 强制改密模式：不允许取消/关闭，只能完成改密
  if (props.forced) return
  emit('update:modelValue', false)
}

async function submit() {
  error.value = ''
  if (!form.old) {
    error.value = '请输入原密码'
    return
  }
  if (form.next.length < 8) {
    error.value = '新密码至少 8 位'
    return
  }
  if (!/[A-Za-z]/.test(form.next) || !/[0-9]/.test(form.next)) {
    error.value = '新密码需同时包含字母和数字'
    return
  }
  if (form.next !== form.confirm) {
    error.value = '两次输入的新密码不一致'
    return
  }
  if (form.next === form.old) {
    error.value = '新密码不能与原密码相同'
    return
  }
  saving.value = true
  try {
    const res = await api.put<{ ok: boolean; token?: string }>('/auth/password', { old_password: form.old, new_password: form.next })
    // 修改密码后该账号的旧令牌全部失效；当前设备换用接口返回的新令牌继续在线
    if (res && res.token) auth.replaceToken(res.token)
    // 改密成功后清除用户上的强制改密标记（用户对象与后端均清除）
    if (auth.user) auth.user.must_change_password = false
    ElMessage.success('密码已修改，其他设备需使用新密码重新登录')
    emit('update:modelValue', false)
  } catch (e) {
    error.value = errText(e)
  } finally {
    saving.value = false
  }
}
</script>
