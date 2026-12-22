import { describe, expect, it } from 'vitest'
import { offsetStats } from './clipOffsets'

describe('offsetStats', () => {
  it('uses signed offsets and the sample standard deviation', () => {
    const stats = offsetStats([34, 28, -683, -134, 400])
    expect(stats?.count).toBe(5)
    expect(stats?.meanMs).toBeCloseTo(-71)
    expect(stats?.sdMs).toBeCloseTo(394.07, 1)
  })

  it('leaves out clips without an offset', () => {
    expect(offsetStats([null, 100])).toEqual({ count: 1, meanMs: 100, sdMs: null })
    expect(offsetStats([null])).toBeNull()
    expect(offsetStats([])).toBeNull()
  })
})
