import { useQuery } from '@tanstack/react-query'
import { getRun } from '../api/pipeline'

/** The latest audio run (pipelines/audio/progress.py), polled: every 5 s while it runs. */
export function useRun() {
  return useQuery({
    queryKey: ['pipeline', 'run'],
    queryFn: getRun,
    refetchInterval: (query) => (query.state.data?.status === 'running' ? 5_000 : 60_000),
  })
}
