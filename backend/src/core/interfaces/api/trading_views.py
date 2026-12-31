"""
trading_views.py — Ejecución real multi-exchange: conexiones, saldos y órdenes.

Es la superficie HTTP desde la que sale dinero de verdad: conectar un exchange
con claves API, consultar saldo, mandar una orden al mercado y cancelarla. Cinco
vistas, y las cinco cuentan.

Por qué está aislada
────────────────────
Hasta ahora vivía en medio de `views.py`, entre el generador de estrategias y la
ficha de un activo, sin nada que la distinguiera de un endpoint de lectura. Darle
su propio módulo no cambia su comportamiento, pero sí quién la encuentra: el
fichero que toca el capital no debería requerir buscar la línea 1.726 de cuatro
mil.

Las garantías que estas vistas apoyan —idempotencia por `client_order_id`,
registro de todo intento en `LiveOrderRecord`, el límite de pérdida diaria del
OMS y el kill switch— viven en la capa de aplicación, no aquí. Estas vistas solo
reciben HTTP y delegan; que sigan siendo así de finas es parte de lo que hace
auditable la ejecución.

Cómo se movió
─────────────
Verbatim, con el mismo procedimiento que `auth_views.py` y `onchain_views.py`:
rangos del AST, imports deducidos de los nombres que el bloque usa de verdad
—con sus alias—, y un verificador que comprueba que cada clase sale byte a byte
idéntica. Lo único que no es traslado literal es este docstring.
"""


from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle


class TradingConnectionsView(APIView):
    """
    GET  /api/trading/connections/ — Conexiones de exchange del usuario (sin
         credenciales: nunca se devuelven).
    POST /api/trading/connections/ — Conecta un exchange. Body: {"exchange",
         "api_key", "api_secret", "api_password"?, "is_testnet"?, "label"?}.
         Se verifica contra el exchange antes de guardarse (cifrada).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.broker_trading import ListConnectionsUseCase

        return Response(ListConnectionsUseCase().execute(owner=request.user), status=status.HTTP_200_OK)

    def post(self, request):
        from core.application.use_cases.broker_trading import ConnectExchangeUseCase

        result = ConnectExchangeUseCase().execute(
            owner=request.user,
            exchange=request.data.get("exchange", ""),
            api_key=request.data.get("api_key", ""),
            api_secret=request.data.get("api_secret", ""),
            api_password=request.data.get("api_password", ""),
            is_testnet=bool(request.data.get("is_testnet", True)),
            label=request.data.get("label", ""),
        )
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)


class TradingConnectionDetailView(APIView):
    """DELETE /api/trading/connections/<id>/ — Desconecta el exchange."""
    permission_classes = [IsAuthenticated]

    def delete(self, request, connection_id: int):
        from core.application.use_cases.broker_trading import RemoveConnectionUseCase

        result = RemoveConnectionUseCase().execute(owner=request.user, connection_id=connection_id)
        if result.get("error"):
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)


class TradingBalanceView(APIView):
    """GET /api/trading/connections/<id>/balance/ — Saldos de la conexión."""
    permission_classes = [IsAuthenticated]

    def get(self, request, connection_id: int):
        from core.application.use_cases.broker_trading import GetBrokerBalanceUseCase

        result = GetBrokerBalanceUseCase().execute(owner=request.user, connection_id=connection_id)
        if result.get("error"):
            code = status.HTTP_404_NOT_FOUND if "no encontrada" in result["error"] else status.HTTP_400_BAD_REQUEST
            return Response(result, status=code)
        return Response(result, status=status.HTTP_200_OK)


class TradingOrdersView(APIView):
    """
    GET  /api/trading/connections/<id>/orders/?symbol= — Órdenes abiertas.
    POST /api/trading/connections/<id>/orders/ — Lanza una orden manual.
         Body: {"symbol": "BTC/USDT", "side": "buy|sell", "type": "market|limit",
                "amount": float, "price"?: float, "client_order_id"?: str}.

    `client_order_id` es la clave de idempotencia: reenviar la misma petición
    (reintento de red, doble clic) devuelve el resultado del primer intento en
    lugar de cursar una segunda orden real. El POST está limitado por el scope
    `trading_order` — es el endpoint que mueve dinero real.
    """
    permission_classes = [IsAuthenticated]

    def get_throttles(self):
        # Solo el POST necesita el límite estricto: consultar órdenes abiertas
        # es una lectura barata que la UI hace en cada refresco.
        if self.request.method == "POST":
            self.throttle_scope = "trading_order"
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def get(self, request, connection_id: int):
        from core.application.use_cases.broker_trading import OpenOrdersUseCase

        result = OpenOrdersUseCase().execute(
            owner=request.user, connection_id=connection_id,
            symbol=request.query_params.get("symbol"),
        )
        if result.get("error"):
            code = status.HTTP_404_NOT_FOUND if "no encontrada" in result["error"] else status.HTTP_400_BAD_REQUEST
            return Response(result, status=code)
        return Response(result, status=status.HTTP_200_OK)

    def post(self, request, connection_id: int):
        from core.application.use_cases.broker_trading import PlaceOrderUseCase

        result = PlaceOrderUseCase().execute(
            owner=request.user,
            connection_id=connection_id,
            symbol=request.data.get("symbol", ""),
            side=request.data.get("side", ""),
            order_type=request.data.get("type", ""),
            amount=request.data.get("amount"),
            price=request.data.get("price"),
            client_order_id=str(request.data.get("client_order_id", "")),
        )
        if result.get("error"):
            if "no encontrada" in result["error"]:
                code = status.HTTP_404_NOT_FOUND
            elif result.get("blocked_by") == "oms":
                # La orden es válida; la rechaza la política de riesgo del
                # usuario. 409 lo distingue de un error de formato (400).
                code = status.HTTP_409_CONFLICT
            else:
                code = status.HTTP_400_BAD_REQUEST
            return Response(result, status=code)
        return Response(result, status=status.HTTP_201_CREATED)


class TradingCancelOrderView(APIView):
    """POST /api/trading/connections/<id>/orders/cancel/ — Cancela una orden.
    Body: {"order_id", "symbol"}."""
    permission_classes = [IsAuthenticated]

    def post(self, request, connection_id: int):
        from core.application.use_cases.broker_trading import CancelOrderUseCase

        result = CancelOrderUseCase().execute(
            owner=request.user, connection_id=connection_id,
            order_id=str(request.data.get("order_id", "")),
            symbol=request.data.get("symbol", ""),
        )
        if result.get("error"):
            code = status.HTTP_404_NOT_FOUND if "no encontrada" in result["error"] else status.HTTP_400_BAD_REQUEST
            return Response(result, status=code)
        return Response(result, status=status.HTTP_200_OK)
