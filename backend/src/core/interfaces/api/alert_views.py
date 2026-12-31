"""
alert_views.py — Lo que el usuario vigila: alertas, alertas cuánticas y listas.

Agrupa los avisos que el usuario configura para que el sistema le avise: alertas
de precio —crear, consultar, borrar, activar y desactivar—, alertas cuantitativas
con su historial de disparos, y la lista de activos vigilados.

Por qué separado de la cartera
──────────────────────────────
En `views.py` estas vistas estaban entrelazadas con las de cartera y posiciones, en
un orden que no responde a ningún criterio más que la secuencia en que se fueron
añadiendo. Se separan porque son dos cosas distintas: en `portfolio_views.py` vive
lo que el usuario POSEE, y aquí lo que VIGILA.

La diferencia no es nominal. Cerrar una posición mueve dinero; que salte una alerta
solo manda un aviso. Confundir las dos en un mismo módulo invita a tratarlas con el
mismo cuidado, y una de las dos merece bastante más.

Cómo se movió
─────────────
Verbatim. Al no ser un bloque contiguo, cada clase se extrajo por su propio rango
del AST; se pierden los comentarios de sección que había entre ellas —cosméticos, y
renacen como la estructura de este módulo—, pero no se tocó una línea de lógica, y
el verificador comprueba que cada clase sale byte a byte idéntica.
"""


from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from core.interfaces.api.serializers import (
    CreateAlertSerializer,
    AlertOutputSerializer,
    WatchlistItemSerializer,
    WatchlistAddSerializer,
)
from core.infrastructure.persistence.models import UserWatchlist as UserWatchlistModel
from core.infrastructure.persistence.models import CryptoAsset as CryptoAssetModel
from core.application.use_cases.manage_alerts import (
    CreateAlertUseCase,
    ListAlertsUseCase,
    DeleteAlertUseCase,
    ToggleAlertUseCase,
)
from core.application.dto.alerts_dto import CreateAlertInputDTO


class AlertListView(APIView):
    """
    GET  /api/alerts/  — Listar todas las alertas del usuario.
    POST /api/alerts/  — Crear nueva alerta de precio.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        active_only = request.query_params.get("active_only", "false").lower() == "true"
        alerts = ListAlertsUseCase().execute(request.user, active_only=active_only)
        return Response(
            AlertOutputSerializer([vars(a) for a in alerts], many=True).data,
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = CreateAlertSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            alert = CreateAlertUseCase().execute(
                user=request.user,
                dto=CreateAlertInputDTO(
                    asset_symbol=v["asset_symbol"],
                    condition=v["condition"],
                    threshold_price=float(v["threshold_price"]),
                    notes=v.get("notes", ""),
                ),
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            AlertOutputSerializer(vars(alert)).data,
            status=status.HTTP_201_CREATED,
        )


class AlertDetailView(APIView):
    """
    DELETE /api/alerts/<alert_id>/  — Eliminar una alerta.
    PATCH  /api/alerts/<alert_id>/toggle/  — Activar/desactivar.
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request, alert_id: int):
        try:
            DeleteAlertUseCase().execute(user=request.user, alert_id=alert_id)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


class AlertToggleView(APIView):
    """
    PATCH /api/alerts/<alert_id>/toggle/ — Activar/desactivar una alerta.
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, alert_id: int):
        try:
            alert = ToggleAlertUseCase().execute(user=request.user, alert_id=alert_id)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            AlertOutputSerializer(vars(alert)).data,
            status=status.HTTP_200_OK,
        )


class WatchlistView(APIView):
    """
    GET  /api/watchlist/  — Listar los activos en la watchlist del usuario.
    POST /api/watchlist/  — Añadir un activo a la watchlist del usuario.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        entries = (
            UserWatchlistModel.objects
            .filter(user=request.user)
            .select_related("asset")
            .order_by("-added_at")
        )
        data = [
            {
                "symbol": e.asset.symbol,
                "name": e.asset.name,
                "logo_url": e.asset.logo_url,
                "current_price": str(e.asset.current_price) if e.asset.current_price is not None else "0",
                "price_change_24h": str(e.asset.price_change_24h) if e.asset.price_change_24h is not None else "0",
                "is_bullish_24h": float(e.asset.price_change_24h or 0) >= 0,
                "added_at": e.added_at.isoformat(),
            }
            for e in entries
        ]
        return Response(
            WatchlistItemSerializer(data, many=True).data,
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = WatchlistAddSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        symbol = serializer.validated_data["symbol"].upper()
        try:
            asset = CryptoAssetModel.objects.get(symbol=symbol)
        except CryptoAssetModel.DoesNotExist:
            return Response({"error": f"Activo '{symbol}' no encontrado."}, status=status.HTTP_404_NOT_FOUND)

        _, created = UserWatchlistModel.objects.get_or_create(
            user=request.user,
            asset=asset,
        )
        if not created:
            return Response({"detail": "El activo ya está en la watchlist."}, status=status.HTTP_200_OK)

        return Response({"detail": f"{symbol} añadido a la watchlist."}, status=status.HTTP_201_CREATED)


class WatchlistItemView(APIView):
    """
    DELETE /api/watchlist/<symbol>/  — Eliminar un activo de la watchlist del usuario.
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request, symbol: str):
        deleted, _ = UserWatchlistModel.objects.filter(
            user=request.user,
            asset__symbol=symbol.upper(),
        ).delete()
        if not deleted:
            return Response({"error": "El activo no está en la watchlist."}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


class QuantAlertListView(APIView):
    """
    GET  /api/quant-alerts/          — Lista las alertas cuantitativas del usuario.
    GET  /api/quant-alerts/?catalog=1 — Incluye el catálogo de métricas.
    POST /api/quant-alerts/          — Crea una alerta cuantitativa.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.manage_quant_alerts import (
            ListQuantAlertsUseCase, metric_catalog,
        )
        payload = {"alerts": ListQuantAlertsUseCase().execute(request.user)}
        if request.query_params.get("catalog"):
            payload["metrics"] = metric_catalog()
        return Response(payload, status=status.HTTP_200_OK)

    def post(self, request):
        from core.application.use_cases.manage_quant_alerts import CreateQuantAlertUseCase
        try:
            alert = CreateQuantAlertUseCase().execute(request.user, request.data)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(alert, status=status.HTTP_201_CREATED)


class QuantAlertDetailView(APIView):
    """
    PATCH  /api/quant-alerts/<id>/ — Actualiza (o activa/desactiva) una alerta.
    DELETE /api/quant-alerts/<id>/ — Elimina una alerta.
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, alert_id: int):
        from core.application.use_cases.manage_quant_alerts import UpdateQuantAlertUseCase
        try:
            alert = UpdateQuantAlertUseCase().execute(request.user, alert_id, request.data)
        except ValueError as exc:
            code = status.HTTP_404_NOT_FOUND if "no encontrada" in str(exc) else status.HTTP_400_BAD_REQUEST
            return Response({"error": str(exc)}, status=code)
        return Response(alert, status=status.HTTP_200_OK)

    def delete(self, request, alert_id: int):
        from core.application.use_cases.manage_quant_alerts import DeleteQuantAlertUseCase
        try:
            DeleteQuantAlertUseCase().execute(request.user, alert_id)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


class QuantAlertFiringsView(APIView):
    """GET /api/quant-alerts/firings/ — Últimos disparos (feed del panel)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.manage_quant_alerts import ListQuantFiringsUseCase
        try:
            limit = int(request.query_params.get("limit", 30))
        except (TypeError, ValueError):
            limit = 30
        mark_seen = request.query_params.get("mark_seen", "false").lower() == "true"
        rows = ListQuantFiringsUseCase().execute(request.user, limit=limit, mark_seen=mark_seen)
        return Response({"firings": rows}, status=status.HTTP_200_OK)
