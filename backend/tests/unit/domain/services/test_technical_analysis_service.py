"""
test_technical_analysis_service.py — Pruebas unitarias del motor de analisis tecnico.

Ubicacion destino:
    backend/tests/unit/domain/services/test_technical_analysis_service.py

El servicio de analisis tecnico es codigo de dominio puro: depende unicamente de
pandas, numpy y la libreria 'ta'. No requiere base de datos, ni red, ni Django,
por lo que puede verificarse por completo con series OHLCV sinteticas.

Las series se construyen de forma determinista para que cada prueba compruebe un
comportamiento concreto y reproducible:
  - Serie estrictamente creciente  -> momento alcista, RSI saturado al alza.
  - Serie estrictamente decreciente -> momento bajista, RSI saturado a la baja.
  - Serie plana                     -> indicadores sin señal.
  - Serie oscilante (sinusoide)     -> genera cruces y operaciones de backtest.
  - Velas construidas a medida      -> patrones de vela concretos.
"""

import math

import numpy as np
import pandas as pd
import pytest

from core.domain.services.technical_analysis_service import (
    SIGNAL_BUY,
    SIGNAL_NEUTRAL,
    SIGNAL_SELL,
    SIGNAL_STRONG_BUY,
    SIGNAL_STRONG_SELL,
    STRATEGIES,
    calculate_indicator,
    calculate_signals_dashboard,
    detect_candle_patterns,
    predict_price_direction,
    run_backtest,
)

pytestmark = pytest.mark.unit

TODAS_LAS_SENALES = {
    SIGNAL_BUY,
    SIGNAL_SELL,
    SIGNAL_NEUTRAL,
    SIGNAL_STRONG_BUY,
    SIGNAL_STRONG_SELL,
}


# ══════════════════════════════════════════════════════════════════
# Constructores de series sinteticas
# ══════════════════════════════════════════════════════════════════

def ohlcv(closes, volume=1000.0, mecha=0.5, con_timestamp=False):
    """
    Construye un DataFrame OHLCV coherente a partir de una lista de cierres.

    La apertura de cada vela es el cierre de la anterior, y las mechas se
    separan del cuerpo lo justo para que el rango nunca sea cero.
    """
    closes = [float(c) for c in closes]
    opens = [closes[0]] + closes[:-1]
    highs = [max(o, c) + mecha for o, c in zip(opens, closes)]
    lows = [min(o, c) - mecha for o, c in zip(opens, closes)]
    datos = {
        "open": opens,
        "high": highs,
        "low": lows,
        "close": closes,
        "volume": [volume] * len(closes),
    }
    if con_timestamp:
        base = 1_700_000_000_000  # milisegundos
        datos["timestamp"] = [base + i * 86_400_000 for i in range(len(closes))]
    return pd.DataFrame(datos)


def serie_creciente(n=120, inicio=100.0, paso=1.0):
    return ohlcv([inicio + i * paso for i in range(n)])


def serie_decreciente(n=120, inicio=300.0, paso=1.0):
    return ohlcv([inicio - i * paso for i in range(n)])


def serie_plana(n=120, valor=100.0):
    return ohlcv([valor] * n)


def serie_oscilante(n=300, centro=100.0, amplitud=20.0, periodo=40.0):
    return ohlcv(
        [centro + amplitud * math.sin(2 * math.pi * i / periodo) for i in range(n)],
        con_timestamp=True,
    )


def serie_aleatoria(n=250, semilla=42, inicio=100.0):
    """Paseo aleatorio reproducible, mas parecido a una serie real."""
    rng = np.random.default_rng(semilla)
    precios = [inicio]
    for _ in range(n - 1):
        precios.append(max(1.0, precios[-1] * (1 + rng.normal(0, 0.02))))
    return ohlcv(precios)


# ══════════════════════════════════════════════════════════════════
# 1. calculate_indicator
# ══════════════════════════════════════════════════════════════════

class TestCalculateIndicatorEstructura:

    @pytest.mark.parametrize("tipo", ["RSI", "MACD", "SMA", "EMA", "BOLLINGER"])
    def test_devuelve_las_claves_comunes(self, tipo):
        r = calculate_indicator(serie_creciente(), tipo)
        for clave in ("indicator", "value", "signal", "interpretation"):
            assert clave in r
        assert r["indicator"] == tipo
        assert r["signal"] in TODAS_LAS_SENALES
        assert isinstance(r["interpretation"], str) and r["interpretation"]

    @pytest.mark.parametrize("tipo", ["rsi", "Macd", "bollinger"])
    def test_el_tipo_es_insensible_a_mayusculas(self, tipo):
        r = calculate_indicator(serie_creciente(), tipo)
        assert r["indicator"] == tipo.upper()

    def test_indicador_desconocido_devuelve_resultado_vacio(self):
        r = calculate_indicator(serie_creciente(), "INVENTADO")
        assert r["value"] is None
        assert r["signal"] == SIGNAL_NEUTRAL
        assert r["series"] == []
        assert "No se pudo calcular" in r["interpretation"]

    def test_datos_insuficientes_no_lanza_excepcion(self):
        r = calculate_indicator(ohlcv([100, 101, 102, 103, 104]), "RSI")
        assert r["signal"] == SIGNAL_NEUTRAL
        assert "insuficientes" in r["interpretation"].lower()


class TestCalculateIndicatorRSI:

    def test_serie_creciente_satura_el_rsi_y_avisa_de_sobrecompra(self):
        r = calculate_indicator(serie_creciente(), "RSI")
        assert r["value"] > 70
        assert r["signal"] == SIGNAL_SELL
        assert "SOBRECOMPRA" in r["interpretation"]

    def test_serie_decreciente_satura_el_rsi_y_avisa_de_sobreventa(self):
        r = calculate_indicator(serie_decreciente(), "RSI")
        assert r["value"] < 30
        assert r["signal"] == SIGNAL_BUY
        assert "SOBREVENTA" in r["interpretation"]

    def test_el_rsi_siempre_queda_entre_0_y_100(self):
        for df in (serie_creciente(), serie_decreciente(), serie_aleatoria()):
            valor = calculate_indicator(df, "RSI")["value"]
            assert 0.0 <= valor <= 100.0

    def test_devuelve_la_serie_historica_recortada(self):
        r = calculate_indicator(serie_creciente(n=200), "RSI")
        assert len(r["series"]) == 50


class TestCalculateIndicatorMACD:

    def test_tendencia_alcista_situa_el_macd_sobre_su_senal(self):
        r = calculate_indicator(serie_creciente(), "MACD")
        assert r["value"] > r["signal_line"]
        assert r["signal"] == SIGNAL_BUY

    def test_tendencia_bajista_situa_el_macd_bajo_su_senal(self):
        r = calculate_indicator(serie_decreciente(), "MACD")
        assert r["value"] < r["signal_line"]
        assert r["signal"] == SIGNAL_SELL

    def test_el_histograma_es_la_diferencia_entre_macd_y_senal(self):
        r = calculate_indicator(serie_aleatoria(), "MACD")
        assert r["histogram"] == pytest.approx(r["value"] - r["signal_line"], abs=1e-4)


class TestCalculateIndicatorMediasMoviles:

    def test_sma_precio_por_encima_de_la_media_indica_compra(self):
        r = calculate_indicator(serie_creciente(), "SMA")
        assert r["sma_20"] is not None and r["sma_50"] is not None
        assert r["signal"] == SIGNAL_BUY

    def test_sma_precio_por_debajo_de_la_media_indica_venta(self):
        r = calculate_indicator(serie_decreciente(), "SMA")
        assert r["signal"] == SIGNAL_SELL

    def test_sma20_reacciona_antes_que_sma50_en_tendencia(self):
        r = calculate_indicator(serie_creciente(), "SMA")
        assert r["sma_20"] > r["sma_50"]

    def test_ema_cruce_alcista(self):
        r = calculate_indicator(serie_creciente(), "EMA")
        assert r["ema_12"] > r["ema_26"]
        assert r["signal"] == SIGNAL_BUY

    def test_ema_cruce_bajista(self):
        r = calculate_indicator(serie_decreciente(), "EMA")
        assert r["ema_12"] < r["ema_26"]
        assert r["signal"] == SIGNAL_SELL


class TestCalculateIndicatorBollinger:

    def test_las_bandas_estan_ordenadas(self):
        r = calculate_indicator(serie_aleatoria(), "BOLLINGER")
        assert r["lower"] <= r["middle"] <= r["upper"]

    def test_salto_al_alza_supera_la_banda_superior(self):
        df = ohlcv([100.0] * 30 + [130.0])
        r = calculate_indicator(df, "BOLLINGER")
        assert r["signal"] == SIGNAL_SELL
        assert "sobrecompra" in r["interpretation"]

    def test_salto_a_la_baja_perfora_la_banda_inferior(self):
        df = ohlcv([100.0] * 30 + [70.0])
        r = calculate_indicator(df, "BOLLINGER")
        assert r["signal"] == SIGNAL_BUY
        assert "sobreventa" in r["interpretation"]

    def test_precio_dentro_de_las_bandas_es_neutral(self):
        r = calculate_indicator(serie_plana(), "BOLLINGER")
        assert r["signal"] == SIGNAL_NEUTRAL


# ══════════════════════════════════════════════════════════════════
# 2. calculate_signals_dashboard
# ══════════════════════════════════════════════════════════════════

class TestCuadroDeSenales:

    def test_calcula_los_once_indicadores_con_datos_suficientes(self):
        r = calculate_signals_dashboard(serie_aleatoria(n=250))
        assert len(r["indicators"]) == 11

    def test_estructura_de_la_respuesta(self):
        r = calculate_signals_dashboard(serie_aleatoria())
        assert set(r) == {"indicators", "summary", "last_price"}
        assert set(r["summary"]) == {
            "verdict", "score", "buy_count", "sell_count", "neutral_count", "total",
        }
        for ind in r["indicators"]:
            assert set(ind) == {"name", "value", "signal"}
            assert ind["signal"] in TODAS_LAS_SENALES

    def test_el_recuento_del_resumen_cuadra_con_los_indicadores(self):
        r = calculate_signals_dashboard(serie_aleatoria())
        s = r["summary"]
        assert s["total"] == len(r["indicators"])
        assert s["buy_count"] + s["sell_count"] + s["neutral_count"] == s["total"]

    def test_el_veredicto_es_coherente_con_la_puntuacion(self):
        """El veredicto debe derivarse de la puntuacion segun los umbrales fijados."""
        pesos = {SIGNAL_BUY: 1, SIGNAL_SELL: -1, SIGNAL_NEUTRAL: 0,
                 SIGNAL_STRONG_BUY: 2, SIGNAL_STRONG_SELL: -2}
        for df in (serie_creciente(), serie_decreciente(), serie_aleatoria()):
            r = calculate_signals_dashboard(df)
            indicadores = r["indicators"]
            esperado = sum(pesos[i["signal"]] for i in indicadores) / (len(indicadores) or 1)
            assert r["summary"]["score"] == pytest.approx(round(esperado, 2))

            if esperado > 0.5:
                assert r["summary"]["verdict"] == SIGNAL_STRONG_BUY
            elif esperado > 0:
                assert r["summary"]["verdict"] == SIGNAL_BUY
            elif esperado < -0.5:
                assert r["summary"]["verdict"] == SIGNAL_STRONG_SELL
            elif esperado < 0:
                assert r["summary"]["verdict"] == SIGNAL_SELL
            else:
                assert r["summary"]["verdict"] == SIGNAL_NEUTRAL

    def test_el_ultimo_precio_es_el_cierre_de_la_ultima_vela(self):
        df = serie_aleatoria()
        r = calculate_signals_dashboard(df)
        assert r["last_price"] == pytest.approx(float(df["close"].iloc[-1]))

    def test_con_pocas_velas_omite_los_indicadores_no_calculables(self):
        r = calculate_signals_dashboard(ohlcv([100 + i for i in range(15)]))
        assert len(r["indicators"]) < 11
        assert r["summary"]["total"] == len(r["indicators"])


# ══════════════════════════════════════════════════════════════════
# 3. detect_candle_patterns
# ══════════════════════════════════════════════════════════════════

def _velas(filas):
    """Construye un DataFrame a partir de tuplas (open, high, low, close)."""
    o, h, l, c = zip(*filas)
    return pd.DataFrame({
        "open": list(o), "high": list(h), "low": list(l), "close": list(c),
        "volume": [1000.0] * len(filas),
    })


def _nombres(df):
    return {p["name"] for p in detect_candle_patterns(df)}


class TestPatronesDeVela:

    def test_menos_de_cinco_velas_no_detecta_nada(self):
        assert detect_candle_patterns(_velas([(100, 101, 99, 100)] * 4)) == []

    def test_rango_nulo_no_provoca_division_por_cero(self):
        # Vela sin recorrido: open == high == low == close
        df = _velas([(100, 100, 100, 100)] * 6)
        assert detect_candle_patterns(df) == []

    def test_detecta_doji(self):
        base = [(100, 101, 99, 100.2)] * 4
        doji = (100, 105, 95, 100.1)  # cuerpo minimo frente a un rango amplio
        assert "Doji" in _nombres(_velas(base + [doji]))

    def test_detecta_hammer(self):
        base = [(100, 101, 99, 100)] * 4
        # Alcista, mecha inferior larga, mecha superior corta
        hammer = (100, 101.4, 94, 101)
        assert "Hammer" in _nombres(_velas(base + [hammer]))

    def test_detecta_inverted_hammer(self):
        base = [(100, 101, 99, 100)] * 4
        inverted = (100, 107, 99.9, 101)
        assert "Inverted Hammer" in _nombres(_velas(base + [inverted]))

    def test_detecta_shooting_star(self):
        base = [(100, 101, 99, 100)] * 4
        estrella = (101, 108, 99.9, 100)  # bajista con mecha superior larga
        assert "Shooting Star" in _nombres(_velas(base + [estrella]))

    def test_detecta_bullish_engulfing(self):
        base = [(100, 101, 99, 100)] * 3
        roja = (105, 106, 99, 100)          # bajista
        verde = (99, 107, 98, 106)          # abre por debajo del cierre previo y cierra por encima de su apertura
        assert "Bullish Engulfing" in _nombres(_velas(base + [roja, verde]))

    def test_detecta_bearish_engulfing(self):
        base = [(100, 101, 99, 100)] * 3
        verde = (100, 106, 99, 105)         # alcista
        roja = (106, 107, 98, 99)           # abre por encima del cierre previo y cierra por debajo de su apertura
        assert "Bearish Engulfing" in _nombres(_velas(base + [verde, roja]))

    def test_detecta_morning_star(self):
        base = [(100, 101, 99, 100)] * 2
        primera = (110, 110.5, 99.5, 100)   # bajista con cuerpo grande
        segunda = (100, 103, 97, 100.2)     # cuerpo pequeño
        tercera = (100, 112, 99.5, 111)     # alcista con cuerpo grande
        assert "Morning Star" in _nombres(_velas(base + [primera, segunda, tercera]))

    def test_detecta_evening_star(self):
        base = [(100, 101, 99, 100)] * 2
        primera = (100, 110.5, 99.5, 110)   # alcista con cuerpo grande
        segunda = (110, 113, 107, 110.2)    # cuerpo pequeño
        tercera = (110, 110.5, 98, 99)      # bajista con cuerpo grande
        assert "Evening Star" in _nombres(_velas(base + [primera, segunda, tercera]))

    def test_detecta_three_white_soldiers(self):
        base = [(100, 101, 99, 100)] * 2
        filas = [(100, 105, 99, 104), (101, 108, 100, 107), (102, 112, 101, 110)]
        assert "Three White Soldiers" in _nombres(_velas(base + filas))

    def test_detecta_three_black_crows(self):
        base = [(120, 121, 119, 120)] * 2
        filas = [(112, 113, 107, 108), (111, 112, 104, 105), (110, 111, 101, 102)]
        assert "Three Black Crows" in _nombres(_velas(base + filas))

    def test_cada_patron_devuelve_la_estructura_esperada(self):
        base = [(100, 101, 99, 100)] * 2
        filas = [(100, 105, 99, 104), (101, 108, 100, 107), (102, 112, 101, 110)]
        for p in detect_candle_patterns(_velas(base + filas)):
            assert set(p) == {"name", "index", "signal", "reliability", "description"}
            assert p["signal"] in {"COMPRA", "VENTA", "NEUTRAL"}
            assert p["reliability"] in {"ALTA", "MEDIA", "BAJA"}
            assert p["index"] < 0, "El indice debe ser relativo al final de la serie"

    def test_solo_examina_las_ultimas_cinco_velas(self):
        martillo = (100, 101.4, 94, 101)
        relleno = [(100, 101, 99, 100)] * 10
        # El martillo queda fuera de la ventana de las ultimas cinco velas
        assert "Hammer" not in _nombres(_velas([martillo] + relleno))


# ══════════════════════════════════════════════════════════════════
# 4. predict_price_direction
# ══════════════════════════════════════════════════════════════════

class TestPrediccionRandomForest:

    def test_menos_de_cien_velas_no_entrena(self):
        r = predict_price_direction(serie_aleatoria(n=80))
        assert r["prediction"] == "INSUFFICIENT_DATA"
        assert r["confidence"] == 0
        assert "message" in r

    def test_estructura_de_la_prediccion(self):
        r = predict_price_direction(serie_aleatoria(n=250))
        assert r["prediction"] in {"ALCISTA", "BAJISTA"}
        assert r["model"] == "RandomForest"
        assert 0.0 <= r["confidence"] <= 1.0
        assert 0.0 <= r["cv_accuracy"] <= 1.0
        assert r["cv_std"] >= 0.0
        assert "disclaimer" in r

    def test_la_confianza_es_la_probabilidad_mayoritaria(self):
        r = predict_price_direction(serie_aleatoria(n=250))
        assert r["confidence"] >= 0.5

    def test_devuelve_la_importancia_de_las_ocho_variables_principales(self):
        r = predict_price_direction(serie_aleatoria(n=250))
        imp = r["features_importance"]
        assert len(imp) == 8
        assert all(set(f) == {"feature", "importance"} for f in imp)
        valores = [f["importance"] for f in imp]
        assert valores == sorted(valores, reverse=True), "Deben venir ordenadas de mayor a menor"
        assert all(0.0 <= v <= 1.0 for v in valores)

    def test_es_reproducible_con_la_misma_entrada(self):
        """El modelo fija una semilla, luego dos ejecuciones deben coincidir."""
        df = serie_aleatoria(n=250)
        assert predict_price_direction(df) == predict_price_direction(df)

    def test_volumen_nulo_no_degenera_el_conjunto_de_entrenamiento(self):
        """Con volumen cero, vol_change no debe vaciar el DataFrame al eliminar NaN."""
        df = serie_aleatoria(n=250)
        df["volume"] = 0.0
        r = predict_price_direction(df)
        assert r["prediction"] in {"ALCISTA", "BAJISTA"}

    def test_el_horizonte_se_propaga_a_la_respuesta(self):
        r = predict_price_direction(serie_aleatoria(n=250), horizon=10)
        assert r["horizon"] == 10


# ══════════════════════════════════════════════════════════════════
# 5. run_backtest
# ══════════════════════════════════════════════════════════════════

class TestBacktestValidaciones:

    def test_estrategia_desconocida_devuelve_error(self):
        r = run_backtest(serie_oscilante(), "no_existe")
        assert "error" in r

    def test_menos_de_sesenta_velas_devuelve_error(self):
        r = run_backtest(serie_oscilante(n=50), "rsi_reversal")
        assert "error" in r
        assert "60 velas" in r["error"]

    def test_el_catalogo_expone_las_cinco_estrategias(self):
        assert len(STRATEGIES) == 5
        assert set(STRATEGIES) == {
            "rsi_reversal", "macd_crossover", "bollinger_bounce",
            "sma_crossover", "ema_trend",
        }
        for info in STRATEGIES.values():
            assert info["name"] and info["description"]


@pytest.mark.parametrize("clave", list(STRATEGIES))
class TestBacktestTodasLasEstrategias:

    def test_devuelve_todas_las_metricas(self, clave):
        r = run_backtest(serie_oscilante(), clave)
        esperadas = {
            "strategy", "strategy_key", "description", "initial_capital",
            "final_capital", "total_return_pct", "buy_hold_return_pct",
            "start_date", "end_date", "candles_count", "total_trades",
            "win_rate_pct", "avg_win_pct", "avg_loss_pct", "max_drawdown_pct",
            "trades",
        }
        assert esperadas.issubset(set(r))
        assert r["strategy_key"] == clave
        assert r["strategy"] == STRATEGIES[clave]["name"]

    def test_el_retorno_es_coherente_con_el_capital_final(self, clave):
        r = run_backtest(serie_oscilante(), clave, initial_capital=10_000.0)
        esperado = (r["final_capital"] - 10_000.0) / 10_000.0 * 100
        assert r["total_return_pct"] == pytest.approx(esperado, abs=0.02)

    def test_las_metricas_estan_en_rangos_validos(self, clave):
        r = run_backtest(serie_oscilante(), clave)
        assert 0 <= r["win_rate_pct"] <= 100
        assert 0 <= r["max_drawdown_pct"] <= 100
        assert r["total_trades"] >= 0
        assert r["final_capital"] >= 0
        assert r["candles_count"] == 300

    def test_solo_conserva_las_ultimas_veinte_operaciones(self, clave):
        r = run_backtest(serie_oscilante(), clave)
        assert len(r["trades"]) == min(r["total_trades"], 20)

    def test_cada_operacion_esta_bien_formada(self, clave):
        r = run_backtest(serie_oscilante(), clave)
        for t in r["trades"]:
            assert set(t) == {
                "entry_index", "exit_index", "entry_price",
                "exit_price", "pnl_pct", "result",
            }
            assert t["exit_index"] > t["entry_index"]
            assert t["result"] == ("WIN" if t["pnl_pct"] > 0 else "LOSS")


class TestBacktestComportamiento:

    def test_el_capital_inicial_se_respeta(self):
        r = run_backtest(serie_oscilante(), "rsi_reversal", initial_capital=5_000.0)
        assert r["initial_capital"] == 5_000.0

    def test_comprar_y_mantener_se_calcula_sobre_los_extremos_de_la_serie(self):
        """La referencia paga las mismas comisiones que las estrategias."""
        df = serie_oscilante()
        r = run_backtest(df, "rsi_reversal")
        primero = float(df["close"].iloc[0])
        ultimo = float(df["close"].iloc[-1])
        f = r["fee_pct"] / 100
        assert r["buy_hold_return_pct"] == pytest.approx(
            ((ultimo / primero) * (1 - f) ** 2 - 1) * 100, abs=0.02
        )

    def test_sin_comision_comprar_y_mantener_es_la_variacion_del_precio(self):
        df = serie_oscilante()
        r = run_backtest(df, "rsi_reversal", fee_pct=0.0)
        primero = float(df["close"].iloc[0])
        ultimo = float(df["close"].iloc[-1])
        assert r["buy_hold_return_pct"] == pytest.approx(
            (ultimo - primero) / primero * 100, abs=0.02
        )

    def test_una_serie_sin_senales_no_genera_operaciones(self):
        r = run_backtest(serie_plana(n=120), "rsi_reversal")
        assert r["total_trades"] == 0
        assert r["total_return_pct"] == pytest.approx(0.0, abs=0.01)
        assert r["win_rate_pct"] == 0

    def test_informa_del_periodo_cuando_hay_marcas_de_tiempo(self):
        r = run_backtest(serie_oscilante(), "macd_crossover")
        assert r["start_date"] is not None and r["end_date"] is not None
        assert r["start_date"] < r["end_date"]

    def test_omite_el_periodo_cuando_no_hay_marcas_de_tiempo(self):
        df = ohlcv([100 + 10 * math.sin(i / 6) for i in range(200)])
        r = run_backtest(df, "macd_crossover")
        assert r["start_date"] is None
        assert r["end_date"] is None

    def test_estrategias_distintas_producen_resultados_distintos(self):
        df = serie_oscilante()
        resultados = {c: run_backtest(df, c)["total_return_pct"] for c in STRATEGIES}
        assert len(set(resultados.values())) > 1, (
            "Si todas las estrategias devuelven lo mismo, la logica de señales no discrimina"
        )

# ══════════════════════════════════════════════════════════════════
# 6. Ejecución sin sesgo de anticipación y comisiones (v1.140.0)
# ══════════════════════════════════════════════════════════════════

def serie_con_aperturas_distintas(n=300):
    """Serie oscilante cuya apertura difiere del cierre anterior.

    Así se distingue si una orden se ha ejecutado al cierre de la vela de la
    señal (sesgo de anticipación) o a la apertura de la siguiente.
    """
    df = serie_oscilante(n=n)
    df["open"] = df["close"].shift(1).fillna(df["close"].iloc[0]) + 0.37
    df["high"] = df[["open", "close"]].max(axis=1) + 0.5
    df["low"] = df[["open", "close"]].min(axis=1) - 0.5
    return df


@pytest.mark.parametrize("clave", list(STRATEGIES))
class TestBacktestEjecucionSinAnticipacion:

    def test_las_entradas_se_ejecutan_a_la_apertura_de_la_vela_siguiente(self, clave):
        df = serie_con_aperturas_distintas()
        r = run_backtest(df, clave)
        for t in r["trades"]:
            assert t["entry_index"] >= 1, "Ninguna orden puede ejecutarse en la primera vela"
            assert t["entry_price"] == pytest.approx(float(df["open"].iloc[t["entry_index"]]), abs=1e-4)

    def test_las_salidas_se_ejecutan_a_la_apertura_salvo_la_liquidacion_final(self, clave):
        df = serie_con_aperturas_distintas()
        r = run_backtest(df, clave)
        ultima = len(df) - 1
        for t in r["trades"]:
            apertura = float(df["open"].iloc[t["exit_index"]])
            if t["exit_index"] == ultima:
                # En la última vela puede ser una venta ordenada en la vela
                # anterior (a la apertura) o la liquidación final (al cierre).
                cierre = float(df["close"].iloc[-1])
                assert min(abs(t["exit_price"] - apertura), abs(t["exit_price"] - cierre)) < 1e-4
            else:
                assert t["exit_price"] == pytest.approx(apertura, abs=1e-4)

    def test_informa_del_modelo_de_ejecucion_y_la_comision(self, clave):
        r = run_backtest(serie_oscilante(), clave)
        assert r["execution"] == "next_open"
        assert r["fee_pct"] == pytest.approx(0.1)


class TestBacktestComisiones:

    def test_la_comision_reduce_el_resultado_cuando_hay_operaciones(self):
        df = serie_oscilante()
        sin = run_backtest(df, "macd_crossover", fee_pct=0.0)
        con = run_backtest(df, "macd_crossover", fee_pct=0.5)
        assert sin["total_trades"] > 0
        assert con["final_capital"] < sin["final_capital"]

    def test_la_comision_no_afecta_si_no_hay_operaciones(self):
        df = serie_plana(n=120)
        r = run_backtest(df, "rsi_reversal", fee_pct=1.0)
        assert r["total_trades"] == 0
        assert r["final_capital"] == pytest.approx(r["initial_capital"])

    def test_el_resultado_de_cada_operacion_descuenta_las_dos_comisiones(self):
        df = serie_con_aperturas_distintas()
        r = run_backtest(df, "macd_crossover", fee_pct=0.2)
        f = 0.002
        for t in r["trades"]:
            bruto = t["exit_price"] / t["entry_price"]
            assert t["pnl_pct"] == pytest.approx((bruto * (1 - f) ** 2 - 1) * 100, abs=0.02)

    def test_una_comision_negativa_se_trata_como_cero(self):
        df = serie_oscilante()
        assert run_backtest(df, "ema_trend", fee_pct=-1.0)["final_capital"] == pytest.approx(
            run_backtest(df, "ema_trend", fee_pct=0.0)["final_capital"]
        )


# ══════════════════════════════════════════════════════════════════
# 7. Validación temporal del modelo predictivo (v1.140.0)
# ══════════════════════════════════════════════════════════════════

def paseo_aleatorio(n=500, semilla=42):
    """Paseo aleatorio multiplicativo: por construcción, impredecible."""
    rng = np.random.default_rng(semilla)
    precios = [100.0]
    for _ in range(n - 1):
        precios.append(precios[-1] * (1 + rng.normal(0, 0.02)))
    return ohlcv(precios)


class TestPrediccionValidacionTemporal:

    def test_informa_del_esquema_de_validacion_y_de_la_referencia(self):
        r = predict_price_direction(serie_aleatoria(n=250))
        assert r["cv_method"] == "temporal"
        assert 2 <= r["cv_splits"] <= 5
        assert 0.0 <= r["baseline_accuracy"] <= 1.0
        assert isinstance(r["beats_baseline"], bool)

    def test_supera_la_referencia_solo_si_es_mayor_y_significativo(self):
        r = predict_price_direction(paseo_aleatorio())
        if r["beats_baseline"]:
            assert r["cv_accuracy"] > max(r["baseline_accuracy"], 0.5)
            assert r["p_value"] < 0.05

    def test_en_un_paseo_aleatorio_no_se_declara_capacidad_predictiva(self):
        r = predict_price_direction(paseo_aleatorio())
        assert 0.0 <= r["p_value"] <= 1.0
        assert r["beats_baseline"] is False

    def test_en_una_serie_con_patron_repetitivo_si_se_declara(self):
        """Una sinusoide perfecta es predecible: el modelo debe detectarlo."""
        r = predict_price_direction(serie_oscilante(n=400))
        assert r["beats_baseline"] is True
        assert r["cv_accuracy"] > 0.8

    def test_en_un_paseo_aleatorio_la_exactitud_no_se_infla(self):
        """Con una validación que no filtra el futuro, una serie impredecible
        no puede dar exactitudes altas. Con particiones aleatorias sí las daba
        (fuga de información por el solapamiento de las etiquetas)."""
        r = predict_price_direction(paseo_aleatorio())
        assert r["cv_accuracy"] < 0.65

    def test_con_pocas_muestras_usa_el_minimo_de_dos_particiones(self):
        r = predict_price_direction(serie_aleatoria(n=150))
        if r["prediction"] != "INSUFFICIENT_DATA":
            assert r["cv_splits"] == 2
