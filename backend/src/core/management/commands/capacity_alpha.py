"""
capacity_alpha — ¿Hasta qué tamaño le queda alfa a esta estrategia?

    python manage.py capacity_alpha --strategy 12
    python manage.py capacity_alpha --strategy 12 --json
    python manage.py capacity_alpha --portfolio size --alpha 30

Re-ejecuta una estrategia guardada, mide su alfa contra los factores de cripto
(Liu-Tsyvinski-Wu, 2022) y le resta el impacto de ejecución a cada patrimonio con
el modelo de raíz cuadrada. Imprime la curva y el techo: el patrimonio por encima
del cual el coste de ejecutar se come el alfa, o la orden deja de caber en el
volumen diario.

Es la integración que `info/ineficiencias.md` (1.347) pone en primer lugar: la
ventaja del capital pequeño es de capacidad, y una ventaja de capacidad solo se
puede operar sin destruirla si se sabe hasta dónde llega.

Los dos modos, y por qué el mismo comando
─────────────────────────────────────────
`--strategy` dimensiona UNA estrategia sobre la liquidez de su activo, con la
rotación real que negoció en el backtest. `--portfolio` dimensiona una CARTERA DE
FACTORES larga-corta, con el volumen y la rotación de cada pata medidos sobre el
panel: ahí la pata de los activos pequeños pone casi todo el peaje, y promediar la
liquidez del universo lo escondería.

Son la misma aritmética —coste anual `K·√A`, techo `(α/K)²`— sobre dos objetos
distintos, así que viven en el mismo comando y en el mismo módulo de dominio. Hubo
un momento en que fueron dos módulos con nombres que se confundían
(`capacity_alpha` y `alpha_capacity`); consolidarlos fue arreglar un defecto, no
una preferencia de estilo.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core.application.use_cases.capacity_alpha import DEFAULT_DAYS, CapacityAlphaUseCase


class Command(BaseCommand):
    help = ("Alfa de una estrategia contra los factores de cripto, neta del impacto "
            "de ejecución a cada tamaño, y el techo donde desaparece.")

    def add_arguments(self, parser):
        parser.add_argument("--strategy", type=int, default=None,
                            help="ID de StrategyDefinition. Dimensiona ESA "
                                 "estrategia con su rotación real del backtest.")
        parser.add_argument("--portfolio", default=None, choices=("size", "mom"),
                            help="Dimensiona una CARTERA DE FACTORES larga-corta "
                                 "ordenada por esta característica, con el volumen "
                                 "y la rotación de cada pata medidos del panel.")
        parser.add_argument("--alpha", type=float, default=None,
                            help="Solo con --portfolio: alfa anual HIPOTÉTICA en %%, "
                                 "para responder «¿hasta qué tamaño aguantaría un "
                                 "alfa así en este universo?».")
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
        if bool(options["strategy"]) == bool(options["portfolio"]):
            raise CommandError(
                "Hay que elegir exactamente un objeto a dimensionar: --strategy "
                "para una estrategia concreta, o --portfolio para una cartera de "
                "factores. No son intercambiables ni se combinan.")
        if options["alpha"] is not None:
            if options["strategy"]:
                raise CommandError(
                    "--alpha solo tiene sentido con --portfolio. Una estrategia "
                    "trae su propio alfa medido; sustituirlo por uno supuesto "
                    "produciría una cifra que parece medida y no lo es.")
            if not -100 < options["alpha"] < 1000:
                raise CommandError("El alfa hipotética ha de estar entre -100 y "
                                   "1000 %.")

        if options["portfolio"]:
            report = self._portfolio(options)
        else:
            report = CapacityAlphaUseCase().execute(
                options["strategy"], days=options["days"],
                universe_size=options["universe"])
            if report.get("error") == "not_found":
                raise CommandError(report["note"])

        if options["json"]:
            self.stdout.write(json.dumps(report, indent=2, ensure_ascii=False,
                                         default=str))
        elif options["portfolio"]:
            self._render_portfolio(report)
        else:
            self._render(report)

    # ------------------------------------------------------------------
    # Modo cartera de factores
    # ------------------------------------------------------------------

    @staticmethod
    def _portfolio(options: dict) -> dict:
        from core.application.use_cases.factor_study import FactorStudyUseCase
        from core.domain.services import capacity_alpha as cap

        estudio = FactorStudyUseCase()
        panel, cobertura = estudio._build_panel(
            None, options["days"], options["universe"] or 25)
        if panel is None or panel.empty:
            return {"available": False, "coverage": cobertura,
                    "note": ("Sin panel en el almacén OHLCV: el techo se calcula "
                             "sobre el mismo panel que los factores, así que "
                             "primero hay que ingerir histórico diario.")}

        patas = cap.legs_from_panel(panel, options["portfolio"])
        if not patas.get("available"):
            return {"available": False, "coverage": cobertura, "legs": patas,
                    "note": patas.get("note")}

        if options["alpha"] is None:
            return {
                "available": False,
                "coverage": cobertura,
                "legs": patas,
                "note": ("Sin alfa que dimensionar. El techo responde «hasta qué "
                         "tamaño aguanta ESTA ventaja», así que hace falta una: "
                         "pásala con --alpha para explorar la pregunta inversa, o "
                         "dimensiona una estrategia concreta con --strategy, que "
                         "trae su alfa medido."),
            }

        # El alfa hipotética entra con la forma que espera el dominio, y con un t
        # que NO permite recuperar un error estándar: no lo hay, porque no se ha
        # estimado nada. Así el techo prudente sale ausente en vez de inventado.
        hipotetica = {
            "available": True,
            "verdict": "ALFA",
            "alpha_annualized_pct": options["alpha"],
            "alpha_t": None,
            "note": "Alfa hipotética suministrada por el operador.",
        }
        informe = cap.portfolio_capacity(hipotetica, patas["legs"])
        informe.update({
            "coverage": cobertura,
            "sort": options["portfolio"],
            "legs_measured": patas["measured"],
            "legs_note": patas["note"],
            "alpha_is_hypothetical": True,
        })
        return informe

    def _render_portfolio(self, informe: dict) -> None:
        w = self.stdout.write
        w("")
        w(self.style.MIGRATE_HEADING(
            f"Techo de capacidad · cartera de factores por "
            f"{informe.get('sort', '?')}"))

        if not informe.get("available"):
            w(self.style.WARNING("  SIN TECHO"))
            w(f"  {informe.get('note', '')}")
            medidas = (informe.get("legs") or {}).get("measured")
            if medidas:
                w("")
                w("  PATAS MEDIDAS (aunque no haya alfa que dimensionar)")
                self._legs_table(medidas)
            return

        if informe.get("alpha_is_hypothetical"):
            w(self.style.WARNING(
                "  El alfa es HIPOTÉTICA: esto responde «si tuvieras este alfa, "
                "hasta dónde aguantaría», no «tienes este alfa». Y sin alfa "
                "estimado no hay error estándar, así que no hay techo prudente."))

        w(f"  alfa bruta {informe['gross_alpha_pct']:.2f} % anual")
        w("")
        w("  PATAS MEDIDAS")
        self._legs_table(informe.get("legs_measured") or {})

        w("")
        w("  TECHOS")
        techo = informe.get("ceiling_usd")
        w(f"    efectivo ....... {techo:>16,.0f} USD   "
          f"(ata: {informe.get('ceiling_binding')})"
          if techo is not None else "    efectivo ....... sin alfa demostrado")
        prudente = informe.get("prudent_ceiling_usd")
        if prudente is not None:
            w(f"    prudente ....... {prudente:>16,.0f} USD   "
              f"(extremo inferior del alfa al 95 %)")
        ejec = informe.get("execution_ceiling_usd")
        if ejec is not None:
            w(f"    ejecutabilidad . {ejec:>16,.0f} USD   "
              f"(participación máxima por orden)")

        w("")
        w("  LA CURVA")
        for p in informe.get("curve", []):
            ok = p["net_alpha_pct"] > 0 and p["feasible"]
            linea = (f"    {'✓' if ok else '✗'} {p['aum_usd']:>14,.0f} USD   "
                     f"coste {p['annual_cost_pct']:>8.3f} %   "
                     f"neta {p['net_alpha_pct']:>9.3f} %")
            w(linea if ok else self.style.WARNING(linea))

        w("")
        w(f"  {informe.get('note', '')}")

    def _legs_table(self, medidas: dict) -> None:
        for nombre, m in medidas.items():
            self.stdout.write(
                f"    {nombre:<12} volumen/día {m['adv_usd']:>15,.0f} USD   "
                f"vol {m['daily_volatility']:.4f}   {m['n_assets']:>2} activos   "
                f"rotación {m['turnover_per_year']:>6.1f}×/año")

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
