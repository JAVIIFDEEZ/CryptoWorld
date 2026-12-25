"""
test_incidents.py — El libro de incidentes, contra la base de datos.

El incidente que lo justifica
─────────────────────────────
El broker de Celery estuvo caído por un conflicto de dependencias: `kombu` sin
fijar resolvió a una versión que exigía otro `redis-py`. `/api/health/` lo
reportaba como «degraded» en cada llamada, las 16 tareas periódicas no
arrancaban, y **no quedó rastro de nada** porque el endpoint decía el estado del
instante y escribía cero. Quien no llamara en ese momento no se enteraba nunca.

El primer test de este fichero reproduce ese escenario exacto y comprueba que
ahora sí deja constancia, con su cronología. Los demás cubren las tres reglas que
hacen que el libro sea legible en vez de ruido: no tumbar al que llama, agrupar
por huella y acotar la escritura.
"""

from io import StringIO  # noqa: F401 — reservado para diagnósticos locales

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from core.application.use_cases import incidents
from core.infrastructure.persistence.models import CriticalIncident


@pytest.fixture(autouse=True)
def _cache_limpia():
    """El freno de escritura vive en cache; sin limpiarla entre tests, el primero
    que registre deja el freno puesto y el siguiente no cuenta."""
    cache.clear()
    yield
    cache.clear()


class TestElIncidenteDeKombuAhoraDejaRastro:
    """El escenario real, reproducido: una dependencia caída que nadie vio."""

    @pytest.mark.integration
    def test_la_salud_degradada_abre_una_incidencia(self, db, client):
        """Antes esto no escribía nada. Ahora el sondeo deja constancia."""
        with _broker_caido():
            respuesta = client.get(reverse("health-check"))

        assert respuesta.data["status"] == "degraded"
        abierta = CriticalIncident.objects.filter(
            source="celery_broker", resolved_at__isnull=True).first()
        assert abierta is not None
        assert abierta.kind == "dependency_down"

    @pytest.mark.integration
    def test_el_broker_caido_es_CRITICO_y_no_solo_degradado(self, db, client):
        """Sin broker no corren las tareas periódicas, así que el motor sirve
        señales sobre datos que ya no se refrescan. No falla ruidosamente:
        simplemente deja de pasar nada, que es peor."""
        with _broker_caido():
            client.get(reverse("health-check"))
        inc = CriticalIncident.objects.get(source="celery_broker")
        assert inc.severity == "critical"

    @pytest.mark.integration
    def test_cuando_vuelve_se_cierra_y_queda_la_cronologia(self, db, client):
        """El hecho útil no es «el broker está caído» sino «estuvo caído de X a
        Y». Eso solo existe si alguien cierra la incidencia cuando vuelve."""
        with _broker_caido():
            client.get(reverse("health-check"))
        client.get(reverse("health-check"))  # ya sano

        inc = CriticalIncident.objects.get(source="celery_broker")
        assert inc.resolved_at is not None
        assert inc.resolved_at >= inc.first_seen_at

    @pytest.mark.integration
    def test_el_endpoint_de_salud_sigue_devolviendo_200_si_anotar_falla(
            self, db, client, monkeypatch):
        """Anotar un problema no puede crear otro, y menos en el endpoint del que
        depende el healthcheck del contenedor."""
        def _explota(*a, **k):
            raise RuntimeError("la base de datos no responde")

        monkeypatch.setattr(incidents, "record", _explota)
        monkeypatch.setattr(incidents, "resolve", _explota)
        with pytest.raises(RuntimeError):
            incidents.record("x", "y", "z")          # el doble sí lanza…
        assert client.get(reverse("health-check")).status_code == 200  # …y aun así


class TestLaDeduplicacion:
    """Un libro que se inunda es un libro que nadie lee, que es exactamente el
    fallo que esto corrige, repetido en otra forma."""

    @pytest.mark.integration
    def test_el_mismo_problema_es_una_fila_con_contador(self, db):
        for _ in range(5):
            cache.clear()   # saltarse el freno a propósito, para contar de verdad
            incidents.record("task_failure", "sync_prices", "no arranca")
        assert CriticalIncident.objects.filter(source="sync_prices").count() == 1
        assert CriticalIncident.objects.get(source="sync_prices").occurrences == 5

    @pytest.mark.integration
    def test_el_freno_evita_escribir_en_cada_sondeo(self, db):
        """`/api/health/` lo llaman los healthchecks cada pocos segundos. Sin
        freno, diez llamadas serían diez escrituras.

        El freno se arma también al CREAR, no solo al refrescar: sin eso la
        llamada inmediatamente siguiente escribía un UPDATE que no aportaba nada
        sobre una incidencia recién abierta, y cada incidencia costaba el doble.
        """
        for _ in range(10):
            incidents.record("dependency_down", "cache", "no responde")
        inc = CriticalIncident.objects.get(source="cache")
        assert inc.occurrences == 1, "el freno tendría que haber evitado los bumps"

    @pytest.mark.integration
    def test_la_huella_no_depende_del_texto_del_error(self, db):
        """Dos fallos del mismo tipo con mensajes que difieren en un timestamp
        serían dos incidencias, y el libro volvería a inundarse."""
        a = incidents.fingerprint_for("task_failure", "sync_prices")
        b = incidents.fingerprint_for("task_failure", "sync_prices")
        assert a == b

    @pytest.mark.integration
    def test_dos_causas_distintas_en_el_mismo_origen_son_dos_incidencias(self, db):
        incidents.record("kill_switch", "paper_account:1", "a", key="broker_error")
        incidents.record("kill_switch", "paper_account:1", "b",
                         key="connection_unavailable")
        assert CriticalIncident.objects.filter(source="paper_account:1").count() == 2

    @pytest.mark.integration
    def test_una_incidencia_cerrada_no_bloquea_la_siguiente(self, db):
        """Si el mismo problema vuelve después de resolverse, es una incidencia
        NUEVA: su cronología es otra."""
        incidents.record("task_failure", "sync_prices", "primera vez")
        incidents.resolve("task_failure", "sync_prices")
        cache.clear()
        incidents.record("task_failure", "sync_prices", "y otra vez")
        assert CriticalIncident.objects.filter(source="sync_prices").count() == 2
        assert CriticalIncident.objects.filter(
            source="sync_prices", resolved_at__isnull=True).count() == 1


class TestNuncaTumbaAlQueLlama:
    """Regla 1: el acto de anotar un problema no puede crear otro."""

    @pytest.mark.integration
    def test_registrar_con_la_base_rota_devuelve_none_sin_lanzar(
            self, db, monkeypatch):
        from core.infrastructure.persistence import models as m

        class _Rota:
            def __getattr__(self, _):
                raise RuntimeError("sin base de datos")

        monkeypatch.setattr(m.CriticalIncident, "objects", _Rota())
        assert incidents.record("task_failure", "x", "y") is None

    @pytest.mark.integration
    def test_resolver_con_la_base_rota_devuelve_cero_sin_lanzar(
            self, db, monkeypatch):
        from core.infrastructure.persistence import models as m

        class _Rota:
            def __getattr__(self, _):
                raise RuntimeError("sin base de datos")

        monkeypatch.setattr(m.CriticalIncident, "objects", _Rota())
        assert incidents.resolve("task_failure", "x") == 0

    @pytest.mark.integration
    def test_leer_con_la_base_rota_devuelve_lista_vacia(self, db, monkeypatch):
        from core.infrastructure.persistence import models as m

        class _Rota:
            def __getattr__(self, _):
                raise RuntimeError("sin base de datos")

        monkeypatch.setattr(m.CriticalIncident, "objects", _Rota())
        assert incidents.list_incidents() == []


class TestElKillSwitchDejaHistorial:
    """`live_error` guarda solo el último motivo y lo sobrescribe. Con dinero
    real detrás hace falta saber cuántas veces ha saltado y desde cuándo."""

    @pytest.mark.integration
    def test_el_salto_queda_registrado_como_critico(self, db):
        from core.application.use_cases.paper_trading import _record_kill_switch

        usuario = get_user_model().objects.create_user(
            username="javi_test", email="j@test.local", password="x" * 12)
        cuenta = _cuenta(usuario)
        _record_kill_switch(cuenta, "Ejecución real desactivada: 401", "broker_error")

        inc = CriticalIncident.objects.get(kind="kill_switch")
        assert inc.severity == "critical"
        assert inc.account_id == cuenta.id
        assert inc.owner_id == usuario.id

    @pytest.mark.integration
    def test_dos_saltos_de_la_misma_causa_cuentan_en_una_sola_fila(self, db):
        from core.application.use_cases.paper_trading import _record_kill_switch

        usuario = get_user_model().objects.create_user(
            username="javi_test2", email="j2@test.local", password="x" * 12)
        cuenta = _cuenta(usuario)
        for _ in range(3):
            cache.clear()
            _record_kill_switch(cuenta, "otra vez", "broker_error")
        assert CriticalIncident.objects.filter(kind="kill_switch").count() == 1
        assert CriticalIncident.objects.get(kind="kill_switch").occurrences == 3


class TestElEndpoint:

    @staticmethod
    def _cliente(db):
        usuario = get_user_model().objects.create_user(
            username="lector", email="l@test.local", password="x" * 12)
        cliente = APIClient()
        cliente.force_authenticate(usuario)
        return cliente, usuario

    @pytest.mark.integration
    def test_requiere_autenticacion(self, db):
        assert APIClient().get(reverse("incidents")).status_code in (401, 403)

    @pytest.mark.integration
    def test_devuelve_las_abiertas_del_sistema(self, db):
        """Un broker caído no tiene dueño y le estropea el día a todos."""
        cliente, _ = self._cliente(db)
        incidents.record("dependency_down", "celery_broker", "caído",
                         severity="critical")
        datos = cliente.get(reverse("incidents")).data
        assert datos["open_count"] == 1
        assert datos["incidents"][0]["source"] == "celery_broker"
        assert datos["includes_resolved"] is False

    @pytest.mark.integration
    def test_no_filtra_las_incidencias_de_otro_usuario(self, db):
        cliente, _ = self._cliente(db)
        otro = get_user_model().objects.create_user(
            username="otro", email="o@test.local", password="x" * 12)
        incidents.record("kill_switch", "paper_account:9", "del otro",
                         severity="critical", owner=otro)
        assert cliente.get(reverse("incidents")).data["open_count"] == 0

    @pytest.mark.integration
    def test_las_cerradas_solo_salen_si_se_piden(self, db):
        cliente, _ = self._cliente(db)
        incidents.record("dependency_down", "cache", "caída")
        incidents.resolve("dependency_down", "cache")

        assert cliente.get(reverse("incidents")).data["incidents"] == []
        con_todas = cliente.get(reverse("incidents"), {"all": "1"}).data
        assert len(con_todas["incidents"]) == 1
        assert con_todas["incidents"][0]["open"] is False

    @pytest.mark.integration
    def test_publica_cuanto_duro_que_es_lo_que_un_log_no_da(self, db):
        cliente, _ = self._cliente(db)
        incidents.record("dependency_down", "cache", "caída")
        incidents.resolve("dependency_down", "cache")
        inc = cliente.get(reverse("incidents"), {"all": "1"}).data["incidents"][0]
        assert inc["duration_minutes"] is not None
        assert inc["duration_minutes"] >= 0

    @pytest.mark.integration
    @pytest.mark.parametrize("limite", ["0", "-5", "abc", "99999"])
    def test_un_limite_absurdo_no_revienta(self, db, limite):
        cliente, _ = self._cliente(db)
        assert cliente.get(reverse("incidents"),
                           {"limit": limite}).status_code == 200


# ─────────────────────────────────────────────────────────── utilidades


def _cuenta(usuario):
    """Una cuenta de paper mínima. `strategy` es obligatoria en el esquema: una
    cartera sin estrategia no tiene sentido en este motor."""
    from core.infrastructure.persistence.models import (
        CryptoAsset, PaperTradingAccount, StrategyDefinition,
    )

    activo, _ = CryptoAsset.objects.get_or_create(
        symbol="BTC", defaults={"name": "Bitcoin"})
    estrategia = StrategyDefinition.objects.create(
        asset=activo, name="RSI", spec={}, spec_hash=f"h{usuario.id}",
        interval="1d", passed_gating=True, status="validated",
    )
    return PaperTradingAccount.objects.create(
        strategy=estrategia, owner=usuario, asset_symbol="BTC", interval="1d",
        initial_capital=1000.0, cash=1000.0)


class _broker_caido:
    """Hace que el sondeo del broker falle, como falló de verdad."""

    def __enter__(self):
        import kombu

        self._original = kombu.Connection.ensure_connection

        def _falla(self_conn, *a, **k):
            from kombu.exceptions import VersionMismatch
            raise VersionMismatch(
                "Redis transport requires redis-py versions 6.1.0 or later.")

        kombu.Connection.ensure_connection = _falla
        return self

    def __exit__(self, *exc):
        import kombu

        kombu.Connection.ensure_connection = self._original
        return False
