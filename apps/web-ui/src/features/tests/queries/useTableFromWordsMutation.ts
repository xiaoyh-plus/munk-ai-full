import { useMutation, useQueryClient } from '@tanstack/vue-query'

import { generatePointcheckPlan } from '@/shared/api/tests'
import { homeKeys } from '@/features/home/queries/homeKeys'
import { testsKeys } from './testsKeys'

export function useTableFromWordsMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: generatePointcheckPlan,
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: homeKeys.summary() }),
        queryClient.invalidateQueries({ queryKey: testsKeys.plans({}) }),
      ])
    },
  })
}
