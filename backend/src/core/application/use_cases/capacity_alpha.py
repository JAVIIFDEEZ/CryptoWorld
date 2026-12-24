"""
capacity_alpha.py — ¿Hasta qué tamaño le queda alfa a esta estrategia?

Junta las dos mitades que `info/ineficiencias.md` (1.347) encontró separadas:
el alfa contra los factores de cripto (`factor_study`) y el coste de ejecutar a
cada tamaño (`market_impact`). La salida es una curva —alfa neta en función del
patrimonio— y el punto donde cruza cero.

Qué se re-ejecuta, y por qué
────────────────────────────
Las métricas guardadas de una estrategia no incluyen su serie de retornos con
fechas, y sin fechas no hay forma honesta de emparejar cada semana de la
estrategia con la semana del factor. Por eso la estrategia se re-ejecuta sobre el
almacén con el MISMO motor y los mismos costes que el gating (`_segment_backtest`
con `DEFAULT_COSTS`, y el funding si el almacén lo tiene), su curva de patrimonio
se pasa a retornos diarios y estos a semanas con la etiqueta de los factores.

Dos cosas se miden con velas distintas, a propósito:

  · El alfa y la rotación salen de las velas del marco de la estrategia.
  · El volumen medio y la volatilidad, que alimentan el impacto, salen de velas
    DIARIAS: el modelo de raíz cuadrada está calibrado con cifras diarias, y el
    volumen de una vela de una hora no es un volumen diario.

Lo que el resultado no puede saber, y dice
──────────────────────────────────────────
  · Los factores se miden sobre los activos con más capitalización HOY
    (supervivientes), así que sus primas están sesgadas al alza y el alfa contra
    ellos, a la baja. Lo declara `factor_study`.
  · Una estrategia intradía evaluada sobre pocas semanas no tiene muestra para
    una regresión semanal: se rechaza con el número de semanas que hay y las que
    hacen falta.
"""

from __future__ import annotations

import logging

from core.domain.services import capacity_alpha as cap
from core.domain.services import market_impact as mi

logger = logging.getLogger(__name__)

# Días de historia a cubrir. Dos años dan ~104 semanas: el orden de magnitud
# mínimo para una regresión de cuatro parámetros con errores robustos.
DEFAULT_DAYS = 730

# Tope de velas a cargar del marco de la estrategia. Con 1h, 730 días son 17.520
# velas; el tope mantiene la re-ejecución en segundos. Si se queda corto en
# semanas, la salida lo dice.
MAX_CANDLES = 6_000

# Velas mínimas para que la re-ejecución signifique algo.
MIN_CANDLES = 60

# Ventana de calibración del impacto, en días (la misma que la escalera de coste).
LIQUIDITY_WINDOW_DAYS = 30


def _load_strategy_frame(symbol: str, interval: str, limit: int):
    """Velas del marco de la estrategia: almacén primero, remoto si no basta."""
    from core.application.use_cases import ohlcv_store

    df = None
    fuente = None
    try:
        df = ohlcv_store.load_dataframe(symbol, interval, limit)
        fuente = "store"
    except Exception:  # noqa: BLE001 — sin almacén se intenta en remoto
        df = None
    if df is None or len(df) < MIN_CANDLES:
        try:
            from core.application.use_cases.ohlcv_fetcher import fetch_ohlcv_dataframe
            res = fetch_ohlcv_dataframe(symbol=symbol, interval=interval, limit=limit)
            if res is not None and res.df is not None and len(res.df) >= MIN_CANDLES:
                return res.df, res.source
        except Exception as exc:  # noqa: BLE001
            logger.info("capacity_alpha: sin remoto para %s/%s: %s", symbol, interval, exc)
        return df, fuente

    # La ruta del almacén no adjunta el funding: se adjunta aquí, igual que hace
    # el fetcher en su ruta histórica, para que un perpetuo pague lo que pagó.
    try:
        from core.application.use_cases import funding_store
        df = funding_store.attach_funding(df, symbol, interval)
    except Exception:  # noqa: BLE001 — sin histórico de funding se sigue sin él
        pass
    return df, fuente


def rerun_strategy(strat, days: int = DEFAULT_DAYS) -> dict:
    """
    Re-ejecuta una estrategia guardada sobre su activo y su marco.

    Devuelve los retornos diarios, la rotación anual, la fracción media del
    patrimonio por orden y el tramo cubierto, o `available: False` con el motivo.
    """
    from core.domain.services import backtest_metrics as metrics
    from core.domain.services.portfolio_analysis import daily_returns_from_equity
    from core.domain.services.strategy_evaluation import DEFAULT_COSTS, _segment_backtest

    symbol = strat.asset.symbol if getattr(strat, "asset", None) else None
    if not symbol:
        return {"available": False,
                "note": "La estrategia no tiene activo asociado: no se puede re-ejecutar."}

    bars_per_day = metrics.annualization_factor(strat.interval) / 365.0
    limite = int(min(MAX_CANDLES, max(MIN_CANDLES, days * bars_per_day)))
    df, fuente = _load_strategy_frame(symbol, strat.interval, limite)
    if df is None or len(df) < MIN_CANDLES:
        return {"available": False, "symbol": symbol,
                "note": (f"Sin velas suficientes de {symbol} en {strat.interval} "
                         f"(hacen falta {MIN_CANDLES}).")}

    try:
        bt = _segment_backtest(df, strat.spec, DEFAULT_COSTS)
    except Exception as exc:  # noqa: BLE001 — un spec roto se dice, no revienta
        logger.warning("capacity_alpha: re-ejecución fallida #%s: %s", strat.id, exc)
        return {"available": False, "symbol": symbol,
                "note": f"La estrategia no se pudo re-ejecutar: {exc}"}

    timestamps = df["timestamp"].astype("int64").tolist()
    diarios = daily_returns_from_equity(timestamps, bt.get("equity_curve") or [])
    span_days = (timestamps[-1] - timestamps[0]) / 86_400_000.0 if len(timestamps) > 1 else 0.0
    trades = bt.get("trades") or []
    n_ordenes = 2 * len(trades)
    rotacion = float(bt.get("turnover") or 0.0)

    return {
        "available": True,
        "symbol": symbol,
        "interval": strat.interval,
        "candles": int(len(df)),
        "data_source": fuente,
        "span_days": round(span_days, 2),
        "daily_returns": diarios,
        "n_trades": len(trades),
        "turnover_total": rotacion,
        "turnover_per_year": cap.annual_turnover(rotacion, span_days),
        # Fracción media del patrimonio que mueve cada orden: la rotación total
        # repartida entre las órdenes. 1,0 si entra siempre con todo.
        "mean_order_fraction": (rotacion / n_ordenes) if n_ordenes else None,
        "funding_included": "funding_rate" in df.columns,
    }


def daily_liquidity(symbol: str, window_days: int = LIQUIDITY_WINDOW_DAYS) -> dict:
    """Volumen medio diario en USD y volatilidad diaria, de velas DIARIAS."""
    from core.application.use_cases import ohlcv_store

    df = None
    try:
        df = ohlcv_store.load_dataframe(symbol, "1d", window_days + 5)
    except Exception:  # noqa: BLE001
        df = None
    if df is None or len(df) < 5:
        try:
            from core.application.use_cases.ohlcv_fetcher import fetch_ohlcv_dataframe
            res = fetch_ohlcv_dataframe(symbol=symbol, interval="1d", limit=window_days + 5)
            df = res.df if res is not None else None
        except Exception:  # noqa: BLE001
            df = None
    if df is None or len(df) < 5:
        return {"available": False, "adv_usd": 0.0, "daily_volatility": 0.0}
    return {
        "available": True,
        "adv_usd": mi.average_daily_volume_usd(df, window=window_days),
        "daily_volatility": mi.daily_volatility_of(df, window=window_days),
        "window_days": int(window_days),
    }


class CapacityAlphaUseCase:
    """Alfa contra factores, neta del impacto a cada tamaño, con su techo."""

    def execute(self, strategy_id: int, notionals: tuple | None = None,
                days: int = DEFAULT_DAYS, universe_size: int | None = None) -> dict:
        from core.application.use_cases.factor_study import (
            DEFAULT_UNIVERSE, FactorStudyUseCase,
        )
        from core.infrastructure.persistence.models import StrategyDefinition

        strat = (StrategyDefinition.objects.select_related("asset")
                 .filter(id=strategy_id).first())
        if strat is None:
            return {"available": False, "error": "not_found",
                    "note": f"La estrategia {strategy_id} no existe."}

        corrida = rerun_strategy(strat, days=days)
        cabecera = {
            "strategy_id": strat.id,
            "symbol": corrida.get("symbol"),
            "interval": strat.interval,
        }
        if not corrida.get("available"):
            return {**cabecera, "available": False, "stage": "rerun",
                    "note": corrida.get("note")}

        semanales = cap.weekly_returns(corrida["daily_returns"])
        if len(semanales) < cap.MIN_WEEKS:
            return {**cabecera, "available": False, "stage": "sample",
                    "weeks": int(len(semanales)),
                    "rerun": _resumen(corrida),
                    "note": (f"La re-ejecución cubre {len(semanales)} semanas completas "
                             f"y la regresión contra los factores necesita al menos "
                             f"{cap.MIN_WEEKS}. En marcos intradía, el almacén no "
                             "guarda bastante historia para medir alfa semanal.")}

        estudio = FactorStudyUseCase().execute(
            strategy_returns=semanales, days=days,
            universe_size=universe_size or DEFAULT_UNIVERSE)
        if not estudio.get("available"):
            return {**cabecera, "available": False, "stage": "factors",
                    "rerun": _resumen(corrida),
                    "coverage": estudio.get("coverage"),
                    "note": estudio.get("note")}

        alfa = estudio.get("alpha") or {}
        liquidez = daily_liquidity(corrida["symbol"])
        curva = cap.net_alpha_curve(
            alfa,
            turnover_per_year=corrida["turnover_per_year"],
            mean_order_fraction=corrida["mean_order_fraction"],
            adv_usd=liquidez["adv_usd"],
            daily_volatility=liquidez["daily_volatility"],
            notionals=tuple(notionals) if notionals else cap.DEFAULT_NOTIONALS,
        )

        return {
            **cabecera,
            "available": bool(curva.get("available")),
            "rerun": _resumen(corrida),
            "weeks": int(len(semanales)),
            "alpha": alfa,
            "liquidity": liquidez,
            "capacity": curva,
            "survivorship_warning": estudio.get("survivorship_warning"),
            "note": curva.get("note"),
        }


def _resumen(corrida: dict) -> dict:
    """Lo que se re-ejecutó, sin la serie diaria entera."""
    return {k: corrida.get(k) for k in (
        "candles", "data_source", "span_days", "n_trades", "turnover_total",
        "turnover_per_year", "mean_order_fraction", "funding_included")}
