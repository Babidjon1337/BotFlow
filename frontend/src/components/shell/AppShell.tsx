import { useCallback, useEffect, useRef, type ReactNode } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { BOT_VIEWS } from '../../routes';
import type { AccountTab, AppRoute, BotView } from '../../routes';
import { cn } from '../../lib/utils';
import { Sidebar } from './Sidebar';
import { BottomNav } from './BottomNav';
import { TopBar } from './TopBar';
import { BOT_VIEW_ICONS } from './navModel';
import type { BotConfig } from '../../types';

/** Локальные тона разделов бота (DS v2 §5): Обзор blue, Сценарий cyan, Продажи green, Рассылки orange. Legacy clients/analytics алиасятся на overview. */
const BOT_VIEW_TONES: Record<BotView, string> = {
  overview: 'nav-tone-blue',
  integrations: 'nav-tone-green',
  scenario: 'nav-tone-cyan',
  tariffs: 'nav-tone-blue',
  audience: 'nav-tone-indigo',
  broadcasts: 'nav-tone-orange',
  clients: 'nav-tone-blue',
  analytics: 'nav-tone-indigo',
};

function revealBotTab(nav: HTMLElement, button: Element) {
  const rail = nav.getBoundingClientRect();
  const tab = button.getBoundingClientRect();
  const gap = 10;
  if (tab.left < rail.left + gap) {
    nav.scrollBy({ left: tab.left - rail.left - gap, behavior: 'instant' });
  } else if (tab.right > rail.right - gap) {
    nav.scrollBy({ left: tab.right - rail.right + gap, behavior: 'instant' });
  }
}

interface AppShellProps {
  route: AppRoute;
  onAccountTab: (tab: AccountTab) => void;
  onBotView: (view: BotView) => void;
  onBackToBots: () => void;
  onOpenBotSettings: () => void;
  onOpenBotSwitcher: () => void;
  activeBot: BotConfig | null;
  adminOrigin?: boolean;
  isAdmin: boolean;
  theme: 'light' | 'dark';
  toggleTheme: () => void;
  bottomNavHidden?: boolean;
  isFirstEntry?: boolean;
  children: ReactNode;
}

export function AppShell({
  route,
  onAccountTab,
  onBotView,
  onBackToBots,
  onOpenBotSettings,
  onOpenBotSwitcher,
  activeBot,
  adminOrigin,
  isAdmin,
  theme,
  toggleTheme,
  bottomNavHidden,
  isFirstEntry = false,
  children,
}: AppShellProps) {
  const botNavRef = useRef<HTMLElement>(null);
  const resetScrollForScreen = useCallback((screen: HTMLDivElement | null) => {
    // AnimatePresence keeps the previous route mounted for its exit transition.
    // Reset when the next route actually mounts, not on unrelated modal updates.
    const scroller = screen?.closest<HTMLElement>('[data-app-scroll-container]');
    if (scroller) scroller.scrollTop = 0;
  }, []);
  const activeBotView = route.level === 'bot' ? route.view : undefined;
  useEffect(() => {
    const nav = botNavRef.current;
    const wrapper = nav?.parentElement;
    if (!nav || !wrapper) return;

    const refreshEdges = () => {
      wrapper.dataset.canScrollStart = String(nav.scrollLeft > 2);
      wrapper.dataset.canScrollEnd = String(nav.scrollWidth - nav.clientWidth - nav.scrollLeft > 2);
    };
    const revealActive = () => {
      const active = nav.querySelector('[aria-current="page"]');
      if (active && nav.scrollWidth > nav.clientWidth) revealBotTab(nav, active);
      refreshEdges();
    };

    // Don't follow the active tab on every scroll: swiping should reveal the other tabs.
    nav.addEventListener('scroll', refreshEdges, { passive: true });
    const resize = new ResizeObserver(revealActive);
    resize.observe(nav);
    revealActive();
    return () => {
      nav.removeEventListener('scroll', refreshEdges);
      resize.disconnect();
    };
  }, [activeBotView]);

  return (
    <div className="flex h-full w-full overflow-hidden bg-background text-foreground">
      {!isFirstEntry && (
        <Sidebar
          route={route}
          onAccountTab={onAccountTab}
          isAdmin={isAdmin}
          theme={theme}
          toggleTheme={toggleTheme}
        />
      )}

      <div className={cn('flex min-h-0 min-w-0 flex-1 flex-col', !isFirstEntry && 'lg:ml-[248px]')}>
        {!isFirstEntry && (
          <TopBar
            route={route}
            activeBot={activeBot}
            adminOrigin={adminOrigin}
            onBackToBots={onBackToBots}
            onOpenBotSettings={onOpenBotSettings}
            onOpenBotSwitcher={onOpenBotSwitcher}
          />
        )}

        {route.level === 'bot' && (
          <div className="group/bot-rail relative min-w-0 shrink-0 bg-card">
            <nav
              aria-label="Разделы бота"
              ref={botNavRef}
              onFocus={(event) => {
                if (event.target instanceof HTMLButtonElement && event.target.matches(':focus-visible')) {
                  revealBotTab(event.currentTarget, event.target);
                }
              }}
              className="flex min-w-0 items-center gap-1 overflow-x-auto overscroll-x-contain border-b border-border bg-card px-2.5 py-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:gap-1.5 md:px-3 md:py-2 md:[scrollbar-width:thin] md:[&::-webkit-scrollbar]:block lg:px-8"
            >
              {BOT_VIEWS.map(view => {
                const active = route.view === view.id;
                const disabled = Boolean(view.comingSoon);
                const Icon = BOT_VIEW_ICONS[view.id];

                return (
                  <button
                    key={view.id}
                    type="button"
                    disabled={disabled}
                    onClick={() => !disabled && onBotView(view.id)}
                    aria-current={active ? 'page' : undefined}
                    className={cn(
                      'group nav-tone relative flex min-w-11 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-xl px-2 py-1.5 text-xs select-none transition-colors duration-200 focus-visible:z-10 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring max-md:min-h-11 md:min-w-0 md:gap-2 md:px-3.5 md:text-sm md:transition-all',
                      BOT_VIEW_TONES[view.id] ?? 'nav-tone',
                      active
                        ? 'font-bold text-foreground shadow-2xs md:scale-[1.05]'
                        : 'font-medium text-fg-secondary hover:bg-muted/60 hover:text-foreground active:scale-[0.98]',
                      disabled && 'cursor-not-allowed opacity-50 hover:bg-transparent',
                    )}
                  >
                    {active && (
                      <motion.span
                        layoutId="bot-nav-active-pill"
                        className="absolute inset-0 rounded-xl"
                        style={{
                          backgroundColor: 'var(--nav-tone-soft)',
                          border: '1.5px solid var(--nav-tone)',
                        }}
                        transition={{ type: 'spring', stiffness: 500, damping: 35 }}
                        aria-hidden
                      />
                    )}

                    {Icon && (
                      <Icon
                        aria-hidden="true"
                        className={cn(
                          'relative z-10 size-3.5 shrink-0 transition-transform duration-200 md:size-4',
                          active ? 'scale-110' : 'opacity-70 group-hover:opacity-100 group-hover:scale-105'
                        )}
                        style={active ? { color: 'var(--nav-tone)' } : undefined}
                      />
                    )}

                    <span className="relative z-10 whitespace-nowrap">
                      {view.label}
                      {disabled && (
                        <span className="ml-1.5 rounded-full bg-muted px-1.5 py-px text-[10px] text-fg-tertiary">
                          скоро
                        </span>
                      )}
                    </span>
                  </button>
                );
              })}
            </nav>
            <span aria-hidden="true" className="pointer-events-none absolute inset-y-px left-0 hidden w-3 bg-linear-to-r from-card to-card/0 group-data-[can-scroll-start=true]/bot-rail:block md:!hidden" />
            <span aria-hidden="true" className="pointer-events-none absolute inset-y-px right-0 hidden w-2.5 bg-linear-to-l from-card to-card/0 group-data-[can-scroll-end=true]/bot-rail:block md:!hidden" />
          </div>
        )}

        {(() => {
          const isBroadcasts = route.level === 'bot' && route.view === 'broadcasts';
          return (
            <main
              data-app-scroll-container
              className={cn(
                'min-h-0 min-w-0 flex-1',
                isBroadcasts ? 'overflow-y-auto lg:overflow-hidden lg:flex lg:flex-col' : 'overflow-y-auto',
              )}
            >
              <AnimatePresence mode="wait" initial={false}>
                <motion.div
                  ref={resetScrollForScreen}
                  key={route.level === 'account' ? `acc-${route.tab}` : `bot-${activeBot?.id ?? ''}-${route.view}`}
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -6 }}
                  transition={{ duration: 0.18, ease: 'easeOut' }}
                  className={cn(
                    isFirstEntry
                      ? 'min-h-full w-full'
                      : isBroadcasts
                        ? 'mx-auto w-full px-3 sm:px-4 pt-3 lg:px-8 lg:pt-4 max-w-6xl pb-24 lg:pb-3 lg:flex-1 lg:flex lg:flex-col lg:min-h-0'
                        : 'mx-auto w-full px-3 sm:px-4 pb-24 pt-3 lg:px-8 lg:pb-10 lg:pt-4',
                    !isFirstEntry && (route.level === 'account' && route.tab === 'admin' ? 'max-w-[1440px]' : 'max-w-6xl'),
                  )}
                >
                  {children}
                </motion.div>
              </AnimatePresence>
            </main>
          );
        })()}
      </div>

      {!isFirstEntry && (
        <BottomNav
          activeTab={route.level === 'account' ? route.tab : 'bots'}
          onAccountTab={onAccountTab}
          hidden={bottomNavHidden}
          isAdmin={isAdmin}
        />
      )}
    </div>
  );
}
