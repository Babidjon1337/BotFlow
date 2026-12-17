import { useState, useRef, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { useAlert } from "../AlertProvider";
import {
  Plus,
  Settings,
  ArrowRight,
  Power,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { WelcomeScreen } from "../screens/WelcomeScreen";
import { StatusBadge } from "../common/StatusBadge";
import { AnimatedNumber } from "../common/AnimatedNumber";
import { Button } from "../ui/button";
import { useAppState } from "../../providers/AppStateProvider";
import { useBotToggle } from "../../hooks/useBotToggle";
import { useBotSelectionGuard } from "../../hooks/useBotSelectionGuard";
import { getBotAvatarColors } from "../../utils";
import type { BotConfig } from "../../types";
import { mapRevenueDays } from "../../services/botMapper";

function clearBotCardStats(bot: BotConfig, resetDays: BotConfig['revenue7d']): BotConfig {
  return {
    ...bot,
    usersCount: 0,
    sales: 0,
    revenue: 0,
    revenue7d: resetDays ?? bot.revenue7d?.map(day => ({ ...day, revenueMinor: 0 })) ?? null,
  };
}

export const BotManagement = () => {
  const {
    appState,
    setAppState,
    setSheet,
    setActiveTab,
    handleCreateBotClick: onCreateBot,
  } = useAppState();
  const { bots } = appState;
  const { toggleBot, isToggling } = useBotToggle();
  const { requestBotSelection } = useBotSelectionGuard();
  const hasBots = bots.length > 0;

  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const { showConfirm, showAlert } = useAlert();

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenuId(null);
      }
    };
    if (openMenuId) document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, [openMenuId]);

  const tg = (window as Window & { Telegram?: { WebApp?: { initDataUnsafe?: { user?: { id?: number; first_name?: string } }; HapticFeedback?: { impactOccurred: (style: string) => void } } } }).Telegram?.WebApp;
  const userId = tg?.initDataUnsafe?.user?.id || 123456;
  const userName = tg?.initDataUnsafe?.user?.first_name || '';

  if (!hasBots) {
    return <WelcomeScreen onCreateBot={onCreateBot} />;
  }

  const activeBots = bots.filter((b) => b.status === "active").length;
  const totalUsers = bots.reduce((s, b) => s + (b.usersCount || 0), 0);
  const totalRevenue = bots.reduce((s, b) => s + (b.revenue || 0), 0);

  const onEditBot = (botId: string) => {
    const bot = bots.find((b) => b.id === botId);
    if (bot) {
      requestBotSelection(bot, {
        onSelected: () => setActiveTab("home"),
      });
    }
  };

  const onEditBotSettings = (botId: string) => {
    const bot = bots.find((b) => b.id === botId);
    if (bot) {
      requestBotSelection(bot, {
        onSelected: () => setSheet("bot_settings"),
      });
    }
  };

  const onDeleteBot = async (botId: string) => {
    tg?.HapticFeedback?.impactOccurred("medium");
    try {
      const { apiService } = await import('../../services/api');
      await apiService.deleteBot(botId);
      setAppState((prev) => {
        const botsAfterDeletion = prev.bots.filter((bot) => bot.id !== botId);
        return {
          ...prev,
          bots: botsAfterDeletion,
          activeBot: prev.activeBot?.id === botId ? botsAfterDeletion[0] ?? null : prev.activeBot,
          isDirty: prev.activeBot?.id === botId ? false : prev.isDirty,
        };
      });
    } catch (error) {
      showAlert({
        title: 'Не удалось удалить бота',
        message: error instanceof Error ? error.message : 'Повторите попытку позже.',
        type: 'danger',
        confirmText: 'Закрыть',
        cancelText: '',
      });
    }
  };

  const onResetLeads = async (botId: string) => {
    try {
      const { apiService } = await import('../../services/api');
      const result = await apiService.resetBotLeads(botId);
      const resetDays = mapRevenueDays(result.revenue7d)?.map(day => ({ ...day, revenueMinor: 0 }));
      setAppState(prev => ({
        ...prev,
        bots: prev.bots.map(bot => bot.id === botId ? clearBotCardStats(bot, resetDays) : bot),
        activeBot: prev.activeBot?.id === botId ? clearBotCardStats(prev.activeBot, resetDays) : prev.activeBot,
      }));
      showAlert({
        title: 'CRM очищена',
        message: `Скрыто лидов: ${result.archivedCount}, рассылок: ${result.archivedBroadcasts}. Статистика продаж сброшена.`,
        type: 'success',
        confirmText: 'Готово',
        cancelText: '',
      });
    } catch (error) {
      showAlert({
        title: 'Не удалось очистить базу',
        message: error instanceof Error ? error.message : 'Повторите попытку позже.',
        type: 'danger',
        confirmText: 'Закрыть',
        cancelText: '',
      });
    }
  };

  return (
    <div className="pb-24 w-full max-w-[1000px] mx-auto px-0 md:px-2">
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.25 }}
      >
        {/* Greeting + hero-выручка: страница отвечает на главный вопрос сразу */}
        <div className="mb-6 md:mb-8">
          <p className="text-body-sm font-medium text-fg-secondary">
            Добрый день{userName ? `, ${userName}` : ''}
          </p>
          <div className="mt-3 flex flex-wrap items-end justify-between gap-4">
            <div className="min-w-0">
              <p className="kicker font-accent text-[11px] font-semibold uppercase tracking-[0.12em] text-fg-tertiary">
                Общая выручка
              </p>
              <div className="mt-1 flex flex-wrap items-baseline gap-3">
                <span className="font-accent text-[34px] font-bold leading-none tracking-tight tabular-nums text-[var(--color-foreground)] md:text-[44px]">
                  {totalRevenue.toLocaleString("ru-RU")} ₽
                </span>
              </div>
            </div>
            <Button
              onClick={onCreateBot}
              size="md"
              className="shrink-0 bg-ink text-ink hover:bg-ink/90"
            >
              <Plus data-icon="inline-start" aria-hidden />
              Создать бота
            </Button>
          </div>
        </div>

        {/* KPI: Боты / Активны / Подписчики — компактно и без обрезания на мобиле */}
        <div className="mb-6 sm:mb-8 grid grid-cols-3 gap-2 sm:gap-3">
          {[
            { label: "Боты", value: bots.length },
            { label: "Активны", value: activeBots },
            { label: "Подписчики", value: totalUsers },
          ].map((stat) => (
            <div
              key={stat.label}
              className="min-w-0 rounded-[16px] border border-[var(--color-border)] bg-[var(--color-surface)] px-2.5 py-3 sm:px-4 md:px-5 md:py-4"
            >
              <p className="truncate whitespace-nowrap font-accent text-[10px] sm:text-[11px] font-semibold uppercase tracking-tight sm:tracking-[0.12em] text-fg-tertiary">
                {stat.label}
              </p>
              <p className="mt-1 sm:mt-1.5 font-accent text-[20px] sm:text-[22px] md:text-[26px] font-bold leading-none tabular-nums text-[var(--color-foreground)]">
                <AnimatedNumber value={stat.value} />
              </p>
            </div>
          ))}
        </div>

        {/* Bots List */}
        <div className="space-y-3 sm:space-y-4" ref={menuRef}>
          {bots.map((bot, index) => {
            const initials = bot.name.substring(0, 2).toUpperCase();
            const isActive = bot.status === "active";
            const isMenuOpen = openMenuId === bot.id;
            const [color1, color2] = getBotAvatarColors(userId, index);

            return (
              <motion.div
                key={bot.id}
                initial={{ opacity: 0, y: 16 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: index * 0.05 }}
                className={!isActive ? "pt-2 md:pt-2.5" : ""}
              >
                <article aria-label={bot.name} className="relative group bg-[var(--color-surface)] border border-[var(--color-border)] rounded-[18px] p-3.5 sm:p-4 md:p-5 flex flex-col gap-3 md:gap-3.5 transition-all hover:shadow-lg hover:border-[var(--color-primary)]/30">
                  {/* --- HEADER --- */}
                  <div className="flex items-start justify-between gap-3 sm:gap-4">
                    {/* Left: Avatar + Info */}
                    <div
                      className="flex items-start gap-3 sm:gap-4 min-w-0 cursor-pointer"
                      onClick={() => onEditBot(bot.id)}
                    >
                      {/* Avatar */}
                      <div className="relative shrink-0">
                        <div
                          className="w-[42px] h-[42px] md:w-[48px] md:h-[48px] rounded-[13px] md:rounded-[14px] text-white flex items-center justify-center text-[15px] md:text-[16px] font-black shadow-sm"
                          style={{ background: `linear-gradient(135deg, ${color1}, ${color2})` }}
                        >
                          {initials}
                        </div>
                        {isActive && (
                          <div
                            className="absolute -bottom-1 -right-1 w-3.5 h-3.5 md:w-4 md:h-4 bg-[var(--color-success)] border-[3px] border-[var(--color-surface)] rounded-full"
                            title="Бот активен"
                          />
                        )}
                      </div>

                      {/* Text */}
                      <div className="flex flex-col min-w-0 pt-0.5 md:pt-1 flex-1">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mb-0.5 md:mb-1 w-full min-w-0">
                          <h3 className="text-[15px] sm:text-[16px] md:text-[18px] font-extrabold text-[var(--color-foreground)] leading-tight truncate">
                            {bot.name}
                          </h3>
                          <AnimatePresence mode="wait" initial={false}>
                            <motion.span
                              key={isActive ? "active" : "draft"}
                              initial={{ opacity: 0, y: 4, scale: 0.9 }}
                              animate={{ opacity: 1, y: 0, scale: 1 }}
                              exit={{ opacity: 0, y: -4, scale: 0.9 }}
                              transition={{ duration: 0.18 }}
                              className="hidden sm:inline-flex"
                            >
                              <StatusBadge tone={isActive ? "success" : "neutral"} label={isActive ? "Активен" : "Черновик"} />
                            </motion.span>
                          </AnimatePresence>
                        </div>
                        <span className="text-[12px] sm:text-[13px] md:text-[14px] font-medium text-[var(--color-foreground-secondary)] truncate block w-full">
                          {bot.platform === 'max' ? 'MAX' : 'Telegram'} ·{' '}
                          {bot.username && bot.username !== '@unknown' ? `@${bot.username.replace(/^@/, '')}` : 'Не подключён'}
                        </span>
                      </div>
                    </div>

                    {/* Right: Actions (Power, Settings) */}
                    <div className="flex items-center gap-1 shrink-0 -mt-1 -mr-2 md:-mr-1">
                      <button
                        onClick={() => toggleBot(bot)}
                        disabled={Boolean(isToggling[String(bot.id)])}
                        aria-label={`${isActive ? "Остановить" : "Запустить"} бота ${bot.name}`}
                        aria-busy={Boolean(isToggling[String(bot.id)]) || undefined}
                        className={`w-9 h-9 md:w-10 md:h-10 rounded-full flex items-center justify-center transition-[color,background-color,transform] duration-150 ease-out active:scale-95 motion-reduce:transition-none ${isActive ? "text-[var(--color-success)] hover:bg-[var(--color-success-soft)]" : "text-[var(--color-foreground-tertiary)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)]"} ${isToggling[String(bot.id)] ? "opacity-50 cursor-not-allowed" : ""}`}
                        title={isActive ? "Остановить" : "Запустить"}
                      >
                        {isToggling[String(bot.id)]
                          ? <span className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" aria-hidden="true" />
                          : <Power size={18} aria-hidden="true" />}
                      </button>

                      <div className="relative">
                        <button
                          onClick={() =>
                            setOpenMenuId(isMenuOpen ? null : bot.id)
                          }
                          aria-label={`${isMenuOpen ? "Закрыть" : "Открыть"} меню бота ${bot.name}`}
                          aria-expanded={isMenuOpen}
                          aria-haspopup="menu"
                          aria-controls={`bot-menu-${bot.id}`}
                          title="Действия с ботом"
                          className={`w-9 h-9 md:w-10 md:h-10 rounded-full flex items-center justify-center transition-colors ${isMenuOpen ? "bg-[var(--color-primary-soft)] text-[var(--color-primary)]" : "text-[var(--color-foreground-tertiary)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)]"}`}
                        >
                          <Settings size={18} />
                        </button>

                        {/* Settings Popup */}
                        <AnimatePresence>
                          {isMenuOpen && (
                            <motion.div
                              initial={{ opacity: 0, scale: 0.95, y: 10 }}
                              animate={{ opacity: 1, scale: 1, y: 0 }}
                              exit={{ opacity: 0, scale: 0.95, y: 10 }}
                              transition={{ duration: 0.15 }}
                              id={`bot-menu-${bot.id}`}
                              role="menu"
                              className="absolute right-0 top-11 md:top-12 w-56 bg-[var(--color-surface)] border border-[var(--color-border)] shadow-xl rounded-xl overflow-hidden z-30"
                            >
                              <div className="p-1">
                                <button
                                  role="menuitem"
                                  onClick={() => {
                                    setOpenMenuId(null);
                                    onEditBotSettings(bot.id);
                                  }}
                                  className="w-full flex items-center gap-3 px-3 py-2.5 text-left text-[14px] font-medium text-[var(--color-foreground)] hover:bg-[var(--color-surface-2)] rounded-lg transition-colors"
                                >
                                  <Settings
                                    size={16}
                                    className="text-[var(--color-foreground-secondary)]"
                                  />{" "}
                                  Настройки бота
                                </button>
                                <div className="h-px w-full bg-[var(--color-border)] my-1" />
                                <button
                                  role="menuitem"
                                  onClick={() => {
                                    setOpenMenuId(null);
                                    showConfirm({
                                      title: "Очистить CRM бота?",
                                      message:
                                        "Аудитория, статистика оплат, выручка и история рассылок начнутся с нуля. Запланированные рассылки будут остановлены, платежи останутся в учёте.",
                                      type: "warning",
                                      confirmText: "Сбросить",
                                      cancelText: "Отмена",
                                      onConfirm: () => onResetLeads(bot.id),
                                    });
                                  }}
                                  className="w-full flex items-center gap-3 px-3 py-2.5 text-left text-[14px] font-medium text-[var(--color-warning)] hover:bg-[var(--color-warning-soft)] rounded-lg transition-colors"
                                >
                                  <RefreshCw size={16} /> Очистить CRM
                                </button>
                                <button
                                  role="menuitem"
                                  onClick={() => {
                                    setOpenMenuId(null);
                                    showConfirm({
                                      title: "Удалить бота?",
                                      message: "Бот будет удален навсегда.",
                                      type: "danger",
                                      confirmText: "Удалить",
                                      cancelText: "Отмена",
                                      onConfirm: () => onDeleteBot(bot.id),
                                    });
                                  }}
                                  className="w-full flex items-center gap-3 px-3 py-2.5 text-left text-[14px] font-medium text-[var(--color-danger)] hover:bg-[var(--color-danger-soft)] rounded-lg transition-colors"
                                >
                                  <Trash2 size={16} /> Удалить бота
                                </button>
                              </div>
                            </motion.div>
                          )}
                        </AnimatePresence>
                      </div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 rounded-[14px] bg-[var(--color-surface-2)] px-3 py-2.5 sm:px-4 sm:py-3">
                    <dl className="flex min-w-0 flex-wrap items-center gap-x-3.5 gap-y-1 sm:gap-x-5 md:gap-x-7">
                      <div className="min-w-0">
                        <dt className="text-[10px] sm:text-[11px] font-semibold text-[var(--color-foreground-tertiary)]">Лиды</dt>
                        <dd className="font-accent text-[15px] sm:text-[16px] font-semibold tabular-nums leading-tight text-[var(--color-foreground)]">
                          {bot.usersCount}
                        </dd>
                      </div>
                      <div className="min-w-0">
                        <dt className="text-[10px] sm:text-[11px] font-semibold text-[var(--color-foreground-tertiary)]">Продажи</dt>
                        <dd className="font-accent text-[15px] sm:text-[16px] font-semibold tabular-nums leading-tight text-[var(--color-foreground)]">
                          {bot.sales || 0}
                        </dd>
                      </div>
                      <div className="min-w-0">
                        <dt className="text-[10px] sm:text-[11px] font-semibold text-[var(--color-foreground-tertiary)]">Выручка</dt>
                        <dd className="font-accent text-[15px] sm:text-[16px] font-semibold tabular-nums leading-tight text-[var(--color-success)] whitespace-nowrap">
                          {bot.paymentProvider ? `${(bot.revenue || 0).toLocaleString("ru-RU")} ₽` : "—"}
                        </dd>
                      </div>
                    </dl>
                    {bot.paymentProvider ? (
                      <BotRevenueTrend days={bot.revenue7d} />
                    ) : (
                      <span className="shrink-0 rounded-md bg-[var(--color-warning-soft)] px-2 py-1 text-[10px] font-bold text-[var(--color-warning)] whitespace-nowrap">
                        Нет кассы
                      </span>
                    )}
                  </div>

                  {/* --- MAIN ACTION --- */}
                  <button
                    onClick={() => onEditBot(bot.id)}
                    className="w-full h-[40px] sm:h-[42px] md:h-[44px] rounded-[12px] bg-[var(--color-surface-2)] text-[var(--color-foreground)] hover:bg-[var(--color-primary-soft)] hover:text-[var(--color-primary)] font-bold text-[13px] sm:text-[14px] flex items-center justify-center gap-2 transition-colors duration-200"
                  >
                    Открыть бота <ArrowRight size={16} />
                  </button>
                </article>
              </motion.div>
            );
          })}
        </div>
      </motion.div>
    </div>
  );
}

const trendCurrency = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});

function BotRevenueTrend({ days }: { days: BotConfig["revenue7d"] }) {
  const title = "Выручка за 7 дней";
  const total = days?.reduce((sum, day) => sum + day.revenueMinor, 0) ?? 0;
  const max = days ? Math.max(...days.map(day => day.revenueMinor)) : 0;
  const showChart = days && max > 0;
  const status = days ? (showChart ? trendCurrency.format(total / 100) : "Нет выручки") : "Нет данных";
  const dailyLabels = (days ?? []).map(day => (
    day.date.slice(8, 10) + "." + day.date.slice(5, 7) + " — " + trendCurrency.format(day.revenueMinor / 100)
  ));
  const step = 14;
  const height = 22;
  const summary = title + " (МСК): " + dailyLabels.join("; ");

  return (
    <figure className="ml-auto flex min-w-0 items-end gap-2.5 border-l border-border pl-3">
      <figcaption className="text-right">
        <span className="block text-[10px] font-semibold text-fg-secondary" title="По дням, московское время, включая сегодня">
          {title}
        </span>
        <span className="mt-0.5 block text-xs font-semibold tabular-nums text-foreground">{status}</span>
      </figcaption>
      {showChart && (
        <svg
          viewBox={"0 0 " + step * days.length + " 24"}
          className="h-6 w-[78px] shrink-0 text-primary sm:w-[98px]"
          role="img"
          aria-label={summary}
        >
          <title>{summary}</title>
          <path d={"M0 23 H" + step * days.length} stroke="currentColor" opacity=".25" />
          {days.map((day, index) => {
            const barHeight = (day.revenueMinor / max) * height;
            return barHeight > 0 && (
              <rect
                key={day.date}
                x={index * step + 3}
                y={23 - barHeight}
                width="8"
                height={barHeight}
                rx="2"
                fill="currentColor"
              >
                <title>{dailyLabels[index]}</title>
              </rect>
            );
          })}
        </svg>
      )}
    </figure>
  );
}
