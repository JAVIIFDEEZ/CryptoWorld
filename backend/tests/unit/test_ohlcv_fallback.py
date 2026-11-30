"""
tests/unit/test_ohlcv_fallback.py — Cadena de respaldo entre proveedores OHLCV.

Verifica el criterio de fiabilidad 9d y la decisión ADR-05: si el proveedor
principal (Binance) falla o no cotiza el activo, el sistema sigue sirviendo
velas desde KuCoin y, como último recurso, desde CoinGecko. Los clientes se
sustituyen por dobles de prueba, de modo que la prueba no depende de la red.
"""

import pytest

from core.application.use_cases.ohlcv_fetcher import fetch_ohlcv_dataframe
from core.infrastructure.external_apis.binance_client import BinanceClientError
from core.infrastructure.external_apis.coingecko_client import CoinGeckoClientError
from core.infrastructure.external_apis.kucoin_client import KuCoinClientError

pytestmark = pytest.mark.unit

VELAS_BINANCE = [
    [1_700_000_000_000 + i * 3_600_000, "100", "101", "99", "100.5", "10",
     0, "0", 0, "0", "0", "0"]
    for i in range(60)
]
VELAS_KUCOIN = [[1_700_000_000_000 + i * 3_600_000, 100, 101, 99, 100.5, 10] for i in range(60)]
VELAS_COINGECKO = [[1_700_000_000_000 + i * 3_600_000, 100, 101, 99, 100.5] for i in range(60)]


class Cliente:
    """Doble de prueba: devuelve una respuesta fija o lanza un error."""

    def __init__(self, respuesta=None, error=None):
        self.respuesta, self.error, self.llamadas = respuesta, error, 0

    def get_klines(self, **_):
        self.llamadas += 1
        if self.error:
            raise self.error
        return self.respuesta

    def get_ohlc(self, **_):
        return self.get_klines()


class Activo:
    def __init__(self, coingecko_id="bitcoin"):
        self.coingecko_id = coingecko_id


class Repositorio:
    def __init__(self, activo=None):
        self.activo = activo

    def get_by_symbol(self, _):
        return self.activo


def obtener(binance, kucoin, coingecko, activo=Activo()):
    return fetch_ohlcv_dataframe(
        "btc", "1h", 60,
        binance_client=binance, kucoin_client=kucoin,
        coingecko_client=coingecko, asset_repo=Repositorio(activo),
    )


class TestCadenaDeRespaldo:

    def test_usa_binance_si_responde(self):
        kucoin = Cliente(VELAS_KUCOIN)
        r = obtener(Cliente(VELAS_BINANCE), kucoin, Cliente(VELAS_COINGECKO))
        assert r.source == "binance" and len(r.df) == 60
        assert kucoin.llamadas == 0, "No debe consultar al siguiente proveedor"

    def test_pasa_a_kucoin_si_binance_falla(self):
        r = obtener(Cliente(error=BinanceClientError("caído")), Cliente(VELAS_KUCOIN), Cliente(VELAS_COINGECKO))
        assert r.source == "kucoin" and len(r.df) == 60

    def test_pasa_a_kucoin_si_binance_no_cotiza_el_activo(self):
        r = obtener(Cliente([]), Cliente(VELAS_KUCOIN), Cliente(VELAS_COINGECKO))
        assert r.source == "kucoin"

    def test_pasa_a_coingecko_si_fallan_los_dos_mercados(self):
        r = obtener(
            Cliente(error=BinanceClientError("caído")),
            Cliente(error=KuCoinClientError("caído")),
            Cliente(VELAS_COINGECKO),
        )
        assert r.source == "coingecko"
        assert (r.df["volume"] == 0).all(), "CoinGecko no aporta volumen real"

    def test_devuelve_none_si_ningun_proveedor_responde(self):
        r = obtener(
            Cliente(error=BinanceClientError("caído")),
            Cliente(error=KuCoinClientError("caído")),
            Cliente(error=CoinGeckoClientError("caído")),
        )
        assert r is None

    def test_sin_identificador_de_coingecko_no_hay_ultimo_recurso(self):
        r = obtener(Cliente([]), Cliente([]), Cliente(VELAS_COINGECKO), activo=Activo(coingecko_id=None))
        assert r is None
