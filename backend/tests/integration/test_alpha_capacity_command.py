"""
tests/integration/test_alpha_capacity_command.py — El techo contra el almacén real.

Lo que solo se puede romper con base de datos delante: que las patas se deriven
del mismo panel que los factores, que un universo sin velas lo diga en vez de
devolver un techo, que el alfa hipotética vaya marcada como tal —un techo sobre un
alfa supuesta no es una medición— y que el informe no reviente en ninguna rama.
"""

from datetime import datetime, timedelta, timezone as _tz
from io import StringIO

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


class TestElComando:

    @staticmethod
    def _run(*args, **kwargs):
        out = StringIO()
        call_command("alpha_capacity", *args, stdout=out, stderr=out, **kwargs)
        return out.getvalue()

    @pytest.mark.integration
    def test_sin_almacen_lo_dice_en_vez_de_devolver_un_techo(self, db):
        salida = self._run("--alpha", "30")
        assert "SIN TECHO" in salida
        assert "ingerir histórico" in salida

    @pytest.mark.integration
    def test_sin_alfa_no_hay_techo_pero_si_patas(self, db):
        """El techo responde «hasta qué tamaño aguanta ESTA ventaja»: sin una, no
        hay nada que dimensionar. Pero las patas medidas sí se enseñan, porque son
        información del universo y no dependen del alfa."""
        _sembrar()
        salida = self._run()
        assert "SIN TECHO" in salida
        assert "Sin alfa que dimensionar" in salida
        assert "PATAS MEDIDAS" in salida
        assert "rotación" in salida

    @pytest.mark.integration
    def test_con_alfa_hipotetica_calcula_y_lo_marca_como_hipotetico(self, db):
        """Un techo sobre un alfa supuesta no es una medición, y la salida tiene
        que decirlo antes que el número."""
        _sembrar()
        salida = self._run("--alpha", "30")
        assert "HIPOTÉTICA" in salida
        assert "TECHOS" in salida
        assert "ATA:" in salida

    @pytest.mark.integration
    def test_las_patas_se_miden_del_panel_y_tienen_adv_distinto(self, db):
        """Es la historia de la capacidad: el ADV de los extremos se separa por
        órdenes de magnitud, y de ahí sale el techo."""
        _sembrar()
        import json
        datos = json.loads(self._run("--alpha", "30", "--json"))
        medidas = datos["legs_measured"]
        assert len(medidas) == 2
        advs = sorted(m["adv_usd"] for m in medidas.values())
        assert advs[0] > 0 and advs[1] > advs[0] * 5

    @pytest.mark.integration
    def test_la_curva_y_los_dos_techos_viajan_en_el_json(self, db):
        import json

        _sembrar()
        datos = json.loads(self._run("--alpha", "30", "--json"))
        assert datos["available"] is True
        assert datos["steps"]
        assert datos["profitability_ceiling_usd"] > 0
        assert datos["executability_ceiling_usd"] > 0
        assert datos["binding_ceiling"] in ("RENTABILIDAD", "EJECUTABILIDAD")
        assert datos["usable_ceiling_usd"] == min(
            datos["profitability_ceiling_usd"], datos["executability_ceiling_usd"])

    @pytest.mark.integration
    def test_los_limites_del_modelo_viajan_con_el_resultado(self, db):
        """`gamma` es un parámetro libre sin calibrar contra ejecuciones propias, y
        el techo hereda al cuadrado la incertidumbre del alfa. Las dos cosas van en
        la salida, no en un documento aparte."""
        _sembrar()
        salida = self._run("--alpha", "30")
        assert "QUÉ NO ES ESTO" in salida
        assert "gamma" in salida
        assert "orden de magnitud" in salida

    @pytest.mark.integration
    def test_ordenar_por_momento_da_un_techo_distinto_que_por_tamano(self, db):
        """La rotación medida es lo que los separa: el momento renueva la pata casi
        entera cada semana y paga el peaje cada vez."""
        import json

        _sembrar()
        por_tamano = json.loads(self._run("--alpha", "30", "--sort", "size", "--json"))
        por_momento = json.loads(self._run("--alpha", "30", "--sort", "mom", "--json"))
        if por_tamano.get("available") and por_momento.get("available"):
            rot_t = max(m["turnover"] for m in por_tamano["legs_measured"].values())
            rot_m = max(m["turnover"] for m in por_momento["legs_measured"].values())
            assert rot_m > rot_t

    @pytest.mark.integration
    def test_un_alfa_imposible_se_rechaza(self, db):
        with pytest.raises(CommandError):
            self._run("--alpha", "5000")

    @pytest.mark.integration
    def test_un_universo_demasiado_pequeno_se_rechaza(self, db):
        """Con menos de diez activos un quintil no llega a dos y la cartera
        larga-corta es una apuesta sobre dos monedas, no un factor."""
        with pytest.raises(CommandError):
            self._run("--alpha", "30", "--universe", "4")

    @pytest.mark.integration
    def test_una_ordenacion_inexistente_se_rechaza(self, db):
        with pytest.raises(CommandError):
            self._run("--alpha", "30", "--sort", "inventada")
