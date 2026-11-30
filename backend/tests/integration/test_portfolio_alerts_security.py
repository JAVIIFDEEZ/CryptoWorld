"""
tests/integration/test_portfolio_alerts_security.py — Pruebas de integración
de los flujos de portafolio, alertas y favoritos, y pruebas de seguridad.

Cubren los huecos señalados en la evaluación de la v1.139.0, en la que la
capa de casos de uso de portafolio, posiciones y alertas carecía de pruebas
extremo a extremo:

  - Ciclo completo de una posición LONG y SHORT (apertura, ampliación con
    coste medio ponderado, cierre parcial y total, PnL realizado).
  - Ciclo de una alerta (creación, evaluación periódica, disparo único,
    aviso por correo, activación y borrado).
  - Lista de favoritos.
  - Seguridad: autenticación obligatoria, tokens manipulados o caducados,
    aislamiento entre usuarios (IDOR), permisos de administración,
    revocación del token de refresco al cerrar sesión, limitación de tasa,
    almacenamiento de contraseñas y respuestas que no revelan cuentas.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from core.application.use_cases.manage_alerts import CheckAlertsUseCase
from core.infrastructure.persistence.models import CryptoAsset, Position, PriceAlert

User = get_user_model()
FECHA = "2026-05-01T10:00:00Z"

pytestmark = pytest.mark.integration


# ── Fixtures ───────────────────────────────────────────────────────

@pytest.fixture
def btc(db):
    return CryptoAsset.objects.create(
        symbol="BTC", name="Bitcoin", current_price=Decimal("100"), coingecko_id="bitcoin"
    )


@pytest.fixture
def other_user(db):
    user = User.objects.create_user(
        email="other@example.com", username="otheruser", password="otherpass123"
    )
    user.is_email_verified = True
    user.save(update_fields=["is_email_verified"])
    return user


@pytest.fixture
def other_client(other_user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(other_user).access_token}")
    return client


def abrir(client, direction="LONG", quantity=1, price=100, symbol="BTC"):
    return client.post(
        "/api/portfolio/positions/",
        {"asset_symbol": symbol, "direction": direction, "quantity": quantity,
         "entry_price": price, "opened_at": FECHA},
        format="json",
    )


def ampliar(client, position_id, quantity, price):
    return client.post(
        f"/api/portfolio/positions/{position_id}/add/",
        {"quantity": quantity, "entry_price": price, "executed_at": FECHA},
        format="json",
    )


def cerrar(client, position_id, quantity, price):
    return client.post(
        f"/api/portfolio/positions/{position_id}/close/",
        {"close_quantity": quantity, "close_price": price, "executed_at": FECHA},
        format="json",
    )


# ══════════════════════════════════════════════════════════════════
# 1. Posiciones del portafolio
# ══════════════════════════════════════════════════════════════════

class TestCicloDePosiciones:

    def test_abrir_posicion_larga(self, authenticated_client, btc):
        r = abrir(authenticated_client)
        assert r.status_code == 201
        assert r.data["status"] == "OPEN"
        assert r.data["direction"] == "LONG"
        assert Decimal(r.data["avg_entry_price"]) == Decimal("100")

    def test_ampliar_recalcula_el_coste_medio_ponderado(self, authenticated_client, btc):
        pid = abrir(authenticated_client, quantity=1, price=100).data["id"]
        r = ampliar(authenticated_client, pid, quantity=3, price=200)
        assert r.status_code == 200
        # (1·100 + 3·200) / 4 = 175
        assert Decimal(r.data["avg_entry_price"]) == Decimal("175")
        assert Decimal(r.data["open_quantity"]) == Decimal("4")

    def test_cierre_parcial_de_una_larga_realiza_el_resultado(self, authenticated_client, btc):
        pid = abrir(authenticated_client, quantity=2, price=100).data["id"]
        r = cerrar(authenticated_client, pid, quantity=1, price=130)
        assert r.status_code == 200
        assert r.data["status"] == "OPEN"
        assert Decimal(r.data["realized_pnl_usd"]) == Decimal("30")
        assert Decimal(r.data["open_quantity"]) == Decimal("1")

    def test_cierre_total_cierra_la_posicion(self, authenticated_client, btc):
        pid = abrir(authenticated_client, quantity=1, price=100).data["id"]
        r = cerrar(authenticated_client, pid, quantity=1, price=90)
        assert r.data["status"] == "CLOSED"
        assert r.data["closed_at"] is not None
        assert Decimal(r.data["realized_pnl_usd"]) == Decimal("-10")

    def test_una_corta_gana_cuando_el_precio_baja(self, authenticated_client, btc):
        pid = abrir(authenticated_client, direction="SHORT", quantity=2, price=100).data["id"]
        r = cerrar(authenticated_client, pid, quantity=2, price=80)
        assert Decimal(r.data["realized_pnl_usd"]) == Decimal("40")

    def test_no_se_puede_cerrar_mas_de_lo_abierto(self, authenticated_client, btc):
        pid = abrir(authenticated_client, quantity=1, price=100).data["id"]
        r = cerrar(authenticated_client, pid, quantity=2, price=100)
        assert r.status_code == 400
        assert Position.objects.get(pk=pid).status == "OPEN"

    def test_no_se_puede_ampliar_una_posicion_cerrada(self, authenticated_client, btc):
        pid = abrir(authenticated_client, quantity=1, price=100).data["id"]
        cerrar(authenticated_client, pid, quantity=1, price=110)
        assert ampliar(authenticated_client, pid, quantity=1, price=100).status_code == 400

    def test_activo_inexistente_se_rechaza(self, authenticated_client, btc):
        assert abrir(authenticated_client, symbol="NOPE").status_code == 400

    def test_el_listado_separa_abiertas_y_cerradas(self, authenticated_client, btc):
        abierta = abrir(authenticated_client).data["id"]
        cerrada = abrir(authenticated_client, direction="SHORT").data["id"]
        cerrar(authenticated_client, cerrada, quantity=1, price=100)
        r = authenticated_client.get("/api/portfolio/positions/")
        assert r.status_code == 200
        assert [p["id"] for p in r.data["open_positions"]] == [abierta]
        assert [p["id"] for p in r.data["closed_positions"]] == [cerrada]
        assert r.data["open_long_count"] == 1


# ══════════════════════════════════════════════════════════════════
# 2. Alertas de precio
# ══════════════════════════════════════════════════════════════════

def crear_alerta(client, condition="ABOVE", threshold=120, symbol="BTC"):
    return client.post(
        "/api/alerts/",
        {"asset_symbol": symbol, "condition": condition, "threshold_price": threshold},
        format="json",
    )


class TestCicloDeAlertas:

    def test_crear_alerta(self, authenticated_client, btc):
        r = crear_alerta(authenticated_client)
        assert r.status_code == 201
        assert r.data["is_active"] is True
        assert r.data["is_triggered"] is False

    def test_alerta_sobre_activo_inexistente_se_rechaza(self, authenticated_client, btc):
        assert crear_alerta(authenticated_client, symbol="NOPE").status_code == 400

    def test_la_evaluacion_dispara_la_alerta_una_sola_vez(self, authenticated_client, btc):
        aid = crear_alerta(authenticated_client, "ABOVE", 120).data["id"]
        btc.current_price = Decimal("130")
        btc.save(update_fields=["current_price"])

        primera = CheckAlertsUseCase().execute()
        segunda = CheckAlertsUseCase().execute()

        assert [a.id for a in primera] == [aid]
        assert segunda == []
        alerta = PriceAlert.objects.get(pk=aid)
        assert alerta.is_triggered and not alerta.is_active
        assert alerta.triggered_at is not None

    def test_no_se_dispara_si_no_se_cumple_la_condicion(self, authenticated_client, btc):
        crear_alerta(authenticated_client, "BELOW", 50)
        assert CheckAlertsUseCase().execute() == []

    def test_avisa_por_correo_si_el_usuario_lo_permite(self, authenticated_client, test_user, btc):
        test_user.is_email_verified = True
        test_user.notify_price_alerts = True
        test_user.save(update_fields=["is_email_verified", "notify_price_alerts"])
        crear_alerta(authenticated_client, "BELOW", 150)
        mail.outbox.clear()
        CheckAlertsUseCase().execute()
        assert len(mail.outbox) == 1
        assert test_user.email in mail.outbox[0].to

    def test_no_avisa_si_el_usuario_desactivo_las_notificaciones(self, authenticated_client, test_user, btc):
        test_user.is_email_verified = True
        test_user.notify_price_alerts = False
        test_user.save(update_fields=["is_email_verified", "notify_price_alerts"])
        crear_alerta(authenticated_client, "BELOW", 150)
        mail.outbox.clear()
        CheckAlertsUseCase().execute()
        assert len(mail.outbox) == 0

    def test_activar_desactivar_y_eliminar(self, authenticated_client, btc):
        aid = crear_alerta(authenticated_client).data["id"]
        r = authenticated_client.patch(f"/api/alerts/{aid}/toggle/")
        assert r.status_code == 200 and r.data["is_active"] is False
        assert authenticated_client.delete(f"/api/alerts/{aid}/").status_code == 204
        assert authenticated_client.get("/api/alerts/").data == []


# ══════════════════════════════════════════════════════════════════
# 3. Favoritos
# ══════════════════════════════════════════════════════════════════

class TestFavoritos:

    def test_anadir_listar_y_quitar(self, authenticated_client, btc):
        assert authenticated_client.post("/api/watchlist/", {"symbol": "btc"}, format="json").status_code == 201
        lista = authenticated_client.get("/api/watchlist/").data
        assert [f["symbol"] for f in lista] == ["BTC"]
        assert authenticated_client.delete("/api/watchlist/BTC/").status_code == 204
        assert authenticated_client.get("/api/watchlist/").data == []

    def test_anadir_dos_veces_no_duplica(self, authenticated_client, btc):
        authenticated_client.post("/api/watchlist/", {"symbol": "BTC"}, format="json")
        r = authenticated_client.post("/api/watchlist/", {"symbol": "BTC"}, format="json")
        assert r.status_code == 200
        assert len(authenticated_client.get("/api/watchlist/").data) == 1

    def test_activo_inexistente_devuelve_404(self, authenticated_client, btc):
        assert authenticated_client.post("/api/watchlist/", {"symbol": "NOPE"}, format="json").status_code == 404


# ══════════════════════════════════════════════════════════════════
# 4. Seguridad
# ══════════════════════════════════════════════════════════════════

ENDPOINTS_PROTEGIDOS = [
    ("get", "/api/auth/me/"),
    ("get", "/api/portfolio/"),
    ("get", "/api/portfolio/positions/"),
    ("get", "/api/portfolio/trades/"),
    ("get", "/api/alerts/"),
    ("get", "/api/watchlist/"),
    ("post", "/api/analysis/signals/"),
    ("post", "/api/analysis/backtest/"),
]

ENDPOINTS_ADMIN = [
    ("get", "/api/admin/users/"),
    ("post", "/api/admin/market/sync/"),
    ("patch", "/api/admin/users/1/"),
]


class TestAutenticacionObligatoria:

    @pytest.mark.parametrize("metodo,url", ENDPOINTS_PROTEGIDOS)
    def test_sin_token_responde_401(self, api_client, db, metodo, url):
        assert getattr(api_client, metodo)(url).status_code == 401

    @pytest.mark.parametrize("metodo,url", ENDPOINTS_PROTEGIDOS)
    def test_token_manipulado_responde_401(self, api_client, test_user, metodo, url):
        token = str(RefreshToken.for_user(test_user).access_token)
        cabecera, carga, firma = token.split(".")
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {cabecera}.{carga}.{firma[::-1]}")
        assert getattr(api_client, metodo)(url).status_code == 401

    def test_token_caducado_responde_401(self, api_client, test_user):
        token = AccessToken.for_user(test_user)
        token.set_exp(lifetime=-timedelta(seconds=1))
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        assert api_client.get("/api/auth/me/").status_code == 401

    def test_el_token_de_refresco_no_sirve_como_token_de_acceso(self, api_client, test_user):
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(test_user)}")
        assert api_client.get("/api/auth/me/").status_code == 401


class TestPermisosDeAdministracion:

    @pytest.mark.parametrize("metodo,url", ENDPOINTS_ADMIN)
    def test_un_usuario_normal_recibe_403(self, authenticated_client, metodo, url):
        assert getattr(authenticated_client, metodo)(url, {}, format="json").status_code == 403


class TestAislamientoEntreUsuarios:
    """Un usuario no puede leer ni modificar recursos de otro (IDOR)."""

    def test_no_puede_cerrar_ni_ampliar_la_posicion_de_otro(self, authenticated_client, other_client, btc):
        pid = abrir(other_client, quantity=1, price=100).data["id"]
        assert cerrar(authenticated_client, pid, quantity=1, price=500).status_code == 400
        assert ampliar(authenticated_client, pid, quantity=5, price=1).status_code == 400
        pos = Position.objects.get(pk=pid)
        assert pos.status == "OPEN" and pos.open_quantity == Decimal("1")

    def test_no_puede_borrar_ni_modificar_la_posicion_de_otro(self, authenticated_client, other_client, btc):
        pid = abrir(other_client).data["id"]
        assert authenticated_client.delete(f"/api/portfolio/positions/{pid}/").status_code == 404
        r = authenticated_client.patch(f"/api/portfolio/positions/{pid}/", {"label": "x"}, format="json")
        assert r.status_code == 404
        assert Position.objects.filter(pk=pid).exists()

    def test_no_puede_desactivar_ni_borrar_la_alerta_de_otro(self, authenticated_client, other_client, btc):
        aid = crear_alerta(other_client).data["id"]
        assert authenticated_client.patch(f"/api/alerts/{aid}/toggle/").status_code == 404
        assert authenticated_client.delete(f"/api/alerts/{aid}/").status_code == 404
        assert PriceAlert.objects.get(pk=aid).is_active is True

    def test_no_puede_borrar_la_operacion_de_otro(self, authenticated_client, other_client, btc):
        r = other_client.post(
            "/api/portfolio/trades/",
            {"asset_symbol": "BTC", "trade_type": "BUY", "quantity": 1, "price_usd": 100, "executed_at": FECHA},
            format="json",
        )
        assert r.status_code == 201
        assert authenticated_client.delete(f"/api/portfolio/trades/{r.data['id']}/").status_code == 404

    def test_los_listados_solo_muestran_datos_propios(self, authenticated_client, other_client, btc):
        abrir(other_client)
        crear_alerta(other_client)
        other_client.post("/api/watchlist/", {"symbol": "BTC"}, format="json")
        assert authenticated_client.get("/api/portfolio/positions/").data["open_positions"] == []
        assert authenticated_client.get("/api/alerts/").data == []
        assert authenticated_client.get("/api/watchlist/").data == []


class TestCicloDeVidaDeLasCredenciales:

    def test_tras_cerrar_sesion_el_refresco_queda_revocado(self, api_client, test_user):
        refresh = str(RefreshToken.for_user(test_user))
        assert api_client.post("/api/auth/logout/", {"refresh_token": refresh}, format="json").status_code == 200
        r = api_client.post("/api/auth/token/refresh/", {"refresh": refresh}, format="json")
        assert r.status_code == 401

    def test_el_refresco_rota_e_invalida_el_anterior(self, api_client, test_user):
        refresh = str(RefreshToken.for_user(test_user))
        primero = api_client.post("/api/auth/token/refresh/", {"refresh": refresh}, format="json")
        assert primero.status_code == 200 and "refresh" in primero.data
        segundo = api_client.post("/api/auth/token/refresh/", {"refresh": refresh}, format="json")
        assert segundo.status_code == 401

    def test_las_contrasenas_se_guardan_con_hash(self, test_user):
        assert test_user.password.startswith("pbkdf2_sha256$")
        assert "testpass123" not in test_user.password


class TestProteccionFrenteAAtaques:

    def test_el_login_se_limita_a_diez_intentos_por_minuto(self, api_client, test_user):
        codigos = [
            api_client.post("/api/auth/login/", {"email": "test@example.com", "password": "mala"}, format="json").status_code
            for _ in range(11)
        ]
        assert codigos[:10] == [401] * 10
        assert codigos[10] == 429

    def test_el_login_no_revela_si_la_cuenta_existe(self, api_client, test_user):
        existe = api_client.post("/api/auth/login/", {"email": "test@example.com", "password": "mala"}, format="json")
        no_existe = api_client.post("/api/auth/login/", {"email": "nadie@example.com", "password": "mala"}, format="json")
        assert existe.status_code == no_existe.status_code == 401
        assert existe.data == no_existe.data

    def test_la_recuperacion_de_contrasena_no_revela_si_la_cuenta_existe(self, api_client, test_user):
        existe = api_client.post("/api/auth/password-reset/", {"email": "test@example.com"}, format="json")
        no_existe = api_client.post("/api/auth/password-reset/", {"email": "nadie@example.com"}, format="json")
        assert existe.status_code == no_existe.status_code == 200
        assert existe.data == no_existe.data
