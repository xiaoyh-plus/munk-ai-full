<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

import AppEmptyState from '@/shared/components/AppEmptyState.vue'
import UiButton from '@/shared/ui/UiButton.vue'
import UiField from '@/shared/ui/UiField.vue'
import UiInput from '@/shared/ui/UiInput.vue'
import UiSelect from '@/shared/ui/UiSelect.vue'
import UiTextarea from '@/shared/ui/UiTextarea.vue'
import { LocalApiClientError } from '@/shared/api/client'
import { translateErrorCode } from '@/shared/i18n/errorMessages'
import { useAppsQuery } from '@/features/apps/queries/useAppsQuery'
import { usePlanImportMutation } from '@/features/tests/queries/usePlanImportMutation'
import { useTableFromWordsMutation } from '@/features/tests/queries/useTableFromWordsMutation'
import { useTableImportMutation } from '@/features/tests/queries/useTableImportMutation'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  close: []
}>()

const { t } = useI18n()
const router = useRouter()

const appsQuery = useAppsQuery({})
const importMutation = usePlanImportMutation()
const tableImportMutation = useTableImportMutation()
const fromWordsMutation = useTableFromWordsMutation()

const planName = ref('')
const appId = ref('')
const formError = ref<string | null>(null)
const selectedFileName = ref('')
const rawPlan = ref<Record<string, unknown> | null>(null)
const tableFile = ref<{ fileName: string, tableB64: string } | null>(null)
const tableWarnings = ref<string[]>([])
const importedPlan = ref<{ appId: string, planId: string } | null>(null)
const words = ref('')
const generatedCsv = ref('')
const modelUsage = ref<Record<string, number>>({})

const apps = computed(() => appsQuery.data.value ?? [])
const appOptions = computed(() => apps.value.map((item) => ({
  value: item.app_id,
  label: `${item.app_id} (${item.platform}${item.entry_identity ? ` / ${item.entry_identity}` : ''})`,
})))
const appsErrorMessage = computed(() => {
  const error = appsQuery.error.value
  if (!error) {
    return null
  }
  if (error instanceof LocalApiClientError) {
    return translateErrorCode(error.code, error.message)
  }
  if (error instanceof Error) {
    return error.message
  }
  return String(error)
})
const usingWords = computed(() => words.value.trim().length > 0)
const pending = computed(() => (
  importMutation.isPending.value
  || tableImportMutation.isPending.value
  || fromWordsMutation.isPending.value
))
const submitDisabled = computed(() => (
  appsQuery.isFetching.value
  || pending.value
  || apps.value.length === 0
  || !planName.value.trim()
  || !appId.value.trim()
  || (rawPlan.value == null && tableFile.value == null && !usingWords.value)
))
const submitLabel = computed(() => {
  if (importedPlan.value) {
    return t('tests.import.actions.openPlan')
  }
  if (pending.value) {
    return usingWords.value ? t('tests.import.actions.generating') : t('tests.import.actions.submitting')
  }
  if (usingWords.value) {
    return t('tests.import.actions.submitWords')
  }
  return t('tests.import.actions.submit')
})

watch(() => props.open, (open) => {
  if (open) {
    formError.value = null
    if (!appId.value && apps.value.length > 0) {
      appId.value = apps.value[0]!.app_id
    }
    return
  }
  resetForm()
})

// 表和一句话二选一：后填的把先填的清掉，免得界面看着像两件事、提交时只做了其中一件
watch(usingWords, (active) => {
  if (!active) {
    return
  }
  rawPlan.value = null
  tableFile.value = null
  selectedFileName.value = ''
})

const TABLE_FILE_RE = /\.(csv|xlsx)$/i

function readFileAsDataURL(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error ?? new Error('read failed'))
    reader.readAsDataURL(file)
  })
}

async function handleFileChange(event: Event) {
  formError.value = null
  tableWarnings.value = []
  importedPlan.value = null
  generatedCsv.value = ''
  modelUsage.value = {}
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (!file) {
    selectedFileName.value = ''
    rawPlan.value = null
    tableFile.value = null
    return
  }
  selectedFileName.value = file.name
  words.value = ''
  if (TABLE_FILE_RE.test(file.name)) {
    // 表怎么读、列名怎么认、入口合不合法都在后端 pointcheck.table 里，前端只负责把字节送过去
    try {
      tableFile.value = { fileName: file.name, tableB64: await readFileAsDataURL(file) }
      rawPlan.value = null
    } catch (error) {
      tableFile.value = null
      formError.value = error instanceof Error ? error.message : String(error)
    }
    return
  }
  tableFile.value = null
  try {
    const text = await file.text()
    const parsed = JSON.parse(text) as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error(t('tests.import.errors.invalidJson'))
    }
    const cases = (parsed as { cases?: unknown }).cases
    if (!Array.isArray(cases)) {
      throw new Error(t('tests.import.errors.missingRequiredFields'))
    }
    if (cases.length === 0) {
      throw new Error(t('tests.import.errors.emptyCases'))
    }
    const firstCase = cases[0]
    if (!firstCase || typeof firstCase !== 'object' || Array.isArray(firstCase)) {
      throw new Error(t('tests.import.errors.missingRequiredFields'))
    }
    const draft = firstCase as { title?: unknown, intent?: unknown, runner_goal?: unknown }
    if (
      typeof draft.title !== 'string'
      || typeof draft.intent !== 'string'
      || typeof draft.runner_goal !== 'string'
      || !draft.title.trim()
      || !draft.intent.trim()
      || !draft.runner_goal.trim()
    ) {
      throw new Error(t('tests.import.errors.missingRequiredFields'))
    }
    rawPlan.value = parsed as Record<string, unknown>
  } catch (error) {
    rawPlan.value = null
    if (error instanceof Error) {
      formError.value = error.message
    } else {
      formError.value = String(error)
    }
  }
}

async function handleSubmit() {
  if (submitDisabled.value) {
    return
  }
  if (importedPlan.value) {
    await goPlan(importedPlan.value)
    return
  }
  formError.value = null
  if (usingWords.value) {
    await submitFromWords()
    return
  }
  if (tableFile.value) {
    await submitTable(tableFile.value)
    return
  }
  if (rawPlan.value == null) {
    return
  }
  try {
    const result = await importMutation.mutateAsync({
      app_id: appId.value.trim(),
      name: planName.value.trim(),
      file_name: selectedFileName.value || null,
      raw_plan: rawPlan.value,
    })
    await goPlan({ appId: result.app_id, planId: result.plan_id })
  } catch (error) {
    formError.value = describeError(error)
  }
}

async function submitTable(file: { fileName: string, tableB64: string }) {
  try {
    const result = await tableImportMutation.mutateAsync({
      app_id: appId.value.trim(),
      name: planName.value.trim(),
      file_name: file.fileName,
      table_b64: file.tableB64,
    })
    const warnings = result.warnings ?? []
    if (warnings.length > 0) {
      // plan 已经落库：把弹窗留下让人读完警告，主按钮改成"去看这个 plan"，点它只跳转
      importedPlan.value = { appId: result.app_id, planId: result.plan_id }
      tableWarnings.value = warnings
      return
    }
    await goPlan({ appId: result.app_id, planId: result.plan_id })
  } catch (error) {
    formError.value = describeError(error)
  }
}

async function submitFromWords() {
  try {
    const result = await fromWordsMutation.mutateAsync({
      app_id: appId.value.trim(),
      words: words.value.trim(),
      name: planName.value.trim(),
    })
    generatedCsv.value = result.table_csv ?? ''
    modelUsage.value = result.model_usage ?? {}
    const warnings = result.warnings ?? []
    if (warnings.length > 0) {
      importedPlan.value = { appId: result.app_id, planId: result.plan_id }
      tableWarnings.value = warnings
      return
    }
    await goPlan({ appId: result.app_id, planId: result.plan_id })
  } catch (error) {
    formError.value = describeError(error)
  }
}

async function goPlan(target: { appId: string, planId: string }) {
  emit('close')
  await router.push(`/tests/plans/${encodeURIComponent(target.appId)}/${encodeURIComponent(target.planId)}`)
}

function describeError(error: unknown) {
  if (error instanceof LocalApiClientError) {
    return translateErrorCode(error.code, error.message)
  }
  if (error instanceof Error) {
    return error.message
  }
  return String(error)
}

function downloadGeneratedTable() {
  if (!generatedCsv.value) {
    return
  }
  // 带 BOM：这张表多半要进 Excel 改，而 Excel 只认这种写法才不乱码（和后端模板同一份口径）
  const blob = new Blob([`\ufeff${generatedCsv.value}`], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `${planName.value.trim() || 'pointcheck'}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

function handleClose() {
  emit('close')
}

function resetForm() {
  planName.value = ''
  formError.value = null
  selectedFileName.value = ''
  rawPlan.value = null
  tableFile.value = null
  tableWarnings.value = []
  importedPlan.value = null
  words.value = ''
  generatedCsv.value = ''
  modelUsage.value = {}
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[80] flex items-center justify-center px-4">
      <button type="button" class="absolute inset-0 bg-surface-overlay/60 backdrop-blur-sm" @click="handleClose" />
      <div class="relative z-[81] grid w-full max-w-2xl gap-5 rounded-2xl border border-border bg-surface-default p-6 shadow-panel">
        <div class="grid gap-1">
          <h2 class="text-lg font-semibold text-text-primary">{{ t('tests.import.dialog.title') }}</h2>
          <p class="text-sm text-text-secondary">{{ t('tests.import.dialog.description') }}</p>
        </div>

        <UiField :label="t('tests.import.fields.name')">
          <UiInput v-model="planName" :placeholder="t('tests.import.placeholders.name')" />
        </UiField>

        <UiField :label="t('tests.import.fields.appId')">
          <UiSelect v-model="appId" :options="appOptions" :placeholder="t('tests.import.placeholders.appId')" :disabled="appsQuery.isFetching.value || apps.length === 0" />
        </UiField>

        <UiField :label="t('tests.import.fields.file')">
          <div class="grid gap-2">
            <input
              class="block w-full rounded-xl border border-border bg-surface-default px-3 py-2 text-sm text-text-primary file:mr-3 file:rounded-lg file:border-0 file:bg-accent-soft file:px-3 file:py-2 file:text-sm file:font-medium file:text-accent hover:border-border-strong"
              type="file"
              accept=".csv,text/csv,.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,.json,application/json"
              @change="handleFileChange"
            >
            <p v-if="selectedFileName" class="text-xs text-text-secondary">{{ selectedFileName }}</p>
          </div>
        </UiField>

        <UiField
          :label="t('tests.import.fields.words')"
          :hint="t('tests.import.hints.words')"
          :description="t('tests.import.descriptions.words')"
        >
          <UiTextarea
            v-model="words"
            :rows="3"
            :placeholder="t('tests.import.placeholders.words')"
            :disabled="fromWordsMutation.isPending.value"
          />
        </UiField>

        <AppEmptyState
          v-if="generatedCsv"
          :title="t('tests.import.generatedTitle')"
          :description="t('tests.import.generatedDescription', {
            requests: modelUsage.requests ?? 0,
            tokens: modelUsage.total_tokens ?? 0,
          })"
        />

        <AppEmptyState
          v-if="appsErrorMessage"
          :title="t('tests.import.errorTitle')"
          :description="appsErrorMessage"
        />

        <AppEmptyState
          v-else-if="!appsQuery.isFetching.value && apps.length === 0"
          :title="t('tests.import.emptyAppsTitle')"
          :description="t('tests.import.emptyAppsDescription')"
        />

        <AppEmptyState
          v-if="formError"
          :title="t('tests.import.errorTitle')"
          :description="formError"
        />

        <AppEmptyState
          v-if="tableWarnings.length"
          :title="t('tests.import.tableWarningTitle')"
          :description="tableWarnings.join('；')"
        />

        <div class="flex flex-wrap justify-end gap-3">
          <UiButton v-if="generatedCsv" type="button" variant="secondary" @click="downloadGeneratedTable">
            {{ t('tests.import.actions.downloadTable') }}
          </UiButton>
          <UiButton type="button" variant="secondary" @click="handleClose">
            {{ t('tests.import.actions.cancel') }}
          </UiButton>
          <UiButton type="button" variant="primary" :disabled="submitDisabled" @click="handleSubmit">
            {{ submitLabel }}
          </UiButton>
        </div>
      </div>
    </div>
  </Teleport>
</template>
