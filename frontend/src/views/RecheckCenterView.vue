<template>
  <section class="page recheck-center" data-testid="recheck-center">
    <header class="page-head">
      <div>
        <h2>设备复验办理中心</h2>
        <p class="page-desc">
          对多台设备统一发起逐台复验、按设备分派并同步检定状态；水质检测员据此办理已领样但未录入的样品，
          录入时按合格期证据判定“可继续录入”或“改用合格设备复测”。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn ghost" data-testid="scenario-bootstrap" type="button" :disabled="busy" @click="bootstrapScenario">
          载入叙事场景（A/B 与两瓶）
        </button>
        <button class="btn primary" data-testid="initiate-ab" type="button" :disabled="busy" @click="initiateAB">
          对 A、B 统一发起复验
        </button>
        <button class="btn" data-testid="reload" type="button" @click="reloadAll">刷新</button>
      </div>
    </header>

    <p v-if="message" class="notice ok" data-testid="center-message">{{ message }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="center-error">{{ errorMessage }}</p>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">复验单总数</span><strong class="stat-value">{{ orders.length }}</strong></article>
      <article class="stat-card"><span class="stat-label">已分派</span><strong class="stat-value">{{ countByStatus("已分派") }}</strong></article>
      <article class="stat-card"><span class="stat-label">办理中</span><strong class="stat-value">{{ countByStatus("办理中") }}</strong></article>
      <article class="stat-card"><span class="stat-label">已办结</span><strong class="stat-value">{{ countByStatus("已办结") }}</strong></article>
    </div>

    <div class="table-scroll">
      <table class="data-table" data-testid="recheck-table">
        <thead>
          <tr>
            <th>复验单号</th><th>批次号</th><th>设备</th><th>复验状态</th><th>设备检定状态</th>
            <th>当前办理号</th><th>关联样品</th><th>处置方式</th><th>办理结论 / 正式结果依据</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in orders" :key="String(row.id)" :data-testid="`recheck-row-${row.id}`" :data-status="String(row.status)">
            <td>{{ row.复验单号 ?? "—" }}</td>
            <td>{{ row.批次号 ?? "—" }}</td>
            <td>
              <strong>{{ row.设备代号 ?? "—" }}</strong>
              <span class="muted">（{{ row.仪器编号 ?? "—" }}）</span>
              <div class="muted small">{{ row.仪器名称 ?? "" }}</div>
            </td>
            <td><span :class="['status-pill', statusClass(String(row.status))]">{{ row.status }}</span></td>
            <td>
              <span :class="row.设备检定状态 === '合格' ? 'text-ok' : 'text-danger'">{{ row.设备检定状态 ?? "—" }}</span>
              <div class="muted small">证据 {{ row.检定证据号 || "—" }} · 有效期至 {{ row.检定有效期至 || "—" }}</div>
            </td>
            <td>{{ row.办理号 ?? "—" }}<div class="muted small">{{ row.申领人 ?? "" }} {{ row.申领时间 ?? "" }}</div></td>
            <td>{{ row.样品编号 ?? "—" }}<div class="muted small">水质记录 #{{ row.关联水质记录 || "—" }}</div></td>
            <td>{{ row.处置方式 ?? "—" }}</td>
            <td class="conclusion-cell">{{ row.办理结论 || row.正式结果依据 || "—" }}</td>
            <td class="row-actions recheck-actions">
              <button class="link" :data-testid="`recheck-action-${row.id}-sync`" type="button" :disabled="busyId === String(row.id)" @click="orderAction(row, 'sync')">同步状态</button>
              <button class="link" :data-testid="`recheck-action-${row.id}-claim`" type="button" :disabled="busyId === String(row.id)" @click="orderAction(row, 'claim')">申领办理号</button>
              <button class="link" :data-testid="`recheck-action-${row.id}-submit`" type="button" :disabled="busyId === String(row.id)" @click="orderAction(row, 'submit')">提交办理</button>
              <button class="link" :data-testid="`recheck-action-${row.id}-complete`" type="button" :disabled="busyId === String(row.id)" @click="orderAction(row, 'complete')">办结</button>
            </td>
          </tr>
          <tr v-if="!orders.length">
            <td colspan="10" class="empty-state">暂无复验单，可点击右上角“对 A、B 统一发起复验”</td>
          </tr>
        </tbody>
      </table>
    </div>

    <section class="review-panel" data-testid="formal-review-panel">
      <h3>水质页面 · 正式结果核查（合格期证据 / 继续入口 / 是否追加复验）</h3>
      <form class="analysis-form" @submit.prevent="loadReview">
        <label>
          选择水质样品
          <select v-model="selectedSampleId" data-testid="review-sample-select">
            <option value="" disabled>请选择样品</option>
            <option v-for="s in samples" :key="String(s.id)" :value="s.id">
              #{{ s.id }} {{ s.样品编号 || s.采样断面 || "未命名样品" }}（{{ s.采样设备代号 || "设备未标" }} · {{ s.status }}）
            </option>
          </select>
        </label>
        <label>
          申领时指定样品编号（可选，留空自动接续该设备未录入样品）
          <input v-model="claimSampleInput" data-testid="claim-sample-input" placeholder="例如：第二瓶" />
        </label>
        <button class="btn primary" data-testid="review-query" type="submit">核查正式结果</button>
        <RouterLink class="btn ghost" to="/water_quality">前往水质监测页</RouterLink>
        <RouterLink class="btn ghost" to="/device_recheck">前往复验单清单</RouterLink>
      </form>

      <div v-if="review" class="answer-grid" data-testid="review-answers">
        <article class="answer-card" data-testid="answer-evidence">
          <h4>① 正式结果采用哪份合格期证据</h4>
          <p v-if="evidenceAns.adopted" class="answer-main">
            <span class="text-ok">采用</span>
            <strong>{{ evidenceAns.evidence_no }}</strong>
            （设备 {{ evidenceAns.device_code }}，{{ evidenceAns.instrument_name }}）
          </p>
          <p v-else class="answer-main text-danger">未匹配到可支撑的合格期证据</p>
          <dl class="answer-dl">
            <dt>检测时刻</dt><dd>{{ evidenceAns.test_time || "—" }}</dd>
            <dt>合格有效期至</dt><dd>{{ evidenceAns.valid_until || "—" }}</dd>
            <dt>检测时检定状态</dt><dd>{{ review.sample?.检测时检定状态 || evidenceAns.stamped_status_at_test || "—" }}</dd>
            <dt>其后判定</dt>
            <dd>
              <span v-if="evidenceAns.later_judgment" :class="evidenceAns.later_judgment.status === '不合格' ? 'text-danger' : 'text-ok'">
                {{ evidenceAns.later_judgment.judged_at }} 新判「{{ evidenceAns.later_judgment.status }}」——不溯及有效期内检测
              </span>
              <span v-else>无后续改判</span>
            </dd>
            <dt>说明</dt><dd>{{ evidenceAns.text }}</dd>
          </dl>
        </article>

        <article class="answer-card" data-testid="answer-entry">
          <h4>② 哪个入口可继续</h4>
          <p class="answer-main">
            <span :class="entryAns.allowed ? 'text-ok' : 'text-danger'">
              {{ entryAns.allowed ? "可继续录入" : "需改用合格设备复测" }}
            </span>
          </p>
          <dl class="answer-dl">
            <dt>页面入口</dt><dd>{{ entryAns.page_path }} · {{ entryAns.入口名称 || entryAns.label || "水质监测 → 检测录入" }}</dd>
            <dt>动作</dt><dd>{{ entryAns.action }}（别名：{{ entryAns.alt_action }}）</dd>
            <dt>接口</dt><dd class="mono">{{ entryAns.endpoint }}</dd>
            <dt>录入决策留痕</dt><dd>{{ review.admission || review.sample?.录入决策 || "—" }}</dd>
            <dt>实际复测接续</dt><dd>{{ review.retest_continuation || "—" }}</dd>
          </dl>
        </article>

        <article class="answer-card" data-testid="answer-additional">
          <h4>③ 是否需要追加复验</h4>
          <p class="answer-main">
            <span :class="additionalAns.required ? 'text-danger' : 'text-ok'">
              {{ additionalAns.answer || (additionalAns.required ? "是" : "否") }}
            </span>
          </p>
          <dl class="answer-dl">
            <dt>理由</dt><dd>{{ additionalAns.reason }}</dd>
            <dt>关联复验单</dt><dd>{{ review.recheck_order?.复验单号 || review.sample?.复验单号 || "—" }}</dd>
            <dt>当前办理号</dt><dd>{{ review.recheck_order?.办理号 || review.sample?.复验办理号 || "—" }}</dd>
          </dl>
          <div v-if="review.device_independence?.B" class="indep-box" data-testid="b-independence">
            <strong>B 设备独立性：</strong>
            B 校准状态
            <span class="text-ok">{{ bCalibStatus }}</span>，
            B 有效记录未被同批 A 未通过取消：
            <span :class="review.device_independence.B.valid_records_not_cancelled ? 'text-ok' : 'text-danger'">
              {{ review.device_independence.B.valid_records_not_cancelled ? "是" : "否" }}
            </span>；
            B 独立上报 {{ review.device_independence.B.quality_reports?.length ?? 0 }} 条均成功。
          </div>
        </article>
      </div>

      <details v-if="review" class="raw-details">
        <summary>查看完整核查 JSON</summary>
        <pre class="raw-json">{{ JSON.stringify(review, null, 2) }}</pre>
      </details>
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from "vue"

import { fetchJson, request } from "@/api/client"

type Row = Record<string, any>

const orders = ref<Row[]>([])
const samples = ref<Row[]>([])
const selectedSampleId = ref<number | string>("")
const claimSampleInput = ref("")
const review = ref<Row | null>(null)
const message = ref("")
const errorMessage = ref("")
const busy = ref(false)
const busyId = ref("")

const evidenceAns = computed<Row>(() => review.value?.answers?.["合格期证据"] ?? review.value?.evidence ?? {})
const entryAns = computed<Row>(() => review.value?.answers?.["可继续入口"] ?? review.value?.continue_entry ?? {})
const additionalAns = computed<Row>(() => review.value?.answers?.["是否需要追加复验"] ?? review.value?.additional_recheck ?? {})
const bCalibStatus = computed(() => {
  const records = review.value?.device_independence?.B?.calib_records ?? []
  return records.map((r: Row) => r.status).join(" / ") || "合格"
})

function countByStatus(status: string): number {
  return orders.value.filter((row) => String(row.status) === status).length
}

function statusClass(status: string): string {
  if (["已办结"].includes(status)) return "pill-ok"
  if (["已取消"].includes(status)) return "pill-muted"
  if (["已提交", "办理中"].includes(status)) return "pill-warn"
  return "pill-brand"
}

async function postJson<T = Row>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, { method: "POST", body: JSON.stringify(body) })
  const payload = (await response.json().catch(() => ({}))) as Row
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.message || `接口返回 ${response.status}`)
  }
  return payload as T
}

async function reloadOrders(): Promise<void> {
  const page = await fetchJson<{ items: Row[]; total: number }>("/api/device_recheck?size=200")
  orders.value = page.items
}

async function reloadSamples(): Promise<void> {
  const page = await fetchJson<{ items: Row[]; total: number }>("/api/water_quality?size=200")
  samples.value = page.items
  if (selectedSampleId.value === "" && page.items.length) {
    const bottle2 = page.items.find((s) => s.样品编号 === "第二瓶")
    selectedSampleId.value = bottle2 ? bottle2.id : page.items[page.items.length - 1].id
  }
}

async function reloadAll(): Promise<void> {
  errorMessage.value = ""
  try {
    await Promise.all([reloadOrders(), reloadSamples()])
    if (selectedSampleId.value !== "") await loadReview()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : "数据加载失败"
  }
}

async function bootstrapScenario(): Promise<void> {
  busy.value = true
  errorMessage.value = ""
  try {
    const result = await postJson<Row>("/api/recheck/scenario/bootstrap", {})
    message.value = result.message || "叙事场景已就绪"
    await reloadAll()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : "场景载入失败"
  } finally {
    busy.value = false
  }
}

async function initiateAB(): Promise<void> {
  busy.value = true
  errorMessage.value = ""
  try {
    const result = await postJson<Row>("/api/recheck/batch-initiate", {
      devices: ["A", "B"],
      assignee: "水质复验组",
    })
    message.value = result.message || `已发起 ${result.count ?? 0} 张复验单`
    await reloadOrders()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : "复验发起失败"
  } finally {
    busy.value = false
  }
}

async function orderAction(row: Row, kind: "sync" | "claim" | "submit" | "complete"): Promise<void> {
  busyId.value = String(row.id)
  errorMessage.value = ""
  try {
    const body: Record<string, unknown> = {}
    if (kind === "claim" && claimSampleInput.value.trim()) {
      body.样品编号 = claimSampleInput.value.trim()
    }
    const result = await postJson<Row>(`/api/device_recheck/${row.id}/${kind}`, body)
    message.value = result.message || "操作完成"
    await reloadOrders()
    if (selectedSampleId.value !== "") await loadReview()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : "复验操作失败"
  } finally {
    busyId.value = ""
  }
}

async function loadReview(): Promise<void> {
  if (selectedSampleId.value === "") return
  errorMessage.value = ""
  try {
    review.value = await fetchJson<Row>(`/api/water_quality/${selectedSampleId.value}/formal-evidence`)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : "正式结果核查失败"
  }
}

onMounted(reloadAll)
</script>

<style scoped>
.notice {
  background: #ecfdf3;
  border: 1px solid #abefc6;
  color: #067647;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
}
.muted { color: var(--muted); }
.small { font-size: 11px; }
.text-ok { color: #067647; font-weight: 600; }
.text-danger { color: #b42318; font-weight: 600; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; word-break: break-all; }
.status-pill, .pill-ok, .pill-muted, .pill-warn, .pill-brand {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  white-space: nowrap;
}
.pill-ok { background: #ecfdf3; color: #067647; }
.pill-muted { background: #f2f4f7; color: #667085; }
.pill-warn { background: #fffaeb; color: #b54708; }
.pill-brand { background: #eff8ff; color: #175cd3; }
.conclusion-cell { max-width: 260px; color: #344054; }
.recheck-actions { flex-wrap: wrap; max-width: 220px; }
.review-panel {
  margin-top: 18px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
}
.review-panel h3 { margin: 0 0 10px; font-size: 15px; }
.answer-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-top: 12px;
}
.answer-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  background: #fafbfc;
}
.answer-card h4 { margin: 0 0 8px; font-size: 13px; color: #101828; }
.answer-main { font-size: 14px; margin: 0 0 8px; }
.answer-dl { margin: 0; }
.answer-dl dt { font-size: 11px; color: var(--muted); margin-top: 6px; }
.answer-dl dd { font-size: 12px; margin: 2px 0 0; line-height: 1.5; }
.indep-box {
  margin-top: 10px;
  padding: 8px;
  background: #f0f9ff;
  border: 1px solid #bae6fd;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
}
.raw-details { margin-top: 12px; }
.raw-json {
  background: #1e293b;
  color: #e2e8f0;
  border-radius: 6px;
  padding: 12px;
  font-size: 11px;
  max-height: 360px;
  overflow: auto;
}
@media (max-width: 1100px) {
  .answer-grid { grid-template-columns: 1fr; }
}
</style>
