"""
tests/integration/test_capacity_alpha.py — El techo sobre el almacén real.

El dominio está probado aparte con entradas fabricadas. Aquí se prueba lo que
solo se rompe con base de datos delante: que la estrategia se re-ejecuta sobre el
almacén, que su serie llega a los factores con la etiqueta de semana correcta, y
que el endpoint y el comando dicen por qué no pueden medir cuando no pueden.
"""

import numpy as np
import pytest

_SPEC = {
    "entry": {"combine": "AND", "conditions": [
        {"type": "threshold", "indicator": "RSI", "params": {"window": 14},
         "op": "lt", "threshold": 45.0}]},
    "exit": {"combine": "AND", "conditions": [
        {"type": "threshold", "indicator": "RSI", "params": {"window": 14},
         "op": "gt", "threshold": 55.0}]},
}


def _sembrar(symbol: str, n_dias=500, seed=1, deriva=0.001, vol=0.03,
             volumen=1_000.0, interval="1d"):
    from core.infrastructure.persistence.models import CryptoAsset, OhlcvCandle

    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(deriva, vol, n_dias)))
    paso = {"1d": 86_400_000, "1h": 3_600_000}[interval]
    base_ms = 1_600_000_000_000
    OhlcvCandle.objects.bulk_create([
        OhlcvCandle(symbol=symbol, interval=interval, open_time=base_ms + i * paso,
                    open=float(close[i - 1] if i else close[0]),
                    high=float(close[i] * 1.01), low=float(close[i] * 0.99),
                    close=float(close[i]), volume=volumen, source="test")
        for i in range(n_dias)
    ])
    CryptoAsset.objects.update_or_create(
        symbol=symbol, defaults={"name": symbol, "market_cap": volumen * 1e6})


def _universo(n=14, n_dias=500):
    for i in range(n):
        _sembrar(f"C{i}", n_dias=n_dias, seed=i + 1, volumen=float(1_000 * (i + 1)))


def _estrategia(symbol="C0", interval="1d", spec=None):
    from core.infrastructure.persistence.models import CryptoAsset, StrategyDefinition

    activo = CryptoAsset.objects.get(symbol=symbol)
    return StrategyDefinition.objects.create(
        asset=activo, name="rsi", spec=spec or _SPEC, spec_hash=f"cap-{symbol}-{interval}",
        interval=interval)


@pytest.fixture
def sin_remoto(monkeypatch):
    """Ninguna prueba de aquí puede depender de la red: si el almacén no basta,
    el resultado tiene que decirlo, no ir a buscarlo fuera."""
    from core.application.use_cases import ohlcv_fetcher
    monkeypatch.setattr(ohlcv_fetcher, "fetch_ohlcv_dataframe", lambda **kw: None)


class TestElCasoDeUso:

    @pytest.mark.integration
    def test_mide_alfa_y_curva_sobre_el_almacen(self, db, sin_remoto):
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase

        _universo()
        estrategia = _estrategia()
        out = CapacityAlphaUseCase().execute(estrategia.id)

        assert out["available"] is True, out.get("note")
        assert out["alpha"]["aligned_by"] == "period"
        assert out["weeks"] >= 20
        assert out["rerun"]["n_trades"] > 0
        curva = out["capacity"]["curve"]
        assert [p["aum_usd"] for p in curva] == sorted(p["aum_usd"] for p in curva)
        # Las cifras de liquidez salen de velas DIARIAS del propio activo.
        assert out["liquidity"]["adv_usd"] > 0

    @pytest.mark.integration
    def test_sin_alfa_demostrado_no_hay_techo(self, db, sin_remoto):
        """Sobre paseos aleatorios no hay alfa que proteger: la curva de coste se
        enseña y el techo no se publica."""
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase

        _universo()
        out = CapacityAlphaUseCase().execute(_estrategia().id)
        if out["alpha"]["verdict"] == "SIN_ALFA":
            assert out["capacity"]["ceiling_usd"] is None
            assert out["capacity"]["curve"]
        else:  # pragma: no cover — depende de la semilla
            assert out["capacity"]["ceiling_usd"] is not None

    @pytest.mark.integration
    def test_la_serie_de_la_estrategia_lleva_las_semanas_de_los_factores(self, db, sin_remoto):
        """Si las etiquetas no coincidieran, `factor_alpha` caería a emparejar por
        posición. Esto comprueba que no pasa."""
        from core.application.use_cases.capacity_alpha import rerun_strategy
        from core.application.use_cases.factor_study import FactorStudyUseCase
        from core.domain.services import capacity_alpha as cap
        from core.domain.services import crypto_factors as cf

        _universo()
        corrida = rerun_strategy(_estrategia())
        semanas = cap.weekly_returns(corrida["daily_returns"])
        panel = FactorStudyUseCase()._build_panel(None, 730, 25)[0]
        factores = cf.build_factors(panel)["factors"]
        comunes = set(semanas.index) & set(factores.index)
        assert len(comunes) >= 0.9 * len(factores)

    @pytest.mark.integration
    def test_no_existe(self, db):
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase

        out = CapacityAlphaUseCase().execute(999_999)
        assert out["available"] is False and out["error"] == "not_found"

    @pytest.mark.integration
    def test_sin_velas_lo_dice(self, db, sin_remoto):
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase
        from core.infrastructure.persistence.models import CryptoAsset, StrategyDefinition

        activo = CryptoAsset.objects.create(symbol="NADA", name="NADA")
        e = StrategyDefinition.objects.create(
            asset=activo, name="x", spec=_SPEC, spec_hash="nada", interval="1d")
        out = CapacityAlphaUseCase().execute(e.id)
        assert out["available"] is False
        assert out["stage"] == "rerun"
        assert "Sin velas" in out["note"]

    @pytest.mark.integration
    def test_una_estrategia_intradia_con_pocas_semanas_se_niega(self, db, sin_remoto):
        """Con 1h, el almacén rara vez guarda 20 semanas. Regresar cuatro semanas
        contra cuatro factores no distingue nada: se dice cuántas hay."""
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase

        _universo()
        _sembrar("H1", n_dias=24 * 30, interval="1h", seed=99)
        out = CapacityAlphaUseCase().execute(_estrategia("H1", "1h").id)
        assert out["available"] is False
        assert out["stage"] == "sample"
        assert out["weeks"] < 20
        assert "20" in out["note"]

    @pytest.mark.integration
    def test_un_spec_roto_se_dice_y_no_revienta(self, db, sin_remoto):
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase

        _universo()
        out = CapacityAlphaUseCase().execute(_estrategia(spec={"x": 1}).id)
        assert out["available"] is False


class TestElEndpoint:

    @pytest.fixture
    def cliente(self, authenticated_client):
        return authenticated_client

    @pytest.mark.integration
    def test_exige_autenticacion(self, db):
        from rest_framework.test import APIClient

        r = APIClient().get("/api/strategies/1/capacity-alpha/")
        assert r.status_code == 401

    @pytest.mark.integration
    def test_404_si_no_existe(self, cliente):
        r = cliente.get("/api/strategies/999999/capacity-alpha/")
        assert r.status_code == 404

    @pytest.mark.integration
    def test_devuelve_la_curva_y_la_guarda_en_cache(self, cliente, sin_remoto):
        from django.core.cache import cache

        _universo()
        e = _estrategia()
        r = cliente.get(f"/api/strategies/{e.id}/capacity-alpha/")
        assert r.status_code == 200
        assert r.data["available"] is True, r.data.get("note")
        assert "curve" in r.data["capacity"]
        assert cache.get(f"capacity_alpha:{e.id}:{e.spec_hash}") is not None

    @pytest.mark.integration
    def test_un_resultado_sin_datos_no_se_cachea(self, cliente, sin_remoto):
        """Un «no hay datos» de hoy puede dejar de serlo cuando el almacén se
        llene: no se congela seis horas."""
        from django.core.cache import cache
        from core.infrastructure.persistence.models import CryptoAsset, StrategyDefinition

        activo = CryptoAsset.objects.create(symbol="VACIA", name="VACIA")
        e = StrategyDefinition.objects.create(
            asset=activo, name="x", spec=_SPEC, spec_hash="vacia", interval="1d")
        r = cliente.get(f"/api/strategies/{e.id}/capacity-alpha/")
        assert r.status_code == 200
        assert r.data["available"] is False
        assert cache.get(f"capacity_alpha:{e.id}:vacia") is None


class TestElComando:

    @staticmethod
    def _run(*args):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("capacity_alpha", *args, stdout=out, stderr=out)
        return out.getvalue()

    @pytest.mark.integration
    def test_imprime_la_curva_y_los_sesgos(self, db, sin_remoto):
        _universo()
        salida = self._run("--strategy", str(_estrategia().id))
        assert "ALFA CONTRA FACTORES" in salida
        assert "PATRIMONIO" in salida
        assert "SESGOS QUE NO SE PUEDEN ELIMINAR" in salida

    @pytest.mark.integration
    def test_una_estrategia_que_no_existe_es_un_error(self, db):
        from django.core.management.base import CommandError

        with pytest.raises(CommandError):
            self._run("--strategy", "999999")

    @pytest.mark.integration
    def test_un_universo_por_debajo_del_minimo_se_rechaza(self, db):
        from django.core.management.base import CommandError

        with pytest.raises(CommandError):
            self._run("--strategy", "1", "--universe", "5")

    @pytest.mark.integration
    def test_el_json_es_parseable(self, db, sin_remoto):
        import json

        _universo()
        datos = json.loads(self._run("--strategy", str(_estrategia().id), "--json"))
        assert "capacity" in datos


class TestFactorStudyConEstrategia:
    """El `--strategy` de `factor_study` nunca llegaba a medir: buscaba una serie
    que el gating no guarda. Ahora re-ejecuta y empareja por semana."""

    @pytest.mark.integration
    def test_mide_el_alfa_de_una_estrategia_guardada(self, db, sin_remoto):
        from io import StringIO

        from django.core.management import call_command

        _universo()
        e = _estrategia()
        out = StringIO()
        call_command("factor_study", "--strategy", str(e.id), stdout=out, stderr=out)
        assert "ALFA:" in out.getvalue()
