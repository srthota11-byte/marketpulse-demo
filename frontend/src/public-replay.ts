export interface ReplayMark {
  day: string
  slot: number
  equity: number
  benchmark: number
  cash: number
  gross: number
}

export function replaySummary(initial: number, marks: ReplayMark[]) {
  let peak = initial
  let maximumDrawdown = 0
  const series = marks.map((mark) => {
    peak = Math.max(peak, mark.equity)
    const drawdown = 100 * (1 - mark.equity / peak)
    maximumDrawdown = Math.max(maximumDrawdown, drawdown)
    return {
      ...mark,
      drawdown_pct: drawdown,
      cumulative_pct: 100 * (mark.equity / initial - 1),
    }
  })
  return { series, net: series.at(-1)?.cumulative_pct ?? 0, drawdown: maximumDrawdown }
}
