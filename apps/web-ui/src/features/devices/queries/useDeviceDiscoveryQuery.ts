import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useQuery } from '@tanstack/vue-query'

import { listDeviceDiscovery } from '@/shared/api/recording'
import { DEFAULT_QUERY_STALE_TIME_MS } from '@/shared/query/defaults'
import { deviceKeys } from './deviceKeys'

export function useDeviceDiscoveryQuery(platform: MaybeRefOrGetter<string>) {
  return useQuery({
    queryKey: computed(() => [...deviceKeys.all, 'discovery', toValue(platform)] as const),
    queryFn: () => listDeviceDiscovery(toValue(platform) === 'all' ? undefined : toValue(platform)),
    staleTime: DEFAULT_QUERY_STALE_TIME_MS,
  })
}
