"""
alpha_capacity — ¿Hasta qué tamaño sobrevive el alfa a su propio coste?

    python manage.py alpha_capacity --sort size
    python manage.py alpha_capacity --sort mom --alpha 30 --json

Une las dos mitades que este motor medía por separado y nunca había juntado: el
**alfa** frente a los tres factores de cripto y el **coste de ejecutarla**. La
pregunta que decide si una ventaja es un negocio no la responde ninguna de las
dos sola — ¿a partir de qué nocional el coste se come el alfa?

Es la tesis del capital pequeño convertida en número. Una ventaja que existe
porque el activo es demasiado estrecho para un fondo es, por construcción, una
ventaja con techo; saber dónde está ese techo es la diferencia entre explotarla y
destruirla al crecer.

Qué se mide y qué se supone
──────────────────────────
Del panel del estudio de factores se MIDEN, por pata extrema de la ordenación:

  · el **ADV** (volumen en dólares semanal entre siete, con la mediana de los
    activos de la pata, no la media);
  · la **volatilidad diaria** de sus activos;
  · la **rotación** real entre rebalanceos, contada sobre la pertenencia a los
    quintiles. Es la que antes había que suponer y la que más mueve el resultado:
    una ordenación por tamaño renueva el 5–20 % de la pata y una por momento cerca
    del 80 %.

Lo único que queda como supuesto es el parámetro `gamma` del modelo de impacto,
que no está calibrado contra ejecuciones propias y así se declara.

El alfa
───────
Por defecto se toma del propio estudio de factores si se le pasa una serie de
estrategia. Sin ella no hay alfa que dimensionar, así que `--alpha` permite
responder la pregunta inversa, que es la útil al explorar: *«si tuviera un alfa
del X %, ¿hasta qué tamaño aguantaría en este universo?»*. Esa rama va marcada
como hipotética en la salida, porque un techo sobre un alfa supuesto no es una
medición.
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from core.domain.services import alpha_capacity as ac


class Command(BaseCommand):
    help = ("Techo de capital de una estrategia de factores: alfa neta del coste "
            "de ejecución a cada tamaño, con el ADV, la volatilidad y la rotación "
            "medidos por pata sobre el almacén propio.")

    def add_arguments(self, parser):
        parser.add_argument("--sort", default="size", choices=("size", "mom"),
                            help=("Característica de ordenación de los quintiles. "
                                  "`size` reproduce CSMB y `mom`, CMOM."))
        parser.add_argument("--days", type=int, default=500,
                            help="Días de velas diarias a leer por activo.")
        parser.add_argument("--universe", type=int, default=25,
                            help="Activos del universo, por capitalización.")
        parser.add_argument("--alpha", type=float, default=None,
                            help=("Alfa anual HIPOTÉTICA en %%, para responder "
                                  "«¿hasta qué tamaño aguantaría un alfa así?». "
                                  "Sin esto no hay alfa que dimensionar."))
        parser.add_argument("--json", action="store_true",
                            help="Volcar el informe completo en JSON.")

    def handle(self, *args, **options):
        if options["alpha"] is not None and not -100 < options["alpha"] < 1000:
            raise CommandError("El alfa hipotética ha de estar entre -100 y 1000 %.")
        if options["universe"] < 10:
            raise CommandError("Con menos de 10 activos un quintil no llega a dos "
                               "y la cartera larga-corta no es un factor.")

        informe = self._run(options)
        if options["json"]:
            self.stdout.write(json.dumps(informe, indent=2, ensure_ascii=False,
                                         default=str))
        else:
            self._render(informe)

    # ------------------------------------------------------------------

    @staticmethod
    def _run(options: dict) -> dict:
        from core.application.use_cases.factor_study import FactorStudyUseCase

        estudio = FactorStudyUseCase()
        panel, cobertura = estudio._build_panel(
            None, options["days"], options["universe"])
        if panel is None or panel.empty:
            return {"available": False, "coverage": cobertura,
                    "note": ("Sin panel en el almacén OHLCV: el techo se calcula "
                             "sobre el mismo panel que los factores, así que "
                             "primero hay que ingerir histórico diario.")}

        patas = ac.legs_from_panel(panel, options["sort"])
        if not patas.get("available"):
            return {"available": False, "coverage": cobertura, "legs": patas,
                    "note": patas.get("note")}

        alfa_pct = options["alpha"]
        if alfa_pct is None:
            return {
                "available": False,
                "coverage": cobertura,
                "legs": patas,
                "note": ("Sin alfa que dimensionar. El techo de capacidad responde "
                         "«hasta qué tamaño aguanta ESTA ventaja», así que hace "
                         "falta una: pásala con --alpha para explorar la pregunta "
                         "inversa, o ejecuta el estudio de factores con una serie "
                         "de estrategia."),
            }

        curva = ac.net_alpha_curve(alfa_pct / 100.0, patas["legs"])
        curva.update({
            "coverage": cobertura,
            "sort": options["sort"],
            "legs_measured": patas["measured"],
            "legs_note": patas["note"],
            "alpha_is_hypothetical": True,
            "limits": ac.self_note(),
        })
        return curva

    def _render(self, informe: dict) -> None:
        w = self.stdout.write
        w("")
        w(self.style.MIGRATE_HEADING(
            f"Techo de capacidad · ordenación por {informe.get('sort', '?')}"))

        if not informe.get("available"):
            w(self.style.WARNING("  SIN TECHO"))
            w(f"  {informe.get('note', '')}")
            medidas = (informe.get("legs") or {}).get("measured")
            if medidas:
                w("")
                w("  PATAS MEDIDAS (aunque no haya alfa que dimensionar)")
                self._legs(medidas)
            return

        if informe.get("alpha_is_hypothetical"):
            w(self.style.WARNING(
                "  El alfa es HIPOTÉTICA: este techo responde «si tuvieras este "
                "alfa, hasta dónde aguantaría», no «tienes este alfa»."))

        w(f"  alfa bruta {informe['gross_alpha_annual_pct']:.2f} % anual")
        w("")
        w("  TECHOS")
        # El techo de rentabilidad se marca cuando no describe una frontera
        # alcanzable: imprimir «3.011.730.849 USD» a secas, con el de
        # ejecutabilidad en 32.000, hace que se deje de creer el resto del informe.
        sufijo = ("" if informe.get("profitability_ceiling_informative", True)
                  else "   ← NO informativo: muy por encima del ejecutable")
        w(f"    rentabilidad ... {informe['profitability_ceiling_usd']:>14,.0f} USD"
          f"   (donde la alfa neta cruza cero){sufijo}")
        ejec = informe.get("executability_ceiling_usd")
        w(f"    ejecutabilidad . {ejec:>14,.0f} USD   (participación máxima en un día)"
          if ejec is not None else "    ejecutabilidad . no estimable")
        estilo = (self.style.ERROR if informe["binding_ceiling"] == "RENTABILIDAD"
                  else self.style.WARNING)
        w(estilo(f"    ATA: {informe['binding_ceiling']} → "
                 f"{informe['usable_ceiling_usd']:,.0f} USD"))

        if informe.get("legs_without_turnover"):
            w(self.style.WARNING(
                f"    AVISO: rotación medida del 0 % en "
                f"{', '.join(informe['legs_without_turnover'])} → el techo está "
                f"SOBREESTIMADO"))

        w("")
        w("  PATAS MEDIDAS")
        self._legs(informe.get("legs_measured") or {})

        w("")
        w("  LA CURVA")
        for s in informe.get("steps", []):
            marca = "✓" if s["profitable"] and s["executable"] else "✗"
            linea = (f"    {marca} {s['notional_usd']:>12,.0f} USD   "
                     f"coste {s['cost_annual_pct']:>7.2f} %   "
                     f"neta {s['net_alpha_annual_pct']:>8.2f} %")
            w(linea if s["profitable"] and s["executable"]
              else self.style.WARNING(linea))

        w("")
        w(f"  {informe.get('note', '')}")
        w("")
        w("  QUÉ NO ES ESTO")
        for linea in (informe.get("limits") or "").split("\n"):
            w(f"    {linea}")

    def _legs(self, medidas: dict) -> None:
        w = self.stdout.write
        for nombre, m in medidas.items():
            w(f"    {nombre:<14} ADV {m['adv_usd']:>14,.0f} USD   "
              f"vol diaria {m['daily_volatility']:.4f}   "
              f"{m['n_assets']} activos   rotación {m['turnover']:.0%}")
