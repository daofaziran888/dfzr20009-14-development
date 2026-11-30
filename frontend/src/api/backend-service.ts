import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  expectedVersion?: number,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify(
      expectedVersion === undefined ? { action } : { action, expected_version: expectedVersion },
    ),
  })
  return await response.json()
}

// ---------------- 考评批次：多选同场学员、一次提交、逐条回执 ----------------

export type BatchReceipt = {
  assessment_id: number
  apprentice_id: number | null
  参评学员: string
  考核场次: string
  receipt_state: string
  送审原分: number | null
  确认分数: number | null
  score_version: number
  message: string
  回执时间?: string
  attempts?: BatchReceipt[]
}

export type BatchResult = {
  ok: boolean
  message: string
  batch: EntryRow | null
  receipts: BatchReceipt[]
}

export async function openAssessmentBatch(
  values: Record<string, string>,
  assessmentIds: number[],
): Promise<BatchResult> {
  const response = await request('/api/assessment/batches', {
    method: 'POST',
    body: JSON.stringify({ values, assessment_ids: assessmentIds }),
  })
  return await response.json()
}

export async function getBatchReceipts(batchId: number): Promise<{
  ok: boolean
  batch_id: number
  batch_status: string
  receipts: BatchReceipt[]
}> {
  return await (await request(`/api/assessment/batches/${batchId}/receipts`)).json()
}

export async function submitAssessmentBatch(
  batchId: number,
  selections: { assessment_id: number; expected_version?: number | null }[],
  mode: 'submit' | 'retry' = 'submit',
): Promise<BatchResult> {
  const response = await request(`/api/assessment/batches/${batchId}/${mode}`, {
    method: 'POST',
    body: JSON.stringify({ selections }),
  })
  return await response.json()
}

export async function correctAssessmentScore(
  assessmentId: number,
  newScore: number,
  reason = '',
): Promise<ActionResult> {
  const response = await request(`/api/assessment/${assessmentId}/correction`, {
    method: 'POST',
    body: JSON.stringify({ new_score: newScore, reason }),
  })
  return await response.json()
}

export type AdvancementEligibility = {
  ok: boolean
  eligible: boolean
  message: string
  basis: (EntryRow & { 确认分数: number | null; 考核场次: string }) | null
}

export async function getAdvancementEligibility(apprenticeId: number): Promise<AdvancementEligibility> {
  return await (
    await request(`/api/apprentice/${apprenticeId}/advancement-eligibility`)
  ).json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
