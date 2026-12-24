"""
capacity_views.py — Alfa ajustada por capacidad de una estrategia guardada.

Vive fuera de `views.py` a propósito: ese fichero pasa de 3.900 líneas y 120
vistas, y cada funcionalidad nueva que entra allí lo hace más difícil de partir.
Las vistas nuevas nacen en su propio módulo por contexto.
"""

from django.core.cache import cache
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView


class StrategyCapacityAlphaView(APIView):
    """
    GET /api/strategies/<id>/capacity-alpha/ — Alfa de la estrategia contra los
    factores de cripto, neta del impacto de ejecución a cada patrimonio, y el
    techo por encima del cual deja de haber alfa (con su versión prudente, del
    extremo inferior del intervalo al 95 %).

    Re-ejecuta la estrategia y construye los factores sobre el almacén: tarda
    unos segundos, así que se guarda en caché por estrategia y versión del spec.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 6 * 3600  # los factores son semanales; seis horas no envejecen nada

    def get(self, request, strategy_id: int):
        from core.application.use_cases.capacity_alpha import CapacityAlphaUseCase
        from core.infrastructure.persistence.models import StrategyDefinition

        spec_hash = (StrategyDefinition.objects.filter(id=strategy_id)
                     .values_list("spec_hash", flat=True).first())
        if spec_hash is None:
            return Response({"error": "Estrategia no encontrada."},
                            status=status.HTTP_404_NOT_FOUND)

        cache_key = f"capacity_alpha:{strategy_id}:{spec_hash}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = CapacityAlphaUseCase().execute(strategy_id)
        # Solo se guarda lo que llegó a medirse: un «no hay datos» de hoy puede
        # dejar de serlo cuando el almacén se llene.
        if result.get("available"):
            cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)
