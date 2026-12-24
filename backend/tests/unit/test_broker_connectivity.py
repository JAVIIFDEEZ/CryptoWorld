"""
test_broker_connectivity.py — El broker tiene que CONECTAR, no solo instalarse.

Por qué existe este fichero
───────────────────────────
Una instalación limpia de `requirements.txt` dejó el proyecto con `kombu 5.7.0`
junto al `redis==5.0.8` fijado. `pip` no se quejó: la incompatibilidad solo
aparece al conectar, porque el transporte de Redis de kombu comprueba la versión
de `redis-py` en tiempo de ejecución y lanza `VersionMismatch`.

El efecto era total y silencioso: el broker de Celery no conectaba, las 16 tareas
periódicas no arrancaban y `/api/health/` devolvía «degraded». Nada de eso se veía
en la instalación, que es la peor forma de romperse — y sin fichero de bloqueo, un
pin suelto en una dependencia transitiva es una bomba con fecha de activación, no
un riesgo teórico: la fecha ya llegó una vez.

Estos tests son baratos y cubren justo el hueco que dejaron los demás: el resto de
la suite usa `CELERY_TASK_ALWAYS_EAGER` o parchea las tareas, así que **ninguno
abría una conexión real al broker**. Por eso 2.298 tests pasaban con el broker
muerto.
"""

import re
from pathlib import Path

import pytest


REQUIREMENTS = Path(__file__).resolve().parents[2] / "requirements.txt"


def _pinned(package: str) -> str | None:
    """La versión fijada de un paquete en requirements.txt, si la hay."""
    patron = re.compile(rf"^{re.escape(package)}==([0-9][^\s#]*)", re.MULTILINE)
    encontrado = patron.search(REQUIREMENTS.read_text(encoding="utf-8"))
    return encontrado.group(1) if encontrado else None


class TestLasVersionesSeFijanJuntas:
    """kombu y redis-py van acopladas y tienen que viajar fijadas las dos."""

    @pytest.mark.unit
    def test_kombu_esta_fijado(self):
        """Dejarlo suelto fue exactamente el fallo: celery 5.4.0 admite un rango y
        la resolución elige la más nueva, que puede exigir otro redis-py."""
        assert _pinned("kombu") is not None, (
            "kombu tiene que ir fijado en requirements.txt: sin fichero de bloqueo, "
            "un rango abierto en una dependencia transitiva rompe en ejecución y no "
            "en la instalación.")

    @pytest.mark.unit
    def test_redis_esta_fijado(self):
        assert _pinned("redis") is not None

    @pytest.mark.unit
    def test_la_version_instalada_es_la_fijada(self):
        """Si alguien instala sin respetar los pines, este test lo dice antes de que
        lo diga el broker en producción."""
        import kombu
        import redis

        for modulo, nombre in ((kombu, "kombu"), (redis, "redis")):
            fijada = _pinned(nombre)
            if fijada is not None:
                assert modulo.__version__ == fijada, (
                    f"{nombre} instalado {modulo.__version__} pero fijado {fijada}")


class TestElTransporteDeRedisEsCompatible:
    """La comprobación que `pip` no hace: que kombu acepte este redis-py.

    Dos intentos anteriores NO servían, y se comprobó reinstalando la versión rota
    en vez de suponerlo:

    · Leer el mínimo de redis-py que declara `kombu.transport.redis` se SALTABA en
      las dos versiones, la rota y la buena, porque ninguna lo expone con ese
      nombre.
    · Resolver el transporte (`Connection.transport`) PASABA con la versión rota:
      `VersionMismatch` no salta al construir el transporte, sino al conectar.

    Un test de regresión que no atrapa la regresión es peor que ninguno, porque da
    por cubierto un hueco que sigue abierto. Lo que sí la atrapa es intentar
    conectar de verdad y distinguir el fallo de dependencia del de entorno.
    """

    @pytest.mark.unit
    def test_conectar_al_broker_no_falla_por_incompatibilidad_de_versiones(self):
        """Intenta la conexión real y separa los dos motivos de fallo.

        Que Redis no esté levantado es un problema del entorno y se salta. Que
        kombu rechace la versión de `redis-py` es un fallo de dependencias que
        viaja al despliegue, y ese se declara siempre.
        """
        from django.conf import settings
        from kombu import Connection
        from kombu.exceptions import VersionMismatch

        url = settings.CELERY_BROKER_URL
        try:
            with Connection(url, connect_timeout=2) as conexion:
                conexion.ensure_connection(max_retries=0)
        except VersionMismatch as exc:
            pytest.fail(
                f"kombu rechaza la versión instalada de redis-py: {exc}. El broker "
                f"no conectará en ningún entorno, las tareas periódicas no "
                f"arrancarán y /api/health/ quedará en «degraded» — y la "
                f"instalación de requirements.txt no dará ningún aviso.")
        except Exception as exc:  # noqa: BLE001 — distinguir entorno de dependencia
            pytest.skip(f"Redis no disponible en este entorno: "
                        f"{type(exc).__name__}: {str(exc)[:80]}")
