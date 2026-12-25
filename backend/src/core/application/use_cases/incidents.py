"""
incidents.py — Registrar lo que se rompe, con cuándo empezó y cuándo acabó.

El hueco que cierra
───────────────────
Este motor auditaba perfectamente lo que pasa DENTRO de una orden real
(`LiveOrderRecord` registra todo intento, con su motivo de fallo y un estado
`pending` que significa «resultado desconocido»). Lo que no registraba era lo que
se rompe fuera de una orden, y el hueco se midió de la peor manera: el broker de
Celery estuvo caído por un conflicto de dependencias, `/api/health/` lo decía en
cada llamada, las tareas periódicas no arrancaban, y **no quedó rastro**.

Las tres reglas que gobiernan este módulo
─────────────────────────────────────────
1. **Nunca tumbar al que llama.** Registrar una incidencia no puede ser la causa
   de un fallo. Si la base de datos no responde, `record` se traga el error y
   sigue: un libro de incidentes que rompe el camino principal es peor que no
   tenerlo. Esto NO es tragarse errores de negocio — es que el acto de anotar un
   problema no puede crear otro.
2. **Agrupar por huella.** Una tarea que falla cada 15 minutos son 96 filas al
   día, y un libro inundado es un libro que nadie lee — el mismo fallo que esto
   corrige, repetido en otra forma.
3. **Acotar la escritura.** `/api/health/` lo llaman los healthchecks del
   contenedor cada pocos segundos. Sin freno, cada llamada sería un UPDATE. El
   contador se refresca como mucho una vez por `BUMP_THROTTLE_SECONDS`.

La costura para un APM
──────────────────────
`_forward_to_apm` existe y no hace nada. No es un hueco por pereza: es el punto
único por el que un día entrará Sentry o similar, declarado ahora para que
integrarlo sea cambiar una función y no buscar los sitios donde se registran
incidencias. Se deja sin implementar porque no se puede verificar sin red, y
cablear a ciegas una dependencia externa en el camino de la ejecución real es
precisamente la clase de cosa que este módulo existe para evitar.
"""

from __future__ import annotations

import hashlib
import logging

logger = logging.getLogger(__name__)

# Cuántos segundos como mínimo entre dos refrescos del contador de una misma
# incidencia abierta. Acota la escritura sin perder la señal: lo que importa de
# una incidencia que sigue abierta es que sigue abierta, no cuántas veces se
# comprobó.
BUMP_THROTTLE_SECONDS = 60

# Tope del detalle guardado. Una traza entera no aporta sobre las primeras
# líneas y un campo sin tope es una vía de crecimiento sin control.
MAX_DETAIL = 4_000


def fingerprint_for(kind: str, source: str, key: str = "") -> str:
    """Huella estable de un problema, para agrupar sus apariciones.

    Se construye con la CLASE del problema y su origen, nunca con el texto del
    error: dos fallos del mismo tipo con mensajes que difieren en un timestamp o
    en un id serían dos incidencias distintas y el libro volvería a inundarse.
    Quien necesite distinguir dos problemas del mismo origen pasa `key`.
    """
    crudo = f"{kind}|{source}|{key}".encode("utf-8")
    return hashlib.sha256(crudo).hexdigest()[:40]


def record(kind: str, source: str, summary: str, *, severity: str = "degraded",
           detail: str = "", key: str = "", owner=None, account=None):
    """Anota una incidencia, o refresca la que ya estuviera abierta.

    Devuelve la incidencia, o `None` si no se pudo registrar — y en ese caso NO
    lanza: ver la regla 1 del encabezado.
    """
    try:
        from django.core.cache import cache
        from django.db.models import F
        from django.utils import timezone

        from core.infrastructure.persistence.models import CriticalIncident

        huella = fingerprint_for(kind, source, key)
        abierta = (CriticalIncident.objects
                   .filter(fingerprint=huella, resolved_at__isnull=True)
                   .order_by("-last_seen_at").first())

        if abierta is not None:
            # Ya está anotada. Refrescar el contador con freno, para que los
            # healthchecks del contenedor no escriban en cada sondeo.
            freno = f"incident_bump:{huella}"
            if cache.get(freno) is None:
                cache.set(freno, "1", BUMP_THROTTLE_SECONDS)
                CriticalIncident.objects.filter(pk=abierta.pk).update(
                    last_seen_at=timezone.now(),
                    occurrences=F("occurrences") + 1,
                )
            return abierta

        incidencia = CriticalIncident.objects.create(
            kind=kind, severity=severity, source=source, fingerprint=huella,
            summary=str(summary)[:300], detail=str(detail)[:MAX_DETAIL],
            owner=owner, account=account,
        )
        # Armar el freno al CREAR, no solo al refrescar. Sin esto, la llamada
        # inmediatamente siguiente encuentra el freno libre y escribe un UPDATE
        # que no aporta nada: la incidencia se acaba de abrir. Con healthchecks
        # cada pocos segundos, eso duplicaba la escritura de cada incidencia.
        cache.set(f"incident_bump:{huella}", "1", BUMP_THROTTLE_SECONDS)
        logger.error("incidencia [%s] %s: %s", severity, source, summary)
        _forward_to_apm(incidencia)
        return incidencia

    except Exception:  # noqa: BLE001 — regla 1: anotar no puede romper nada
        logger.exception("no se pudo registrar la incidencia %s/%s", kind, source)
        return None


def resolve(kind: str, source: str, *, key: str = "") -> int:
    """Cierra las incidencias abiertas con esta huella. Devuelve cuántas cerró.

    Cerrar es tan importante como abrir: sin esto el libro diría «el broker está
    caído» para siempre, y el hecho útil —«estuvo caído de 13:40 a 15:02»— no
    existiría. Una incidencia que nadie cierra es ruido con fecha.
    """
    try:
        from django.utils import timezone

        from core.infrastructure.persistence.models import CriticalIncident

        huella = fingerprint_for(kind, source, key)
        return CriticalIncident.objects.filter(
            fingerprint=huella, resolved_at__isnull=True
        ).update(resolved_at=timezone.now())
    except Exception:  # noqa: BLE001 — regla 1
        logger.exception("no se pudo resolver la incidencia %s/%s", kind, source)
        return 0


def list_incidents(limit: int = 50, owner=None,
                   include_resolved: bool = False) -> list[dict]:
    """Las incidencias, legibles.

    `owner` devuelve las suyas MÁS las del sistema, que no tienen dueño y le
    afectan igual: un broker caído no es de nadie y le estropea el día a todos.

    Por omisión solo las abiertas, porque la lista que se mira a diario es la de
    lo que sigue roto. Con `include_resolved` salen también las cerradas, que es
    como se lee la cronología —«estuvo caído de 13:40 a 15:02»—, que es el dato
    que un log de consola no da.
    """
    try:
        from django.db.models import Q

        from core.infrastructure.persistence.models import CriticalIncident

        qs = CriticalIncident.objects.all()
        if not include_resolved:
            qs = qs.filter(resolved_at__isnull=True)
        if owner is not None:
            qs = qs.filter(Q(owner=owner) | Q(owner__isnull=True))
        return [_as_dict(i) for i in qs[:limit]]
    except Exception:  # noqa: BLE001 — regla 1
        logger.exception("no se pudieron leer las incidencias")
        return []


def open_incidents(limit: int = 50, owner=None) -> list[dict]:
    """Atajo para la consulta habitual: solo lo que sigue roto."""
    return list_incidents(limit=limit, owner=owner, include_resolved=False)


def _as_dict(incidencia) -> dict:
    duracion = None
    fin = incidencia.resolved_at or incidencia.last_seen_at
    if incidencia.first_seen_at and fin:
        duracion = round((fin - incidencia.first_seen_at).total_seconds() / 60.0, 1)
    return {
        "id": incidencia.id,
        "kind": incidencia.kind,
        "severity": incidencia.severity,
        "source": incidencia.source,
        "summary": incidencia.summary,
        "detail": incidencia.detail or None,
        "first_seen_at": incidencia.first_seen_at,
        "last_seen_at": incidencia.last_seen_at,
        "resolved_at": incidencia.resolved_at,
        "occurrences": incidencia.occurrences,
        # El dato que un log no da: cuánto duró, no si pasa ahora.
        "duration_minutes": duracion,
        "open": incidencia.resolved_at is None,
    }


def _forward_to_apm(incidencia) -> None:
    """Punto único de salida hacia un APM externo. Hoy no hace nada.

    Está declarado para que integrar Sentry sea cambiar ESTA función y no buscar
    los sitios donde se registran incidencias. No se implementa a ciegas porque
    no se puede verificar sin red, y meter una llamada externa sin probar en el
    camino de la ejecución real es justo lo que este módulo existe para evitar.
    """
    return None
