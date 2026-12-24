"""
capacity_alpha — ¿Hasta qué tamaño le queda alfa a esta estrategia?

    python manage.py capacity_alpha --strategy 12
    python manage.py capacity_alpha --strategy 12 --json

Re-ejecuta una estrategia guardada, mide su alfa contra los factores de cripto
(Liu-Tsyvinski-Wu, 2022) y le resta el impacto de ejecución a cada patrimonio con
el modelo de raíz cuadrada. Imprime la curva y el techo: el patrimonio por encima
del cual el coste de ejecutar se come el alfa, o la orden deja de caber en el
volumen diario.

Es la integración que `info/ineficiencias.md` (1.347) pone en primer lugar: la
ventaja del capital pequeño es de capacidad, y una ventaja de capacidad solo se
puede operar sin destruirla si se sabe hasta dónde llega.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core.application.use_cases.capacity_alpha import DEFAULT_DAYS, CapacityAlphaUseCase


class Command(BaseCommand):
    help = ("Alfa de una estrategia contra los factores de cripto, neta del impacto "
            "de ejecución a cada tamaño, y el techo donde desaparece.")

    def add_arguments(self, parser):
        parser.add_argument("--strategy", type=int, required=True,
                            help="ID de StrategyDefinition.")
        parser.add_argument("--days", type=int, default=DEFAULT_DAYS,
                            help="Días de historia a cubrir en la re-ejecución.")
        parser.add_argument("--universe", type=int, default=None,
                            help="Activos del universo de factores.")
        parser.add_argument("--json", action="store_true",
                            help="Volcar el informe completo en JSON.")

    def handle(self, *args, **options):
        if options["universe"] is not None and options["universe"] < 10:
            raise CommandError(
                "Con menos de 10 activos un quintil tiene menos de dos miembros y "
                "el factor es ruido. El estudio se niega antes de producirlo.")

        report = CapacityAlphaUseCase().execute(
            options["strategy"], days=options["days"],
            universe_size=options["universe"])
        if report.get("error") == "not_found":
            raise CommandError(report["note"])

        if options["json"]:
            self.stdout.write(json.dumps(report, indent=2, ensure_ascii=False,
                                         default=str))
        else:
            self._render(report)

    def _render(self, report: dict) -> None:
        w = self.stdout.write
        w("")
        w(self.style.MIGRATE_HEADING(
            f"Alfa ajustada por capacidad · estrategia #{report.get('strategy_id')} "
            f"({report.get('symbol') or '—'} {report.get('interval') or ''})"))

        corrida = report.get("rerun") or {}
        if corrida:
            w(f"  re-ejecución: {corrida.get('candles')} velas · "
              f"{corrida.get('span_days')} días · {corrida.get('n_trades')} operaciones · "
              f"rotación {corrida.get('turnover_per_year') or 0:.1f}×/año · "
              f"funding {'sí' if corrida.get('funding_included') else 'no'}")

        if not report.get("available"):
            w(self.style.WARNING(f"  {report.get('note', '')}"))
            w("")
            return

        alfa = report.get("alpha") or {}
        estilo = self.style.SUCCESS if alfa.get("verdict") == "ALFA" else self.style.WARNING
        w("")
        w(estilo(f"  ALFA CONTRA FACTORES: {alfa.get('verdict')}"))
        w(f"    {alfa.get('alpha_annualized_pct', 0):+.2f} % anual   "
          f"t = {alfa.get('alpha_t', 0):+.2f}   R² = {alfa.get('r_squared')}   "
          f"({report.get('weeks')} semanas, emparejadas por {alfa.get('aligned_by')})")

        cap = report.get("capacity") or {}
        liq = report.get("liquidity") or {}
        w("")
        w(f"  LIQUIDEZ DIARIA: ADV {liq.get('adv_usd', 0):,.0f} USD · "
          f"σ diaria {liq.get('daily_volatility', 0) * 100:.2f} %")
        w("")
        w("  PATRIMONIO           COSTE/AÑO   ALFA NETA   (PRUDENTE)   EJECUTABLE")
        for p in cap.get("curve", []):
            bajo = p.get("net_alpha_low_pct")
            bajo_txt = f"{bajo:+8.2f} %" if bajo is not None else "      —  "
            w(f"    {p['aum_usd']:>14,.0f}   {p['annual_cost_pct']:>8.2f} %  "
              f"{p['net_alpha_pct']:+8.2f} %   {bajo_txt}    "
              f"{'sí' if p['feasible'] else 'NO'}")

        w("")
        if cap.get("ceiling_usd") is not None:
            w(self.style.SUCCESS(f"  TECHO: {cap['ceiling_usd']:,.0f} USD "
                                 f"(lo fija: {cap.get('ceiling_binding')})"))
        if cap.get("prudent_ceiling_usd") is not None:
            w(f"  TECHO PRUDENTE: {cap['prudent_ceiling_usd']:,.0f} USD")
        w(f"    {cap.get('note', '')}")

        w("")
        w("  SESGOS QUE NO SE PUEDEN ELIMINAR CON ESTOS DATOS")
        w(f"    {report.get('survivorship_warning', '')}")
        w("    El impacto sale del modelo de raíz cuadrada (γ = "
          f"{cap.get('gamma')}), no de una lectura del libro de órdenes.")
        w("")
