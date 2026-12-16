import { useState } from 'react';
import { ArrowRight, CreditCard, FileText, Plug, Rocket } from 'lucide-react';
import type { BotConfig } from '../../types';
import type { BotView } from '../../routes';
import { useAppState } from '../../providers/AppStateProvider';
import { setIntegrationTarget } from '../../lib/integrationNav';
import { hasOnlinePaidOffer } from '../../utils/overviewReadiness';
import { Button } from '../ui/button';
import { StatusBadge } from '../common/StatusBadge';
import { PageHeader } from '../common/PageHeader';

interface BotOverviewScreenProps {
  bot: BotConfig;
  subscriptionStatus: 'none' | 'active' | 'expired';
  onNavigate: (view: BotView) => void;
  onPublish: () => Promise<void>;
}

export function BotOverviewScreen({ bot, onNavigate, onPublish }: BotOverviewScreenProps) {
  const { blocks } = useAppState();
  const [publishing, setPublishing] = useState(false);
  const payment = blocks.find(block => block.id === 'payment');
  const botUsername = bot.username?.replace(/^@/, '').trim();
  const platformDone = Boolean(botUsername && botUsername.toLowerCase() !== 'unknown');
  const isMax = bot.platform === 'max';
  const platform = isMax ? 'MAX' : 'Telegram';
  const scenarioDone = bot.funnelComplete;
  const canPublish = platformDone && scenarioDone && bot.status !== 'active';
  const cashConnected = Boolean(bot.hasPaymentCredentials);
  const needsCash = !cashConnected && hasOnlinePaidOffer(payment);

  const integrations = (target: 'platform' | 'cashier') => {
    setIntegrationTarget(target);
    onNavigate('integrations');
  };

  const publish = async () => {
    if (!canPublish || publishing) return;
    setPublishing(true);
    try {
      await onPublish();
    } finally {
      setPublishing(false);
    }
  };

  const next = !platformDone
    ? {
        icon: Plug,
        title: 'Подключите бота ' + platform,
        description: isMax
          ? 'Добавьте токен вашего бота MAX в разделе «Интеграции».'
          : 'Добавьте токен от @BotFather в разделе «Интеграции».',
        button: 'Подключить бота',
        action: () => integrations('platform'),
      }
    : !scenarioDone
      ? {
          icon: FileText,
          title: 'Настройте сценарий',
          description: 'Проверьте, что увидит клиент после старта. В редакторе видны недостающие настройки.',
          button: 'Открыть сценарий',
          action: () => onNavigate('scenario'),
        }
      : needsCash
        ? {
            icon: CreditCard,
            title: 'Подключите кассу для онлайн-оплаты',
            description: 'В сценарии есть платные предложения с онлайн-оплатой. Без кассы можно проверить воронку, но покупатели не смогут заплатить онлайн.',
            button: 'Подключить кассу',
            action: () => integrations('cashier'),
          }
        : {
            icon: Rocket,
            title: 'Основные настройки готовы',
            description: 'Запустите бота, когда будете готовы принимать клиентов. BotFlow проверит настройки перед публикацией.',
            button: publishing ? 'Запускаем…' : 'Запустить бота',
            action: publish,
          };

  const paymentDescription = cashConnected
    ? 'Касса подключена. Отредактировать реквизиты можно в интеграциях.'
    : needsCash
      ? 'Касса нужна, чтобы клиент мог оплатить выбранные предложения прямо из бота.'
      : payment?.paymentMode === 'application'
        ? 'В режиме заявок клиент обращается к менеджеру. Без онлайн-оплаты касса не нужна.'
        : 'Заявки и бесплатную выдачу можно настроить без кассы. Подключайте её, когда нужна онлайн-оплата.';

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 pb-20">
      <PageHeader title="Запуск бота" tone="blue" />

      <section
        aria-labelledby="launch-next-title"
        className="min-w-0 rounded-2xl border border-primary/25 bg-card p-4 sm:p-6"
      >
        <div className="flex items-start gap-3">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <next.icon size={20} aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <p className="text-meta font-semibold text-primary">Следующий шаг</p>
            <h2 id="launch-next-title" className="mt-1 text-body-lg font-bold text-foreground sm:text-title">
              {next.title}
            </h2>
            <p className="mt-2 max-w-2xl text-body-sm leading-relaxed text-fg-secondary">
              {next.description}
            </p>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button
            className="min-h-11 w-full whitespace-normal sm:w-auto"
            type="button"
            disabled={publishing}
            onClick={() => void next.action()}
          >
            {next.button}
            <ArrowRight data-icon="inline-end" aria-hidden="true" />
          </Button>
          {canPublish && needsCash && (
            <Button
              className="min-h-11 w-full whitespace-normal sm:w-auto"
              type="button"
              variant="outline"
              disabled={publishing}
              onClick={() => void publish()}
            >
              {publishing ? 'Запускаем…' : 'Запустить без онлайн-оплаты'}
            </Button>
          )}
        </div>
      </section>

      <div className="grid min-w-0 gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <section aria-labelledby="launch-steps" className="min-w-0 rounded-2xl border border-border bg-card p-4 sm:p-5">
          <h2 id="launch-steps" className="text-body font-bold text-foreground">Обязательные настройки</h2>
          <ol className="mt-1 divide-y divide-border">
            <li>
              <button
                type="button"
                onClick={() => integrations('platform')}
                className="flex min-h-11 w-full items-center gap-2 py-3 text-left focus-visible:outline-2 focus-visible:outline-ring"
              >
                <Plug className="size-4 shrink-0 text-fg-secondary" aria-hidden="true" />
                <span className="min-w-0 flex-1">
                  <span className="block text-body-sm font-semibold text-foreground">{platform}</span>
                  <span className="block break-words text-meta text-fg-secondary">
                    {platformDone ? '@' + botUsername : 'Токен ещё не добавлен'}
                  </span>
                </span>
                <StatusBadge tone={platformDone ? 'success' : 'neutral'} label={platformDone ? 'Подключён' : 'Не подключён'} />
              </button>
            </li>
            <li>
              <button
                type="button"
                onClick={() => onNavigate('scenario')}
                className="flex min-h-11 w-full items-center gap-2 py-3 text-left focus-visible:outline-2 focus-visible:outline-ring"
              >
                <FileText className="size-4 shrink-0 text-fg-secondary" aria-hidden="true" />
                <span className="min-w-0 flex-1">
                  <span className="block text-body-sm font-semibold text-foreground">Сценарий</span>
                  <span className="block text-meta text-fg-secondary">Сообщения, кнопки и условия выдачи</span>
                </span>
                <StatusBadge tone={scenarioDone ? 'success' : 'neutral'} label={scenarioDone ? 'Готов' : 'Не готов'} />
              </button>
            </li>
          </ol>
          {!canPublish && (
            <p className="mt-2 border-t border-border pt-3 text-meta text-fg-secondary">
              Публикация станет доступна, когда платформа и сценарий будут готовы.
            </p>
          )}
        </section>

        <section aria-labelledby="launch-payments" className="min-w-0 rounded-2xl border border-border bg-card p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="launch-payments" className="text-body font-bold text-foreground">Оплата</h2>
            <StatusBadge
              tone={cashConnected ? 'success' : needsCash ? 'warning' : 'neutral'}
              label={cashConnected ? 'Касса подключена' : needsCash ? 'Нет онлайн-оплаты' : 'Касса необязательна'}
            />
          </div>
          <p className="mt-2 text-body-sm leading-relaxed text-fg-secondary">{paymentDescription}</p>
          <div className="mt-3 flex flex-wrap gap-x-4">
            <button type="button" className="min-h-11 text-body-sm font-semibold text-primary" onClick={() => onNavigate('tariffs')}>
              Открыть тарифы
            </button>
            <button type="button" className="min-h-11 text-body-sm font-semibold text-primary" onClick={() => integrations('cashier')}>
              {cashConnected ? 'Настройки кассы' : 'Подключение кассы'}
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
