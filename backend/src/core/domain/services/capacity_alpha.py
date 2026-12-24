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


def _ceiling(alpha: float, turnover: float, mean_order_fraction: float,
             adv_usd: float, daily_volatility: float, gamma: float) -> float | None:
    """Patrimonio en el que el impacto anual iguala al alfa (forma cerrada)."""
    if alpha <= 0:
        return None
    denom = turnover * gamma * daily_volatility
    if denom <= 0 or mean_order_fraction <= 0:
        return None
    return float(adv_usd / mean_order_fraction * (alpha / denom) ** 2)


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
