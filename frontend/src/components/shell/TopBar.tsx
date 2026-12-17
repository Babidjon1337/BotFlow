import { ChevronLeft, ChevronsUpDown } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import type { AppRoute } from '../../routes';
import { ACCOUNT_TABS } from '../../routes';
import type { BotConfig } from '../../types';
import { cn } from '../../lib/utils';
import { formatBotUsername } from './navModel';

interface TopBarProps {
  route: AppRoute;
  activeBot: BotConfig | null;
  adminOrigin?: boolean;
  onBackToBots: () => void;
  onOpenBotSettings?: () => void;
  onOpenBotSwitcher: () => void;
}

function BotStatusBadge({ status }: { status: BotConfig['status'] }) {
  const map = {
    active: { label: 'Активен', className: 'bg-success-soft text-success' },
    inactive: { label: 'Черновик', className: 'bg-muted text-fg-secondary' },
  } as const;
  const view = map[status] ?? map.inactive;
  return (
    <AnimatePresence mode="wait" initial={false}>
      <motion.span
        key={status}
        initial={{ opacity: 0, y: 3, scale: 0.92 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: -3, scale: 0.92 }}
        transition={{ duration: 0.18 }}
        className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold max-[359px]:size-4 max-[359px]:justify-center max-[359px]:p-0 ${view.className}`}
      >
        <span className="size-1.5 rounded-full bg-current" />
        <span className="max-[359px]:sr-only">{view.label}</span>
      </motion.span>
    </AnimatePresence>
  );
}

export function TopBar({
  route,
  activeBot,
  adminOrigin,
  onBackToBots,
  onOpenBotSwitcher,
}: TopBarProps) {
  const title =
    route.level === 'bot'
      ? null
      : ACCOUNT_TABS.find(t => t.id === route.tab)?.label ?? '';

  return (
    <header
      className={cn(
        'flex h-[calc(3.25rem+var(--tg-content-safe-area-inset-top,0px))] shrink-0 items-center justify-between gap-2 border-b border-border bg-card pl-3 sm:pl-4 lg:pl-6',
        route.level === 'bot' && 'max-md:h-[calc(45px+var(--tg-content-safe-area-inset-top,0px))] max-md:pl-[max(4px,var(--tg-content-safe-area-inset-left,0px))]',
      )}
      style={{
        paddingTop: 'var(--tg-content-safe-area-inset-top, 0px)',
        paddingRight: 'calc(var(--tg-content-safe-area-inset-right, 0px) + 1.25rem)',
      }}
    >
      {route.level === 'bot' ? (
        <>
          <div className="flex min-w-0 items-center gap-0 sm:gap-2">
            <button
              type="button"
              onClick={onBackToBots}
              aria-label={adminOrigin ? "Вернуться в админку" : "К списку ботов"}
              title={adminOrigin ? "Вернуться в админку" : "К списку ботов"}
              className="flex size-11 shrink-0 cursor-pointer items-center justify-center rounded-lg text-fg-secondary transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:-ml-1 md:size-8"
            >
              <ChevronLeft className="size-5" />
            </button>
            <button
              type="button"
              onClick={onOpenBotSwitcher}
              aria-label="Выбрать другого бота"
              title={activeBot?.name}
              className="group flex min-h-11 min-w-11 cursor-pointer items-center gap-2 rounded-xl px-1.5 py-1 text-left transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:min-h-0 md:min-w-0 md:px-2"
            >
              <div className="flex min-w-0 items-center gap-1.5 sm:gap-2.5">
                <span className="truncate text-[15px] sm:text-[17px] font-bold text-foreground leading-tight md:leading-none">
                  {activeBot?.name ?? 'Бот'}
                </span>
                <span className="hidden truncate text-xs sm:text-[13px] font-medium text-fg-secondary leading-none min-[480px]:inline">
                  {formatBotUsername(activeBot?.username, activeBot?.tokenPreview || activeBot?.status === 'active' ? 'Имя не указано' : 'Не подключён')}
                </span>
                {activeBot && <BotStatusBadge status={activeBot.status} />}
                <ChevronsUpDown className="size-3.5 shrink-0 text-fg-tertiary transition-colors group-hover:text-foreground" />
                {adminOrigin && (
                  <span className="hidden sm:inline-flex shrink-0 rounded bg-amber-500/15 px-1.5 py-0.5 text-[9px] font-bold text-amber-600 dark:text-amber-400">
                    Режим админа
                  </span>
                )}
              </div>
            </button>
          </div>
        </>
      ) : (
        <h1 className="flex-1 truncate text-base font-bold text-foreground sm:text-lg">{title}</h1>
      )}
    </header>
  );
}
