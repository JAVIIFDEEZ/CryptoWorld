"""
execution_views.py — Analítica de ejecución y de régimen: el coste de operar.

Agrupa las vistas que responden a «cuánto cuesta entrar y salir, y en qué
condiciones estoy operando»: coste de ejecución y TCA, la ventana horaria con
mejor liquidez, la auditoría de cumplimiento, el régimen de mercado, el mapa de
correlaciones, el adelanto-retardo entre activos, la atribución de riesgo, los
derivados, la salud del almacén de velas y la metodología publicada.

Por qué este bloque junto
─────────────────────────
Porque todas miden lo mismo desde ángulos distintos: la diferencia entre el
retorno de un backtest y el que se cobra de verdad. El coste de impacto, la hora a
la que se cruza, el régimen en el que la señal se calculó y la correlación con lo
que ya se tiene en cartera son las cuatro formas en que una ventaja medida se
convierte en una ventaja menor —o en ninguna.

`MethodologyView` entra aquí a propósito: publica los supuestos de todos estos
cálculos, y una cifra de coste sin sus supuestos al lado no es auditable.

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
from django.core.cache import cache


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
