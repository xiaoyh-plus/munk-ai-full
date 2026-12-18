import { useMutation, useQueryClient } from '@tanstack/vue-query'

import { importPointcheckTable } from '@/shared/api/tests'
import { homeKeys } from '@/features/home/queries/homeKeys'
import { testsKeys } from './testsKeys'


export function useTableImportMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: importPointcheckTable,
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: homeKeys.summary() }),
        queryClient.invalidateQueries({ queryKey: testsKeys.plans({}) }),
      ])
    },
  })
}
