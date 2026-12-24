"""
test_alpha_capacity.py — El techo donde la ventaja se come a sí misma.

Este módulo une las dos mitades que el motor medía por separado: el alfa frente a
los factores y el coste de ejecutarla. Su valor entero está en que el número
resultante signifique algo, así que los tests fijan las tres propiedades que lo
sostienen:

1. **El coste lo pone la pata ilíquida.** Es la tesis del capital pequeño: el alfa
   vive en los activos estrechos y el peaje también. Calcular el impacto con un
   ADV agregado del universo lo subestimaría groseramente, porque el ADV mediano
   lo fija el centro de la distribución y el dinero se pierde en la cola.
2. **El techo escala con el CUADRADO del alfa.** Q* = (α/K)², así que duplicar la
   estimación del alfa cuadruplica el techo. Es la razón por la que la salida
   advierte de leerlo como orden de magnitud y no como frontera.
3. **Sin alfa no hay techo.** Dimensionar una ventaja que no pasó su contraste
   produce una cifra creíble sobre nada, y es justo la clase de número que
   convence: «aguanta hasta 240.000 USD» se lee como una propiedad medida.
"""

import numpy as np
import pytest

from core.domain.services import alpha_capacity as ac
from core.domain.services.market_impact import ImpactModel, impact_bps


def iliquida(**kw):
    """La pata donde vive el alfa: pocas monedas, poco volumen, mucha volatilidad."""
    base = dict(name="Q1_pequenas", weight=0.5, adv_usd=300_000,
                daily_volatility=0.06, n_assets=8, turnover=0.8)
    base.update(kw)
    return ac.Leg(**base)


def liquida(**kw):
    base = dict(name="Q5_grandes", weight=0.5, adv_usd=50_000_000,
                daily_volatility=0.03, n_assets=8, turnover=0.8)
    base.update(kw)
    return ac.Leg(**base)


def alfa_ok(pct=30.0, t=3.5):
    """Un resultado de `factor_alpha` que sí tiene alfa."""
    return {"available": True, "verdict": "ALFA", "alpha_annualized_pct": pct,
            "alpha_t": t, "alpha_significant": True,
            "alpha_economically_relevant": True, "note": ""}


# ──────────────────────────────────── el coste está donde está el alfa


class TestLaPataIliquidaPoneElCoste:

    @pytest.mark.unit
    def test_la_pata_estrecha_domina_el_coste(self):
        """Con el mismo peso y la misma rotación, la pata con 300 k de ADV pone
        casi todo el peaje frente a la de 50 M. Si no fuera así, el módulo estaría
        midiendo otra cosa."""
        k_il = ac.leg_cost_coefficient(iliquida())
        k_li = ac.leg_cost_coefficient(liquida())
        assert k_il > k_li * 5
        assert k_il / (k_il + k_li) > 0.8

    @pytest.mark.unit
    def test_un_adv_agregado_subestimaria_el_coste(self):
        """El test que justifica calcular por pata.

        Usar el ADV mediano del universo —aquí, la media de las dos patas— da un
        coste mucho menor que el real, porque el modelo es cóncavo y la cola pesa.
        """
        patas = [iliquida(), liquida()]
        k_real = sum(ac.leg_cost_coefficient(l) for l in patas)

        medio = (patas[0].adv_usd + patas[1].adv_usd) / 2
        vol_media = (patas[0].daily_volatility + patas[1].daily_volatility) / 2
        agregada = [ac.Leg(name="agregada", weight=1.0, adv_usd=medio,
                           daily_volatility=vol_media, n_assets=8, turnover=0.8)]
        k_agregado = ac.leg_cost_coefficient(agregada[0])

        assert k_agregado < k_real / 2, (
            "el ADV agregado tendría que subestimar el coste a la mitad o menos")

    @pytest.mark.unit
    def test_la_nota_dice_que_pata_pone_el_peaje(self):
        """Es la cifra que explica el techo, no un adorno."""
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()])
        assert "Q1_pequenas" in out["note"]
        assert "%" in out["note"]

    @pytest.mark.unit
    def test_mas_activos_por_pata_abaratan_el_mismo_nocional(self):
        """Repartir un millón entre veinte monedas son veinte órdenes de cincuenta
        mil, no una de un millón. Usar el total inflaría el coste varias veces."""
        pocos = ac.leg_cost_coefficient(iliquida(n_assets=4))
        muchos = ac.leg_cost_coefficient(iliquida(n_assets=40))
        assert muchos < pocos

    @pytest.mark.unit
    def test_el_impacto_por_activo_coincide_con_el_modelo(self):
        """La curva no puede inventarse su propio impacto: tiene que ser el del
        `market_impact` que ya existe, evaluado en el nocional por activo."""
        l = iliquida()
        out = ac.net_alpha_curve(0.30, [l, liquida()], notionals=(1e5,))
        paso = out["steps"][0]
        q = 1e5 * l.weight / l.n_assets
        esperado = impact_bps(q, l.adv_usd, l.daily_volatility)
        assert paso["legs"][l.name]["impact_bps"] == pytest.approx(esperado, abs=0.01)
        assert paso["legs"][l.name]["notional_per_asset_usd"] == pytest.approx(q)


# ────────────────────────────────────────────── el techo y su aritmética


class TestElTecho:

    @pytest.mark.unit
    def test_escala_con_el_cuadrado_del_alfa(self):
        """Q* = (α/K)². Duplicar el alfa cuadruplica el techo, y es la razón por la
        que la cifra se lee como orden de magnitud: un alfa con t=2,0 arrastra un
        intervalo que al cuadrado abarca casi una década."""
        patas = [iliquida(), liquida()]
        a1 = ac.net_alpha_curve(0.15, patas)["profitability_ceiling_usd"]
        a2 = ac.net_alpha_curve(0.30, patas)["profitability_ceiling_usd"]
        assert a2 / a1 == pytest.approx(4.0, rel=1e-6)

    @pytest.mark.unit
    def test_el_techo_es_donde_la_neta_cruza_cero(self):
        """Comprobación cruzada: evaluando la curva justo debajo y justo encima del
        techo, el signo de la alfa neta tiene que cambiar."""
        patas = [iliquida(), liquida()]
        out = ac.net_alpha_curve(0.30, patas)
        Q = out["profitability_ceiling_usd"]
        debajo = ac.net_alpha_curve(0.30, patas, notionals=(Q * 0.9,))["steps"][0]
        encima = ac.net_alpha_curve(0.30, patas, notionals=(Q * 1.1,))["steps"][0]
        assert debajo["profitable"] is True
        assert encima["profitable"] is False

    @pytest.mark.unit
    def test_un_alfa_mayor_sube_el_techo_y_uno_nulo_lo_anula(self):
        patas = [iliquida(), liquida()]
        assert (ac.net_alpha_curve(0.60, patas)["profitability_ceiling_usd"]
                > ac.net_alpha_curve(0.10, patas)["profitability_ceiling_usd"])
        assert ac.net_alpha_curve(0.0, patas)["profitability_ceiling_usd"] == 0.0

    @pytest.mark.unit
    def test_un_alfa_negativa_no_produce_techo(self):
        """No es que la ventaja se agote con el tamaño: es que no la hay a ningún
        tamaño, y la nota tiene que decir eso."""
        out = ac.net_alpha_curve(-0.10, [iliquida(), liquida()])
        assert out["profitability_ceiling_usd"] == 0.0
        assert "a ningún tamaño" in out["note"]

    @pytest.mark.unit
    def test_mas_rotacion_baja_el_techo(self):
        """Una ordenación por momento rota la pata entera cada semana y paga el
        peaje cada vez."""
        quieta = ac.net_alpha_curve(
            0.30, [iliquida(turnover=0.2), liquida(turnover=0.2)])
        nerviosa = ac.net_alpha_curve(
            0.30, [iliquida(turnover=1.0), liquida(turnover=1.0)])
        assert nerviosa["profitability_ceiling_usd"] < quieta["profitability_ceiling_usd"]

    @pytest.mark.unit
    def test_rebalancear_mas_a_menudo_baja_el_techo(self):
        patas = [iliquida(), liquida()]
        semanal = ac.net_alpha_curve(0.30, patas, rebalances_per_year=52)
        mensual = ac.net_alpha_curve(0.30, patas, rebalances_per_year=12)
        assert semanal["profitability_ceiling_usd"] < mensual["profitability_ceiling_usd"]


class TestLosDosTechos:

    @pytest.mark.unit
    def test_se_devuelven_los_dos_y_se_dice_cual_ata(self):
        """Responden a preguntas distintas —fontanería y economía— y confundirlos
        lleva a operar un tamaño que se puede llenar y ya no gana dinero."""
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()])
        assert out["profitability_ceiling_usd"] > 0
        assert out["executability_ceiling_usd"] > 0
        assert out["binding_ceiling"] in ("RENTABILIDAD", "EJECUTABILIDAD")
        assert out["usable_ceiling_usd"] == min(out["profitability_ceiling_usd"],
                                                out["executability_ceiling_usd"])

    @pytest.mark.unit
    def test_con_un_alfa_enorme_ata_la_ejecutabilidad(self):
        """Un alfa descomunal haría rentable un tamaño que el mercado no admite; lo
        que ata entonces es llenar la orden, no que compense."""
        out = ac.net_alpha_curve(5.0, [iliquida(), liquida()])
        assert out["binding_ceiling"] == "EJECUTABILIDAD"
        assert out["usable_ceiling_usd"] == out["executability_ceiling_usd"]

    @pytest.mark.unit
    def test_el_techo_de_ejecutabilidad_lo_fija_la_pata_que_antes_se_satura(self):
        l = iliquida()
        out = ac.net_alpha_curve(0.30, [l, liquida()])
        esperado = l.adv_usd * ImpactModel().max_participation * l.n_assets / l.weight
        assert out["executability_ceiling_usd"] == pytest.approx(esperado, rel=1e-6)

    @pytest.mark.unit
    def test_cada_paso_dice_si_es_ejecutable_ademas_de_rentable(self):
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()],
                                 notionals=(1e3, 1e9))
        assert out["steps"][0]["executable"] is True
        assert out["steps"][-1]["executable"] is False


# ─────────────────────────────────────────── falla cerrado sobre el alfa


class TestSinAlfaNoHayTecho:

    @pytest.mark.unit
    def test_un_veredicto_sin_alfa_no_devuelve_techo(self):
        """El test central del módulo. Un techo sobre un alfa que no pasó su
        contraste es una cifra creíble sobre nada."""
        sin = {"available": True, "verdict": "SIN_ALFA",
               "alpha_annualized_pct": 0.4, "alpha_t": 0.8, "note": "ruido"}
        out = ac.assess(sin, [iliquida(), liquida()])
        assert out["available"] is False
        assert out["verdict"] == "SIN_ALFA"
        assert "profitability_ceiling_usd" not in out
        assert "primero demostrar el alfa" in out["note"]

    @pytest.mark.unit
    def test_un_estudio_no_disponible_tampoco(self):
        out = ac.assess({"available": False}, [iliquida()])
        assert out["available"] is False
        assert out["verdict"] == "SIN_DATOS"

    @pytest.mark.unit
    def test_con_alfa_si_se_calcula_y_viaja_el_t(self):
        """Y el t del alfa va en la salida: el techo hereda su incertidumbre al
        cuadrado, así que quien lea la cifra necesita saber de qué alfa sale."""
        out = ac.assess(alfa_ok(pct=30.0, t=3.5), [iliquida(), liquida()])
        assert out["available"] is True
        assert out["alpha_t"] == 3.5
        assert out["gross_alpha_annual_pct"] == pytest.approx(30.0)
        assert out["verdict"] in ("ESCALA", "TECHO_MEDIO", "TECHO_BAJO")

    @pytest.mark.unit
    def test_sin_liquidez_en_ninguna_pata_no_se_devuelve_cero(self):
        """Un coste de cero se leería como «ejecutar aquí es gratis», que es la
        lectura más cara posible."""
        muerta = ac.Leg(name="sin_datos", weight=1.0, adv_usd=0.0,
                        daily_volatility=0.0, n_assets=5)
        out = ac.net_alpha_curve(0.30, [muerta])
        assert out["available"] is False
        assert "gratuita" in out["note"]
        assert out["legs_without_liquidity"] == ["sin_datos"]

    @pytest.mark.unit
    def test_una_pata_sin_liquidez_se_declara_sin_tumbar_el_resto(self):
        muerta = ac.Leg(name="opaca", weight=0.5, adv_usd=0.0,
                        daily_volatility=0.0, n_assets=5)
        out = ac.net_alpha_curve(0.30, [iliquida(), muerta])
        assert out["available"] is True
        assert "opaca" in out["legs_without_liquidity"]


class TestLasPatasMedidasDesdeElPanel:
    """Lo que antes había que suponer y ahora se mide."""

    @staticmethod
    def _panel(n_activos=30, semanas=60, seed=7):
        """Panel con la forma real de `factor_study`: period, symbol, ret, size, mom.

        Los volúmenes abarcan tres órdenes de magnitud a propósito, porque la
        dispersión del ADV entre quintiles es justo lo que el techo mide.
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

    @pytest.mark.unit
    def test_la_pata_pequena_tiene_mucho_menos_adv_que_la_grande(self):
        """Es la historia de la capacidad en un número: ordenando por tamaño, el
        ADV de los extremos se separa por órdenes de magnitud."""
        out = legs_from_panel_or_skip(self._panel(), "size")
        q1, q5 = out["legs"]
        assert q1.adv_usd < q5.adv_usd / 50

    @pytest.mark.unit
    def test_la_rotacion_medida_distingue_tamano_de_momento(self):
        """El test que justifica medirla en vez de suponerla.

        Una moneda pequeña sigue siendo pequeña, así que la pertenencia al quintil
        por tamaño apenas se mueve; el momento renueva casi toda la pata cada
        semana. Suponer una sola rotación para las dos cambiaría el techo varias
        veces.
        """
        panel = self._panel()
        por_tamano = legs_from_panel_or_skip(panel, "size")["legs"]
        por_momento = legs_from_panel_or_skip(panel, "mom")["legs"]
        rot_tamano = max(l.turnover for l in por_tamano)
        rot_momento = min(l.turnover for l in por_momento)
        assert rot_tamano < 0.4
        assert rot_momento > 0.6

    @pytest.mark.unit
    def test_la_rotacion_cambia_el_techo_de_forma_material(self):
        panel = self._panel()
        t_tamano = ac.net_alpha_curve(
            0.30, legs_from_panel_or_skip(panel, "size")["legs"]
        )["profitability_ceiling_usd"]
        t_momento = ac.net_alpha_curve(
            0.30, legs_from_panel_or_skip(panel, "mom")["legs"]
        )["profitability_ceiling_usd"]
        assert t_tamano != pytest.approx(t_momento, rel=0.2)

    @pytest.mark.unit
    def test_usa_la_mediana_y_no_la_media_del_adv(self):
        """Con un activo mucho más líquido que el resto en la pata, la media lo
        haría representativo y el coste saldría barato por un solo nombre."""
        import pandas as pd

        filas = []
        for i in range(20):
            # Un único activo con volumen mil veces mayor dentro del grupo bajo.
            base = 1e9 if i == 0 else 1e5
            for w in range(30):
                filas.append({"period": f"2025-{w:02d}", "symbol": f"B{i:02d}",
                              "ret": 0.01 * ((-1) ** (i + w)),
                              "size": base, "mom": float(i)})
        out = legs_from_panel_or_skip(pd.DataFrame(filas), "mom")
        q1 = out["legs"][0]
        # La mediana de la pata baja ignora al atípico; la media no lo haría.
        assert q1.adv_usd < 1e9 / 7 / 10

    @pytest.mark.unit
    def test_un_panel_sin_las_columnas_lo_dice(self):
        import pandas as pd

        out = ac.legs_from_panel(pd.DataFrame({"period": [1], "symbol": ["A"]}),
                                 "size")
        assert out["available"] is False
        assert "necesita" in out["note"]

    @pytest.mark.unit
    def test_un_panel_con_un_solo_periodo_no_permite_medir_rotacion(self):
        import pandas as pd

        filas = [{"period": "2025-01", "symbol": f"C{i}", "ret": 0.01,
                  "size": 1e6, "mom": float(i)} for i in range(20)]
        out = ac.legs_from_panel(pd.DataFrame(filas), "mom")
        assert out["available"] is False
        assert "rotación" in out["note"]

    @pytest.mark.unit
    def test_un_panel_vacio_no_revienta(self):
        import pandas as pd

        vacio = pd.DataFrame(columns=["period", "symbol", "ret", "size", "mom"])
        assert ac.legs_from_panel(vacio, "size")["available"] is False


def legs_from_panel_or_skip(panel, characteristic):
    """Deriva las patas o salta el test si el panel sintético no da para ello."""
    out = ac.legs_from_panel(panel, characteristic)
    if not out.get("available"):
        pytest.skip(f"panel insuficiente: {out.get('note')}")
    return out


class TestLosNumerosAbsurdos:
    """Lo que la primera versión publicaba y no se podía leer.

    Sobre un panel real salió un techo de rentabilidad de 3.011 MILLONES de dólares
    con el de ejecutabilidad en 32.000, y una nota que afirmaba que el alfa estaba
    en la pata que más costaba. Las dos cosas eran aritméticamente correctas y
    comunicativamente desastrosas: una cifra absurda hace que se deje de creer
    también las que no lo son.
    """

    @pytest.mark.unit
    def test_un_techo_muy_por_encima_del_ejecutable_se_marca_no_informativo(self):
        out = ac.net_alpha_curve(5.0, [iliquida(), liquida()])
        assert out["profitability_ceiling_informative"] is False
        assert "no describe una frontera alcanzable" in out["note"]

    @pytest.mark.unit
    def test_un_techo_razonable_si_es_informativo(self):
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()])
        assert out["profitability_ceiling_informative"] is True

    @pytest.mark.unit
    def test_la_nota_lidera_con_el_tamano_utilizable(self):
        """Y no con el techo teórico: lo primero que se lee tiene que ser el número
        con el que se decide.

        Se comprueba por posición y no partiendo por el punto, porque el punto
        decimal de «500.00 %» parte la primera frase por la mitad.
        """
        out = ac.net_alpha_curve(5.0, [iliquida(), liquida()])
        nota = out["note"]
        assert "utilizable" in nota
        assert nota.index("utilizable") < nota.index("frontera alcanzable")

    @pytest.mark.unit
    def test_una_rotacion_de_cero_se_avisa_porque_sobreestima_el_techo(self):
        """Una rotación nula no significa que operar sea gratis: significa que la
        medición, basada en cambios de pertenencia al quintil, no capta el coste de
        establecer la posición ni el de devolver los pesos a su objetivo."""
        out = ac.net_alpha_curve(0.30, [iliquida(turnover=0.0), liquida()])
        assert out["legs_without_turnover"] == ["Q1_pequenas"]
        assert "SOBREESTIMADO" in out["note"]

    @pytest.mark.unit
    def test_la_nota_no_afirma_que_el_alfa_este_donde_esta_el_coste(self):
        """En una ordenación por tamaño el alfa vive en la pata pequeña, y el coste
        puede concentrarse en la grande si la pequeña apenas rota. La nota decía
        que eran la misma, y no lo son."""
        out = ac.net_alpha_curve(0.30, [iliquida(turnover=0.0), liquida()])
        assert "donde está el alfa" not in out["note"]

    @pytest.mark.unit
    def test_con_rotacion_normal_no_se_avisa_de_nada(self):
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()])
        assert out["legs_without_turnover"] == []
        assert "SOBREESTIMADO" not in out["note"]


class TestLasRamasVacias:
    @pytest.mark.unit
    def test_sin_patas_no_hay_cartera(self):
        assert ac.net_alpha_curve(0.30, [])["available"] is False
        assert ac.net_alpha_curve(0.30, [iliquida(weight=0.0)])["available"] is False

    @pytest.mark.unit
    def test_una_rotacion_nula_no_cuesta_nada(self):
        """Una cartera que no rota no paga impacto, y entonces el techo lo fija
        solo la ejecutabilidad."""
        assert ac.leg_cost_coefficient(iliquida(turnover=0.0)) == 0.0

    @pytest.mark.unit
    def test_la_nota_de_limites_avisa_del_cuadrado_y_del_modelo(self):
        nota = ac.self_note()
        assert "gamma" in nota
        assert "orden de magnitud" in nota
        assert "profundidad del libro" in nota

    @pytest.mark.unit
    def test_el_coste_crece_con_la_raiz_del_nocional(self):
        """La propiedad del modelo, comprobada sobre la curva: multiplicar el
        nocional por cuatro multiplica el coste por dos."""
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()],
                                 notionals=(1e5, 4e5))
        c1 = out["steps"][0]["cost_annual_pct"]
        c2 = out["steps"][1]["cost_annual_pct"]
        assert c2 / c1 == pytest.approx(2.0, rel=1e-3)

    @pytest.mark.unit
    def test_la_escalera_sale_ordenada_y_completa(self):
        out = ac.net_alpha_curve(0.30, [iliquida(), liquida()])
        assert len(out["steps"]) == len(ac.DEFAULT_LADDER)
        nocionales = [s["notional_usd"] for s in out["steps"]]
        assert nocionales == sorted(nocionales)
        assert np.all(np.diff([s["cost_annual_pct"] for s in out["steps"]]) > 0)
