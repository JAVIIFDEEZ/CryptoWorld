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
    CalculateAnalysisSerializer,
    SignalsRequestSerializer,
    PredictionRequestSerializer,
    PatternsRequestSerializer,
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


