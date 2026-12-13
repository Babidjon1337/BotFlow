import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { motion } from "framer-motion";
import {
  ArrowDownRight,
  Bot,
  CalendarClock,
  Check,
  ChevronRight,
  History,
  CreditCard,
  ExternalLink,
  GitBranch,
  Mail,
  MessageCircle,
  Plus,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";

import { useAppState } from "../../providers/AppStateProvider";
import { useAlert } from "../AlertProvider";
import { Button } from "../ui/button";
import { useBotToggle } from "../../hooks/useBotToggle";
import type { BillingState } from "../../services/api";
import type { BotConfig } from "../../types";

const MONTH_PRICE = 990;

const formatDate = (value?: string | null) => {
  if (!value) return "Дата уточняется";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Дата уточняется";
  return new Intl.DateTimeFormat("ru-RU", {
    day: "numeric",
    month: "long",
    hour: "2-digit", minute: "2-digit",
  }).format(date);
};

const formatPrice = (amount: number) => `${amount.toLocaleString("ru-RU")} ₽`;

const field = "w-full rounded-xl border border-border bg-muted/40 px-3.5 py-3 text-base text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/15";
const panel = "rounded-[20px] border border-border bg-card p-4 sm:p-5";
const link = "inline-flex min-h-11 items-center gap-1 py-2 text-sm font-semibold text-primary hover:underline disabled:opacity-50";
const valid = (value: string) => value.trim().length <= 254 && /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/.test(value.trim());
const current = (bot: BotConfig) => bot.subscriptionStatus === "active" &&
  (!bot.subscriptionEndsAt || Date.parse(bot.subscriptionEndsAt) > Date.now());
const price = (bot: BotConfig) => bot.subscriptionAmountRub || MONTH_PRICE;

function BillingSheet({ title, name, close, busy, children, footer }: {
  title: string;
  name: string;
  close: () => void;
  busy?: boolean;
  children: ReactNode;
  footer?: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  return (
    <dialog ref={ref} aria-label={title} onCancel={event => {
      event.preventDefault();
      if (!busy) close();
    }} onClick={event => {
      if (!busy && event.target === event.currentTarget) close();
    }} className="fixed inset-0 mx-auto mt-auto mb-0 max-h-none w-full max-w-lg overflow-visible rounded-t-3xl bg-card text-foreground dark:scheme-dark shadow-2xl backdrop:bg-black/55 backdrop:backdrop-blur-sm sm:my-auto sm:rounded-3xl">
      <div className="flex max-h-[92dvh] flex-col overflow-hidden rounded-[inherit] border border-border pb-[max(env(safe-area-inset-bottom),var(--tg-content-safe-area-inset-bottom,0px))]">
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-border px-4 py-3 sm:px-6">
          <div className="min-w-0">
            <p className="text-xs font-semibold text-primary">{title}</p>
            <h2 className="truncate text-lg font-bold" title={name}>{name}</h2>
          </div>
          <button type="button" aria-label="Закрыть" disabled={busy} onClick={close}
            className="-mr-2 grid size-11 shrink-0 place-items-center rounded-full text-fg-secondary hover:bg-muted"><X className="size-5"/></button>
        </header>
        <div className="min-h-0 space-y-4 overflow-y-auto overscroll-contain p-4 sm:p-6">{children}</div>
        {footer && <footer className="shrink-0 border-t border-border px-4 py-3 sm:px-6">{footer}</footer>}
      </div>
    </dialog>
  );
}

export const Subscription = () => {
  const {
    appState,
    setAppState,
    setActiveTab,
    setToastMessage,
    setToastType,
    isAdmin,
    selectBot,
    handleCreateBotClick,
  } = useAppState();
  const { showConfirm } = useAlert();
  const [busyBotId, setBusyBotId] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [offerAccepted, setOfferAccepted] = useState(false);
  const { toggleBot, isToggling } = useBotToggle();
  const [renew, setRenew] = useState(false);
  const [payCard, setPayCard] = useState("");
  const [wallet, setWallet] = useState<BillingState["cards"]>([]);
  const [payments, setPayments] = useState<BillingState["payments"]>([]);
  const [loaded, setLoaded] = useState(false);
  const [purchaseError, setPurchaseError] = useState("");
  const [binding, setBinding] = useState(false);
  const [purchaseBot, setPurchaseBot] = useState<BotConfig | null>(null);
  const [detailsBot, setDetailsBot] = useState<BotConfig | null>(null);
  const [email, setEmail] = useState(appState.userEmail || "");
  const [savingEmail, setSavingEmail] = useState(false);
  const [emailError, setEmailError] = useState<string | null>(null);
  const [hasSavedCard, setHasSavedCard] = useState(false);
  const [savedCardTitle, setSavedCardTitle] = useState<string | null>(null);
  const [cardConsent, setCardConsent] = useState(false);
  const [pendingSetupId, setPendingSetupId] = useState<string | null>(() => localStorage.getItem("billing-card-setup-id"));

  useEffect(() => setEmail(appState.userEmail || ""), [appState.userEmail]);

  const loadBilling = useCallback(async (showIndicator = false) => {
    if (showIndicator) setRefreshing(true);
    try {
      const { apiService } = await import("../../services/api");
      const { mapApiBot } = await import("../../services/botMapper");
      const [billing, botsRes] = await Promise.all([
        apiService.getBillingStatus(),
        apiService.getBots(),
      ]);
      setAppState((prev) => ({
        ...prev,
        subscriptionStatus: billing.subscription_status,
        subscriptionUntil: billing.subscription_until,
        subscriptionAutoRenew: billing.subscription_auto_renew,
        billingEnabled: billing.billing_enabled,
        userEmail: billing.email || "",
        emailReceiptsEnabled: billing.email_receipts_enabled,
        emailBillingNotificationsEnabled: billing.email_billing_notifications_enabled,
        bots: botsRes.bots.map(mapApiBot),
      }));
      setWallet(billing.cards || []);
      setPayments(billing.payments || []);
      setLoaded(true);
      setHasSavedCard(Boolean(billing.has_saved_payment_method));
      setSavedCardTitle(billing.payment_method_title || null);
    } catch {
      {
        setToastType("error");
        setToastMessage("Не удалось обновить данные подписки.");
      }
    } finally {
      setRefreshing(false);
    }
  }, [setAppState, setToastMessage, setToastType]);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadBilling(), 0);
    return () => window.clearTimeout(timer);
  }, [loadBilling]);

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") void loadBilling();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [loadBilling]);

  const billingEnabled = Boolean(appState.billingEnabled);
  const bots = appState.bots;
  const included = isAdmin || appState.subscriptionStatus === "active";
  const primary = wallet?.[0];
  const due = (b: BotConfig) => b.subscriptionRetryAt || b.subscriptionEndsAt || "";
  const renewing = bots.filter(b => !included && !b.hasLifetimeLicense && b.status === "active" &&
    b.subscriptionStatus === "active" && b.subscriptionAutoRenew && due(b) && primary)
    .sort((a,b) => Date.parse(due(a)) - Date.parse(due(b)));
  const next = renewing[0];
  const total = renewing.reduce((sum,b) => sum + price(b), 0);

  const startCheckout = async (bot: BotConfig) => {
    if (!billingEnabled || !offerAccepted) return;
    setBusyBotId(bot?.id ?? "new");
    try {
      const { apiService } = await import("../../services/api");
      const checkout = await apiService.createBillingCheckout(
        "pro",
        email.trim(),
        bot.id, true, renew, purchasePrice,
      );
      setPurchaseBot(null);
      void loadBilling();
      const telegram = (window as Window & {
        Telegram?: { WebApp?: { openLink?: (url: string) => void } };
      }).Telegram?.WebApp;
      if (telegram?.openLink) telegram.openLink(checkout.confirmationUrl);
      else window.location.assign(checkout.confirmationUrl);
    } catch (error) {
      setToastType("error");
      void loadBilling();
      setPurchaseError(error instanceof Error ? error.message : "Не удалось создать платёж.");
    } finally {
      setBusyBotId(null);
    }
  };

  const startCardSetup = async () => {
    if (!cardConsent || busyBotId) return;
    setBusyBotId("card");
    try {
      const { apiService } = await import("../../services/api");
      const setup = await apiService.startPaymentMethodSetup(true);
      localStorage.setItem("billing-card-setup-id", setup.setupId);
      setPendingSetupId(setup.setupId);
      if (!setup.confirmationUrl) {
        await apiService.confirmPaymentMethodSetup(setup.setupId);
        setPendingSetupId(null);
        localStorage.removeItem("billing-card-setup-id");
        setCardConsent(false);
        setBinding(false);
        await loadBilling();
        return;
      }
      const telegram = (window as Window & { Telegram?: { WebApp?: { openLink?: (url: string) => void } } }).Telegram?.WebApp;
      if (telegram?.openLink) telegram.openLink(setup.confirmationUrl);
      else window.location.assign(setup.confirmationUrl);
    } catch (error) {
      setToastType("error");
      setToastMessage(error instanceof Error ? error.message : "Не удалось привязать карту.");
    } finally {
      setBusyBotId(null);
    }
  };

  const confirmCardSetup = async () => {
    if (!pendingSetupId || busyBotId) return;
    setBusyBotId("card");
    try {
      const { apiService } = await import("../../services/api");
      const billing = await apiService.confirmPaymentMethodSetup(pendingSetupId);
      setHasSavedCard(Boolean(billing.has_saved_payment_method));
      setSavedCardTitle(billing.payment_method_title || null);
      localStorage.removeItem("billing-card-setup-id");
      setPendingSetupId(null);
      setCardConsent(false);
      setBinding(false);
      setToastType("success");
      setToastMessage("Карта подтверждена и назначена основной.");
      await loadBilling();
    } catch (error) {
      setToastType("error");
      setToastMessage(error instanceof Error ? error.message : "YooKassa ещё не подтвердила карту.");
    } finally {
      setBusyBotId(null);
    }
  };

  const changeCard = (id: string, makePrimary: boolean) => {
    showConfirm({
      type: "warning",
      title: makePrimary ? "Сделать карту основной?" : "Отвязать карту?",
      message: makePrimary ? "Будущие продления всех ваших ботов будут списываться с этой карты."
        : wallet?.length === 1 ? "Автопродление всех ботов выключится. Оплаченный срок сохранится." : "Карта будет удалена из BotFlow.",
      confirmText: makePrimary ? "Сделать основной" : "Отвязать", cancelText: "Отмена",
      onConfirm: () => void (async () => {
        setBusyBotId("card");
        try {
          const { apiService } = await import("../../services/api");
          await apiService.updateCard(id, makePrimary);
          await loadBilling();
        } catch (e) {
          setToastType("error");
          setToastMessage(e instanceof Error ? e.message : "Не удалось изменить карту");
        } finally { setBusyBotId(null); }
      })(),
    });
  };

  const payAndStart = async () => {
    if (!purchaseBot || !offerAccepted || busyBotId || !valid(email)) return;
    if (!payCard) return startCheckout(purchaseBot);
    setBusyBotId(purchaseBot.id);
    try {
      const { apiService } = await import("../../services/api");
      const result = await apiService.activateBotWithSavedCard(purchaseBot.id, purchasePrice, true, email.trim(), renew, payCard);
      setPurchaseBot(null);
      if (result.status === "payment_pending") {
        setToastType("success");
        setToastMessage("После подтверждения оплаты бот запустится автоматически.");
      } else {
        setToastType("success");
        setToastMessage("Оплата подтверждена, бот запущен.");
      }
      await loadBilling();
    } catch (error) {
      setToastType("error");
      void loadBilling();
      setPurchaseError(error instanceof Error ? error.message : "Не удалось оплатить и запустить бота.");
    } finally {
      setBusyBotId(null);
    }
  };

  const toggleAutoRenew = async (bot: BotConfig, enabled: boolean) => {
    if (busyBotId) return;
    setBusyBotId(bot.id);
    try {
      const { apiService } = await import("../../services/api");
      if (enabled) await apiService.setBillingAutoRenew(bot.id, true);
      else await apiService.cancelBilling(bot.id);
      await loadBilling();
      setToastType("success");
      setToastMessage(enabled ? "Автопродление включено." : "Автопродление отключено.");
    } catch (error) {
      setToastType("error");
      setToastMessage(error instanceof Error ? error.message : "Не удалось изменить автопродление.");
    } finally {
      setBusyBotId(null);
    }
  };

  const requestCancel = (bot: BotConfig, endsAt: string | null) => {
    showConfirm({
      type: "warning",
      title: "Отключить автопродление?",
      message: `${endsAt && Date.parse(endsAt) <= Date.now() ? "Повторы прекратятся, и бот остановится." : `«${bot.name}» останется доступен до ${formatDate(endsAt)}.`}`,
      confirmText: "Отключить",
      cancelText: "Оставить",
      onConfirm: () => void toggleAutoRenew(bot, false),
    });
  };

  const saveEmail = async () => {
    if (savingEmail) return;
    const value = email.trim();
    if (!valid(value)) {
      setEmailError("Проверьте адрес электронной почты.");
      return;
    }
    setSavingEmail(true);
    setEmailError(null);
    try {
      const { apiService } = await import("../../services/api");
      await apiService.updateNotificationSettings({
        email: value || undefined,
        emailReceiptsEnabled: true,
        emailBillingNotificationsEnabled: appState.emailBillingNotificationsEnabled !== false,
      });
      setAppState((prev) => ({ ...prev, userEmail: value }));
      setToastType("success");
      setToastMessage(value ? "Email сохранён для следующих чеков." : "Настройки email сохранены.");
    } catch (error) {
      setEmailError(error instanceof Error ? error.message : "Не удалось сохранить email.");
    } finally {
      setSavingEmail(false);
    }
  };


  const prepareRenewal = () => {
    if (!primary) setBinding(true);
    if (!valid(appState.userEmail || "")) setEmailError("Для автопродления сохраните email для чеков.");
    document.getElementById("wallet")?.scrollIntoView({behavior:"smooth"});
  };

  const openPurchase = (bot: BotConfig) => {
    setPurchaseError("");
    setOfferAccepted(false);
    setRenew(false);
    setPayCard(primary?.id || "");
    setPurchaseBot(bot);
  };
  const purchasePrice = MONTH_PRICE;
  useEffect(() => {
    if (!loaded) return;
    const target = sessionStorage.getItem("billing-bot");
    const bot = bots.find(b => b.id === target);
    if (bot) {
      sessionStorage.removeItem("billing-bot");
      if (!current(bot) && !included && !bot.hasLifetimeLicense) {
        setPayCard(primary?.id || "");
        setPurchaseBot(bot);
      }
    }
  }, [loaded, bots, included, primary]);

  useEffect(() => {
    if (!payments?.some(p => p.status === "pending" && Date.now() - Date.parse(p.date) < 600000)) return;
    const timer = window.setTimeout(() => void loadBilling(), 8000);
    return () => clearTimeout(timer);
  }, [payments, loadBilling]);

  return (
    <motion.main initial={{opacity:0}} animate={{opacity:1}} transition={{duration:0.18}}
      className="mx-auto flex w-full min-w-0 max-w-3xl flex-col gap-4 text-foreground sm:gap-6">
      <h1 className="sr-only">Подписка</h1>
      <section aria-live="polite" className={panel+" relative bg-linear-to-br from-primary/10 to-transparent"}>
        <button aria-label="Обновить подписку" className={link+" absolute top-1.5 right-1.5 min-w-11 justify-center rounded-full hover:bg-muted sm:top-2 sm:right-3 sm:px-3"} disabled={refreshing} onClick={() => void loadBilling(true)}>
          <RefreshCw className={`size-[18px] ${refreshing ? "animate-spin" : ""}`}/> <span className="hidden sm:inline">Обновить</span>
        </button>
        <h2 className="flex items-center gap-2 pr-9 text-sm font-medium text-fg-secondary sm:pr-32">
          <CalendarClock className="size-[18px] shrink-0 text-primary"/>
          {!loaded ? "Проверяем подписки…" : next ? "Ближайшее списание" : "Нет предстоящих списаний за ботов"}
        </h2>
        {next && <>
          <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <strong className="text-3xl tracking-tight tabular-nums sm:text-4xl">{formatPrice(price(next))}</strong>
            <span className="text-sm font-semibold">{formatDate(due(next))}</span>
          </div>
          <p className="mt-1 truncate text-sm text-fg-secondary">{next.name}</p>
          {renewing.length > 1 && <div className="mt-3 flex justify-between gap-2 border-t border-border pt-3 text-sm">
            <span className="text-fg-secondary">Всего за 30 дней</span><strong>{formatPrice(total)}</strong>
          </div>}
        </>}
        {loaded && !next && !!bots.length && !included && bots.some(b => !b.hasLifetimeLicense) &&
          <p className="mt-2 text-sm">Выключенные боты не продлеваются автоматически.</p>}
      </section>
      <section className="space-y-2 sm:space-y-3">
        <div className="flex items-center justify-between"><h2 className="text-lg font-bold">Мои боты</h2>
          {!!bots.length && <button className={link} onClick={()=>handleCreateBotClick()}><Plus className="size-4"/>Создать бота</button>}
        </div>
        {!bots.length && <div className={panel}><p className="mb-4 text-sm">Создайте и настройте бота бесплатно. Запуск — 990 ₽ за 30 дней.</p><Button size="md" className="text-white" onClick={() => handleCreateBotClick()}>Создать бота</Button></div>}
        {bots.map(bot => {
          const running = bot.status === "active";
          const free = included || bot.hasLifetimeLicense;
          const paid = current(bot);
          const pending = payments?.find(p => String(p.botId) === bot.id && p.status === "pending");
          const retry = running && !paid && bot.subscriptionAutoRenew && bot.subscriptionRetryAt;
          const auto = !!bot.subscriptionAutoRenew && !!primary;
          const text = bot.hasLifetimeLicense ? "Бессрочный доступ" : included ? "Входит в доступ аккаунта"
            : pending ? "Ожидаем подтверждение ЮKassa" : retry ? "Повтор списания · "+formatDate(bot.subscriptionRetryAt)
            : paid ? (running && auto ? "Спишем " : "Доступ до ")+formatDate(bot.subscriptionEndsAt)
            : bot.subscriptionEndsAt ? "Срок оплаты истёк" : "Настройка бесплатна";
          return <article key={bot.id} className={panel+" min-w-0 pb-2 sm:pb-3"}>
            <div className="flex items-start gap-3">
              <div className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary"><Bot className="size-5"/></div>
              <div className="min-w-0 flex-1">
                <h3 className="[overflow-wrap:anywhere] font-bold">{bot.name}</h3>
                <span className={running ? "text-xs text-success" : "text-xs text-fg-tertiary"}>{running ? "● Работает" : "Выключен"}</span>
              </div>
              {!free && <div className="shrink-0 text-right"><strong>{formatPrice(paid ? bot.subscriptionAmountRub ?? MONTH_PRICE : MONTH_PRICE)}</strong><p className="text-xs text-fg-tertiary">за 30 дней</p></div>}
            </div>
            <div className="mt-3 flex flex-col border-y border-border py-1.5 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
              <span className="py-1 text-sm text-fg-secondary">{text}
                {!running && paid && auto && !free && <span className="block text-xs">Пока бот выключен, списаний нет</span>}
              </span>
              {!free && (paid || retry || (running && auto)) && bot.subscriptionAmountRub !== 0 &&
                <button role="switch" aria-checked={auto} disabled={!!busyBotId} className="flex min-h-11 items-center justify-between gap-3 text-sm font-medium"
                  onClick={() => auto ? requestCancel(bot, bot.subscriptionEndsAt ?? null)
                    : !primary || !valid(appState.userEmail || "") ? prepareRenewal()
                    : showConfirm({type:"warning",title:"Включить автопродление?",message:`С ${savedCardTitle || "основной карты"} спишем ${formatPrice(price(bot))} каждые 30 дней за «${bot.name}», пока бот включён. Первое списание — ${formatDate(bot.subscriptionEndsAt)}.`,confirmText:"Включить",cancelText:"Отмена",onConfirm:()=>void toggleAutoRenew(bot,true)})}>
                  Автопродление<span className={`w-12 rounded-full p-1 transition-colors ${auto?"bg-primary":"bg-fg-tertiary/50"}`}><span className={`block size-5 rounded-full bg-white shadow-sm transition-transform ${auto?"translate-x-5":""}`}/></span>
                </button>}
            </div>
            <div className="mt-1 flex flex-col gap-1 sm:mt-2 sm:flex-row sm:items-center sm:justify-between sm:gap-2">
              <button className={link+" justify-between sm:justify-start"} onClick={() => setDetailsBot(bot)}>Что входит в тариф <ChevronRight className="size-4"/></button>
              {pending?.url && <a className={link+" justify-center rounded-xl bg-primary/10 px-2"} href={pending.url} target="_blank" rel="noreferrer">Продолжить оплату <ExternalLink className="size-4"/></a>}
              {!running && (paid || free) ? <Button size="md" className="mb-2 text-white sm:mb-0" disabled={isToggling[bot.id]} onClick={() => void toggleBot(bot)}>Запустить без оплаты</Button>
                : !free && !paid && !pending && (bot.username==="@unknown" ?
                  <Button size="md" variant="outline" onClick={()=>{selectBot(bot.id);setActiveTab("integrations")}}>Подключить Telegram</Button>
                  : <Button size="md" className="mb-2 h-auto min-h-11 px-2 py-2 whitespace-normal text-white sm:mb-0 sm:px-4" disabled={!billingEnabled || !loaded} onClick={() => openPurchase(bot)}>{billingEnabled ? `Оплатить и запустить · ${formatPrice(MONTH_PRICE)}` : "Оплата недоступна"}</Button>)}
            </div>
          </article>;
        })}
      </section>
      {appState.subscriptionAutoRenew && <section className={panel}>
        <h2 className="font-bold">Подписка аккаунта</h2>
        <p className="text-sm text-fg-secondary">Действует до {formatDate(appState.subscriptionUntil)}</p>
        <button className={link} onClick={()=>showConfirm({type:"warning",title:"Отключить продление аккаунта?",message:"Оплаченный срок сохранится.",confirmText:"Отключить",cancelText:"Назад",onConfirm:()=>void import("../../services/api").then(({apiService})=>apiService.cancelBilling()).then(()=>loadBilling()).catch(()=>{setToastType("error");setToastMessage("Не удалось отключить продление.")})})}>Отключить автопродление</button>
      </section>}
      <section id="wallet" className={panel+" scroll-mt-20"}>
        <h2 className="flex items-center gap-2 text-lg font-bold"><CreditCard className="size-5 text-primary"/>Способы оплаты</h2>
        {!hasSavedCard && <p className="mt-2 text-sm text-fg-secondary">Для автопродления нужна карта и почта для чеков.</p>}
        {wallet?.map(c => <div key={c.id} className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-muted/50 px-3 py-2 text-sm">
          <div className="font-semibold">{c.title}{c.primary && <span className="ml-2 text-xs text-success">Основная</span>}</div>
          <div className="flex w-full flex-wrap items-center justify-between gap-x-3 sm:w-auto">
            {!c.primary && <button className={link} disabled={!!busyBotId} onClick={() => changeCard(c.id,true)}>Сделать основной</button>}
            {(!c.primary || wallet.length === 1) && <button disabled={!!busyBotId} className="min-h-11 py-2 text-fg-secondary hover:text-danger" onClick={()=>changeCard(c.id,false)}>Отвязать</button>}
          </div>
        </div>)}
        {billingEnabled && <button className={link+" mt-2"} onClick={()=>setBinding(!binding)}><Plus className="size-4"/>Добавить карту</button>}
        {binding && <div className="space-y-3 rounded-xl border border-border p-3 text-sm">
          <label className="flex items-start gap-2"><input className="mt-1 size-5 shrink-0 accent-primary" type="checkbox" checked={cardConsent} onChange={e=>setCardConsent(e.target.checked)}/>Сохранить карту в ЮKassa и сделать основной для включённых продлений. Сейчас деньги не спишутся.</label>
          <Button size="md" className="w-full px-2 text-white sm:w-auto" disabled={!cardConsent || !!busyBotId} onClick={()=>void startCardSetup()}>Перейти в ЮKassa</Button>
        </div>}
        {pendingSetupId && <Button size="md" className="mt-2 w-full text-white" disabled={!!busyBotId} onClick={()=>void confirmCardSetup()}>Проверить привязку</Button>}
        <div className="mt-4 border-t border-border pt-4">
          <label htmlFor="receipt" className="mb-2 flex items-center gap-2 text-sm font-semibold"><Mail className="size-4 text-primary"/>Email для чеков</label>
          <div className="grid gap-2 sm:grid-cols-[1fr_auto] sm:items-center"><input id="receipt" type="email" autoComplete="email" value={email} placeholder="name@example.com" className={field+" min-w-0"} onChange={e=>setEmail(e.target.value)}/>
          <Button size="md" variant="outline" disabled={savingEmail || email.trim()===appState.userEmail} onClick={()=>void saveEmail()}>Сохранить</Button></div>
          <p className="mt-2 text-xs text-fg-secondary">Обязателен для оплаты и автопродления всех ботов.</p>
          {emailError && <p role="alert" className="text-sm text-danger">{emailError}</p>}
        </div>
      </section>
      <details className={panel+" group py-2 sm:py-3"}>
        <summary className="flex min-h-11 cursor-pointer items-center gap-2 font-semibold"><History className="size-5 text-primary"/>История платежей<ChevronRight className="ml-auto size-4 transition-transform group-open:rotate-90"/></summary>
        {!payments?.length && <p className="pt-4 text-sm text-fg-secondary">Платежей пока нет</p>}
        {payments?.map(p=><div key={p.id} className="mt-3 flex justify-between gap-2 border-t border-border pt-3 text-sm">
          <div className="min-w-0 break-words">{p.name}<p className="text-xs text-fg-secondary">{p.renewal?"Продление":"Оплата"} · {formatDate(p.date)}</p></div>
          <div className="shrink-0 text-right">{formatPrice(p.amount)}<p className="text-xs text-fg-secondary">{p.status==="succeeded"?"Оплачено":p.status==="pending"?"В обработке":"Не оплачено"}</p></div>
        </div>)}
      </details>
      <a className={link+" self-center"} href="/legal/offer" target="_blank" rel="noreferrer">Публичная оферта <ExternalLink className="size-4"/></a>
      {detailsBot && (
        <BillingSheet title="Состав тарифа" name={detailsBot.name} close={() => setDetailsBot(null)}>
            <div className="divide-y divide-border">
              <div className="flex items-center gap-3 py-3.5">
                <MessageCircle className="size-4 text-[#229ED9]" aria-hidden="true" />
                <div><p className="text-sm font-semibold text-foreground">Telegram</p><p className="text-micro text-fg-tertiary">Платформа вашего бота</p></div>
                <Check className="ml-auto size-4 text-success" aria-label="Включено" />
              </div>
              <div className="flex items-center gap-3 py-3.5">
                <GitBranch className="size-4 text-primary" aria-hidden="true" />
                <div><p className="text-sm font-semibold text-foreground">Воронка продаж</p><p className="text-micro text-fg-tertiary">Сценарии, платежи, CRM, рассылки и аналитика</p></div>
                <Check className="ml-auto size-4 text-success" aria-label="Включено" />
              </div>
            </div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl bg-muted/50 px-3.5 py-3">
              <span className="text-micro text-fg-secondary">{detailsBot.hasLifetimeLicense || included ? "Оплата" : "Стоимость доступа"}</span>
              <strong className="font-mono text-sm tabular-nums text-foreground">{detailsBot.hasLifetimeLicense || included ? "Не требуется" : `${formatPrice(price(detailsBot))} / 30 дней`}</strong>
            </div>
            <Button size="md" className="mt-4 w-full rounded-xl px-2 text-white" onClick={() => { selectBot(detailsBot.id); setActiveTab("build"); setDetailsBot(null); }}>Настроить воронку <ArrowDownRight className="size-4" aria-hidden="true" /></Button>
        </BillingSheet>
      )}

      {purchaseBot && (
        <BillingSheet title="Оплата подписки" name={purchaseBot.name} busy={!!busyBotId}
          close={() => setPurchaseBot(null)} footer={
          <Button size="md" className="h-12 w-full rounded-xl px-2 whitespace-normal text-white" disabled={!billingEnabled || !offerAccepted || !valid(email) || !!busyBotId || (!!payCard && primary?.id!==payCard)} onClick={()=>void payAndStart()}>
            <ShieldCheck className="size-4"/>{busyBotId ? "Проверяем…" : (payCard?"Списать ":"Перейти к оплате · ")+formatPrice(purchasePrice)}
          </Button>
          }>
          <div className="rounded-2xl bg-primary/10 p-4">
            <strong className="text-2xl">{formatPrice(purchasePrice)}</strong> за 30 дней
            <p className="mt-1 text-sm text-fg-secondary">Telegram, воронка продаж, платежи, CRM, рассылки и аналитика</p>
          </div>
          <label className="block text-sm font-medium">Способ оплаты
            <select className={field+" mt-2 [&>option]:bg-card"} value={payCard} onChange={e=>{setPayCard(e.target.value); setRenew(false)}}>
              {primary && <option value={primary.id}>{primary.title} · основная</option>}
              <option value="">{primary ? "Другая карта через ЮKassa" : "ЮKassa"}</option>
            </select>
          </label>
          <label className="block text-sm font-medium">Email для чеков
            <input type="email" required autoComplete="email" placeholder="name@example.com" className={field+" mt-2"} value={email} onChange={e=>setEmail(e.target.value)}/>
          </label>
          {!valid(email) && <p className="text-xs text-fg-secondary">Введите адрес для получения чеков. Сохраним его для следующих оплат.</p>}
          <label className="flex min-h-11 items-start gap-3 py-2 text-sm"><input type="checkbox" className="size-5 shrink-0 accent-primary" checked={offerAccepted} onChange={e=>setOfferAccepted(e.target.checked)}/><span>Принимаю <a href="/legal/offer" target="_blank" rel="noreferrer" className="text-primary underline">публичную оферту</a></span></label>
          <label className="flex min-h-11 items-start gap-3 py-2 text-sm"><input type="checkbox" className="size-5 shrink-0 accent-primary" checked={renew} onChange={e=>setRenew(e.target.checked)}/>
            <span>Включить автопродление за {formatPrice(purchasePrice)} каждые 30 дней
              <span className="mt-1 block text-xs leading-relaxed text-fg-secondary">{!payCard && "Новая карта станет основной для всех продлений. "}Если бот выключен в момент продления, списания не будет. Отключить можно в «Подписке».</span>
            </span>
          </label>
          {purchaseError && <p className="text-sm text-danger" role="alert">{purchaseError}</p>}
          <p className="text-xs text-fg-secondary">После оплаты бот запустится автоматически. Выключение не приостанавливает оплаченный срок.</p>
        </BillingSheet>
      )}
    </motion.main>
  );
};
