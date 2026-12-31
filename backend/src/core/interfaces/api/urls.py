"""
interfaces/api/urls.py — Enrutador de la API REST.

Define las URLs de los endpoints de la aplicación.
Cada URL apunta a un View que delega en un caso de uso.

Convención REST aplicada:
  - Recursos en plural y minúsculas
  - Verbos HTTP para las operaciones (GET, POST, PUT, DELETE)
  - Sin verbos en la URL (/api/auth/login, no /api/login-user)
"""

from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from core.interfaces.api import views
from core.interfaces.api import admin_views
from core.interfaces.api import auth_views
from core.interfaces.api import onchain_views
from core.interfaces.api import trading_views
from core.interfaces.api import strategy_views
from core.interfaces.api import execution_views
from core.interfaces.api import portfolio_views
from core.interfaces.api import alert_views
from core.interfaces.api import capacity_views

urlpatterns = [
    # ── Health ─────────────────────────────────────────────────────
    path("health/", views.HealthCheckView.as_view(), name="health-check"),
    # El historial de lo que la salud vio. `health/` dice el estado del
    # instante; esto dice desde cuándo y cuánto duró, que es la pregunta que
    # importa cuando algo lleva roto un rato sin que nadie mirara.
    path("incidents/", views.IncidentsView.as_view(), name="incidents"),

    # ── Auth — Registro y login ─────────────────────────────────────
    path("auth/register/", auth_views.RegisterView.as_view(), name="auth-register"),
    path("auth/login/", auth_views.LoginView.as_view(), name="auth-login"),
    path("auth/logout/", auth_views.LogoutView.as_view(), name="auth-logout"),
    path("auth/me/", auth_views.MeView.as_view(), name="auth-me"),

    # Renovar access_token usando refresh_token (SimpleJWT built-in)
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),

    # ── Auth — Verificación de email ───────────────────────────────
    path("auth/verify-email/", auth_views.VerifyEmailView.as_view(), name="auth-verify-email"),
    path(
        "auth/verify-email/resend/",
        auth_views.ResendVerificationEmailView.as_view(),
        name="auth-verify-email-resend",
    ),

    # ── Auth — Recuperación de contraseña ──────────────────────────
    path(
        "auth/password-reset/",
        auth_views.PasswordResetRequestView.as_view(),
        name="auth-password-reset",
    ),
    path(
        "auth/password-reset/confirm/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),

    # ── Auth — Cambio de contraseña (autenticado) ──────────────────
    path(
        "auth/change-password/",
        auth_views.ChangePasswordView.as_view(),
        name="auth-change-password",
    ),
    # ── Auth — Cambio de email (con verificación al nuevo correo) ──
    path(
        "auth/change-email/",
        auth_views.ChangeEmailRequestView.as_view(),
        name="auth-change-email",
    ),
    path(
        "auth/change-email/confirm/",
        auth_views.ChangeEmailConfirmView.as_view(),
        name="auth-change-email-confirm",
    ),
    path(
        "auth/delete-account/",
        auth_views.DeleteAccountView.as_view(),
        name="auth-delete-account",
    ),
    # ── Auth — 2FA (TOTP / Google Authenticator) ───────────────────
    path("auth/2fa/setup/", auth_views.Setup2FAView.as_view(), name="auth-2fa-setup"),
    path("auth/2fa/enable/", auth_views.Enable2FAView.as_view(), name="auth-2fa-enable"),
    path("auth/2fa/disable/", auth_views.Disable2FAView.as_view(), name="auth-2fa-disable"),
    path("auth/2fa/login/", auth_views.Verify2FALoginView.as_view(), name="auth-2fa-login"),
    path(
        "auth/2fa/recovery-codes/",
        auth_views.Regenerate2FARecoveryCodesView.as_view(),
        name="auth-2fa-recovery-codes",
    ),

    # ── Assets ──────────────────────────────────────────────────────
    path("assets/", views.AssetListView.as_view(), name="asset-list"),
    path("assets/sparklines/", views.AssetSparklinesView.as_view(), name="asset-sparklines"),
    path("assets/<str:symbol>/info/", views.AssetDetailInfoView.as_view(), name="asset-detail-info"),
    path("assets/<str:symbol>/confluence/", views.ConfluenceCardView.as_view(), name="asset-confluence"),
    path("assets/<str:symbol>/ohlcv/", views.AssetOhlcvView.as_view(), name="asset-ohlcv"),

    # ── Analysis ────────────────────────────────────────────────────
    path("analysis/run/", views.RunAnalysisView.as_view(), name="analysis-run"),
    path("analysis/calculate/", views.CalculateAnalysisView.as_view(), name="analysis-calculate"),
    path("analysis/signals/", views.SignalsDashboardView.as_view(), name="analysis-signals"),
    path("analysis/mtf/", views.MtfConfluenceView.as_view(), name="analysis-mtf"),
    path("analysis/levels/", views.PriceStructureView.as_view(), name="analysis-levels"),
    path("analysis/quant/", views.QuantSnapshotView.as_view(), name="analysis-quant"),
    path("analysis/derivatives/", execution_views.DerivativesView.as_view(), name="analysis-derivatives"),
    path("analysis/execution-cost/", execution_views.ExecutionCostView.as_view(), name="analysis-execution-cost"),
    path("methodology/", execution_views.MethodologyView.as_view(), name="methodology"),
    path("market/regime/", execution_views.MarketRegimeView.as_view(), name="market-regime"),
    path("market/correlation-map/", execution_views.CorrelationMapView.as_view(),
         name="market-correlation-map"),
    path("market/execution-window/", execution_views.ExecutionWindowView.as_view(),
         name="market-execution-window"),
    path("market/lead-lag/", execution_views.LeadLagView.as_view(), name="market-lead-lag"),
    path("oms/tca/", execution_views.ExecutionTcaView.as_view(), name="oms-tca"),
    path("data/health/", execution_views.OhlcvHealthView.as_view(), name="data-health"),
    path("oms/audit/", execution_views.ExecutionAuditView.as_view(), name="oms-audit"),
    path("analysis/predict/", views.PredictPriceView.as_view(), name="analysis-predict"),
    path("analysis/predictions/", views.PredictionTrackRecordView.as_view(), name="analysis-predictions"),
    path("analysis/predictions/monitoring/", views.PredictionMonitoringView.as_view(), name="analysis-predictions-monitoring"),
    path("analysis/confluence/", views.ConfluenceView.as_view(), name="analysis-confluence"),
    path("analysis/patterns/", views.DetectPatternsView.as_view(), name="analysis-patterns"),
    path("analysis/backtest/", strategy_views.RunBacktestView.as_view(), name="analysis-backtest"),
    path(
        "analysis/backtest/robust/",
        strategy_views.RobustBacktestLaunchView.as_view(),
        name="analysis-backtest-robust",
    ),
    path(
        "analysis/backtest/robust/compare/",
        strategy_views.RobustBacktestCompareView.as_view(),
        name="analysis-backtest-robust-compare",
    ),
    path(
        "analysis/backtest/robust/<str:job_id>/",
        strategy_views.RobustBacktestStatusView.as_view(),
        name="analysis-backtest-robust-status",
    ),
    path("analysis/strategies/", views.AvailableStrategiesView.as_view(), name="analysis-strategies"),

    # ── Generador genético de estrategias (Módulo 2) ────────────────
    path(
        "strategies/generate/",
        strategy_views.StrategyGenerateLaunchView.as_view(),
        name="strategies-generate",
    ),
    path(
        "strategies/generate/<str:job_id>/",
        strategy_views.StrategyGenerateStatusView.as_view(),
        name="strategies-generate-status",
    ),
    path(
        "strategies/robustness/",
        strategy_views.SpecRobustnessLaunchView.as_view(),
        name="strategies-robustness",
    ),
    path(
        "strategies/robustness/<str:job_id>/",
        strategy_views.SpecRobustnessStatusView.as_view(),
        name="strategies-robustness-status",
    ),
    path(
        "strategies/",
        strategy_views.SavedStrategiesListView.as_view(),
        name="strategies-saved-list",
    ),
    path(
        "strategies/signals/recent/",
        strategy_views.RecentSignalEventsView.as_view(),
        name="strategies-signals-recent",
    ),
    path(
        "strategies/compare/",
        strategy_views.StrategyCompareView.as_view(),
        name="strategies-compare",
    ),
    path(
        "strategies/<int:strategy_id>/dossier/",
        strategy_views.StrategyDossierView.as_view(),
        name="strategies-dossier",
    ),
    path(
        "strategies/<int:strategy_id>/capacity-alpha/",
        capacity_views.StrategyCapacityAlphaView.as_view(),
        name="strategies-capacity-alpha",
    ),
    path(
        "strategies/<int:strategy_id>/monitor/",
        strategy_views.StrategyMonitorView.as_view(),
        name="strategies-monitor",
    ),
    path(
        "strategies/<int:strategy_id>/signal/",
        strategy_views.StrategySignalView.as_view(),
        name="strategies-signal",
    ),
    path(
        "strategies/paper/",
        strategy_views.PaperTradingView.as_view(),
        name="strategies-paper",
    ),
    path(
        "strategies/paper/<int:account_id>/",
        strategy_views.PaperTradingDetailView.as_view(),
        name="strategies-paper-detail",
    ),
    path(
        "strategies/paper/<int:account_id>/live/",
        strategy_views.PaperLivePromotionView.as_view(),
        name="strategies-paper-live",
    ),
    path(
        "strategies/paper/<int:account_id>/live/orders/",
        strategy_views.PaperLiveOrdersView.as_view(),
        name="strategies-paper-live-orders",
    ),
    path(
        "strategies/best/",
        strategy_views.BestStrategiesView.as_view(),
        name="strategies-best",
    ),
    path(
        "strategies/portfolio/",
        strategy_views.StrategyPortfolioView.as_view(),
        name="strategies-portfolio",
    ),

    # ── Market Intelligence ─────────────────────────────────────────
    path("market/overview/", views.MarketOverviewView.as_view(), name="market-overview"),
    path("market/fx/", views.FxRatesView.as_view(), name="market-fx"),
    path("blockchain/metrics/", onchain_views.BlockchainMetricsView.as_view(), name="blockchain-metrics"),
    path("blockchain/multichain/", onchain_views.MultiChainStatsView.as_view(), name="blockchain-multichain"),
    path("blockchain/wallet/", onchain_views.WalletOverviewView.as_view(), name="blockchain-wallet"),
    path("blockchain/pulse/", onchain_views.OnChainMarketPulseView.as_view(), name="blockchain-pulse"),
    path("blockchain/wallet/dossier/", onchain_views.WalletDossierView.as_view(), name="blockchain-wallet-dossier"),
    path("blockchain/wallet/chains/", onchain_views.WalletChainsView.as_view(), name="blockchain-wallet-chains"),
    path("blockchain/wallet/history/", onchain_views.WalletBalanceHistoryView.as_view(), name="blockchain-wallet-history"),
    path("blockchain/health/", onchain_views.ChainHealthView.as_view(), name="blockchain-health"),
    path("blockchain/history/", onchain_views.ChainMetricHistoryView.as_view(), name="blockchain-history"),
    path("blockchain/movements/", onchain_views.WhaleMovementsView.as_view(), name="blockchain-movements"),
    path("blockchain/forensics/flow/", onchain_views.OnChainFlowTraceView.as_view(), name="blockchain-forensics-flow"),
    path("blockchain/forensics/concentration/", onchain_views.OnChainConcentrationView.as_view(), name="blockchain-forensics-concentration"),
    path("blockchain/forensics/fingerprint/", onchain_views.OnChainFingerprintView.as_view(), name="blockchain-forensics-fingerprint"),
    path("blockchain/forensics/risk/", onchain_views.OnChainRiskScoreView.as_view(), name="blockchain-forensics-risk"),
    path("blockchain/forensics/approvals/", onchain_views.OnChainApprovalsView.as_view(), name="blockchain-forensics-approvals"),
    path("blockchain/forensics/entity/", onchain_views.OnChainEntityGraphView.as_view(), name="blockchain-forensics-entity"),
    path("blockchain/forensics/token-safety/", onchain_views.OnChainTokenSafetyView.as_view(), name="blockchain-forensics-token-safety"),
    path("blockchain/forensics/dossier/", onchain_views.OnChainAddressDossierView.as_view(), name="blockchain-forensics-dossier"),
    path("blockchain/forensics/wash-trading/", onchain_views.OnChainWashTradingView.as_view(), name="blockchain-forensics-wash-trading"),
    path("blockchain/pressure/", onchain_views.OnChainPressureView.as_view(), name="blockchain-pressure"),
    path("blockchain/smartmoney/", onchain_views.SmartMoneyView.as_view(), name="blockchain-smartmoney"),
    path("blockchain/watchlist/", onchain_views.AddressWatchlistView.as_view(), name="blockchain-watchlist"),
    path("blockchain/watchlist/<int:watch_id>/", onchain_views.AddressWatchlistItemView.as_view(), name="blockchain-watchlist-item"),
    # ── Trading real multi-exchange (ccxt, manual, testnet por defecto) ──
    path("trading/risk-policy/", strategy_views.LiveRiskPolicyView.as_view(), name="trading-risk-policy"),
    path("trading/connections/", trading_views.TradingConnectionsView.as_view(), name="trading-connections"),
    path("trading/connections/<int:connection_id>/", trading_views.TradingConnectionDetailView.as_view(), name="trading-connection-detail"),
    path("trading/connections/<int:connection_id>/balance/", trading_views.TradingBalanceView.as_view(), name="trading-balance"),
    path("trading/connections/<int:connection_id>/orders/", trading_views.TradingOrdersView.as_view(), name="trading-orders"),
    path("trading/connections/<int:connection_id>/orders/cancel/", trading_views.TradingCancelOrderView.as_view(), name="trading-cancel-order"),

    path("notifications/", views.NotificationsView.as_view(), name="notifications"),
    path("notifications/seen/", views.NotificationsSeenView.as_view(), name="notifications-seen"),
    path("news/", views.NewsFeedView.as_view(), name="news-feed"),
    path("push/public-key/", views.PushPublicKeyView.as_view(), name="push-public-key"),
    path("push/subscribe/", views.PushSubscriptionView.as_view(), name="push-subscribe"),
    path("news/globe/", views.NewsGlobeView.as_view(), name="news-globe"),
    path("market/history/", views.OhlcvCoverageView.as_view(), name="market-history"),
    path("market/history/backfill/", views.OhlcvBackfillView.as_view(), name="market-history-backfill"),

    # ── Admin ───────────────────────────────────────────────────────
    path("admin/users/", admin_views.AdminUserListView.as_view(), name="admin-user-list"),
    path("admin/users/<int:user_id>/", admin_views.AdminUserDetailView.as_view(), name="admin-user-detail"),
    path(
        "admin/users/<int:user_id>/resend-verification/",
        admin_views.AdminResendVerificationView.as_view(),
        name="admin-user-resend-verification",
    ),
    path("admin/market/sync/", admin_views.AdminMarketSyncView.as_view(), name="admin-market-sync"),

    # ── Portfolio ────────────────────────────────────────────────────
    path("portfolio/risk/", portfolio_views.PortfolioRiskView.as_view(), name="portfolio-risk"),
    path("portfolio/risk/attribution/", execution_views.RiskAttributionView.as_view(), name="portfolio-risk-attribution"),
    path("portfolio/", portfolio_views.PortfolioView.as_view(), name="portfolio-summary"),
    path("portfolio/trades/", portfolio_views.TradeListView.as_view(), name="portfolio-trades"),
    path("portfolio/trades/<int:trade_id>/", portfolio_views.TradeDetailView.as_view(), name="portfolio-trade-detail"),

    # ── Portfolio — Posiciones explícitas ────────────────────────────
    path("portfolio/export/", views.PortfolioExportView.as_view(), name="portfolio-export"),
    path("portfolio/positions/", portfolio_views.PositionListView.as_view(), name="position-list"),
    path("portfolio/positions/<int:position_id>/", portfolio_views.PositionDetailView.as_view(), name="position-detail"),
    path("portfolio/positions/<int:position_id>/add/", portfolio_views.PositionAddView.as_view(), name="position-add"),
    path("portfolio/positions/<int:position_id>/close/", portfolio_views.PositionCloseView.as_view(), name="position-close"),

    # ── Alerts ───────────────────────────────────────────────────────
    path("alerts/", alert_views.AlertListView.as_view(), name="alert-list"),
    path("alerts/<int:alert_id>/", alert_views.AlertDetailView.as_view(), name="alert-detail"),
    path("alerts/<int:alert_id>/toggle/", alert_views.AlertToggleView.as_view(), name="alert-toggle"),
    path("quant-alerts/", alert_views.QuantAlertListView.as_view(), name="quant-alert-list"),
    path("quant-alerts/firings/", alert_views.QuantAlertFiringsView.as_view(), name="quant-alert-firings"),
    path("quant-alerts/<int:alert_id>/", alert_views.QuantAlertDetailView.as_view(), name="quant-alert-detail"),

    # ── Watchlist ────────────────────────────────────────────────────
    path("watchlist/", alert_views.WatchlistView.as_view(), name="watchlist-list"),
    path("watchlist/<str:symbol>/", alert_views.WatchlistItemView.as_view(), name="watchlist-detail"),
]
