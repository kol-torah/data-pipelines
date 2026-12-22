export interface OffsetStats {
  count: number
  meanMs: number
  // Sample standard deviation (n−1); null for a single measurement.
  sdMs: number | null
}

// Mean and spread of the signed clip offsets. Clips without an offset are left out;
// null when none has one.
export function offsetStats(offsetsMs: readonly (number | null)[]): OffsetStats | null {
  const measured = offsetsMs.filter((o): o is number => o !== null)
  const count = measured.length
  if (count === 0) return null
  const meanMs = measured.reduce((sum, o) => sum + o, 0) / count
  const sdMs = count > 1 ? Math.sqrt(measured.reduce((sum, o) => sum + (o - meanMs) ** 2, 0) / (count - 1)) : null
  return { count, meanMs, sdMs }
}
