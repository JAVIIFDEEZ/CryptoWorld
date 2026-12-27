"""
onchain_views.py — Lectura de cadena: carteras, métricas, riesgo y flujos.

Segundo corte de `views.py` por la misma convención que `auth_views.py`,
`admin_views.py` y `capacity_views.py`: cada contexto, su módulo.

Qué agrupa
──────────
Las 23 vistas que leen de la cadena y no tocan ni mercado ni ejecución:
carteras y su historia, salud y métricas por cadena, el bloque de análisis
`OnChain*` (riesgo, aprobaciones, wash trading, concentración, huella, grafo de
entidades, trazado de flujos), movimientos de ballenas, dinero inteligente y la
lista de direcciones vigiladas.

Cómo se movió
─────────────
Verbatim. Los rangos salen del AST, los imports son los que el bloque usa de
verdad (deducidos recorriendo los nombres del árbol, con sus alias), y un
verificador comprueba que cada clase sale byte a byte idéntica a como entró.
Lo único que no es traslado literal es este docstring.
"""


from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from django.core.cache import cache
from core.interfaces.api.serializers import OnChainQuerySerializer
from core.application.use_cases.get_onchain_metrics import GetOnChainMetricsUseCase
from core.application.use_cases.get_multichain_stats import GetMultiChainStatsUseCase


class BlockchainMetricsView(APIView):
    """
    GET /api/blockchain/metrics/ — Métricas on-chain filtrables.
    Requiere autenticación JWT.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        query_serializer = OnChainQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return Response(query_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        q = query_serializer.validated_data
        result = GetOnChainMetricsUseCase().execute(
            symbol=q["symbol"],
            metric=q["metric"],
            days=q["days"],
        )
        if result.get("error"):
            return Response(result, status=status.HTTP_200_OK)
        # Devolver timestamp como int (Unix segundos) y value como float para el frontend
        data_points = [
            {"timestamp": int(p.timestamp), "value": float(p.value)}
            for p in result["points"]
        ]
        return Response({
            "symbol": result.get("symbol"),
            "metric": result.get("metric"),
            "metric_label": result.get("metric_label"),
            "description": result.get("description"),
            "timespan": result.get("timespan"),
            "total_points": result.get("total_points"),
            "source": result.get("source"),
            "data": data_points,
        }, status=status.HTTP_200_OK)




class MultiChainStatsView(APIView):
    """
    GET /api/blockchain/multichain/ - Estadisticas on-chain actuales (snapshot).
    Soporta: BTC, ETH, LTC, DOGE, BCH, XRP, ADA, DOT, XLM, XMR via Blockchair.
    Requiere autenticacion JWT.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        symbol = request.query_params.get("symbol", "ETH").upper()
        result = GetMultiChainStatsUseCase().execute(symbol=symbol)
        return Response(result, status=status.HTTP_200_OK)


class WalletChainsView(APIView):
    """
    GET /api/blockchain/wallet/chains/ — Redes soportadas por el explorador de
    wallets on-chain (Blockscout).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_wallet_overview import GetSupportedChainsUseCase

        return Response(GetSupportedChainsUseCase().execute(), status=status.HTTP_200_OK)


class WalletDossierView(APIView):
    """
    GET /api/blockchain/wallet/dossier/?chain=ethereum&address=0x… — Dossier de
    inteligencia cruzada de una dirección: perfil, contrapartes con etiquetado
    de exchanges, lectura de comportamiento, apariciones en el histórico propio
    del escáner de ballenas y presencia multi-cadena.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300  # el dossier hace varias llamadas externas: cachear 5 min

    def get(self, request):
        from core.application.use_cases.wallet_dossier import WalletDossierUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        if not address:
            return Response({"error": "Falta el parámetro address."}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"wallet_dossier:{chain}:{address.lower()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = WalletDossierUseCase().execute(chain=chain, address=address)
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class WalletOverviewView(APIView):
    """
    GET /api/blockchain/wallet/?chain=ethereum&address=0x... — Retrato on-chain de
    una dirección: saldo nativo y su valor en USD, cartera de tokens ERC-20
    valorada, valor total y transacciones recientes (vía Blockscout, datos reales).
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120  # segundos — los saldos cambian poco entre bloques

    def get(self, request):
        from core.application.use_cases.get_wallet_overview import GetWalletOverviewUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()

        cache_key = f"wallet_overview:{chain}:{address.lower()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetWalletOverviewUseCase().execute(chain=chain, address=address)
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class WalletBalanceHistoryView(APIView):
    """
    GET /api/blockchain/wallet/history/?chain=ethereum&address=0x... — Serie diaria
    del saldo nativo de una dirección (curva de patrimonio on-chain) vía Blockscout.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 600  # segundos — la serie diaria cambia poco

    def get(self, request):
        from core.application.use_cases.get_wallet_overview import GetWalletBalanceHistoryUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        cache_key = f"wallet_history:{chain}:{address.lower()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetWalletBalanceHistoryUseCase().execute(chain=chain, address=address)
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class ChainHealthView(APIView):
    """
    GET /api/blockchain/health/?chain=ethereum — Salud de red y rastreador de gas:
    precios de gas (Gwei), utilización, tiempo de bloque y precio del nativo, con
    aviso de gas barato/normal/caro específico por red (vía Blockscout).
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 60  # segundos — el gas cambia bloque a bloque

    def get(self, request):
        from core.application.use_cases.get_chain_health import GetChainHealthUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        cache_key = f"chain_health:{chain}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetChainHealthUseCase().execute(chain=chain)
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class ChainMetricHistoryView(APIView):
    """
    GET /api/blockchain/history/?chain=ethereum&metric=gas_average&days=7

    Serie histórica de una métrica on-chain desde el almacén propio.

    Es lo que faltaba para que el módulo pudiera dibujar algo: hasta ahora todo
    era una foto en vivo, y un punto no se grafica. También devuelve la cobertura
    del almacén, para que la interfaz pueda decir «aún no hay suficiente
    historia» en vez de pintar una gráfica de tres puntos como si fuera una
    tendencia.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120
    _MAX_DAYS = 400

    def get(self, request):
        from core.application.use_cases import chain_metrics_store as store
        from core.infrastructure.external_apis.blockscout_client import SUPPORTED_CHAINS

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        metric = (request.query_params.get("metric") or "gas_average").strip()

        # La validación se hace contra lo que el almacén TIENE, no contra una
        # lista fija: así el endpoint sirve tanto las cadenas EVM de Blockscout
        # (gas, utilización) como las de Blockchair (`bc:btc`: dificultad,
        # hashrate) sin duplicar catálogos que se desincronizarían.
        available_metrics = store.known_metrics(chain)
        if chain not in SUPPORTED_CHAINS and not available_metrics:
            return Response({"error": f"Sin histórico para '{chain}'.",
                             "available_chains": store.known_chains()},
                            status=status.HTTP_400_BAD_REQUEST)
        if metric not in available_metrics and metric not in store.HEALTH_METRICS:
            return Response({"error": f"Métrica '{metric}' sin histórico en '{chain}'.",
                             "available": available_metrics},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            days = max(1, min(self._MAX_DAYS, int(request.query_params.get("days", 7))))
        except (TypeError, ValueError):
            days = 7

        cache_key = f"chain_history:{chain}:{metric}:{days}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        series = store.load_series(chain, metric, days=days)
        payload = {
            "chain": chain,
            "metric": metric,
            "days": days,
            "points": [{"t": t, "v": v} for t, v in series],
            "coverage": store.coverage(chain),
        }
        cache.set(cache_key, payload, self._CACHE_TTL)
        return Response(payload, status=status.HTTP_200_OK)


class OnChainRiskScoreView(APIView):
    """
    GET /api/blockchain/forensics/risk/?chain=ethereum&address=0x.. — Puntuación
    de riesgo 0-100 de una dirección (exposición a etiquetas de sanciones/mixers/
    scams + patrones on-chain), con desglose de factores.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_risk import AddressRiskUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        result = AddressRiskUseCase().execute(chain, address)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainApprovalsView(APIView):
    """
    GET /api/blockchain/forensics/approvals/?chain=ethereum&address=0x.. —
    Aprobaciones ERC-20 vivas de una dirección y su peligrosidad (ilimitadas a
    contratos sin verificar = vector de drenaje).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_risk import ApprovalsUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        result = ApprovalsUseCase().execute(chain, address)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainWashTradingView(APIView):
    """
    GET /api/blockchain/forensics/wash-trading/?chain=ethereum&token=0x.. —
    Detección de wash trading (volumen artificial): round-trips entre las mismas
    direcciones, concentración de volumen y pares sospechosos.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_risk import WashTradingUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        token = (request.query_params.get("token") or "").strip()
        result = WashTradingUseCase().execute(chain, token)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainAddressDossierView(APIView):
    """
    GET /api/blockchain/forensics/dossier/?chain=ethereum&address=0x.. — Dossier
    forense unificado de una dirección: riesgo, conducta, aprobaciones, entidad y
    flujos con un veredicto global. Alimenta el informe imprimible.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_address_dossier import AddressDossierUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        result = AddressDossierUseCase().execute(chain, address)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainTokenSafetyView(APIView):
    """
    GET /api/blockchain/forensics/token-safety/?chain=ethereum&token=0x.. —
    Due diligence de un token: riesgo de rug/honeypot a nivel de contrato
    (verificación, proxy, poderes del propietario) + concentración de tenedores.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_risk import TokenSafetyUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        token = (request.query_params.get("token") or "").strip()
        result = TokenSafetyUseCase().execute(chain, token)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainEntityGraphView(APIView):
    """
    GET /api/blockchain/forensics/entity/?chain=ethereum&address=0x.. — Grafo de
    entidad: agrupa direcciones que se mueven junto a la raíz (co-movimiento).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_risk import EntityGraphUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        result = EntityGraphUseCase().execute(chain, address)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainFlowTraceView(APIView):
    """
    GET /api/blockchain/forensics/flow/?chain=ethereum&address=0x..&depth=2 —
    Árbol de flujo saliente de valor nativo desde una dirección (sigue el dinero),
    con detección de patrones (fan-out, peel chain).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_forensics import TraceFlowUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        try:
            depth = int(request.query_params.get("depth", 2))
        except (TypeError, ValueError):
            depth = 2
        result = TraceFlowUseCase().execute(chain, address, depth=depth)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainConcentrationView(APIView):
    """
    GET /api/blockchain/forensics/concentration/?chain=ethereum&token=0x.. —
    Radiografía de concentración de tenedores de un token (Gini, HHI, cuotas top-N).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_forensics import TokenConcentrationUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        token = (request.query_params.get("token") or "").strip()
        result = TokenConcentrationUseCase().execute(chain, token)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class OnChainFingerprintView(APIView):
    """
    GET /api/blockchain/forensics/fingerprint/?chain=ethereum&address=0x.. —
    Huella conductual de una dirección: heatmap hora×día, cadencia, diversidad de
    contrapartes y arquetipo.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.get_onchain_forensics import WalletFingerprintUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        address = (request.query_params.get("address") or "").strip()
        result = WalletFingerprintUseCase().execute(chain, address)
        code = status.HTTP_400_BAD_REQUEST if result.get("error") else status.HTTP_200_OK
        return Response(result, status=code)


class WhaleMovementsView(APIView):
    """
    GET /api/blockchain/movements/?chain=ethereum&min_usd=100000&limit=25 — Mayores
    movimientos on-chain recientes (transferencias nativas + de tokens ERC-20)
    ordenados por valor en USD, con etiquetas de entidad cuando se conocen.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 60  # segundos

    def get(self, request):
        from core.application.use_cases.get_whale_movements import GetWhaleMovementsUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        try:
            min_usd = float(request.query_params.get("min_usd", 100000))
        except (TypeError, ValueError):
            min_usd = 100000.0
        try:
            limit = min(int(request.query_params.get("limit", 25)), 100)
        except (TypeError, ValueError):
            limit = 25

        cache_key = f"whale_movements:{chain}:{int(min_usd)}:{limit}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetWhaleMovementsUseCase().execute(chain=chain, min_usd=min_usd, limit=limit)
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class OnChainMarketPulseView(APIView):
    """
    GET /api/blockchain/pulse/?hours=24 — Pulso on-chain de mercado: flujo neto
    a/desde exchanges agregado de TODAS las redes escaneadas, con veredicto,
    desglose por cadena/exchange/activo y serie temporal. Vista institucional.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 180

    def get(self, request):
        from core.application.use_cases.onchain_market_pulse import OnChainMarketPulseUseCase

        try:
            hours = min(max(int(request.query_params.get("hours", 24)), 1), 168)
        except (TypeError, ValueError):
            hours = 24
        cache_key = f"onchain_pulse:{hours}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = OnChainMarketPulseUseCase().execute(hours=hours)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class OnChainPressureView(APIView):
    """
    GET /api/blockchain/pressure/?chain=ethereum&hours=24 — Indicador de presión
    on-chain: flujo de depósitos (presión vendedora potencial) vs retiradas
    (acumulación) de exchanges sobre el histórico propio de grandes movimientos,
    con puntuación en [-1, +1], serie temporal y mayores movimientos.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120  # segundos

    def get(self, request):
        from core.application.use_cases.onchain_pressure import OnChainPressureUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        try:
            hours = min(max(int(request.query_params.get("hours", 24)), 1), 720)
        except (TypeError, ValueError):
            hours = 24

        cache_key = f"onchain_pressure:{chain}:{hours}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = OnChainPressureUseCase().execute(chain=chain, hours=hours)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class SmartMoneyView(APIView):
    """
    GET /api/blockchain/smartmoney/?chain=ethereum&days=30 — Radar de dinero
    inteligente: direcciones cuyos depósitos/retiradas de exchanges anticiparon
    el precio (acierto y retorno capturado ponderados por tamaño).
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 600  # segundos — evalúa precios por cada activo implicado

    def get(self, request):
        from core.application.use_cases.get_smart_money import GetSmartMoneyUseCase

        chain = (request.query_params.get("chain") or "ethereum").strip().lower()
        try:
            days = min(max(int(request.query_params.get("days", 30)), 1), 90)
        except (TypeError, ValueError):
            days = 30

        cache_key = f"smart_money:{chain}:{days}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetSmartMoneyUseCase().execute(chain=chain, days=days)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class AddressWatchlistView(APIView):
    """
    GET  /api/blockchain/watchlist/ — Direcciones on-chain vigiladas del usuario,
         con su saldo y las alertas recientes de movimientos.
    POST /api/blockchain/watchlist/ — Añade una dirección.
         Body: {"chain": "ethereum", "address": "0x...", "label"?: str, "threshold_pct"?: float}.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.watchlist import WatchlistUseCase

        return Response(WatchlistUseCase().execute(owner=request.user), status=status.HTTP_200_OK)

    def post(self, request):
        from core.application.use_cases.watchlist import AddWatchedAddressUseCase

        result = AddWatchedAddressUseCase().execute(
            owner=request.user,
            chain=request.data.get("chain", "ethereum"),
            address=request.data.get("address", ""),
            label=request.data.get("label", ""),
            threshold_pct=request.data.get("threshold_pct", 5.0),
        )
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_201_CREATED)


class AddressWatchlistItemView(APIView):
    """DELETE /api/blockchain/watchlist/<id>/ — Elimina una dirección vigilada."""
    permission_classes = [IsAuthenticated]

    def delete(self, request, watch_id: int):
        from core.application.use_cases.watchlist import RemoveWatchedAddressUseCase

        result = RemoveWatchedAddressUseCase().execute(owner=request.user, watch_id=watch_id)
        if result.get("error"):
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)
