"""
interfaces/api/views.py — Controladores HTTP (DRF Views).

Esta es la única capa que sabe de HTTP.
Responsabilidades:
  1. Recibir y validar la petición HTTP (usando serializers)
  2. Construir el DTO de entrada
  3. Invocar el caso de uso correspondiente (capa application)
  4. Serializar el DTO de salida → respuesta HTTP

Lo que las views NUNCA deben hacer:
  - Lógica de negocio
  - Consultas directas a la base de datos
  - Operaciones matemáticas o financieras

Principio aplicado: Single Responsibility + Clean Architecture.
"""

import logging

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAdminUser, IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from django.core.cache import cache

from core.interfaces.api.serializers import (
    CryptoAssetSerializer,
    AnalysisRequestSerializer,
    AnalysisOutputSerializer,
    MarketOverviewSerializer,
    OhlcvQuerySerializer,
    OhlcvCandleSerializer,
    NewsQuerySerializer,
    NewsItemSerializer,
    RobustBacktestRequestSerializer,
    RobustCompareRequestSerializer,
    StrategyGenerateRequestSerializer,
    SpecRobustnessRequestSerializer,
    CalculateAnalysisSerializer,
    SignalsRequestSerializer,
    PredictionRequestSerializer,
    PatternsRequestSerializer,
    BacktestRequestSerializer,
    AddTradeSerializer,
    TradeOutputSerializer,
    PortfolioPositionSerializer,
    TradeHistoryQuerySerializer,
    CreateAlertSerializer,
    AlertOutputSerializer,
    OpenPositionSerializer,
    ClosePositionSerializer,
    AddToPositionSerializer,
    UpdatePositionSerializer,
    PositionOutputSerializer,
    PositionSummaryOutputSerializer,
    PositionsQuerySerializer,
    WatchlistItemSerializer,
    WatchlistAddSerializer,
)
from core.application.use_cases.get_assets import GetAssetsUseCase
from core.application.use_cases.run_analysis import RunAnalysisUseCase
from core.tasks import dispatch_task
from core.application.use_cases.get_market_overview import GetMarketOverviewUseCase
from core.application.use_cases.get_asset_ohlcv import GetAssetOhlcvUseCase
from core.application.use_cases.get_news_feed import GetNewsFeedUseCase
from core.application.use_cases.get_signals_dashboard import GetSignalsDashboardUseCase
from core.application.use_cases.predict_price import PredictPriceUseCase
from core.application.use_cases.detect_patterns import DetectPatternsUseCase
from core.application.use_cases.run_backtest import RunBacktestUseCase
from core.application.use_cases.get_portfolio import GetPortfolioUseCase
from core.application.use_cases.add_trade import AddTradeUseCase
from core.application.use_cases.get_trade_history import GetTradeHistoryUseCase
from core.application.use_cases.delete_trade import DeleteTradeUseCase
from core.application.use_cases.open_position import OpenPositionUseCase
from core.application.use_cases.close_position import ClosePositionUseCase
from core.application.use_cases.scale_position import ScalePositionUseCase
from core.application.use_cases.get_positions import GetPositionsUseCase
from core.infrastructure.persistence.models import Position as PositionModel
from core.infrastructure.persistence.models import UserWatchlist as UserWatchlistModel
from core.infrastructure.persistence.models import CryptoAsset as CryptoAssetModel
from core.infrastructure.persistence.models import MarketDataSnapshot as MarketDataSnapshotModel
from core.application.use_cases.manage_alerts import (
    CreateAlertUseCase,
    ListAlertsUseCase,
    DeleteAlertUseCase,
    ToggleAlertUseCase,
)
from core.application.dto.asset_dto import (
    AnalysisRequestInputDTO,
    SignalsRequestDTO,
    PredictionRequestDTO,
    PatternsRequestDTO,
    BacktestRequestDTO,
)
from core.application.dto.portfolio_dto import (
    AddTradeInputDTO,
    OpenPositionInputDTO,
    ClosePositionInputDTO,
    AddToPositionInputDTO,
)
from core.application.dto.alerts_dto import CreateAlertInputDTO
from core.infrastructure.persistence.repositories_impl import DjangoCryptoAssetRepository


logger = logging.getLogger(__name__)


# ── Health Check ───────────────────────────────────────────────────

class HealthCheckView(APIView):
    """
    GET /api/health — Comprobación de estado del servidor y sus dependencias.

    No requiere autenticación. Además del estado del proceso web, sondea
    las dependencias críticas (BD, cache Redis, broker Celery) para poder
    diagnosticar despliegues (Railway/Docker) de un vistazo. Devuelve
    siempre 200: el campo `status` distingue "ok" de "degraded" para no
    tumbar healthchecks de Docker por una dependencia secundaria.
    """
    permission_classes = [AllowAny]

    @staticmethod
    def _check_components() -> dict:
        from django.db import connection
        from django.conf import settings as dj_settings
        from kombu import Connection as BrokerConnection

        components = {}

        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
            components["database"] = "ok"
        except Exception:
            components["database"] = "error"

        try:
            cache.set("health_ping", "1", 5)
            components["cache"] = "ok" if cache.get("health_ping") == "1" else "error"
        except Exception:
            components["cache"] = "error"

        try:
            with BrokerConnection(dj_settings.CELERY_BROKER_URL, connect_timeout=2) as conn:
                conn.ensure_connection(max_retries=0)
            components["celery_broker"] = "ok"
        except Exception:
            components["celery_broker"] = "error"

        # Informativo: qué backend de email está activo (no afecta al estado)
        backend = dj_settings.EMAIL_BACKEND
        if "sendgrid" in backend:
            components["email_backend"] = "sendgrid"
        elif "smtp" in backend:
            components["email_backend"] = "smtp"
        else:
            components["email_backend"] = "console"

        return components

    @staticmethod
    def _record(checks: dict) -> None:
        """Deja constancia DURADERA de lo que esta llamada vio.

        Antes este endpoint decía el estado del instante y no escribía nada. Esa
        carencia se midió de la peor manera: el broker de Celery estuvo caído por
        un conflicto de dependencias, cada llamada aquí lo reportaba como
        «degraded», las 16 tareas periódicas no arrancaban, y no quedó rastro de
        nada. Quien no llamara en ese momento no se enteraba nunca.

        Registrar y resolver van en la misma pasada porque el hecho útil no es
        «el broker está caído» sino «estuvo caído de 13:40 a 15:02», y eso solo
        existe si alguien cierra la incidencia cuando el componente vuelve.

        Nunca lanza, y el `try` de aquí NO sobra aunque `incidents.record` ya
        tenga el suyo: este endpoint es el que Railway y Docker usan para decidir
        si el contenedor sigue vivo. Un 500 aquí no es una página de error, es un
        BUCLE DE REINICIO. La defensa se pone en los dos sitios a propósito, y lo
        comprueba un test que fuerza el fallo del registrador.
        """
        try:
            from core.application.use_cases import incidents

            for componente, estado in checks.items():
                if estado == "ok":
                    incidents.resolve("dependency_down", componente)
                else:
                    incidents.record(
                        "dependency_down", componente,
                        f"La dependencia «{componente}» no responde.",
                        # El broker caído deja sin correr las tareas periódicas,
                        # así que el motor sigue sirviendo señales sobre datos
                        # que ya no se refrescan. Eso es crítico con capital
                        # real: no falla ruidosamente, simplemente deja de pasar
                        # nada.
                        severity=("critical" if componente == "celery_broker"
                                  else "degraded"),
                        detail=("Detectado por el sondeo de /api/health/. "
                                "Mientras siga abierta, lo que dependa de este "
                                "componente no está funcionando aunque el API "
                                "responda 200."),
                    )
        except Exception:  # noqa: BLE001 — un 500 aquí reinicia el contenedor
            logger.exception("no se pudo registrar el estado de salud")

    def get(self, request):
        components = self._check_components()
        checks = {k: v for k, v in components.items() if k != "email_backend"}
        overall = "ok" if all(v == "ok" for v in checks.values()) else "degraded"
        self._record(checks)
        return Response(
            {
                "status": overall,
                "version": "1.0.0",
                "service": "CryptoWorld API",
                "components": components,
            },
            status=status.HTTP_200_OK,
        )


class IncidentsView(APIView):
    """
    GET /api/incidents — Qué se rompió, desde cuándo y cuánto duró.

    `/api/health/` responde «¿falla ahora?». Esta responde la que de verdad hace
    falta cuando hay capital real detrás: **«¿desde cuándo, y cuánto tiempo
    estuvo así?»**. La diferencia dejó de ser teórica el día que el broker de
    Celery estuvo caído por un conflicto de dependencias: la salud lo reportaba
    en cada llamada, las tareas periódicas no arrancaban, y como nadie llamó en
    ese momento, no quedó rastro.

    Devuelve las incidencias del sistema —que no tienen dueño y afectan a todos—
    junto con las de quien pregunta. Por omisión solo las ABIERTAS, porque la
    lista que se mira a diario es la de lo que sigue roto; `?all=1` añade las
    cerradas, que es como se ve la cronología.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases import incidents

        incluir_cerradas = request.query_params.get("all") in ("1", "true", "True")
        try:
            limite = min(max(int(request.query_params.get("limit", 50)), 1), 200)
        except (TypeError, ValueError):
            limite = 50

        datos = incidents.list_incidents(
            limit=limite, owner=request.user, include_resolved=incluir_cerradas)
        return Response({
            "incidents": datos,
            "open_count": sum(1 for d in datos if d["open"]),
            "includes_resolved": incluir_cerradas,
        })


# ── Assets Views ───────────────────────────────────────────────────

class AssetListView(APIView):
    """
    GET /api/assets — Listar todos los activos criptográficos.
    Requiere autenticación JWT (Authorization: Bearer <token>).
    Caché Redis 60 s: los activos los actualiza Celery; no necesitamos recargar la BD en cada request.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_KEY = "asset_list"
    _CACHE_TTL = 60  # 60 segundos

    def get(self, request):
        cached = cache.get(self._CACHE_KEY)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        asset_repo = DjangoCryptoAssetRepository()
        use_case = GetAssetsUseCase(asset_repo)
        output_dtos = use_case.execute()

        if not output_dtos:
            mock_assets = _get_mock_assets()
            return Response(mock_assets, status=status.HTTP_200_OK)

        serializer = CryptoAssetSerializer(
            [vars(dto) for dto in output_dtos],
            many=True,
        )
        data = serializer.data
        cache.set(self._CACHE_KEY, data, self._CACHE_TTL)
        return Response(data, status=status.HTTP_200_OK)



class AssetSparklinesView(APIView):
    """
    GET /api/assets/sparklines/?symbols=BTC,ETH,SOL

    Devuelve el precio medio diario de los ultimos 7 dias por simbolo,
    construido desde MarketDataSnapshot (BD local, sin llamadas externas).

    Fuente primaria: MarketDataSnapshot — creado cada 10 min por Celery.
    Fuente de fallback: OHLCV de Binance/KuCoin, solo para activos con
    menos de 2 dias de historial local.

    Respuesta: { "BTC": [p1, p2, ...], "ETH": [...], ... }
    Maximo 10 simbolos por peticion.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from datetime import timedelta
        from django.utils import timezone
        from django.db.models import Avg
        from django.db.models.functions import TruncDate
        from collections import defaultdict

        raw = request.query_params.get("symbols", "")
        if not raw:
            return Response(
                {"error": "Parametro symbols requerido."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        symbols = [s.strip().upper() for s in raw.split(",") if s.strip()][:10]

        # Clave de cache estable por conjunto de simbolos (orden normalizado),
        # con lectura read-through: si esta cacheado se devuelve sin tocar la BD.
        cache_key = "sparklines:" + ",".join(sorted(symbols))
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        # ── 1. Precio medio diario desde MarketDataSnapshot (BD local) ────────
        # Cada asset synced por Celery acumula ~144 snapshots/dia (cada 10 min).
        # Agrupar por dia y promediar elimina ruido y da una curva limpia.
        cutoff = timezone.now() - timedelta(days=8)

        rows = (
            MarketDataSnapshotModel.objects
            .filter(asset__symbol__in=symbols, timestamp__gte=cutoff)
            .annotate(day=TruncDate("timestamp"))
            .values("asset__symbol", "day")
            .annotate(avg_price=Avg("price"))
            .order_by("asset__symbol", "day")
        )

        snap_map: dict[str, list[float]] = defaultdict(list)
        for row in rows:
            snap_map[row["asset__symbol"]].append(float(row["avg_price"]))

        result: dict[str, list[float]] = {}
        needs_fallback: list[str] = []

        for symbol in symbols:
            prices = snap_map.get(symbol, [])
            if len(prices) >= 2:
                result[symbol] = prices
            else:
                needs_fallback.append(symbol)

        # ── 2. Fallback OHLCV para activos sin historial local suficiente ─────
        # Solo actua para assets muy nuevos (< 2 dias en el sistema).
        for symbol in needs_fallback:
            try:
                candles, _ = GetAssetOhlcvUseCase().execute(
                    symbol=symbol, interval="1d", limit=14
                )
                result[symbol] = [float(c.close) for c in candles]
            except Exception:
                result[symbol] = []

        cache.set(cache_key, result, 3600)  # 1 hora
        return Response(result, status=status.HTTP_200_OK)


# ── Analysis Views ─────────────────────────────────────────────────

class RunAnalysisView(APIView):
    """
    POST /api/analysis/run — Solicitar ejecución de análisis técnico.
    Requiere autenticación JWT.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = AnalysisRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        validated = serializer.validated_data
        use_case = RunAnalysisUseCase()

        input_dto = AnalysisRequestInputDTO(
            asset_symbol=validated["asset_symbol"],
            analysis_type=validated["analysis_type"],
        )
        output_dto = use_case.execute(input_dto)

        out_serializer = AnalysisOutputSerializer(vars(output_dto))
        return Response(out_serializer.data, status=status.HTTP_202_ACCEPTED)


# ── Market Intelligence Views ─────────────────────────────────────

class MarketOverviewView(APIView):
    """
    GET /api/market/overview/ — Resumen global del mercado.
    Público: usado también desde la landing page (sin autenticación).
    Caché Redis 5 min: evita llamadas externas a CoinGecko/Alternative.me en cada request.
    """

    permission_classes = [AllowAny]
    _CACHE_KEY = "market_overview"
    _CACHE_TTL = 300  # 5 minutos

    def get(self, request):
        cached = cache.get(self._CACHE_KEY)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        output_dto = GetMarketOverviewUseCase().execute()
        serializer = MarketOverviewSerializer(vars(output_dto))
        data = serializer.data
        cache.set(self._CACHE_KEY, data, self._CACHE_TTL)
        return Response(data, status=status.HTTP_200_OK)

class ConfluenceCardView(APIView):
    """
    GET /api/assets/<symbol>/confluence/ — Ficha de confluencia técnica.

    Agrega tendencia, soportes/resistencias, Fibonacci, resumen de
    indicadores, veredicto con confianza y narrativa en español.
    Cacheada 1 h en el caso de uso (compartida con la landing SEO).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol: str):
        from core.application.use_cases.get_confluence_card import (
            AssetNotFoundError,
            ConfluenceDataUnavailableError,
            GetConfluenceCardUseCase,
        )

        use_case = GetConfluenceCardUseCase(asset_repo=DjangoCryptoAssetRepository())
        try:
            dto = use_case.execute(symbol)
        except AssetNotFoundError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except ConfluenceDataUnavailableError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response(dto.as_dict(), status=status.HTTP_200_OK)


class FxRatesView(APIView):
    """
    GET /api/market/fx/ — Tasas de conversión USD→EUR/GBP.

    Público (datos no sensibles) y cacheado 1 hora: el frontend las usa
    para mostrar precios en la moneda preferida del usuario.
    """
    permission_classes = [AllowAny]
    _CACHE_KEY = "fx_rates"
    _CACHE_TTL = 3600  # 1 hora

    def get(self, request):
        from core.application.use_cases.get_fx_rates import GetFxRatesUseCase

        cached = cache.get(self._CACHE_KEY)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        data = GetFxRatesUseCase().execute()
        # El fallback no se cachea 1h completa: reintentar antes (5 min)
        ttl = self._CACHE_TTL if data["source"] == "coingecko" else 300
        cache.set(self._CACHE_KEY, data, ttl)
        return Response(data, status=status.HTTP_200_OK)


class AssetOhlcvView(APIView):

    """
    GET /api/assets/<symbol>/ohlcv/ — Serie de velas para gráficos interactivos.

    Cadena de fuentes: Binance → CoinGecko OHLC → error 404.
    La respuesta incluye source (binance o coingecko) para transparencia.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, symbol: str):
        from core.application.use_cases.get_asset_ohlcv import OhlcvNotAvailableError

        query_serializer = OhlcvQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return Response(query_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        q = query_serializer.validated_data

        try:
            candles, source = GetAssetOhlcvUseCase().execute(
                symbol=symbol,
                interval=q["interval"],
                limit=q["limit"],
            )
        except OhlcvNotAvailableError as exc:
            return Response(
                {"error": str(exc), "source": None},
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = OhlcvCandleSerializer([vars(c) for c in candles], many=True)
        return Response(
            {"source": source, "candles": serializer.data},
            status=status.HTTP_200_OK,
        )




class NotificationsView(APIView):
    """
    GET  /api/notifications/ — Feed unificado de notificaciones del usuario
         (señales, ballenas, predicciones resueltas, alertas de precio) + nº de
         no leídas.
    POST /api/notifications/seen/ — Marca todas como leídas.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.notifications import NotificationsFeedUseCase

        try:
            limit = min(int(request.query_params.get("limit", 30)), 100)
        except (TypeError, ValueError):
            limit = 30
        return Response(
            NotificationsFeedUseCase().execute(owner=request.user, limit=limit),
            status=status.HTTP_200_OK,
        )


class NotificationsSeenView(APIView):
    """POST /api/notifications/seen/ — Marca todas las notificaciones como leídas."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from core.application.use_cases.notifications import MarkNotificationsSeenUseCase

        return Response(
            MarkNotificationsSeenUseCase().execute(owner=request.user),
            status=status.HTTP_200_OK,
        )


class ConfluenceView(APIView):
    """
    GET /api/analysis/confluence/?symbol=BTC — Motor de confluencia 360°:
    fusión de señal técnica, ML, presión on-chain y sentimiento de noticias
    con pesos aprendidos del acierto histórico real de cada fuente.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 600   # las fuentes de fondo cambian despacio

    def get(self, request):
        from core.application.use_cases.get_confluence import GetConfluenceUseCase

        symbol = (request.query_params.get("symbol") or "BTC").strip().upper()
        cache_key = f"confluence:{symbol}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = GetConfluenceUseCase().execute(symbol)
        if result.get("error"):
            return Response(result, status=status.HTTP_400_BAD_REQUEST)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class OhlcvCoverageView(APIView):
    """
    GET /api/market/history/?symbol=BTC&interval=1d — Cobertura del almacén
    histórico OHLCV propio: velas almacenadas, primera/última y huecos.
    POST /api/market/history/backfill/ (solo staff) dispara la retro-carga.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.ohlcv_store import coverage

        symbol = (request.query_params.get("symbol") or "BTC").strip().upper()
        interval = (request.query_params.get("interval") or "1d").strip()
        return Response(coverage(symbol, interval), status=status.HTTP_200_OK)


class OhlcvBackfillView(APIView):
    """POST /api/market/history/backfill/ — Retro-carga del histórico (staff)."""
    permission_classes = [IsAdminUser]

    def post(self, request):
        from core.tasks import backfill_ohlcv, dispatch_task

        symbol = (request.data.get("symbol") or "").strip().upper()
        interval = (request.data.get("interval") or "1d").strip()
        try:
            target = min(int(request.data.get("target_candles", 3000)), 20000)
        except (TypeError, ValueError):
            target = 3000
        if not symbol:
            return Response({"error": "Falta symbol."}, status=status.HTTP_400_BAD_REQUEST)
        dispatch_task(backfill_ohlcv, symbol=symbol, interval=interval, target_candles=target)
        return Response({"status": "dispatched", "symbol": symbol,
                         "interval": interval, "target_candles": target},
                        status=status.HTTP_202_ACCEPTED)


class PushPublicKeyView(APIView):
    """GET /api/push/public-key/ — Clave pública VAPID para suscribirse a push."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.infrastructure.push.web_push import is_configured, vapid_public_key
        return Response({"public_key": vapid_public_key(), "enabled": is_configured()},
                        status=status.HTTP_200_OK)


class PushSubscriptionView(APIView):
    """
    POST /api/push/subscribe/   — Guarda la suscripción Web Push del navegador.
      Body: {"endpoint", "keys": {"p256dh", "auth"}}.
    DELETE /api/push/subscribe/ — Elimina la suscripción por endpoint.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from core.infrastructure.persistence.models import PushSubscription

        endpoint = (request.data.get("endpoint") or "").strip()
        keys = request.data.get("keys") or {}
        p256dh, auth = keys.get("p256dh"), keys.get("auth")
        if not endpoint or not p256dh or not auth:
            return Response({"error": "Suscripción incompleta (endpoint + keys)."},
                            status=status.HTTP_400_BAD_REQUEST)
        PushSubscription.objects.update_or_create(
            endpoint=endpoint,
            defaults={"owner": request.user, "p256dh": p256dh, "auth": auth,
                      "user_agent": (request.META.get("HTTP_USER_AGENT") or "")[:300]},
        )
        return Response({"status": "subscribed"}, status=status.HTTP_201_CREATED)

    def delete(self, request):
        from core.infrastructure.persistence.models import PushSubscription

        endpoint = (request.data.get("endpoint") or "").strip()
        PushSubscription.objects.filter(owner=request.user, endpoint=endpoint).delete()
        return Response({"status": "unsubscribed"}, status=status.HTTP_200_OK)


class PortfolioExportView(APIView):
    """
    GET /api/portfolio/export/?type=positions|risk — Descarga un informe CSV
    del usuario (posiciones o riesgo agregado). Formato universal para análisis
    posterior en Excel/Python/R.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.http import HttpResponse
        from django.utils import timezone
        from core.application.use_cases.export_reports import EXPORTERS

        kind = (request.query_params.get("type") or "positions").strip().lower()
        entry = EXPORTERS.get(kind)
        if entry is None:
            return Response({"error": f"Tipo '{kind}' no soportado. Usa: {list(EXPORTERS)}."},
                            status=status.HTTP_400_BAD_REQUEST)
        label, exporter = entry
        content = exporter(request.user)
        stamp = timezone.now().strftime("%Y%m%d")
        resp = HttpResponse(content, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="cryptoworld_{label}_{stamp}.csv"'
        return resp


class NewsGlobeView(APIView):
    """
    GET /api/news/globe/ — Noticias importantes clasificadas por región del
    mundo y categoría de evento (política monetaria, conflicto, salida a
    bolsa, regulación, hackeo, adopción, macro) para el globo terráqueo 3D.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300

    def get(self, request):
        from core.application.use_cases.get_news_globe import GetNewsGlobeUseCase

        cached = cache.get("news_globe")
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = GetNewsGlobeUseCase().execute()
        if not result.get("error"):
            cache.set("news_globe", result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class NewsFeedView(APIView):
    """
    GET /api/news/ — Feed de noticias con filtro de sentimiento.
    Requiere autenticación JWT.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        query_serializer = NewsQuerySerializer(data=request.query_params)
        if not query_serializer.is_valid():
            return Response(query_serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        q = query_serializer.validated_data
        result = GetNewsFeedUseCase().execute(
            query=q["q"],
            sentiment=q["sentiment"],
            limit=q["limit"],
        )
        if result.get("error"):
            return Response(result, status=status.HTTP_200_OK)
        serializer = NewsItemSerializer([vars(i) for i in result["items"]], many=True)
        return Response({
            "total": result.get("total", len(result["items"])),
            "source": result.get("source", "cryptocompare"),
            "data": serializer.data,
        }, status=status.HTTP_200_OK)


# ── Mock data ──────────────────────────────────────────────────────

def _get_mock_assets() -> list:
    """Datos de ejemplo para desarrollo cuando la BD está vacía."""
    return [
        {
            "id": 1, "symbol": "BTC", "name": "Bitcoin",
            "current_price": "65000.00", "market_cap": "1280000000000",
            "volume_24h": "35000000000", "price_change_24h": "2.45",
            "is_bullish_24h": True,
        },
        {
            "id": 2, "symbol": "ETH", "name": "Ethereum",
            "current_price": "3200.00", "market_cap": "385000000000",
            "volume_24h": "18000000000", "price_change_24h": "-1.20",
            "is_bullish_24h": False,
        },
        {
            "id": 3, "symbol": "SOL", "name": "Solana",
            "current_price": "142.00", "market_cap": "62000000000",
            "volume_24h": "3200000000", "price_change_24h": "5.10",
            "is_bullish_24h": True,
        },
    ]


# ── Analysis avanzado Views ────────────────────────────────────────


class CalculateAnalysisView(APIView):
    """
    POST /api/analysis/calculate/ — Calcula un indicador técnico con datos reales.
    Reemplaza al antiguo RunAnalysisView con cálculos reales.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = CalculateAnalysisSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        use_case = RunAnalysisUseCase()
        input_dto = AnalysisRequestInputDTO(
            asset_symbol=v["asset_symbol"],
            analysis_type=v["analysis_type"],
            interval=v.get("interval", "1h"),
            limit=v.get("limit", 300),
        )
        output = use_case.execute(input_dto)
        return Response(vars(output), status=status.HTTP_200_OK)


class SignalsDashboardView(APIView):
    """
    POST /api/analysis/signals/ — Panel multi-indicador con semáforos.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = SignalsRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        result = GetSignalsDashboardUseCase().execute(
            SignalsRequestDTO(
                asset_symbol=v["asset_symbol"],
                interval=v.get("interval", "1h"),
            )
        )
        return Response(result, status=status.HTTP_200_OK)


class MtfConfluenceView(APIView):
    """
    GET /api/analysis/mtf/?asset_symbol=BTC — Confluencia multi-marco temporal:
    señales multi-indicador en 15m/1h/4h/1d con puntuación de alineación
    ponderada (los marcos altos pesan más) y % de acuerdo entre marcos.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300  # segundos — calcula 4 marcos, se cachea 5 min

    def get(self, request):
        from core.application.use_cases.get_mtf_confluence import GetMtfConfluenceUseCase

        symbol = (request.query_params.get("asset_symbol") or "").upper().strip()
        if not symbol:
            return Response({"error": "Falta asset_symbol."}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"mtf_confluence:{symbol}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetMtfConfluenceUseCase().execute(asset_symbol=symbol)
        if result.get("error"):
            return Response(result, status=status.HTTP_200_OK)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class PriceStructureView(APIView):
    """
    GET /api/analysis/levels/?asset_symbol=BTC&interval=1h — Estructura de
    precio: niveles de soporte/resistencia por agrupación de pivotes (fuerza =
    nº de toques) y divergencias RSI/precio recientes.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300  # segundos

    def get(self, request):
        from core.application.use_cases.get_price_structure import GetPriceStructureUseCase

        symbol = (request.query_params.get("asset_symbol") or "").upper().strip()
        interval = (request.query_params.get("interval") or "1h").strip()
        if not symbol:
            return Response({"error": "Falta asset_symbol."}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"price_structure:{symbol}:{interval}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetPriceStructureUseCase().execute(asset_symbol=symbol, interval=interval)
        if result.get("error"):
            return Response(result, status=status.HTTP_200_OK)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class QuantSnapshotView(APIView):
    """
    GET /api/analysis/quant/?asset_symbol=BTC&interval=1h — Terminal cuantitativa
    institucional: volatilidad realizada anualizada, ATR, retornos multi-horizonte
    con z-score, Sharpe/Sortino del activo, drawdown, posición en el rango, beta y
    correlación frente a BTC, volumen relativo y clasificador de régimen. Es la
    fotografía cuantitativa densa (estilo Bloomberg) del estado del activo.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 180  # segundos — datos derivados de OHLCV, se cachea 3 min

    def get(self, request):
        from core.application.use_cases.get_quant_snapshot import GetQuantSnapshotUseCase

        symbol = (request.query_params.get("asset_symbol") or "").upper().strip()
        interval = (request.query_params.get("interval") or "1h").strip()
        if not symbol:
            return Response({"error": "Falta asset_symbol."}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"quant_snapshot:{symbol}:{interval}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetQuantSnapshotUseCase().execute(asset_symbol=symbol, interval=interval)
        if result.get("error"):
            return Response(result, status=status.HTTP_200_OK)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class PredictPriceView(APIView):
    """
    POST /api/analysis/predict/ — Predicción ML de dirección de precio.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = PredictionRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        result = PredictPriceUseCase().execute(
            PredictionRequestDTO(
                asset_symbol=v["asset_symbol"],
                interval=v.get("interval", "1h"),
                horizon=v.get("horizon", 5),
            ),
            owner=request.user,
        )
        return Response(result, status=status.HTTP_200_OK)


class PredictionTrackRecordView(APIView):
    """
    GET /api/analysis/predictions/ — Rendimiento realizado (en vivo) de las
    predicciones del usuario: precisión global, segmentada por veredicto del
    modelo y registros recientes con su estado (acierto/fallo/pendiente).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.track_predictions import PredictionTrackRecordUseCase

        try:
            limit = min(int(request.query_params.get("limit", 30)), 100)
        except (TypeError, ValueError):
            limit = 30
        return Response(
            PredictionTrackRecordUseCase().execute(owner=request.user, limit=limit),
            status=status.HTTP_200_OK,
        )


class PredictionMonitoringView(APIView):
    """
    GET /api/analysis/predictions/monitoring/ — Monitorización de *drift* del
    modelo: precisión prometida (OOS) vs realizada en vivo, serie temporal de
    precisión y estado de alerta (ok/watch/drift) para disparar reoptimización.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.track_predictions import PredictionMonitoringUseCase

        try:
            buckets = min(max(int(request.query_params.get("buckets", 8)), 2), 24)
        except (TypeError, ValueError):
            buckets = 8
        return Response(
            PredictionMonitoringUseCase().execute(owner=request.user, buckets=buckets),
            status=status.HTTP_200_OK,
        )


class DetectPatternsView(APIView):
    """
    POST /api/analysis/patterns/ — Detección de patrones de velas.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = PatternsRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        result = DetectPatternsUseCase().execute(
            PatternsRequestDTO(
                asset_symbol=v["asset_symbol"],
                interval=v.get("interval", "1h"),
            )
        )
        return Response(result, status=status.HTTP_200_OK)


class RunBacktestView(APIView):
    """
    POST /api/analysis/backtest/ — Backtesting de estrategias.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = BacktestRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        result = RunBacktestUseCase().execute(
            BacktestRequestDTO(
                asset_symbol=v["asset_symbol"],
                strategy=v["strategy"],
                interval=v.get("interval", "1h"),
                limit=v.get("limit", 500),
                initial_capital=v.get("initial_capital", 10000.0),
                commission_bps=v.get("commission_bps", 0.0),
                slippage_bps=v.get("slippage_bps", 0.0),
                stop_loss_pct=v.get("stop_loss_pct"),
                take_profit_pct=v.get("take_profit_pct"),
            )
        )
        return Response(result, status=status.HTTP_200_OK)


class RobustBacktestLaunchView(APIView):
    """
    POST /api/analysis/backtest/robust/ — Lanza la suite de robustez como
    tarea Celery (cientos de backtests) y devuelve un job_id sin bloquear.
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "robust_backtest"

    def post(self, request):
        serializer = RobustBacktestRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        from core.tasks import run_robust_backtest as task

        v = serializer.validated_data
        async_result = task.delay(
            asset_symbol=v["asset_symbol"],
            strategy=v["strategy"],
            interval=v.get("interval", "1d"),
            limit=v.get("limit", 365),
            initial_capital=v.get("initial_capital", 10000.0),
            objective=v.get("objective", "sharpe"),
            preset=v.get("preset", "balanced"),
        )
        return Response(
            {
                "job_id": async_result.id,
                "status": async_result.state,
                "poll_url": f"/api/analysis/backtest/robust/{async_result.id}/",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class RobustBacktestCompareView(APIView):
    """
    POST /api/analysis/backtest/robust/compare/ — Lanza la comparación de las
    5 estrategias como tarea Celery y devuelve un job_id. El resultado se
    consulta con el mismo endpoint de estado (.../robust/<job_id>/).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = RobustCompareRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        from core.tasks import compare_strategies_robustness as task

        v = serializer.validated_data
        async_result = task.delay(
            asset_symbol=v["asset_symbol"],
            interval=v.get("interval", "1d"),
            objective=v.get("objective", "sharpe"),
            preset=v.get("preset", "fast"),
        )
        return Response(
            {
                "job_id": async_result.id,
                "status": async_result.state,
                "poll_url": f"/api/analysis/backtest/robust/{async_result.id}/",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class RobustBacktestStatusView(APIView):
    """
    GET /api/analysis/backtest/robust/<job_id>/ — Estado/resultado del job.

    status: PENDING | STARTED | SUCCESS | FAILURE. Con SUCCESS incluye el
    informe completo en `result`.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id: str):
        from celery.result import AsyncResult
        from config.celery import app

        res = AsyncResult(job_id, app=app)
        payload = {"job_id": job_id, "status": res.state}

        if res.successful():
            payload["result"] = res.result
        elif res.failed():
            payload["error"] = "La suite de robustez falló durante la ejecución."

        return Response(payload, status=status.HTTP_200_OK)


class StrategyGenerateLaunchView(APIView):
    """
    POST /api/strategies/generate/ — Lanza el generador genético de estrategias
    como tarea Celery (evolución + gating de robustez, cientos de backtests) y
    devuelve un job_id sin bloquear.
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "strategy_generate"

    def post(self, request):
        serializer = StrategyGenerateRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        from core.tasks import generate_strategies as task

        v = serializer.validated_data
        async_result = task.delay(
            asset_symbol=v["asset_symbol"],
            interval=v.get("interval", "1d"),
            # `None` = dimensionar el histórico por calendario según el marco.
            limit=v.get("limit"),
            initial_capital=v.get("initial_capital", 10000.0),
            preset=v.get("preset", "balanced"),
            optimizer=v.get("optimizer", "single"),
            direction=v.get("direction", "long"),
            seed=v.get("seed"),
        )
        return Response(
            {
                "job_id": async_result.id,
                "status": async_result.state,
                "poll_url": f"/api/strategies/generate/{async_result.id}/",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class StrategyGenerateStatusView(APIView):
    """
    GET /api/strategies/generate/<job_id>/ — Estado/resultado del generador.

    status: PENDING | STARTED | SUCCESS | FAILURE. Con SUCCESS incluye el
    informe completo con el ranking de finalistas en `result`. Mientras corre,
    `progress` trae la telemetría en vivo de la evolución (convergencia por
    generación + curvas de equity de los mejores candidatos + fase de gating),
    publicada en cache por la tarea.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id: str):
        from celery.result import AsyncResult
        from config.celery import app

        res = AsyncResult(job_id, app=app)
        payload = {"job_id": job_id, "status": res.state}

        if res.successful():
            payload["result"] = res.result
        elif res.failed():
            payload["error"] = "El generador de estrategias falló durante la ejecución."
        else:
            progress = cache.get(f"strategy_gen_progress:{job_id}")
            if progress is not None:
                payload["progress"] = progress

        return Response(payload, status=status.HTTP_200_OK)


class SpecRobustnessLaunchView(APIView):
    """
    POST /api/strategies/robustness/ — Análisis profundo de robustez de una
    estrategia generada (su StrategySpec). Suite completa + validación cruzada
    multi-activo, como tarea Celery; devuelve un job_id.

    Cuerpo: spec (objeto) o strategy_id (de una guardada) + asset_symbol.
    """
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "strategy_robustness"

    def post(self, request):
        serializer = SpecRobustnessRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        spec = v.get("spec")
        if spec is None:
            from core.infrastructure.persistence.models import StrategyDefinition
            obj = StrategyDefinition.objects.filter(id=v["strategy_id"]).first()
            if obj is None:
                return Response({"error": "Estrategia no encontrada."}, status=status.HTTP_404_NOT_FOUND)
            spec = obj.spec

        from core.domain.services.strategy_spec import validate_spec
        if not validate_spec(spec):
            return Response({"error": "El spec no es una estrategia válida."}, status=status.HTTP_400_BAD_REQUEST)

        from core.tasks import analyze_spec_robustness as task

        async_result = task.delay(
            spec=spec,
            asset_symbol=v["asset_symbol"],
            interval=v.get("interval", "1d"),
            limit=v.get("limit", 365),
            preset=v.get("preset", "balanced"),
        )
        return Response(
            {
                "job_id": async_result.id,
                "status": async_result.state,
                "poll_url": f"/api/strategies/robustness/{async_result.id}/",
            },
            status=status.HTTP_202_ACCEPTED,
        )


class SpecRobustnessStatusView(APIView):
    """GET /api/strategies/robustness/<job_id>/ — Estado/resultado del análisis."""
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id: str):
        from celery.result import AsyncResult
        from config.celery import app

        res = AsyncResult(job_id, app=app)
        payload = {"job_id": job_id, "status": res.state}
        if res.successful():
            payload["result"] = res.result
        elif res.failed():
            payload["error"] = "El análisis de robustez falló durante la ejecución."
        return Response(payload, status=status.HTTP_200_OK)


class SavedStrategiesListView(APIView):
    """
    GET /api/strategies/ — Historial de estrategias generadas que pasaron el
    gating de robustez (StrategyDefinition), las más recientes primero.

    Filtros opcionales: ?asset_symbol=BTC, ?interval=1d, ?limit=50.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.infrastructure.persistence.models import StrategyDefinition

        qs = StrategyDefinition.objects.select_related("asset").filter(passed_gating=True)
        symbol = request.query_params.get("asset_symbol")
        interval = request.query_params.get("interval")
        if symbol:
            qs = qs.filter(asset__symbol=symbol.upper())
        if interval:
            qs = qs.filter(interval=interval)

        try:
            limit = min(int(request.query_params.get("limit", 50)), 200)
        except (TypeError, ValueError):
            limit = 50

        qs = qs.order_by("-created_at")[:limit]
        items = [
            {
                "id": s.id,
                "asset_symbol": s.asset.symbol if s.asset else None,
                "name": s.name,
                "spec": s.spec,
                "spec_hash": s.spec_hash,
                "interval": s.interval,
                "rank": s.rank,
                "fitness": s.fitness,
                "robustness_metrics": s.robustness_metrics,
                "gating_checks": s.gating_checks,
                "holdout_metrics": s.holdout_metrics,
                "status": s.status,
                "is_monitored": s.is_monitored,
                "last_signal": s.last_signal,
                "last_signal_at": s.last_signal_at.isoformat() if s.last_signal_at else None,
                "generated_at": s.generated_at.isoformat() if s.generated_at else None,
                "created_at": s.created_at.isoformat(),
            }
            for s in qs
        ]
        return Response({"count": len(items), "results": items}, status=status.HTTP_200_OK)


class StrategyCompareView(APIView):
    """
    GET /api/strategies/compare/?ids=1,2,3 — Comparador cara a cara de 2-4
    estrategias guardadas: evidencia almacenada, re-ejecución fresca (equity
    normalizada), correlación entre sus retornos y veredictos por dimensión.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.compare_strategies import (
            MAX_IDS, MIN_IDS, CompareStrategiesUseCase,
        )

        raw = (request.query_params.get("ids") or "").strip()
        try:
            ids = [int(x) for x in raw.split(",") if x.strip()]
        except ValueError:
            ids = []
        if not (MIN_IDS <= len(set(ids)) <= MAX_IDS):
            return Response(
                {"error": f"Indica entre {MIN_IDS} y {MAX_IDS} ids separados por comas."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        result = CompareStrategiesUseCase().execute(ids)
        if result.get("error"):
            return Response(result, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)


class StrategyDossierView(APIView):
    """
    GET /api/strategies/<id>/dossier/ — Dossier de auditoría de una estrategia
    guardada: identidad + ADN, evidencia de robustez original (gating/holdout),
    análisis fresco sobre datos actuales (equity + matriz walk-forward) y track
    record real del usuario. Alimenta el documento imprimible.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, strategy_id: int):
        from core.application.use_cases.get_strategy_dossier import GetStrategyDossierUseCase

        dossier = GetStrategyDossierUseCase().execute(strategy_id, owner=request.user)
        if dossier.get("error"):
            return Response(dossier, status=status.HTTP_404_NOT_FOUND)
        return Response(dossier, status=status.HTTP_200_OK)


class StrategyMonitorView(APIView):
    """
    POST /api/strategies/<id>/monitor/ — Activa o desactiva la monitorización en
    vivo de una estrategia generada. Body: {"active": true|false}. Al activar,
    el usuario pasa a ser su dueño y recibirá notificaciones de cambio de señal.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, strategy_id: int):
        from core.infrastructure.persistence.models import StrategyDefinition

        obj = StrategyDefinition.objects.filter(id=strategy_id).first()
        if obj is None:
            return Response({"error": "Estrategia no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        active = bool(request.data.get("active", True))
        obj.is_monitored = active
        obj.owner = request.user if active else None
        obj.save(update_fields=["is_monitored", "owner", "updated_at"])
        return Response({"strategy_id": obj.id, "is_monitored": obj.is_monitored}, status=status.HTTP_200_OK)


class StrategySignalView(APIView):
    """
    GET /api/strategies/<id>/signal/ — Señal actual (BUY/SELL/HOLD) de la
    estrategia sobre los datos más recientes, con el estado de cada condición.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, strategy_id: int):
        from core.application.use_cases.monitor_strategies import StrategySignalUseCase

        result = StrategySignalUseCase().execute(strategy_id)
        code = status.HTTP_404_NOT_FOUND if result.get("error") == "Estrategia no encontrada." else status.HTTP_200_OK
        return Response(result, status=code)


class RecentSignalEventsView(APIView):
    """
    GET /api/strategies/signals/recent/ — Historial reciente de señales disparadas
    por las estrategias monitorizadas del usuario (las más recientes primero).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.infrastructure.persistence.models import StrategySignalEvent

        try:
            limit = min(int(request.query_params.get("limit", 30)), 100)
        except (TypeError, ValueError):
            limit = 30

        qs = (
            StrategySignalEvent.objects
            .select_related("strategy", "strategy__asset")
            .filter(owner=request.user)
            .order_by("-created_at")[:limit]
        )
        events = [
            {
                "id": e.id,
                "strategy_id": e.strategy_id,
                "asset_symbol": e.strategy.asset.symbol if e.strategy.asset else None,
                "name": e.strategy.name,
                "signal": e.signal,
                "price": e.price,
                "notified": e.notified,
                "created_at": e.created_at.isoformat(),
            }
            for e in qs
        ]
        return Response({"count": len(events), "results": events}, status=status.HTTP_200_OK)


class PaperTradingView(APIView):
    """
    GET  /api/strategies/paper/ — Carteras de paper trading del usuario.
    POST /api/strategies/paper/ — Lanza una cartera virtual que sigue una
         estrategia generada. Body: {"strategy_id": int, "initial_capital"?: float}.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.paper_trading import PaperTradingListUseCase

        return Response(
            PaperTradingListUseCase().execute(owner=request.user), status=status.HTTP_200_OK,
        )

    def post(self, request):
        from core.infrastructure.persistence.models import PaperTradingAccount, StrategyDefinition

        strategy_id = request.data.get("strategy_id")
        if not strategy_id:
            return Response({"error": "Falta strategy_id."}, status=status.HTTP_400_BAD_REQUEST)
        strat = StrategyDefinition.objects.select_related("asset").filter(id=strategy_id).first()
        if strat is None:
            return Response({"error": "Estrategia no encontrada."}, status=status.HTTP_404_NOT_FOUND)
        if not strat.asset:
            return Response({"error": "La estrategia no tiene activo asociado."}, status=status.HTTP_400_BAD_REQUEST)

        # La cartera de paper es LARGA por construcción: `units` es una cantidad
        # comprada y la promoción a real manda órdenes a un exchange de contado,
        # donde vender en corto no existe. Se rechaza en la puerta en vez de
        # aceptar la cartera y dejarla sin operar en silencio — que es lo que
        # pasaría, porque `_apply_signal` ignora las señales del lado corto.
        from core.domain.services.strategy_spec import spec_direction
        if spec_direction(strat.spec) != "long":
            return Response(
                {"error": ("Esta estrategia opera en corto y la cartera virtual solo "
                           "puede seguir estrategias largas: sus órdenes van a un "
                           "mercado de contado, donde vender en corto requiere margen "
                           "o derivados. Puedes analizarla y guardarla igualmente.")},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            capital = float(request.data.get("initial_capital", 10000.0))
        except (TypeError, ValueError):
            capital = 10000.0
        capital = min(max(capital, 100.0), 1_000_000.0)

        # Reactivar si el usuario ya seguía esta estrategia (evita duplicados).
        existing = PaperTradingAccount.objects.filter(
            owner=request.user, strategy=strat, is_active=True,
        ).first()
        if existing:
            from core.application.use_cases.paper_trading import _serialize_account
            return Response(_serialize_account(existing), status=status.HTTP_200_OK)

        acc = PaperTradingAccount.objects.create(
            strategy=strat, owner=request.user,
            asset_symbol=strat.asset.symbol, interval=strat.interval,
            initial_capital=capital, cash=capital,
        )
        from core.application.use_cases.paper_trading import _serialize_account
        return Response(_serialize_account(acc), status=status.HTTP_201_CREATED)


class PaperTradingDetailView(APIView):
    """
    GET    /api/strategies/paper/<id>/ — Detalle de una cartera con su historial.
    DELETE /api/strategies/paper/<id>/ — Detiene la cartera (deja de operar).
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, account_id: int):
        from core.application.use_cases.paper_trading import PaperTradingDetailUseCase

        data = PaperTradingDetailUseCase().execute(owner=request.user, account_id=account_id)
        if data is None:
            return Response({"error": "Cartera no encontrada."}, status=status.HTTP_404_NOT_FOUND)
        return Response(data, status=status.HTTP_200_OK)

    def delete(self, request, account_id: int):
        from core.infrastructure.persistence.models import PaperTradingAccount

        acc = PaperTradingAccount.objects.filter(id=account_id, owner=request.user).first()
        if acc is None:
            return Response({"error": "Cartera no encontrada."}, status=status.HTTP_404_NOT_FOUND)
        acc.is_active = False
        acc.save(update_fields=["is_active", "updated_at"])
        return Response({"id": acc.id, "is_active": False}, status=status.HTTP_200_OK)


class StrategyPortfolioView(APIView):
    """
    GET /api/strategies/portfolio/?top=5 — Análisis de cartera de las estrategias
    campeonas: matriz de correlación entre sus retornos diarios, correlación
    media y métricas de la cartera equiponderada (equity, retorno, drawdown,
    Sharpe) sobre la ventana común de datos.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 900  # segundos — re-ejecuta hasta 6 backtests

    def get(self, request):
        from core.application.use_cases.strategy_portfolio import StrategyPortfolioUseCase

        try:
            top = min(max(int(request.query_params.get("top", 5)), 2), 6)
        except (TypeError, ValueError):
            top = 5

        cache_key = f"strategy_portfolio:{top}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = StrategyPortfolioUseCase().execute(top_n=top)
        if result.get("error"):
            return Response(result, status=status.HTTP_200_OK)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class PaperLiveOrdersView(APIView):
    """
    GET /api/strategies/paper/<id>/live/orders/ — Auditoría de las órdenes
    reales espejadas por la promoción (enviadas y fallidas) con el P&L real
    estimado frente al del paper.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, account_id: int):
        from core.application.use_cases.paper_trading import LiveOrdersUseCase

        result = LiveOrdersUseCase().execute(owner=request.user, account_id=account_id)
        if result is None:
            return Response({"error": "Cartera no encontrada."}, status=status.HTTP_404_NOT_FOUND)
        return Response(result, status=status.HTTP_200_OK)


class PaperLivePromotionView(APIView):
    """
    POST /api/strategies/paper/<id>/live/ — Activa/desactiva la ejecución REAL
    de una cartera de paper trading. Body: {"enable": bool, "connection_id"?: int,
    "cap_usd"?: float}. La conexión debe pertenecer al usuario; el tope de
    nocional por orden se limita a [10, 10000] USD. Al activar se limpia el
    kill-switch anterior.

    Activar exige haber superado la INCUBACIÓN: un periodo mínimo funcionando en
    simulado, con operaciones suficientes y —lo que de verdad manda— con evidencia
    estadística de que hay ventaja. Es el único filtro que el sobreajuste no puede
    burlar —no hay nada que ajustar sobre datos que aún no han ocurrido— y se
    responde con 409 y el detalle de lo que falta, incluido el plazo estimado.

    El criterio estadístico es un Sharpe probabilístico sobre la curva de
    patrimonio **remuestreada a diaria**, no sobre las instantáneas de cada quince
    minutos: la serie nativa está autocorrelacionada cuando hay posición abierta y
    el PSR saldría sobreconfiado. Medido con Sharpe real cero, la serie cruda deja
    pasar hasta un tercio de las carteras y la diaria el 5 %.

    Desactivar nunca se bloquea: cortar la exposición siempre está permitido.
    """
    permission_classes = [IsAuthenticated]

    # Instantáneas que se leen para reconstruir la curva. 20.000 a una cada quince
    # minutos son unos 200 días: de sobra para el MinTRL de un Sharpe razonable y
    # acotado para no barrer la tabla entera.
    _MAX_SNAPSHOTS = 20_000

    def post(self, request, account_id: int):
        from django.utils import timezone
        from core.domain.services import incubation
        from core.infrastructure.persistence.models import (
            ExchangeConnection, PaperEquitySnapshot, PaperTradingAccount,
        )

        acc = PaperTradingAccount.objects.filter(id=account_id, owner=request.user).first()
        if acc is None:
            return Response({"error": "Cartera no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        enable = bool(request.data.get("enable", False))
        if not enable:
            acc.live_enabled = False
            acc.save(update_fields=["live_enabled", "updated_at"])
            return Response({"id": acc.id, "live_enabled": False}, status=status.HTTP_200_OK)

        # ── Puerta de incubación ──────────────────────────────────────
        # La curva se lee ascendente para que el remuestreo a diario tome el último
        # patrimonio de cada día; si se leyera descendente y se recortara, el tramo
        # que falta sería el más antiguo y la serie quedaría sesgada al presente.
        curva = list(
            PaperEquitySnapshot.objects
            .filter(account=acc).order_by("created_at")
            .values_list("created_at", "equity")[:self._MAX_SNAPSHOTS]
        )
        diarios = incubation.daily_returns_from_curve(
            [int(t.timestamp() * 1000) for t, _ in curva],
            [float(e) for _, e in curva],
        )

        incubation_status = incubation.evaluate(incubation.IncubationFacts(
            days_running=(timezone.now() - acc.started_at).total_seconds() / 86400.0,
            trades_count=acc.trades_count,
            realized_pnl=float(acc.realized_pnl or 0.0),
            decayed=bool(acc.decayed),
            daily_returns=diarios,
        ))
        if not incubation_status["incubated"]:
            return Response(
                {"error": incubation_status["note"],
                 "blocked_by": "incubation",
                 "incubation": incubation_status},
                status=status.HTTP_409_CONFLICT,
            )

        connection = ExchangeConnection.objects.filter(
            id=request.data.get("connection_id"), owner=request.user, is_active=True,
        ).first()
        if connection is None:
            return Response({"error": "Conexión de exchange no encontrada: conéctala primero en Trading."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            cap = float(request.data.get("cap_usd", 100.0))
        except (TypeError, ValueError):
            cap = 100.0
        cap = min(max(cap, 10.0), 10_000.0)

        acc.live_connection = connection
        acc.live_enabled = True
        acc.live_cap_usd = cap
        acc.live_error = ""
        acc.live_disabled_at = None
        acc.save(update_fields=[
            "live_connection", "live_enabled", "live_cap_usd", "live_error",
            "live_disabled_at", "updated_at",
        ])
        return Response({
            "id": acc.id, "live_enabled": True, "live_cap_usd": cap,
            "live_is_testnet": connection.is_testnet,
            "incubation": incubation_status,
        }, status=status.HTTP_200_OK)


class BestStrategiesView(APIView):
    """
    GET /api/strategies/best/ — Mejor estrategia validada de cada activo (la
    campeona por fitness), con su rendimiento en holdout y su track record en
    vivo (paper trading del usuario). Filtro opcional: ?interval=1d.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.reoptimize_strategies import BestStrategiesUseCase

        interval = request.query_params.get("interval")
        return Response(
            BestStrategiesUseCase().execute(owner=request.user, interval=interval),
            status=status.HTTP_200_OK,
        )


class LiveRiskPolicyView(APIView):
    """
    GET/PUT /api/trading/risk-policy/ — Política de riesgo global de la
    ejecución real (OMS): límite de pérdida diaria en USD y límite de
    concentración por activo (% del libro). Ambos bloquean nuevas COMPRAS en
    real (las ventas nunca se bloquean). Incluye el PnL realizado hoy.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.paper_trading import daily_live_realized_pnl
        from core.infrastructure.persistence.models import LiveRiskPolicy

        policy = LiveRiskPolicy.objects.filter(owner=request.user).first()
        return Response({
            "daily_loss_limit_usd": policy.daily_loss_limit_usd if policy else None,
            "max_concentration_pct": policy.max_concentration_pct if policy else None,
            "realized_today_usd": daily_live_realized_pnl(request.user),
        }, status=status.HTTP_200_OK)

    def put(self, request):
        from core.infrastructure.persistence.models import LiveRiskPolicy

        defaults = {}
        if "daily_loss_limit_usd" in request.data:
            raw = request.data.get("daily_loss_limit_usd")
            limit = None
            if raw not in (None, "", 0, "0"):
                try:
                    limit = min(max(abs(float(raw)), 10.0), 100_000.0)
                except (TypeError, ValueError):
                    return Response({"error": "daily_loss_limit_usd debe ser numérico o null."},
                                    status=status.HTTP_400_BAD_REQUEST)
            defaults["daily_loss_limit_usd"] = limit
        if "max_concentration_pct" in request.data:
            raw = request.data.get("max_concentration_pct")
            conc = None
            if raw not in (None, "", 0, "0"):
                try:
                    conc = min(max(abs(float(raw)), 5.0), 100.0)
                except (TypeError, ValueError):
                    return Response({"error": "max_concentration_pct debe ser numérico o null."},
                                    status=status.HTTP_400_BAD_REQUEST)
            defaults["max_concentration_pct"] = conc

        policy, _ = LiveRiskPolicy.objects.update_or_create(
            owner=request.user, defaults=defaults,
        )
        return Response({
            "daily_loss_limit_usd": policy.daily_loss_limit_usd,
            "max_concentration_pct": policy.max_concentration_pct,
        }, status=status.HTTP_200_OK)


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


class AssetDetailInfoView(APIView):
    """
    GET /api/assets/<symbol>/info/ — Información de proyecto de un activo.

    Consolida desde CoinGecko: enlaces (web, whitepaper, twitter, reddit),
    datos de mercado (ATH, suministro) y categorías.
    Requiere autenticación JWT.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, symbol: str):
        from core.infrastructure.external_apis.coingecko_client import (
            CoinGeckoClient,
            CoinGeckoClientError,
        )

        symbol = symbol.upper()
        asset = CryptoAssetModel.objects.filter(symbol=symbol).values("coingecko_id").first()
        if not asset or not asset["coingecko_id"]:
            return Response(
                {"error": f"Activo {symbol} no encontrado o sin coingecko_id."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            data = CoinGeckoClient().get_coin_detail(asset["coingecko_id"])
        except CoinGeckoClientError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        links = data.get("links", {})
        market = data.get("market_data", {})

        homepage = next(
            (u for u in links.get("homepage", []) if u), None
        )
        whitepaper = links.get("whitepaper") or None
        twitter_handle = links.get("twitter_screen_name") or None
        twitter = f"https://twitter.com/{twitter_handle}" if twitter_handle else None
        reddit = links.get("subreddit_url") or None
        telegram_id = links.get("telegram_channel_identifier") or None
        telegram = f"https://t.me/{telegram_id}" if telegram_id else None
        github_repos = (links.get("repos_url") or {}).get("github") or []
        github = next((u for u in github_repos if u), None)

        ath = (market.get("ath") or {}).get("usd")
        ath_date_raw = (market.get("ath_date") or {}).get("usd")
        ath_date = ath_date_raw[:10] if ath_date_raw else None
        circulating_supply = market.get("circulating_supply")
        max_supply = market.get("max_supply")

        categories = [c for c in data.get("categories", []) if c][:5]
        description = (data.get("description") or {}).get("en") or None

        return Response({
            "homepage": homepage,
            "whitepaper": whitepaper,
            "twitter": twitter,
            "reddit": reddit,
            "telegram": telegram,
            "github": github,
            "ath": ath,
            "ath_date": ath_date,
            "circulating_supply": circulating_supply,
            "max_supply": max_supply,
            "categories": categories,
            "description": description,
        }, status=status.HTTP_200_OK)



class AvailableStrategiesView(APIView):
    """
    GET /api/analysis/strategies/ — Lista estrategias disponibles para backtesting.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        strategies = RunBacktestUseCase.get_available_strategies()
        return Response(strategies, status=status.HTTP_200_OK)


# ── Portfolio Views ────────────────────────────────────────────────

class PortfolioRiskView(APIView):
    """
    GET /api/portfolio/risk/ — Riesgo agregado del libro completo del usuario:
    exposición firmada por activo (posiciones manuales + paper + real), VaR/CVaR
    1 día por simulación histórica y stress testing con los peores movimientos
    realmente observados. Datos sobre el almacén OHLCV propio.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120

    def get(self, request):
        from core.application.use_cases.portfolio_risk import PortfolioRiskUseCase

        cache_key = f"portfolio_risk:{request.user.id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = PortfolioRiskUseCase().execute(owner=request.user)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class PortfolioView(APIView):
    """
    GET  /api/portfolio/  — Resumen del portfolio con PnL calculado.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        summary = GetPortfolioUseCase().execute(request.user)
        positions_data = [vars(p) for p in summary.positions]
        return Response(
            {
                "total_invested_usd": summary.total_invested_usd,
                "total_current_value_usd": summary.total_current_value_usd,
                "total_pnl_usd": summary.total_pnl_usd,
                "total_pnl_pct": summary.total_pnl_pct,
                "is_profit": summary.is_profit,
                "long_count": summary.long_count,
                "short_count": summary.short_count,
                "total_long_invested_usd": summary.total_long_invested_usd,
                "total_short_exposure_usd": summary.total_short_exposure_usd,
                "positions": PortfolioPositionSerializer(positions_data, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class TradeListView(APIView):
    """
    GET  /api/portfolio/trades/  — Listar historial de operaciones.
    POST /api/portfolio/trades/  — Registrar nueva operación.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        query_ser = TradeHistoryQuerySerializer(data=request.query_params)
        if not query_ser.is_valid():
            return Response(query_ser.errors, status=status.HTTP_400_BAD_REQUEST)
        q = query_ser.validated_data

        trades = GetTradeHistoryUseCase().execute(
            user=request.user,
            symbol=q.get("symbol", ""),
            trade_type=q.get("trade_type", ""),
            limit=q.get("limit", 50),
        )
        return Response(
            TradeOutputSerializer([vars(t) for t in trades], many=True).data,
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = AddTradeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            trade = AddTradeUseCase().execute(
                user=request.user,
                dto=AddTradeInputDTO(
                    asset_symbol=v["asset_symbol"],
                    trade_type=v["trade_type"],
                    quantity=float(v["quantity"]),
                    price_usd=float(v["price_usd"]),
                    executed_at=v["executed_at"].isoformat(),
                    notes=v.get("notes", ""),
                ),
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            TradeOutputSerializer(vars(trade)).data,
            status=status.HTTP_201_CREATED,
        )


class TradeDetailView(APIView):
    """
    DELETE /api/portfolio/trades/<trade_id>/  — Eliminar una operación.
    """
    permission_classes = [IsAuthenticated]

    def delete(self, request, trade_id: int):
        try:
            DeleteTradeUseCase().execute(user=request.user, trade_id=trade_id)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)


# ── Alerts Views ───────────────────────────────────────────────────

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


# ── Positions (modelo explícito) ──────────────────────────────────────────────

class PositionListView(APIView):
    """
    GET  /api/portfolio/positions/  — Listar posiciones (filtrar por ?status=OPEN|CLOSED).
    POST /api/portfolio/positions/  — Abrir una nueva posición LONG o SHORT.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        query_ser = PositionsQuerySerializer(data=request.query_params)
        if not query_ser.is_valid():
            return Response(query_ser.errors, status=status.HTTP_400_BAD_REQUEST)

        status_filter = query_ser.validated_data.get("status") or None
        summary = GetPositionsUseCase().execute(user=request.user, status=status_filter)

        return Response(
            PositionSummaryOutputSerializer(vars(summary)).data,
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = OpenPositionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            position = OpenPositionUseCase().execute(
                user=request.user,
                dto=OpenPositionInputDTO(
                    asset_symbol=v["asset_symbol"],
                    direction=v["direction"],
                    quantity=float(v["quantity"]),
                    entry_price=float(v["entry_price"]),
                    opened_at=v["opened_at"].isoformat(),
                    label=v.get("label", ""),
                    notes=v.get("notes", ""),
                ),
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            PositionOutputSerializer(vars(position)).data,
            status=status.HTTP_201_CREATED,
        )


class PositionDetailView(APIView):
    """
    PATCH  /api/portfolio/positions/<position_id>/  — Actualizar label.
    DELETE /api/portfolio/positions/<position_id>/  — Eliminar (sólo sin trades).
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, position_id: int):
        serializer = UpdatePositionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        try:
            pos = PositionModel.objects.get(pk=position_id, user=request.user)
        except PositionModel.DoesNotExist:
            return Response({"error": "Posición no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        pos.label = serializer.validated_data["label"]
        pos.save(update_fields=["label", "updated_at"])

        from core.application.use_cases.open_position import _build_position_dto
        from decimal import Decimal
        current_price = Decimal(str(pos.asset.current_price or pos.avg_entry_price))
        dto = _build_position_dto(pos, current_price)
        return Response(PositionOutputSerializer(vars(dto)).data, status=status.HTTP_200_OK)

    def delete(self, request, position_id: int):
        try:
            pos = PositionModel.objects.get(pk=position_id, user=request.user)
        except PositionModel.DoesNotExist:
            return Response({"error": "Posición no encontrada."}, status=status.HTTP_404_NOT_FOUND)

        if pos.trades.exists():
            return Response(
                {"error": "No se puede eliminar una posición que ya tiene trades asociados."},
                status=status.HTTP_409_CONFLICT,
            )
        pos.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PositionAddView(APIView):
    """
    POST /api/portfolio/positions/<position_id>/add/ — Ampliar posición (escalar entrada, AVCO).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, position_id: int):
        serializer = AddToPositionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            position = ScalePositionUseCase().execute(
                user=request.user,
                position_id=position_id,
                dto=AddToPositionInputDTO(
                    quantity=float(v["quantity"]),
                    entry_price=float(v["entry_price"]),
                    executed_at=v["executed_at"].isoformat(),
                    notes=v.get("notes", ""),
                ),
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            PositionOutputSerializer(vars(position)).data,
            status=status.HTTP_200_OK,
        )


class PositionCloseView(APIView):
    """
    POST /api/portfolio/positions/<position_id>/close/ — Cerrar posición parcial o totalmente.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, position_id: int):
        serializer = ClosePositionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        v = serializer.validated_data
        try:
            position = ClosePositionUseCase().execute(
                user=request.user,
                position_id=position_id,
                dto=ClosePositionInputDTO(
                    close_quantity=float(v["close_quantity"]),
                    close_price=float(v["close_price"]),
                    executed_at=v["executed_at"].isoformat(),
                    notes=v.get("notes", ""),
                ),
            )
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            PositionOutputSerializer(vars(position)).data,
            status=status.HTTP_200_OK,
        )


# ── Watchlist ─────────────────────────────────────────────────────────────────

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


# ════════════════════════════════════════════════════════════════════
#  Alertas cuantitativas (motor multi-métrica con disparo por flanco)
# ════════════════════════════════════════════════════════════════════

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


class RiskAttributionView(APIView):
    """
    GET /api/portfolio/risk/attribution/ — Atribución del riesgo del libro:
    reparto del riesgo de cola (CVaR 95%) por posición vía descomposición de
    Euler y separación sistemática/idiosincrásica frente al factor de mercado
    (BTC). Sobre el almacén OHLCV propio.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120

    def get(self, request):
        from core.application.use_cases.risk_attribution import RiskAttributionUseCase

        cache_key = f"risk_attribution:{request.user.id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = RiskAttributionUseCase().execute(owner=request.user)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class DerivativesView(APIView):
    """
    GET /api/analysis/derivatives/?asset_symbol=BTC — Microestructura del
    perpetuo USDⓈ-M del activo: funding anualizado (con veredicto de
    sobrecalentamiento), basis (contango/backwardation) e interés abierto
    (contratos + nocional). Datos de Binance futuros.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120  # segundos — el funding cambia lento; 2 min es de sobra

    def get(self, request):
        from core.application.use_cases.get_derivatives import GetDerivativesUseCase

        symbol = (request.query_params.get("asset_symbol") or "").upper().strip()
        if not symbol:
            return Response({"error": "Falta asset_symbol."}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"derivatives:{symbol}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = GetDerivativesUseCase().execute(asset_symbol=symbol)
        # Solo cacheamos respuestas con datos; los fallos se reintentan enseguida.
        if result.get("available"):
            cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class MethodologyView(APIView):
    """
    GET /api/methodology/ — Nota metodológica publicada: qué mide cada cifra
    propia, bajo qué supuestos y —sobre todo— dónde deja de valer.

    Incluye el estado real del motor: cuántas configuraciones se han evaluado,
    cuál es la campeona y dónde cae su Sharpe frente al que produciría el azar
    con ese mismo número de pruebas. Un Sharpe sin ese número no es
    interpretable, y esa curva es la forma más rápida de enseñarlo.

    Requiere autenticación porque la evidencia incluye la campeona del usuario;
    el texto de las notas es genérico.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300

    def get(self, request):
        from core.application.use_cases.methodology import MethodologyUseCase

        cache_key = f"methodology:{request.user.id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = MethodologyUseCase().execute(owner=request.user)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class ExecutionCostView(APIView):
    """
    GET /api/analysis/execution-cost/?asset_symbol=BTC — Qué cuesta ejecutar en
    este activo a cada tamaño: impacto esperado en puntos básicos y en dinero
    para 1k, 10k, 100k y 1M USD, más el techo por encima del cual la orden deja
    de ser ejecutable en un día.

    Es lo que convierte una señal en una decisión. Un edge de 30 puntos básicos
    es un negocio a 10.000 USD y una pérdida a 1.000.000 en un activo estrecho,
    y es exactamente el mismo edge.

    La respuesta declara su método (`SQRT_IMPACT_MODEL`): es un modelo calibrado
    con volumen y volatilidad observados, NO una lectura del libro de órdenes.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 900  # segundos — se calibra con 30 días; no cambia por minutos

    def get(self, request):
        from core.application.use_cases.execution_cost import ExecutionCostUseCase

        symbol = (request.query_params.get("asset_symbol") or "").upper().strip()
        if not symbol:
            return Response({"error": "Falta asset_symbol."}, status=status.HTTP_400_BAD_REQUEST)

        cache_key = f"execution_cost:{symbol}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = ExecutionCostUseCase().execute(asset_symbol=symbol)
        if result.get("available"):
            cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class MarketRegimeView(APIView):
    """
    GET /api/market/regime/ — Correlaciones cross-asset de la cesta (top por
    capitalización) y clasificador de régimen de mercado (risk-on / risk-off /
    rotación / neutral) combinando correlación media, tendencia de BTC y
    amplitud. Sobre el almacén OHLCV propio.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300  # segundos — correlaciones diarias, se cachea 5 min

    def get(self, request):
        from core.application.use_cases.market_regime import MarketRegimeUseCase

        cache_key = "market_regime"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = MarketRegimeUseCase().execute()
        if result.get("status") == "OK":
            cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class CorrelationMapView(APIView):
    """
    GET /api/market/correlation-map/ — Matriz de correlaciones de la cesta,
    ORDENADA POR CONGLOMERADOS, con el error de estimación de cada celda y el
    cambio respecto a una ventana de referencia que no se solapa.

    Las tres cosas que la diferencian de un mapa de calor cualquiera:

      · **El orden agrupa los parecidos** (mismo recorrido de hojas que la paridad
        de riesgo jerárquica). Alfabético esconde exactamente la estructura de
        bloques que hay que ver.
      · **Cada celda lleva su error.** Con ventana 90 el error típico en el espacio
        de Fisher es de 0,11, así que dos celdas que difieren en menos de eso son
        la misma celda pintada distinta. El cambio solo se marca cuando supera dos
        errores típicos, y se declara que esas marcas NO llevan corrección por
        multiplicidad: sirven para dirigir la mirada, no para afirmar.
      · **El espectro se resume en dos cifras**: qué fracción de la varianza
        explica un único factor común y el número efectivo de apuestas. Es lo que
        traduce la matriz a «cuántos riesgos distintos tengo de verdad».

    Parámetros opcionales: `symbols` (lista separada por comas), `interval`,
    `window`, `reference_window`.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 600  # segundos — la matriz se mueve en días, no en minutos

    def get(self, request):
        from core.application.use_cases.correlation_map import CorrelationMapUseCase

        crudos = (request.query_params.get("symbols") or "").strip()
        simbolos = [s.strip().upper() for s in crudos.split(",") if s.strip()] or None
        interval = (request.query_params.get("interval") or "1h").strip()

        def _entero(nombre, defecto, minimo, maximo):
            try:
                v = int(request.query_params.get(nombre, defecto))
            except (TypeError, ValueError):
                return None
            return v if minimo <= v <= maximo else None

        window = _entero("window", 90, 12, 1000)
        if window is None:
            return Response({"error": "window ha de ser un entero entre 12 y 1000."},
                            status=status.HTTP_400_BAD_REQUEST)
        referencia = request.query_params.get("reference_window")
        if referencia is not None:
            referencia = _entero("reference_window", window, 12, 1000)
            if referencia is None:
                return Response(
                    {"error": "reference_window ha de ser un entero entre 12 y 1000."},
                    status=status.HTTP_400_BAD_REQUEST)

        clave = f"correlation_map:{interval}:{window}:{referencia}:{crudos}"
        cached = cache.get(clave)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = CorrelationMapUseCase().execute(
            symbols=simbolos, interval=interval, window=window,
            reference_window=referencia,
        )
        if result.get("verdict") != "SIN_DATOS":
            cache.set(clave, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class ExecutionWindowView(APIView):
    """
    GET /api/market/execution-window/?asset_symbol=BTC&notional=10000 — ¿Ejecuto
    ahora o espero, y hasta cuándo?

    La otra mitad del problema. Todo el motor trabaja sobre QUÉ comprar; esto
    decide cuánto de ese edge llega a la cuenta, porque una ventaja de 30 puntos
    básicos se la come un diferencial abierto y un libro fino. Las mesas
    institucionales tienen herramientas de pre-trade para esto; el retail no.

    Compone tres cosas archivadas, sin pedir nada a ningún exchange:

      · la **casilla horaria** de la rejilla semanal, con su corrección por
        multiplicidad — el campo `established` dice si la casilla actual sobrevivió
        a ella o es solo una pista;
      · los **eventos programados** derivables por regla y su ventana de contagio;
      · el **coste a tu tamaño**, que puede dominar sobre cualquier consideración
        horaria.

    Es un FILTRO DE EJECUCIÓN, no una señal: no dice qué comprar ni hacia dónde va
    el precio, y una hora tranquila no es una hora en la que suba, es una en la que
    cuesta menos entrar. Si el estudio de estacionalidad no encuentra estructura de
    hora de la semana, el veredicto horario NO se emite y la respuesta lo declara,
    en vez de pintar un semáforo sobre un número que no significa nada.

    La caché es de una hora y se alinea con el comienzo de la hora en curso: el
    veredicto cambia cuando cambia la casilla, no cada minuto.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 3600

    def get(self, request):
        import time

        from core.application.use_cases.execution_window import (
            DEFAULT_NOTIONAL_USD, ExecutionWindowUseCase,
        )
        from core.domain.services import execution_window as ew

        symbol = (request.query_params.get("asset_symbol") or "").upper().strip()
        if not symbol:
            return Response({"error": "Falta asset_symbol."},
                            status=status.HTTP_400_BAD_REQUEST)
        interval = (request.query_params.get("interval") or "1h").strip()

        try:
            notional = float(request.query_params.get("notional",
                                                      DEFAULT_NOTIONAL_USD))
        except (TypeError, ValueError):
            notional = -1.0
        if not 0 < notional <= 1e9:
            return Response(
                {"error": "notional ha de ser un número positivo y razonable."},
                status=status.HTTP_400_BAD_REQUEST)

        try:
            horizonte = int(request.query_params.get(
                "horizon", ew.DEFAULT_HORIZON_HOURS))
            ventana = int(request.query_params.get(
                "window", ew.DEFAULT_WINDOW_HOURS))
        except (TypeError, ValueError):
            return Response({"error": "horizon y window han de ser enteros."},
                            status=status.HTTP_400_BAD_REQUEST)
        if not 6 <= horizonte <= 336 or not 1 <= ventana <= 24:
            return Response(
                {"error": ("horizon entre 6 y 336 horas; window entre 1 y 24.")},
                status=status.HTTP_400_BAD_REQUEST)

        # La clave lleva la hora en curso: dentro de la misma hora el veredicto no
        # cambia, y sin esto la caché devolvería una casilla ya pasada.
        hora = int(time.time() * 1000) // 3_600_000
        clave = (f"execution_window:{symbol}:{interval}:{notional:.0f}:"
                 f"{horizonte}:{ventana}:{hora}")
        cached = cache.get(clave)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        result = ExecutionWindowUseCase().execute(
            asset_symbol=symbol, interval=interval, notional_usd=notional,
            horizon_hours=horizonte, window_hours=ventana,
        )
        if result.get("verdict") != "SIN_DATOS":
            cache.set(clave, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class ExecutionTcaView(APIView):
    """
    GET /api/oms/tca/ — Analítica de coste de ejecución real del usuario:
    slippage medio (bps, con signo de coste, ponderado por nocional), coste
    total, fill rate y desglose por símbolo, sobre la auditoría de órdenes
    reales. Mide la calidad de la ejecución de la promoción paper→real.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 120

    def get(self, request):
        from core.application.use_cases.tca import ExecutionTcaUseCase

        cache_key = f"execution_tca:{request.user.id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = ExecutionTcaUseCase().execute(owner=request.user)
        cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class OhlcvHealthView(APIView):
    """
    GET /api/data/health/ — Salud del almacén histórico OHLCV: completitud,
    frescura y huecos por serie (símbolo+marco) + resumen global. Es la
    observabilidad de la fiabilidad de los datos que alimentan riesgo,
    backtests y la terminal cuantitativa.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 300

    def get(self, request):
        from core.application.use_cases.ohlcv_health import OhlcvHealthUseCase

        cache_key = "ohlcv_health"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = OhlcvHealthUseCase().execute()
        if result.get("status") == "OK":
            cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)


class ExecutionAuditView(APIView):
    """
    GET /api/oms/audit/?limit=50&status=blocked — Rastro de auditoría de la
    ejecución real del usuario: resumen de cumplimiento (recuentos por estado,
    nocional ejecutado, motivos de bloqueo/fallo) + registro cronológico
    detallado de cada intento de orden.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from core.application.use_cases.execution_audit import ExecutionAuditUseCase

        try:
            limit = int(request.query_params.get("limit", 50))
        except (TypeError, ValueError):
            limit = 50
        status_filter = (request.query_params.get("status") or "").strip()
        result = ExecutionAuditUseCase().execute(
            owner=request.user, limit=limit, status_filter=status_filter,
        )
        return Response(result, status=status.HTTP_200_OK)


class LeadLagView(APIView):
    """
    GET /api/market/lead-lag/ — Señales lead-lag de la cesta: qué activos
    adelantan a cuáles (correlación cruzada de retornos a distintos desfases)
    y ranking de liderazgo. Sobre el almacén OHLCV propio.
    """
    permission_classes = [IsAuthenticated]
    _CACHE_TTL = 600  # segundos — relación estructural, se cachea 10 min

    def get(self, request):
        from core.application.use_cases.lead_lag import LeadLagUseCase

        cache_key = "lead_lag"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)
        result = LeadLagUseCase().execute()
        if result.get("status") == "OK":
            cache.set(cache_key, result, self._CACHE_TTL)
        return Response(result, status=status.HTTP_200_OK)
