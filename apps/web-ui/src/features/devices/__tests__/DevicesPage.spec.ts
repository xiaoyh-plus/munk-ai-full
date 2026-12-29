import { computed, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import DevicesPage from '../pages/DevicesPage.vue'
import { setLocale, i18n } from '@/shared/i18n'

const devicesState = ref([
  {
    platform: 'ios',
    device_ref: 'sim-1',
    display_name: 'iPhone 16',
    kind: 'simulator',
    availability: 'available',
    is_booted: true,
    raw: { model: 'iPhone 16 Pro', os_version: '18.0' },
  },
  {
    platform: 'android',
    device_ref: 'emulator-5554',
    display_name: 'Pixel',
    kind: 'emulator',
    availability: 'busy',
    is_booted: false,
    raw: { model: 'Pixel 9' },
  },
])

const discoveryFailures = ref<Array<{ runtime: string, message: string }>>([])
const platformsState = ref(['android', 'ios', 'web'])

vi.mock('../queries/useDeviceDiscoveryQuery', () => ({
  useDeviceDiscoveryQuery: (platform: { value: string }) => ({
    data: computed(() => ({
      devices: devicesState.value.filter((item) => platform.value === 'all' || item.platform === platform.value),
      failures: discoveryFailures.value,
      platforms: platformsState.value,
    })),
    isFetching: ref(false),
    error: ref(null),
    refetch: async () => ({
      data: { devices: devicesState.value, failures: discoveryFailures.value, platforms: platformsState.value },
    }),
  }),
}))

describe('DevicesPage', () => {
  beforeEach(() => {
    setLocale('en-US')
    discoveryFailures.value = []
    platformsState.value = ['android', 'ios', 'web']
    devicesState.value = [
      {
        platform: 'ios',
        device_ref: 'sim-1',
        display_name: 'iPhone 16',
        kind: 'simulator',
        availability: 'available',
        is_booted: true,
        raw: { model: 'iPhone 16 Pro', os_version: '18.0' },
      },
      {
        platform: 'android',
        device_ref: 'emulator-5554',
        display_name: 'Pixel',
        kind: 'emulator',
        availability: 'busy',
        is_booted: false,
        raw: { model: 'Pixel 9' },
      },
    ]
  })

  it('renders devices and supports platform filtering', async () => {
    const wrapper = mount(DevicesPage, {
      global: {
        plugins: [i18n],
        stubs: ['RouterLink'],
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('iPhone 16')
    expect(wrapper.text()).toContain('Pixel')

    const buttons = wrapper.findAll('button')
    await buttons[2]!.trigger('click')

    expect(wrapper.text()).toContain('iPhone 16')
    expect(wrapper.text()).not.toContain('Pixel')
  })

  it('drops filter entries for platforms this install cannot drive', async () => {
    platformsState.value = ['android', 'ios']

    const wrapper = mount(DevicesPage, {
      global: {
        plugins: [i18n],
        stubs: ['RouterLink'],
      },
    })

    await flushPromises()

    const labels = wrapper.findAll('button').map((button) => button.text())
    expect(labels).toContain('All')
    expect(labels).toContain('Android')
    expect(labels).toContain('iOS')
    expect(labels).not.toContain('Web')
  })

  it('hides the platform filter entirely when one platform is installed', async () => {
    platformsState.value = ['android']
    devicesState.value = [
      {
        platform: 'android',
        device_ref: '1180245619',
        display_name: 'PAX A920',
        kind: 'real_device',
        availability: 'available',
        is_booted: true,
        raw: { model: 'A920' },
      },
    ]

    const wrapper = mount(DevicesPage, {
      global: {
        plugins: [i18n],
        stubs: ['RouterLink'],
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('PAX A920')
    const labels = wrapper.findAll('button').map((button) => button.text())
    expect(labels).not.toContain('All')
    expect(labels).not.toContain('Android')
  })

  it('renders empty state when filtered result is empty', async () => {
    devicesState.value = []

    const wrapper = mount(DevicesPage, {
      global: {
        plugins: [i18n],
        stubs: ['RouterLink'],
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('No devices available')
  })

  it('explains why a platform is missing from the list', async () => {
    discoveryFailures.value = [{ runtime: 'ios', message: 'ios device bridge build output missing' }]

    const wrapper = mount(DevicesPage, {
      global: {
        plugins: [i18n],
        stubs: ['RouterLink'],
      },
    })

    await flushPromises()

    expect(wrapper.text()).toContain('iOS is missing from this list')
    expect(wrapper.text()).toContain('ios device bridge build output missing')
  })
})
