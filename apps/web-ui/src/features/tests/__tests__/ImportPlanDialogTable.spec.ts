import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { VueQueryPlugin } from '@tanstack/vue-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { typedViFn } from '@/shared/testing/typedViFn'

import ImportPlanDialog from '../components/ImportPlanDialog.vue'
import { i18n, setLocale } from '@/shared/i18n'
import { queryClient } from '@/shared/query/queryClient'

const pushMock = typedViFn(async () => undefined)
const mutateAsyncMock = typedViFn()

vi.mock('vue-router', () => ({
  useRouter: () => ({
    push: pushMock,
  }),
}))

vi.mock('@/features/apps/queries/useAppsQuery', () => ({
  useAppsQuery: () => ({
    data: ref([
      {
        app_id: 'demo-app',
        platform: 'android',
        entry_identity: 'com.example.demo',
        introduction_exists: true,
        plan_count: 0,
        case_count: 0,
      },
    ]),
    error: ref(null),
    isFetching: ref(false),
  }),
}))

vi.mock('../queries/useTableImportMutation', () => ({
  useTableImportMutation: () => ({
    isPending: ref(false),
    mutateAsync: mutateAsyncMock,
  }),
}))

function mountDialog() {
  return mount(ImportPlanDialog, {
    props: {
      open: true,
    },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
      stubs: {
        Teleport: true,
        UiInput: {
          props: ['modelValue'],
          emits: ['update:modelValue'],
          template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
        },
        UiSelect: {
          props: ['modelValue', 'options'],
          emits: ['update:modelValue'],
          template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><option v-for="option in options" :key="option.value" :value="option.value">{{ option.label }}</option></select>',
        },
      },
    },
  })
}

async function pickTableFile(wrapper: ReturnType<typeof mountDialog>, file: File) {
  const inputs = wrapper.findAll('input')
  await inputs[0]!.setValue('settings 点检')
  await wrapper.find('select').setValue('demo-app')
  const fileInput = inputs[1]!
  Object.defineProperty(fileInput.element, 'files', {
    value: [file],
    configurable: true,
  })
  await fileInput.trigger('change')
  // jsdom 的 FileReader.onload 是宏任务，flushPromises 只清微任务，等不到 base64
  await vi.waitFor(() => {
    expect(wrapper.find('.primary-button').attributes('disabled')).toBeUndefined()
  })
  return fileInput
}

const XLSX_HEAD = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x14, 0x00, 0x06, 0x00, 0xc3, 0xa4])

describe('ImportPlanDialog with a pointcheck table', () => {
  beforeEach(() => {
    setLocale('en-US')
    queryClient.clear()
    pushMock.mockReset()
    mutateAsyncMock.mockReset()
  })

  it('sends the CSV as base64 without parsing it in the browser', async () => {
    mutateAsyncMock.mockResolvedValue({ app_id: 'demo-app', plan_id: 'plan-csv', warnings: [] })

    const wrapper = mountDialog()
    await pickTableFile(wrapper, new File(
      ['编号,点检项,预期结果\r\n001,亮度,页面显示"亮度"\r\n'],
      'settings.csv',
      { type: 'text/csv' },
    ))
    // 关键：CSV 不在前端 JSON.parse，也不校验 cases，只把字节交给后端读表
    expect(wrapper.text()).not.toContain('The file is missing required fields')

    await wrapper.find('.primary-button').trigger('click')
    await flushPromises()

    const payload = mutateAsyncMock.mock.calls[0]![0] as unknown as Record<string, unknown>
    expect(payload).toMatchObject({ app_id: 'demo-app', name: 'settings 点检', file_name: 'settings.csv' })
    expect(String(payload.table_b64)).toMatch(/^data:text\/csv;base64,/)
    expect(Buffer.from(String(payload.table_b64).split('base64,')[1]!, 'base64').toString())
      .toContain('点检项')
    expect(wrapper.emitted('close')).toBeTruthy()
    expect(pushMock).toHaveBeenCalledWith('/tests/plans/demo-app/plan-csv')
  })

  it('keeps the dialog open on table warnings and only imports once', async () => {
    mutateAsyncMock.mockResolvedValue({
      app_id: 'demo-app',
      plan_id: 'plan-warn',
      warnings: ['表里没有“预期结果”列：这些行只能靠模型判或留人工'],
    })

    const wrapper = mountDialog()
    await pickTableFile(wrapper, new File(
      ['编号,点检项\r\n001,亮度\r\n'],
      'settings.csv',
      { type: 'text/csv' },
    ))
    await wrapper.find('.primary-button').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('表里没有“预期结果”列')
    expect(wrapper.text()).toContain('Plan imported, but the table needs a look')
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(pushMock).not.toHaveBeenCalled()
    expect(wrapper.find('.primary-button').text()).toBe('Open plan')

    await wrapper.find('.primary-button').trigger('click')
    await flushPromises()

    expect(mutateAsyncMock).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('close')).toBeTruthy()
    expect(pushMock).toHaveBeenCalledWith('/tests/plans/demo-app/plan-warn')
  })

  it('routes a .xlsx to the same endpoint and keeps the bytes intact', async () => {
    mutateAsyncMock.mockResolvedValue({ app_id: 'demo-app', plan_id: 'plan-xlsx', warnings: [] })

    const wrapper = mountDialog()
    // 文件选择框不能再只认 .json/.csv：上游原来把 accept 钉死在 .json 上
    expect(wrapper.findAll('input')[1]!.attributes('accept')).toContain('.xlsx')
    await pickTableFile(wrapper, new File([XLSX_HEAD], 'settings.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    }))
    await wrapper.find('.primary-button').trigger('click')
    await flushPromises()

    const payload = mutateAsyncMock.mock.calls[0]![0] as unknown as Record<string, unknown>
    expect(String(payload.table_b64)).toMatch(/^data:application\/vnd\.openxmlformats.*;base64,/)
    // 二进制不能被读成文本再坏掉：解回来还得是 zip 头
    expect(Array.from(Buffer.from(String(payload.table_b64).split('base64,')[1]!, 'base64').subarray(0, 4)))
      .toEqual([0x50, 0x4b, 0x03, 0x04])
    expect(wrapper.text()).not.toContain('The file is missing required fields')
    expect(pushMock).toHaveBeenCalledWith('/tests/plans/demo-app/plan-xlsx')
  })
})
