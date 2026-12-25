"""
test_capacity_alpha_legs.py — El techo de una cartera con VARIAS liquideces.

Qué cubre este fichero y por qué está separado
──────────────────────────────────────────────
`test_capacity_alpha.py` cubre el camino de una estrategia sobre un activo: una
liquidez, una rotación, la forma cerrada `A* = (ADV/f)·(α/(T·γ·σ))²`. Este cubre
la generalización a VARIAS patas, que es lo que hace falta para una cartera
larga-corta por quintiles, donde las dos patas tienen liquideces separadas por
órdenes de magnitud.

Las tres propiedades que lo sostienen:

1. **El caso de una pata reproduce la forma cerrada EXACTAMENTE.** La
   generalización no puede cambiar ni un decimal del camino que ya está en
   producción; si lo cambiara, sería una regresión disfrazada de refactor.
2. **El coste lo pone la pata ilíquida.** Es la tesis del capital pequeño: el alfa
   de los factores de tamaño vive en los activos estrechos y el peaje también.
   Promediar la liquidez del universo lo escondería.
3. **La rotación se mide, no se supone.** Una ordenación por tamaño apenas mueve
   la pertenencia al quintil; una por momento la renueva casi entera. La
   diferencia cambia el techo por un factor de cinco.
"""

import numpy as np
import pytest

from core.domain.services import capacity_alpha as cap
from core.domain.services.market_impact import ImpactModel, impact_bps


def iliquida(**kw):
    """La pata donde vive el alfa de tamaño: pocas monedas, poco volumen."""
    base = dict(name="Q1_pequenas", weight=0.5, adv_usd=300_000,
                daily_volatility=0.06, mean_order_fraction=1 / 8,
                turnover_per_year=40.0)
    base.update(kw)
    return cap.Leg(**base)


def liquida(**kw):
    base = dict(name="Q5_grandes", weight=0.5, adv_usd=50_000_000,
                daily_volatility=0.03, mean_order_fraction=1 / 8,
                turnover_per_year=40.0)
    base.update(kw)
    return cap.Leg(**base)


def alfa_ok(pct=30.0, t=3.5, **kw):
    """Un resultado de `factor_alpha` que sí tiene alfa."""
    base = {"available": True, "verdict": "ALFA", "alpha_annualized_pct": pct,
            "alpha_t": t, "note": ""}
    base.update(kw)
    return base


# ──────────────────────────── la generalización no cambia lo que ya funcionaba


class TestUnaPataEsLaFormaCerradaDeSiempre:
    """El test que autoriza el refactor: con una sola pata, el motor de N patas
    tiene que dar el MISMO número que `(ADV/f)·(α/(T·γ·σ))²`.

    No es una comprobación de estilo. El camino de una pata está en producción y
    cableado al frontend; una generalización que moviera el resultado sería una
    regresión con aspecto de mejora.
    """

    CASOS = [
        (0.30, 12.0, 0.5, 300_000.0, 0.06),
        (0.05, 52.0, 1.0, 5_000_000.0, 0.03),
        (0.15, 4.0, 0.25, 12_000_000.0, 0.045),
        (1.20, 120.0, 0.1, 80_000.0, 0.09),
    ]

    @pytest.mark.unit
    @pytest.mark.parametrize("alfa,rot,f,adv,sigma", CASOS)
    def test_coincide_con_la_forma_cerrada(self, alfa, rot, f, adv, sigma):
        gamma = ImpactModel().gamma
        esperado = adv / f * (alfa / (rot * gamma * sigma)) ** 2
        obtenido = cap._ceiling(alfa, rot, f, adv, sigma, gamma)
        assert obtenido == pytest.approx(esperado, rel=1e-12)

    @pytest.mark.unit
    @pytest.mark.parametrize("alfa,rot,f,adv,sigma", CASOS)
    def test_el_coeficiente_de_una_pata_da_ese_mismo_techo(self, alfa, rot, f,
                                                           adv, sigma):
        """Y por la otra ruta: construyendo la pata y pasando por el coeficiente."""
        pata = cap.Leg(name="única", weight=1.0, adv_usd=adv,
                       daily_volatility=sigma, mean_order_fraction=f,
                       turnover_per_year=rot)
        k = cap.leg_cost_coefficient(pata)
        assert cap._ceiling_from_coefficient(alfa, k) == pytest.approx(
            adv / f * (alfa / (rot * ImpactModel().gamma * sigma)) ** 2, rel=1e-12)

    @pytest.mark.unit
    def test_el_techo_de_ejecucion_de_una_pata_tambien_coincide(self):
        m = ImpactModel()
        pata = cap.Leg(name="única", weight=1.0, adv_usd=4e6,
                       daily_volatility=0.03, mean_order_fraction=0.25,
                       turnover_per_year=12.0)
        assert cap.leg_execution_ceiling(pata) == pytest.approx(
            m.max_participation * 4e6 / 0.25, rel=1e-12)


# ──────────────────────────────────── el coste está donde está la iliquidez


class TestLaPataIliquidaPoneElPeaje:

    @pytest.mark.unit
    def test_la_pata_estrecha_domina_el_coste(self):
        """Con el mismo peso y la misma rotación, la pata de 300 k pone casi todo
        el peaje frente a la de 50 M. Si no fuera así, el módulo mediría otra cosa."""
        k_il = cap.leg_cost_coefficient(iliquida())
        k_li = cap.leg_cost_coefficient(liquida())
        assert k_il > k_li * 5
        assert k_il / (k_il + k_li) > 0.8

    @pytest.mark.unit
    def test_un_volumen_agregado_subestimaria_el_coste(self):
        """El test que justifica calcular por pata.

        Usar el volumen medio del universo da un coste mucho menor que el real,
        porque el modelo es cóncavo y la cola pesa.
        """
        patas = [iliquida(), liquida()]
        k_real = sum(cap.leg_cost_coefficient(l) for l in patas)

        medio = (patas[0].adv_usd + patas[1].adv_usd) / 2
        vol_media = (patas[0].daily_volatility + patas[1].daily_volatility) / 2
        agregada = cap.Leg(name="agregada", weight=1.0, adv_usd=medio,
                           daily_volatility=vol_media,
                           mean_order_fraction=1 / 8, turnover_per_year=40.0)
        assert cap.leg_cost_coefficient(agregada) < k_real / 2, (
            "el volumen agregado tendría que subestimar el coste a la mitad o menos")

    @pytest.mark.unit
    def test_la_salida_nombra_la_pata_dominante_y_su_cuota(self):
        out = cap.portfolio_capacity(alfa_ok(), [iliquida(), liquida()])
        assert out["dominant_cost_leg"] == "Q1_pequenas"
        assert out["dominant_cost_share_pct"] > 80
        assert "Q1_pequenas" in out["note"]

    @pytest.mark.unit
    def test_la_nota_no_afirma_que_el_alfa_este_donde_esta_el_coste(self):
        """En una ordenación por tamaño el alfa vive en la pata pequeña y el coste
        puede concentrarse en la grande si la pequeña apenas rota. Una versión
        anterior de la nota daba las dos cosas por una, y no lo son."""
        out = cap.portfolio_capacity(alfa_ok(),
                                     [iliquida(turnover_per_year=0.0), liquida()])
        assert "donde está el alfa" not in out["note"]

    @pytest.mark.unit
    def test_mas_activos_por_pata_abaratan_el_mismo_patrimonio(self):
        """Repartir un millón entre veinte monedas son veinte órdenes de cincuenta
        mil, no una de un millón, y el modelo es cóncavo."""
        pocos = cap.leg_cost_coefficient(iliquida(mean_order_fraction=1 / 4))
        muchos = cap.leg_cost_coefficient(iliquida(mean_order_fraction=1 / 40))
        assert muchos < pocos

    @pytest.mark.unit
    def test_el_impacto_por_orden_es_el_de_market_impact(self):
        """La curva no puede inventarse su propio impacto."""
        l = iliquida()
        out = cap.portfolio_capacity(alfa_ok(), [l, liquida()], notionals=(1e5,))
        punto = out["curve"][0]["legs"][l.name]
        orden = 1e5 * l.weight * l.mean_order_fraction
        assert punto["order_notional_usd"] == pytest.approx(orden)
        assert punto["impact_bps_per_order"] == pytest.approx(
            impact_bps(orden, l.adv_usd, l.daily_volatility), abs=0.01)


# ───────────────────────────────────────────────── la aritmética del techo


class TestElTechoDeLaCartera:

    @pytest.mark.unit
    def test_escala_con_el_cuadrado_del_alfa(self):
        """`A* = (α/K)²`. Duplicar el alfa cuadruplica el techo, y es la razón de
        que el techo prudente importe tanto: hereda la incertidumbre amplificada."""
        patas = [iliquida(), liquida()]
        a1 = cap.portfolio_capacity(alfa_ok(15.0), patas)["ceiling_usd"]
        a2 = cap.portfolio_capacity(alfa_ok(30.0), patas)["ceiling_usd"]
        assert a2 / a1 == pytest.approx(4.0, rel=1e-6)

    @pytest.mark.unit
    def test_en_el_techo_la_alfa_neta_cruza_cero(self):
        patas = [iliquida(), liquida()]
        out = cap.portfolio_capacity(alfa_ok(), patas)
        techo = out["ceiling_usd"]
        debajo = cap.portfolio_capacity(alfa_ok(), patas,
                                        notionals=(techo * 0.9,))["curve"][0]
        encima = cap.portfolio_capacity(alfa_ok(), patas,
                                        notionals=(techo * 1.1,))["curve"][0]
        assert debajo["net_alpha_pct"] > 0
        assert encima["net_alpha_pct"] < 0

    @pytest.mark.unit
    def test_mas_rotacion_baja_el_techo(self):
        quieta = cap.portfolio_capacity(
            alfa_ok(), [iliquida(turnover_per_year=10.0),
                        liquida(turnover_per_year=10.0)])["ceiling_usd"]
        nerviosa = cap.portfolio_capacity(
            alfa_ok(), [iliquida(turnover_per_year=50.0),
                        liquida(turnover_per_year=50.0)])["ceiling_usd"]
        assert nerviosa < quieta

    @pytest.mark.unit
    def test_el_coste_crece_con_la_raiz_del_patrimonio(self):
        """Multiplicar el patrimonio por cuatro multiplica el coste por dos."""
        out = cap.portfolio_capacity(alfa_ok(), [iliquida(), liquida()],
                                     notionals=(1e5, 4e5))
        c1, c2 = (p["annual_cost_pct"] for p in out["curve"])
        assert c2 / c1 == pytest.approx(2.0, rel=1e-3)

    @pytest.mark.unit
    def test_la_curva_sale_ordenada_y_el_coste_es_monotono(self):
        out = cap.portfolio_capacity(alfa_ok(), [iliquida(), liquida()])
        aums = [p["aum_usd"] for p in out["curve"]]
        costes = [p["annual_cost_pct"] for p in out["curve"]]
        assert aums == sorted(aums)
        assert np.all(np.diff(costes) > 0)


class TestLosDosTechos:

    @pytest.mark.unit
    def test_se_dice_cual_de_los_dos_ata(self):
        """Responden a preguntas distintas —si la orden se llena y si compensa— y
        confundirlos lleva a operar un tamaño ejecutable que ya no gana dinero."""
        out = cap.portfolio_capacity(alfa_ok(), [iliquida(), liquida()])
        assert out["ceiling_binding"] in ("ALPHA", "EXECUTION")
        assert out["execution_ceiling_usd"] > 0
        assert out["ceiling_usd"] <= out["execution_ceiling_usd"]

    @pytest.mark.unit
    def test_con_un_alfa_enorme_ata_la_ejecutabilidad(self):
        out = cap.portfolio_capacity(alfa_ok(500.0), [iliquida(), liquida()])
        assert out["ceiling_binding"] == "EXECUTION"
        assert out["ceiling_usd"] == out["execution_ceiling_usd"]

    @pytest.mark.unit
    def test_lo_fija_la_pata_que_antes_se_satura(self):
        l = iliquida()
        out = cap.portfolio_capacity(alfa_ok(), [l, liquida()])
        assert out["execution_ceiling_usd"] == pytest.approx(
            cap.leg_execution_ceiling(l), rel=1e-6)

    @pytest.mark.unit
    def test_cada_punto_dice_si_cabe_en_el_volumen_diario(self):
        out = cap.portfolio_capacity(alfa_ok(), [iliquida(), liquida()],
                                     notionals=(1e3, 1e12))
        assert out["curve"][0]["feasible"] is True
        assert out["curve"][-1]["feasible"] is False


# ──────────────────────────────────────────────────── falla cerrado


class TestSinAlfaDemostradoNoHayTecho:

    @pytest.mark.unit
    def test_un_veredicto_sin_alfa_no_publica_techo(self):
        """Un techo sobre un alfa que no pasó su contraste es una cifra creíble
        sobre nada, y se lee como una promesa."""
        sin = alfa_ok(0.4, t=0.8, verdict="SIN_ALFA")
        out = cap.portfolio_capacity(sin, [iliquida(), liquida()])
        assert out["available"] is True
        assert out["ceiling_usd"] is None
        assert out["prudent_ceiling_usd"] is None
        assert "no se publica techo" in out["note"]

    @pytest.mark.unit
    def test_la_curva_de_coste_se_ensena_igualmente(self):
        """Ejecutar cuesta lo que cuesta haya alfa o no."""
        sin = alfa_ok(0.4, t=0.8, verdict="SIN_ALFA")
        out = cap.portfolio_capacity(sin, [iliquida(), liquida()])
        assert out["curve"]
        assert all(p["annual_cost_pct"] > 0 for p in out["curve"])

    @pytest.mark.unit
    def test_sin_estudio_de_factores_no_hay_nada_que_ajustar(self):
        out = cap.portfolio_capacity({"available": False, "note": "sin panel"},
                                     [iliquida()])
        assert out["available"] is False
        assert "sin panel" in out["note"]

    @pytest.mark.unit
    def test_el_techo_prudente_usa_el_extremo_inferior_del_alfa(self):
        out = cap.portfolio_capacity(alfa_ok(30.0, t=3.5), [iliquida(), liquida()])
        assert out["prudent_ceiling_usd"] < out["ceiling_usd"]
        assert out["gross_alpha_low_pct"] < out["gross_alpha_pct"]

    @pytest.mark.unit
    def test_sin_t_no_se_inventa_un_techo_prudente(self):
        """El alfa hipotética del modo exploratorio no tiene error estándar, porque
        no se ha estimado nada. Fingir uno sería la peor clase de cifra."""
        out = cap.portfolio_capacity(alfa_ok(30.0, t=None), [iliquida(), liquida()])
        assert out["prudent_ceiling_usd"] is None
        assert out["alpha_standard_error_pct"] is None
        assert out["ceiling_usd"] is not None


class TestLasPatasQueNoAportanCoste:

    @pytest.mark.unit
    def test_sin_ninguna_pata_con_coste_no_se_devuelve_cero(self):
        """Un coste de cero se leería como «ejecutar aquí es gratis», que es la
        lectura más cara posible."""
        muerta = cap.Leg(name="opaca", weight=1.0, adv_usd=0.0,
                         daily_volatility=0.0)
        out = cap.portfolio_capacity(alfa_ok(), [muerta])
        assert out["available"] is False
        assert "gratuita" in out["note"]
        assert out["legs_without_cost"] == ["opaca"]

    @pytest.mark.unit
    def test_una_rotacion_de_cero_se_avisa_porque_sobreestima_el_techo(self):
        """Una rotación nula no significa que operar sea gratis: significa que la
        medición, basada en cambios de pertenencia al quintil, no capta el coste de
        establecer la posición ni el de devolver los pesos a su objetivo."""
        out = cap.portfolio_capacity(alfa_ok(),
                                     [iliquida(turnover_per_year=0.0), liquida()])
        assert out["legs_without_turnover"] == ["Q1_pequenas"]
        assert "SOBREESTIMADO" in out["note"]

    @pytest.mark.unit
    def test_con_rotacion_normal_no_se_avisa_de_nada(self):
        out = cap.portfolio_capacity(alfa_ok(), [iliquida(), liquida()])
        assert out["legs_without_turnover"] == []
        assert "SOBREESTIMADO" not in out["note"]

    @pytest.mark.unit
    def test_sin_patas_con_peso_no_hay_cartera(self):
        assert cap.portfolio_capacity(alfa_ok(), [])["available"] is False
        assert cap.portfolio_capacity(
            alfa_ok(), [iliquida(weight=0.0)])["available"] is False


# ────────────────────────────── lo que antes había que suponer y ahora se mide


class TestLasPatasMedidasDesdeElPanel:

    @staticmethod
    def _panel(n_activos=30, semanas=60, seed=7):
        """Panel con la forma real de `factor_study`: period, symbol, ret, size, mom.

        Los volúmenes abarcan tres órdenes de magnitud a propósito, porque la
        dispersión del volumen entre quintiles es justo lo que el techo mide.
        """
        import pandas as pd

        rng = np.random.default_rng(seed)
        filas = []
        for i in range(n_activos):
            base = 10 ** rng.uniform(4.5, 8.5)
            vol = rng.uniform(0.03, 0.12)
            for w in range(semanas):
                filas.append({"period": f"2025-{w:02d}", "symbol": f"A{i:02d}",
                              "ret": rng.normal(0, vol),
                              "size": base * rng.lognormal(0, 0.3),
                              "mom": rng.normal(0, 0.2)})
        return pd.DataFrame(filas)

    def _patas(self, panel, carac):
        out = cap.legs_from_panel(panel, carac)
        if not out.get("available"):
            pytest.skip(f"panel insuficiente: {out.get('note')}")
        return out

    @pytest.mark.unit
    def test_la_pata_pequena_tiene_mucho_menos_volumen_que_la_grande(self):
        """Es la historia de la capacidad en un número."""
        q1, q5 = self._patas(self._panel(), "size")["legs"]
        assert q1.adv_usd < q5.adv_usd / 50

    @pytest.mark.unit
    def test_la_rotacion_medida_distingue_tamano_de_momento(self):
        """Una moneda pequeña sigue siendo pequeña, así que la pertenencia al
        quintil por tamaño apenas se mueve; el momento renueva casi toda la pata.
        Suponer una sola rotación para las dos erraría el techo por un factor de
        cinco."""
        panel = self._panel()
        por_tamano = self._patas(panel, "size")["legs"]
        por_momento = self._patas(panel, "mom")["legs"]
        anual = 365.0 / 7.0
        assert max(l.turnover_per_year for l in por_tamano) < 0.4 * anual
        assert min(l.turnover_per_year for l in por_momento) > 0.6 * anual

    @pytest.mark.unit
    def test_la_rotacion_cambia_el_techo_de_forma_material(self):
        panel = self._panel()
        t_tamano = cap.portfolio_capacity(
            alfa_ok(), self._patas(panel, "size")["legs"])["ceiling_usd"]
        t_momento = cap.portfolio_capacity(
            alfa_ok(), self._patas(panel, "mom")["legs"])["ceiling_usd"]
        assert t_tamano != pytest.approx(t_momento, rel=0.2)

    @pytest.mark.unit
    def test_usa_la_mediana_y_no_la_media_del_volumen(self):
        """Con un activo mucho más líquido que el resto en la pata, la media lo
        haría representativo y el coste saldría barato por un solo nombre."""
        import pandas as pd

        filas = []
        for i in range(20):
            base = 1e9 if i == 0 else 1e5
            for w in range(30):
                filas.append({"period": f"2025-{w:02d}", "symbol": f"B{i:02d}",
                              "ret": 0.01 * ((-1) ** (i + w)),
                              "size": base, "mom": float(i)})
        q1 = self._patas(pd.DataFrame(filas), "mom")["legs"][0]
        assert q1.adv_usd < 1e9 / 7 / 10

    @pytest.mark.unit
    def test_un_panel_sin_las_columnas_lo_dice(self):
        import pandas as pd

        out = cap.legs_from_panel(pd.DataFrame({"period": [1], "symbol": ["A"]}),
                                  "size")
        assert out["available"] is False
        assert "necesita" in out["note"]

    @pytest.mark.unit
    def test_un_solo_periodo_no_permite_medir_rotacion(self):
        import pandas as pd

        filas = [{"period": "2025-01", "symbol": f"C{i}", "ret": 0.01,
                  "size": 1e6, "mom": float(i)} for i in range(20)]
        out = cap.legs_from_panel(pd.DataFrame(filas), "mom")
        assert out["available"] is False
        assert "rotación" in out["note"]

    @pytest.mark.unit
    def test_un_panel_vacio_no_revienta(self):
        import pandas as pd

        vacio = pd.DataFrame(columns=["period", "symbol", "ret", "size", "mom"])
        assert cap.legs_from_panel(vacio, "size")["available"] is False

    @pytest.mark.unit
    def test_las_patas_medidas_viajan_legibles_en_la_salida(self):
        medidas = self._patas(self._panel(), "size")["measured"]
        assert len(medidas) == 2
        for m in medidas.values():
            assert m["adv_usd"] > 0
            assert m["n_assets"] >= 1
            assert m["turnover_per_year"] >= 0
