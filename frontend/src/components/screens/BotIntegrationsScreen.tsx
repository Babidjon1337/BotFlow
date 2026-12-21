import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { BadgeCheck, Check, Copy, ExternalLink, FileText, KeyRound, RefreshCw, Send, Settings2, Trash2, Upload } from 'lucide-react';
import type { BotConfig, BotPlatform, PaymentProvider } from '../../types';
import { Button } from '../ui/button';
import { PageHeader } from '../common/PageHeader';
import { StatusBadge } from '../common/StatusBadge';
import { PlatformGlyph } from '../common/platform';

import type { IntegrationTarget } from '../../lib/integrationNav';
import { INTEGRATION_TARGET_KEY } from '../../lib/integrationNav';
import { useAppState } from '../../providers/AppStateProvider';
import { mapApiBot } from '../../services/botMapper';

const PROVIDERS: {
  id: PaymentProvider;
  name: string;
  logo: string;
  desc: string;
  fields: { key: string; label: string; placeholder: string; help: string }[];
}[] = [
  {
    id: 'yookassa',
    name: 'ЮKassa',
    logo: '/yookassa.png',
    desc: 'Самый популярный способ. Подходит ИП и самозанятым.',
    fields: [
      { key: 'shop_id', label: 'shopId (идентификатор магазина)', placeholder: '230456', help: 'Личный кабинет ЮKassa → Настройки → Магазин.' },
      { key: 'secret_key', label: 'Секретный ключ', placeholder: 'live_… или test_…', help: 'Настройки → API-ключи → Создать секретный ключ.' },
    ],
  },
  {
    id: 'robokassa',
    name: 'Robokassa',
    logo: '/robokassa.png',
    desc: 'Приём платежей для ИП и юрлиц.',
    fields: [
      { key: 'merchant_login', label: 'Логин магазина', placeholder: 'myshop', help: 'Личный кабинет Robokassa → Тех. настройки → Логин.' },
      { key: 'password_1', label: 'Пароль #1', placeholder: '••••••••', help: 'Тех. настройки → Пароли → Пароль #1.' },
      { key: 'password_2', label: 'Пароль #2', placeholder: '••••••••', help: 'Тех. настройки → Пароли → Пароль #2.' },
    ],
  },
  {
    id: 'prodamus',
    name: 'Prodamus',
    logo: '/prodamus.png',
    desc: 'Продажи в мессенджерах, гибкие способы оплаты.',
    fields: [
      { key: 'domain', label: 'Домен платёжной страницы', placeholder: 'myshop.payform.ru', help: 'Адрес вашей платёжной страницы в Prodamus.' },
      { key: 'api_key', label: 'Секретный API-ключ', placeholder: '••••••••', help: 'Личный кабинет Prodamus → Настройки → Секретный ключ.' },
    ],
  },
];

interface BotIntegrationsScreenProps {
  bot: BotConfig;
}

/**
 * Интеграции бота — единый центр подключений:
 * 1. Подключение Telegram или MAX.
 * 2. Касса: ЮKassa / Robokassa с инструкцией по ключам и webhook.
 * 3. Подключение: после сохранения токена/кассы — кнопка «Открыть бота → START».
 * 4. Оферта.
 */
export function BotIntegrationsScreen({ bot }: BotIntegrationsScreenProps) {
  const { appState, setAppState, setToastMessage, setToastType, isAdmin, adminIntegrationTarget } = useAppState();
  const isOwnedBot = appState.bots.some((owned) => owned.id === bot.id);
  const adminScope = isAdmin && !isOwnedBot ? bot.adminIntegrationOwner : undefined;
  const ownerName = adminScope?.username?.replace(/^@/, '').trim();
  const canEditToken = (isOwnedBot || Boolean(adminScope)) && !bot.isArchived;
  // Keep the existing explicit admin cashier entry point; a workspace token
  // permission alone must not open additional cashier editing paths.
  const cashierScope = adminScope
    && adminIntegrationTarget?.botId === bot.id && adminIntegrationTarget.ownerId === adminScope.id
    ? adminScope : undefined;
  const canEditCashier = isOwnedBot || Boolean(cashierScope);
  const [isSyncing, setIsSyncing] = useState(false);
  const platform: BotPlatform = bot.platform ?? 'telegram';
  const isMax = platform === 'max';
  const platformLabel = isMax ? 'MAX' : 'Telegram';
  const hasUsername = Boolean(bot.username && bot.username !== '@unknown');
  const hasToken = isMax ? Boolean(bot.mediaSyncDone || hasUsername) : hasUsername;
  const hasTelegram = hasToken && !isMax;
  const telegramReady = hasTelegram && bot.mediaSyncDone;
  const hasCashier = Boolean(bot.hasPaymentCredentials);
  const cashierName = bot.paymentProvider
    ? PROVIDERS.find((p) => p.id === bot.paymentProvider)?.name ?? bot.paymentProvider
    : '';

  const platformSectionRef = useRef<HTMLElement | null>(null);
  const cashierSectionRef = useRef<HTMLElement | null>(null);
  const [highlightedBlock, setHighlightedBlock] = useState<IntegrationTarget | null>(null);

  const [tokenPlatform, setTokenPlatform] = useState<BotPlatform | null>(null);
  const [webhookCopied, setWebhookCopied] = useState(false);

  /** URL webhook для платёжек: даёт бэкенд (WEBHOOK_URL + provider + tg_bot_id). */
  const paymentWebhookUrl = bot.paymentWebhookUrl ?? '';

  const copyWebhook = async () => {
    if (!paymentWebhookUrl) return;
    try {
      await navigator.clipboard.writeText(paymentWebhookUrl);
    } catch {
      // clipboard может быть недоступен в старых WebView — не критично.
    }
    setWebhookCopied(true);
    window.setTimeout(() => setWebhookCopied(false), 1200);
  };
  const [token, setToken] = useState('');
  const [tokenError, setTokenError] = useState<string | null>(null);
  const [isSavingToken, setIsSavingToken] = useState(false);
  const tokenSubmitPending = useRef(false);
  const tokenScreenMounted = useRef(true);
  useEffect(() => {
    tokenScreenMounted.current = true;
    return () => { tokenScreenMounted.current = false; };
  }, []);

  const [selectedProvider, setSelectedProvider] = useState<PaymentProvider | null>(null);
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [isSavingCashier, setIsSavingCashier] = useState(false);
  const [cashierError, setCashierError] = useState<string | null>(null);
  const [cashierSaved, setCashierSaved] = useState(false);

  const [offerUrl, setOfferUrl] = useState(bot.offerUrl ?? '');
  const [isSavingOffer, setIsSavingOffer] = useState(false);
  const [offerError, setOfferError] = useState<string | null>(null);
  const [offerSaved, setOfferSaved] = useState(false);
  const [offerMode, setOfferMode] = useState<'file' | 'url'>(isMax ? 'url' : 'file');
  const [isUploadingOfferFile, setIsUploadingOfferFile] = useState(false);
  const offerFileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setOfferUrl(bot.offerUrl ?? '');
  }, [bot.offerUrl]);

  const activeProvider = PROVIDERS.find((p) => p.id === selectedProvider);
  const allFilled = activeProvider ? activeProvider.fields.every((f) => (keys[f.key] || '').trim()) : false;

  useEffect(() => {
    const handleTarget = (target: IntegrationTarget) => {
      setHighlightedBlock(target);

      if (target === 'platform') {
        const scrollTimer = window.setTimeout(() => {
          platformSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }, 120);
        const highlightTimer = window.setTimeout(() => {
          setHighlightedBlock(null);
        }, 2800);
        return () => {
          window.clearTimeout(scrollTimer);
          window.clearTimeout(highlightTimer);
        };
      }

      if (target === 'cashier') {
        if (!hasCashier && !selectedProvider) {
          setSelectedProvider('yookassa');
        }
        const scrollTimer = window.setTimeout(() => {
          cashierSectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
          const input = document.querySelector<HTMLInputElement>('#cashier-shopId, input[id^="cashier-"]');
          input?.focus();
        }, 120);
        const highlightTimer = window.setTimeout(() => {
          setHighlightedBlock(null);
        }, 2800);
        return () => {
          window.clearTimeout(scrollTimer);
          window.clearTimeout(highlightTimer);
        };
      }
    };

    let initialTarget: IntegrationTarget | null = null;
    try {
      const stored = sessionStorage.getItem(INTEGRATION_TARGET_KEY);
      if (stored === 'platform' || stored === 'cashier') {
        initialTarget = stored;
        sessionStorage.removeItem(INTEGRATION_TARGET_KEY);
      }
    } catch {
      // ignore
    }

    if (!initialTarget && typeof window !== 'undefined' && window.location.hash) {
      const h = window.location.hash.replace(/^#/, '');
      if (h === 'platform' || h === 'cashier') {
        initialTarget = h;
      }
    }

    if (initialTarget) {
      handleTarget(initialTarget);
    }

    const onCustomEvent = (event: Event) => {
      const detail = (event as CustomEvent<IntegrationTarget>).detail;
      if (detail === 'platform' || detail === 'cashier') {
        handleTarget(detail);
      }
    };

    window.addEventListener('botflow_integration_focus', onCustomEvent);
    return () => {
      window.removeEventListener('botflow_integration_focus', onCustomEvent);
    };
  }, [hasCashier, selectedProvider]);

  const openTokenForm = () => {
    setTokenPlatform((current) => current === platform ? null : platform);
    setToken('');
    setTokenError(null);
  };

  const saveToken = async () => {
    const cleanToken = token.trim();
    if (!canEditToken || tokenPlatform !== platform || !cleanToken || tokenSubmitPending.current) return;
    tokenSubmitPending.current = true;
    setIsSavingToken(true);
    setTokenError(null);
    try {
      const { apiService: api } = await import('../../services/api');
      if (isMax) {
        const connection = adminScope
          ? await api.adminConnectMax(adminScope.id, bot.id, cleanToken)
          : await api.connectMax(bot.id, cleanToken);
        if (!connection.connected) throw new Error('Не удалось подключить MAX.');
        if (String(connection.botId) !== bot.id) {
          throw new Error('Сервер вернул настройки другого бота. Откройте нужного бота заново.');
        }
        const connect = (current: BotConfig): BotConfig => current.id !== bot.id ? current : {
          ...current,
          username: connection.username === undefined ? current.username : connection.username || '@unknown',
          botUrl: connection.botUrl === undefined ? current.botUrl : connection.botUrl ?? undefined,
          mediaSyncDone: true,
        };
        // The successful mutation already confirms storage and webhook setup; a later GET is not part of saving.
        setAppState((prev) => ({
          ...prev,
          bots: prev.bots.map(connect),
          activeBot: prev.activeBot ? connect(prev.activeBot) : prev.activeBot,
        }));
      } else {
        const updatedApiBot = adminScope
          ? await api.adminUpdateBotCredentials(adminScope.id, bot.id, { token: cleanToken })
          : await api.updateBot(bot.id, { token: cleanToken });
        applyIntegrationBot(updatedApiBot);
      }
      if (!tokenScreenMounted.current) return;
      setTokenPlatform(null);
      setToken('');
      setToastType('success');
      setToastMessage(adminScope
        ? `Токен ${platformLabel} сохранён для бота «${bot.name}»`
        : `Токен ${platformLabel} успешно сохранён`);
    } catch (error) {
      if (tokenScreenMounted.current) {
        setTokenError(error instanceof Error ? error.message : 'Не удалось сохранить токен.');
      }
    } finally {
      tokenSubmitPending.current = false;
      if (tokenScreenMounted.current) setIsSavingToken(false);
    }
  };

  /** Открывает бота в Telegram, не закрывая Mini App (openTelegramLink). */
  const openBotInTelegram = () => {
    const username = (bot.username || '').replace(/^@/, '');
    const url = bot.botUrl || (username ? `https://t.me/${username}?start=start` : '');
    if (!url) return;
    const tg = (window as Window & {
      Telegram?: { WebApp?: { openTelegramLink?: (url: string) => void; openLink?: (url: string) => void } };
    }).Telegram?.WebApp;
    if (tg?.openTelegramLink) tg.openTelegramLink(url);
    else if (tg?.openLink) tg.openLink(url);
    else window.open(url, '_blank', 'noreferrer');
  };

  const handleManualSync = async () => {
    if (isSyncing) return;
    setIsSyncing(true);
    try {
      const { apiService: api } = await import('../../services/api');
      await api.syncMedia(bot.id);
      setAppState((prev) => ({
        ...prev,
        bots: prev.bots.map((b) => (b.id === bot.id ? { ...b, mediaSyncDone: true } : b)),
        activeBot: prev.activeBot?.id === bot.id ? { ...prev.activeBot, mediaSyncDone: true } : prev.activeBot,
      }));
      setToastType('success');
      setToastMessage('Бот успешно синхронизирован!');
    } catch (error) {
      setToastType('error');
      setToastMessage(error instanceof Error ? error.message : 'Не удалось выполнить синхронизацию.');
    } finally {
      setIsSyncing(false);
    }
  };

  const saveOffer = async () => {
    if (isSavingOffer) return;
    const value = offerUrl.trim();
    if (value && !/^https?:\/\/\S+\.\S+/.test(value)) {
      setOfferError('Ссылка должна начинаться с https:// и вести на страницу с условиями.');
      return;
    }
    setIsSavingOffer(true);
    setOfferError(null);
    try {
      const { apiService: api } = await import('../../services/api');
      const updatedApiBot = await api.updateBot(bot.id, { offerUrl: value });
      applyIntegrationBot(updatedApiBot);
      setOfferSaved(true);
      setToastType('success');
      setToastMessage('Ссылка на оферту сохранена');
      window.setTimeout(() => setOfferSaved(false), 2500);
    } catch (error) {
      setOfferError(error instanceof Error ? error.message : 'Не удалось сохранить ссылку.');
    } finally {
      setIsSavingOffer(false);
    }
  };

  const applyIntegrationBot = (updatedApiBot: Parameters<typeof mapApiBot>[0]) => {
    const mapped = mapApiBot(updatedApiBot);
    if (mapped.id !== bot.id) {
      throw new Error('Сервер вернул настройки другого бота. Откройте нужного бота заново.');
    }
    const replace = (current: typeof bot) => current.id !== mapped.id ? current : {
      ...mapped,
      adminIntegrationOwner: current.adminIntegrationOwner,
      // Integration mutations return configuration, not the aggregate card metrics.
      sales: current.sales,
      revenue: current.revenue,
      revenue7d: current.revenue7d,
    };
    setAppState((prev) => ({
      ...prev,
      bots: prev.bots.map(replace),
      activeBot: prev.activeBot ? replace(prev.activeBot) : prev.activeBot,
    }));
  };

  const uploadOfferFile = async (file: File) => {
    if (isUploadingOfferFile) return;
    const ext = file.name.toLowerCase().split('.').pop();
    if (ext !== 'pdf' && ext !== 'docx') {
      setOfferError('Загрузите оферту в формате PDF или DOCX.');
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      setOfferError('Размер файла не должен превышать 20 МБ.');
      return;
    }
    setIsUploadingOfferFile(true);
    setOfferError(null);
    try {
      const { apiService: api } = await import('../../services/api');
      const updatedApiBot = await api.uploadOfferFile(bot.id, file);
      applyIntegrationBot(updatedApiBot);
      setOfferUrl('');
      setToastType('success');
      setToastMessage('Файл оферты загружен');
    } catch (error) {
      setOfferError(error instanceof Error ? error.message : 'Не удалось загрузить файл.');
    } finally {
      setIsUploadingOfferFile(false);
      if (offerFileInputRef.current) offerFileInputRef.current.value = '';
    }
  };

  const removeOffer = async () => {
    if (isUploadingOfferFile || isSavingOffer) return;
    setIsUploadingOfferFile(true);
    setOfferError(null);

    // Оптимистично сразу очищаем оферту в интерфейсе
    setAppState((prev) => ({
      ...prev,
      bots: prev.bots.map((b) =>
        b.id === bot.id
          ? { ...b, offerFileName: undefined, offerFileUrl: undefined, offerUrl: '' }
          : b
      ),
      activeBot:
        prev.activeBot?.id === bot.id
          ? { ...prev.activeBot, offerFileName: undefined, offerFileUrl: undefined, offerUrl: '' }
          : prev.activeBot,
    }));
    setOfferUrl('');

    try {
      const { apiService: api } = await import('../../services/api');
      const updatedApiBot = await api.deleteOfferFile(bot.id);
      applyIntegrationBot(updatedApiBot);
      setToastType('success');
      setToastMessage('Оферта удалена');
    } catch (error) {
      setOfferError(error instanceof Error ? error.message : 'Не удалось удалить оферту.');
    } finally {
      setIsUploadingOfferFile(false);
    }
  };

  const saveCashier = async () => {
    if (!canEditCashier || !activeProvider || !allFilled || isSavingCashier) return;
    setIsSavingCashier(true);
    setCashierError(null);
    try {
      const { apiService: api } = await import('../../services/api');
      const data = { paymentProvider: activeProvider.id, paymentCreds: keys };
      const updatedApiBot = cashierScope
        ? await api.adminUpdateBotCredentials(cashierScope.id, bot.id, data)
        : await api.updateBot(bot.id, data);
      applyIntegrationBot(updatedApiBot);
      setCashierSaved(true);
      setSelectedProvider(null);
      setKeys({});
      setToastType('success');
      setToastMessage(`Касса «${activeProvider.name}» успешно подключена`);
      window.setTimeout(() => setCashierSaved(false), 2500);
    } catch (error) {
      setCashierError(error instanceof Error ? error.message : 'Не удалось сохранить ключи.');
    } finally {
      setIsSavingCashier(false);
    }
  };

  return (
    <div className="w-full max-w-6xl mx-auto flex flex-col gap-6 pb-20">
      <PageHeader
        kicker="Интеграции"
        tone="green"
        title="Интеграции"
        hint="Подключение бота, касса и оферта"
      />

      <section
        ref={platformSectionRef}
        className={`rounded-2xl border border-border bg-card p-4 transition-shadow sm:p-5 ${
          highlightedBlock === 'platform' ? 'ring-2 ring-primary ring-offset-2 ring-offset-background' : ''
        }`}
        aria-labelledby="bot-integration-platform"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <span className="grid size-12 shrink-0 place-items-center rounded-xl border border-border bg-muted" aria-hidden="true">
              <PlatformGlyph platform={platform} size={27} connected={hasToken} />
            </span>
            <div className="min-w-0">
              <h3 id="bot-integration-platform" className="text-body font-bold">{platformLabel}</h3>
              <p className="mt-1 break-words text-body-sm text-fg-secondary">
                {hasUsername ? bot.username : isMax ? 'Токен из кабинета разработчика MAX' : 'Токен от @BotFather'}
              </p>
            </div>
          </div>
          <StatusBadge
            tone={isMax ? (hasToken ? 'success' : 'neutral') : telegramReady ? 'success' : hasTelegram ? 'warning' : 'neutral'}
            label={isMax ? (hasToken ? 'Подключён' : 'Не подключён') : telegramReady ? 'Подключён' : hasTelegram ? 'Ожидает /start' : 'Не подключён'}
          />
        </div>
        <p className="mt-3 text-meta text-fg-secondary">Мессенджер выбран при создании бота и не меняется.</p>
        {adminScope && (
          <p className="mt-2 break-words text-meta text-fg-secondary">
            Бот «{bot.name}» · Владелец: {ownerName ? `@${ownerName}` : `аккаунт #${adminScope.id}`}. Изменения попадут в журнал.
          </p>
        )}
        {!canEditToken && <p className="mt-2 text-meta text-fg-secondary">Токен этого бота недоступен для изменения.</p>}
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {canEditToken && (
            <Button type="button" onClick={openTokenForm} disabled={isSavingToken} aria-expanded={tokenPlatform === platform} aria-controls={tokenPlatform === platform ? 'messenger-token-form' : undefined} className="min-h-11 w-full sm:w-auto">
              <KeyRound className="size-4" aria-hidden="true" />
              {hasToken ? 'Изменить токен' : `Подключить ${platformLabel}`}
            </Button>
          )}
          {isMax && hasToken && bot.botUrl && (
            <a href={bot.botUrl} target="_blank" rel="noreferrer" className="inline-flex min-h-11 items-center rounded-lg px-2 text-sm font-medium text-primary hover:underline">
              Открыть бота
            </a>
          )}
          {hasTelegram && (
            <Button type="button" variant="ghost" onClick={() => void handleManualSync()} disabled={isSyncing} className="min-h-11">
              <RefreshCw className={`size-3.5 ${isSyncing ? 'animate-spin' : ''}`} aria-hidden="true" />
              {isSyncing ? 'Синхронизация…' : 'Синхронизировать'}
            </Button>
          )}
        </div>
        {canEditToken && tokenPlatform === platform && (
          <form id="messenger-token-form" onSubmit={(event) => { event.preventDefault(); void saveToken(); }} className="mt-4 border-t border-border pt-4">
            <label htmlFor="bot-platform-token" className="block text-body-sm font-medium text-fg-primary">
              {tokenPlatform === 'max' ? 'Токен бота MAX' : hasTelegram ? 'Новый токен от @BotFather' : 'Токен от @BotFather'}
            </label>
            <input
              id="bot-platform-token"
              type="password"
              value={token}
              onChange={(event) => { setToken(event.target.value); setTokenError(null); }}
              placeholder={tokenPlatform === 'max' ? undefined : '123456789:AA…'}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              disabled={isSavingToken}
              className="input mt-2 w-full"
            />
            {isMax && (
              <p className="mt-2 text-meta text-fg-secondary">Создайте бота в кабинете MAX и вставьте полученный токен. Доступ в закрытые каналы бот не выдаёт.</p>
            )}
            {hasTelegram && (
              <p className="mt-2 text-meta text-warning">
                {adminScope
                  ? 'Для смены токена используйте токен того же Telegram-бота. Сценарий и медиа сохранятся.'
                  : 'При смене токена медиа воронки сбросятся — их нужно будет загрузить заново.'}
              </p>
            )}
            {tokenError && (
              <p role="alert" className="mt-2 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-meta text-danger">
                {tokenError}
              </p>
            )}
            <div className="mt-3 flex flex-wrap items-center gap-2.5">
              <Button type="submit" size="sm" disabled={!token.trim() || isSavingToken}>
                {isSavingToken ? (
                  <span className="size-4 animate-spin rounded-full border-2 border-primary-foreground/40 border-t-primary-foreground" aria-hidden />
                ) : null}
                {isSavingToken ? 'Подключаем…' : hasToken ? 'Сохранить токен' : 'Подключить бота'}
              </Button>
              <button
                type="button"
                onClick={() => { setTokenPlatform(null); setToken(''); setTokenError(null); }}
                disabled={isSavingToken}
                className="text-body-sm font-semibold text-fg-tertiary hover:text-fg-secondary"
              >
                Отмена
              </button>
            </div>
          </form>
        )}
      </section>

      {/* Шаг START / Синхронизация — стильный блок с действиями для пользователя и администратора */}
      {hasTelegram && !bot.mediaSyncDone && (
        <div className="relative overflow-hidden rounded-[18px] border border-border bg-card p-4 sm:p-5 shadow-sm">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
            <div className="flex items-start gap-3.5 min-w-0">
              <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-[#229ED9]/15 text-[#229ED9] border border-[#229ED9]/30">
                <Send className="size-5" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <h4 className="text-body font-bold text-fg-primary">
                    Синхронизация Telegram-бота
                  </h4>
                  <span className="rounded-full bg-warning/15 px-2.5 py-0.5 text-micro font-medium text-warning border border-warning/30">
                    Ожидает первый запуск
                  </span>
                  {isAdmin && (
                    <span className="rounded-full bg-primary/15 px-2.5 py-0.5 text-micro font-medium text-primary border border-primary/30">
                      Режим администратора
                    </span>
                  )}
                </div>
                <p className="mt-1 text-body-sm text-fg-secondary leading-relaxed max-w-2xl">
                  Для отправки файлов и сценариев боту требуется первый запуск. Откройте бота и отправьте команду{' '}
                  <b className="text-fg-primary">/start</b>{' '}
                  {isAdmin ? '(как администратор вы можете отправить команду /start за пользователя)' : ''} либо нажмите кнопку синхронизации.
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5 shrink-0 self-start lg:self-center">
              <button
                type="button"
                onClick={openBotInTelegram}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-[#229ED9] px-4 text-body-sm font-semibold text-white shadow-sm transition-all hover:bg-[#1f8ec4] active:scale-[0.98]"
              >
                <ExternalLink className="size-4" aria-hidden="true" />
                Открыть бота и нажать /start
              </button>

              <Button
                variant="outline"
                size="sm"
                onClick={() => void handleManualSync()}
                disabled={isSyncing}
                className="h-10 px-4 rounded-xl border-border hover:bg-muted text-fg-primary gap-2"
              >
                <RefreshCw className={`size-4 text-primary ${isSyncing ? 'animate-spin' : ''}`} aria-hidden="true" />
                {isSyncing ? 'Синхронизируем…' : 'Синхронизировать'}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* ── 2. Касса: всегда раскрыта, лого платёжек видны сразу ── */}
      <section
        ref={cashierSectionRef}
        className={`flex flex-col gap-3 rounded-[20px] p-2 -m-2 transition-all duration-500 ${
          highlightedBlock === 'cashier'
            ? 'ring-2 ring-primary ring-offset-4 ring-offset-background shadow-[0_0_24px_rgba(37,99,235,0.25)]'
            : ''
        }`}
        aria-label="Касса"
      >
        {hasCashier && (
          <div className="flex flex-col gap-3 rounded-[16px] border border-success/40 bg-success-soft/60 px-4 py-3.5 dark:bg-success-soft/40">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex min-w-0 items-center gap-3">
                <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-success text-white">
                  <BadgeCheck className="size-5" aria-hidden />
                </span>
                <div className="min-w-0">
                  <p className="text-body font-bold">Касса подключена: {cashierName}</p>
                  <p className="text-meta text-fg-secondary">Укажите этот URL в личном кабинете платёжки — оплата будет приходить боту.</p>
                </div>
              </div>
              <Button
                variant="outline"
                size="sm"
                disabled={!canEditCashier}
                onClick={() => {
                  const current = PROVIDERS.find((p) => p.id === bot.paymentProvider)?.id ?? null;
                  setSelectedProvider(current);
                  setKeys({});
                  setCashierError(null);
                  setCashierSaved(false);
                }}
                className="gap-1.5"
              >
              <Settings2 className="size-3.5" data-icon="inline-start" />
              Изменить ключи
            </Button>
            </div>
            {paymentWebhookUrl && (
              <div className="flex items-center gap-2 rounded-[12px] border border-border bg-background/80 px-3 py-2.5">
                <code className="min-w-0 flex-1 truncate font-mono text-meta text-fg-secondary" title={paymentWebhookUrl}>
                  {paymentWebhookUrl}
                </code>
                <button
                  type="button"
                  onClick={copyWebhook}
                  aria-label="Скопировать webhook URL"
                  className="inline-flex size-8 shrink-0 items-center justify-center rounded-md border border-border bg-card text-fg-secondary transition-colors hover:bg-muted hover:text-foreground"
                >
                  <AnimatePresence mode="wait" initial={false}>
                    <motion.span
                      key={webhookCopied ? 'copied' : 'copy'}
                      initial={{ scale: 0.4, opacity: 0 }}
                      animate={{ scale: 1, opacity: 1 }}
                      exit={{ scale: 0.4, opacity: 0 }}
                      transition={{ duration: 0.1, ease: 'easeOut' }}
                      className="flex"
                    >
                      {webhookCopied ? <Check className="size-4 text-success" aria-hidden /> : <Copy className="size-4" aria-hidden />}
                    </motion.span>
                  </AnimatePresence>
                </button>
              </div>
            )}
          </div>
        )}

        {!hasCashier && (
          <p className="px-1 text-body-sm text-fg-secondary">
            Можно работать без кассы — бот соберёт заявки. Чтобы принимать оплату, выберите кассу:
          </p>
        )}

        <div className="flex flex-col gap-2.5 sm:grid sm:grid-cols-3 sm:gap-3">
          {PROVIDERS.filter((provider) => provider.id !== 'prodamus' || (hasCashier && bot.paymentProvider === 'prodamus')).map((provider) => {
            const isActiveCashier = hasCashier && bot.paymentProvider === provider.id;
            const isSelected = selectedProvider === provider.id;
            return (
              <button
                key={provider.id}
                type="button"
                aria-pressed={isSelected}
                disabled={!canEditCashier}
                onClick={() => {
                  setSelectedProvider(isSelected ? null : provider.id);
                  setKeys({});
                  setCashierError(null);
                  setCashierSaved(false);
                }}
                className={`flex w-full items-center gap-3 rounded-[16px] border p-3 text-left transition-all sm:flex-col sm:items-center sm:gap-0 sm:text-center sm:p-4 ${
                  isActiveCashier
                    ? 'border-success/60 bg-success-soft/40'
                    : isSelected
                      ? 'border-primary/60 ring-2 ring-ring/20'
                      : 'border-border bg-card hover:border-fg-tertiary/50'
                } ${hasCashier && !isActiveCashier && !isSelected ? 'opacity-60' : ''}`}
              >
                <span className="relative flex size-12 shrink-0 items-center justify-center rounded-[14px] bg-white shadow-xs dark:bg-white/95 sm:size-[84px] sm:rounded-[18px]">
                  <img src={provider.logo} alt={provider.name} className="size-8 object-contain sm:size-[64px]" />
                  {isActiveCashier ? (
                    <span className="absolute -right-1 -top-1 flex size-5 items-center justify-center rounded-full bg-success text-white ring-2 ring-[var(--color-surface)]">
                      <Check className="size-3" aria-hidden />
                    </span>
                  ) : isSelected ? (
                    <span className="absolute -right-1 -top-1 flex size-5 items-center justify-center rounded-full bg-primary text-primary-foreground ring-2 ring-[var(--color-surface)]">
                      <Check className="size-3" aria-hidden />
                    </span>
                  ) : null}
                </span>
                <span className="min-w-0 flex-1 sm:flex-none">
                  <span className="block truncate text-body font-bold sm:text-nowrap">{provider.name}</span>
                  <span className="mt-0.5 block truncate text-micro leading-snug text-fg-tertiary sm:whitespace-normal">
                    {isActiveCashier ? 'Подключена' : provider.desc.split('.')[0]}
                  </span>
                </span>
                {!isActiveCashier && !isSelected && (
                  <Check className="ml-auto size-4 shrink-0 text-fg-tertiary/40 sm:hidden" aria-hidden />
                )}
              </button>
            );
          })}
        </div>

        {canEditCashier && activeProvider && (
          <div className="rounded-[16px] border border-border bg-card p-4 sm:p-5">
            {hasCashier && bot.paymentProvider === activeProvider.id && (
              <p className="mb-3 rounded-lg border border-warning/30 bg-warning-soft px-3 py-2 text-meta text-warning">
                Введите ключи заново — сохранённые значения не показываются.
              </p>
            )}
            <div className="space-y-4">
              {activeProvider.fields.map((field) => (
                <div key={field.key} className="space-y-1.5">
                  <label htmlFor={`cashier-${field.key}`} className="block text-body-sm font-medium text-fg-primary">
                    {field.label}
                  </label>
                  <input
                    id={`cashier-${field.key}`}
                    type={['shop_id', 'merchant_login', 'domain'].includes(field.key) ? 'text' : 'password'}
                    autoComplete="off"
                    value={keys[field.key] || ''}
                    onChange={(event) => {
                      setKeys((prev) => ({ ...prev, [field.key]: event.target.value }));
                      setCashierError(null);
                      setCashierSaved(false);
                    }}
                    placeholder={field.placeholder}
                    className="input w-full"
                  />
                  <p className="text-meta text-fg-tertiary">Где взять: {field.help}</p>
                </div>
              ))}
              {cashierError && (
                <p role="alert" className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-body-sm text-danger">
                  {cashierError}
                </p>
              )}
              {cashierSaved && (
                <p className="flex items-center gap-1.5 text-body-sm text-success">
                  <Check className="size-4" aria-hidden="true" /> Касса подключена
                </p>
              )}
              <div className="flex items-center gap-3">
                <Button size="md" disabled={!allFilled || isSavingCashier} onClick={() => void saveCashier()}>
                  {isSavingCashier ? (
                    <span className="size-4 animate-spin rounded-full border-2 border-primary-foreground/40 border-t-primary-foreground" aria-hidden />
                  ) : cashierSaved ? (
                    <Check className="size-4" data-icon="inline-start" aria-hidden />
                  ) : null}
                  {isSavingCashier ? 'Сохраняем…' : cashierSaved ? 'Подключено' : hasCashier ? 'Сохранить ключи' : 'Подключить кассу'}
                </Button>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedProvider(null);
                    setKeys({});
                  }}
                  className="text-body-sm font-semibold text-fg-tertiary hover:text-fg-secondary"
                >
                  Отмена
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* ── 3. Оферта: компактный блок, либо файл либо ссылка ── */}
      <section className="flex flex-col gap-3" aria-label="Оферта">
        <div className="rounded-[16px] border border-border bg-card p-4 sm:p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-full bg-[var(--color-surface-2)] text-fg-secondary">
                <FileText className="size-4" aria-hidden="true" />
              </span>
              <div>
                <p className="text-body font-bold">Оферта</p>
                <p className="text-meta text-fg-tertiary">Клиент принимает условия перед покупкой</p>
              </div>
            </div>
            {bot.offerFileName || bot.offerFileUrl || bot.offerUrl ? (
              <StatusBadge tone="success" label="Указана" />
            ) : (
              <span className="rounded-full bg-muted px-2.5 py-0.5 text-micro font-medium text-fg-tertiary">Не указана</span>
            )}
          </div>

          {/* Скрытый инпут файла доступен всегда для первоначальной загрузки и быстрой замены */}
          <input
            ref={offerFileInputRef}
            type="file"
            accept=".pdf,.docx,.doc,.rtf,.odt,.txt,application/pdf,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/rtf,text/rtf,application/vnd.oasis.opendocument.text,text/plain"
            className="hidden"
            onClick={(e) => {
              e.currentTarget.value = '';
            }}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void uploadOfferFile(file);
            }}
          />

          {/* Если оферта уже есть: показываем компактную строку с кнопками Открыть, Заменить (для файла) и Удалить */}
          {bot.offerFileName || bot.offerFileUrl || bot.offerUrl ? (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-[var(--color-surface-2)] p-3">
              <div className="flex min-w-0 flex-1 items-center gap-2.5">
                <FileText className="size-4 shrink-0 text-primary" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-body-sm font-medium text-fg-primary">
                    {bot.offerFileName || bot.offerUrl}
                  </p>
                  <p className="text-micro text-fg-tertiary">
                    {bot.offerFileName || bot.offerFileUrl ? 'Документ (файл оферты)' : 'Внешняя ссылка'}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2">
                {(bot.offerFileUrl || bot.offerUrl) && (
                  <a
                    href={bot.offerFileUrl || bot.offerUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 rounded-lg bg-primary/10 px-3 py-1.5 text-body-sm font-semibold text-primary transition hover:bg-primary/20"
                  >
                    <ExternalLink className="size-3.5" aria-hidden="true" />
                    <span>Открыть</span>
                  </a>
                )}
                {Boolean(bot.offerFileName || bot.offerFileUrl) && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => offerFileInputRef.current?.click()}
                    disabled={isUploadingOfferFile}
                    className="text-fg-secondary hover:text-fg-primary"
                  >
                    <Upload className="size-3.5" data-icon="inline-start" aria-hidden />
                    <span>{isUploadingOfferFile ? 'Загрузка…' : 'Заменить'}</span>
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void removeOffer()}
                  disabled={isUploadingOfferFile || isSavingOffer}
                  className="text-danger hover:border-danger/40 hover:bg-danger-soft hover:text-danger"
                >
                  <Trash2 className="size-3.5" data-icon="inline-start" aria-hidden />
                  <span>Удалить оферту</span>
                </Button>
              </div>
            </div>
          ) : (
            /* Если оферты нет: выбор режима (что-то одно — Файл или Ссылка) */
            <div className="mt-3">
              {!isMax && <div className="flex items-center gap-1.5 rounded-xl bg-[var(--color-surface-2)] p-1 w-fit">
                <button
                  type="button"
                  onClick={() => { setOfferMode('file'); setOfferError(null); }}
                  className={`rounded-lg px-3 py-1 text-body-sm font-semibold transition ${
                    offerMode === 'file'
                      ? 'bg-card text-fg-primary shadow-sm'
                      : 'text-fg-tertiary hover:text-fg-secondary'
                  }`}
                >
                  📄 Загрузить файл
                </button>
                <button
                  type="button"
                  onClick={() => { setOfferMode('url'); setOfferError(null); }}
                  className={`rounded-lg px-3 py-1 text-body-sm font-semibold transition ${
                    offerMode === 'url'
                      ? 'bg-card text-fg-primary shadow-sm'
                      : 'text-fg-tertiary hover:text-fg-secondary'
                  }`}
                >
                  🔗 Указать ссылку
                </button>
              </div>}

              {!isMax && offerMode === 'file' ? (
                <div className="mt-3">
                  <Button
                    size="md"
                    variant="outline"
                    disabled={isUploadingOfferFile || !bot.mediaSyncDone}
                    onClick={() => offerFileInputRef.current?.click()}
                  >
                    <Upload className="size-4" data-icon="inline-start" aria-hidden />
                    {isUploadingOfferFile ? 'Загружаем…' : 'Выбрать файл оферты'}
                  </Button>
                  <p className="mt-2 text-meta text-fg-tertiary">
                    Поддерживаются PDF, DOC, DOCX, RTF, ODT, TXT (до 20 МБ). Файл хранится в Telegram и открывается по защищённой ссылке.
                  </p>
                  {!bot.mediaSyncDone && (
                    <p className="mt-1 text-meta text-warning">
                      Сначала нажмите START в созданном боте, чтобы активировать загрузку.
                    </p>
                  )}
                </div>
              ) : (
                <div className="mt-3">
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <input
                      type="url"
                      value={offerUrl}
                      onChange={(event) => {
                        setOfferUrl(event.target.value);
                        setOfferError(null);
                        setOfferSaved(false);
                      }}
                      placeholder="https://example.com/oferta"
                      className="input w-full flex-1"
                      aria-label="Ссылка на оферту"
                    />
                    <Button
                      size="md"
                      disabled={isSavingOffer || !offerUrl.trim()}
                      onClick={() => void saveOffer()}
                      className="shrink-0"
                    >
                      {isSavingOffer ? (
                        <span className="size-4 animate-spin rounded-full border-2 border-primary-foreground/40 border-t-primary-foreground" aria-hidden />
                      ) : offerSaved ? (
                        <Check className="size-4" data-icon="inline-start" aria-hidden />
                      ) : null}
                      {isSavingOffer ? 'Сохраняем…' : offerSaved ? 'Сохранено' : 'Сохранить'}
                    </Button>
                  </div>
                  <p className="mt-2 text-meta text-fg-tertiary">
                    Прямая ссылка на страницу с вашими условиями или договором оферты.
                  </p>
                </div>
              )}
            </div>
          )}

          {offerError && (
            <p className="mt-2 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-meta text-danger">
              {offerError}
            </p>
          )}
        </div>
      </section>
    </div>
  );
}
