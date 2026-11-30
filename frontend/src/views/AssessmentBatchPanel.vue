<template>
  <section class="batch-panel" data-testid="assessment-batch-panel">
    <header class="batch-head">
      <h3>考评批次批量确认</h3>
      <p class="batch-tip">
        勾选同一场考核的多名学员一次提交，系统按学员逐条回执；已确认学员幂等跳过不重复生效，
        重试只接着处理未办结学员。
      </p>
    </header>

    <div class="batch-create card">
      <div class="batch-create-row">
        <label class="create-field"><span>考核场次</span>
          <input v-model="sessionNo" data-testid="batch-session" placeholder="如 WOOD-2026-01" />
        </label>
        <button class="btn primary" data-testid="load-session" type="button" @click="loadSessionAssessments">
          读取同场学员
        </button>
      </div>
      <table v-if="sessionRows.length" class="data-table">
        <thead>
          <tr><th>选择</th><th>学员</th><th>考核项目</th><th>送审原分</th><th>当前状态</th><th>版本</th></tr>
        </thead>
        <tbody>
          <tr v-for="row in sessionRows" :key="String(row.id)">
            <td><input v-model="pickedIds" type="checkbox" :value="Number(row.id)"
              :data-testid="`pick-${row.id}`" :disabled="row.status === '已撤回'" /></td>
            <td>{{ row['参评学员'] }}</td>
            <td>{{ row['考核项目'] }}</td>
            <td>{{ row['送审原分'] ?? '—' }}</td>
            <td><span class="status-badge" :class="statusClass(String(row.status))">{{ row.status }}</span></td>
            <td>v{{ row.score_version ?? 1 }}</td>
          </tr>
        </tbody>
      </table>
      <div class="batch-actions">
        <button class="btn primary" data-testid="open-batch" type="button" :disabled="opening"
          @click="openBatch">{{ opening ? '提交中…' : '开启批次并核对回执' }}</button>
        <span v-if="message" class="batch-message" :class="{ 'error-text': !lastOk }">{{ message }}</span>
      </div>
    </div>

    <div v-if="activeBatch" class="card" data-testid="batch-detail">
      <header class="batch-detail-head">
        <h4>{{ activeBatch['批次编号'] }} · {{ activeBatch['考核场次'] }}
          <span class="status-badge" :class="statusClass(String(activeBatch.status))">{{ activeBatch.status }}</span>
        </h4>
        <div class="batch-actions">
          <button class="btn primary" data-testid="submit-batch" type="button" @click="submitBatch('submit')">
            一次提交选中学员
          </button>
          <button class="btn" data-testid="retry-batch" type="button" @click="submitBatch('retry')">
            批次重试（仅未办结）
          </button>
          <button class="btn ghost" type="button" @click="refreshReceipts">刷新回执</button>
        </div>
      </header>
      <table class="data-table">
        <thead>
          <tr>
            <th>选择</th><th>学员</th><th>回执状态</th><th>送审原分</th>
            <th>实际确认分</th><th>版本</th><th>说明</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in receipts" :key="String(item.assessment_id)"
            :data-testid="`receipt-row-${item.assessment_id}`" :data-receipt="item.receipt_state">
            <td><input v-model="receiptPicked" type="checkbox" :value="item.assessment_id"
              :disabled="item.receipt_state === '已确认'" /></td>
            <td>{{ item['参评学员'] }}</td>
            <td><span class="status-badge" :class="receiptClass(item.receipt_state)">{{ item.receipt_state }}</span></td>
            <td>{{ item['送审原分'] ?? '—' }}</td>
            <td><strong>{{ item['确认分数'] ?? '—' }}</strong></td>
            <td>v{{ item.score_version }}</td>
            <td class="receipt-msg">{{ item.message }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="lastReceipts.length" class="attempt-log">
        <h5>最近一次逐条回执</h5>
        <ul>
          <li v-for="(r, idx) in lastReceipts" :key="idx" :data-testid="`last-receipt-${r.assessment_id}`">
            <span class="status-badge" :class="receiptClass(r.receipt_state)">{{ r.receipt_state }}</span>
            {{ r['参评学员'] }}：{{ r.message }}
          </li>
        </ul>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import {
  correctAssessmentScore,
  getBatchReceipts,
  listEntries,
  openAssessmentBatch,
  submitAssessmentBatch,
  type BatchReceipt,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const emit = defineEmits<{ (event: 'changed'): void }>()

const sessionNo = ref('WOOD-2026-01')
const sessionRows = ref<EntryRow[]>([])
const pickedIds = ref<number[]>([])
const opening = ref(false)
const message = ref('')
const lastOk = ref(true)
const activeBatch = ref<EntryRow | null>(null)
const receipts = ref<BatchReceipt[]>([])
const receiptPicked = ref<number[]>([])
const lastReceipts = ref<BatchReceipt[]>([])

function statusClass(status: string): string {
  const map: Record<string, string> = {
    已确认: 'status-confirmed', 已办结: 'status-confirmed',
    待确认: 'status-pending', 已撤回: 'status-withdrawn', 草稿: 'status-draft',
  }
  return map[status] ?? ''
}
function receiptClass(state: string): string {
  if (state === 'confirmed' || state === '已确认' || state === 'already_confirmed') return 'status-confirmed'
  if (state === 'conflict' || state === '冲突') return 'status-fail'
  if (state === 'corrected') return 'status-pending'
  return 'status-pending'
}

async function loadSessionAssessments() {
  message.value = ''
  if (!sessionNo.value.trim()) {
    message.value = '请先填写考核场次'
    lastOk.value = false
    return
  }
  const payload = await listEntries('assessment', { 考核场次: sessionNo.value.trim() })
  sessionRows.value = payload.items
  pickedIds.value = payload.items.filter((r) => r.status !== '已撤回').map((r) => Number(r.id))
  if (!sessionRows.value.length) {
    message.value = `场次 ${sessionNo.value} 暂无考评记录`
    lastOk.value = false
  }
}

async function openBatch() {
  opening.value = true
  message.value = ''
  try {
    const result = await openAssessmentBatch({ 考核场次: sessionNo.value.trim() }, pickedIds.value)
    lastOk.value = result.ok
    message.value = result.message
    if (result.ok && result.batch) {
      activeBatch.value = result.batch
      await refreshReceipts()
      emit('changed')
    }
  } finally {
    opening.value = false
  }
}

async function refreshReceipts() {
  if (!activeBatch.value) return
  const data = await getBatchReceipts(Number(activeBatch.value.id))
  receipts.value = data.receipts
  receiptPicked.value = data.receipts
    .filter((r) => r.receipt_state !== '已确认')
    .map((r) => r.assessment_id)
}

async function submitBatch(mode: 'submit' | 'retry') {
  if (!activeBatch.value) return
  message.value = ''
  const selections = receiptPicked.value.map((id) => {
    const item = receipts.value.find((r) => r.assessment_id === id)
    return { assessment_id: id, expected_version: item ? item.score_version : null }
  })
  const result = await submitAssessmentBatch(Number(activeBatch.value.id), selections, mode)
  lastOk.value = result.ok
  message.value = result.message
  lastReceipts.value = result.receipts
  if (result.batch) activeBatch.value = result.batch
  await refreshReceipts()
  emit('changed')
}

// 供父组件在更正评分后刷新本面板。
defineExpose({ refresh: refreshReceipts, correctScore: correctAssessmentScore })
</script>

<style scoped>
.batch-panel { margin-top: 16px; }
.batch-head h3 { margin: 0 0 4px; }
.batch-tip { color: var(--muted); font-size: 12px; margin: 0 0 12px; }
.card { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 14px; margin-bottom: 14px; }
.batch-create-row { display: flex; gap: 12px; align-items: flex-end; }
.batch-actions { display: flex; gap: 10px; align-items: center; margin-top: 12px; flex-wrap: wrap; }
.batch-detail-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.batch-message { font-size: 13px; }
.receipt-msg { color: var(--muted); font-size: 12px; }
.attempt-log { margin-top: 12px; border-top: 1px solid var(--border); padding-top: 8px; }
.attempt-log h5 { margin: 0 0 6px; font-size: 13px; }
.attempt-log ul { margin: 0; padding-left: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
.status-badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: .8rem; font-weight: 500; }
.status-confirmed { background: #e6f7e6; color: #2e7d32; }
.status-pending { background: #fff3e0; color: #e65100; }
.status-withdrawn { background: #fce4ec; color: #c62828; }
.status-draft { background: #e3f2fd; color: #1565c0; }
.status-fail { background: #ffebee; color: #b71c1c; }
</style>
