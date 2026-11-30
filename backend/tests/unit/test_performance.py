"""
tests/unit/test_performance.py — Pruebas de rendimiento.

Verifican los criterios de rendimiento de la memoria (sección de criterios
de aceptación) sobre el motor de análisis, que es la parte del servidor con
mayor coste de cómputo, y sobre las consultas de los listados de la API.

Para reducir la variabilidad entre máquinas, cada medida toma la mediana de
varias ejecuciones y los umbrales dejan un margen amplio respecto de los
tiempos observados en desarrollo. Si una prueba falla, indica una regresión
de un orden de magnitud, no una fluctuación del entorno.
"""

import statistics
import time
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from core.domain.services.technical_analysis_service import (
    STRATEGIES,
    calculate_signals_dashboard,
    detect_candle_patterns,
    predict_price_direction,
    run_backtest,
)

pytestmark = pytest.mark.performance


def serie_realista(n, semilla=7):
    rng = np.random.default_rng(semilla)
    cierres = 100.0 * np.cumprod(1 + rng.normal(0, 0.02, n))
    aperturas = np.r_[cierres[0], cierres[:-1]]
    return pd.DataFrame({
        "open": aperturas,
        "high": np.maximum(aperturas, cierres) * 1.01,
        "low": np.minimum(aperturas, cierres) * 0.99,
        "close": cierres,
        "volume": rng.uniform(1_000, 5_000, n),
    })


def mediana_ms(funcion, repeticiones=3):
    tiempos = []
    for _ in range(repeticiones):
        inicio = time.perf_counter()
        funcion()
        tiempos.append((time.perf_counter() - inicio) * 1000)
    return statistics.median(tiempos)


class TestRendimientoDelMotor:
    """Series de 1.000 velas: el máximo que admite la API para el backtesting."""

    def test_cuadro_de_senales_en_menos_de_500_ms(self):
        df = serie_realista(1000)
        assert mediana_ms(lambda: calculate_signals_dashboard(df)) < 500

    @pytest.mark.parametrize("clave", list(STRATEGIES))
    def test_cada_backtest_en_menos_de_200_ms(self, clave):
        df = serie_realista(1000)
        assert mediana_ms(lambda: run_backtest(df, clave)) < 200

    def test_deteccion_de_patrones_en_menos_de_500_ms(self):
        df = serie_realista(1000)
        assert mediana_ms(lambda: detect_candle_patterns(df)) < 500

    def test_entrenamiento_y_validacion_del_modelo_en_menos_de_10_s(self):
        df = serie_realista(500)
        assert mediana_ms(lambda: predict_price_direction(df), repeticiones=1) < 10_000

    def test_el_coste_del_backtest_crece_de_forma_lineal(self):
        """Duplicar la serie no debe más que triplicar el tiempo (O(N))."""
        corta, larga = serie_realista(2000), serie_realista(4000)
        t_corta = mediana_ms(lambda: run_backtest(corta, "rsi_reversal"), repeticiones=5)
        t_larga = mediana_ms(lambda: run_backtest(larga, "rsi_reversal"), repeticiones=5)
        assert t_larga < 3 * t_corta + 5


@pytest.mark.django_db
class TestRendimientoDeLaAPI:

    @pytest.fixture
    def cartera_grande(self, test_user):
        from django.utils import timezone
        from core.infrastructure.persistence.models import CryptoAsset, Position
        activos = [
            CryptoAsset.objects.create(symbol=f"A{i}", name=f"Activo {i}", current_price=Decimal("10"))
            for i in range(50)
        ]
        for activo in activos:
            Position.objects.create(
                user=test_user, asset=activo, direction="LONG", status="OPEN",
                avg_entry_price=Decimal("8"), open_quantity=Decimal("1"),
                initial_quantity=Decimal("1"), opened_at=timezone.now(),
            )
        return activos

    def test_el_listado_de_posiciones_no_sufre_consultas_n_mas_1(
        self, authenticated_client, cartera_grande, django_assert_max_num_queries
    ):
        """50 posiciones deben resolverse con un número de consultas acotado."""
        with django_assert_max_num_queries(10):
            r = authenticated_client.get("/api/portfolio/positions/")
        assert r.status_code == 200
        assert len(r.data["open_positions"]) == 50

    def test_el_listado_de_posiciones_responde_en_menos_de_500_ms(self, authenticated_client, cartera_grande):
        assert mediana_ms(lambda: authenticated_client.get("/api/portfolio/positions/")) < 500

    def test_el_catalogo_de_250_activos_responde_en_menos_de_500_ms(self, authenticated_client):
        from core.infrastructure.persistence.models import CryptoAsset
        CryptoAsset.objects.bulk_create([
            CryptoAsset(symbol=f"C{i}", name=f"Moneda {i}", current_price=Decimal("1"))
            for i in range(250)
        ])
        assert mediana_ms(lambda: authenticated_client.get("/api/assets/")) < 500
