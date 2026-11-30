<template>
  <section class="advance-panel card" data-testid="advance-panel">
    <header>
      <h3>确认进阶指导</h3>
      <p class="tip">
        老师依据批量学员考评回执判断学员能否进入下一阶段（仅承认已确认且达
        {{ threshold }} 分的考评，待确认评分不计入）。未达标学员补录后可在原考评场次续办。
      </p>
    </header>
    <div class="check-row">
      <label class="create-field"><span>学徒档案ID</span>
        <input v-model.number="apprenticeId" data-testid="advance-apprentice-id" type="number" min="1" />
      </label>
      <button class="btn primary" data-testid="check-eligibility" type="button" @click="check">核对进阶资格</button>
      <button class="btn" data-testid="confirm-advance" type="button" :disabled="!eligibility?.eligible"
        @click="confirm">确认进阶指导</button>
    </div>

    <div v-if="eligibility" class="eligibility" data-testid="eligibility-result"
      :class="eligibility.eligible ? 'ok' : 'blocked'">
      <p class="elig-msg">{{ eligibility.message }}</p>
      <dl v-if="eligibility.basis" class="basis">
        <dt>依据考核ID</dt><dd>{{ eligibility.basis.id }}</dd>
        <dt>考核场次</dt><dd>{{ eligibility.basis['考核场次'] || '—' }}</dd>
        <dt>送审原分</dt><dd>{{ eligibility.basis['送审原分'] ?? '—' }}</dd>
        <dt>实际采用分</dt><dd><strong>{{ eligibility.basis['确认分数'] ?? '—' }}</strong></dd>
        <dt>评分版本</dt><dd>v{{ eligibility.basis.score_version ?? 1 }}</dd>
      </dl>
    </div>
    <p v-if="message" class="batch-message" :class="{ 'error-text': !lastOk }">{{ message }}</p>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { getAdvancementEligibility, runAction, type AdvancementEligibility } from '@/api/backend-service'

const emit = defineEmits<{ (event: 'changed'): void }>()
const threshold = 90
const apprenticeId = ref<number | null>(7)
const eligibility = ref<AdvancementEligibility | null>(null)
const message = ref('')
const lastOk = ref(true)

async function check() {
  message.value = ''
  if (!apprenticeId.value) {
    message.value = '请填写学徒档案ID'
    lastOk.value = false
    return
  }
  eligibility.value = await getAdvancementEligibility(apprenticeId.value)
}

async function confirm() {
  if (!apprenticeId.value) return
  const result = await runAction('apprentice', apprenticeId.value, '确认进阶指导')
  lastOk.value = result.ok
  message.value = result.message
  if (result.ok) {
    await check()
    emit('changed')
  }
}
</script>

<style scoped>
.card { background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 14px; margin-top: 16px; }
h3 { margin: 0 0 4px; }
.tip { color: var(--muted); font-size: 12px; margin: 0 0 12px; }
.check-row { display: flex; gap: 12px; align-items: flex-end; flex-wrap: wrap; }
.create-field span { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
.create-field input { border: 1px solid var(--border); border-radius: 6px; padding: 8px; width: 140px; }
.eligibility { margin-top: 12px; border-radius: 8px; padding: 12px; }
.eligibility.ok { background: #f0fbf3; border: 1px solid #b7e4c7; }
.eligibility.blocked { background: #fff7ed; border: 1px solid #fed7aa; }
.elig-msg { margin: 0 0 8px; font-size: 13px; }
.basis { display: grid; grid-template-columns: 110px 1fr 110px 1fr; gap: 4px 12px; margin: 0; font-size: 13px; }
.basis dt { color: var(--muted); }
.basis dd { margin: 0; }
.batch-message { font-size: 13px; margin-top: 10px; }
</style>
