/**
 * CapacityAlphaSection.test.tsx — Hasta qué tamaño le queda alfa a la estrategia.
 *
 * Lo que esta sección no puede hacer: publicar un techo para un alfa que no se
 * distingue de cero, esconder el techo prudente cuando hay alfa, ni callarse por
 * qué no ha podido medir.
 */

import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import CapacityAlphaSection from './CapacityAlphaSection'
import type { CapacityAlphaReport } from '@/services/strategyGeneratorService'

function informe(conAlfa: boolean): CapacityAlphaReport {
  return {
    strategy_id: 7,
    symbol: 'SOL',
    interval: '1d',
    available: true,
    weeks: 96,
    rerun: { candles: 730, span_days: 729, n_trades: 30, turnover_per_year: 18, funding_included: true },
    alpha: {
      available: true,
      verdict: conAlfa ? 'ALFA' : 'SIN_ALFA',
      alpha_annualized_pct: conAlfa ? 14.2 : 6.1,
      alpha_t: conAlfa ? 3.1 : 1.1,
      r_squared: 0.42,
      aligned_by: 'period',
    },
    capacity: {
      available: true,
      alpha_verdict: conAlfa ? 'ALFA' : 'SIN_ALFA',
      gross_alpha_pct: conAlfa ? 14.2 : 6.1,
      turnover_per_year: 18,
      gamma: 0.8,
      curve: [
        { aum_usd: 1e3, order_notional_usd: 1e3, participation_pct: 0.001, impact_bps_per_order: 1.2,
          annual_cost_pct: 0.2, net_alpha_pct: 14.0, net_alpha_low_pct: 5.0, feasible: true },
        { aum_usd: 1e6, order_notional_usd: 1e6, participation_pct: 1.5, impact_bps_per_order: 40,
          annual_cost_pct: 7.2, net_alpha_pct: 7.0, net_alpha_low_pct: -2.0, feasible: true },
        { aum_usd: 1e8, order_notional_usd: 1e8, participation_pct: 150, impact_bps_per_order: 400,
          annual_cost_pct: 72, net_alpha_pct: -57.8, net_alpha_low_pct: -66.8, feasible: false },
      ],
      ceiling_usd: conAlfa ? 3_900_000 : null,
      ceiling_binding: conAlfa ? 'ALPHA' : null,
      prudent_ceiling_usd: conAlfa ? 420_000 : null,
      note: conAlfa
        ? 'Alfa de +14.20 % anual hasta unos 3,90 millones USD.'
        : 'El alfa bruta no se distingue de cero tras los factores, así que no hay techo que publicar.',
    },
    survivorship_warning: 'Los factores están medidos sobre supervivientes.',
  }
}

describe('CapacityAlphaSection', () => {
  it('con alfa demostrado enseña el techo y el techo prudente', () => {
    render(<CapacityAlphaSection report={informe(true)} />)
    expect(screen.getByText('3,9 M$')).toBeInTheDocument()
    expect(screen.getByText('420 k$')).toBeInTheDocument()
    // La columna prudente aparece porque hay alfa que acotar.
    expect(screen.getByText('Prudente')).toBeInTheDocument()
  })

  it('sin alfa demostrado no publica ningún techo', () => {
    render(<CapacityAlphaSection report={informe(false)} />)
    expect(screen.queryByText('3,9 M$')).not.toBeInTheDocument()
    expect(screen.queryByText('Prudente')).not.toBeInTheDocument()
    expect(screen.getByText(/no hay techo que publicar/)).toBeInTheDocument()
  })

  it('marca los tamaños que no caben en el volumen diario', () => {
    render(<CapacityAlphaSection report={informe(true)} />)
    expect(screen.getAllByTitle(/límite de participación/).length).toBeGreaterThan(0)
  })

  it('declara que el coste es un modelo y no el libro de órdenes', () => {
    render(<CapacityAlphaSection report={informe(true)} />)
    expect(screen.getByText(/no con el libro de órdenes/)).toBeInTheDocument()
    expect(screen.getByText(/supervivientes/)).toBeInTheDocument()
  })

  it('cuando no puede medir dice en qué etapa se paró y por qué', () => {
    render(
      <CapacityAlphaSection
        report={{ available: false, stage: 'sample', weeks: 4,
          note: 'La re-ejecución cubre 4 semanas completas y la regresión necesita al menos 20.' }}
      />,
    )
    expect(screen.getByText('No hay semanas suficientes')).toBeInTheDocument()
    expect(screen.getByText(/necesita al menos 20/)).toBeInTheDocument()
  })

  it('mientras calcula lo dice, y los errores se enseñan', () => {
    const { rerender } = render(<CapacityAlphaSection report={null} loading />)
    expect(screen.getByText(/Re-ejecutando/)).toBeInTheDocument()
    rerender(<CapacityAlphaSection report={null} error="No se pudo calcular la capacidad." />)
    expect(screen.getByText('No se pudo calcular la capacidad.')).toBeInTheDocument()
  })
})
