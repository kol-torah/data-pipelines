import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { QueryKey } from '@tanstack/react-query'
import { ensureCached } from '../api/lessonAudio'

/** Offers to fetch the lesson's file; then `queryKey`, the page's own data, is read again. */
export function NotCached({ lessonId, queryKey }: { lessonId: number; queryKey: QueryKey }) {
  const queryClient = useQueryClient()
  const fetching = useMutation({
    mutationFn: () => ensureCached(lessonId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey }),
  })
  return (
    <p className="kt-meta">
      הקובץ אינו במטמון המקומי.{' '}
      <button type="button" className="kt-btn" disabled={fetching.isPending} onClick={() => fetching.mutate()}>
        {fetching.isPending ? 'מוריד...' : 'הורד מהדלי'}
      </button>
      {fetching.error && <span className="kt-error"> {fetching.error.message}</span>}
    </p>
  )
}
