"""
alpha_capacity.py — ¿Hasta qué tamaño sobrevive el alfa a su propio coste?

La pregunta que une las dos mitades
──────────────────────────────────
Este motor sabe medir dos cosas por separado y no las había juntado nunca:

  · `crypto_factors.factor_alpha` dice si una estrategia tiene **alfa** frente a
    los tres factores de cripto, con errores estándar robustos y el doble
    criterio de significancia y relevancia económica.
  · `market_impact` dice lo que **cuesta ejecutar** a cada tamaño, con el modelo
    de raíz cuadrada calibrado sobre volumen y volatilidad.

Ninguno de los dos menciona al otro. Y la pregunta que de verdad decide si una
ventaja es un negocio no la responde ninguno por separado: **¿a partir de qué
nocional el coste se come el alfa?**

Es exactamente la tesis del capital pequeño convertida en número. Una ventaja que
existe porque el activo es demasiado estrecho para un fondo es, por construcción,
una ventaja con techo. Saber dónde está ese techo es la diferencia entre
explotarla y destruirla al crecer.

Por qué el coste se calcula POR PATA y no sobre la cartera entera
────────────────────────────────────────────────────────────────
Aquí está la decisión que hace que esto signifique algo. Una cartera larga-corta
por quintiles tiene su alfa concentrada en la pata de los activos pequeños — es lo
que dice la literatura y es lo que mide `CSMB`. Pero **el coste se concentra en
esa misma pata**, porque son los activos con menos volumen.

Calcular el impacto con un ADV agregado del universo subestimaría el coste de
forma grosera: el ADV mediano lo fija el centro de la distribución y el dinero se
pierde en la cola. Así que cada pata entra con **su propio ADV y su propia
volatilidad**, y el coste total es la suma ponderada.

Y dentro de cada pata, el impacto se evalúa sobre el nocional **por activo**, no
sobre el total: repartir un millón entre veinte monedas son veinte órdenes de
cincuenta mil, no una de un millón, y el modelo de raíz cuadrada es cóncavo —
usar el total inflaría el coste varias veces.

Los dos techos, que responden a preguntas distintas
──────────────────────────────────────────────────
  · **Techo de ejecutabilidad** (`market_impact.max_executable_usd`): hasta dónde
    se puede llenar la orden en un día sin mover el mercado de forma evidente. Es
    una restricción de *fontanería*.
  · **Techo de rentabilidad** (este módulo): hasta dónde la ventaja sigue siendo
    positiva después de pagar por tomarla. Es una restricción *económica*.

No son el mismo número y cualquiera de los dos puede ser el que ata. Se devuelven
los dos y se dice cuál manda, porque confundirlos lleva a operar un tamaño
ejecutable que ya no gana dinero.

Capa de dominio: NumPy puro, sin acceso a datos ni a red.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from core.domain.services.market_impact import ImpactModel, impact_bps

# Escalera de nocionales por defecto. Arranca en 1.000 porque por debajo el
# coste de ejecución deja de ser el problema y empieza a serlo la comisión fija.
DEFAULT_LADDER: tuple[float, ...] = (1e3, 1e4, 1e5, 1e6, 1e7)

# Rebalanceos al año de una cartera semanal.
REBALANCES_PER_YEAR = 365.0 / 7.0


@dataclass(frozen=True)
class Leg:
    """Una pata de la cartera, con la liquidez de SUS activos.

    `turnover` es la fracción del peso de la pata que se reemplaza en cada
    rebalanceo, medida sobre la pertenencia real a los quintiles y no supuesta.
    Una rotación del 100 % significa que la pata entera cambia de manos cada
    semana, que es lo normal en una ordenación por momento.
    """
    name: str
    weight: float                 # peso de la pata en la cartera (las dos suman 1)
    adv_usd: float                # ADV MEDIANO de los activos de esta pata
    daily_volatility: float
    n_assets: int
    turnover: float = 1.0


def leg_cost_coefficient(leg: Leg, rebalances_per_year: float = REBALANCES_PER_YEAR,
                         model: ImpactModel | None = None) -> float:
    """Coeficiente K de la pata, tal que su coste anual es K·√(nocional).

    El coste de impacto es proporcional a la raíz del nocional —modelo de raíz
    cuadrada—, así que el coste anual de la cartera entera también lo es y se
    puede factorizar. Eso permite resolver el techo de rentabilidad de forma
    analítica en vez de por tanteo, y que el número no dependa de la rejilla de
    nocionales que se haya elegido pintar.

    Devuelve 0 cuando la pata no tiene liquidez medible: sin ADV o sin
    volatilidad no hay coste estimable, y devolver un coste de cero sería leerlo
    como «ejecutar aquí es gratis». Quien llame tiene que mirar `usable`.
    """
    m = model or ImpactModel()
    if leg.adv_usd <= 0 or leg.daily_volatility <= 0 or leg.n_assets <= 0:
        return 0.0
    if leg.weight <= 0 or leg.turnover <= 0:
        return 0.0

    # impacto(q) = gamma·vol·√(q/adv), con q = Q·peso/n_activos.
    # Coste anual de la pata = peso · rotación · rebalanceos · impacto(q)
    #                        = √Q · [peso·rotación·R·gamma·vol·√(peso/(n·adv))]
    por_activo = leg.weight / (leg.n_assets * leg.adv_usd)
    return float(leg.weight * leg.turnover * rebalances_per_year
                 * m.gamma * leg.daily_volatility * np.sqrt(por_activo))


def net_alpha_curve(gross_alpha_annual: float, legs: list[Leg],
                    notionals: tuple[float, ...] = DEFAULT_LADDER,
                    rebalances_per_year: float = REBALANCES_PER_YEAR,
                    model: ImpactModel | None = None) -> dict:
    """Alfa neta frente al nocional, y el tamaño donde deja de haber ventaja.

    `gross_alpha_annual` es el alfa ANUALIZADA en tanto por uno, tal como la
    devuelve `factor_alpha` en `alpha_annualized_pct` dividido por cien.

    El techo de rentabilidad sale de resolver α − K·√Q = 0, o sea Q* = (α/K)².
    Se calcula así y no buscando en la escalera porque un techo que dependiera de
    los nocionales que uno decidió pintar no sería una propiedad de la estrategia.
    """
    m = model or ImpactModel()
    alfa = float(gross_alpha_annual)
    patas = [l for l in legs if l.weight > 0]

    if not patas:
        return {"available": False, "steps": [],
                "note": "Sin patas con peso: no hay cartera que dimensionar."}

    coeficientes = {l.name: leg_cost_coefficient(l, rebalances_per_year, m)
                    for l in patas}
    K = float(sum(coeficientes.values()))
    sin_liquidez = [l.name for l in patas if coeficientes[l.name] <= 0]
    # Una rotación medida de CERO no significa que operar sea gratis: significa que
    # la medición se quedó corta. La pertenencia a un quintil puede no cambiar y aun
    # así hay que establecer la posición y devolver los pesos a su objetivo cada
    # rebalanceo, y eso se paga. Con la pata ilíquida a cero, el coste se lo lleva
    # entero la líquida y el techo se dispara a cifras sin sentido — pasó: salió en
    # 3.011 millones de dólares con el techo de ejecutabilidad en 32.000.
    sin_rotacion = [l.name for l in patas if l.turnover <= 0 and l.adv_usd > 0]

    if K <= 0:
        return {
            "available": False,
            "steps": [],
            "legs_without_liquidity": sin_liquidez,
            "note": ("Ninguna pata tiene ADV y volatilidad medibles, así que el "
                     "coste no se puede estimar. Se dice en vez de devolver un "
                     "coste de cero, que se leería como ejecución gratuita."),
        }

    # Techo de ejecutabilidad: el nocional de cartera que lleva a la pata más
    # estrecha a su participación máxima. Manda la pata que antes se satura.
    techos = []
    for l in patas:
        if l.adv_usd > 0 and l.n_assets > 0 and l.weight > 0:
            por_activo_max = l.adv_usd * m.max_participation
            techos.append(por_activo_max * l.n_assets / l.weight)
    techo_ejecutable = float(min(techos)) if techos else None

    # Techo de rentabilidad.
    techo_rentable = float((alfa / K) ** 2) if alfa > 0 else 0.0

    pasos = []
    for Q in notionals:
        coste = K * float(np.sqrt(Q))
        detalle = {}
        for l in patas:
            q = Q * l.weight / max(l.n_assets, 1)
            detalle[l.name] = {
                "notional_per_asset_usd": round(q, 2),
                "impact_bps": round(impact_bps(q, l.adv_usd, l.daily_volatility, m), 2),
                "participation_pct": (round(q / l.adv_usd * 100, 4)
                                      if l.adv_usd > 0 else None),
            }
        pasos.append({
            "notional_usd": float(Q),
            "cost_annual_pct": round(coste * 100, 3),
            "net_alpha_annual_pct": round((alfa - coste) * 100, 3),
            "profitable": bool(alfa - coste > 0),
            "executable": bool(techo_ejecutable is None or Q <= techo_ejecutable),
            "legs": detalle,
        })

    atadura = _binding(techo_rentable, techo_ejecutable)
    # Los tres techos se redondean IGUAL. Publicar el rentable redondeado y
    # calcular el utilizable sobre el valor crudo hacía que dos campos que tienen
    # que coincidir difirieran en los últimos decimales, y un informe cuyos propios
    # números no cuadran se deja de leer entero.
    rentable_pub = round(techo_rentable, 2)
    ejecutable_pub = (round(techo_ejecutable, 2)
                      if techo_ejecutable is not None else None)
    # El techo de rentabilidad deja de ser informativo cuando queda muy por encima
    # del de ejecutabilidad: entonces no describe una frontera alcanzable, solo
    # dice que el coste modelado es pequeño frente al alfa. Publicarlo como cifra
    # principal —«la ventaja se agota en 3.011 millones»— destruye la credibilidad
    # del resto del informe aunque la aritmética sea correcta.
    rentable_informativo = bool(
        ejecutable_pub is None or techo_rentable <= ejecutable_pub * 10)
    return {
        "available": True,
        "gross_alpha_annual_pct": round(alfa * 100, 3),
        "cost_coefficient": K,
        "cost_coefficient_by_leg": {k: v for k, v in coeficientes.items()},
        "profitability_ceiling_usd": rentable_pub,
        "profitability_ceiling_informative": rentable_informativo,
        "executability_ceiling_usd": ejecutable_pub,
        "binding_ceiling": atadura,
        "usable_ceiling_usd": _usable(rentable_pub, ejecutable_pub),
        "legs_without_liquidity": sin_liquidez,
        "legs_without_turnover": sin_rotacion,
        "rebalances_per_year": round(float(rebalances_per_year), 2),
        "steps": pasos,
        "method": "SQRT_IMPACT_PER_LEG",
        "note": _note(alfa, rentable_pub, ejecutable_pub, atadura, patas,
                      coeficientes, rentable_informativo, sin_rotacion),
    }


def _binding(rentable: float, ejecutable: float | None) -> str:
    """Cuál de los dos techos ata. Confundirlos lleva a operar un tamaño que se
    puede llenar y ya no gana dinero."""
    if ejecutable is None:
        return "RENTABILIDAD"
    if rentable <= 0:
        return "NO_HAY_ALFA"
    return "RENTABILIDAD" if rentable <= ejecutable else "EJECUTABILIDAD"


def _usable(rentable: float, ejecutable: float | None) -> float:
    """El techo que de verdad aplica: el menor de los dos."""
    if ejecutable is None:
        return max(rentable, 0.0)
    return max(min(rentable, ejecutable), 0.0)


def _note(alfa: float, rentable: float, ejecutable: float | None, atadura: str,
          patas: list[Leg], coeficientes: dict, rentable_informativo: bool,
          sin_rotacion: list[str]) -> str:
    if alfa <= 0:
        return ("El alfa bruta no es positiva, así que no hay techo que calcular: "
                "no es que la ventaja se agote con el tamaño, es que no la hay a "
                "ningún tamaño.")

    utilizable = _usable(rentable, ejecutable)
    partes = [f"Con un alfa bruta del {alfa * 100:.2f} % anual, el tamaño máximo "
              f"utilizable es {utilizable:,.0f} USD de cartera, y lo que ata es la "
              f"{'rentabilidad' if atadura == 'RENTABILIDAD' else 'ejecutabilidad'}."]

    # Qué pata se lleva el coste. Se dice cuál es, SIN afirmar que ahí esté el
    # alfa: en una ordenación por tamaño el alfa vive en la pata pequeña y el coste
    # puede concentrarse en la grande si la pequeña apenas rota.
    total = sum(coeficientes.values())
    if total > 0:
        dominante = max(coeficientes, key=lambda k: coeficientes[k])
        cuota = coeficientes[dominante] / total
        detalle = next((l for l in patas if l.name == dominante), None)
        if detalle is not None:
            partes.append(
                f"El {cuota:.0%} del coste lo pone la pata «{dominante}», con un "
                f"ADV mediano de {detalle.adv_usd:,.0f} USD y una rotación del "
                f"{detalle.turnover:.0%}.")

    if sin_rotacion:
        partes.append(
            f"AVISO: la pata «{', '.join(sin_rotacion)}» mide una rotación del 0 %, "
            f"así que no aporta coste y el techo está SOBREESTIMADO. Una rotación "
            f"nula no significa que operar ahí sea gratis: significa que la "
            f"medición, basada en cambios de pertenencia al quintil, no capta el "
            f"coste de establecer la posición ni el de devolver los pesos a su "
            f"objetivo.")

    if not rentable_informativo and ejecutable is not None:
        partes.append(
            f"El techo de rentabilidad sale en {rentable:,.0f} USD, más de diez "
            f"veces por encima del de ejecutabilidad: esa cifra no describe una "
            f"frontera alcanzable, solo dice que el coste modelado es pequeño "
            f"frente al alfa supuesta. La que manda es la de arriba.")

    return " ".join(partes)


def assess(factor_alpha_result: dict, legs: list[Leg],
           notionals: tuple[float, ...] = DEFAULT_LADDER,
           rebalances_per_year: float = REBALANCES_PER_YEAR,
           model: ImpactModel | None = None) -> dict:
    """El techo de capital de una estrategia, a partir de su estudio de factores.

    Falla CERRADO sobre el veredicto de alfa: si `factor_alpha` dijo SIN_ALFA, no
    se devuelve techo. Un techo calculado sobre un alfa que no ha pasado su propio
    contraste es un número con tres decimales sobre nada, y es justo la clase de
    cifra que convence: «esta estrategia aguanta hasta 240.000 USD» se lee como
    una propiedad medida aunque el alfa de partida fuera ruido.
    """
    disponible = bool((factor_alpha_result or {}).get("available"))
    veredicto = (factor_alpha_result or {}).get("verdict")

    if not disponible:
        return {
            "available": False,
            "verdict": "SIN_DATOS",
            "note": ("El estudio de factores no está disponible, así que no hay "
                     "alfa de la que calcular un techo."),
        }

    if veredicto != "ALFA":
        return {
            "available": False,
            "verdict": "SIN_ALFA",
            "alpha_annual_pct": factor_alpha_result.get("alpha_annualized_pct"),
            "alpha_t": factor_alpha_result.get("alpha_t"),
            "note": ("La estrategia NO tiene alfa que sobreviva a su propio "
                     "contraste, así que no se calcula techo de capacidad. "
                     "Dimensionar una ventaja inexistente produciría una cifra "
                     "creíble sobre nada: el orden correcto es primero demostrar "
                     "el alfa y después preguntarse hasta dónde escala. "
                     + str(factor_alpha_result.get("note") or "")),
        }

    bruta = float(factor_alpha_result.get("alpha_annualized_pct") or 0.0) / 100.0
    curva = net_alpha_curve(bruta, legs, notionals, rebalances_per_year, model)
    if not curva.get("available"):
        return {"available": False, "verdict": "SIN_LIQUIDEZ", **curva}

    curva["verdict"] = ("ESCALA" if curva["usable_ceiling_usd"] >= notionals[-1]
                        else "TECHO_BAJO" if curva["usable_ceiling_usd"] < notionals[1]
                        else "TECHO_MEDIO")
    curva["alpha_t"] = factor_alpha_result.get("alpha_t")
    curva["limits"] = self_note()
    return curva


def legs_from_panel(panel, characteristic: str, n_quantiles: int = 5,
                    days_per_period: float = 7.0) -> dict:
    """Las dos patas extremas de la ordenación, con la liquidez MEDIDA de cada una.

    Deriva del mismo panel que construye `factor_study` —columnas `period`,
    `symbol`, `ret`, `size`, `mom`— los tres números que el techo necesita y que
    hasta ahora había que suponer:

    · **ADV por pata.** `size` es el volumen en dólares de la semana anterior, así
      que el ADV es `size / 7`. Se toma la MEDIANA de los activos de la pata, no
      la media: en una cola con un activo mucho más líquido que el resto, la media
      lo convertiría en representativo y el coste saldría barato por un solo
      nombre.
    · **Volatilidad diaria por pata.** Desviación típica de los retornos semanales
      de cada activo, dividida por √7, y mediana entre los de la pata.
    · **Rotación MEDIDA.** Fracción de la pata que se renueva entre rebalanceos
      consecutivos, contada sobre la pertenencia real a los quintiles. Suponerla
      era la mayor fuente de arbitrariedad del cálculo: una ordenación por momento
      renueva casi toda la pata cada semana y una por tamaño apenas la mueve, y la
      diferencia cambia el techo varias veces.
    """
    import pandas as pd

    requeridas = {"period", "symbol", "ret", characteristic}
    if panel is None or not requeridas.issubset(set(panel.columns)):
        return {"available": False,
                "note": (f"El panel necesita {sorted(requeridas)} y trae "
                         f"{sorted(panel.columns) if panel is not None else []}.")}

    limpio = panel.replace([np.inf, -np.inf], np.nan).dropna(
        subset=["ret", "size", characteristic])
    if limpio.empty:
        return {"available": False, "note": "El panel queda vacío tras limpiar."}

    # Volatilidad diaria por activo, sobre todo el tramo.
    vol_semanal = limpio.groupby("symbol")["ret"].std(ddof=1)
    vol_diaria = (vol_semanal / np.sqrt(days_per_period)).to_dict()

    # Pertenencia a los quintiles extremos, periodo a periodo.
    bajo, alto = {}, {}
    for period, grupo in limpio.groupby("period", sort=True):
        if len(grupo) < n_quantiles * 2:
            continue
        rangos = grupo[characteristic].rank(pct=True, method="first")
        corte = 1.0 / n_quantiles
        bajo[period] = set(grupo.loc[rangos <= corte, "symbol"])
        alto[period] = set(grupo.loc[rangos > 1.0 - corte, "symbol"])

    if len(bajo) < 2:
        return {"available": False, "periods": len(bajo),
                "note": ("Hacen falta al menos dos periodos con universo "
                         "suficiente para medir rotación.")}

    patas = {}
    for nombre, pertenencia in (("Q1", bajo), ("Q5", alto)):
        periodos = sorted(pertenencia)
        miembros = set().union(*(pertenencia[p] for p in periodos))
        filas = limpio[limpio["symbol"].isin(miembros)]

        adv = float(np.median(filas.groupby("symbol")["size"].median()
                              / days_per_period)) if not filas.empty else 0.0
        vols = [vol_diaria.get(s, np.nan) for s in miembros]
        vols = [v for v in vols if np.isfinite(v) and v > 0]
        vol = float(np.median(vols)) if vols else 0.0

        # Rotación de una vía: qué fracción de la pata es nueva cada periodo.
        rotaciones = []
        for antes, ahora in zip(periodos, periodos[1:]):
            previa, actual = pertenencia[antes], pertenencia[ahora]
            if actual:
                rotaciones.append(len(actual - previa) / len(actual))
        rotacion = float(np.mean(rotaciones)) if rotaciones else 1.0

        tamanos = [len(pertenencia[p]) for p in periodos if pertenencia[p]]
        patas[nombre] = Leg(
            name=f"{nombre}_{characteristic}",
            weight=0.5,
            adv_usd=adv,
            daily_volatility=vol,
            n_assets=max(int(np.median(tamanos)) if tamanos else 1, 1),
            turnover=min(max(rotacion, 0.0), 1.0),
        )

    return {
        "available": True,
        "characteristic": characteristic,
        "periods": len(bajo),
        "legs": [patas["Q1"], patas["Q5"]],
        "measured": {
            l.name: {"adv_usd": round(l.adv_usd, 2),
                     "daily_volatility": round(l.daily_volatility, 6),
                     "n_assets": l.n_assets,
                     "turnover": round(l.turnover, 3)}
            for l in patas.values()
        },
        "note": (
            f"Patas extremas de la ordenación por «{characteristic}» sobre "
            f"{len(bajo)} periodos. El ADV sale del volumen en dólares semanal "
            f"dividido por {days_per_period:g}, con la MEDIANA de los activos de "
            f"cada pata, y la rotación está medida sobre la pertenencia real a los "
            f"quintiles, no supuesta."),
    }


def self_note() -> str:
    """Lo que este techo no es."""
    return (
        "El techo sale de un MODELO de impacto —raíz cuadrada, calibrado con "
        "volumen y volatilidad— y no de haber mirado la profundidad del libro. En "
        "un momento de estrés el coste real es mayor y el techo, por tanto, más "
        "bajo. El parámetro `gamma` es libre y no está calibrado contra ejecuciones "
        "propias.\n"
        "Supone además que la rotación medida sobre el pasado se mantiene, y que "
        "el ADV de cada pata no cae cuando uno empieza a operar en ella. Las dos "
        "cosas fallan a la vez justo cuando importa: en un activo estrecho, el "
        "propio flujo mueve el ADV.\n"
        "Y el alfa de partida es una ESTIMACIÓN con su error. El techo hereda esa "
        "incertidumbre al cuadrado, porque Q* = (α/K)²: duplicar el alfa estimada "
        "cuadruplica el techo. Un alfa con un t de 2,0 da un techo cuyo intervalo "
        "abarca casi un orden de magnitud, así que la cifra se lee como un orden "
        "de magnitud y no como una frontera."
    )
