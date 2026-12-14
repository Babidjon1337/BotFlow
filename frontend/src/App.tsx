import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { AnimatePresence } from 'framer-motion';
import { ShieldAlert } from 'lucide-react';

import { BotCreateSheet } from './components/sheets/BotCreateSheet';
import { BotSwitcher } from './components/sheets/BotSwitcher';
import { BotSettings } from './components/sheets/BotSettings';
import { FunnelLoadStateView } from './components/FunnelLoadStateView';

import { Toast } from './components/Toast';
import { useAppState } from './providers/AppStateProvider';
import { mapApiBot } from './services/botMapper';
import { useBotToggle } from './hooks/useBotToggle';
import { useBotSelectionGuard } from './hooks/useBotSelectionGuard';
import { useServerEvent } from './hooks/useServerEvents';

import {
  loadStoredRoute,
  persistRoute,
  resolveRoute,
} from './routes';
import type { AccountTab, AppRoute } from './routes';
import { AppShell } from './components/shell/AppShell';
import { BotIntegrationsScreen } from './components/screens/BotIntegrationsScreen';
import { BotOverviewScreen } from './components/screens/BotOverviewScreen';
import { BotTariffsScreen } from './components/screens/BotTariffsScreen';
import { AudienceScreen } from './components/screens/AudienceScreen';
import { BroadcastsScreen } from './components/screens/BroadcastsScreen';

type TelegramWebApp = {
  ready?: () => void; expand?: () => void;
  enableClosingConfirmation?: () => void;
  disableClosingConfirmation?: () => void;
  disableVerticalSwipes?: () => void; requestFullscreen?: () => void;
  platform?: string;
  setHeaderColor?: (color: string) => void; setBackgroundColor?: (color: string) => void;
  setBottomBarColor?: (color: string) => void;
  isVersionAtLeast?: (version: string) => boolean;
  close?: () => void;
  safeAreaInset?: { top?: number; bottom?: number; left?: number; right?: number };
  contentSafeAreaInset?: { top?: number; bottom?: number; left?: number; right?: number };
  onEvent?: (eventType: "safeAreaChanged" | "contentSafeAreaChanged", callback: () => void) => void;
  offEvent?: (eventType: "safeAreaChanged" | "contentSafeAreaChanged", callback: () => void) => void;
  BackButton?: { show: () => void; hide: () => void; onClick: (callback: () => void) => void; offClick: (callback: () => void) => void; };
};

const getTelegramWebApp = (): TelegramWebApp | undefined =>
  (window as Window & { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp;

const Build = lazy(() => import('./components/tabs/Build').then(({ Build: Component }) => ({ default: Component })));
const Profile = lazy(() => import('./components/tabs/Profile').then(({ Profile: Component }) => ({ default: Component })));
const Subscription = lazy(() => import('./components/tabs/Subscription').then(({ Subscription: Component }) => ({ default: Component })));
const Home = lazy(() => import('./components/tabs/Home').then(({ Home: Component }) => ({ default: Component })));
const BotManagement = lazy(() => import('./components/tabs/BotManagement').then(({ BotManagement: Component }) => ({ default: Component })));
const AdminStats = lazy(() => import('./components/tabs/AdminStats').then(({ AdminStats: Component }) => ({ default: Component })));

const TabLoading = () => (
  <div className="flex min-h-[240px] w-full items-center justify-center" role="status" aria-label="Загрузка раздела">
    <div className="size-8 animate-spin rounded-full border-2 border-accent border-t-primary" />
  </div>
);

export default function App() {
  const {
    appState,
    setAppState,
    toastMessage,
    setToastMessage,
    toastType,
    setToastType,
    theme,
    toggleTheme,
    setSheet,
    handleCreateBotClick,
    authError,
    funnelLoadState,
    switchingBotId,
    getFunnelWorkspaceGeneration,
    activeTab,
    setActiveTab,
    adminOrigin,
    setAdminOrigin,
  } = useAppState();
  const { toggleBot } = useBotToggle();
  const { requestBotSelection } = useBotSelectionGuard();

  const [route, setRoute] = useState<AppRoute>(() => loadStoredRoute());
  const [openTariffCreateModal, setOpenTariffCreateModal] = useState(false);
  const [isBotCreating, setIsBotCreating] = useState(false);
  const [isKeyboardOpen, setIsKeyboardOpen] = useState(false);
  const [hasFocusedTextField, setHasFocusedTextField] = useState(false);

  const resolvedRoute = appState.isLoading
    ? route
    : resolveRoute(route, Boolean(appState.activeBot), Boolean(appState.isAdmin));
  const previousLegacyTab = useRef(activeTab);
  const routeDrivenLegacyTab = useRef<typeof activeTab | null>(null);

  const goAccountTab = (tab: AccountTab) => {
    if (tab !== 'admin') setAdminOrigin(false);
    setRoute({ level: 'account', tab });
  };
  const goBackFromBot = () => {
    if (adminOrigin && appState.isAdmin) {
      setRoute({ level: 'account', tab: 'admin' });
      setActiveTab('admin_stats');
      setAdminOrigin(false);
      const ownBot = appState.bots[0] || null;
      setAppState(prev => ({ ...prev, activeBot: ownBot }));
      if (ownBot) {
        localStorage.setItem('bot_father_activeBotId', ownBot.id);
      } else {
        localStorage.removeItem('bot_father_activeBotId');
      }
    } else {
      setRoute({ level: 'account', tab: 'bots' });
      setActiveTab('manage');
    }
  };

  useEffect(() => {
    if (!appState.isLoading) persistRoute(resolvedRoute);
  }, [appState.isLoading, resolvedRoute]);

  useEffect(() => {
    if (routeDrivenLegacyTab.current === activeTab) {
      routeDrivenLegacyTab.current = null;
      previousLegacyTab.current = activeTab;
      return;
    }
    if (previousLegacyTab.current === activeTab) return;
    previousLegacyTab.current = activeTab;
    const legacyRoutes = {
      home: { level: 'bot', view: 'overview' },
      build: { level: 'bot', view: 'scenario' },
      flow: { level: 'bot', view: 'scenario' },
      integrations: { level: 'bot', view: 'integrations' },
      profile: { level: 'account', tab: 'profile' },
      subscription: { level: 'account', tab: 'billing' },
      manage: { level: 'account', tab: 'bots' },
      admin_stats: { level: 'account', tab: 'admin' },
    } as const;
    setRoute(legacyRoutes[activeTab]);
  }, [activeTab]);

  useEffect(() => {
    const legacyTab = resolvedRoute.level === 'account'
      ? ({ bots: 'manage', billing: 'subscription', profile: 'profile', admin: 'admin_stats' } as const)[resolvedRoute.tab as 'bots' | 'billing' | 'profile' | 'admin']
      : ({ overview: 'home', scenario: 'build', integrations: 'integrations' } as const)[resolvedRoute.view as 'overview' | 'scenario' | 'integrations'];
    if (!legacyTab || legacyTab === activeTab) return;
    routeDrivenLegacyTab.current = legacyTab;
    setActiveTab(legacyTab);
  }, [activeTab, resolvedRoute, setActiveTab]);

  useEffect(() => {
    const tg = getTelegramWebApp();
    if (tg) {
      tg.ready?.();
      tg.expand?.();
      if (appState.isDirty) {
        tg.enableClosingConfirmation?.();
      } else {
        tg.disableClosingConfirmation?.();
      }
      // Фулскрин только для десктопных клиентов (platform "tdesktop"/"macos"/"windows"):
      // там системных кнопок нет, и приложение занимает всё окно. На мобилке
      // Telegram рисует свои кнопки (закрыть/назад, свернуть) поверх контента,
      // поэтому оставляем обычный режим с хедером. Ширина окна не признак:
      // на ПК Mini App может открыться в маленьком попапе.
      const desktopPlatforms = new Set(['tdesktop', 'macos', 'windows']);
      const isDesktop = desktopPlatforms.has(String(tg.platform || ''));
      if (isDesktop && tg.requestFullscreen && tg.isVersionAtLeast?.('8.0')) {
        try {
          tg.requestFullscreen();
        } catch (error) {
          console.warn('requestFullscreen not supported:', error);
        }
      }
      if (tg.disableVerticalSwipes) tg.disableVerticalSwipes();
      const bgColor = theme === 'dark' ? '#0d0e12' : '#fcfcfd';
      tg.setHeaderColor?.(bgColor);
      tg.setBackgroundColor?.(bgColor);
      tg.setBottomBarColor?.(bgColor);
    }
  }, [theme, appState.isDirty]);

  useEffect(() => {
    const tg = getTelegramWebApp();
    const root = document.documentElement;
    const applyTelegramSafeArea = () => {
      const hasTg = Boolean(tg);
      const desktopPlatforms = new Set(['tdesktop', 'macos', 'windows', 'web', 'weba', 'webk']);
      const platform = String(tg?.platform || '').toLowerCase();
      const isDesktop =
        desktopPlatforms.has(platform) ||
        (typeof window !== 'undefined' && (window.innerWidth >= 1024 || !('ontouchstart' in window)));

      const inset = tg?.contentSafeAreaInset ?? tg?.safeAreaInset;

      // На десктопе системные кнопки Telegram (⋮ и ✕) находятся прямо в правом углу окна.
      // Там нет мобильной «чёлки» или шторки, поэтому верхний отступ (topInset) должен быть 0,
      // чтобы шапка находилась на самом верху на одном уровне с кнопками.
      const topInset = isDesktop ? 0 : (inset?.top ?? 0);

      // Правый отступ для кнопок Telegram: на десктопе резервируем минимум 116px,
      // чтобы элементы шапки гарантированно не перекрывались нативным оверлеем (кнопки ⋮ и ✕).
      const rightInset = Math.max(inset?.right ?? 0, hasTg ? (isDesktop ? 116 : 96) : 0);
      const bottomInset = inset?.bottom ?? 0;
      const leftInset = inset?.left ?? 0;

      root.style.setProperty(`--tg-content-safe-area-inset-top`, `${topInset}px`);
      root.style.setProperty(`--tg-content-safe-area-inset-right`, `${rightInset}px`);
      root.style.setProperty(`--tg-content-safe-area-inset-bottom`, `${bottomInset}px`);
      root.style.setProperty(`--tg-content-safe-area-inset-left`, `${leftInset}px`);
    };

    applyTelegramSafeArea();
    window.addEventListener("resize", applyTelegramSafeArea);
    tg?.onEvent?.("safeAreaChanged", applyTelegramSafeArea);
    tg?.onEvent?.("contentSafeAreaChanged", applyTelegramSafeArea);
    return () => {
      window.removeEventListener("resize", applyTelegramSafeArea);
      tg?.offEvent?.("safeAreaChanged", applyTelegramSafeArea);
      tg?.offEvent?.("contentSafeAreaChanged", applyTelegramSafeArea);
    };
  }, []);

  useEffect(() => {
    const isTextField = (element: Element | null) =>
      element instanceof HTMLElement && Boolean(element.closest('input, textarea, [contenteditable="true"]'));
    const updateFocusState = () => setHasFocusedTextField(isTextField(document.activeElement));
    const deferFocusStateUpdate = () => window.setTimeout(updateFocusState, 0);
    document.addEventListener("focusin", updateFocusState);
    document.addEventListener("focusout", deferFocusStateUpdate);
    return () => {
      document.removeEventListener("focusin", updateFocusState);
      document.removeEventListener("focusout", deferFocusStateUpdate);
    };
  }, []);

  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const updateKeyboardState = () => {
      setIsKeyboardOpen(window.innerWidth < 1024 && window.innerHeight - viewport.height > 120);
    };
    updateKeyboardState();
    viewport.addEventListener("resize", updateKeyboardState);
    return () => viewport.removeEventListener("resize", updateKeyboardState);
  }, []);

  useEffect(() => {
    const isAnyKeyboardActive = isKeyboardOpen || hasFocusedTextField;
    document.documentElement.classList.toggle('app-keyboard-open', isAnyKeyboardActive);
    document.body.classList.toggle('app-keyboard-open', isAnyKeyboardActive);
  }, [isKeyboardOpen, hasFocusedTextField]);

  useEffect(() => {
    const root = document.documentElement;
    // Плавный перекрас всего UI на время переключения темы.
    root.classList.add('theme-anim');
    const timer = window.setTimeout(() => root.classList.remove('theme-anim'), 380);
    if (theme === 'dark') {
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
    }
    return () => window.clearTimeout(timer);
  }, [theme]);

  useEffect(() => {
    const tg = getTelegramWebApp();
    const backButton = tg?.BackButton;
    if (!backButton) return;

    if (appState.activeSheet) {
      backButton.show();
      const handleBack = () => {
        if (appState.activeSheet === 'bot_switcher' && switchingBotId) return;
        if (appState.activeSheet === 'bot_create' && isBotCreating) return;
        setSheet(null);
      };
      backButton.onClick(handleBack);
      return () => {
        backButton.offClick(handleBack);
      };
    }

    if (resolvedRoute.level === 'bot') {
      backButton.show();
      const handleBack = goBackFromBot;
      backButton.onClick(handleBack);
      return () => {
        backButton.offClick(handleBack);
      };
    }

    if (resolvedRoute.level === 'account' && resolvedRoute.tab === 'admin') {
      // Админка управляет кнопкой «Назад» внутри себя
      return;
    }

    backButton.hide();
  }, [appState.activeSheet, appState.activeBot, setSheet, resolvedRoute, switchingBotId, isBotCreating, adminOrigin]);

  // Listen for real-time bot media sync completion via SSE
  useServerEvent<{ botId: number; mediaSyncDone: boolean }>(
    'bot:media_sync_done',
    (data) => {
      if (!data) return;
      setAppState((prev) => {
        const mappedBots = prev.bots.map((b) =>
          String(b.id) === String(data.botId) ? { ...b, mediaSyncDone: data.mediaSyncDone } : b
        );
        const updatedActive =
          prev.activeBot && String(prev.activeBot.id) === String(data.botId)
            ? { ...prev.activeBot, mediaSyncDone: data.mediaSyncDone }
            : prev.activeBot;
        return {
          ...prev,
          bots: mappedBots,
          activeBot: updatedActive,
        };
      });
    }
  );

  // Single debounced fallback on tab focus/visibility change (no continuous setInterval)
  useEffect(() => {
    const activeBotId = appState.activeBot?.id;
    const needsMediaSync = appState.activeBot?.platform !== 'max' && appState.activeBot?.mediaSyncDone === false;
    if (!activeBotId || !needsMediaSync) return;

    let timeoutId: ReturnType<typeof setTimeout> | null = null;
    const checkOnce = async () => {
      if (document.hidden) return;
      try {
        const { apiService } = await import('./services/api');
        const data = await apiService.getBots();
        if (data && data.bots) {
          setAppState((prev) => {
            const mappedBots = data.bots.map(mapApiBot);
            const updatedBot = mappedBots.find(
              (bot) => String(bot.id) === String(prev.activeBot?.id)
            );
            if (updatedBot && updatedBot.mediaSyncDone) {
              return {
                ...prev,
                bots: mappedBots,
                activeBot: updatedBot,
              };
            }
            return prev;
          });
        }
      } catch (error) {
        console.error('Visibility fallback sync check failed', error);
      }
    };

    const handleVisibilityChange = () => {
      if (!document.hidden) {
        if (timeoutId) clearTimeout(timeoutId);
        timeoutId = setTimeout(checkOnce, 600);
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      if (timeoutId) clearTimeout(timeoutId);
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, [appState.activeBot?.id, appState.activeBot?.platform, appState.activeBot?.mediaSyncDone, setAppState]);

  const funnelWorkspaceReady = !appState.activeBot || (
    funnelLoadState.status === 'ready' &&
    String(funnelLoadState.botId) === String(appState.activeBot.id)
  );

  if (appState.isLoading) {
    return (
      <div className="flex h-full w-full items-center justify-center bg-background text-foreground">
        <div className="size-8 animate-spin rounded-full border-2 border-accent border-t-primary" />
      </div>
    );
  }

  if (authError) {
    return (
      <div className="flex h-full w-full flex-col items-center justify-center bg-background px-6 text-center text-foreground">
        <div className="flex max-w-[400px] flex-col items-center rounded-2xl border border-border bg-card p-8 shadow-card">
          <div className="mb-5 flex size-16 items-center justify-center rounded-xl bg-danger-soft">
            <ShieldAlert className="size-8 text-danger" />
          </div>
          <h2 className="text-title-lg font-semibold">Ошибка авторизации</h2>
          <p className="mt-2 text-meta leading-relaxed text-fg-secondary">
            Мы не смогли распознать ваш аккаунт. Откройте главного бота BotFlow и
            нажмите кнопку «Открыть приложение».
          </p>
          <button
            onClick={() => {
              getTelegramWebApp()?.close?.();
            }}
            className="mt-6 h-11 w-full cursor-pointer rounded-md bg-primary font-semibold text-primary-foreground transition-colors hover:bg-primary-hover"
          >
            Закрыть окно
          </button>
        </div>
      </div>
    );
  }

  return (
    <>
      <style>{`
        @media (max-width: 1023px) {
          .action-bar-mobile { bottom: calc(56px + max(env(safe-area-inset-bottom, 0px), var(--tg-content-safe-area-inset-bottom, 0px)) + 12px) !important; }
          .flow-padding { padding-bottom: 0; }
          .app-keyboard-open .action-bar-fixed,
          body.app-keyboard-open .action-bar-fixed {
            display: none !important;
            opacity: 0 !important;
            pointer-events: none !important;
            transform: translateY(140%) !important;
          }
        }
      `}</style>

      <AppShell
        route={resolvedRoute}
        onAccountTab={goAccountTab}
        onBotView={(view) => setRoute({ level: 'bot', view })}
        onBackToBots={goBackFromBot}
        adminOrigin={adminOrigin && Boolean(appState.isAdmin)}
        onOpenBotSettings={() => setSheet('bot_settings')}
        onOpenBotSwitcher={() => setSheet('bot_switcher')}
        activeBot={appState.activeBot}
        isAdmin={Boolean(appState.isAdmin)}
        theme={theme}
        toggleTheme={toggleTheme}
        bottomNavHidden={isKeyboardOpen || hasFocusedTextField}
        isFirstEntry={resolvedRoute.level === 'account' && resolvedRoute.tab === 'bots' && appState.bots.length === 0}
      >
        <Suspense fallback={<TabLoading />}>
          <AnimatePresence mode="wait">
            {resolvedRoute.level === 'account' && resolvedRoute.tab === 'bots' && (
              <BotManagement key="bots" />
            )}
            {resolvedRoute.level === 'account' && resolvedRoute.tab === 'billing' && (
              <Subscription key="billing" />
            )}
            {resolvedRoute.level === 'account' && resolvedRoute.tab === 'profile' && (
              <Profile key="profile" />
            )}
            {resolvedRoute.level === 'account' && resolvedRoute.tab === 'admin' && appState.isAdmin && (
              <AdminStats key="admin" />
            )}
            {resolvedRoute.level === 'bot' && resolvedRoute.view === 'overview' && appState.activeBot && (
              funnelWorkspaceReady ? (
                appState.activeBot.status === 'active'
                  ? <Home key="overview-dashboard" />
                  : <BotOverviewScreen
                      key="overview-checklist"
                      bot={appState.activeBot}
                      subscriptionStatus={appState.subscriptionStatus}
                      onNavigate={(view) => setRoute({ level: 'bot', view })}
                      onPublish={async () => {
                        if (appState.activeBot) await toggleBot(appState.activeBot);
                      }}
                    />
              ) : (
                <FunnelLoadStateView key="overview-state" />
              )
            )}
            {resolvedRoute.level === 'bot' && resolvedRoute.view === 'scenario' && (
              funnelWorkspaceReady ? (
                <Build
                  key="scenario"
                  onNavigateToCreateTariff={() => {
                    setOpenTariffCreateModal(true);
                    setRoute({ level: 'bot', view: 'tariffs' });
                  }}
                />
              ) : (
                <FunnelLoadStateView key="scenario-state" />
              )
            )}
            {resolvedRoute.level === 'bot' && resolvedRoute.view === 'tariffs' && appState.activeBot && (
              <BotTariffsScreen
                key="tariffs"
                bot={appState.activeBot}
                initialOpenCreate={openTariffCreateModal}
                onResetInitialOpenCreate={() => setOpenTariffCreateModal(false)}
              />
            )}
            {resolvedRoute.level === 'bot' && resolvedRoute.view === 'integrations' && appState.activeBot && (
              <BotIntegrationsScreen
                key="integrations"
                bot={appState.activeBot}
              />
            )}
            {resolvedRoute.level === 'bot' && resolvedRoute.view === 'audience' && appState.activeBot && (
              <AudienceScreen
                key="audience"
                bot={appState.activeBot}
                onNavigateToBroadcasts={() => setRoute({ level: 'bot', view: 'broadcasts' })}
              />
            )}
            {resolvedRoute.level === 'bot' && resolvedRoute.view === 'broadcasts' && appState.activeBot && (
              <BroadcastsScreen
                key="broadcasts"
                bot={appState.activeBot}
              />
            )}
          </AnimatePresence>
        </Suspense>
      </AppShell>

      {/* Sheets */}
      <AnimatePresence>
        {appState.activeSheet === 'bot_settings' && (
          <BotSettings
            key="bot_settings"
            appState={appState}
            onClose={() => setSheet(null)}
            onSave={() => {
              setAppState(prev => ({ ...prev }));
            }}
          />
        )}
        {appState.activeSheet === 'bot_create' && (
          <BotCreateSheet
            key="bot_create"
            onClose={() => {
              if (!isBotCreating) setSheet(null);
            }}
            onBusyChange={setIsBotCreating}
            onError={setToastMessage}
            onCreate={async (botData) => {
              const sourceWorkspaceGeneration = getFunnelWorkspaceGeneration();
              const { apiService } = await import('./services/api');
              const createdBot = await apiService.createBot(botData);
              const newBot = {
                id: String(createdBot.id),
                name: createdBot.displayName || 'Без имени',
                username: createdBot.username || '@unknown',
                status: 'inactive' as const,
                usersCount: 0,
                isTokenLocked: false,
                paymentProvider: createdBot.paymentProvider,
                hasPaymentCredentials: createdBot.hasPaymentCredentials === true,
                tokenPreview: createdBot.tokenPreview,
                paymentCredentialsPreview: createdBot.paymentCredentialsPreview,
                offerUrl: createdBot.offerUrl,
                offerInstallments: createdBot.offerInstallments,
                funnelComplete: false,
                mediaSyncDone: false,
                botUrl: createdBot.botUrl,
              };
              const canActivateCreatedBot = getFunnelWorkspaceGeneration() === sourceWorkspaceGeneration;
              setAppState(prev => ({
                ...prev,
                activeBot: canActivateCreatedBot ? newBot : prev.activeBot,
                bots: [...prev.bots, newBot],
                isDirty: canActivateCreatedBot ? false : prev.isDirty,
              }));
              setSheet(null);
              if (canActivateCreatedBot) {
                setRoute({ level: 'bot', view: 'scenario' });
                setToastMessage('Бот создан. Подключите платформу и заполните сценарий.');
              } else {
                setToastMessage('Бот создан и добавлен в список.');
              }
            }}
          />
        )}
        {appState.activeSheet === 'bot_switcher' && (
          <BotSwitcher
            key="bot_switcher"
            bots={appState.bots}
            activeBotId={appState.activeBot?.id}
            switchingBotId={switchingBotId}
            selectionDisabled={Boolean(
              appState.activeBot &&
              !funnelWorkspaceReady &&
              funnelLoadState.status !== 'error'
            )}
            onClose={() => setSheet(null)}
            onAddBot={handleCreateBotClick}
            onSelect={(id) => {
              const targetBot = appState.bots.find(bot => String(bot.id) === String(id));
              if (!targetBot) return;
              requestBotSelection(targetBot, {
                onSelected: () => {
                  setSheet(null);
                  setRoute({ level: 'bot', view: 'overview' });
                },
              });
            }}
            onToggleStatus={async (id) => {
              const bot = appState.bots.find(item => item.id === id);
              if (bot) {
                await toggleBot(bot);
              }
            }}
          />
        )}
      </AnimatePresence>

      {toastMessage && (
        <Toast message={toastMessage} type={toastType} onClose={() => { setToastMessage(null); setTimeout(() => setToastType('success'), 300); }} />
      )}

    </>
  );
}
