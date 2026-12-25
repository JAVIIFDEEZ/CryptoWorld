"""
test_capacity_alpha_portfolio.py — El modo CARTERA del comando consolidado.

`test_capacity_alpha.py` (integración) cubre el modo `--strategy`. Este cubre
`--portfolio`, que llegó al consolidar dos módulos que medían lo mismo con nombres
que se confundían (`capacity_alpha` y `alpha_capacity`).

Lo que solo se puede romper con base de datos delante: que las patas se deriven
del mismo panel que los factores, que un universo sin velas lo diga en vez de
devolver un techo, que el alfa hipotética vaya marcada como tal —un techo sobre un
alfa supuesta no es una medición— y que los dos modos no se puedan mezclar.
"""

from datetime import datetime, timedelta, timezone as _tz
from io import StringIO
import json

import numpy as np
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


DIA_MS = 86_400_000


def _sembrar(n_activos=24, dias=400, seed=5, interval="1d"):
    """Siembra velas diarias de un universo con volúmenes de tres órdenes.

    La dispersión del volumen entre activos es lo que el techo mide, así que un
    universo con volúmenes parecidos no probaría nada.
    """
    from core.infrastructure.persistence.models import CryptoAsset, OhlcvCandle

    rng = np.random.default_rng(seed)
    inicio = int((datetime.now(_tz.utc) - timedelta(days=dias + 1)).timestamp() * 1000)
    inicio -= inicio % DIA_MS

    filas = []
    for i in range(n_activos):
        symbol = f"T{i:02d}"
        CryptoAsset.objects.update_or_create(
            symbol=symbol,
            defaults={"name": f"Token {i}", "market_cap": float(10 ** (9 - i * 0.1))},
        )
        vol_base = 10 ** rng.uniform(4.0, 7.5)
        sigma = rng.uniform(0.02, 0.07)
        precio = 100.0 * np.exp(np.cumsum(rng.normal(0, sigma, dias)))
        for d in range(dias):
            filas.append(OhlcvCandle(
                symbol=symbol, interval=interval,
                open_time=inicio + d * DIA_MS,
                open=precio[d], high=precio[d], low=precio[d], close=precio[d],
                volume=vol_base / precio[d] * rng.lognormal(0, 0.25),
                source="test",
            ))
    OhlcvCandle.objects.bulk_create(filas, batch_size=3000)


def _run(*args):
    out = StringIO()
    call_command("capacity_alpha", *args, stdout=out, stderr=out)
    return out.getvalue()


class TestLosDosModosNoSeMezclan:
    """Dimensionar una estrategia y dimensionar una cartera de factores son
    preguntas distintas sobre objetos distintos. Compartir comando no las hace
    intercambiables, y dejar que se combinen produciría un informe sin sentido."""

    @pytest.mark.integration
    def test_hay_que_elegir_uno(self, db):
        with pytest.raises(CommandError, match="exactamente un objeto"):
            _run()

    @pytest.mark.integration
    def test_los_dos_a_la_vez_se_rechazan(self, db):
        with pytest.raises(CommandError, match="exactamente un objeto"):
            _run("--strategy", "1", "--portfolio", "size")

    @pytest.mark.integration
    def test_un_alfa_hipotetica_sobre_una_estrategia_se_rechaza(self, db):
        """Una estrategia trae su propio alfa medido; sustituirlo por uno supuesto
        produciría una cifra que parece medida y no lo es."""
        with pytest.raises(CommandError, match="solo tiene sentido con --portfolio"):
            _run("--strategy", "1", "--alpha", "30")

    @pytest.mark.integration
    def test_una_ordenacion_inexistente_se_rechaza(self, db):
        with pytest.raises(CommandError):
            _run("--portfolio", "inventada", "--alpha", "30")

    @pytest.mark.integration
    def test_un_alfa_imposible_se_rechaza(self, db):
        with pytest.raises(CommandError, match="entre -100 y 1000"):
            _run("--portfolio", "size", "--alpha", "5000")

    @pytest.mark.integration
    def test_un_universo_demasiado_pequeno_se_rechaza(self, db):
        with pytest.raises(CommandError):
            _run("--portfolio", "size", "--alpha", "30", "--universe", "4")


class TestElModoCartera:

    @pytest.mark.integration
    def test_sin_almacen_lo_dice_en_vez_de_devolver_un_techo(self, db):
        salida = _run("--portfolio", "size", "--alpha", "30")
        assert "SIN TECHO" in salida
        assert "ingerir histórico" in salida

    @pytest.mark.integration
    def test_sin_alfa_no_hay_techo_pero_si_patas(self, db):
        """El techo responde «hasta qué tamaño aguanta ESTA ventaja»: sin una, no
        hay nada que dimensionar. Las patas medidas sí se enseñan, porque son
        información del universo y no dependen del alfa."""
        _sembrar()
        salida = _run("--portfolio", "size")
        assert "SIN TECHO" in salida
        assert "Sin alfa que dimensionar" in salida
        assert "PATAS MEDIDAS" in salida
        assert "rotación" in salida

    @pytest.mark.integration
    def test_con_alfa_hipotetica_calcula_y_lo_marca(self, db):
        """Un techo sobre un alfa supuesta no es una medición, y la salida lo dice
        antes que el número."""
        _sembrar()
        salida = _run("--portfolio", "size", "--alpha", "30")
        assert "HIPOTÉTICA" in salida
        assert "TECHOS" in salida
        assert "LA CURVA" in salida

    @pytest.mark.integration
    def test_sin_error_estandar_no_promete_techo_prudente(self, db):
        """El alfa hipotética no tiene t, así que no hay intervalo. Fingir uno sería
        la peor clase de cifra: la que parece prudente sin serlo."""
        _sembrar()
        datos = json.loads(_run("--portfolio", "size", "--alpha", "30", "--json"))
        assert datos["prudent_ceiling_usd"] is None
        assert datos["alpha_standard_error_pct"] is None
        assert "no hay techo prudente" in _run("--portfolio", "size", "--alpha", "30")

    @pytest.mark.integration
    def test_las_patas_se_miden_del_panel_con_volumenes_distintos(self, db):
        """Es la historia de la capacidad: el volumen de los extremos se separa por
        órdenes de magnitud, y de ahí sale el techo."""
        _sembrar()
        datos = json.loads(_run("--portfolio", "size", "--alpha", "30", "--json"))
        medidas = datos["legs_measured"]
        assert len(medidas) == 2
        advs = sorted(m["adv_usd"] for m in medidas.values())
        assert advs[0] > 0 and advs[1] > advs[0] * 5

    @pytest.mark.integration
    def test_la_pata_dominante_en_coste_va_nombrada(self, db):
        _sembrar()
        datos = json.loads(_run("--portfolio", "size", "--alpha", "30", "--json"))
        assert datos["dominant_cost_leg"] in datos["legs"]
        assert 0 < datos["dominant_cost_share_pct"] <= 100

    @pytest.mark.integration
    def test_los_dos_techos_y_la_curva_viajan_en_el_json(self, db):
        _sembrar()
        datos = json.loads(_run("--portfolio", "size", "--alpha", "30", "--json"))
        assert datos["available"] is True
        assert datos["curve"]
        assert datos["execution_ceiling_usd"] > 0
        assert datos["ceiling_binding"] in ("ALPHA", "EXECUTION")
        assert datos["ceiling_usd"] <= datos["execution_ceiling_usd"]

    @pytest.mark.integration
    def test_ordenar_por_momento_rota_mas_que_por_tamano(self, db):
        """La rotación medida es lo que separa las dos ordenaciones: el momento
        renueva la pata casi entera cada semana y paga el peaje cada vez."""
        _sembrar()
        por_tamano = json.loads(
            _run("--portfolio", "size", "--alpha", "30", "--json"))
        por_momento = json.loads(
            _run("--portfolio", "mom", "--alpha", "30", "--json"))
        if por_tamano.get("available") and por_momento.get("available"):
            rot_t = max(m["turnover_per_year"]
                        for m in por_tamano["legs_measured"].values())
            rot_m = max(m["turnover_per_year"]
                        for m in por_momento["legs_measured"].values())
            assert rot_m > rot_t
