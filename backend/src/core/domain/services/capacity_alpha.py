"""
capacity_alpha.py — Alfa neta del coste a tu tamaño, y el techo donde desaparece.

La tesis convertida en número
─────────────────────────────
`info/ineficiencias.md` (1.347) llega a una conclusión incómoda: la ventaja
estructural del capital pequeño no es que las instituciones no puedan operar
cripto, es la CAPACIDAD — poder entrar donde un fondo no entra porque su posición
no tendría salida. Y una ventaja que existe porque es demasiado pequeña para una
institución es, por construcción, demasiado pequeña para escalar.

Las dos mitades de la respuesta ya existían y no se hablaban:

  · `crypto_factors.factor_alpha` mide el alfa que queda tras descontar mercado,
    tamaño y momento (Liu-Tsyvinski-Wu, 2022), con su error estándar.
  · `market_impact` sabe cuánto cuesta ejecutar a cada tamaño con el modelo de
    raíz cuadrada.

Aquí se unen en una sola curva: **alfa neta en función del patrimonio**, con el
punto donde cruza cero.

La aritmética, entera
─────────────────────
Con un patrimonio A, una rotación anual T (cuántas veces al año se mueve el
capital completo, sumando entradas y salidas) y una fracción media f del
patrimonio por orden, cada orden tiene nocional f·A y paga, según el modelo de
raíz cuadrada,

    impacto(f·A) = γ · σ · √(f·A / ADV)

El coste anual, como fracción del patrimonio, es T · impacto(f·A), y por tanto

    alfa_neta(A) = α − T · γ · σ · √(f·A / ADV)

que se anula en un punto con forma cerrada:

    A* = (ADV / f) · (α / (T · γ · σ))²

No hace falta buscarlo por tanteo, y la forma cerrada enseña de qué depende: el
techo crece con el CUADRADO del alfa y cae con el cuadrado de la rotación. Doblar
la rotación divide el techo entre cuatro.

Hay un segundo techo que no tiene que ver con el alfa: por encima de cierta
participación sobre el volumen diario la orden deja de ser ejecutable en un día
(`ImpactModel.max_participation`). El techo efectivo es el menor de los dos, y la
salida dice cuál de los dos manda.

Qué se le resta al alfa, y qué no
─────────────────────────────────
El alfa sale de los retornos del backtest, que YA pagan comisión y el
deslizamiento fijo del modelo de costes. Lo que aquí se resta es solo el impacto,
que es lo que crece con el tamaño. A tamaños pequeños el deslizamiento fijo y el
impacto se solapan un poco, y el error que eso introduce va en la dirección
prudente: el alfa neta sale algo más baja de lo que sería.

El techo con su incertidumbre
─────────────────────────────
El alfa es una estimación con error estándar, y el techo depende de su
cuadrado: un alfa con t = 2,1 da un techo que puede ser cuatro veces menor con el
extremo inferior del intervalo. Por eso se devuelven dos techos: el del alfa
estimado y el **prudente**, calculado con el límite inferior del intervalo al
95 %. Si ese límite es negativo, no hay techo prudente que dar, y se dice — no
hay tamaño, ni siquiera cero, al que se pueda afirmar que el alfa existe.

Y si el alfa no ha superado el contraste de `factor_alpha`, la curva se calcula
igual (el coste de ejecutar es real aunque no haya nada que proteger), pero no se
publica ningún techo: el techo de un alfa indistinguible de cero es un número sin
significado que se leería como una promesa.

Capa de dominio: numpy y pandas, sin ORM ni red.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from core.domain.services.market_impact import ImpactModel, impact_bps

# Patrimonios en los que se evalúa la curva, en USD: de una cuenta pequeña a una
# mesa. El punto del ejercicio es comparar varios órdenes de magnitud a la vez.
DEFAULT_NOTIONALS: tuple[float, ...] = (
    1_000.0, 10_000.0, 100_000.0, 1_000_000.0, 10_000_000.0, 100_000_000.0,
)

# Cuantil normal del intervalo bilateral al 95 %.
Z_95 = 1.959964

# Semanas mínimas con retornos de la estrategia Y factores a la vez. Por debajo,
# la regresión de cuatro parámetros con errores robustos no distingue nada.
MIN_WEEKS = 20

# Una semana sin al menos estos días de retornos no es una semana: es un trozo
# del borde de la serie, y su retorno no es comparable con el del factor.
MIN_DAYS_PER_WEEK = 4


def weekly_returns(daily_returns: dict) -> pd.Series:
    """
    Retornos semanales compuestos, etiquetados como las semanas de los factores.

    `factor_study` construye los factores remuestreando a semanas que terminan en
    domingo (`resample("W")`) y etiquetándolas con `"%Y-%W"`. La serie de la
    estrategia tiene que llevar EXACTAMENTE la misma etiqueta: alinear por
    posición —«las últimas n de cada lado»— empareja la semana de la estrategia
    con la semana equivocada del factor en cuanto a una de las dos le falta un
    solo periodo, y el alfa resultante no significa nada.

    Las semanas de borde con menos de `MIN_DAYS_PER_WEEK` días se descartan: su
    retorno es de tres días, el del factor de siete.
    """
    if not daily_returns:
        return pd.Series(dtype=float)
    s = pd.Series(daily_returns, dtype=float)
    s.index = pd.to_datetime(s.index, utc=True)
    s = s.sort_index()
    s = s[np.isfinite(s.to_numpy())]
    if s.empty:
        return pd.Series(dtype=float)

    compuesto = (1.0 + s).resample("W").prod() - 1.0
    dias = s.resample("W").count()
    validas = dias >= MIN_DAYS_PER_WEEK
    compuesto = compuesto[validas]
    compuesto.index = compuesto.index.strftime("%Y-%W")
    # Dos domingos distintos no pueden dar la misma etiqueta, pero si un día
    # cambiara el formato, quedarse con la última es preferible a duplicar.
    return compuesto[~compuesto.index.duplicated(keep="last")]


def annual_turnover(gross_turnover: float, span_days: float) -> float | None:
    """
    Rotación anual: cuántas veces al año se mueve el patrimonio completo.

    `gross_turnover` es el que devuelve el backtest (nocional negociado entre
    capital inicial, sumando entradas y salidas) a lo largo de `span_days`.
    """
    if span_days is None or span_days <= 0 or gross_turnover is None:
        return None
    if not np.isfinite(gross_turnover) or gross_turnover < 0:
        return None
    return float(gross_turnover) * 365.0 / float(span_days)


def _alpha_standard_error(alpha_result: dict) -> float | None:
    """Error estándar del alfa ANUAL, recuperado de su estadístico t."""
    t = alpha_result.get("alpha_t")
    alfa = alpha_result.get("alpha_annualized_pct")
    if t is None or alfa is None or not np.isfinite(t) or abs(t) < 1e-9:
        return None
    # Un t recortado al tope (ajuste degenerado) no permite recuperar el error:
    # se dice en la salida en vez de devolver un error estándar inventado.
    if alpha_result.get("degenerate_fit"):
        return None
    return abs(float(alfa) / 100.0 / float(t))


@dataclass(frozen=True)
class Leg:
    """Una pata de la cartera, con la liquidez de SUS activos.

    Existe porque una cartera larga-corta por quintiles no tiene una sola
    liquidez. El alfa de los factores de tamaño vive en la pata de los activos
    pequeños, y **el peaje se concentra en esa misma pata**, porque son los que
    menos volumen tienen. Medido sobre dos patas de 300 k y 50 M de volumen medio
    diario, con el mismo peso y la misma rotación, la ilíquida pone el 96 % del
    coste: calcularlo con un volumen agregado del universo lo subestimaría a la
    mitad o menos, porque el modelo es cóncavo y el dinero se pierde en la cola.

    `weight` es la fracción del patrimonio que vive en la pata; las dos patas de
    una cartera larga-corta financiada suman 1. `mean_order_fraction` es la
    fracción DE LA PATA que mueve cada orden: con la pata repartida entre `n`
    activos, es `1/n`, porque repartir un millón entre veinte monedas son veinte
    órdenes de cincuenta mil y no una de un millón.
    """
    name: str
    weight: float
    adv_usd: float
    daily_volatility: float
    mean_order_fraction: float = 1.0
    turnover_per_year: float = 1.0


def leg_cost_coefficient(leg: Leg, model: ImpactModel | None = None) -> float:
    """Coeficiente K de la pata, tal que su coste anual es K·√A.

    El impacto va con la raíz del nocional, así que el coste anual de la cartera
    entera también, y se puede factorizar. Eso permite resolver el techo en forma
    cerrada en vez de por tanteo, y que no dependa de la rejilla de patrimonios
    que se haya elegido pintar.

    Con la pata de peso `w`, el patrimonio `A` pone `w·A` en ella, cada orden
    mueve `f·w·A` y paga `γ·σ·√(f·w·A/ADV)`. El coste anual como fracción del
    patrimonio TOTAL es `w·T·impacto`, es decir `√A · w·T·γ·σ·√(f·w/ADV)`.

    Devuelve 0 cuando la pata no tiene liquidez medible o no rota: sin ADV, sin
    volatilidad o sin rotación no hay coste estimable, y devolver un coste de cero
    como si fuera un dato se leería como «ejecutar aquí es gratis». Quien llame
    tiene que mirar qué patas quedaron fuera.
    """
    m = model or ImpactModel()
    if leg.adv_usd <= 0 or leg.daily_volatility <= 0:
        return 0.0
    if leg.weight <= 0 or leg.turnover_per_year <= 0 or leg.mean_order_fraction <= 0:
        return 0.0
    por_orden = leg.mean_order_fraction * leg.weight / leg.adv_usd
    return float(leg.weight * leg.turnover_per_year * m.gamma * leg.daily_volatility
                 * np.sqrt(por_orden))


def leg_execution_ceiling(leg: Leg, model: ImpactModel | None = None) -> float | None:
    """Patrimonio en el que las órdenes de esta pata tocan su participación máxima.

    `f·w·A <= p·ADV`, luego `A <= p·ADV/(f·w)`. Es una restricción de FONTANERÍA
    —si la orden se llena en un día— y no de rentabilidad; son preguntas
    distintas y confundirlas lleva a operar un tamaño que se puede llenar y ya no
    gana dinero.
    """
    m = model or ImpactModel()
    if leg.adv_usd <= 0 or leg.weight <= 0 or leg.mean_order_fraction <= 0:
        return None
    return float(m.max_participation * leg.adv_usd
                 / (leg.mean_order_fraction * leg.weight))


def _ceiling_from_coefficient(alpha: float, coefficient: float) -> float | None:
    """Patrimonio en el que el coste anual iguala al alfa: `α − K·√A = 0`."""
    if alpha is None or alpha <= 0 or coefficient <= 0:
        return None
    return float((alpha / coefficient) ** 2)


def _ceiling(alpha: float, turnover: float, mean_order_fraction: float,
             adv_usd: float, daily_volatility: float, gamma: float) -> float | None:
    """Patrimonio en el que el impacto anual iguala al alfa (forma cerrada).

    Se calcula a través del coeficiente de una sola pata, no con una fórmula
    aparte, para que haya UNA sola aritmética en el módulo. La equivalencia con
    `(ADV/f)·(α/(T·γ·σ))²` es exacta y está fijada en un test: con `w = 1`,
    `K = T·γ·σ·√(f/ADV)` y `(α/K)²` es ese mismo número.
    """
    if alpha is None or alpha <= 0:
        return None
    if turnover <= 0 or mean_order_fraction <= 0 or adv_usd <= 0:
        return None
    if daily_volatility <= 0 or gamma <= 0:
        return None
    pata = Leg(name="única", weight=1.0, adv_usd=adv_usd,
               daily_volatility=daily_volatility,
               mean_order_fraction=mean_order_fraction,
               turnover_per_year=turnover)
    return _ceiling_from_coefficient(
        alpha, leg_cost_coefficient(pata, ImpactModel(gamma=gamma)))


def net_alpha_curve(alpha_result: dict, turnover_per_year: float,
                    mean_order_fraction: float, adv_usd: float,
                    daily_volatility: float,
                    notionals: tuple[float, ...] = DEFAULT_NOTIONALS,
                    model: ImpactModel | None = None) -> dict:
    """
    Alfa neta del impacto de ejecución en función del patrimonio, y su techo.

    `alpha_result` es la salida de `crypto_factors.factor_alpha`.
    `turnover_per_year` es la rotación anual (ver `annual_turnover`).
    `mean_order_fraction` es la fracción media del patrimonio que mueve cada
    orden: 1,0 si la estrategia entra con todo, menos si dimensiona.
    `adv_usd` y `daily_volatility` son DIARIOS — de velas diarias, no de las
    velas del marco de la estrategia.
    """
    m = model or ImpactModel()

    if not alpha_result or not alpha_result.get("available"):
        return {
            "available": False,
            "note": ("Sin alfa medido contra los factores no hay nada que ajustar "
                     "por capacidad: " + str((alpha_result or {}).get("note", ""))).strip(),
        }
    if adv_usd is None or adv_usd <= 0 or daily_volatility is None or daily_volatility <= 0:
        return {
            "available": False,
            "note": ("Sin volumen medio diario o sin volatilidad diaria no se puede "
                     "estimar el impacto. Se dice en vez de devolver un coste cero, "
                     "que se leería como «ejecutar aquí es gratis»."),
        }
    if turnover_per_year is None or turnover_per_year <= 0:
        return {
            "available": False,
            "note": ("La estrategia no ha operado en el tramo medido: sin rotación no "
                     "hay coste de ejecución que restar ni techo que calcular."),
        }
    f = float(mean_order_fraction) if mean_order_fraction and mean_order_fraction > 0 else 1.0
    f = min(f, 1.0)

    alfa = float(alpha_result["alpha_annualized_pct"]) / 100.0
    se = _alpha_standard_error(alpha_result)
    alfa_bajo = alfa - Z_95 * se if se is not None else None
    demostrado = alpha_result.get("verdict") == "ALFA"

    puntos = []
    for aum in notionals:
        orden = f * float(aum)
        bps = impact_bps(orden, adv_usd, daily_volatility, m)
        coste = turnover_per_year * bps / 10_000.0
        participacion = orden / adv_usd
        puntos.append({
            "aum_usd": float(aum),
            "order_notional_usd": round(orden, 2),
            "participation_pct": round(participacion * 100.0, 4),
            "impact_bps_per_order": round(bps, 3),
            "annual_cost_pct": round(coste * 100.0, 4),
            "net_alpha_pct": round((alfa - coste) * 100.0, 4),
            "net_alpha_low_pct": (round((alfa_bajo - coste) * 100.0, 4)
                                  if alfa_bajo is not None else None),
            "feasible": bool(participacion <= m.max_participation),
        })

    # Techo por ejecutabilidad: participación máxima por orden.
    techo_ejecucion = float(m.max_participation * adv_usd / f)
    techo_alfa = _ceiling(alfa, turnover_per_year, f, adv_usd, daily_volatility, m.gamma)
    techo_prudente_alfa = (_ceiling(alfa_bajo, turnover_per_year, f, adv_usd,
                                    daily_volatility, m.gamma)
                           if alfa_bajo is not None else None)

    def _efectivo(techo_por_alfa):
        if techo_por_alfa is None:
            return None, None
        if techo_por_alfa <= techo_ejecucion:
            return techo_por_alfa, "ALPHA"
        return techo_ejecucion, "EXECUTION"

    techo, manda = _efectivo(techo_alfa)
    techo_prudente, manda_prudente = _efectivo(techo_prudente_alfa)

    # Sin alfa demostrado no se publica ningún techo: sería un número sin
    # significado que se leería como una promesa.
    if not demostrado:
        techo = manda = techo_prudente = manda_prudente = None

    salida = {
        "available": True,
        "alpha_verdict": alpha_result.get("verdict"),
        "gross_alpha_pct": round(alfa * 100.0, 4),
        "gross_alpha_low_pct": round(alfa_bajo * 100.0, 4) if alfa_bajo is not None else None,
        "alpha_standard_error_pct": round(se * 100.0, 4) if se is not None else None,
        "turnover_per_year": round(float(turnover_per_year), 3),
        "mean_order_fraction": round(f, 4),
        "adv_usd": round(float(adv_usd), 2),
        "daily_volatility": round(float(daily_volatility), 6),
        "gamma": m.gamma,
        "max_participation_pct": m.max_participation * 100.0,
        "curve": puntos,
        "ceiling_usd": round(techo, 2) if techo is not None else None,
        "ceiling_binding": manda,
        "prudent_ceiling_usd": round(techo_prudente, 2) if techo_prudente is not None else None,
        "prudent_ceiling_binding": manda_prudente,
        "execution_ceiling_usd": round(techo_ejecucion, 2),
        "method": "SQRT_IMPACT_ON_FACTOR_ALPHA",
    }
    salida["note"] = self_note(salida, demostrado, alpha_result)
    return salida


def portfolio_capacity(alpha_result: dict, legs: list[Leg],
                       notionals: tuple[float, ...] = DEFAULT_NOTIONALS,
                       model: ImpactModel | None = None) -> dict:
    """El techo de una cartera de VARIAS patas, cada una con su propia liquidez.

    Misma aritmética que `net_alpha_curve` —el coste anual es `K·√A` y el techo
    `(α/K)²`— con `K` sumado sobre las patas. La diferencia, y es la que importa,
    es que cada pata entra con SU volumen medio diario y SU rotación: en una
    cartera larga-corta por quintiles, la pata de los activos pequeños pone casi
    todo el peaje, y promediar la liquidez del universo lo escondería.

    Falla cerrado igual que el camino de una sola pata: sin veredicto de ALFA no
    se publica techo, porque el techo de un alfa indistinguible de cero es un
    número sin significado que se leería como una promesa.
    """
    m = model or ImpactModel()

    if not alpha_result or not alpha_result.get("available"):
        return {
            "available": False,
            "note": ("Sin alfa medido contra los factores no hay nada que ajustar "
                     "por capacidad: "
                     + str((alpha_result or {}).get("note", ""))).strip(),
        }

    patas = [l for l in (legs or []) if l.weight > 0]
    if not patas:
        return {"available": False,
                "note": "Sin patas con peso: no hay cartera que dimensionar."}

    coeficientes = {l.name: leg_cost_coefficient(l, m) for l in patas}
    K = float(sum(coeficientes.values()))
    sin_coste = [l.name for l in patas if coeficientes[l.name] <= 0]
    sin_rotacion = [l.name for l in patas
                    if l.turnover_per_year <= 0 and l.adv_usd > 0]

    if K <= 0:
        return {
            "available": False,
            "legs_without_cost": sin_coste,
            "note": ("Ninguna pata tiene volumen, volatilidad y rotación medibles a "
                     "la vez, así que el coste no se puede estimar. Se dice en vez "
                     "de devolver un coste de cero, que se leería como ejecución "
                     "gratuita."),
        }

    alfa = float(alpha_result["alpha_annualized_pct"]) / 100.0
    se = _alpha_standard_error(alpha_result)
    alfa_bajo = alfa - Z_95 * se if se is not None else None
    demostrado = alpha_result.get("verdict") == "ALFA"

    techos_ejecucion = [t for t in (leg_execution_ceiling(l, m) for l in patas)
                        if t is not None]
    techo_ejecucion = float(min(techos_ejecucion)) if techos_ejecucion else None

    puntos = []
    for aum in notionals:
        coste = K * float(np.sqrt(aum))
        detalle = {}
        for l in patas:
            orden = l.mean_order_fraction * l.weight * float(aum)
            detalle[l.name] = {
                "order_notional_usd": round(orden, 2),
                "impact_bps_per_order": round(
                    impact_bps(orden, l.adv_usd, l.daily_volatility, m), 3),
                "participation_pct": (round(orden / l.adv_usd * 100.0, 4)
                                      if l.adv_usd > 0 else None),
                "cost_share_pct": (round(coeficientes[l.name] / K * 100.0, 1)
                                   if K > 0 else None),
            }
        puntos.append({
            "aum_usd": float(aum),
            "annual_cost_pct": round(coste * 100.0, 4),
            "net_alpha_pct": round((alfa - coste) * 100.0, 4),
            "net_alpha_low_pct": (round((alfa_bajo - coste) * 100.0, 4)
                                  if alfa_bajo is not None else None),
            "feasible": bool(techo_ejecucion is None or aum <= techo_ejecucion),
            "legs": detalle,
        })

    def _efectivo(techo_por_alfa):
        if techo_por_alfa is None:
            return None, None
        if techo_ejecucion is None or techo_por_alfa <= techo_ejecucion:
            return techo_por_alfa, "ALPHA"
        return techo_ejecucion, "EXECUTION"

    techo, manda = _efectivo(_ceiling_from_coefficient(alfa, K))
    techo_prudente, manda_prudente = _efectivo(
        _ceiling_from_coefficient(alfa_bajo, K) if alfa_bajo is not None else None)

    if not demostrado:
        techo = manda = techo_prudente = manda_prudente = None

    dominante = max(coeficientes, key=lambda k: coeficientes[k])
    salida = {
        "available": True,
        "alpha_verdict": alpha_result.get("verdict"),
        "gross_alpha_pct": round(alfa * 100.0, 4),
        "gross_alpha_low_pct": (round(alfa_bajo * 100.0, 4)
                                if alfa_bajo is not None else None),
        "alpha_standard_error_pct": round(se * 100.0, 4) if se is not None else None,
        "cost_coefficient": K,
        "dominant_cost_leg": dominante,
        "dominant_cost_share_pct": round(coeficientes[dominante] / K * 100.0, 1),
        "legs": {
            l.name: {"weight": round(l.weight, 4),
                     "adv_usd": round(l.adv_usd, 2),
                     "daily_volatility": round(l.daily_volatility, 6),
                     "mean_order_fraction": round(l.mean_order_fraction, 5),
                     "turnover_per_year": round(l.turnover_per_year, 3),
                     "cost_share_pct": round(coeficientes[l.name] / K * 100.0, 1)}
            for l in patas
        },
        "legs_without_cost": sin_coste,
        "legs_without_turnover": sin_rotacion,
        "gamma": m.gamma,
        "max_participation_pct": m.max_participation * 100.0,
        "curve": puntos,
        "ceiling_usd": round(techo, 2) if techo is not None else None,
        "ceiling_binding": manda,
        "prudent_ceiling_usd": (round(techo_prudente, 2)
                                if techo_prudente is not None else None),
        "prudent_ceiling_binding": manda_prudente,
        "execution_ceiling_usd": (round(techo_ejecucion, 2)
                                  if techo_ejecucion is not None else None),
        "method": "SQRT_IMPACT_PER_LEG_ON_FACTOR_ALPHA",
    }
    salida["note"] = portfolio_note(salida, demostrado, alpha_result)
    return salida


def portfolio_note(out: dict, demostrado: bool, alpha_result: dict) -> str:
    """El diagnóstico en palabras. Nombra la pata que pone el peaje SIN afirmar
    que ahí esté el alfa: en una ordenación por tamaño el alfa vive en la pata
    pequeña y el coste puede concentrarse en la grande si la pequeña apenas rota.
    Son dos cosas distintas y darlas por una fue un error que hubo que corregir.
    """
    partes = []
    if not demostrado:
        partes.append(
            "El alfa NO supera su propio contraste frente a los factores, así que "
            "no se publica techo: dimensionar una ventaja que no se ha demostrado "
            "produce una cifra creíble sobre nada. La curva de coste sí se da, "
            "porque ejecutar cuesta lo que cuesta haya alfa o no.")
    else:
        techo = out.get("ceiling_usd")
        atadura = ("la rentabilidad" if out.get("ceiling_binding") == "ALPHA"
                   else "la ejecutabilidad")
        partes.append(
            f"Con un alfa bruta del {out['gross_alpha_pct']:.2f} % anual, el "
            f"patrimonio máximo es {_fmt_usd(techo)} y lo que ata es {atadura}.")
        prudente = out.get("prudent_ceiling_usd")
        if prudente is not None:
            partes.append(
                f"Con el extremo inferior del intervalo al 95 % del alfa, "
                f"{_fmt_usd(prudente)}: esa es la cifra con la que dimensionar, "
                f"porque el techo depende del CUADRADO del alfa y hereda su "
                f"incertidumbre amplificada.")
        elif out.get("alpha_standard_error_pct") is not None:
            partes.append(
                "El extremo inferior del intervalo al 95 % del alfa es negativo, "
                "así que no hay techo prudente que dar: no existe tamaño, ni "
                "siquiera cero, al que se pueda afirmar que el alfa existe.")

    dominante = out.get("dominant_cost_leg")
    patas = out.get("legs") or {}
    if dominante and dominante in patas:
        d = patas[dominante]
        partes.append(
            f"El {out['dominant_cost_share_pct']:.0f} % del coste lo pone la pata "
            f"«{dominante}», con un volumen medio diario de "
            f"{_fmt_usd(d['adv_usd'])} y una rotación de {d['turnover_per_year']:.1f} "
            f"veces al año. Promediar la liquidez del universo lo habría escondido.")

    if out.get("legs_without_turnover"):
        partes.append(
            f"AVISO: la pata «{', '.join(out['legs_without_turnover'])}» mide una "
            f"rotación de cero, así que no aporta coste y el techo queda "
            f"SOBREESTIMADO. Una rotación nula no significa que operar ahí sea "
            f"gratis: significa que la medición, basada en cambios de pertenencia "
            f"al quintil, no capta el coste de establecer la posición ni el de "
            f"devolver los pesos a su objetivo.")

    return " ".join(partes)


def legs_from_panel(panel, characteristic: str, n_quantiles: int = 5,
                    days_per_period: float = 7.0,
                    periods_per_year: float = 365.0 / 7.0) -> dict:
    """Las dos patas extremas de la ordenación, con la liquidez MEDIDA de cada una.

    Deriva del mismo panel que construye `factor_study` —columnas `period`,
    `symbol`, `ret`, `size`, `mom`— los números que el techo necesita y que de otro
    modo habría que suponer:

    · **Volumen medio diario por pata.** `size` es el volumen en dólares de la
      semana anterior, así que el ADV es `size / 7`. Se toma la MEDIANA de los
      activos de la pata, no la media: con un activo mucho más líquido que el
      resto en la cola, la media lo convertiría en representativo y el coste
      saldría barato por un solo nombre.
    · **Volatilidad diaria por pata.** Desviación típica de los retornos semanales
      de cada activo entre √7, y mediana entre los de la pata.
    · **Rotación MEDIDA.** Fracción de la pata que se renueva entre rebalanceos,
      contada sobre la pertenencia real a los quintiles y anualizada. Era la mayor
      fuente de arbitrariedad del cálculo: medida, una ordenación por tamaño
      renueva el 5–20 % de la pata y una por momento cerca del 80 %, lo que cambia
      el techo por un factor de cinco.
    """
    requeridas = {"period", "symbol", "ret", "size", characteristic}
    if panel is None or not requeridas.issubset(set(panel.columns)):
        return {"available": False,
                "note": (f"El panel necesita {sorted(requeridas)} y trae "
                         f"{sorted(panel.columns) if panel is not None else []}.")}

    limpio = panel.replace([np.inf, -np.inf], np.nan).dropna(
        subset=["ret", "size", characteristic])
    if limpio.empty:
        return {"available": False, "note": "El panel queda vacío tras limpiar."}

    vol_semanal = limpio.groupby("symbol")["ret"].std(ddof=1)
    vol_diaria = (vol_semanal / np.sqrt(days_per_period)).to_dict()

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
                "note": ("Hacen falta al menos dos periodos con universo suficiente "
                         "para medir rotación: con uno solo no hay cambio de "
                         "pertenencia que contar.")}

    patas = []
    for nombre, pertenencia in (("Q1", bajo), ("Q5", alto)):
        periodos = sorted(pertenencia)
        miembros = set().union(*(pertenencia[p] for p in periodos))
        filas = limpio[limpio["symbol"].isin(miembros)]

        adv = (float(np.median(filas.groupby("symbol")["size"].median()
                               / days_per_period)) if not filas.empty else 0.0)
        vols = [v for v in (vol_diaria.get(s, np.nan) for s in miembros)
                if np.isfinite(v) and v > 0]
        vol = float(np.median(vols)) if vols else 0.0

        rotaciones = []
        for antes, ahora in zip(periodos, periodos[1:]):
            actual = pertenencia[ahora]
            if actual:
                rotaciones.append(len(actual - pertenencia[antes]) / len(actual))
        rotacion = float(np.mean(rotaciones)) if rotaciones else 1.0

        tamanos = [len(pertenencia[p]) for p in periodos if pertenencia[p]]
        n_activos = max(int(np.median(tamanos)) if tamanos else 1, 1)

        patas.append(Leg(
            name=f"{nombre}_{characteristic}",
            weight=0.5,
            adv_usd=adv,
            daily_volatility=vol,
            mean_order_fraction=1.0 / n_activos,
            turnover_per_year=min(max(rotacion, 0.0), 1.0) * periods_per_year,
        ))

    return {
        "available": True,
        "characteristic": characteristic,
        "periods": len(bajo),
        "legs": patas,
        "measured": {
            l.name: {"adv_usd": round(l.adv_usd, 2),
                     "daily_volatility": round(l.daily_volatility, 6),
                     "n_assets": int(round(1.0 / l.mean_order_fraction)),
                     "turnover_per_year": round(l.turnover_per_year, 2)}
            for l in patas
        },
        "note": (
            f"Patas extremas de la ordenación por «{characteristic}» sobre "
            f"{len(bajo)} periodos. El volumen medio diario sale del volumen en "
            f"dólares semanal dividido por {days_per_period:g}, con la MEDIANA de "
            f"los activos de cada pata, y la rotación está medida sobre la "
            f"pertenencia real a los quintiles, no supuesta."),
    }


def _fmt_usd(x: float) -> str:
    if x >= 1e9:
        return f"{x / 1e9:,.2f} mil millones USD"
    if x >= 1e6:
        return f"{x / 1e6:,.2f} millones USD"
    return f"{x:,.0f} USD"


def self_note(out: dict, demostrado: bool, alpha_result: dict) -> str:
    """El diagnóstico en palabras, que es lo que se lee de verdad."""
    alfa = out["gross_alpha_pct"]
    if not demostrado:
        return (f"El alfa bruta ({alfa:+.2f} % anual) no se distingue de cero tras "
                "los factores, así que no hay techo que publicar: el techo de un alfa "
                "que no existe es un número sin significado. La curva enseña solo lo "
                "que costaría ejecutar a cada tamaño.")

    partes = []
    if out["ceiling_usd"] is not None:
        motivo = ("el impacto se come el alfa" if out["ceiling_binding"] == "ALPHA"
                  else "cada orden pasaría del "
                       f"{out['max_participation_pct']:.0f} % del volumen diario")
        partes.append(f"Alfa de {alfa:+.2f} % anual hasta unos "
                      f"{_fmt_usd(out['ceiling_usd'])}; por encima, {motivo}.")
    if out["prudent_ceiling_usd"] is not None:
        partes.append("Con el extremo inferior del intervalo al 95 % del alfa "
                      f"({out['gross_alpha_low_pct']:+.2f} %), el techo prudente es "
                      f"{_fmt_usd(out['prudent_ceiling_usd'])}.")
    elif out["gross_alpha_low_pct"] is not None:
        partes.append("El extremo inferior del intervalo al 95 % del alfa es "
                      f"{out['gross_alpha_low_pct']:+.2f} %: no hay tamaño, ni "
                      "siquiera cero, al que se pueda afirmar con prudencia que el "
                      "alfa existe.")
    else:
        partes.append("El ajuste es degenerado y el error estándar del alfa no se "
                      "puede recuperar: no hay techo prudente.")
    partes.append("El techo crece con el cuadrado del alfa y cae con el cuadrado de "
                  "la rotación: doblar la rotación lo divide entre cuatro.")
    return " ".join(partes)
