"""
strategy_views.py — Del backtest a la cuenta en papel: estrategias y su prueba.

Agrupa el ciclo completo de una estrategia antes de que toque capital real:
backtest simple y robusto, generación y comparación, robustez de un spec,
estrategias guardadas, dossier de auditoría, monitorización y señales, la cuenta
en papel con su detalle y su cartera, las órdenes espejo de la promoción a real, y
la política de riesgo del OMS.

Por qué este bloque junto
─────────────────────────
Porque es un embudo, no una lista: una estrategia se genera, se valida con walk
forward y Monte Carlo, se guarda si pasa el gating, se incuba en papel, y solo
entonces puede promocionarse a dinero real. Las 21 vistas son fases de ese mismo
recorrido, y la puerta del final —`PaperLivePromotionView`, con su 409 que detalla
qué requisito falta y cuánto queda— solo se entiende junto a lo que la precede.

Cómo se movió
─────────────
Verbatim, con el procedimiento de `auth_views.py` y `onchain_views.py`: rangos del
AST, imports deducidos de los nombres que el bloque usa de verdad —con sus
alias—, y un verificador que comprueba que cada clase sale byte a byte idéntica.
Lo único que no es traslado literal es este docstring.
"""


from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from django.core.cache import cache
from core.interfaces.api.serializers import (
    RobustBacktestRequestSerializer,
    RobustCompareRequestSerializer,
    StrategyGenerateRequestSerializer,
    SpecRobustnessRequestSerializer,
    BacktestRequestSerializer,
)
from core.application.use_cases.run_backtest import RunBacktestUseCase
from core.application.dto.asset_dto import BacktestRequestDTO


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
