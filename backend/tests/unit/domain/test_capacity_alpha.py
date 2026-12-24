"""
test_capacity_alpha.py — El techo de patrimonio tiene que salir de la aritmética,
no de una búsqueda, y no puede publicarse para un alfa que no existe.

Lo que se comprueba, en el orden en que importa:

  1. Que la forma cerrada del techo es correcta: a ese patrimonio, la alfa neta es
     cero. Si no lo es, todo lo demás sobra.
  2. Que se comporta como dice la nota: crece con el cuadrado del alfa y cae con
     el cuadrado de la rotación.
  3. Que un alfa no demostrado no tiene techo, y que el techo prudente desaparece
     cuando el intervalo del alfa cruza el cero.
  4. Que las semanas de la estrategia llevan la MISMA etiqueta que las de los
     factores, y que `factor_alpha` las empareja por etiqueta y no por posición.
"""

import numpy as np
import pandas as pd
import pytest

from core.domain.services import capacity_alpha as cap
from core.domain.services import crypto_factors as cf
from core.domain.services import market_impact as mi


def _alfa(pct=12.0, t=4.0, verdict="ALFA", degenerate=False):
    """Una salida de `factor_alpha` con lo que este módulo lee de ella."""
    return {"available": True, "alpha_annualized_pct": pct, "alpha_t": t,
            "verdict": verdict, "degenerate_fit": degenerate}


BASE = dict(turnover_per_year=20.0, mean_order_fraction=1.0,
            adv_usd=50_000_000.0, daily_volatility=0.04)


class TestLaFormaCerradaDelTecho:

    @pytest.mark.unit
    def test_en_el_techo_la_alfa_neta_es_cero(self):
        out = cap.net_alpha_curve(_alfa(), **BASE)
        techo = out["ceiling_usd"]
        assert techo is not None and out["ceiling_binding"] == "ALPHA"
        coste = BASE["turnover_per_year"] * mi.impact_bps(
            techo, BASE["adv_usd"], BASE["daily_volatility"]) / 10_000.0
        assert coste == pytest.approx(0.12, rel=1e-4)

    @pytest.mark.unit
    def test_doblar_el_alfa_cuadruplica_el_techo(self):
        uno = cap.net_alpha_curve(_alfa(pct=5.0), **BASE)["ceiling_usd"]
        dos = cap.net_alpha_curve(_alfa(pct=10.0), **BASE)["ceiling_usd"]
        assert dos / uno == pytest.approx(4.0, rel=1e-3)

    @pytest.mark.unit
    def test_doblar_la_rotacion_divide_el_techo_entre_cuatro(self):
        lento = cap.net_alpha_curve(_alfa(pct=5.0), **BASE)["ceiling_usd"]
        rapido = cap.net_alpha_curve(
            _alfa(pct=5.0), **{**BASE, "turnover_per_year": 40.0})["ceiling_usd"]
        assert lento / rapido == pytest.approx(4.0, rel=1e-3)

    @pytest.mark.unit
    def test_entrar_con_una_fraccion_del_patrimonio_sube_el_techo(self):
        """Con la misma rotación y órdenes de la mitad del patrimonio, cada orden
        es más pequeña frente al mercado: el techo se dobla."""
        entero = cap.net_alpha_curve(_alfa(pct=5.0), **BASE)["ceiling_usd"]
        mitad = cap.net_alpha_curve(
            _alfa(pct=5.0), **{**BASE, "mean_order_fraction": 0.5})["ceiling_usd"]
        assert mitad / entero == pytest.approx(2.0, rel=1e-3)

    @pytest.mark.unit
    def test_la_alfa_neta_cae_con_el_patrimonio(self):
        curva = cap.net_alpha_curve(_alfa(), **BASE)["curve"]
        netas = [p["net_alpha_pct"] for p in curva]
        assert all(a > b for a, b in zip(netas, netas[1:]))


class TestElTechoDeEjecucion:

    @pytest.mark.unit
    def test_con_mucho_alfa_manda_el_limite_de_participacion(self):
        """Un alfa enorme con poca rotación no tiene techo por coste dentro de lo
        razonable, pero una orden mayor que el 10 % del volumen diario no cabe en
        un día: el techo lo fija la ejecutabilidad y la salida lo dice."""
        out = cap.net_alpha_curve(
            _alfa(pct=80.0, t=6.0), **{**BASE, "turnover_per_year": 2.0})
        assert out["ceiling_binding"] == "EXECUTION"
        assert out["ceiling_usd"] == pytest.approx(0.10 * BASE["adv_usd"])

    @pytest.mark.unit
    def test_marca_los_tamanos_que_no_caben_en_el_volumen_diario(self):
        curva = cap.net_alpha_curve(_alfa(), **BASE)["curve"]
        for p in curva:
            assert p["feasible"] is (p["participation_pct"] <= 10.0)


class TestLaIncertidumbreDelAlfa:

    @pytest.mark.unit
    def test_el_techo_prudente_es_menor_que_el_central(self):
        out = cap.net_alpha_curve(_alfa(pct=12.0, t=4.0), **BASE)
        assert out["prudent_ceiling_usd"] < out["ceiling_usd"]
        assert out["gross_alpha_low_pct"] == pytest.approx(
            12.0 - cap.Z_95 * 3.0, abs=1e-3)

    @pytest.mark.unit
    def test_con_t_igual_a_dos_el_techo_prudente_es_casi_cero(self):
        """El techo depende del CUADRADO del alfa: con t = 2 el extremo inferior
        del intervalo es un 2 % del alfa central, y el techo prudente es unas
        2.500 veces menor. Es lo que la nota quiere decir con «hereda su
        incertidumbre amplificada»."""
        out = cap.net_alpha_curve(_alfa(pct=8.0, t=2.0), **BASE)
        ratio = out["prudent_ceiling_usd"] / out["ceiling_usd"]
        assert ratio == pytest.approx((1 - cap.Z_95 / 2.0) ** 2, rel=1e-3)
        assert ratio < 1e-3

    @pytest.mark.unit
    def test_si_el_intervalo_cruza_el_cero_no_hay_techo_prudente(self):
        """`factor_alpha` exige |t| > 1,96, así que con su salida el extremo
        inferior nunca es negativo. La función se defiende igual de una entrada
        que no venga de ahí: sin extremo inferior positivo no hay techo
        prudente, y se dice."""
        out = cap.net_alpha_curve(_alfa(pct=4.0, t=1.5), **BASE)
        assert out["ceiling_usd"] is not None
        assert out["prudent_ceiling_usd"] is None
        assert "ni siquiera cero" in out["note"]

    @pytest.mark.unit
    def test_un_ajuste_degenerado_no_inventa_error_estandar(self):
        out = cap.net_alpha_curve(_alfa(degenerate=True, t=999.0), **BASE)
        assert out["alpha_standard_error_pct"] is None
        assert out["prudent_ceiling_usd"] is None
        assert all(p["net_alpha_low_pct"] is None for p in out["curve"])


class TestSinAlfaNoHayTecho:

    @pytest.mark.unit
    def test_un_alfa_no_demostrado_no_publica_techo(self):
        """El techo de un alfa indistinguible de cero es un número sin
        significado que se leería como una promesa."""
        out = cap.net_alpha_curve(_alfa(pct=6.0, t=1.2, verdict="SIN_ALFA"), **BASE)
        assert out["available"] is True
        assert out["ceiling_usd"] is None
        assert out["prudent_ceiling_usd"] is None
        assert "no hay techo que publicar" in out["note"]

    @pytest.mark.unit
    def test_la_curva_de_coste_se_ensena_igualmente(self):
        out = cap.net_alpha_curve(_alfa(pct=6.0, t=1.2, verdict="SIN_ALFA"), **BASE)
        assert len(out["curve"]) == len(cap.DEFAULT_NOTIONALS)
        assert out["curve"][-1]["annual_cost_pct"] > out["curve"][0]["annual_cost_pct"]

    @pytest.mark.unit
    def test_un_alfa_negativo_no_tiene_techo(self):
        out = cap.net_alpha_curve(_alfa(pct=-8.0, t=-3.0, verdict="SIN_ALFA"), **BASE)
        assert out["ceiling_usd"] is None


class TestDatosQueFaltan:

    @pytest.mark.unit
    def test_sin_alfa_medido(self):
        out = cap.net_alpha_curve({"available": False, "note": "pocas semanas"}, **BASE)
        assert out["available"] is False
        assert "pocas semanas" in out["note"]

    @pytest.mark.unit
    @pytest.mark.parametrize("campo", ["adv_usd", "daily_volatility"])
    def test_sin_liquidez_no_devuelve_coste_cero(self, campo):
        out = cap.net_alpha_curve(_alfa(), **{**BASE, campo: 0.0})
        assert out["available"] is False
        assert "gratis" in out["note"]

    @pytest.mark.unit
    def test_sin_rotacion_no_hay_techo(self):
        out = cap.net_alpha_curve(_alfa(), **{**BASE, "turnover_per_year": 0.0})
        assert out["available"] is False


class TestRotacionAnual:

    @pytest.mark.unit
    def test_anualiza_por_el_tramo_cubierto(self):
        assert cap.annual_turnover(10.0, 182.5) == pytest.approx(20.0)

    @pytest.mark.unit
    @pytest.mark.parametrize("rot,dias", [(5.0, 0.0), (5.0, None), (-1.0, 100.0),
                                          (float("nan"), 100.0)])
    def test_entradas_invalidas_dan_none(self, rot, dias):
        assert cap.annual_turnover(rot, dias) is None


class TestSemanasConLaEtiquetaDeLosFactores:

    @staticmethod
    def _diarios(inicio="2025-01-06", dias=70, r=0.001):
        fechas = pd.date_range(inicio, periods=dias, freq="D", tz="UTC")
        return {f.strftime("%Y-%m-%d"): r for f in fechas}

    @pytest.mark.unit
    def test_la_etiqueta_es_la_de_factor_study(self):
        """`factor_study` remuestrea a semanas que acaban en domingo y las etiqueta
        con %Y-%W. Cualquier otra etiqueta no emparejaría con ningún factor."""
        diarios = self._diarios()
        semanas = cap.weekly_returns(diarios)
        s = pd.Series(1.0, index=pd.to_datetime(list(diarios), utc=True))
        esperadas = set(s.resample("W").last().index.strftime("%Y-%W"))
        assert set(semanas.index) <= esperadas
        assert len(semanas) == 10

    @pytest.mark.unit
    def test_compone_los_retornos_de_la_semana(self):
        semanas = cap.weekly_returns(self._diarios(r=0.01))
        assert semanas.iloc[0] == pytest.approx(1.01 ** 7 - 1.0)

    @pytest.mark.unit
    def test_descarta_las_semanas_de_borde_incompletas(self):
        """Del viernes al domingo son tres días: su retorno no se compara con un
        factor de siete."""
        semanas = cap.weekly_returns(self._diarios(inicio="2025-01-10", dias=17))
        # 10-12 ene (3 días, fuera), 13-19 (7), 20-26 (7)
        assert len(semanas) == 2

    @pytest.mark.unit
    def test_vacio(self):
        assert cap.weekly_returns({}).empty


class TestFactorAlphaEmparejaPorEtiqueta:
    """
    El defecto que esto corrige: `factor_alpha` emparejaba «las últimas n de cada
    lado». Con una serie a la que le falta una sola semana, cada retorno se
    regresaba contra el factor de la semana de al lado.
    """

    @staticmethod
    def _factores(n=80, seed=3):
        rng = np.random.default_rng(seed)
        periodos = pd.date_range("2024-01-07", periods=n, freq="W", tz="UTC").strftime("%Y-%W")
        return pd.DataFrame({
            "CMKT": rng.normal(0.004, 0.05, n),
            "CSMB": rng.normal(0.0, 0.03, n),
            "CMOM": rng.normal(0.0, 0.03, n),
        }, index=periodos)

    @pytest.mark.unit
    def test_una_serie_con_semanas_de_menos_se_empareja_bien(self):
        F = self._factores()
        rng = np.random.default_rng(9)
        semanal = 0.003  # ≈ 15,6 % anual
        y = semanal + 1.0 * F["CMKT"] + rng.normal(0, 0.002, len(F))
        # Faltan las 6 primeras y la 40: alinear por posición lo desplazaría todo.
        y = y.drop(F.index[:6]).drop(F.index[40])

        out = cf.factor_alpha(y, F)
        assert out["aligned_by"] == "period"
        assert out["n_periods"] == len(F) - 7
        assert out["betas"]["CMKT"] == pytest.approx(1.0, abs=0.05)
        assert out["alpha"] == pytest.approx(semanal, abs=0.001)

    @pytest.mark.unit
    def test_por_posicion_la_misma_serie_no_mide_nada(self):
        """La demostración del defecto: los mismos datos como array pierden la
        exposición al mercado, porque cada semana cae contra la de al lado."""
        F = self._factores()
        rng = np.random.default_rng(9)
        y = 0.003 + 1.0 * F["CMKT"] + rng.normal(0, 0.002, len(F))
        y = y.drop(F.index[40])

        mal = cf.factor_alpha(y.to_numpy(), F)
        assert mal["aligned_by"] == "position"
        assert abs(mal["betas"]["CMKT"] - 1.0) > 0.3

    @pytest.mark.unit
    def test_un_array_sigue_admitiendose(self):
        F = self._factores()
        out = cf.factor_alpha(np.zeros(len(F)) + 0.001, F)
        assert out["available"] is True
        assert out["aligned_by"] == "position"


class TestLiquidezDiariaConVelasIntradia:

    @staticmethod
    def _horario(dias=40, vol_hora=100.0, precio=10.0, seed=1):
        rng = np.random.default_rng(seed)
        n = dias * 24
        close = precio * np.exp(np.cumsum(rng.normal(0, 0.005, n)))
        return pd.DataFrame({"close": close, "volume": np.full(n, vol_hora)})

    @pytest.mark.unit
    def test_el_volumen_de_una_vela_horaria_no_es_un_volumen_diario(self):
        df = self._horario()
        diario = mi.average_daily_volume_usd(df, window=30, bars_per_day=24.0)
        # La misma ventana en velas: 30 días son 720 velas de una hora.
        por_vela = mi.average_daily_volume_usd(df, window=720)
        assert diario == pytest.approx(24.0 * por_vela, rel=1e-9)

    @pytest.mark.unit
    def test_la_volatilidad_se_escala_a_diaria(self):
        df = self._horario()
        assert mi.daily_volatility_of(df, bars_per_day=24.0) == pytest.approx(
            0.005 * np.sqrt(24.0), rel=0.15)

    @pytest.mark.unit
    def test_el_impacto_no_cambia_pero_la_participacion_si(self):
        """En la raíz cuadrada los dos errores se compensan; en el límite de
        participación no: con el ADV de una vela, la orden parecía 24 veces más
        grande frente al mercado."""
        df = self._horario()
        adv_vela = mi.average_daily_volume_usd(df, window=720)
        vol_vela = mi.daily_volatility_of(df, window=720)
        adv_dia = mi.average_daily_volume_usd(df, bars_per_day=24.0)
        vol_dia = mi.daily_volatility_of(df, bars_per_day=24.0)
        q = 50_000.0
        assert mi.impact_bps(q, adv_dia, vol_dia) == pytest.approx(
            mi.impact_bps(q, adv_vela, vol_vela), rel=0.01)
        assert (q / adv_vela) / (q / adv_dia) == pytest.approx(24.0)

    @pytest.mark.unit
    def test_con_velas_diarias_no_cambia_nada(self):
        df = self._horario()
        assert mi.average_daily_volume_usd(df, bars_per_day=1.0) == mi.average_daily_volume_usd(df)
        assert mi.daily_volatility_of(df, bars_per_day=1.0) == mi.daily_volatility_of(df)
