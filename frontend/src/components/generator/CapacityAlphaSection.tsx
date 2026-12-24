/**
 * components/generator/CapacityAlphaSection.tsx — Hasta qué tamaño le queda alfa.
 *
 * Sección del dossier (estética de papel). Enseña una sola curva: el alfa de la
 * estrategia contra los factores de cripto, neta del impacto de ejecución a cada
 * patrimonio, y el punto donde cruza cero.
 *
 * Tres reglas de presentación que no se negocian:
 *   · Sin alfa demostrado no se pinta ningún techo, aunque la curva se enseñe:
 *     el techo de un alfa que no existe se leería como una promesa.
 *   · El techo prudente va al lado del central, porque depende del CUADRADO del
 *     alfa y hereda su incertidumbre amplificada.
 *   · Cuando no se puede medir, se dice en qué etapa se paró y por qué.
 */

import type { CapacityAlphaPoint, CapacityAlphaReport } from '@/services/strategyGeneratorService'

function money(usd: number): string {
  if (usd >= 1e9) return `${(usd / 1e9).toLocaleString('es-ES', { maximumFractionDigits: 1 })} mil M$`
  if (usd >= 1e6) return `${(usd / 1e6).toLocaleString('es-ES', { maximumFractionDigits: 1 })} M$`
  if (usd >= 1e3) return `${(usd / 1e3).toLocaleString('es-ES', { maximumFractionDigits: 0 })} k$`
  return `${usd.toLocaleString('es-ES', { maximumFractionDigits: 0 })} $`
}

function pct(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)} %`
}

const STAGE_LABEL: Record<string, string> = {
  rerun: 'No se pudo re-ejecutar la estrategia',
  sample: 'No hay semanas suficientes',
  factors: 'No se pudieron construir los factores',
}

/** Curva de alfa neta frente al patrimonio, en escala logarítmica. */
function NetAlphaChart({ curve, showLow }: Readonly<{ curve: CapacityAlphaPoint[]; showLow: boolean }>) {
  if (curve.length < 2) return null
  const W = 560, H = 130, PADX = 34, PADY = 10
  const xs = curve.map((p) => Math.log10(p.aum_usd))
  const ys = curve.flatMap((p) => [p.net_alpha_pct, ...(showLow && p.net_alpha_low_pct != null ? [p.net_alpha_low_pct] : [])])
  const xmin = Math.min(...xs), xmax = Math.max(...xs)
  const ymin = Math.min(0, ...ys), ymax = Math.max(0, ...ys)
  const yr = ymax - ymin || 1
  const X = (v: number) => PADX + ((v - xmin) / (xmax - xmin || 1)) * (W - PADX - 8)
  const Y = (v: number) => PADY + (1 - (v - ymin) / yr) * (H - PADY * 2)
  const line = (vals: (number | null)[]) => vals
    .map((v, i) => (v == null ? null : `${X(xs[i]).toFixed(1)},${Y(v).toFixed(1)}`))
    .filter(Boolean).join(' ')

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img"
      aria-label="Alfa neta frente al patrimonio gestionado">
      <line x1={PADX} x2={W - 8} y1={Y(0)} y2={Y(0)} stroke="#94a3b8" strokeDasharray="3 3" />
      <text x={2} y={Y(0) + 3} fontSize={9} fill="#64748b">0 %</text>
      {showLow && (
        <polyline points={line(curve.map((p) => p.net_alpha_low_pct))} fill="none"
          stroke="#d97706" strokeWidth={1.5} strokeDasharray="4 3" />
      )}
      <polyline points={line(curve.map((p) => p.net_alpha_pct))} fill="none"
        stroke="#0f172a" strokeWidth={2} strokeLinejoin="round" />
      {curve.map((p, i) => (
        <circle key={p.aum_usd} cx={X(xs[i])} cy={Y(p.net_alpha_pct)} r={2.5}
          fill={p.feasible ? '#0f172a' : '#cbd5e1'} />
      ))}
    </svg>
  )
}

export default function CapacityAlphaSection({ report, loading, error }: Readonly<{
  report: CapacityAlphaReport | null
  loading?: boolean
  error?: string
}>) {
  if (loading) {
    return <p className="text-xs text-slate-500">Re-ejecutando la estrategia y construyendo los factores…</p>
  }
  if (error) return <p className="text-xs text-red-700">{error}</p>
  if (!report) return null

  if (!report.available) {
    return (
      <div className="text-xs text-slate-600">
        <p className="font-semibold text-slate-700">
          {report.stage ? STAGE_LABEL[report.stage] ?? 'No se pudo medir' : 'No se pudo medir'}
        </p>
        <p className="mt-1 leading-relaxed">{report.note}</p>
      </div>
    )
  }

  const a = report.alpha ?? {}
  const c = report.capacity ?? { available: false }
  const curve = c.curve ?? []
  const demostrado = a.verdict === 'ALFA'
  const hayBajo = curve.some((p) => p.net_alpha_low_pct != null) && demostrado

  return (
    <div>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-3 text-[11px]">
        <div>
          <p className="text-[9px] uppercase text-slate-500">Alfa vs factores</p>
          <p className={`font-mono font-semibold ${demostrado ? 'text-emerald-700' : 'text-slate-500'}`}>
            {pct(a.alpha_annualized_pct)} <span className="font-normal text-slate-500">t = {a.alpha_t?.toFixed(2) ?? '—'}</span>
          </p>
        </div>
        <div>
          <p className="text-[9px] uppercase text-slate-500">Techo</p>
          <p className="font-mono font-semibold">
            {c.ceiling_usd != null ? money(c.ceiling_usd) : '—'}
            {c.ceiling_binding === 'EXECUTION' && (
              <span className="font-normal text-slate-500" title="Lo fija el límite de participación sobre el volumen diario"> (ejecución)</span>
            )}
          </p>
        </div>
        <div>
          <p className="text-[9px] uppercase text-slate-500">Techo prudente</p>
          <p className="font-mono font-semibold text-amber-700">
            {c.prudent_ceiling_usd != null ? money(c.prudent_ceiling_usd) : '—'}
          </p>
        </div>
        <div>
          <p className="text-[9px] uppercase text-slate-500">Rotación</p>
          <p className="font-mono">{c.turnover_per_year != null ? `${c.turnover_per_year.toFixed(1)}×/año` : '—'}</p>
        </div>
      </div>

      <NetAlphaChart curve={curve} showLow={hayBajo} />

      <table className="w-full text-[11px] mt-2">
        <thead>
          <tr className="text-left text-[9px] uppercase text-slate-500 border-b border-slate-300">
            <th className="py-1">Patrimonio</th><th>Impacto/orden</th><th>Coste/año</th>
            <th>Alfa neta</th>{hayBajo && <th>Prudente</th>}
          </tr>
        </thead>
        <tbody>
          {curve.map((p) => (
            <tr key={p.aum_usd} className={`border-b border-dotted border-slate-200 ${p.feasible ? '' : 'text-slate-400'}`}>
              <td className="py-1 font-mono">
                {money(p.aum_usd)}
                {!p.feasible && <span title="La orden pasaría del límite de participación sobre el volumen diario"> ⚠</span>}
              </td>
              <td className="font-mono">{p.impact_bps_per_order.toFixed(1)} bps</td>
              <td className="font-mono">{p.annual_cost_pct.toFixed(2)} %</td>
              <td className={`font-mono ${p.net_alpha_pct >= 0 ? 'text-emerald-700' : 'text-red-700'}`}>{pct(p.net_alpha_pct)}</td>
              {hayBajo && (
                <td className={`font-mono ${(p.net_alpha_low_pct ?? -1) >= 0 ? 'text-emerald-700' : 'text-red-700'}`}>
                  {pct(p.net_alpha_low_pct)}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>

      <p className="text-[11px] text-slate-700 mt-3 leading-relaxed">{c.note}</p>
      <p className="text-[9px] text-slate-500 mt-2 leading-relaxed">
        {report.weeks} semanas emparejadas con los factores por su etiqueta ·
        impacto con el modelo de raíz cuadrada (γ = {c.gamma}), no con el libro de órdenes ·
        {report.rerun?.funding_included ? ' con' : ' sin'} coste de financiación.{' '}
        {report.survivorship_warning}
      </p>
    </div>
  )
}
