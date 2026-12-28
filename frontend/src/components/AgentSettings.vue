<template>
  <el-dialog v-model="visible" title="个人 Agent 设置" width="min(920px, 96vw)" destroy-on-close>
    <div class="row" style="margin-bottom: 10px">
      <button :class="{ on: tab === 'config' }" data-testid="settings-tab-config" @click="tab = 'config'">模型与系统提示词</button>
      <button :class="{ on: tab === 'purposes' }" data-testid="settings-tab-purposes" @click="tab = 'purposes'">模型用途</button>
      <button :class="{ on: tab === 'routing' }" data-testid="settings-tab-routing" @click="switchTab('routing')">多模型路由</button>
      <button :class="{ on: tab === 'prompts' }" data-testid="settings-tab-prompts" @click="tab = 'prompts'">场景 Prompt</button>
      <button :class="{ on: tab === 'mcp' }" data-testid="settings-tab-mcp" @click="switchTab('mcp')">MCP 接入</button>
      <button :class="{ on: tab === 'usage' }" data-testid="settings-tab-usage" @click="switchTab('usage')">我的用量</button>
      <small class="muted">仅本次登录账号有效；API Key 加密保存、脱敏返回，不会回显。推荐官方 API 或正规聚合平台（如硅基流动、OpenRouter），不要使用来源不明的转售 Key。</small>
    </div>

    <div v-if="tab === 'config'">
      <div v-if="loading" class="empty">加载中…</div>
      <form v-else autocomplete="off" novalidate @submit.prevent="saveConfig">
        <h4 class="group-title">模型平台与模型</h4>
        <p class="muted" data-testid="providers-hint">
          可配置多个平台的多个模型（每个平台独立的端点与 API Key），各模型可设置自己的上下文窗口；保存前可分别测试连接。API Key 加密保存、不回显。
        </p>
        <div class="provider-list" data-testid="provider-list">
          <section
            v-for="(prov, pi) in form.providers"
            :key="prov._client_id || prov.id || 'new-' + pi"
            class="provider-card"
            :data-testid="`provider-card-${pi}`"
          >
            <header class="provider-head">
              <label class="provider-name">
                平台名称
                <input
                  v-model.trim="prov.name"
                  :data-testid="`provider-name-${pi}`"
                  type="text"
                  maxlength="80"
                  placeholder="例如 硅基流动 / OpenRouter / 本地 Ollama"
                />
              </label>
              <button
                type="button"
                class="small danger"
                :data-testid="`provider-remove-${pi}`"
                :disabled="form.providers.length <= 1"
                title="移除该平台及其模型"
                @click="removeProvider(pi)"
              >移除平台</button>
            </header>
            <div class="provider-grid">
              <label>
                服务商预设（OpenAI 兼容）
                <select :value="prov.preset_id || 'custom'" :data-testid="`provider-preset-${pi}`" @change="applyProviderPreset(pi, ($event.target as HTMLSelectElement).value)">
                  <option value="custom">自定义 / 其他 OpenAI 兼容服务</option>
                  <option v-for="p in presets" :key="p.id" :value="p.id">{{ p.name }}</option>
                </select>
              </label>
              <label>
                API 端点 · OpenAI 兼容 Base URL
                <input
                  v-model.trim="prov.base_url"
                  :data-testid="`provider-base-url-${pi}`"
                  type="url"
                  required
                  placeholder="https://api.siliconflow.cn/v1"
                />
              </label>
              <label>
                API Key
                <em v-if="prov.has_api_key" class="tag run" :data-testid="`provider-key-saved-${pi}`">已保存 {{ prov.api_key_masked }}</em>
                <input
                  v-model="prov.api_key"
                  :data-testid="`provider-api-key-${pi}`"
                  type="password"
                  :placeholder="prov.has_api_key ? '留空表示保持现有密钥' : '首次配置必填，请填写服务商控制台生成的密钥'"
                  autocomplete="new-password"
                />
              </label>
            </div>
            <small v-if="presetById(prov.preset_id)" class="muted" :data-testid="`preset-note-${pi}`">
              {{ presetById(prov.preset_id)!.note }}<template v-if="presetById(prov.preset_id)!.models.length"> 模型示例：{{ presetById(prov.preset_id)!.models.join('、') }}</template>
            </small>
            <small class="muted" data-testid="endpoint-hint">公网服务用 https://；本机或局域网服务可用 http://（如 http://192.168.1.10:11434/v1）。</small>
            <label class="tls-skip">
              <input
                v-model="prov.skip_tls_verify"
                :data-testid="`provider-skip-tls-${pi}`"
                type="checkbox"
              />
              跳过 HTTPS 证书校验（信任此来源：自签名 / 内网证书）
            </label>
            <small class="muted" :data-testid="`provider-skip-tls-hint-${pi}`">
              仅此平台生效，勾选后不校验证书链与域名，存在中间人风险；请仅在确认该地址可信时开启。
            </small>
            <div class="model-list-head">
              <b>该平台下的模型（{{ prov.models.length }}）</b>
              <button type="button" class="small" :data-testid="`provider-add-model-${pi}`" @click="addModel(pi)">＋ 添加模型</button>
            </div>
            <div v-if="!prov.models.length" class="muted model-empty" :data-testid="`provider-models-empty-${pi}`">还没有模型，点击「添加模型」。</div>
            <div
              v-for="(md, mi) in prov.models"
              :key="md._client_id || md.id || 'md-' + pi + '-' + mi"
              class="model-row"
              :data-testid="`model-row-${pi}-${mi}`"
            >
              <input
                v-model.trim="md.model"
                :data-testid="`model-name-${pi}-${mi}`"
                type="text"
                maxlength="160"
                :list="`model-options-${pi}`"
                placeholder="模型名称，例如 deepseek-ai/DeepSeek-V3"
              />
              <datalist :id="`model-options-${pi}`">
                <option v-for="m in presetModels(prov)" :key="m" :value="m" />
              </datalist>
              <input
                v-model.number="md.context_tokens"
                :data-testid="`model-context-${pi}-${mi}`"
                type="number"
                min="1024"
                step="1"
                placeholder="上下文窗口 tokens（必填）"
                title="模型上下文窗口（tokens），1024–10000000，例如 32000 / 64000 / 128000"
              />
              <button
                type="button"
                class="small danger"
                :data-testid="`model-remove-${pi}-${mi}`"
                :disabled="prov.models.length <= 1"
                title="移除该模型"
                @click="removeModel(pi, mi)"
              >移除</button>
              <button
                type="button"
                class="small"
                :data-testid="`model-test-${pi}-${mi}`"
                :disabled="md._testing || testing"
                @click="testProviderModel(pi, mi)"
              >{{ md._testing ? '测试中…' : '测试连接' }}</button>
              <p
                v-if="md._testResult"
                class="model-test-result"
                :class="md._testResult.ok ? 'ok-text' : 'error-text'"
                :data-testid="`model-test-result-${pi}-${mi}`"
                role="status"
              >
                {{ md._testResult.ok ? `连接成功 · ${md._testResult.model} · ${md._testResult.latency_ms} ms · 回复「${md._testResult.reply}」` : `连接失败：${md._testResult.error}` }}
              </p>
            </div>
          </section>
        </div>
        <div class="field-action">
          <small class="muted">多个平台分别保存端点与 Key；保存后在「模型用途」「多模型路由」中为各场景选择模型。</small>
          <button type="button" class="small" data-testid="provider-add" @click="addProvider">＋ 添加模型平台</button>
        </div>
        <p v-if="settings.data?.configured && settings.data?.context_ready === false" class="warn-box" data-testid="context-missing-note">
          当前配置尚未填写模型上下文窗口，Agent 对话 / 目标 / 协调者派发都会被拒绝（409）。请填写后保存。
        </p>
        <h4 class="group-title">系统提示词</h4>
        <label>
          公共 System Prompt
          <textarea id="instruction" v-model="form.system_prompt" rows="4" required></textarea>
        </label>
        <details class="adv-box" data-testid="advanced-options">
          <summary>高级调用参数（温度 / 输出 / 压缩 / 工具轮次）</summary>
          <div class="form-grid">
            <label>
              温度 temperature
              <input id="opt-temperature" v-model.number="form.temperature" data-testid="opt-temperature" type="number" min="0" max="2" step="0.1" />
            </label>
            <label>
              最大输出 tokens
              <input id="opt-max-output" v-model.number="form.max_output_tokens" data-testid="opt-max-output" type="number" min="128" max="65536" step="128" />
            </label>
            <label>
              单次请求超时（秒）
              <input id="opt-timeout" v-model.number="form.timeout_seconds" data-testid="opt-timeout" type="number" min="5" max="600" step="5" />
            </label>
            <label>
              后台调度超时（秒）
              <input id="opt-sim-timeout" v-model.number="form.sim_timeout_seconds" data-testid="opt-sim-timeout" type="number" min="5" max="600" step="5" />
              <small class="muted">派发任务书、实验回报等后台模型调用取 min(单次请求超时, 本值)；本地慢模型可调大</small>
            </label>
            <label>
              失败重试次数
              <input id="opt-retries" v-model.number="form.max_retries" data-testid="opt-retries" type="number" min="0" max="5" step="1" />
            </label>
            <label>
              自动压缩触发比例
              <input id="opt-compact-ratio" v-model.number="form.compact_ratio" data-testid="opt-compact-ratio" type="number" min="0.3" max="0.95" step="0.05" />
              <small class="muted">上下文估算用量超过「窗口 × 该比例」时压缩较早对话/实验过程</small>
            </label>
            <label>
              压缩后保留最近消息条数
              <input id="opt-compact-keep" v-model.number="form.compact_keep_messages" data-testid="opt-compact-keep" type="number" min="2" max="100" step="1" />
              <small class="muted">更早的消息/实验过程由模型滚动压缩为摘要，原文仍保留在对话/执行记录中</small>
            </label>
            <label>
              工具调用轮次上限
              <input id="opt-tool-rounds" v-model.number="form.max_tool_rounds" data-testid="opt-tool-rounds" type="number" min="0" max="200" step="1" />
              <small class="muted">单次对话 / 实验中 Agent 连续调用工具的最大轮数；0 表示不限制</small>
            </label>
            <label>
              深度思考（enable_thinking）
              <select id="opt-thinking" v-model="form.thinking_mode" data-testid="opt-thinking">
                <option value="default">模型默认</option>
                <option value="off">关闭（更快，推荐用于工具调用与仿真循环）</option>
                <option value="on">开启（更强推理，耗时更长）</option>
              </select>
              <small class="muted">部分模型（如 Qwen3 系列）支持；思考型模型关闭后响应明显更快</small>
            </label>
          </div>
        </details>
        <div class="dialog-actions">
          <div class="actions-right">
            <button type="button" class="small" data-testid="settings-cancel" @click="close">取消</button>
            <button type="submit" class="primary" data-testid="save-agent" :disabled="saving">{{ saving ? '保存中…' : '保存配置' }}</button>
          </div>
        </div>
        <p v-if="error" class="error-text" role="alert" data-testid="settings-error">{{ error }}</p>
      </form>
      <section v-if="webTools" class="web-search-card" data-testid="web-search-status">
        <div class="web-search-head">
          <h4 class="group-title">网络搜索</h4>
          <span :class="['tag', webTools.enabled ? 'run' : 'idle']" data-testid="web-search-badge">{{ webToolsBadge }}</span>
        </div>
        <p v-if="webTools.enabled" class="web-search-desc" data-testid="web-search-desc">
          {{ webToolsToolsText }} 已注入项目草稿对话、协调者对话、模型训练专家对话、执行者 Agent；搜索结果属于外部数据。
        </p>
        <p v-else class="web-search-desc" data-testid="web-search-desc">{{ webToolsMessage }}</p>
        <p class="web-search-desc" data-testid="web-search-intranet-note">
          配置了内网站点时，`intranet_search` 会注入 Agent<template v-if="webToolsIntranetCount">（当前已配置 {{ webToolsIntranetCount }} 个内网站点）</template>；内网站点在「MCP 接入」页签的「内网站点 / 内网 Wiki」中配置。
        </p>
        <small class="muted" data-testid="web-search-source-note">搜索引擎由运维平台 → 网络搜索统一配置；内网站点与您的账号凭据在本页下方维护。</small>
      </section>
    </div>

    <div v-else-if="tab === 'purposes'" data-testid="purposes-panel">
      <h4 class="group-title">模型用途</h4>
      <p class="muted" data-testid="purposes-hint">
        从已配置的全部平台模型（每个平台下的模型）中，为默认模型、摘要/压缩模型与备用模型选择具体模型。保存后立即生效。
      </p>
      <div v-if="!modelOptions.length" class="warn-box" data-testid="purposes-empty">
        还没有可用模型，请先在「模型与系统提示词」中添加模型平台与模型。
      </div>
      <form v-else autocomplete="off" class="purpose-form" data-testid="purposes-form" @submit.prevent="savePurposes">
        <label>
          默认模型 <em class="req-dot">必填</em>
          <select v-model="formModelPurpose.default_model_id" data-testid="purpose-default-model">
            <option :value="null" disabled>请选择默认模型</option>
            <option v-for="o in modelOptions" :key="o.id" :value="o.id">{{ o.label }}</option>
          </select>
          <small class="muted">各场景未单独路由时使用该模型；上下文窗口按所选模型计算。</small>
        </label>
        <label>
          摘要 / 压缩模型（可选）
          <select v-model="formModelPurpose.compact_model_id" data-testid="purpose-compact-model">
            <option :value="null" data-testid="purpose-compact-keep-default">{{ keepDefaultOptionLabel }}</option>
            <option v-for="o in modelOptions" :key="o.id" :value="o.id">{{ o.label }}</option>
          </select>
          <small class="muted">用于上下文压缩与历史摘要；留空沿用默认模型。</small>
        </label>
        <label>
          备用模型（可选，按顺序降级）
          <div class="fallback-list" data-testid="purpose-fallback-list">
            <span v-if="!formModelPurpose.fallback_model_ids.length" class="muted">未配置备用模型</span>
            <span v-for="(fid, fi) in formModelPurpose.fallback_model_ids" :key="fid" class="fallback-chip" :data-testid="`purpose-fallback-chip-${fi}`">
              {{ modelLabel(fid) }}
              <button
                type="button"
                class="link small"
                :data-testid="`purpose-fallback-remove-${fi}`"
                @click="removeFallback(fi)"
              >移除</button>
            </span>
          </div>
          <div class="row purpose-add-row">
            <select v-model="fallbackPick" data-testid="purpose-fallback-pick" :disabled="!fallbackChoices.length">
              <option value="">选择要添加的备用模型</option>
              <option v-for="o in fallbackChoices" :key="o.id" :value="o.id">{{ o.label }}</option>
            </select>
            <button type="button" class="small" data-testid="purpose-fallback-add" :disabled="!fallbackPick || formModelPurpose.fallback_model_ids.length >= 5" @click="addFallback">添加备用</button>
          </div>
          <small class="muted">默认模型（或路由场景模型）重试耗尽后按顺序降级，支持跨平台（最多 5 个）。</small>
        </label>
        <div class="dialog-actions">
          <div class="actions-right">
            <button type="button" class="small" data-testid="settings-cancel-purposes" @click="close">取消</button>
            <button type="submit" class="primary" data-testid="save-purposes" :disabled="savingPurposes">{{ savingPurposes ? '保存中…' : '保存模型用途' }}</button>
          </div>
        </div>
        <p v-if="actionError" class="error-text" role="alert" data-testid="purposes-error">{{ actionError }}</p>
        <p v-if="actionNotice" class="ok-text" data-testid="purposes-notice">{{ actionNotice }}</p>
      </form>
    </div>

    <div v-else-if="tab === 'routing'" data-testid="routing-panel">
      <h4 class="group-title">多模型路由</h4>
      <p class="muted" data-testid="routing-hint">
        分别为每个场景指定使用哪个平台的哪个模型；未单独选择的场景沿用默认模型。
      </p>
      <form autocomplete="off" class="routing-form" data-testid="routing-form" @submit.prevent="saveRouting">
        <label>
          <select v-model="formModelRouting.routing_mode" data-testid="opt-routing-mode" @change="onRoutingModeChange">
            <option value="single">统一使用默认模型</option>
            <option value="by_role">按场景选择模型</option>
            <option value="cost_first">成本最优（候选池中选综合单价最低）</option>
          </select>
          <small class="muted">
            按场景选择：每个场景可指定不同平台的不同模型；成本最优：在默认模型、备用模型与各场景模型中按定价表选择综合单价最低的模型
          </small>
        </label>
        <div v-if="formModelRouting.routing_mode === 'by_role'" class="routing-roles" data-testid="routing-roles">
          <label v-for="r in ROUTING_ROLES" :key="r.key">
            {{ r.label }}
            <select
              v-model="formModelRouting.routes[r.key]"
              :data-testid="`opt-role-model-${r.key}`"
            >
              <option value="" :data-testid="`opt-role-model-keep-default-${r.key}`">{{ keepDefaultOptionLabel }}</option>
              <option v-for="o in modelOptions" :key="o.id" :value="o.id">{{ o.label }}</option>
            </select>
          </label>
        </div>
        <div v-else class="routing-summary" data-testid="routing-routes-summary">
          <span v-if="formModelRouting.routing_mode === 'single'">所有场景统一使用默认模型：{{ modelLabel(formModelPurpose.default_model_id) }}</span>
          <span v-else>所有场景按定价表在默认模型、备用模型与各场景模型中自动选择综合单价最低的模型。</span>
        </div>
        <div class="dialog-actions">
          <div class="actions-right">
            <button type="button" class="small" data-testid="settings-cancel-routing" @click="close">取消</button>
            <button type="submit" class="primary" data-testid="save-routing" :disabled="savingRouting">{{ savingRouting ? '保存中…' : '保存多模型路由' }}</button>
          </div>
        </div>
        <p v-if="actionError" class="error-text" role="alert" data-testid="routing-error">{{ actionError }}</p>
        <p v-if="actionNotice" class="ok-text" data-testid="routing-notice">{{ actionNotice }}</p>
      </form>
    </div>

    <div v-else-if="tab === 'prompts'">
      <section class="card" style="background: #f4f7ff">
        <h3>场景 Prompt</h3>
        <small class="muted">公共规则 + 当前场景 + 任务上下文。保存场景模板无需先配置 API。</small>
        <div class="row" style="margin: 10px 0">
          <select v-model.number="selectedRole" data-testid="role-select" style="flex: 1; min-width: 200px">
            <option v-for="(r, i) in roles" :key="i" :value="i">{{ r }}</option>
          </select>
        </div>
        <textarea v-model="templates[selectedRole]" rows="7" data-testid="role-template" @input="notice = '有未保存的修改'"></textarea>
        <div class="dialog-actions">
          <button type="button" class="small danger" data-testid="reset-role" @click="confirmResetRole">恢复当前默认</button>
          <button type="button" class="small" data-testid="preview-role" @click="doPreview">预览拼装</button>
          <div class="actions-right">
            <button type="button" class="small" data-testid="settings-cancel-prompts" @click="close">取消</button>
            <button type="button" class="primary" data-testid="save-role" @click="saveTemplate">保存场景模板</button>
          </div>
        </div>
        <small data-testid="role-notice">{{ notice }}</small>
        <details v-if="previewText" open style="margin-top: 10px">
          <summary>查看拼装预览</summary>
          <pre class="plain" data-testid="role-preview">{{ previewText }}</pre>
        </details>
      </section>
      <div class="between prompt-footnote">
        <small>四套模板分别用于：新建项目、修改项目、协调者派发实验、协调者对话。</small>
        <button type="button" class="link small" @click="tab = 'config'">← 返回 Agent 配置</button>
      </div>
    </div>
    <div v-else-if="tab === 'mcp'" data-testid="mcp-panel">
      <section class="card" style="background: #f4f7ff">
        <div class="between" style="gap: 8px; flex-wrap: wrap">
          <h3 style="margin: 0">MCP 服务器</h3>
          <button type="button" class="small primary" data-testid="mcp-add" @click="openMcpDialog(null)">添加 MCP 服务器</button>
        </div>
        <small class="muted" data-testid="mcp-intro">
          MCP 工具会自动注入项目草稿对话、协调者对话、模型训练专家对话、执行者 Agent；工具输出视为外部数据；凭据只保存不显示。
        </small>
      </section>
      <div v-if="mcpLoading" class="empty" data-testid="mcp-loading">加载中…</div>
      <div v-else-if="!mcpServers.length" class="empty" data-testid="mcp-empty">尚未配置 MCP 服务器</div>
      <div v-else>
        <div v-for="srv in mcpServers" :key="srv.id" class="mcp-row" :data-testid="'mcp-row-' + srv.id">
          <div class="mcp-row-head">
            <strong :data-testid="'mcp-name-' + srv.id">{{ srv.name }}</strong>
            <span class="tag mcp-transport-badge" :data-testid="'mcp-transport-badge-' + srv.id">{{ mcpTransportLabel(srv.transport) }}</span>
            <span :class="['tag', srv.enabled ? 'run' : 'idle']" :data-testid="'mcp-status-' + srv.id">{{ srv.enabled ? '启用' : '停用' }}</span>
            <label class="mcp-toggle">
              <input
                type="checkbox"
                :checked="srv.enabled"
                :disabled="mcpBusyId === srv.id"
                :data-testid="'mcp-toggle-' + srv.id"
                :aria-label="(srv.enabled ? '停用 ' : '启用 ') + srv.name"
                @change="toggleMcp(srv, ($event.target as HTMLInputElement).checked)"
              />
              {{ srv.enabled ? '启用' : '停用' }}
            </label>
            <div class="mcp-row-actions actions-right">
              <button type="button" class="small" :disabled="mcpTestingId === srv.id" :data-testid="'mcp-test-' + srv.id" @click="testMcpRow(srv)">{{ mcpTestingId === srv.id ? '测试中…' : '测试连接' }}</button>
              <button type="button" class="small" :data-testid="'mcp-edit-' + srv.id" @click="openMcpDialog(srv)">编辑</button>
              <button type="button" class="small danger" :disabled="mcpBusyId === srv.id" :data-testid="'mcp-delete-' + srv.id" @click="confirmDeleteMcp(srv)">删除</button>
            </div>
          </div>
          <div class="mcp-meta">
            <span v-if="isMcpStdio(srv)" class="mcp-url" :data-testid="'mcp-command-summary-' + srv.id">{{ mcpCommandSummary(srv) }}</span>
            <span v-else class="mcp-url">{{ srv.url }}</span>
            <span>超时 {{ srv.timeout_seconds ?? 30 }} 秒</span>
            <span v-if="isMcpStdio(srv)" :data-testid="'mcp-env-' + srv.id">
              {{ srv.env_names?.length ? '环境变量：' + srv.env_names.join('、') + '（值已加密保存，不显示）' : '未配置环境变量' }}
            </span>
            <span v-else :data-testid="'mcp-headers-' + srv.id">
              {{ srv.header_names?.length ? '请求头：' + srv.header_names.join('、') + '（值已加密保存，不显示）' : '未配置请求头' }}
            </span>
          </div>
          <div v-if="mcpRowResults[srv.id]" :class="mcpRowResults[srv.id].ok ? 'ok-text' : 'error-text'" role="status" :data-testid="'mcp-result-' + srv.id">
            <template v-if="mcpRowResults[srv.id].ok">连接成功：发现 {{ mcpRowResults[srv.id].tools?.length || 0 }} 个工具<template v-if="mcpRowResults[srv.id].message"> · {{ mcpRowResults[srv.id].message }}</template></template>
            <template v-else>连接失败：{{ mcpRowResults[srv.id].message || '无法连接该 MCP 服务器' }}</template>
            <ul v-if="mcpRowResults[srv.id].ok && mcpRowResults[srv.id].tools?.length" class="mcp-tools" :data-testid="'mcp-result-tools-' + srv.id">
              <li v-for="(t, i) in mcpRowResults[srv.id].tools.slice(0, 20)" :key="i">
                <code>{{ t.name }}</code><span v-if="t.description"> — {{ truncate(t.description, 80) }}</span>
              </li>
            </ul>
          </div>
        </div>
      </div>
      <div class="between prompt-footnote">
        <small>MCP 工具会在对话与执行者 Agent 运行时按服务器启用状态加载。凭据只保存不显示。</small>
        <button type="button" class="link small" @click="switchTab('config')">← 返回 Agent 配置</button>
      </div>

      <section class="card intranet-card" data-testid="intranet-section" style="background: #f4f7ff; margin-top: 14px">
        <div class="between" style="gap: 8px; flex-wrap: wrap">
          <h3 style="margin: 0">内网站点 / 内网 Wiki</h3>
          <button type="button" class="small primary" data-testid="intranet-add" @click="openIntranetDialog(null)">添加内网站点</button>
        </div>
        <small class="muted" data-testid="intranet-intro">
          内网站点会让 `web_fetch` 允许抓取该站点并自动带上配置的鉴权信息；凭据只保存不显示。
        </small>
      </section>
      <div v-if="intranetLoading" class="empty" data-testid="intranet-loading">加载中…</div>
      <div v-else-if="intranetLoadError" class="error-text" role="alert" data-testid="intranet-load-error">加载内网站点失败：{{ intranetLoadError }}</div>
      <div v-else-if="!intranetSites.length" class="empty" data-testid="intranet-empty">尚未配置内网站点</div>
      <div v-else>
        <div v-for="site in intranetSites" :key="site.id" class="mcp-row" :data-testid="'intranet-row-' + site.id">
          <div class="mcp-row-head">
            <strong :data-testid="'intranet-name-' + site.id">{{ site.name }}</strong>
            <span class="tag mcp-transport-badge" :data-testid="'intranet-kind-badge-' + site.id">{{ intranetKindLabel(site.kind) }}</span>
            <span class="tag" :data-testid="'intranet-auth-badge-' + site.id">{{ intranetAuthLabel(site.auth_type) }}</span>
            <div class="mcp-row-actions actions-right">
              <button type="button" class="small" :disabled="intranetTestingId === site.id" :data-testid="'intranet-test-' + site.id" @click="testIntranetRow(site)">{{ intranetTestingId === site.id ? '测试中…' : '测试连接' }}</button>
              <button type="button" class="small" :data-testid="'intranet-edit-' + site.id" @click="openIntranetDialog(site)">编辑</button>
              <button type="button" class="small danger" :disabled="intranetBusyId === site.id" :data-testid="'intranet-delete-' + site.id" @click="confirmDeleteIntranet(site)">删除</button>
            </div>
          </div>
          <div class="mcp-meta">
            <span class="mcp-url" :data-testid="'intranet-url-' + site.id">{{ site.base_url }}</span>
            <span :data-testid="'intranet-auth-summary-' + site.id">{{ intranetAuthSummary(site) }}</span>
          </div>
          <div v-if="intranetRowResults[site.id]" :class="intranetRowResults[site.id].ok ? 'ok-text' : 'error-text'" role="status" :data-testid="'intranet-result-' + site.id">
            {{ intranetRowResults[site.id].ok ? '连接成功' : '连接失败' }}：{{ intranetRowResults[site.id].message || (intranetRowResults[site.id].ok ? '站点可用' : '无法连接该内网站点') }}
          </div>
        </div>
      </div>

      <el-dialog v-model="mcpDialogOpen" :title="mcpEditingId === null ? '添加 MCP 服务器' : '编辑 MCP 服务器'" width="min(620px, 94vw)" append-to-body>
        <form autocomplete="off" novalidate data-testid="mcp-form" @submit.prevent="saveMcp">
          <label>
            名称
            <input v-model.trim="mcpForm.name" data-testid="mcp-name" type="text" required maxlength="100" placeholder="例如：知识库检索" />
          </label>
          <label>
            传输方式
            <select v-model="mcpForm.transport" data-testid="mcp-transport">
              <option value="http">Streamable HTTP</option>
              <option value="sse">旧版 SSE</option>
              <option value="stdio">本地命令 stdio</option>
            </select>
          </label>
          <template v-if="mcpForm.transport === 'stdio'">
            <div class="warn-box" data-testid="mcp-stdio-warning">
              stdio 命令会在 Orbit 后端所在主机上作为子进程运行，请只配置可信命令
            </div>
            <label>
              命令
              <input v-model.trim="mcpForm.command" data-testid="mcp-command" type="text" placeholder="npx / python / uvx" />
            </label>
            <label>
              参数 Args（每行一个，空行忽略）
              <textarea
                v-model="mcpForm.argsText"
                data-testid="mcp-args"
                class="mcp-args-edit"
                rows="4"
                placeholder="每行一个参数，例如 -y"
              ></textarea>
            </label>
            <div data-testid="mcp-env">
              <h4 class="group-title">环境变量 Env</h4>
              <div v-for="(e, i) in mcpForm.env" :key="e.uid" class="mcp-header-edit">
                <input v-model.trim="e.name" :data-testid="'mcp-env-name-' + i" type="text" placeholder="环境变量名称，如 API_KEY" />
                <input
                  v-model="e.value"
                  :data-testid="'mcp-env-value-' + i"
                  type="password"
                  autocomplete="new-password"
                  :placeholder="e.existing ? '留空表示不修改' : '环境变量值'"
                />
                <button type="button" class="small danger" :data-testid="'mcp-env-remove-' + i" @click="removeMcpEnv(i)">移除</button>
              </div>
              <div class="field-action">
                <small v-if="mcpEditingId !== null" class="muted" data-testid="mcp-env-hint">已有环境变量只显示名称；值留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
                <small v-else class="muted">环境变量值加密保存，只保存不显示。</small>
                <button type="button" class="small" data-testid="mcp-env-add" @click="addMcpEnv()">添加环境变量</button>
              </div>
            </div>
          </template>
          <template v-else>
            <label>
              {{ mcpForm.transport === 'sse' ? '旧版 SSE 端点' : 'Streamable HTTP 端点' }}
              <input
                v-model.trim="mcpForm.url"
                data-testid="mcp-url"
                type="url"
                required
                :placeholder="mcpForm.transport === 'sse' ? 'https://example.com/sse' : 'https://example.com/mcp'"
              />
            </label>
            <h4 class="group-title">请求头 Headers</h4>
            <div v-for="(h, i) in mcpForm.headers" :key="h.uid" class="mcp-header-edit">
              <input v-model.trim="h.name" :data-testid="'mcp-header-name-' + i" type="text" placeholder="Header 名称，如 Authorization" />
              <input
                v-model="h.value"
                :data-testid="'mcp-header-value-' + i"
                type="password"
                autocomplete="new-password"
                :placeholder="h.existing ? '留空表示不修改' : 'Header 值'"
              />
              <button type="button" class="small danger" :data-testid="'mcp-header-remove-' + i" @click="removeMcpHeader(i)">移除</button>
            </div>
            <div class="field-action">
              <small v-if="mcpEditingId !== null" class="muted" data-testid="mcp-header-hint">已有 header 只显示名称；值留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
              <small v-else class="muted">凭据只保存不显示；Header 值加密保存。</small>
              <button type="button" class="small" data-testid="mcp-header-add" @click="addMcpHeader()">添加 Header</button>
            </div>
          </template>
          <div class="form-grid">
            <label>
              启用
              <span class="mcp-enabled-edit">
                <input v-model="mcpForm.enabled" data-testid="mcp-enabled" type="checkbox" />
                {{ mcpForm.enabled ? '启用（保存后注入 Agent）' : '停用（暂不注入）' }}
              </span>
            </label>
            <label>
              超时（秒）
              <input v-model.number="mcpForm.timeout_seconds" data-testid="mcp-timeout" type="number" min="5" max="120" step="1" />
              <small class="muted">单次 MCP 请求超时，5–120 秒，默认 30 秒</small>
            </label>
          </div>
          <div class="dialog-actions">
            <button type="button" class="small" data-testid="mcp-probe" :disabled="mcpProbing || mcpSaving" @click="probeMcp">{{ mcpProbing ? '测试中…' : '测试连接' }}</button>
            <div class="actions-right">
              <button type="button" class="small" data-testid="mcp-dialog-cancel" :disabled="mcpSaving" @click="mcpDialogOpen = false">取消</button>
              <button type="submit" class="primary" data-testid="mcp-save" :disabled="mcpSaving || mcpProbing">{{ mcpSaving ? '保存中…' : '保存' }}</button>
            </div>
          </div>
          <p v-if="mcpDialogError" class="error-text" role="alert" data-testid="mcp-dialog-error">{{ mcpDialogError }}</p>
          <div v-if="mcpDialogResult" :class="mcpDialogResult.ok ? 'ok-text' : 'error-text'" role="status" data-testid="mcp-dialog-result">
            <template v-if="mcpDialogResult.ok">连接成功：发现 {{ mcpDialogResult.tools?.length || 0 }} 个工具<template v-if="mcpDialogResult.message"> · {{ mcpDialogResult.message }}</template></template>
            <template v-else>连接失败：{{ mcpDialogResult.message || '无法连接该 MCP 服务器' }}</template>
            <ul v-if="mcpDialogResult.ok && mcpDialogResult.tools?.length" class="mcp-tools" data-testid="mcp-dialog-tools">
              <li v-for="(t, i) in mcpDialogResult.tools.slice(0, 20)" :key="i">
                <code>{{ t.name }}</code><span v-if="t.description"> — {{ truncate(t.description, 80) }}</span>
              </li>
            </ul>
            <small v-if="mcpDialogResult.ok && (mcpDialogResult.tools?.length || 0) > 20" class="muted">仅展示前 20 个工具</small>
          </div>
        </form>
      </el-dialog>

      <el-dialog v-model="intranetDialogOpen" :title="intranetEditingId === null ? '添加内网站点' : '编辑内网站点'" width="min(620px, 94vw)" append-to-body>
        <form autocomplete="off" novalidate data-testid="intranet-form" @submit.prevent="saveIntranet">
          <label>
            名称
            <input v-model.trim="intranetForm.name" data-testid="intranet-form-name" type="text" required maxlength="100" placeholder="例如：公司 Wiki" />
          </label>
          <label>
            站点地址 Base URL
            <input v-model.trim="intranetForm.base_url" data-testid="intranet-base-url" type="url" required placeholder="http://wiki.corp.local" />
            <small class="muted">以 http:// 或 https:// 开头；MediaWiki 填站点根地址（如 http://wiki.corp.local），网页类型填内网搜索页地址。</small>
          </label>
          <label>
            类型
            <select v-model="intranetForm.kind" data-testid="intranet-kind">
              <option value="mediawiki">MediaWiki API</option>
              <option value="web">网页搜索页</option>
            </select>
          </label>
          <label>
            鉴权方式
            <select v-model="intranetForm.auth_type" data-testid="intranet-auth-type" @change="onIntranetAuthTypeChange">
              <option value="none">不需要鉴权</option>
              <option value="header">Header Token</option>
              <option value="cookie">Cookie</option>
              <option value="basic">账号密码</option>
            </select>
          </label>
          <template v-if="intranetForm.auth_type === 'header'">
            <h4 class="group-title">Header 凭据</h4>
            <div v-for="(h, i) in intranetForm.headerRows" :key="h.uid" class="mcp-header-edit">
              <input v-model.trim="h.name" :data-testid="'intranet-header-name-' + i" type="text" placeholder="Header 名称，如 Authorization" />
              <input v-model="h.value" :data-testid="'intranet-header-value-' + i" type="password" autocomplete="new-password" :placeholder="intranetValuePlaceholder(h)" />
              <button type="button" class="small danger" :data-testid="'intranet-header-remove-' + i" @click="removeIntranetPair('header', i)">移除</button>
            </div>
            <div class="field-action">
              <small v-if="intranetEditingId !== null" class="muted" data-testid="intranet-header-hint">已有 Header 只显示名称；值留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
              <small v-else class="muted">Header 值加密保存，只保存不显示。</small>
              <button type="button" class="small" data-testid="intranet-header-add" @click="addIntranetPair('header')">添加 Header</button>
            </div>
          </template>
          <template v-else-if="intranetForm.auth_type === 'cookie'">
            <h4 class="group-title">Cookie 凭据</h4>
            <div v-for="(h, i) in intranetForm.cookieRows" :key="h.uid" class="mcp-header-edit">
              <input v-model.trim="h.name" :data-testid="'intranet-cookie-name-' + i" type="text" placeholder="Cookie 名称，一般为 Cookie" />
              <input v-model="h.value" :data-testid="'intranet-cookie-value-' + i" type="password" autocomplete="new-password" :placeholder="intranetValuePlaceholder(h)" />
              <button type="button" class="small danger" :data-testid="'intranet-cookie-remove-' + i" @click="removeIntranetPair('cookie', i)">移除</button>
            </div>
            <div class="field-action">
              <small v-if="intranetEditingId !== null" class="muted" data-testid="intranet-cookie-hint">已有 Cookie 只显示名称；值留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
              <small v-else class="muted">Cookie 值加密保存，只保存不显示。</small>
              <button type="button" class="small" data-testid="intranet-cookie-add" @click="addIntranetPair('cookie')">添加 Cookie</button>
            </div>
          </template>
          <template v-else-if="intranetForm.auth_type === 'basic'">
            <h4 class="group-title">账号密码</h4>
            <label>
              用户名
              <input v-model.trim="intranetForm.basicUser" data-testid="intranet-basic-user" type="text" autocomplete="off" :placeholder="intranetBasicUserPlaceholder" />
            </label>
            <label>
              密码
              <input v-model="intranetForm.basicPassword" data-testid="intranet-basic-password" type="password" autocomplete="new-password" :placeholder="intranetBasicPasswordPlaceholder" />
            </label>
            <small v-if="intranetEditingId !== null" class="muted" data-testid="intranet-basic-hint">已有账号密码不会回显；用户名 / 密码留空表示保持原值不变，填写则覆盖。凭据只保存不显示。</small>
            <small v-else class="muted">账号密码加密保存，只保存不显示。</small>
          </template>
          <div class="dialog-actions">
            <button type="button" class="small" data-testid="intranet-probe" :disabled="intranetProbing || intranetSaving" @click="probeIntranet">{{ intranetProbing ? '测试中…' : '测试连接' }}</button>
            <div class="actions-right">
              <button type="button" class="small" data-testid="intranet-dialog-cancel" :disabled="intranetSaving" @click="intranetDialogOpen = false">取消</button>
              <button type="submit" class="primary" data-testid="intranet-save" :disabled="intranetSaving || intranetProbing">{{ intranetSaving ? '保存中…' : '保存' }}</button>
            </div>
          </div>
          <p v-if="intranetDialogError" class="error-text" role="alert" data-testid="intranet-dialog-error">{{ intranetDialogError }}</p>
          <div v-if="intranetDialogResult" :class="intranetDialogResult.ok ? 'ok-text' : 'error-text'" role="status" data-testid="intranet-dialog-result">
            {{ intranetDialogResult.ok ? '连接成功' : '连接失败' }}：{{ intranetDialogResult.message || (intranetDialogResult.ok ? '站点可用' : '无法连接该内网站点') }}
          </div>
        </form>
      </el-dialog>
    </div>

    <div v-else-if="tab === 'usage'" data-testid="usage-panel">
      <div class="between">
        <p class="muted" style="margin: 0">你自己的 LLM token 用量与成本（USD，牌价近似值）。</p>
        <button type="button" class="small" data-testid="usage-refresh" :disabled="usageLoading" @click="loadUsage">刷新</button>
      </div>
      <div class="row" style="margin: 10px 0; gap: 8px; flex-wrap: wrap">
        <label class="muted" style="display: inline-flex; align-items: center; gap: 4px">
          时间范围
          <select v-model="usageRange" data-testid="usage-range" @change="loadUsage">
            <option value="24h">最近 24 小时</option>
            <option value="7d">最近 7 天</option>
            <option value="30d">最近 30 天</option>
            <option value="all">全部</option>
          </select>
        </label>
        <label class="muted" style="display: inline-flex; align-items: center; gap: 4px">
          分组
          <select v-model="usageGroupBy" data-testid="usage-group" @change="loadUsage">
            <option value="model">按模型</option>
            <option value="scope_type">按链路</option>
            <option value="kind">按用途</option>
          </select>
        </label>
      </div>
      <p v-if="usageError" class="error-text" role="alert" data-testid="usage-error">{{ usageError }}</p>
      <p v-if="usageLoading && !usage" class="empty" data-testid="usage-loading">加载中…</p>
      <template v-if="usage">
        <div class="stats" data-testid="usage-totals">
          <div>
            <small class="muted">请求数</small>
            <b data-testid="usage-requests">{{ usage.totals.requests }}</b>
          </div>
          <div>
            <small class="muted">总 tokens</small>
            <b data-testid="usage-tokens">{{ usage.totals.total_tokens }}</b>
          </div>
          <div>
            <small class="muted">总成本（USD）</small>
            <b data-testid="usage-cost">{{ fmtUsageCost(usage.totals.total_cost) }}</b>
          </div>
        </div>
        <div class="scroll" style="margin-top: 10px; max-height: 260px">
          <table data-testid="usage-table">
            <thead>
              <tr>
                <th>{{ usageGroupLabel(usageGroupBy) }}</th>
                <th>请求数</th>
                <th>输入</th>
                <th>输出</th>
                <th>成本（USD）</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(g, idx) in usage.groups" :key="idx" data-testid="usage-row">
                <td>{{ usageGroupValue(g, usageGroupBy) }}</td>
                <td>{{ g.requests }}</td>
                <td>{{ g.prompt_tokens }}</td>
                <td>{{ g.completion_tokens }}</td>
                <td>{{ fmtUsageCost(g.total_cost) }}</td>
              </tr>
              <tr v-if="!usage.groups.length"><td colspan="5" class="muted">暂无用量数据</td></tr>
            </tbody>
          </table>
        </div>
      </template>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus/es/components/message/index'
import { ElMessageBox } from 'element-plus/es/components/message-box/index'
import {
  createIntranetSite,
  createMcpServer,
  deleteIntranetSite,
  deleteMcpServer,
  getMeUsage,
  getWebTools,
  listIntranetSites,
  listMcpServers,
  probeIntranetSite,
  probeMcpServer,
  testIntranetSite,
  testMcpServer,
  updateIntranetSite,
  updateMcpServer,
  type IntranetSitePayload,
  type MCPServerPayload,
} from '../api/client'
import type {
  AgentPreset,
  AgentTestResult,
  IntranetSite,
  IntranetSiteAuthType,
  IntranetSiteKind,
  IntranetSiteTestResult,
  MCPServer,
  MCPTestResult,
  MCPTransport,
  UsageAggregate,
  WebToolsStatus,
} from '../api/types'
import { useSettingsStore } from '../stores/settings'
import { useUiStore } from '../stores/ui'
import { errText } from '../utils/format'

/** 多平台多模型相关类型（与 /me/agent-config DTO 对应） */
interface ProviderModelRow {
  id: string
  model: string
  context_tokens: number | null
  _client_id?: string
  _testing?: boolean
  _testResult?: AgentTestResult | null
}
interface ProviderRow {
  id: string
  name: string
  preset_id: string | null
  base_url: string
  api_key: string
  has_api_key: boolean
  api_key_masked: string
  skip_tls_verify: boolean
  thinking_mode: 'default' | 'on' | 'off'
  models: ProviderModelRow[]
  _client_id?: string
}

const visible = defineModel<boolean>({ default: false })
const emit = defineEmits<{ (e: 'saved'): void }>()
const settings = useSettingsStore()
const ui = useUiStore()

const tab = ref<'config' | 'purposes' | 'routing' | 'prompts' | 'mcp' | 'usage'>('config')
const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const error = ref('')
const testResult = ref<AgentTestResult | null>(null)
const savingPurposes = ref(false)
const savingRouting = ref(false)
const actionError = ref('')
const actionNotice = ref('')
const fallbackPick = ref('')

const formModelPurpose = reactive<{
  default_model_id: string | null
  compact_model_id: string | null
  fallback_model_ids: string[]
}>({
  default_model_id: null,
  compact_model_id: null,
  fallback_model_ids: [],
})
const formModelRouting = reactive<{
  routing_mode: 'single' | 'by_role' | 'cost_first'
  routes: Record<string, string>
}>({
  routing_mode: 'single',
  routes: {},
})
const ROUTING_ROLES = [
  { key: 'coordinator', label: '协调者' },
  { key: 'director', label: '模型训练专家' },
  { key: 'draft', label: '项目对话' },
  { key: 'experiment_agent', label: '执行者' },
  { key: 'subagent', label: '子 Agent' },
  { key: 'compaction', label: '上下文压缩' },
  { key: 'dispatch', label: '派发 / 规划' },
]

const DEFAULTS = {
  temperature: 0.4,
  max_output_tokens: 1600,
  timeout_seconds: 45,
  sim_timeout_seconds: 20,
  max_retries: 1,
  compact_ratio: 0.8,
  compact_keep_messages: 8,
  max_tool_rounds: 0,
  thinking_mode: 'default',
}
const form = reactive({
  system_prompt: '',
  providers: [] as ProviderRow[],
  ...DEFAULTS,
})
let clientIdSeq = 0
function newClientId(prefix: string) {
  clientIdSeq += 1
  return `${prefix}_local_${Date.now()}_${clientIdSeq}`
}
const roles = ref<string[]>([])
const templates = ref<string[]>(['', '', '', ''])
const defaults = ref<string[]>(['', '', '', ''])
const selectedRole = ref(0)
const previewText = ref('')
const notice = ref('')

const presets = computed<AgentPreset[]>(() => settings.presets)

function presetById(id: string | null | undefined): AgentPreset | null {
  if (!id) return null
  return presets.value.find((p) => p.id === id) || null
}
function presetModels(prov: ProviderRow): string[] {
  return presetById(prov.preset_id)?.models || []
}

/** 检测 URL 对应的服务商预设 id（找不到返回 custom） */
function detectPresetId(url: string): string {
  const hit = presets.value.find((p) => p.base_url === (url || '').trim())
  return hit ? hit.id : 'custom'
}

/** 把 /me/agent-config DTO 转为可编辑的平台/模型行（接口未返回 providers 时由旧字段合成单平台） */
function providersFromDto(data: any): ProviderRow[] {
  if (Array.isArray(data?.providers) && data.providers.length) {
    return data.providers.map((p: any) => makeProviderRow(p, data))
  }
  if (!data?.base_url && !data?.model) return []
  const names: string[] = []
  const primary = String(data.model || '').trim()
  if (primary) names.push(primary)
  const compact = String(data.compact_model || '').trim()
  if (compact && !names.includes(compact)) names.push(compact)
  String(data.fallback_models || '')
    .split(/[,，;；\n]+/)
    .map((x) => x.trim())
    .filter(Boolean)
    .forEach((m) => { if (!names.includes(m)) names.push(m) })
  Object.values(data.role_models || {}).forEach((m) => { const n = String(m || '').trim(); if (n && !names.includes(n)) names.push(n) })
  const ctx = data.context_tokens == null ? null : Number(data.context_tokens)
  const base = String(data.base_url || '')
  const pb = detectPresetId(base)
  return [{
    id: 'legacy-primary', name: '', preset_id: pb === 'custom' ? null : pb,
    base_url: base, api_key: '', has_api_key: !!data.has_api_key, api_key_masked: String(data.api_key_masked || ''),
    skip_tls_verify: false,
    thinking_mode: (data.thinking_mode === 'on' ? 'on' : data.thinking_mode === 'off' ? 'off' : 'default') as 'default' | 'on' | 'off',
    models: names.length
      ? names.map((n, i) => ({
          id: i === 0 ? 'legacy-model-primary' : `legacy-model-${i + 1}`, model: n, context_tokens: ctx,
          _client_id: newClientId('md'), _testing: false, _testResult: null,
        }))
      : [{ id: 'legacy-model-primary', model: '', context_tokens: ctx, _client_id: newClientId('md'), _testing: false, _testResult: null }],
    _client_id: newClientId('prv'),
  }]
}

function makeProviderRow(raw: any, data: any, index = 0): ProviderRow {
  const row = makeProviderRowBase(raw)
  if (!row.thinking_mode || row.thinking_mode === 'default') {
    // 旧配置单平台：沿用 AgentConfig.thinking_mode（所有平台共享的旧字段）
    row.thinking_mode = (data?.thinking_mode === 'on' ? 'on' : data?.thinking_mode === 'off' ? 'off' : 'default')
  }
  if (!row.name) row.name = presetNameForUrl(row.base_url)
  if (!row.preset_id) {
    const pb = detectPresetId(row.base_url)
    row.preset_id = pb === 'custom' ? null : pb
  }
  void index
  return row
}

function makeProviderRowBase(raw: any): ProviderRow {
  return {
    id: String(raw?.id || ''),
    name: String(raw?.name || ''),
    preset_id: raw?.preset_id || null,
    base_url: String(raw?.base_url || ''),
    api_key: '',
    has_api_key: !!raw?.has_api_key,
    api_key_masked: String(raw?.api_key_masked || ''),
    skip_tls_verify: !!raw?.skip_tls_verify,
    thinking_mode: raw?.thinking_mode === 'on' ? 'on' : raw?.thinking_mode === 'off' ? 'off' : 'default',
    models: (Array.isArray(raw?.models) ? raw.models : []).map((m: any) => ({
      id: String(m?.id || ''),
      model: String(m?.model || ''),
      context_tokens: m?.context_tokens == null ? null : Number(m.context_tokens),
      _client_id: newClientId('md'),
      _testing: false,
      _testResult: null,
    })),
    _client_id: newClientId('prv'),
  }
}

function presetNameForUrl(url: string): string {
  const hit = presets.value.find((p) => p.base_url === (url || '').trim())
  if (hit) return hit.name.replace(/（.*?）/g, '').replace(/\(.*?\)/g, '').trim()
  try {
    return new URL(url).hostname || '模型平台'
  } catch {
    return '模型平台'
  }
}

function blankProvider(): ProviderRow {
  return {
    id: '', name: '', preset_id: null, base_url: '', api_key: '', has_api_key: false, api_key_masked: '',
    skip_tls_verify: false,
    thinking_mode: 'default',
    models: [{ id: '', model: '', context_tokens: null, _client_id: newClientId('md'), _testing: false, _testResult: null }],
    _client_id: newClientId('prv'),
  }
}

function addProvider() {
  form.providers.push(blankProvider())
}
function removeProvider(pi: number) {
  if (form.providers.length <= 1) return
  form.providers.splice(pi, 1)
}
function addModel(pi: number) {
  const prov = form.providers[pi]
  if (!prov) return
  prov.models.push({ id: '', model: '', context_tokens: null, _client_id: newClientId('md'), _testing: false, _testResult: null })
}
function removeModel(pi: number, mi: number) {
  const prov = form.providers[pi]
  if (!prov || prov.models.length <= 1) return
  prov.models.splice(mi, 1)
}
function applyProviderPreset(pi: number, presetIdValue: string) {
  const prov = form.providers[pi]
  if (!prov) return
  if (presetIdValue === 'custom') {
    prov.preset_id = null
    return
  }
  const preset = presetById(presetIdValue)
  if (!preset) return
  prov.preset_id = preset.id
  prov.base_url = preset.base_url
  if (!prov.name) prov.name = preset.name.replace(/（.*?）/g, '').replace(/\(.*?\)/g, '').trim()
  if (preset.models.length && prov.models.length === 1 && !prov.models[0].model) prov.models[0].model = preset.models[0]
  prov.models.forEach((md) => { md._testResult = null })
}

/** 全部平台模型扁平选项：label = 平台名 · 模型名（含上下文窗口） */
interface ModelOption { id: string; model: string; providerId: string; providerName: string; label: string; contextTokens: number | null }
const modelOptions = computed<ModelOption[]>(() => {
  const out: ModelOption[] = []
  for (const prov of form.providers) {
    for (const md of prov.models) {
      if (!md.id) continue
      const pname = prov.name || '平台'
      const ctx = md.context_tokens ? ` · ${md.context_tokens} tokens` : ''
      out.push({
        id: md.id, model: md.model, providerId: prov.id, providerName: pname,
        label: `${pname} · ${md.model}${ctx}`, contextTokens: md.context_tokens,
      })
    }
  }
  return out
})
function modelLabel(id: string | null | undefined): string {
  if (!id) return ''
  const hit = modelOptions.value.find((o) => o.id === id)
  return hit ? hit.label : id
}
/** 「沿用默认模型」选项文案：补充当前默认模型的平台与模型名 */
const keepDefaultOptionLabel = computed<string>(() => {
  const hit = modelOptions.value.find((o) => o.id === formModelPurpose.default_model_id)
  return hit ? `沿用默认模型（默认：${hit.providerName} · ${hit.model}）` : '沿用默认模型（默认未配置）'
})
const fallbackChoices = computed<ModelOption[]>(() =>
  modelOptions.value.filter(
    (o) =>
      o.id !== formModelPurpose.default_model_id &&
      o.id !== formModelPurpose.compact_model_id &&
      !formModelPurpose.fallback_model_ids.includes(o.id),
  ),
)
function addFallback() {
  const id = fallbackPick.value
  if (!id || formModelPurpose.fallback_model_ids.length >= 5 || formModelPurpose.fallback_model_ids.includes(id)) return
  if (id === formModelPurpose.default_model_id) return
  formModelPurpose.fallback_model_ids.push(id)
  fallbackPick.value = ''
}
function removeFallback(index: number) {
  formModelPurpose.fallback_model_ids.splice(index, 1)
}
function onRoutingModeChange() {
  actionError.value = ''
  actionNotice.value = ''
}

watch(visible, async (open) => {
  if (!open) return
  tab.value = ui.settingsTab
  if (tab.value === 'mcp' && !mcpLoaded.value) void loadMcpServers()
  void loadWebTools()
  error.value = ''
  notice.value = ''
  previewText.value = ''
  testResult.value = null
  mcpDialogOpen.value = false
  mcpLoaded.value = false
  Object.keys(mcpRowResults).forEach((k) => delete mcpRowResults[k])
  intranetDialogOpen.value = false
  intranetLoaded.value = false
  intranetLoadError.value = ''
  Object.keys(intranetRowResults).forEach((k) => delete intranetRowResults[k])
  loading.value = true
  try {
    await settings.loadPresets().catch(() => [])
    const data = await settings.load(true)
    if (data) apply(data)
  } catch (e) {
    error.value = errText(e)
  } finally {
    loading.value = false
  }
})

function apply(data: any) {
  form.system_prompt = data.system_prompt || data.shared_rule || ''
  form.temperature = data.temperature ?? DEFAULTS.temperature
  form.max_output_tokens = data.max_output_tokens ?? DEFAULTS.max_output_tokens
  form.timeout_seconds = data.timeout_seconds ?? DEFAULTS.timeout_seconds
  form.sim_timeout_seconds = data.sim_timeout_seconds ?? DEFAULTS.sim_timeout_seconds
  form.max_retries = data.max_retries ?? DEFAULTS.max_retries
  form.compact_ratio = data.compact_ratio ?? DEFAULTS.compact_ratio
  form.compact_keep_messages = data.compact_keep_messages ?? DEFAULTS.compact_keep_messages
  form.max_tool_rounds = data.max_tool_rounds ?? DEFAULTS.max_tool_rounds
  form.thinking_mode = data.thinking_mode || DEFAULTS.thinking_mode
  if (!['default', 'on', 'off'].includes(form.thinking_mode)) form.thinking_mode = 'default'
  form.providers = providersFromDto(data)
  for (const prov of form.providers) {
    if (!prov.id) prov.id = newClientId('prv')
    for (const md of prov.models) {
      if (!md.id) md.id = newClientId('mdl')
    }
  }
  const validIds = new Set(modelOptions.value.map((o) => o.id))
  const byName = new Map<string, string>()
  for (const o of modelOptions.value) if (!byName.has(o.model)) byName.set(o.model, o.id)
  const purposes = data.purposes && typeof data.purposes === 'object' ? data.purposes : {}
  let defaultId: string | null = purposes.default_model_id || null
  if (!defaultId || !validIds.has(defaultId)) {
    defaultId = byName.get(String(data.model || '').trim()) || modelOptions.value[0]?.id || null
  }
  let compactId: string | null = purposes.compact_model_id || null
  if (!compactId || !validIds.has(compactId)) {
    compactId = byName.get(String(data.compact_model || '').trim()) || null
  }
  let fallbackIds: string[] = Array.isArray(purposes.fallback_model_ids)
    ? purposes.fallback_model_ids.filter((id: any) => typeof id === 'string' && validIds.has(id) && id !== defaultId)
    : []
  if (!fallbackIds.length && data.fallback_models) {
    fallbackIds = String(data.fallback_models)
      .split(/[,，;；\n]+/)
      .map((x) => x.trim())
      .filter(Boolean)
      .map((name) => byName.get(name))
      .filter((id): id is string => !!id && id !== defaultId)
  }
  formModelPurpose.default_model_id = defaultId
  formModelPurpose.compact_model_id = compactId
  formModelPurpose.fallback_model_ids = Array.from(new Set(fallbackIds)).slice(0, 5)
  const routingDto = data.routing && typeof data.routing === 'object' ? data.routing : {}
  const modeRaw = String(routingDto.routing_mode || data.routing_mode || 'single')
  formModelRouting.routing_mode = (['single', 'by_role', 'cost_first'].includes(modeRaw) ? modeRaw : 'single') as
    'single' | 'by_role' | 'cost_first'
  const routesIn = routingDto.routes && typeof routingDto.routes === 'object' ? routingDto.routes : {}
  const routes: Record<string, string> = {}
  for (const r of ROUTING_ROLES) {
    let mid = routesIn[r.key]
    if (!mid && data.role_models && data.role_models[r.key]) {
      mid = byName.get(String(data.role_models[r.key]).trim()) || ''
    }
    routes[r.key] = mid && validIds.has(mid) ? mid : ''
  }
  formModelRouting.routes = routes
  roles.value = data.roles || []
  templates.value = [...(data.templates || ['', '', '', ''])]
  defaults.value = [...(data.defaults || ['', '', '', ''])]
  fallbackPick.value = ''
  actionError.value = ''
  actionNotice.value = ''
}

async function testProviderModel(pi: number, mi: number) {
  const prov = form.providers[pi]
  const md = prov?.models?.[mi]
  if (!prov || !md) return
  error.value = ''
  md._testResult = null
  if (!prov.base_url || !md.model) {
    md._testResult = { ok: false, latency_ms: 0, model: md.model, reply: '', error: '请先填写 API 端点与模型名称，再测试连接。' }
    return
  }
  md._testing = true
  try {
    md._testResult = await settings.testConfig({
      base_url: prov.base_url,
      model: md.model,
      api_key: prov.api_key || undefined,
      provider_id: prov.id || undefined,
      skip_tls_verify: prov.skip_tls_verify,
      thinking_mode: form.thinking_mode,
    })
  } catch (e) {
    md._testResult = { ok: false, latency_ms: 0, model: md.model, reply: '', error: errText(e) }
  } finally {
    md._testing = false
  }
}

interface ResolvedModelChoice {
  option: ModelOption
  provider: ProviderRow
  model: ProviderModelRow
}

function findModelChoice(id: string | null | undefined): ResolvedModelChoice | null {
  if (!id) return null
  for (const prov of form.providers) {
    for (const md of prov.models) {
      if (md.id === id) {
        const option = modelOptions.value.find((o) => o.id === id)
        if (option) return { option, provider: prov, model: md }
      }
    }
  }
  return null
}

/** 校验当前模型配置并构造保存载荷；失败返回错误文案（不修改外部状态） */
function buildSavePayload(): { ok: boolean; msg?: string; payload?: Record<string, any>; defaultChoice?: ResolvedModelChoice } {
  const providers = form.providers
  if (!providers.length) {
    return { ok: false, msg: '请先在「模型与系统提示词」中添加至少一个模型平台与模型。' }
  }
  if (!form.system_prompt.trim()) {
    return { ok: false, msg: '公共 System Prompt 不能为空。' }
  }
  if (!(Number(form.compact_ratio) >= 0.3 && Number(form.compact_ratio) <= 0.95)) {
    return { ok: false, msg: '自动压缩触发比例需在 0.3–0.95 之间。' }
  }
  if (!(Number(form.compact_keep_messages) >= 2 && Number(form.compact_keep_messages) <= 100)) {
    return { ok: false, msg: '压缩后保留最近消息条数需在 2–100 之间。' }
  }
  if (!(Number(form.temperature) >= 0 && Number(form.temperature) <= 2)) {
    return { ok: false, msg: '温度需在 0–2 之间。' }
  }
  if (!(Number(form.max_output_tokens) >= 128 && Number(form.max_output_tokens) <= 65536)) {
    return { ok: false, msg: '最大输出 tokens 需在 128–65536 之间。' }
  }
  if (!(Number(form.timeout_seconds) >= 5 && Number(form.timeout_seconds) <= 600)) {
    return { ok: false, msg: '单次请求超时需在 5–600 秒之间。' }
  }
  if (!(Number(form.sim_timeout_seconds) >= 5 && Number(form.sim_timeout_seconds) <= 600)) {
    return { ok: false, msg: '后台调度超时需在 5–600 秒之间。' }
  }
  if (!(Number(form.max_retries) >= 0 && Number(form.max_retries) <= 5)) {
    return { ok: false, msg: '失败重试次数需在 0–5 之间。' }
  }
  if (!(Number(form.max_tool_rounds) >= 0 && Number(form.max_tool_rounds) <= 200 && Number.isInteger(Number(form.max_tool_rounds)))) {
    return { ok: false, msg: '工具调用轮次上限需在 0–200 之间的整数（0 表示不限制）。' }
  }
  const allIds = new Set<string>()
  const providerPayload: any[] = []
  let defaultChoice: ResolvedModelChoice | null = null
  const choices = new Map<string, ResolvedModelChoice>()
  for (const prov of providers) {
    const providerName = prov.name.trim() || presetNameForUrl(prov.base_url)
    if (!prov.base_url.trim()) {
      return { ok: false, msg: `请填写平台「${providerName}」的 API 端点。` }
    }
    if (!prov.has_api_key && !prov.api_key.trim()) {
      return { ok: false, msg: `请填写平台「${providerName}」的 API Key。` }
    }
    if (!prov.models.length) {
      return { ok: false, msg: `平台「${providerName}」至少添加一个模型。` }
    }
    if (!prov.id) prov.id = newClientId('prv')
    const seenNames = new Set<string>()
    const modelsPayload: any[] = []
    for (const md of prov.models) {
      const modelName = md.model.trim()
      if (!modelName) {
        return { ok: false, msg: `平台「${providerName}」存在未填写模型名称的条目。` }
      }
      if (modelName.length > 160) {
        return { ok: false, msg: '模型名称不能超过 160 个字符。' }
      }
      if (seenNames.has(modelName)) {
        return { ok: false, msg: `平台「${providerName}」中模型重复：${modelName}` }
      }
      seenNames.add(modelName)
      const ctx = Number(md.context_tokens)
      if (!md.context_tokens || !Number.isFinite(ctx) || ctx < 1024 || ctx > 10000000) {
        return { ok: false, msg: `模型「${modelName}」需要填写上下文窗口（tokens），需为 1024–10000000 之间的整数。` }
      }
      if (!md.id || allIds.has(md.id)) md.id = newClientId('mdl')
      allIds.add(md.id)
      const modelPayload = { id: md.id, model: modelName, context_tokens: Math.round(ctx) }
      modelsPayload.push(modelPayload)
      const option: ModelOption = {
        id: md.id, model: modelName, providerId: prov.id, providerName,
        label: `${providerName} · ${modelName} · ${Math.round(ctx)} tokens`, contextTokens: Math.round(ctx),
      }
      choices.set(md.id, { option, provider: prov, model: md })
    }
    providerPayloadEntry(providerPayload, prov, providerName, modelsPayload)
  }
  function providerPayloadEntry(out: any[], prov: ProviderRow, providerName: string, modelsPayload: any[]) {
    out.push({
      id: prov.id,
      name: providerName,
      preset_id: prov.preset_id || null,
      base_url: prov.base_url.trim(),
      api_key: prov.api_key || undefined,
      skip_tls_verify: !!prov.skip_tls_verify,
      models: modelsPayload,
    })
  }
  const defaultId = formModelPurpose.default_model_id
  if (!defaultId || !choices.has(defaultId)) {
    return { ok: false, msg: '请在「模型用途」中选择默认模型（默认模型必须来自已配置的平台模型）。' }
  }
  defaultChoice = choices.get(defaultId) || null
  const compactId = formModelPurpose.compact_model_id
  if (compactId && !choices.has(compactId)) {
    return { ok: false, msg: '摘要/压缩模型不存在于已配置的模型列表中，请重新选择。' }
  }
  const fallbackChoicesResolved: ResolvedModelChoice[] = []
  for (const fid of formModelPurpose.fallback_model_ids) {
    if (fid === defaultId) continue
    const hit = choices.get(fid)
    if (!hit) {
      return { ok: false, msg: '备用模型不存在于已配置的模型列表中，请重新选择。' }
    }
    fallbackChoicesResolved.push(hit)
  }
  if (fallbackChoicesResolved.length > 5) {
    return { ok: false, msg: '备用模型最多 5 个。' }
  }
  const routeIds: Record<string, string> = {}
  const roleModelsNames: Record<string, string> = {}
  for (const r of ROUTING_ROLES) {
    const rid = formModelRouting.routes[r.key] || ''
    if (!rid) continue
    const hit = choices.get(rid)
    if (!hit) {
      return { ok: false, msg: `场景「${r.label}」选择的模型不存在于已配置的模型列表中，请重新选择。` }
    }
    routeIds[r.key] = rid
    roleModelsNames[r.key] = hit.model.model.trim()
  }
  const compactChoice = compactId ? choices.get(compactId) || null : null
  if (!defaultChoice) {
    return { ok: false, msg: '请在「模型用途」中选择默认模型。' }
  }
  const payload: Record<string, any> = {
    base_url: defaultChoice.provider.base_url.trim(),
    model: defaultChoice.model.model.trim(),
    system_prompt: form.system_prompt,
    context_tokens: Math.round(Number(defaultChoice.model.context_tokens)),
    temperature: Number(form.temperature),
    max_output_tokens: Math.round(Number(form.max_output_tokens)),
    timeout_seconds: Number(form.timeout_seconds),
    sim_timeout_seconds: Number(form.sim_timeout_seconds),
    max_retries: Math.round(Number(form.max_retries)),
    compact_ratio: Number(form.compact_ratio),
    compact_keep_messages: Math.round(Number(form.compact_keep_messages)),
    thinking_mode: form.thinking_mode,
    max_tool_rounds: Math.round(Number(form.max_tool_rounds ?? 0)),
    compact_model: compactChoice ? compactChoice.model.model.trim() : null,
    fallback_models: fallbackChoicesResolved.length
      ? fallbackChoicesResolved.map((t) => t.model.model.trim()).join(', ')
      : null,
    routing_mode: formModelRouting.routing_mode || 'single',
    role_models: roleModelsNames,
    providers: providerPayload,
    purposes: {
      default_model_id: defaultId,
      compact_model_id: compactId || null,
      fallback_model_ids: fallbackChoicesResolved.map((t) => t.option.id),
    },
    routing: { routing_mode: formModelRouting.routing_mode || 'single', routes: routeIds },
  }
  return { ok: true, payload, defaultChoice }
}

async function saveConfig() {
  error.value = ''
  const built = buildSavePayload()
  if (!built.ok || !built.payload) {
    error.value = built.msg || '配置校验失败。'
    return
  }
  saving.value = true
  try {
    const res = await settings.saveConfig(built.payload as any)
    if (res) apply(res)
    ui.markSettingsSaved()
    ElMessage.success('Agent 配置已保存')
    emit('saved')
    visible.value = false
  } catch (e) {
    error.value = errText(e)
  } finally {
    saving.value = false
  }
}

async function savePurposes() {
  actionError.value = ''
  actionNotice.value = ''
  const built = buildSavePayload()
  if (!built.ok || !built.payload) {
    actionError.value = built.msg || '模型用途校验失败。'
    return
  }
  savingPurposes.value = true
  try {
    const res = await settings.saveConfig(built.payload as any)
    if (res) apply(res)
    ui.markSettingsSaved()
    actionNotice.value = '模型用途已保存'
    ElMessage.success('模型用途已保存')
    emit('saved')
  } catch (e) {
    actionError.value = errText(e)
  } finally {
    savingPurposes.value = false
  }
}

async function saveRouting() {
  actionError.value = ''
  actionNotice.value = ''
  const built = buildSavePayload()
  if (!built.ok || !built.payload) {
    actionError.value = built.msg || '多模型路由校验失败。'
    return
  }
  savingRouting.value = true
  try {
    const res = await settings.saveConfig(built.payload as any)
    if (res) apply(res)
    ui.markSettingsSaved()
    actionNotice.value = '多模型路由已保存'
    ElMessage.success('多模型路由已保存')
    emit('saved')
  } catch (e) {
    actionError.value = errText(e)
  } finally {
    savingRouting.value = false
  }
}

function close() {
  visible.value = false
}

async function confirmResetRole() {
  try {
    await ElMessageBox.confirm('恢复当前场景的默认模板会覆盖尚未保存的修改，确定继续？', '恢复默认模板', {
      type: 'warning',
      confirmButtonText: '恢复',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await resetRole()
}

async function saveTemplate() {
  if (!templates.value[selectedRole.value]?.trim()) {
    notice.value = '场景模板不能为空'
    return
  }
  try {
    const res = await settings.saveTemplate(selectedRole.value, templates.value[selectedRole.value])
    templates.value = [...res.templates]
    notice.value = '已保存当前场景模板'
    ElMessage.success('场景模板已保存')
  } catch (e) {
    notice.value = errText(e)
  }
}

async function resetRole() {
  try {
    const res = await settings.resetRole(selectedRole.value)
    templates.value = [...res.templates]
    defaults.value = [...res.defaults]
    notice.value = '已恢复当前场景默认模板'
  } catch (e) {
    notice.value = errText(e)
  }
}

async function doPreview() {
  try {
    const res = await settings.preview(selectedRole.value, templates.value[selectedRole.value], form.system_prompt)
    previewText.value = res.preview
  } catch (e) {
    notice.value = errText(e)
  }
}

/* ---------- 网络搜索工具状态（只读） ---------- */
const webTools = ref<WebToolsStatus | null>(null)
const WEB_TOOLS_DEFAULT_TOOLS = ['web_search', 'web_fetch']
const WEB_TOOLS_MESSAGE = '未配置搜索引擎：请设置环境变量 ORBIT_SEARCH_PROVIDER（searxng / tavily / brave）、ORBIT_SEARCH_API_KEY，SearXNG 还需 ORBIT_SEARCH_BASE_URL 后重启服务'
const WEB_TOOLS_PROVIDER_LABELS: Record<string, string> = { searxng: 'SearXNG', tavily: 'Tavily', brave: 'Brave' }

function webToolsProviderLabel(provider: string): string {
  const key = String(provider ?? '').trim().toLowerCase()
  if (!key) return ''
  return WEB_TOOLS_PROVIDER_LABELS[key] || String(provider).trim()
}

function normalizeWebTools(raw: any): WebToolsStatus | null {
  if (!raw || typeof raw !== 'object' || typeof raw.enabled !== 'boolean') return null
  const tools = Array.isArray(raw.tools) ? raw.tools.map((t: any) => String(t ?? '').trim()).filter(Boolean) : []
  const intranetSitesRaw = Array.isArray(raw.intranet_sites)
    ? raw.intranet_sites
        .filter((x: any) => x && typeof x === 'object')
        .map((x: any) => ({
          id: x.id,
          name: String(x.name ?? ''),
          base_url: String(x.base_url ?? ''),
          kind: x.kind == null ? undefined : String(x.kind),
          auth_type: x.auth_type == null ? undefined : String(x.auth_type),
        }))
    : undefined
  return {
    enabled: raw.enabled,
    provider: String(raw.provider ?? '').trim(),
    tools,
    message: raw.message == null ? '' : String(raw.message),
    ...(intranetSitesRaw ? { intranet_sites: intranetSitesRaw } : {}),
  }
}

/** 内网站点数量：优先取 /me/web-tools 的 intranet_sites，缺省时回退到已加载的内网站点列表 */
const webToolsIntranetCount = computed(() => {
  const list = webTools.value?.intranet_sites
  if (list) return list.length
  if (intranetLoaded.value) return intranetSites.value.length
  return 0
})

const webToolsBadge = computed(() => {
  const w = webTools.value
  if (!w) return ''
  if (!w.enabled) return '未启用'
  const label = webToolsProviderLabel(w.provider)
  if (!label) return '已启用'
  return '已启用 · ' + label
})

const webToolsToolsText = computed(() => {
  const tools = webTools.value?.tools?.length ? webTools.value.tools : WEB_TOOLS_DEFAULT_TOOLS
  return tools.map((t) => '`' + t + '`').join('、')
})

const webToolsMessage = computed(() => {
  const msg = (webTools.value?.message || '').trim()
  return msg || WEB_TOOLS_MESSAGE
})

/** 加载网络搜索状态；旧后端无 /me/web-tools 接口或请求失败时静默隐藏该区块 */
async function loadWebTools() {
  try {
    const res = await getWebTools()
    // 请求期间弹窗已关闭 / 重开时丢弃过期结果
    if (!visible.value) return
    webTools.value = normalizeWebTools(res)
  } catch {
    webTools.value = null
  }
}

/* ---------- MCP 服务器管理 ---------- */
const mcpServers = ref<MCPServer[]>([])
const mcpLoading = ref(false)
const mcpLoaded = ref(false)
const mcpBusyId = ref<number | string | null>(null)
const mcpTestingId = ref<number | string | null>(null)
const mcpRowResults = reactive<Record<string, MCPTestResult>>({})
const mcpDialogOpen = ref(false)
const mcpEditingId = ref<number | string | null>(null)
const mcpProbing = ref(false)
const mcpSaving = ref(false)
const mcpDialogError = ref('')
const mcpDialogResult = ref<MCPTestResult | null>(null)
let mcpPairUid = 0
interface McpPairEdit { uid: number; name: string; value: string; existing: boolean }
const mcpForm = reactive({
  name: '',
  transport: 'http' as MCPTransport,
  url: '',
  command: '',
  argsText: '',
  headers: [] as McpPairEdit[],
  env: [] as McpPairEdit[],
  enabled: true,
  timeout_seconds: 30,
})

function normalizeMcpTransport(value: any): MCPTransport {
  return value === 'sse' || value === 'stdio' ? value : 'http'
}

function mcpTransportLabel(transport: any): string {
  const t = normalizeMcpTransport(transport)
  return t === 'stdio' ? 'stdio' : t === 'sse' ? 'SSE' : 'HTTP'
}

function isMcpStdio(srv: MCPServer): boolean {
  return normalizeMcpTransport(srv.transport) === 'stdio'
}

/** stdio 列表摘要：命令 + 参数 */
function mcpCommandSummary(srv: MCPServer): string {
  const command = String(srv.command ?? '').trim()
  const args = (srv.args || []).map((a) => String(a ?? '')).filter((a) => a.length > 0)
  return [command, ...args].join(' ').trim()
}

function switchTab(next: 'config' | 'purposes' | 'routing' | 'prompts' | 'mcp' | 'usage') {
  tab.value = next
  if (next === 'routing') {
    tab.value = 'routing'
  }
  if (next === 'mcp') {
    ui.settingsTab = 'mcp'
    if (!mcpLoaded.value) void loadMcpServers()
    if (!intranetLoaded.value) void loadIntranetSites()
  }
  if (next === 'usage' && !usage.value) void loadUsage()
}

/* ---------- 我的用量 ---------- */

const usage = ref<UsageAggregate | null>(null)
const usageLoading = ref(false)
const usageError = ref('')
const usageRange = ref('7d')
const usageGroupBy = ref('model')
let usageSeq = 0

function fmtUsageCost(v: number | null | undefined): string {
  const n = Number(v || 0)
  if (!Number.isFinite(n)) return '0.00'
  return n >= 1 ? n.toFixed(2) : n.toFixed(4)
}

function usageGroupLabel(dim: string): string {
  if (dim === 'model') return '模型'
  if (dim === 'scope_type') return '链路'
  if (dim === 'kind') return '用途'
  return '分组'
}

function usageGroupValue(g: any, dim: string): string {
  if (dim === 'scope_type') {
    const labels: Record<string, string> = {
      coordinator: '协调者', director: '模型训练专家', draft: '项目对话',
      experiment_agent: '执行者', subagent: '子 Agent', compaction: '上下文压缩',
    }
    const k = String(g.scope_type ?? '')
    return labels[k] || k || '—'
  }
  if (dim === 'kind') {
    const labels: Record<string, string> = { chat: '对话', compaction: '压缩', plan: '规划', dispatch: '派发', report: '回报' }
    const k = String(g.kind ?? '')
    return labels[k] || k || '—'
  }
  const v = g[dim]
  return v === null || v === undefined || v === '' ? '（空）' : String(v)
}

async function loadUsage() {
  const seq = ++usageSeq
  usageLoading.value = true
  usageError.value = ''
  try {
    const now = Date.now()
    const since = usageRange.value === '24h' ? new Date(now - 24 * 3600 * 1000).toISOString()
      : usageRange.value === '7d' ? new Date(now - 7 * 24 * 3600 * 1000).toISOString()
      : usageRange.value === '30d' ? new Date(now - 30 * 24 * 3600 * 1000).toISOString() : ''
    const res = await getMeUsage({
      since: since || undefined,
      group_by: usageGroupBy.value || undefined,
    })
    if (seq !== usageSeq) return
    usage.value = res
  } catch (e) {
    if (seq !== usageSeq) return
    usageError.value = errText(e)
  } finally {
    if (seq === usageSeq) usageLoading.value = false
  }
}
function normalizeMcpServers(res: any): MCPServer[] {
  const list = Array.isArray(res) ? res : Array.isArray(res?.servers) ? res.servers : []
  return list.map((s: any) => ({
    id: s.id,
    name: String(s.name ?? ''),
    transport: normalizeMcpTransport(s.transport),
    url: String(s.url ?? ''),
    command: s.command == null ? null : String(s.command),
    args: Array.isArray(s.args) ? s.args.map(String) : null,
    enabled: s.enabled !== false,
    timeout_seconds: Number(s.timeout_seconds ?? 30),
    header_names: Array.isArray(s.header_names) ? s.header_names.map(String) : [],
    env_names: Array.isArray(s.env_names) ? s.env_names.map(String) : [],
    created_at: s.created_at ?? null,
  }))
}

async function loadMcpServers() {
  mcpLoading.value = true
  try {
    mcpServers.value = normalizeMcpServers(await listMcpServers())
    mcpLoaded.value = true
  } catch (e) {
    ElMessage.error(`加载 MCP 服务器失败：${errText(e)}`)
  } finally {
    mcpLoading.value = false
  }
}

function truncate(text: string, max = 80) {
  const t = String(text ?? '').replace(/\s+/g, ' ').trim()
  return t.length > max ? t.slice(0, max - 1) + '…' : t
}

function addMcpHeader() {
  mcpForm.headers.push({ uid: ++mcpPairUid, name: '', value: '', existing: false })
}

function removeMcpHeader(index: number) {
  mcpForm.headers.splice(index, 1)
}

function addMcpEnv() {
  mcpForm.env.push({ uid: ++mcpPairUid, name: '', value: '', existing: false })
}

function removeMcpEnv(index: number) {
  mcpForm.env.splice(index, 1)
}

function openMcpDialog(srv: MCPServer | null) {
  mcpDialogError.value = ''
  mcpDialogResult.value = null
  mcpProbing.value = false
  mcpSaving.value = false
  mcpForm.headers = []
  mcpForm.env = []
  if (srv) {
    mcpEditingId.value = srv.id
    mcpForm.transport = normalizeMcpTransport(srv.transport)
    mcpForm.name = srv.name
    mcpForm.url = srv.url || ''
    mcpForm.command = String(srv.command ?? '')
    mcpForm.argsText = (srv.args || []).join('\n')
    mcpForm.enabled = srv.enabled !== false
    mcpForm.timeout_seconds = Number(srv.timeout_seconds ?? 30)
    for (const hn of srv.header_names || []) {
      mcpForm.headers.push({ uid: ++mcpPairUid, name: hn, value: '', existing: true })
    }
    for (const en of srv.env_names || []) {
      mcpForm.env.push({ uid: ++mcpPairUid, name: en, value: '', existing: true })
    }
  } else {
    mcpEditingId.value = null
    mcpForm.transport = 'http'
    mcpForm.name = ''
    mcpForm.url = ''
    mcpForm.command = ''
    mcpForm.argsText = ''
    mcpForm.enabled = true
    mcpForm.timeout_seconds = 30
  }
  mcpDialogOpen.value = true
}

function validateMcpForm(): string {
  if (!mcpForm.name.trim()) return '请填写 MCP 服务器名称。'
  if (mcpForm.transport === 'stdio') {
    if (!mcpForm.command.trim()) return '请填写 stdio 命令（可执行文件名或路径）。'
  } else {
    const url = mcpForm.url.trim()
    if (!url) return '请填写 MCP 服务器 URL。'
    if (!/^https?:\/\//i.test(url)) return 'MCP 服务器 URL 需以 http:// 或 https:// 开头。'
  }
  const timeout = Number(mcpForm.timeout_seconds)
  if (!Number.isFinite(timeout) || timeout < 5 || timeout > 120) return '超时时间需在 5–120 秒之间。'
  return ''
}
/** 参数 textarea：一行一个参数，忽略空行 */
function parseMcpArgs(text: string): string[] {
  return String(text ?? '')
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0)
}

interface McpSecretPairMessages {
  existingName: string
  newName: string
  newValue: (name: string) => string
  renamed: string
}

function mcpSecretPairMessages(label: 'Header' | '环境变量'): McpSecretPairMessages {
  if (label === 'Header') {
    return {
      existingName: '已有 Header 名称不能为空；如需删除请点击「移除」。',
      newName: '存在未填写名称的 Header，请补全名称或移除该行。',
      newValue: (name) => `Header「${name}」缺少值。`,
      renamed: 'Header 名称已修改，请填写对应的新值。',
    }
  }
  return {
    existingName: '已有环境变量名称不能为空；如需删除请点击「移除」。',
    newName: '存在未填写名称的环境变量，请补全名称或移除该行。',
    newValue: (name) => `环境变量「${name}」缺少值。`,
    renamed: '环境变量名称已修改，请填写对应的新值。',
  }
}

interface McpSecretPairsResult {
  /** 需要发送的数组；undefined 表示省略该字段以保留后端原值 */
  rows?: { name: string; value: string }[]
  error?: string
}

/**
 * 组装 headers / env 名值对（两者规则一致）。
 * - 新增：始终发送完整数组（可为空）。
 * - 编辑：已有项只显示名称，值留空且名称未变视作「不修改」；若全部原有项均未修改且无新增，
 *   则省略该字段（后端保留原值）；有新增/覆盖/移除/改名时发送完整数组
 *   （未填值的保留项发送空串，由后端视作保留原值）；全部移除且无新增时发送 [] 清空。
 */
function buildMcpSecretPairs(
  rows: McpPairEdit[],
  original: string[],
  isEdit: boolean,
  label: 'Header' | '环境变量',
): McpSecretPairsResult {
  const msgs = mcpSecretPairMessages(label)
  const list: { name: string; value: string }[] = []
  let changed = false
  for (const row of rows) {
    const name = row.name.trim()
    const value = row.value
    if (row.existing) {
      if (!name) return { error: msgs.existingName }
      if (value) {
        list.push({ name, value })
        changed = true
      } else {
        list.push({ name, value: '' })
      }
    } else {
      if (!name && !value) continue
      if (!name) return { error: msgs.newName }
      if (!value) return { error: msgs.newValue(name) }
      list.push({ name, value })
      changed = true
    }
  }
  const existingList = rows.filter((h) => h.existing)
  const renamed = existingList.some((h) => !original.includes(h.name.trim()))
  if (renamed) {
    if (existingList.some((h) => !h.value)) return { error: msgs.renamed }
    changed = true
  }
  const presentNames = new Set(existingList.map((h) => h.name.trim()))
  const removed = original.some((n) => !presentNames.has(n))
  if (!isEdit || changed || removed) return { rows: list }
  return {}
}

/**
 * 按当前传输方式组装请求体：
 * - http / sse：带 url（+ headers），不带 command / args / env。
 * - stdio：带 command / args（+ env），不带 url / headers。
 */
function buildMcpPayload(): { payload?: MCPServerPayload; error?: string } {
  const transport = normalizeMcpTransport(mcpForm.transport)
  const isEdit = mcpEditingId.value !== null
  const editingSrv = mcpServers.value.find((s) => s.id === mcpEditingId.value)
  const payload: MCPServerPayload = {
    name: mcpForm.name.trim(),
    transport,
    enabled: !!mcpForm.enabled,
    timeout_seconds: Math.round(Number(mcpForm.timeout_seconds)),
  }
  if (transport === 'stdio') {
    payload.command = mcpForm.command.trim()
    payload.args = parseMcpArgs(mcpForm.argsText)
    const envResult = buildMcpSecretPairs(mcpForm.env, editingSrv?.env_names || [], isEdit, '环境变量')
    if (envResult.error) return { error: envResult.error }
    if (envResult.rows) payload.env = envResult.rows
  } else {
    payload.url = mcpForm.url.trim()
    const headersResult = buildMcpSecretPairs(mcpForm.headers, editingSrv?.header_names || [], isEdit, 'Header')
    if (headersResult.error) return { error: headersResult.error }
    if (headersResult.rows) payload.headers = headersResult.rows
  }
  return { payload }
}

function mcpPayloadErrorFallback(): string {
  return mcpForm.transport === 'stdio' ? '请检查环境变量配置。' : '请检查 Header 配置。'
}

async function probeMcp() {
  mcpDialogError.value = ''
  mcpDialogResult.value = null
  const msg = validateMcpForm()
  if (msg) {
    mcpDialogError.value = msg
    return
  }
  const { payload, error: perr } = buildMcpPayload()
  if (!payload) {
    mcpDialogError.value = perr || mcpPayloadErrorFallback()
    return
  }
  mcpProbing.value = true
  try {
    mcpDialogResult.value = await probeMcpServer(payload)
  } catch (e) {
    mcpDialogError.value = errText(e)
  } finally {
    mcpProbing.value = false
  }
}

async function saveMcp() {
  mcpDialogError.value = ''
  const msg = validateMcpForm()
  if (msg) {
    mcpDialogError.value = msg
    return
  }
  const { payload, error: perr } = buildMcpPayload()
  if (!payload) {
    mcpDialogError.value = perr || mcpPayloadErrorFallback()
    return
  }
  mcpSaving.value = true
  try {
    if (mcpEditingId.value === null) {
      await createMcpServer(payload)
      ElMessage.success('MCP 服务器已添加')
    } else {
      await updateMcpServer(mcpEditingId.value, payload)
      ElMessage.success('MCP 服务器已更新')
    }
    mcpDialogOpen.value = false
    await loadMcpServers()
  } catch (e) {
    mcpDialogError.value = errText(e)
  } finally {
    mcpSaving.value = false
  }
}

async function testMcpRow(srv: MCPServer) {
  mcpTestingId.value = srv.id
  delete mcpRowResults[srv.id]
  try {
    mcpRowResults[srv.id] = await testMcpServer(srv.id)
  } catch (e) {
    mcpRowResults[srv.id] = { ok: false, message: errText(e), tools: [] }
  } finally {
    mcpTestingId.value = null
  }
}

function buildMcpTogglePayload(srv: MCPServer, enabled: boolean): MCPServerPayload {
  const transport = normalizeMcpTransport(srv.transport)
  if (transport === 'stdio') {
    return {
      name: srv.name,
      transport,
      command: String(srv.command ?? ''),
      args: Array.isArray(srv.args) ? srv.args.map(String) : [],
      enabled,
      timeout_seconds: srv.timeout_seconds,
    }
  }
  return {
    name: srv.name,
    url: srv.url,
    transport,
    enabled,
    timeout_seconds: srv.timeout_seconds,
  }
}

async function toggleMcp(srv: MCPServer, enabled: boolean) {
  const prev = srv.enabled
  mcpBusyId.value = srv.id
  srv.enabled = enabled
  try {
    await updateMcpServer(srv.id, buildMcpTogglePayload(srv, enabled))
    ElMessage.success(enabled ? 'MCP 服务器已启用' : 'MCP 服务器已停用')
    await loadMcpServers()
  } catch (e) {
    srv.enabled = prev
    ElMessage.error(`切换启用状态失败：${errText(e)}`)
  } finally {
    mcpBusyId.value = null
  }
}

async function confirmDeleteMcp(srv: MCPServer) {
  try {
    await ElMessageBox.confirm(`确定删除 MCP 服务器「${srv.name}」？其已保存的凭据（请求头/环境变量）也会一并删除，且无法恢复。`, '删除 MCP 服务器', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  mcpBusyId.value = srv.id
  try {
    await deleteMcpServer(srv.id)
    delete mcpRowResults[srv.id]
    ElMessage.success('MCP 服务器已删除')
    await loadMcpServers()
  } catch (e) {
    ElMessage.error(`删除失败：${errText(e)}`)
  } finally {
    mcpBusyId.value = null
  }
}

/* ---------- 内网站点管理（内网 Wiki / 网页搜索源） ---------- */
const INTRANET_KIND_LABELS: Record<IntranetSiteKind, string> = { mediawiki: 'MediaWiki', web: '网页' }
const INTRANET_AUTH_LABELS: Record<IntranetSiteAuthType, string> = {
  none: '无需鉴权',
  header: 'Header',
  cookie: 'Cookie',
  basic: '账号密码',
}
const INTRANET_BASIC_USER = 'user'
const INTRANET_BASIC_PASSWORD = 'password'

const intranetSites = ref<IntranetSite[]>([])
const intranetLoading = ref(false)
const intranetLoaded = ref(false)
const intranetLoadError = ref('')
const intranetBusyId = ref<number | string | null>(null)
const intranetTestingId = ref<number | string | null>(null)
const intranetRowResults = reactive<Record<string, IntranetSiteTestResult>>({})
const intranetDialogOpen = ref(false)
const intranetEditingId = ref<number | string | null>(null)
const intranetEditingAuth = ref<IntranetSiteAuthType>('none')
const intranetProbing = ref(false)
const intranetSaving = ref(false)
const intranetDialogError = ref('')
const intranetDialogResult = ref<IntranetSiteTestResult | null>(null)
const intranetForm = reactive({
  name: '',
  base_url: '',
  kind: 'mediawiki' as IntranetSiteKind,
  auth_type: 'none' as IntranetSiteAuthType,
  /** header / cookie 类型的凭据名值对 */
  headerRows: [] as McpPairEdit[],
  cookieRows: [] as McpPairEdit[],
  /** basic 类型：提交为 headers 中的 user / password 两项 */
  basicUser: '',
  basicPassword: '',
})

function normalizeIntranetKind(value: any): IntranetSiteKind {
  return String(value ?? '').trim().toLowerCase() === 'web' ? 'web' : 'mediawiki'
}

function normalizeIntranetAuthType(value: any): IntranetSiteAuthType {
  const v = String(value ?? '').trim().toLowerCase()
  return v === 'header' || v === 'cookie' || v === 'basic' ? v : 'none'
}

function intranetKindLabel(kind: any): string {
  return INTRANET_KIND_LABELS[normalizeIntranetKind(kind)]
}

function intranetAuthLabel(authType: any): string {
  return INTRANET_AUTH_LABELS[normalizeIntranetAuthType(authType)]
}

function normalizeIntranetSites(res: any): IntranetSite[] {
  const list = Array.isArray(res) ? res : Array.isArray(res?.sites) ? res.sites : []
  return list
    .filter((s: any) => s && typeof s === 'object')
    .map((s: any) => ({
      id: s.id,
      name: String(s.name ?? ''),
      base_url: String(s.base_url ?? ''),
      kind: normalizeIntranetKind(s.kind),
      auth_type: normalizeIntranetAuthType(s.auth_type),
      header_names: Array.isArray(s.header_names) ? s.header_names.map((n: any) => String(n ?? '')).filter(Boolean) : [],
      enabled: s.enabled !== false,
      created_at: s.created_at ?? null,
    }))
}

/** 列表中的鉴权摘要：只显示类型与凭据名称，不显示任何值 */
function intranetAuthSummary(site: IntranetSite): string {
  const t = normalizeIntranetAuthType(site.auth_type)
  if (t === 'none') return '无需鉴权'
  const names = (site.header_names || []).filter(Boolean)
  return names.length ? INTRANET_AUTH_LABELS[t] + '：' + names.join('、') : INTRANET_AUTH_LABELS[t]
}

async function loadIntranetSites() {
  intranetLoading.value = true
  intranetLoadError.value = ''
  try {
    intranetSites.value = normalizeIntranetSites(await listIntranetSites())
    intranetLoaded.value = true
  } catch (e: any) {
    // 旧后端没有 /me/intranet-sites 接口（404 等）时静默降级为空列表
    const status = Number(e?.status)
    if (status === 404 || status === 405 || status === 501) {
      intranetSites.value = []
      intranetLoaded.value = true
      return
    }
    if (visible.value) intranetLoadError.value = errText(e)
  } finally {
    intranetLoading.value = false
  }
}

function intranetValuePlaceholder(row: McpPairEdit): string {
  return row.existing ? '留空表示不修改（已有值不显示）' : '凭据值（只保存不显示）'
}

const intranetBasicUserPlaceholder = computed(() => {
  const has = intranetEditingAuth.value === 'basic' && (intranetEditingSite()?.header_names || []).includes(INTRANET_BASIC_USER)
  return has ? '留空表示不修改（已有用户名不显示）' : '用户名（只保存不显示）'
})

const intranetBasicPasswordPlaceholder = computed(() => {
  const has = intranetEditingAuth.value === 'basic' && (intranetEditingSite()?.header_names || []).includes(INTRANET_BASIC_PASSWORD)
  return has ? '留空表示保持原值不变' : '密码（只保存不显示）'
})

function intranetEditingSite(): IntranetSite | undefined {
  if (intranetEditingId.value === null) return undefined
  return intranetSites.value.find((s) => s.id === intranetEditingId.value)
}
function addIntranetPair(kind: 'header' | 'cookie') {
  const rows = kind === 'header' ? intranetForm.headerRows : intranetForm.cookieRows
  rows.push({ uid: ++mcpPairUid, name: '', value: '', existing: false })
}

function removeIntranetPair(kind: 'header' | 'cookie', index: number) {
  const rows = kind === 'header' ? intranetForm.headerRows : intranetForm.cookieRows
  rows.splice(index, 1)
}

/** 切换到 header / cookie 时若尚无输入行，补一条默认凭据行（header 默认 Authorization，cookie 默认 Cookie） */
watch(
  () => intranetForm.auth_type,
  (next) => {
    if (next === 'header' && !intranetForm.headerRows.length) {
      intranetForm.headerRows.push({ uid: ++mcpPairUid, name: 'Authorization', value: '', existing: false })
    } else if (next === 'cookie' && !intranetForm.cookieRows.length) {
      intranetForm.cookieRows.push({ uid: ++mcpPairUid, name: 'Cookie', value: '', existing: false })
    }
  },
)

function onIntranetAuthTypeChange() {
  intranetForm.headerRows = []
  intranetForm.cookieRows = []
  intranetForm.basicUser = ''
  intranetForm.basicPassword = ''
  intranetDialogResult.value = null
  intranetDialogError.value = ''
}

function openIntranetDialog(site: IntranetSite | null) {
  intranetDialogError.value = ''
  intranetDialogResult.value = null
  intranetProbing.value = false
  intranetSaving.value = false
  intranetForm.headerRows = []
  intranetForm.cookieRows = []
  intranetForm.basicUser = ''
  intranetForm.basicPassword = ''
  if (site) {
    const auth = normalizeIntranetAuthType(site.auth_type)
    intranetEditingId.value = site.id
    intranetEditingAuth.value = auth
    intranetForm.name = site.name
    intranetForm.base_url = site.base_url || ''
    intranetForm.kind = normalizeIntranetKind(site.kind)
    intranetForm.auth_type = auth
    const names = (site.header_names || []).filter(Boolean)
    if (auth === 'header') {
      for (const n of names) intranetForm.headerRows.push({ uid: ++mcpPairUid, name: n, value: '', existing: true })
      if (!intranetForm.headerRows.length) intranetForm.headerRows.push({ uid: ++mcpPairUid, name: 'Authorization', value: '', existing: false })
    } else if (auth === 'cookie') {
      for (const n of names) intranetForm.cookieRows.push({ uid: ++mcpPairUid, name: n, value: '', existing: true })
      if (!intranetForm.cookieRows.length) intranetForm.cookieRows.push({ uid: ++mcpPairUid, name: 'Cookie', value: '', existing: false })
    }
  } else {
    intranetEditingId.value = null
    intranetEditingAuth.value = 'none'
    intranetForm.name = ''
    intranetForm.base_url = ''
    intranetForm.kind = 'mediawiki'
    intranetForm.auth_type = 'none'
  }
  intranetDialogOpen.value = true
}

function validateIntranetForm(): string {
  if (!intranetForm.name.trim()) return '请填写内网站点名称。'
  const url = intranetForm.base_url.trim()
  if (!url) return '请填写内网站点地址 Base URL。'
  if (!/^https?:\/\//i.test(url)) return '内网站点地址需以 http:// 或 https:// 开头。'
  return ''
}

interface IntranetPairsResult {
  /** 需要发送的 headers 数组；undefined 表示省略该字段以保留后端原值 */
  rows?: { name: string; value: string }[]
  error?: string
}

/** header / cookie 名值对的校验提示 */
function intranetHttpPairMessages(label: 'Header' | 'Cookie'): McpSecretPairMessages {
  return {
    existingName: '已有 ' + label + ' 名称不能为空；如需删除请点击「移除」。',
    newName: '存在未填写名称的 ' + label + '，请补全名称或移除该行。',
    newValue: (name) => label + '「' + name + '」缺少值。',
    renamed: label + ' 名称已修改，请填写对应的新值。',
  }
}

/**
 * 组装 header / cookie 名值对，规则与 MCP headers 契约一致：
 * - 新增：始终发送完整数组。
 * - 编辑：已有项只显示名称，值留空且名称未变视作「不修改」；全部未修改且无新增时省略该字段（后端保留原值）；
 *   有覆盖 / 新增 / 移除 / 改名时发送完整数组（未填值的保留项 value 为空串，由后端保留旧值）；全部移除发送 [] 清空。
 */
function buildIntranetHttpPairs(
  rows: McpPairEdit[],
  original: string[],
  isEdit: boolean,
  label: 'Header' | 'Cookie',
): IntranetPairsResult {
  const msgs = intranetHttpPairMessages(label)
  const list: { name: string; value: string }[] = []
  let changed = false
  for (const row of rows) {
    const name = row.name.trim()
    const value = row.value
    if (row.existing) {
      if (!name) return { error: msgs.existingName }
      if (value) {
        list.push({ name, value })
        changed = true
      } else {
        list.push({ name, value: '' })
      }
    } else {
      if (!name && !value) continue
      if (!name) return { error: msgs.newName }
      if (!value) return { error: msgs.newValue(name) }
      list.push({ name, value })
      changed = true
    }
  }
  const existingList = rows.filter((h) => h.existing)
  const renamed = existingList.some((h) => !original.includes(h.name.trim()))
  if (renamed) {
    if (existingList.some((h) => !h.value)) return { error: msgs.renamed }
    changed = true
  }
  const presentNames = new Set(existingList.map((h) => h.name.trim()))
  const removed = original.some((n) => !presentNames.has(n))
  if (!isEdit || changed || removed) return { rows: list }
  return {}
}
/**
 * basic 类型：用户名与密码分别提交为 name=user / name=password 两项。
 * - 新增：用户名与密码均必填。
 * - 编辑（打开时原鉴权方式也是 basic）：旧项存在时留空表示保留旧值；不存在则必须填写。
 *   两项均留空则省略 headers；只填写一项时另一旧项发送空串，由后端保留旧值。
 */
function buildIntranetBasicPairs(original: string[]): IntranetPairsResult {
  const isEdit = intranetEditingId.value !== null
  const user = intranetForm.basicUser.trim()
  const password = intranetForm.basicPassword
  if (!isEdit) {
    if (!user) return { error: '请填写账号（用户名）。' }
    if (!password) return { error: '请填写密码。' }
    return {
      rows: [
        { name: INTRANET_BASIC_USER, value: user },
        { name: INTRANET_BASIC_PASSWORD, value: password },
      ],
    }
  }
  const keepUser = original.includes(INTRANET_BASIC_USER)
  const keepPassword = original.includes(INTRANET_BASIC_PASSWORD)
  if (!user && !keepUser) return { error: '请填写账号（用户名）。' }
  if (!password && !keepPassword) return { error: '请填写密码。' }
  if (!user && !password) return {}
  const list: { name: string; value: string }[] = []
  if (keepUser || user) list.push({ name: INTRANET_BASIC_USER, value: user })
  if (keepPassword || password) list.push({ name: INTRANET_BASIC_PASSWORD, value: password })
  return { rows: list }
}

/**
 * 组装内网站点请求体：
 * - none：不发送 headers。
 * - header / cookie：按名值对规则组装 headers。
 * - basic：提交 user / password 两项。
 */
function buildIntranetPayload(): { payload?: IntranetSitePayload; error?: string } {
  const auth = normalizeIntranetAuthType(intranetForm.auth_type)
  const isEdit = intranetEditingId.value !== null
  const editingSite = intranetEditingSite()
  const originalNames =
    editingSite && intranetEditingAuth.value === auth ? (editingSite.header_names || []).filter(Boolean) : []
  const payload: IntranetSitePayload = {
    name: intranetForm.name.trim(),
    base_url: intranetForm.base_url.trim(),
    kind: normalizeIntranetKind(intranetForm.kind),
    auth_type: auth,
  }
  if (auth === 'none') {
    // 编辑时若原来保存过凭据（例如从 header 改为无需鉴权），显式发送 [] 清空旧凭据
    if (isEdit && (editingSite?.header_names || []).length) payload.headers = []
    return { payload }
  }
  if (auth === 'header' || auth === 'cookie') {
    const rows = auth === 'header' ? intranetForm.headerRows : intranetForm.cookieRows
    const res = buildIntranetHttpPairs(rows, originalNames, isEdit, auth === 'header' ? 'Header' : 'Cookie')
    if (res.error) return { error: res.error }
    if (res.rows) payload.headers = res.rows
    return { payload }
  }
  const basic = buildIntranetBasicPairs(originalNames)
  if (basic.error) return { error: basic.error }
  if (basic.rows) payload.headers = basic.rows
  return { payload }
}

async function probeIntranet() {
  intranetDialogError.value = ''
  intranetDialogResult.value = null
  const msg = validateIntranetForm()
  if (msg) {
    intranetDialogError.value = msg
    return
  }
  const { payload, error: perr } = buildIntranetPayload()
  if (!payload) {
    intranetDialogError.value = perr || '请检查鉴权凭据配置。'
    return
  }
  intranetProbing.value = true
  try {
    intranetDialogResult.value = await probeIntranetSite(payload)
  } catch (e) {
    intranetDialogError.value = errText(e)
  } finally {
    intranetProbing.value = false
  }
}

async function saveIntranet() {
  intranetDialogError.value = ''
  const msg = validateIntranetForm()
  if (msg) {
    intranetDialogError.value = msg
    return
  }
  const { payload, error: perr } = buildIntranetPayload()
  if (!payload) {
    intranetDialogError.value = perr || '请检查鉴权凭据配置。'
    return
  }
  intranetSaving.value = true
  try {
    if (intranetEditingId.value === null) {
      await createIntranetSite(payload)
      ElMessage.success('内网站点已添加')
    } else {
      await updateIntranetSite(intranetEditingId.value, payload)
      ElMessage.success('内网站点已更新')
    }
    intranetDialogOpen.value = false
    await loadIntranetSites()
  } catch (e) {
    intranetDialogError.value = errText(e)
  } finally {
    intranetSaving.value = false
  }
}

async function testIntranetRow(site: IntranetSite) {
  intranetTestingId.value = site.id
  delete intranetRowResults[site.id]
  try {
    intranetRowResults[site.id] = await testIntranetSite(site.id)
  } catch (e) {
    intranetRowResults[site.id] = { ok: false, message: errText(e) }
  } finally {
    intranetTestingId.value = null
  }
}

async function confirmDeleteIntranet(site: IntranetSite) {
  try {
    await ElMessageBox.confirm('确定删除内网站点「' + site.name + '」？其已保存的凭据也会一并删除，且无法恢复。', '删除内网站点', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  intranetBusyId.value = site.id
  try {
    await deleteIntranetSite(site.id)
    delete intranetRowResults[site.id]
    ElMessage.success('内网站点已删除')
    await loadIntranetSites()
  } catch (e) {
    ElMessage.error('删除失败：' + errText(e))
  } finally {
    intranetBusyId.value = null
  }
}
</script>

<style scoped>
.routing-roles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 8px;
  margin: 4px 0 8px;
}
.provider-list { display: flex; flex-direction: column; gap: 10px; margin: 8px 0; }
.provider-card { border: 1px solid #dfe7f2; border-radius: 10px; padding: 10px 12px; background: #fbfdff; }
.tls-skip { display: flex; align-items: center; gap: 6px; margin-top: 6px; font-size: 12px; color: #5b6b80; cursor: pointer; }
.tls-skip input { width: auto; margin: 0; }
.provider-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 8px; margin-bottom: 6px; }
.provider-head .provider-name { flex: 1; min-width: 0; }
.provider-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px 10px; }
.model-list-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: 10px 0 4px; font-size: 13px; color: #33475f; }
.model-empty { font-size: 12px; margin: 4px 0 6px; }
.model-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin: 5px 0; }
.model-row input[type="text"] { flex: 2 1 220px; min-width: 180px; }
.model-row input[type="number"] { flex: 1 1 150px; min-width: 130px; }
.model-test-result { flex-basis: 100%; margin: 2px 0 0; font-size: 12px; }
.routing-form label, .purpose-form label { display: flex; flex-direction: column; gap: 4px; margin: 8px 0; font-size: 13px; }
.routing-form select, .purpose-form select { width: 100%; }
.routing-summary { margin: 6px 0 10px; padding: 8px 10px; border-radius: 8px; background: #f4f8ff; color: #33475f; font-size: 12.5px; }
.fallback-list { display: flex; flex-wrap: wrap; gap: 6px; min-height: 24px; align-items: center; }
.fallback-chip { display: inline-flex; align-items: center; gap: 4px; padding: 2px 8px; border: 1px solid #c9dbf5; border-radius: 999px; background: #eef4ff; color: #1b3558; font-size: 12px; }
.purpose-add-row { align-items: center; gap: 6px; margin-top: 4px; }
.purpose-add-row select { flex: 1; min-width: 180px; }
.error-text { color: #b0322c; margin-top: 8px; }
.ok-text { color: #0b7a58; margin-top: 8px; }
.req-dot { font-style: normal; font-size: 11px; color: #b04a20; background: #fff0e6; border-radius: 8px; padding: 1px 6px; margin-left: 6px; }
.warn-box { background: #fff7e5; border: 1px solid #f5dfb5; color: #8a5a00; border-radius: 9px; padding: 7px 10px; margin: 8px 0; font-size: 12px; }
.adv-box { border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 12px; margin: 10px 0; background: #f9fbff; }
.adv-box summary { cursor: pointer; font-size: 13px; color: #33475f; font-weight: 600; user-select: none; }
.adv-box[open] summary { margin-bottom: 4px; }
.span-all { grid-column: 1 / -1; }
.group-title { margin: 16px 0 6px; font-size: 13px; color: #33475f; letter-spacing: .2px; }
.group-title:first-of-type { margin-top: 2px; }
.field-action { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin: -2px 0 8px; flex-wrap: wrap; }
.dialog-actions { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.actions-right { display: flex; align-items: center; gap: 8px; margin-left: auto; }
.prompt-footnote { margin-top: 10px; }
.mcp-row { border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 12px; margin-top: 8px; background: #fff; }
.mcp-row-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mcp-row-actions { gap: 6px; }
.mcp-meta { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 4px; font-size: 12px; color: #667890; }
.mcp-url { word-break: break-all; }
.mcp-toggle { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: #667890; }
.mcp-tools { margin: 6px 0 0; padding-left: 18px; font-size: 12px; color: #33475f; }
.mcp-tools li { margin: 2px 0; word-break: break-word; }
.mcp-header-edit { display: flex; align-items: center; gap: 6px; margin-bottom: 6px; }
.mcp-header-edit input { flex: 1; min-width: 0; }
.mcp-enabled-edit { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: #33475f; margin-top: 4px; }
.mcp-transport-badge { font-weight: 600; }
.mcp-args-edit { min-height: 84px; resize: vertical; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; line-height: 1.45; }
.web-search-card { border: 1px solid #e2e9f4; border-radius: 10px; padding: 8px 12px; margin-top: 12px; background: #f9fbff; }
.web-search-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.web-search-head .group-title { margin: 4px 0; }
.web-search-desc { margin: 4px 0 2px; font-size: 13px; color: #33475f; line-height: 1.5; word-break: break-word; }
.intranet-card { margin-top: 14px; }
</style>
