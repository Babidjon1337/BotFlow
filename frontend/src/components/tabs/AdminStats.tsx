import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  Bot,
  Check,
  CheckCircle2,
  ChevronRight,
  ClipboardList,
  Clock,
  Copy,
  CreditCard,
  Crown,
  Gift,
  Layers,
  Link2,
  MoreHorizontal,
  Plus,
  Power,
  RefreshCw,
  ScanSearch,
  Search,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Trash2,
  Workflow,
  X,
  Users,
} from "lucide-react";
import { useAppState } from "../../providers/AppStateProvider";
import { useAlert } from "../AlertProvider";
import { BotCreateSheet } from "../sheets/BotCreateSheet";
import {
  apiService,
  getInitData,
  type AdminAuditEntry,
  type AdminBotAction,
  type AdminBot,
  type AdminOperation,
  type AdminOverview,
  type AdminSaasPayment,
  type AdminSystemStatus,
  type AdminUser,
  type AdminUserDetail,
  type AccessLink,
} from "../../services/api";

type AdminSection = "overview" | "users" | "payments" | "operations" | "system" | "access-links" | "logs";
type LoadState = "idle" | "loading" | "ready" | "error";

const sections: Array<{ id: AdminSection; label: string }> = [
  { id: "overview", label: "Обзор" },
  { id: "users", label: "Пользователи" },
  { id: "payments", label: "Оплаты" },
  { id: "operations", label: "Проблемы выдачи" },
  { id: "system", label: "Система" },
  { id: "access-links", label: "Ссылки доступа" },
  { id: "logs", label: "Логи" },
];
const navigation: Array<{ id: AdminSection; label: string; activeFor?: AdminSection[] }> = [
  { id: "overview", label: "Обзор" },
  { id: "users", label: "Пользователи" },
  { id: "payments", label: "Оплаты", activeFor: ["payments", "operations"] },
  { id: "system", label: "Система" },
  { id: "access-links", label: "Ссылки доступа" },
  { id: "logs", label: "Логи" },
];

const formatAmount = (amount: number, currency: string = "RUB") =>
  new Intl.NumberFormat("ru-RU", { style: "currency", currency, maximumFractionDigits: 0 }).format(amount);

const formatDate = (value: string | null) =>
  value
    ? new Intl.DateTimeFormat("ru-RU", {
        timeZone: "Europe/Moscow",
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(new Date(value))
    : "—";

const productName: Record<AdminSaasPayment["product"], string> = {
  license: "Подписка на бота",
  pro_initial: "Подписка на бота",
  pro_renewal: "Продление подписки",
};

const auditActionLabel: Record<string, string> = {
  user_access_disabled: "Доступ пользователя ограничен",
  user_access_restored: "Доступ пользователя восстановлен",
  lifetime_licenses_granted: "Выдан бессрочный доступ",
  lifetime_licenses_revoked: "Отозван бессрочный доступ",
  pro_extended: "Подписка продлена",
  pro_auto_renew_disabled: "Автопродление подписки отключено",
  bot_start: "Бот запущен",
  bot_stop: "Бот остановлен",
  bot_reinstall_webhook: "Webhook бота переустановлен",
  payment_delivery_retry: "Повторена выдача после оплаты",
  bot_leads_archived: "Список лидов очищен",
};

function auditSummary(entry: AdminAuditEntry): string | null {
  const details = entry.details;
  if (entry.action === "lifetime_licenses_granted" || entry.action === "lifetime_licenses_revoked") {
    return typeof details.quantity === "number" ? `Бессрочных доступов: ${details.quantity}` : null;
  }
  if (entry.action === "pro_extended") {
    return typeof details.days === "number" ? `Добавлено дней: ${details.days}` : null;
  }
  if (entry.action === "user_access_disabled" && Array.isArray(details.stopped_active_bot_ids)) {
    return details.stopped_active_bot_ids.length ? `Остановлено ботов: ${details.stopped_active_bot_ids.length}` : "Боты продолжили работу";
  }
  if (entry.action === "payment_delivery_retry") {
    const delivered = details.access_delivered === true;
    const notified = details.owner_notified === true;
    return delivered || notified ? "Попытка завершилась успешно" : "Попытка передана в очередь";
  }
  if (entry.action === "bot_leads_archived") {
    return typeof details.archived_count === "number" ? `Скрыто лидов из CRM: ${details.archived_count}` : null;
  }
  return null;
}

export function AdminStats() {
  const { setToastMessage, setToastType, setActiveTab, selectBot, setSheet, setAdminOrigin, setAdminIntegrationTarget } = useAppState();
  const { showAlert, showConfirm } = useAlert();
  const [section, setSectionState] = useState<AdminSection>(() => {
    const saved = sessionStorage.getItem("botflow_admin_section");
    return (saved as AdminSection) || "overview";
  });
  const setSection = useCallback((next: AdminSection) => {
    setSectionState(next);
    sessionStorage.setItem("botflow_admin_section", next);
  }, []);

  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [usersTotal, setUsersTotal] = useState(0);
  const [usersPage, setUsersPage] = useState(1);
  const [payments, setPayments] = useState<AdminSaasPayment[]>([]);
  const [paymentsTotal, setPaymentsTotal] = useState(0);
  const [paymentsPage, setPaymentsPage] = useState(1);
  const [operations, setOperations] = useState<AdminOperation[]>([]);
  const [operationsTotal, setOperationsTotal] = useState(0);
  const [operationsPage, setOperationsPage] = useState(1);
  const [auditEntries, setAuditEntries] = useState<AdminAuditEntry[]>([]);
  const [systemStatus, setSystemStatus] = useState<AdminSystemStatus | null>(null);
  const [accessLinks, setAccessLinks] = useState<AccessLink[]>([]);
  const [state, setState] = useState<LoadState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [usersQuery, setUsersQueryState] = useState(() => {
    return sessionStorage.getItem("botflow_admin_users_query") || "";
  });
  const setUsersQuery = useCallback((next: string) => {
    setUsersQueryState(next);
    sessionStorage.setItem("botflow_admin_users_query", next);
  }, []);

  const [actionUser, setActionUser] = useState<AdminUser | null>(null);
  const [selectedUser, setSelectedUser] = useState<AdminUserDetail | null>(null);
  const [selectedUserState, setSelectedUserState] = useState<LoadState>("idle");
  const [selectedUserError, setSelectedUserError] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [botActionId, setBotActionId] = useState<number | null>(null);
  const [operationActionId, setOperationActionId] = useState<string | null>(null);
  const [grantTarget, setGrantTarget] = useState<
    | { type: "user"; user: AdminUser; bots?: AdminBot[] }
    | { type: "bot"; bot: AdminBot }
    | null
  >(null);
  const [grantBusy, setGrantBusy] = useState(false);
  const [createBotOwner, setCreateBotOwner] = useState<AdminUser | null>(null);
  const profileRequest = useRef(0);
  const deletingBots = useRef(new Set<number>());
  const openingIntegrations = useRef(false);

  const handleEditFunnel = useCallback(
    async (bot: AdminBot) => {
      try {
        const result = await selectBot(String(bot.id), true);
        if (result.status !== "selected") {
          setToastType("error");
          setToastMessage(result.status === "error" ? result.message : "Дождитесь загрузки текущего бота.");
          return;
        }
        setAdminOrigin(true);
        setActiveTab("build");
        setToastType("success");
        setToastMessage(`Открыт сценарий бота «${bot.display_name}».`);
      } catch {
        setToastType("error");
        setToastMessage("Не удалось открыть сценарий бота.");
      }
    },
    [selectBot, setActiveTab, setAdminOrigin, setToastMessage, setToastType]
  );

  const handleOpenBotIntegrations = useCallback(
    async (bot: AdminBot) => {
      if (openingIntegrations.current) return;
      openingIntegrations.current = true;
      try {
        const botId = String(bot.id);
        const result = await selectBot(botId, true);
        if (result.status !== "selected") {
          setToastType("error");
          setToastMessage(result.status === "error" ? result.message : "Дождитесь загрузки бота и откройте интеграции ещё раз.");
          return;
        }
        setAdminIntegrationTarget({ ownerId: bot.owner_id, botId });
        setAdminOrigin(true);
        setActiveTab("integrations");
        setToastType("success");
        setToastMessage(`Открыты интеграции и касса бота «${bot.display_name}».`);
      } catch {
        setToastType("error");
        setToastMessage("Не удалось открыть интеграции бота.");
      } finally {
        openingIntegrations.current = false;
      }
    },
    [selectBot, setActiveTab, setAdminOrigin, setAdminIntegrationTarget, setToastMessage, setToastType]
  );

  const handleOpenBotWorkspace = useCallback(
    async (bot: AdminBot) => {
      try {
        const result = await selectBot(String(bot.id), true);
        if (result.status !== "selected") {
          setToastType("error");
          setToastMessage(result.status === "error" ? result.message : "Дождитесь загрузки текущего бота.");
          return;
        }
        setAdminOrigin(true);
        setActiveTab("home");
        setToastType("success");
        setToastMessage(`Открыт воркспейс бота «${bot.display_name}».`);
      } catch {
        setToastType("error");
        setToastMessage("Не удалось открыть воркспейс бота.");
      }
    },
    [selectBot, setActiveTab, setAdminOrigin, setToastMessage, setToastType]
  );

  const handleOpenBotSettings = useCallback(
    async (bot: AdminBot) => {
      try {
        const result = await selectBot(String(bot.id), true);
        if (result.status !== "selected") {
          setToastType("error");
          setToastMessage(result.status === "error" ? result.message : "Дождитесь загрузки текущего бота.");
          return;
        }
        setAdminOrigin(true);
        setActiveTab("build");
        setSheet("bot_settings");
      } catch {
        setToastType("error");
        setToastMessage("Не удалось открыть настройки бота.");
      }
    },
    [selectBot, setActiveTab, setAdminOrigin, setSheet, setToastMessage, setToastType]
  );

  const refreshSection = useCallback(async () => {
    setState("loading");
    setError(null);
    try {
      if (section === "overview") {
        const [nextOverview, nextOperations] = await Promise.all([
          apiService.getAdminOverview(),
          apiService.getAdminOperations(1, 5),
        ]);
        setOverview(nextOverview);
        setOperations(nextOperations.operations);
      }
      if (section === "users") {
        const nextUsers = await apiService.getAdminUsers(usersQuery, usersPage, 25);
        setUsers(nextUsers.users);
        setUsersTotal(nextUsers.total);
      }
      if (section === "payments") {
        const nextPayments = await apiService.getAdminPayments(undefined, paymentsPage, 25);
        setPayments(nextPayments.payments);
        setPaymentsTotal(nextPayments.total);
      }
      if (section === "operations") {
        const nextOperations = await apiService.getAdminOperations(operationsPage, 25);
        setOperations(nextOperations.operations);
        setOperationsTotal(nextOperations.total);
      }
      if (section === "system") {
        const [nextAudit, nextSystemStatus] = await Promise.all([
          apiService.getAdminAuditLog(1, 50),
          apiService.getAdminSystemStatus(),
        ]);
        setAuditEntries(nextAudit.entries);
        setSystemStatus(nextSystemStatus);
      }
      if (section === "access-links") {
        const nextLinks = await apiService.listAccessLinks();
        setAccessLinks(nextLinks.links);
      }
      if (section === "logs") {
        setState("ready");
        return;
      }
      setState("ready");
    } catch (requestError) {
      const message = requestError instanceof Error ? requestError.message : "Не удалось загрузить данные админки.";
      setError(message);
      setState("error");
      setToastType("error");
      setToastMessage(message);
    }
  }, [section, setToastMessage, setToastType, usersQuery, usersPage, paymentsPage, operationsPage]);

  useEffect(() => {
    const delay = section === "users" ? 250 : 0;
    const timer = window.setTimeout(() => {
      void refreshSection();
    }, delay);
    return () => window.clearTimeout(timer);
  }, [refreshSection, section]);

  const activeSection = useMemo(
    () => section === "operations" ? "Оплаты" : sections.find((item) => item.id === section)?.label ?? "Админ",
    [section],
  );

  const loadUserProfile = useCallback(async (userId: number) => {
    if (sessionStorage.getItem("botflow_admin_user_id") !== String(userId)) return;
    const generation = ++profileRequest.current;
    const isCurrent = () => generation === profileRequest.current &&
      sessionStorage.getItem("botflow_admin_user_id") === String(userId);
    setSelectedUserState("loading");
    setSelectedUserError(null);
    try {
      const detail = await apiService.getAdminUserDetail(userId);
      if (!isCurrent()) return;
      setSelectedUser(detail);
      setSelectedUserState("ready");
    } catch (requestError) {
      if (!isCurrent()) return;
      const message = requestError instanceof Error ? requestError.message : "Не удалось открыть профиль пользователя.";
      setSelectedUserError(message);
      setSelectedUserState("error");
      setToastType("error");
      setToastMessage(message);
    }
  }, [setToastMessage, setToastType]);

  const openUserProfile = useCallback((user: AdminUser) => {
    sessionStorage.setItem("botflow_admin_user_id", String(user.id));
    setCreateBotOwner(null);
    setSelectedUser({ user, bots: [] });
    void loadUserProfile(user.id);
  }, [loadUserProfile]);

  const closeUserProfile = useCallback(() => {
    sessionStorage.removeItem("botflow_admin_user_id");
    profileRequest.current += 1;
    setCreateBotOwner(null);
    setSelectedUser(null);
    setSelectedUserState("idle");
    setSelectedUserError(null);
  }, []);

  // Восстанавливаем открытого пользователя при возвращении в админку
  useEffect(() => {
    const savedUserId = sessionStorage.getItem("botflow_admin_user_id");
    if (savedUserId && section === "users") {
      void loadUserProfile(Number(savedUserId));
    }
  }, [loadUserProfile, section]);

  // Управление нативной кнопкой «Назад» Telegram в админке
  useEffect(() => {
    const tg = (window as Window & { Telegram?: { WebApp?: { BackButton?: { show: () => void; hide: () => void; onClick: (cb: () => void) => void; offClick: (cb: () => void) => void } } } }).Telegram?.WebApp;
    const backButton = tg?.BackButton;
    // BotCreateSheet owns the native Back button while it is open, including its busy guard.
    if (!backButton || createBotOwner) return;

    const canGoBack = Boolean(
      selectedUser || actionUser || grantTarget || section !== "overview"
    );

    if (canGoBack) {
      backButton.show();
      const handleBack = () => {
        if (actionUser) {
          setActionUser(null);
        } else if (grantTarget) {
          setGrantTarget(null);
        } else if (selectedUser) {
          closeUserProfile();
        } else if (section !== "overview") {
          setSection("overview");
        }
      };
      backButton.onClick(handleBack);
      return () => {
        backButton.offClick(handleBack);
      };
    } else {
      backButton.hide();
    }
  }, [selectedUser, actionUser, grantTarget, createBotOwner, section, closeUserProfile, setSection]);

  const confirmCreateBotForOwner = useCallback((owner: AdminUser) => {
    const label = owner.username ? `@${owner.username.replace(/^@/, "")}` : `TG ID ${owner.telegram_id}`;
    showConfirm({
      title: "Создать бота для пользователя?",
      message: `Черновик появится у ${label} (владелец #${owner.id}), а не в вашем аккаунте. Оплата не списывается.`,
      confirmText: "К настройке",
      cancelText: "Отмена",
      onConfirm: () => {
        if (sessionStorage.getItem("botflow_admin_user_id") === String(owner.id)) setCreateBotOwner(owner);
      },
    });
  }, [showConfirm]);

  const requestDeleteOwnerBot = useCallback((owner: AdminUser, bot: AdminBot) => {
    if (bot.owner_id !== owner.id || deletingBots.current.has(bot.id)) return;
    const label = owner.username ? `@${owner.username.replace(/^@/, "")}` : `TG ID ${owner.telegram_id}`;
    showConfirm({
      title: "Удалить бота навсегда?",
      type: "danger",
      message: `«${bot.display_name}» (#${bot.id}), владелец ${label} (#${owner.id}). Сценарий и аудитория будут удалены из BotFlow без восстановления. Если есть оплаты, подписки или незавершённые операции, бот останется в системе.`,
      confirmText: "Удалить навсегда",
      cancelText: "Отмена",
      onConfirm: () => {
        if (deletingBots.current.has(bot.id) || sessionStorage.getItem("botflow_admin_user_id") !== String(owner.id)) return;
        deletingBots.current.add(bot.id);
        setBotActionId(bot.id);
        void (async () => {
          try {
            await apiService.deleteAdminOwnerBot(owner.id, bot.id);
            setToastType("success");
            setToastMessage(`Бот «${bot.display_name}» удалён из BotFlow.`);
            await loadUserProfile(owner.id);
          } catch (err) {
            showAlert({
              title: "Бот не удалён",
              type: "warning",
              message: err instanceof Error ? err.message : "Не удалось удалить бота.",
            });
          } finally {
            deletingBots.current.delete(bot.id);
            setBotActionId((current) => current === bot.id ? null : current);
          }
        })();
      },
    });
  }, [loadUserProfile, setToastMessage, setToastType, showAlert, showConfirm]);

  const applyUserAction = useCallback(async (data: { stopActiveBots?: boolean }) => {
    if (!actionUser) return;
    setActionBusy(true);
    try {
      const result = await apiService.setAdminUserAccess(actionUser.id, {
        disabled: !actionUser.is_disabled,
        stopActiveBots: Boolean(data.stopActiveBots),
      });
      setToastType("success");
      setToastMessage(result.is_disabled ? `Доступ ограничен${result.stopped_active_bots ? `, остановлено ботов: ${result.stopped_active_bots}` : ""}.` : "Доступ к Mini App восстановлен.");
      setActionUser(null);
      await refreshSection();
      if (selectedUser?.user.id === actionUser.id) {
        await loadUserProfile(actionUser.id);
      }
    } catch (requestError) {
      const message = requestError instanceof Error ? requestError.message : "Не удалось применить изменение.";
      setToastType("error");
      setToastMessage(message);
    } finally {
      setActionBusy(false);
    }
  }, [actionUser, loadUserProfile, refreshSection, selectedUser, setToastMessage, setToastType]);

  const executeBotAction = useCallback(async (bot: AdminBot, action: AdminBotAction) => {
    setBotActionId(bot.id);
    try {
      const result = await apiService.runAdminBotAction(bot.id, action);
      setSelectedUser((current) => current ? {
        ...current,
        bots: current.bots.map((item) => item.id === bot.id ? { ...item, status: result.botStatus } : item),
      } : current);
      setToastType("success");
      setToastMessage(result.message);
    } catch (requestError) {
      setToastType("error");
      setToastMessage(requestError instanceof Error ? requestError.message : "Не удалось выполнить действие с ботом.");
    } finally {
      setBotActionId(null);
    }
  }, [setToastMessage, setToastType]);

  const requestBotAction = useCallback((bot: AdminBot, action: AdminBotAction) => {
    if (action === "stop") {
      showConfirm({
        title: "Остановить бота?",
        message: "Бот перестанет обрабатывать воронку. Webhook останется подключённым только для технических событий Telegram.",
        type: "danger",
        confirmText: "Остановить",
        cancelText: "Отмена",
        onConfirm: () => { void executeBotAction(bot, action); },
      });
      return;
    }
    void executeBotAction(bot, action);
  }, [executeBotAction, showConfirm]);

  const checkBotReadiness = useCallback(async (bot: AdminBot) => {
    setBotActionId(bot.id);
    try {
      const result = await apiService.getAdminBotReadiness(bot.id);
      setToastType(result.isReady ? "success" : "error");
      setToastMessage(result.isReady ? "Воронка готова к запуску." : (result.summary || `Бот пока нельзя запустить:\n• ${result.reasons.join("\n• ")}`));
    } catch (requestError) {
      setToastType("error");
      setToastMessage(requestError instanceof Error ? requestError.message : "Не удалось проверить готовность.");
    } finally {
      setBotActionId(null);
    }
  }, [setToastMessage, setToastType]);

  const archiveBotLeads = useCallback((bot: AdminBot) => {
    showConfirm({
      title: "Очистить CRM бота?",
      message: "Аудитория, статистика оплат, выручка и история рассылок начнутся с нуля. Запланированные рассылки будут остановлены, платежи останутся в учёте.",
      type: "danger",
      confirmText: "Очистить CRM",
      cancelText: "Отмена",
      onConfirm: () => {
        void (async () => {
          setBotActionId(bot.id);
          try {
            const result = await apiService.archiveAdminBotLeads(bot.id);
            setToastType("success");
            setToastMessage(`CRM очищена. Скрыто лидов: ${result.archivedCount}, рассылок: ${result.archivedBroadcasts}.`);
            await refreshSection();
            if (selectedUser) await loadUserProfile(selectedUser.user.id);
          } catch (requestError) {
            setToastType("error");
            setToastMessage(requestError instanceof Error ? requestError.message : "Не удалось очистить список лидов.");
          } finally {
            setBotActionId(null);
          }
        })();
      },
    });
  }, [loadUserProfile, refreshSection, selectedUser, setToastMessage, setToastType, showConfirm]);

  const retryOperation = useCallback((operation: AdminOperation) => {
    showConfirm({
      title: "Повторить выдачу?",
      message: "Будет повторена только незавершённая выдача доступа или уведомление владельца. Новый счёт и списание не создаются.",
      type: "warning",
      confirmText: "Повторить",
      cancelText: "Отмена",
      onConfirm: () => {
        void (async () => {
          setOperationActionId(operation.payment_id);
          try {
            const result = await apiService.retryAdminOperation(operation.payment_id);
            setToastType("success");
            setToastMessage(
              result.access_delivered || result.owner_notified
                ? "Повторная попытка выполнена. Состояние операции обновлено."
                : "Повторная попытка поставлена в очередь. Проверьте статус через минуту.",
            );
            await refreshSection();
          } catch (requestError) {
            setToastType("error");
            setToastMessage(requestError instanceof Error ? requestError.message : "Не удалось повторить операцию.");
          } finally {
            setOperationActionId(null);
          }
        })();
      },
    });
  }, [refreshSection, setToastMessage, setToastType, showConfirm]);

  const openGrantForBot = useCallback((bot: AdminBot) => {
    setGrantTarget({ type: "bot", bot });
  }, []);

  const applyGrant = useCallback(
    async (data: {
      botId?: number;
      days?: number;
      isLifetime?: boolean;
    }) => {
      if (!grantTarget) return;
      setGrantBusy(true);
      try {
        if (grantTarget.type === "bot") {
          const result = await apiService.grantAdminBotSubscription(grantTarget.bot.id, {
            days: data.days,
            isLifetime: data.isLifetime,
          });
          setToastType("success");
          setToastMessage(result.message || "Подписка выдана.");
        } else {
          const targetBotId = data.botId ?? grantTarget.bots?.[0]?.id;
          if (!targetBotId) {
            throw new Error("У пользователя нет ботов для начисления подписки. Создайте бота или выдайте ссылку доступа.");
          }
          const result = await apiService.grantAdminUserBotPeriod(grantTarget.user.id, {
            botId: targetBotId,
            days: data.days,
            isLifetime: data.isLifetime,
          });
          setToastType("success");
          setToastMessage(result.message || "Подписка выдана.");
        }
        setGrantTarget(null);
        await refreshSection();
        if (selectedUser) {
          await loadUserProfile(selectedUser.user.id);
        }
      } catch (requestError) {
        const message =
          requestError instanceof Error ? requestError.message : "Не удалось выдать подписку.";
        setToastType("error");
        setToastMessage(message);
      } finally {
        setGrantBusy(false);
      }
    },
    [grantTarget, loadUserProfile, refreshSection, selectedUser, setToastMessage, setToastType]
  );

  const revokeSubscription = useCallback(
    (bot: AdminBot) => {
      showConfirm({
        title: "Отозвать подписку бота?",
        message: `Подписка на бота «${bot.display_name}» будет отключена. Бот перестанет работать, если у него нет активного тарифа.`,
        type: "danger",
        confirmText: "Отозвать",
        cancelText: "Отмена",
        onConfirm: () => {
          void (async () => {
            setBotActionId(bot.id);
            try {
              const result = await apiService.revokeAdminBotSubscription(bot.id);
              setToastType("success");
              setToastMessage(result.message || "Подписка бота отозвана.");
              await refreshSection();
              if (selectedUser) {
                await loadUserProfile(selectedUser.user.id);
              }
            } catch (requestError) {
              const message =
                requestError instanceof Error ? requestError.message : "Не удалось отозвать подписку.";
              setToastType("error");
              setToastMessage(message);
            } finally {
              setBotActionId(null);
            }
          })();
        },
      });
    },
    [loadUserProfile, refreshSection, selectedUser, setToastMessage, setToastType, showConfirm]
  );

  const handleManageVip = useCallback(
    async (action: "grant" | "revoke", days?: number, isPermanent?: boolean) => {
      if (!selectedUser) return;
      const user = selectedUser.user;
      if (action === "revoke") {
        showConfirm({
          title: "Отозвать VIP-статус?",
          message: `VIP-статус пользователя ID ${user.telegram_id} будет отключен. Публикация ботов потребует отдельных подписок или свободных слотов.`,
          type: "danger",
          confirmText: "Отозвать VIP",
          cancelText: "Отмена",
          onConfirm: () => {
            void (async () => {
              try {
                const res = await apiService.changeUserVip(user.id, { action: "revoke" });
                setToastType("success");
                setToastMessage(res.message || "VIP-статус отозван");
                await loadUserProfile(user.id);
                await refreshSection();
              } catch (err) {
                setToastType("error");
                setToastMessage(err instanceof Error ? err.message : "Не удалось отозвать VIP");
              }
            })();
          },
        });
      } else {
        try {
          const res = await apiService.changeUserVip(user.id, { action: "grant", days, isPermanent });
          setToastType("success");
          setToastMessage(res.message || "VIP-статус выдан");
          await loadUserProfile(user.id);
          await refreshSection();
        } catch (err) {
          setToastType("error");
          setToastMessage(err instanceof Error ? err.message : "Не удалось выдать VIP");
        }
      }
    },
    [selectedUser, loadUserProfile, refreshSection, setToastMessage, setToastType, showConfirm]
  );

  const handleManageFreeSlots = useCallback(
    async (direction: "grant" | "revoke", quantity: number) => {
      if (!selectedUser) return;
      const user = selectedUser.user;
      if (direction === "revoke") {
        showConfirm({
          title: "Отозвать свободный слот?",
          message: `Количество бесплатных слотов пользователя будет уменьшено на ${quantity}.`,
          type: "warning",
          confirmText: "Отозвать",
          cancelText: "Отмена",
          onConfirm: () => {
            void (async () => {
              try {
                await apiService.changeUserFreeSlots(user.id, { direction: "revoke", quantity });
                setToastType("success");
                setToastMessage("Слот отозван");
                await loadUserProfile(user.id);
                await refreshSection();
              } catch (err) {
                setToastType("error");
                setToastMessage(err instanceof Error ? err.message : "Не удалось отозвать слот");
              }
            })();
          },
        });
      } else {
        try {
          await apiService.changeUserFreeSlots(user.id, { direction: "grant", quantity });
          setToastType("success");
          setToastMessage(`Начислено слотов: ${quantity}`);
          await loadUserProfile(user.id);
          await refreshSection();
        } catch (err) {
          setToastType("error");
          setToastMessage(err instanceof Error ? err.message : "Не удалось начислить слоты");
        }
      }
    },
    [selectedUser, loadUserProfile, refreshSection, setToastMessage, setToastType, showConfirm]
  );

  return (
    <section className="w-full pb-16" aria-labelledby="admin-title">
      <header className="mb-6 border-b border-[var(--color-border)] pb-5 md:mb-8 md:pb-6">
        <div className="flex flex-col gap-5 xl:flex-row xl:items-end xl:justify-between">
          <div className="min-w-0">
            {section !== "overview" && !selectedUser && (
              <button
                type="button"
                onClick={() => setSection("overview")}
                className="mb-1.5 inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--color-primary)] transition-colors hover:underline"
              >
                <ArrowLeft size={13} aria-hidden="true" />
                Назад к обзору
              </button>
            )}
            <p className="kicker">Админ</p>
            <h1 id="admin-title" className="mt-2 text-page-title font-extrabold text-[var(--color-foreground)]">
              {activeSection}
            </h1>
            <p className="mt-1 text-body-sm text-[var(--color-foreground-secondary)]">
              Реальные данные платформы. Финансовые статусы подтверждаются только платёжными провайдерами.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void refreshSection()}
            disabled={state === "loading"}
            className="inline-flex h-11 items-center justify-center gap-2 self-start rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface)] px-4 text-body-sm font-semibold text-[var(--color-foreground)] transition-colors hover:bg-[var(--color-surface-2)] disabled:cursor-wait disabled:opacity-60 xl:self-auto"
          >
            <RefreshCw size={16} className={state === "loading" ? "animate-spin" : ""} aria-hidden="true" />
            Обновить
          </button>
        </div>

        <nav className="mt-6 flex flex-wrap gap-1 border-b border-[var(--color-border)] pb-2" aria-label="Разделы администрирования">
          {navigation.map((item) => {
            const active = (item.activeFor ?? [item.id]).includes(section);
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  if (item.id !== "users") {
                    closeUserProfile();
                  }
                  setSection(item.id);
                }}
                aria-current={active ? "page" : undefined}
                className={`relative min-h-11 rounded-lg px-3 text-sm font-semibold transition-colors ${
                  active
                    ? "bg-[var(--color-surface-2)] text-[var(--color-foreground)]"
                    : "text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)]"
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </nav>
        {(section === "payments" || section === "operations") ? <nav className="mt-3 flex gap-1 rounded-xl bg-[var(--color-surface-2)] p-1" aria-label="Разделы оплат">
          {([{ id: "payments", label: "История оплат" }, { id: "operations", label: "Проблемы выдачи" }] as const).map((item) => <button key={item.id} type="button" onClick={() => setSection(item.id)} aria-current={section === item.id ? "page" : undefined} className={`min-h-11 rounded-lg px-3 text-xs font-semibold transition-colors ${section === item.id ? "bg-[var(--color-surface)] text-[var(--color-foreground)] shadow-sm" : "text-[var(--color-foreground-secondary)] hover:text-[var(--color-foreground)]"}`}>{item.label}</button>)}
        </nav> : null}
      </header>

      {state === "error" ? <ErrorState message={error ?? "Не удалось загрузить данные."} onRetry={refreshSection} /> : null}
      {state !== "error" && section === "overview" ? <Overview overview={overview} operations={operations} loading={state === "loading"} onNavigate={setSection} onRetryOperation={retryOperation} retryingOperationId={operationActionId} /> : null}
      {state !== "error" && section === "users" ? (
        selectedUser ? (
          <UserProfileScreen
            detail={selectedUser}
            state={selectedUserState}
            error={selectedUserError}
            busyBotId={botActionId}
            onClose={closeUserProfile}
            onRetry={() => void loadUserProfile(selectedUser.user.id)}
            onManageAccess={() => setActionUser(selectedUser.user)}
            onAction={requestBotAction}
            onCheckReadiness={checkBotReadiness}
            onArchiveLeads={archiveBotLeads}
            onOpenGrantBot={openGrantForBot}
            onOpenGrantUser={(user: AdminUser, bots: AdminBot[]) => setGrantTarget({ type: "user", user, bots })}
            onRevokeSubscription={revokeSubscription}
            onEditFunnel={handleEditFunnel}
            onOpenIntegrations={handleOpenBotIntegrations}
            onOpenWorkspace={handleOpenBotWorkspace}
            onOpenSettings={handleOpenBotSettings}
            onAddBot={selectedUser.user.is_disabled ? undefined : () => confirmCreateBotForOwner(selectedUser.user)}
            onDeleteBot={(bot) => requestDeleteOwnerBot(selectedUser.user, bot)}
            onManageVip={handleManageVip}
            onManageFreeSlots={handleManageFreeSlots}
          />
        ) : (
          <UsersSection
            users={users}
            total={usersTotal}
            page={usersPage}
            onPageChange={setUsersPage}
            query={usersQuery}
            onQueryChange={(value) => { setUsersPage(1); setUsersQuery(value); }}
            loading={state === "loading"}
            onOpenProfile={openUserProfile}
          />
        )
      ) : null}
      {state !== "error" && section === "payments" ? <PaymentsSection payments={payments} total={paymentsTotal} page={paymentsPage} onPageChange={setPaymentsPage} loading={state === "loading"} /> : null}
      {state !== "error" && section === "operations" ? <OperationsSection operations={operations} total={operationsTotal} page={operationsPage} onPageChange={setOperationsPage} loading={state === "loading"} onRetryOperation={retryOperation} retryingOperationId={operationActionId} /> : null}
      {state !== "error" && section === "system" ? <SystemSection entries={auditEntries} systemStatus={systemStatus} loading={state === "loading"} /> : null}
      {state !== "error" && section === "access-links" ? <AccessLinksSection links={accessLinks} loading={state === "loading"} onChanged={() => void refreshSection()} /> : null}
      {state !== "error" && section === "logs" ? <LogsSection /> : null}
      {actionUser ? <UserActionDialog key={actionUser.id} user={actionUser} busy={actionBusy} onClose={() => setActionUser(null)} onApply={applyUserAction} /> : null}
      {grantTarget ? (
        <GrantSubscriptionDialog
          key={grantTarget.type === "bot" ? `bot-${grantTarget.bot.id}` : `user-${grantTarget.user.id}`}
          target={grantTarget}
          busy={grantBusy}
          onClose={() => setGrantTarget(null)}
          onApply={applyGrant}
          onNavigateToLinks={() => {
            setGrantTarget(null);
            setSection("access-links");
          }}
        />
      ) : null}
      {createBotOwner && section === "users" ? (
        <BotCreateSheet
          key={createBotOwner.id}
          onClose={() => setCreateBotOwner(null)}
          onCreate={async (botData) => {
            const owner = createBotOwner;
            if (sessionStorage.getItem("botflow_admin_user_id") !== String(owner.id)) {
              throw new Error("Профиль изменился. Откройте карточку владельца заново.");
            }
            const newBot = await apiService.createAdminOwnerBot(owner.id, botData);
            setCreateBotOwner(null);
            setToastType("success");
            setToastMessage(`Черновик «${newBot.display_name}» создан для пользователя #${owner.id}.`);
            await loadUserProfile(owner.id);
          }}
        />
      ) : null}
    </section>
  );
}

function Overview({ overview, operations, loading, onNavigate, onRetryOperation, retryingOperationId }: { overview: AdminOverview | null; operations: AdminOperation[]; loading: boolean; onNavigate: (section: AdminSection) => void; onRetryOperation: (operation: AdminOperation) => void; retryingOperationId: string | null }) {
  const metrics = [
    { label: "Владельцы ботов", value: overview?.users_total, icon: Users, note: "Зарегистрированы в BotFlow" },
    { label: "Активные боты", value: overview ? `${overview.bots_active} / ${overview.bots_total}` : null, icon: Bot, note: "Активны сейчас" },
    { label: "Оплаты BotFlow", value: overview ? formatAmount(overview.saas_revenue) : null, icon: CreditCard, note: "Успешно за всё время" },
  ];
  const attentionCount = overview?.operations_requiring_attention;
  return (
    <div className="space-y-4 sm:space-y-6">
      <Section
        title="Требуют внимания"
        description="Оплаты подтверждены, но выдача доступа или уведомление ещё не завершены."
        headerAction={!loading && attentionCount != null && attentionCount > 0 ? (
          <StatusBadge tone="warning">{attentionCount} в очереди</StatusBadge>
        ) : undefined}
      >
        {loading ? <RowsSkeleton count={2} /> : operations.length ? <div className="divide-y divide-[var(--color-border)]">{operations.map((operation) => <OperationRow key={operation.payment_id} operation={operation} onRetry={onRetryOperation} busy={retryingOperationId === operation.payment_id} />)}</div> : <EmptyState icon={<CheckCircle2 size={21} />} title="Незавершённых операций нет" description="Когда после оплаты потребуется повторить выдачу доступа или уведомление, запись появится здесь." />}
        {!loading && operations.length ? <button type="button" onClick={() => onNavigate("operations")} className="mt-2 inline-flex min-h-11 items-center rounded-md text-sm font-semibold text-[var(--color-primary)] hover:underline focus-visible:ring-2 focus-visible:ring-[var(--color-primary)]">Открыть все операции</button> : null}
      </Section>
      <section aria-label="Сводка работы платформы" className="grid gap-3 sm:grid-cols-3">
        {metrics.map(({ label, value, icon: Icon, note }) => (
          <article key={label} className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3 shadow-[var(--shadow-card)] sm:p-5">
            <Icon size={18} className="mb-2 text-[var(--color-primary)] sm:mb-5" aria-hidden="true" />
            <p className="font-accent text-[22px] font-semibold leading-none tracking-[-0.01em] tabular-nums text-[var(--color-foreground)]">{loading || value === null ? "—" : value}</p>
            <h2 className="mt-2 text-sm font-semibold text-[var(--color-foreground)]">{label}</h2>
            <p className="mt-1 text-xs leading-5 text-[var(--color-foreground-secondary)]">{note}</p>
          </article>
        ))}
      </section>
    </div>
  );
}

function UsersSection({
  users,
  total,
  page,
  onPageChange,
  query,
  onQueryChange,
  loading,
  onOpenProfile,
}: {
  users: AdminUser[];
  total: number;
  page: number;
  onPageChange: (page: number) => void;
  query: string;
  onQueryChange: (value: string) => void;
  loading: boolean;
  onOpenProfile: (user: AdminUser) => void;
}) {
  return (
    <Section
      title="Пользователи платформы"
      description="Откройте профиль пользователя, чтобы управлять доступом и подписками его ботов."
    >
      <SearchInput
        value={query}
        onChange={onQueryChange}
        placeholder="@username, Telegram ID или ID BotFlow"
      />
      {loading ? (
        <RowsSkeleton count={5} />
      ) : users.length ? (
        <>
          <div className="mt-5 space-y-3 lg:hidden">
            {users.map((user) => (
              <UserCard
                key={user.id}
                user={user}
                onOpenProfile={onOpenProfile}
              />
            ))}
          </div>
          <div className="mt-5 hidden overflow-x-auto lg:block">
            <table className="w-full min-w-[960px] text-left text-sm">
              <thead className="border-b border-[var(--color-border)] text-xs font-semibold text-[var(--color-foreground-tertiary)]">
                <tr>
                  <th className="pb-3">Пользователь</th>
                  <th className="pb-3">Доступ к сервису</th>
                  <th className="pb-3">Боты</th>
                  <th className="pb-3">Регистрация</th>
                  <th className="pb-3 text-right">Действия</th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => (
                  <tr
                    key={user.id}
                    onClick={() => onOpenProfile(user)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        onOpenProfile(user);
                      }
                    }}
                    tabIndex={0}
                    aria-label={`Открыть профиль ${user.username ? `@${user.username}` : `Telegram ${user.telegram_id}`}`}
                    className="group cursor-pointer border-b border-[var(--color-border)] last:border-0 transition-colors hover:bg-[var(--color-surface-2)]/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--color-primary)]"
                  >
                    <td className="py-4">
                      <span className="font-semibold tabular-nums text-[var(--color-foreground)] group-hover:text-[var(--color-primary)]">
                        {user.username ? `@${user.username.replace(/^@/, "")}` : `ID ${user.telegram_id}`}
                      </span>
                      <p className="mt-1 text-xs text-[var(--color-foreground-secondary)]">
                        Telegram ID: {user.telegram_id} · BotFlow #{user.id}
                      </p>
                    </td>
                    <td className="py-4">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <StatusBadge tone={user.is_disabled ? "danger" : "success"}>
                          {user.is_disabled ? (
                            <>
                              <ShieldAlert size={12} className="mr-1 inline" aria-hidden="true" />
                              Ограничен
                            </>
                          ) : (
                            <>
                              <ShieldCheck size={12} className="mr-1 inline" aria-hidden="true" />
                              Активен
                            </>
                          )}
                        </StatusBadge>
                        {user.is_platform_admin ? (
                          <StatusBadge tone="warning">
                            <Crown size={12} className="mr-1 inline" aria-hidden="true" />
                            Администратор
                          </StatusBadge>
                        ) : null}
                      </div>
                    </td>
                    <td className="py-4">
                      <span className="font-bold tabular-nums text-[var(--color-foreground)]">
                        {user.bots_count}
                      </span>{" "}
                      <span className="text-xs text-[var(--color-foreground-secondary)]">ботов</span>
                    </td>
                    <td className="py-4 whitespace-nowrap text-[var(--color-foreground-secondary)]">
                      {formatDate(user.created_at)}
                    </td>
                    <td className="py-4 text-right">
                      <span className="ml-auto flex h-9 w-9 items-center justify-center rounded-lg text-[var(--color-foreground-secondary)] group-hover:text-[var(--color-primary)]"><ChevronRight size={18} aria-hidden="true" /></span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <EmptyState
          icon={<Users size={21} />}
          title="Пользователи не найдены"
          description="Проверьте @username, Telegram ID или внутренний ID BotFlow."
        />
      )}
      {!loading && total > 25 ? <Pagination page={page} total={total} onChange={onPageChange} /> : null}
    </Section>
  );
}

function UserCard({
  user,
  onOpenProfile,
}: {
  user: AdminUser;
  onOpenProfile: (user: AdminUser) => void;
}) {
  return (
    <article
      role="button"
      tabIndex={0}
      aria-label={`Открыть профиль ${user.username ? `@${user.username}` : `Telegram ${user.telegram_id}`}`}
      onClick={() => onOpenProfile(user)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onOpenProfile(user);
        }
      }}
      className="group cursor-pointer rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4 shadow-sm transition-colors hover:border-[var(--color-primary)]/40 hover:bg-[var(--color-surface-2)]/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-primary)]"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <span className="truncate text-left font-semibold tabular-nums text-[var(--color-foreground)] group-hover:text-[var(--color-primary)] transition-colors">
            {user.username ? `@${user.username.replace(/^@/, "")}` : `ID ${user.telegram_id}`}
          </span>
          <p className="mt-1 text-xs text-[var(--color-foreground-secondary)]">
            Telegram ID: {user.telegram_id} · BotFlow #{user.id}
          </p>
        </div>
        <div className="flex flex-wrap gap-1">
          <StatusBadge tone={user.is_disabled ? "danger" : "success"}>
            {user.is_disabled ? (
              <>
                <ShieldAlert size={11} className="mr-1 inline" aria-hidden="true" />
                Ограничен
              </>
            ) : (
              <>
                <ShieldCheck size={11} className="mr-1 inline" aria-hidden="true" />
                Активен
              </>
            )}
          </StatusBadge>
          {user.is_platform_admin ? (
            <StatusBadge tone="warning">
              <Crown size={11} className="mr-1 inline" aria-hidden="true" />
              Админ
            </StatusBadge>
          ) : null}
        </div>
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
        <div>
          <dt className="text-xs text-[var(--color-foreground-secondary)]">Боты</dt>
          <dd className="mt-1 font-semibold tabular-nums text-[var(--color-foreground)]">
            {user.bots_count}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-[var(--color-foreground-secondary)]">Регистрация</dt>
          <dd className="mt-1 text-xs text-[var(--color-foreground-secondary)]">
            {formatDate(user.created_at)}
          </dd>
        </div>
      </dl>
      <div className="mt-4 border-t border-[var(--color-border)]/60 pt-3">
        <span className="inline-flex min-h-9 w-full items-center justify-between gap-2 rounded-lg px-2 text-xs font-semibold text-[var(--color-primary)]">
          Открыть профиль <ChevronRight size={15} aria-hidden="true" />
        </span>
      </div>
    </article>
  );
}

function UserProfileScreen({
  detail,
  state,
  error,
  busyBotId,
  onClose,
  onRetry,
  onManageAccess,
  onAction,
  onCheckReadiness,
  onArchiveLeads,
  onOpenGrantBot,
  onOpenGrantUser,
  onRevokeSubscription,
  onEditFunnel,
  onOpenIntegrations,
  onOpenWorkspace,
  onOpenSettings,
  onAddBot,
  onDeleteBot,
  onManageVip,
  onManageFreeSlots,
}: {
  detail: AdminUserDetail;
  state: LoadState;
  error: string | null;
  busyBotId: number | null;
  onClose: () => void;
  onRetry: () => void;
  onManageAccess: () => void;
  onAction: (bot: AdminBot, action: AdminBotAction) => void;
  onCheckReadiness: (bot: AdminBot) => void;
  onArchiveLeads: (bot: AdminBot) => void;
  onOpenGrantBot: (bot: AdminBot) => void;
  onOpenGrantUser: (user: AdminUser, bots: AdminBot[]) => void;
  onRevokeSubscription: (bot: AdminBot) => void;
  onEditFunnel: (bot: AdminBot) => void;
  onOpenIntegrations?: (bot: AdminBot) => void;
  onOpenWorkspace?: (bot: AdminBot) => void;
  onOpenSettings?: (bot: AdminBot) => void;
  onAddBot?: () => void;
  onDeleteBot: (bot: AdminBot) => void;
  onManageVip: (action: "grant" | "revoke", days?: number, isPermanent?: boolean) => void;
  onManageFreeSlots: (direction: "grant" | "revoke", quantity: number) => void;
}) {
  const { user, bots } = detail;

  const activeRunningCount = useMemo(
    () => bots.filter((b) => b.status === "active").length,
    [bots]
  );

  const activeSubCount = useMemo(
    () =>
      bots.filter(
        (b) =>
          b.subscription?.is_lifetime ||
          b.has_lifetime_license ||
          (b.subscription?.status === "active" &&
            (!b.subscription?.ends_at || new Date(b.subscription.ends_at) > new Date()))
      ).length,
    [bots]
  );

  const freeUsed = user.free_slots_used ?? bots.filter((b) => b.has_lifetime_license).length;
  const freeAvail = user.free_slots_available ?? Math.max(0, (user.lifetime_slots || 0) - freeUsed);
  const freeTotal = user.free_slots_total ?? user.lifetime_slots ?? 0;

  const displayName = user.username
    ? `@${user.username.replace(/^@/, "")}`
    : `Пользователь ${user.telegram_id}`;

  return (
    <div className="w-full space-y-4" aria-labelledby="admin-user-profile-title">
      {/* ── Breadcrumb + actions ── */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] px-3 text-[11px] font-semibold text-[var(--color-foreground-secondary)] transition-colors hover:bg-[var(--color-surface-2)]"
          >
            <ArrowLeft size={13} aria-hidden="true" />
            Пользователи
          </button>
          <ChevronRight size={13} className="text-[var(--color-foreground-tertiary)]" aria-hidden="true" />
          <span className="text-[11px] font-semibold text-[var(--color-foreground)]">{displayName}</span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => onOpenGrantUser(user, bots)}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[var(--color-primary)] px-2.5 text-[11px] font-bold text-white shadow-sm transition-opacity hover:opacity-90 sm:px-3"
          >
            <Gift size={13} aria-hidden="true" />
            <span className="hidden sm:inline">Выдать 3 месяца</span><span className="sm:hidden">+3 мес.</span>
          </button>
          <button
            type="button"
            onClick={onManageAccess}
            className={`h-9 rounded-lg border px-2.5 text-[11px] font-semibold transition-colors hover:bg-[var(--color-surface-2)] sm:px-3 ${user.is_disabled ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400" : "border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-foreground)]"}`}
          >
            {user.is_disabled ? "Разблокировать" : "Ограничить"}
          </button>
        </div>
      </div>

      {/* ── User identity ── */}
      <div className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-5 py-4">
        <div className="flex flex-wrap items-center gap-2.5">
          <h2
            id="admin-user-profile-title"
            className="text-xl font-black tracking-tight text-[var(--color-foreground)]"
          >
            {displayName}
          </h2>
          <StatusBadge tone={user.is_disabled ? "danger" : "success"}>
            {user.is_disabled ? (
              <><ShieldAlert size={11} className="mr-1 inline" aria-hidden="true" />Доступ ограничен</>
            ) : (
              <><ShieldCheck size={11} className="mr-1 inline" aria-hidden="true" />Доступ активен</>
            )}
          </StatusBadge>
          {user.is_platform_admin && (
            <StatusBadge tone="warning">
              <Crown size={11} className="mr-1 inline" aria-hidden="true" />
              Администратор
            </StatusBadge>
          )}
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-[11px] text-[var(--color-foreground-tertiary)]">
            TG&nbsp;ID:&nbsp;<strong className="font-semibold text-[var(--color-foreground-secondary)]">{user.telegram_id}</strong>
          </span>
          <span className="text-[var(--color-border)]">·</span>
          <span className="text-[11px] text-[var(--color-foreground-tertiary)]">
            BotFlow:&nbsp;<strong className="font-semibold text-[var(--color-foreground-secondary)]">#{user.id}</strong>
          </span>
          <span className="text-[var(--color-border)]">·</span>
          <span className="text-[11px] text-[var(--color-foreground-tertiary)]">
            Регистрация:&nbsp;<strong className="font-semibold text-[var(--color-foreground-secondary)]">{formatDate(user.created_at)}</strong>
          </span>
        </div>
      </div>

      {state === "loading" ? (
        <RowsSkeleton count={5} />
      ) : state === "error" ? (
        <ErrorState message={error ?? "Не удалось открыть профиль."} onRetry={onRetry} />
      ) : (
        <>
          {/* ── 4 compact metrics ── */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            <ProfileMetric icon={<Bot size={16} />} label="Всего ботов" value={String(bots.length)} note={`В аккаунте: ${user.bots_count}`} />
            <ProfileMetric icon={<Activity size={16} />} label="Активны" value={`${activeRunningCount} / ${bots.length}`} note="Активные боты" />
            <ProfileMetric icon={<ShieldCheck size={16} />} label="С подпиской" value={`${activeSubCount} / ${bots.length}`} note="1 бот = 1 подписка" />
          </div>

          {/* ── Основной доступ и редко меняемые привилегии ── */}
          <div className="grid gap-3 sm:grid-cols-3">
            <details className="group rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <summary className="flex min-h-8 cursor-pointer list-none items-center justify-between gap-3 rounded-lg text-sm font-bold text-[var(--color-foreground)] marker:hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-primary)] [&::-webkit-details-marker]:hidden">
                <span className="inline-flex min-w-0 items-center gap-2"><Gift size={16} className="shrink-0 text-[var(--color-primary)]" aria-hidden="true" /><span>Доп. привилегии</span><span className="hidden truncate text-[10px] font-medium text-[var(--color-foreground-tertiary)] sm:inline">· VIP {user.is_vip_permanent ? "∞" : user.is_vip ? "активен" : "нет"} · слоты {freeAvail}/{freeTotal}</span></span>
                <ChevronRight size={16} className="transition-transform group-open:rotate-90" aria-hidden="true" />
              </summary>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
            {/* VIP */}
            <section className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <div className="flex items-center gap-2.5 mb-3">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-amber-500/15 text-amber-500">
                  <Crown size={16} aria-hidden="true" />
                </div>
                <div>
                  <p className="text-[12px] font-bold text-[var(--color-foreground)] leading-none">VIP-статус</p>
                  <p className="mt-0.5 text-[10px] text-[var(--color-foreground-tertiary)]">Глобальный, все боты бесплатно</p>
                </div>
              </div>
              <div className="mb-3">
                {user.is_vip_permanent ? (
                  <StatusBadge tone="success">Бессрочно (навсегда)</StatusBadge>
                ) : user.is_vip ? (
                  <StatusBadge tone="success">до {formatDate(user.vip_ends_at || user.subscription_ends_at)}</StatusBadge>
                ) : (
                  <StatusBadge tone="neutral">Не активен</StatusBadge>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(["30", "90", "365"] as const).map((d) => (
                  <button key={d} type="button" onClick={() => onManageVip("grant", Number(d), false)}
                    className="h-7 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 text-[11px] font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface)] transition-colors">
                    {d === "365" ? "+1 год" : `+${d} дн`}
                  </button>
                ))}
                <button type="button" onClick={() => onManageVip("grant", undefined, true)}
                  className="h-7 rounded-lg bg-amber-500/20 px-2.5 text-[11px] font-bold text-amber-500 hover:opacity-90 transition-opacity">
                  ∞ навсегда
                </button>
                {(user.is_vip || user.is_vip_permanent) && (
                  <button type="button" onClick={() => onManageVip("revoke")}
                    className="h-7 rounded-lg border border-red-500/30 bg-red-500/10 px-2.5 text-[11px] font-semibold text-red-500 hover:bg-red-500/20 transition-colors">
                    Отозвать
                  </button>
                )}
              </div>
            </section>

            {/* Free Slots */}
            <section className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <div className="flex items-center gap-2.5 mb-3">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--color-primary-soft)] text-[var(--color-primary)]">
                  <Layers size={16} aria-hidden="true" />
                </div>
                <div>
                  <p className="text-[12px] font-bold text-[var(--color-foreground)] leading-none">Бесплатные боты</p>
                  <p className="mt-0.5 text-[10px] text-[var(--color-foreground-tertiary)]">1 слот = 1 бот навсегда</p>
                </div>
              </div>
              <div className="mb-3 flex items-center gap-4">
                {[
                  { v: freeTotal, label: "всего" },
                  { v: freeUsed, label: "исп." },
                  { v: freeAvail, label: "своб.", primary: true },
                ].map(({ v, label, primary }) => (
                  <div key={label} className="text-center">
                    <p className={`font-accent text-lg font-black tabular-nums ${primary ? "text-[var(--color-primary)]" : "text-[var(--color-foreground)]"}`}>{v}</p>
                    <p className="text-[10px] text-[var(--color-foreground-tertiary)]">{label}</p>
                  </div>
                ))}
              </div>
              <div className="flex flex-wrap gap-1.5">
                <button type="button" onClick={() => onManageFreeSlots("grant", 1)}
                  className="inline-flex h-7 items-center gap-1 rounded-lg bg-[var(--color-primary)] px-2.5 text-[11px] font-bold text-white hover:opacity-90 transition-opacity">
                  <Plus size={11} />1 слот
                </button>
                <button type="button" onClick={() => onManageFreeSlots("grant", 5)}
                  className="h-7 rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-2)] px-2.5 text-[11px] font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface)] transition-colors">
                  +5 слотов
                </button>
                {freeAvail > 0 && (
                  <button type="button" onClick={() => onManageFreeSlots("revoke", 1)}
                    className="h-7 rounded-lg border border-red-500/30 bg-red-500/10 px-2.5 text-[11px] font-semibold text-red-500 hover:bg-red-500/20 transition-colors">
                    −1 слот
                  </button>
                )}
              </div>
            </section>
              </div>
            </details>

            {/* Mini App Access */}
            <section className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-4">
              <div className="flex items-center gap-2.5 mb-3">
                <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${user.is_disabled ? "bg-red-500/15 text-red-500" : "bg-emerald-500/15 text-emerald-500"}`}>
                  <ShieldCheck size={16} aria-hidden="true" />
                </div>
                <div>
                  <p className="text-[12px] font-bold text-[var(--color-foreground)] leading-none">Доступ к сервису</p>
                  <p className="mt-0.5 text-[10px] text-[var(--color-foreground-tertiary)]">Mini App · BotFlow</p>
                </div>
              </div>
              <div className="mb-3">
                <StatusBadge tone={user.is_disabled ? "danger" : "success"}>
                  {user.is_disabled ? "Вход заблокирован" : "Вход разрешён"}
                </StatusBadge>
                <p className="mt-2 text-[11px] leading-relaxed text-[var(--color-foreground-secondary)]">
                  {user.is_disabled
                    ? "Пользователь не может открывать интерфейс и редактировать воронки."
                    : "Стандартный доступ к платформе, созданию и настройке воронок."}
                </p>
              </div>
            </section>
          </div>

          {/* ── Bots ── */}
          <section className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)]">
            <div className="flex items-center justify-between border-b border-[var(--color-border)] px-5 py-3.5 rounded-t-xl">
              <div>
                <h3 className="text-[13px] font-bold text-[var(--color-foreground)]">
                  Боты пользователя · {bots.length}
                </h3>
                <p className="text-[11px] text-[var(--color-foreground-tertiary)]">
                  1 бот = 1 подписка. Настройте воронку прямо отсюда.
                </p>
              </div>
              {onAddBot && (
                <button
                  type="button"
                  onClick={onAddBot}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[var(--color-primary)] px-3 text-[11px] font-bold text-white shadow-sm transition-opacity hover:opacity-90"
                >
                  <Plus size={13} /> Добавить бота
                </button>
              )}
            </div>
            <div className="p-4">
              {bots.length ? (
                <div className="space-y-2.5">
                  {bots.map((bot) => (
                    <AdminBotRow
                      key={bot.id}
                      bot={bot}
                      busy={busyBotId === bot.id}
                      showOwner={false}
                      userIsVip={Boolean(user.is_vip_permanent || user.is_vip)}
                      onAction={onAction}
                      onCheckReadiness={onCheckReadiness}
                      onArchiveLeads={onArchiveLeads}
                      onOpenGrant={onOpenGrantBot}
                      onRevokeSubscription={onRevokeSubscription}
                      onEditFunnel={onEditFunnel}
                      onOpenIntegrations={onOpenIntegrations}
                      onOpenWorkspace={onOpenWorkspace}
                      onOpenSettings={onOpenSettings}
                      onDelete={onDeleteBot}
                    />
                  ))}
                </div>
              ) : (
                <EmptyState
                  icon={<Bot size={21} />}
                  title="У пользователя пока нет ботов"
                  description="Как только пользователь создаст бота в интерфейсе, он появится здесь."
                />
              )}
            </div>
          </section>
        </>
      )}
    </div>
  );
}

function ProfileMetric({
  label,
  value,
  note,
  icon,
}: {
  label: string;
  value: string;
  note?: string;
  icon: ReactNode;
}) {
  return (
    <article className="flex items-center gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] px-4 py-3 shadow-sm">
      <div className="text-[var(--color-primary)] shrink-0" aria-hidden="true">{icon}</div>
      <div className="min-w-0">
        <p className="font-accent text-sm font-bold tabular-nums leading-none text-[var(--color-foreground)]">{value}</p>
        <p className="mt-1 text-[11px] font-semibold text-[var(--color-foreground-secondary)] truncate">{label}</p>
        {note && <p className="text-[10px] leading-none text-[var(--color-foreground-tertiary)] truncate mt-0.5">{note}</p>}
      </div>
    </article>
  );
}




function UserActionDialog({
  user,
  busy,
  onClose,
  onApply,
}: {
  user: AdminUser;
  busy: boolean;
  onClose: () => void;
  onApply: (data: { stopActiveBots?: boolean }) => Promise<void>;
}) {
  const [stopActiveBots, setStopActiveBots] = useState(false);
  const isRestricting = !user.is_disabled;

  const submit = () => void onApply({ stopActiveBots });

  return (
    <div
      className="fixed inset-0 z-[150] flex items-end bg-black/50 p-0 backdrop-blur-sm sm:items-center sm:justify-center sm:p-5"
      role="presentation"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="admin-user-action-title"
        className="w-full max-w-lg rounded-t-3xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-2xl sm:rounded-2xl sm:p-6"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <p className="text-xs font-semibold text-[var(--color-foreground-secondary)]">
              {user.username ? `@${user.username.replace(/^@/, "")}` : `Пользователь ${user.telegram_id}`}
            </p>
            <h2 id="admin-user-action-title" className="mt-1 text-lg font-bold text-[var(--color-foreground)]">
              Управление доступом к сервису
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Закрыть"
            className="rounded-lg p-2 text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)] disabled:opacity-50"
          >
            <X size={18} />
          </button>
        </div>

        <div className="mt-5 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)] p-4">
          <p className="text-sm font-semibold text-[var(--color-foreground)]">
            {isRestricting
              ? "Ограничить доступ пользователя к платформе?"
              : "Восстановить доступ пользователя к платформе?"}
          </p>
          <p className="mt-1 text-xs leading-5 text-[var(--color-foreground-secondary)]">
            {isRestricting
              ? "Пользователь не сможет открывать интерфейс конструктора и редактировать воронки."
              : "Пользователь снова сможет открывать интерфейс и управлять своими ботами."}
          </p>

          {isRestricting ? (
            <label className="mt-4 flex cursor-pointer items-start gap-3 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-3 text-xs leading-5 text-[var(--color-foreground-secondary)]">
              <input
                type="checkbox"
                checked={stopActiveBots}
                onChange={(event) => setStopActiveBots(event.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-[var(--color-border)] accent-[var(--color-primary)]"
              />
              <span>
                <strong className="text-[var(--color-foreground)]">Также остановить все активные боты</strong>
                <br />
                Боты перейдут в статус «черновик» и перестанут обрабатывать диалоги в Telegram.
              </span>
            </label>
          ) : null}
        </div>

        <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="h-11 rounded-xl px-4 text-sm font-semibold text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
          >
            Отмена
          </button>
          <button
            type="button"
            onClick={submit}
            disabled={busy}
            className={`h-11 rounded-xl px-5 text-sm font-semibold text-white transition-opacity disabled:cursor-wait disabled:opacity-60 ${
              isRestricting
                ? "bg-[var(--color-danger)] hover:opacity-90"
                : "bg-[var(--color-primary)] hover:opacity-90"
            }`}
          >
            {busy ? "Сохраняем…" : isRestricting ? "Ограничить доступ" : "Восстановить доступ"}
          </button>
        </div>
      </div>
    </div>
  );
}

interface GrantSubscriptionDialogProps {
  target:
    | { type: "user"; user: AdminUser; bots?: AdminBot[] }
    | { type: "bot"; bot: AdminBot };
  busy: boolean;
  onClose: () => void;
  onApply: (data: {
    botId?: number;
    days?: number;
    isLifetime?: boolean;
  }) => Promise<void>;
  onNavigateToLinks?: () => void;
}

function GrantSubscriptionDialog({
  target,
  busy,
  onClose,
  onApply,
  onNavigateToLinks,
}: GrantSubscriptionDialogProps) {
  const isBotTarget = target.type === "bot";
  const user = isBotTarget ? null : target.user;
  const fixedBot = isBotTarget ? target.bot : null;
  const userBots = isBotTarget ? [] : target.bots ?? [];

  const [selectedBotId, setSelectedBotId] = useState<number | undefined>(
    fixedBot ? fixedBot.id : userBots.length > 0 ? userBots[0].id : undefined
  );
  const [selectedPreset, setSelectedPreset] = useState<"30" | "90" | "180" | "365" | "lifetime" | "custom">("90");
  const [customDays, setCustomDays] = useState("90");

  const effectiveDays = useMemo(() => {
    if (selectedPreset === "lifetime") return undefined;
    if (selectedPreset === "custom") return Math.max(1, Number(customDays) || 30);
    return Number(selectedPreset) || 90;
  }, [selectedPreset, customDays]);

  const isLifetime = selectedPreset === "lifetime";

  const targetTitle = isBotTarget
    ? `Бот «${fixedBot?.display_name}»`
    : `Пользователь ${user?.username ? `@${user.username.replace(/^@/, "")}` : user?.telegram_id}`;

  const currentSub = isBotTarget
    ? fixedBot?.subscription
    : userBots.find((b) => b.id === selectedBotId)?.subscription;

  const submitLabel = useMemo(() => {
    if (isLifetime) return "Выдать бессрочный доступ на бота";
    if (selectedPreset === "90") return "Выдать 3 месяца бесплатно на бота";
    if (selectedPreset === "30") return "Выдать 1 месяц (30 дн.) на бота";
    if (selectedPreset === "180") return "Выдать 6 месяцев (180 дн.) на бота";
    if (selectedPreset === "365") return "Выдать 1 год (365 дн.) на бота";
    return `Выдать ${effectiveDays} дн. на бота`;
  }, [effectiveDays, isLifetime, selectedPreset]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void onApply({
      botId: isBotTarget ? fixedBot?.id : selectedBotId,
      days: isLifetime ? undefined : effectiveDays,
      isLifetime,
    });
  };

  const presets: Array<{ id: "30" | "90" | "180" | "365" | "lifetime"; label: string; badge?: string; hint: string }> = [
    { id: "30", label: "1 месяц", hint: "30 дней" },
    { id: "90", label: "3 месяца", badge: "Хит 90 дн.", hint: "90 дней бесплатно" },
    { id: "180", label: "6 месяцев", hint: "180 дней" },
    { id: "365", label: "1 год", hint: "365 дней" },
    { id: "lifetime", label: "Бессрочно", badge: "VIP", hint: "Навсегда без списаний" },
  ];

  return (
    <div
      className="fixed inset-0 z-[150] flex items-end bg-black/50 p-0 backdrop-blur-sm sm:items-center sm:justify-center sm:p-5"
      role="presentation"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="admin-grant-sub-title"
        className="w-full max-w-lg rounded-t-3xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-2xl sm:rounded-2xl sm:p-6"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <div className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-[var(--color-primary)] text-white">
                <Gift size={16} aria-hidden="true" />
              </div>
              <h2 id="admin-grant-sub-title" className="text-lg font-bold text-[var(--color-foreground)]">
                Выдать подписку на бота
              </h2>
            </div>
            <p className="mt-1 truncate text-xs text-[var(--color-foreground-secondary)]">
              {targetTitle}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Закрыть"
            className="rounded-lg p-2 text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)] disabled:opacity-50"
          >
            <X size={18} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          {!isBotTarget && (
            <div>
              <label htmlFor="grant-bot-select" className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">
                Выберите бота для начисления
              </label>
              {userBots.length > 0 ? (
                <select
                  id="grant-bot-select"
                  value={selectedBotId ?? ""}
                  onChange={(e) => setSelectedBotId(Number(e.target.value) || undefined)}
                  disabled={busy}
                  className="mt-1.5 h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
                >
                  {userBots.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.display_name} {b.username ? `(@${b.username})` : ""} [ID #{b.id}]
                    </option>
                  ))}
                </select>
              ) : (
                <div className="mt-1.5 rounded-2xl border border-[var(--color-warning-soft)] bg-[var(--color-warning-soft)]/20 p-4 text-xs leading-5 text-[var(--color-foreground)]">
                  <p className="font-bold">У пользователя ещё нет созданных ботов</p>
                  <p className="mt-1 text-[var(--color-foreground-secondary)]">
                    Подписка привязывается к конкретному боту (1 бот = 1 подписка). Чтобы выдать доступ новому пользователю до создания бота, используйте раздел «Ссылки доступа».
                  </p>
                  {onNavigateToLinks && (
                    <button
                      type="button"
                      onClick={onNavigateToLinks}
                      className="mt-3 inline-flex h-9 items-center gap-1.5 rounded-xl bg-[var(--color-primary)] px-3 text-xs font-bold text-white transition-opacity hover:opacity-90"
                    >
                      <Link2 size={14} aria-hidden="true" />
                      Перейти в «Ссылки доступа»
                    </button>
                  )}
                </div>
              )}
            </div>
          )}

          {(isBotTarget || userBots.length > 0) && (
            <>
              {/* Статус выбранного бота без смайликов */}
              <div className="flex items-center gap-2 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] p-3 text-xs">
                <span className="font-semibold text-[var(--color-foreground)]">Текущий статус бота:</span>
                {!currentSub ? (
                  <span className="inline-flex items-center gap-1 text-[var(--color-foreground-secondary)]">
                    <Clock size={13} aria-hidden="true" /> Без подписки
                  </span>
                ) : currentSub.is_lifetime ? (
                  <span className="inline-flex items-center gap-1 font-semibold text-[var(--color-success)]">
                    <ShieldCheck size={13} aria-hidden="true" /> Бессрочный доступ
                  </span>
                ) : currentSub.status === "active" && currentSub.ends_at ? (
                  <span className="inline-flex items-center gap-1 font-semibold text-[var(--color-success)]">
                    <CheckCircle2 size={13} aria-hidden="true" /> Активна до {formatDate(currentSub.ends_at)}
                  </span>
                ) : currentSub.ends_at ? (
                  <span className="inline-flex items-center gap-1 font-semibold text-[var(--color-danger)]">
                    <AlertCircle size={13} aria-hidden="true" /> Истекла {formatDate(currentSub.ends_at)}
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-[var(--color-foreground-secondary)]">
                    <Clock size={13} aria-hidden="true" /> Без подписки
                  </span>
                )}
              </div>

              {/* Срок бесплатного доступа */}
              <div>
                <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">
                  Срок начисления подписки
                </span>
                <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {presets.map((preset) => {
                    const active = selectedPreset === preset.id;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => setSelectedPreset(preset.id)}
                        className={`relative flex flex-col items-start rounded-xl border p-2.5 text-left transition-all ${
                          active
                            ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)] ring-2 ring-[var(--color-primary)]/20"
                            : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-[var(--color-primary)]/50"
                        }`}
                      >
                        <div className="flex w-full items-center justify-between">
                          <span className="text-sm font-bold text-[var(--color-foreground)]">{preset.label}</span>
                          {preset.badge && (
                            <span className="rounded-md bg-[var(--color-primary)] px-1.5 py-0.5 text-[10px] font-extrabold text-white uppercase">
                              {preset.badge}
                            </span>
                          )}
                        </div>
                        <span className="mt-0.5 text-[11px] text-[var(--color-foreground-secondary)]">{preset.hint}</span>
                      </button>
                    );
                  })}

                  <button
                    type="button"
                    onClick={() => setSelectedPreset("custom")}
                    className={`flex flex-col items-start rounded-xl border p-2.5 text-left transition-all ${
                      selectedPreset === "custom"
                        ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)] ring-2 ring-[var(--color-primary)]/20"
                        : "border-[var(--color-border)] bg-[var(--color-surface)] hover:border-[var(--color-primary)]/50"
                    }`}
                  >
                    <span className="text-sm font-bold text-[var(--color-foreground)]">Свой срок</span>
                    <span className="mt-0.5 text-[11px] text-[var(--color-foreground-secondary)]">Указать дни</span>
                  </button>
                </div>

                {selectedPreset === "custom" && (
                  <div className="mt-3">
                    <label htmlFor="grant-custom-days" className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">
                      Количество дней
                    </label>
                    <input
                      id="grant-custom-days"
                      type="number"
                      min="1"
                      max="3650"
                      value={customDays}
                      onChange={(e) => setCustomDays(e.target.value.replace(/\D/g, ""))}
                      className="mt-1 h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
                      placeholder="Например, 90"
                    />
                  </div>
                )}

                <p className="mt-3 text-xs leading-5 text-[var(--color-foreground-tertiary)]">
                  {isLifetime
                    ? "Бессрочный доступ закрепляется за данным ботом. Бот продолжит работать без необходимости продлевать тариф."
                    : `Срок суммируется с текущей подпиской бота. Если подписки не было, активируется на ${effectiveDays} дн. с сегодняшнего дня.`}
                </p>
              </div>
            </>
          )}

          <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              className="h-11 rounded-xl px-4 text-sm font-semibold text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] disabled:opacity-50"
            >
              Отмена
            </button>
            <button
              type="submit"
              disabled={busy || (!isBotTarget && userBots.length === 0)}
              className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-[var(--color-primary)] px-5 text-sm font-bold text-white shadow-sm transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Gift size={16} aria-hidden="true" />
              {busy ? "Выдаём…" : submitLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

function AdminBotRow({
  bot,
  busy,
  showOwner = true,
  userIsVip = false,
  onAction,
  onCheckReadiness,
  onArchiveLeads,
  onOpenGrant,
  onRevokeSubscription,
  onEditFunnel,
  onOpenIntegrations,
  onOpenWorkspace: _onOpenWorkspace,
  onOpenSettings: _onOpenSettings,
  onDelete,
}: {
  bot: AdminBot;
  busy: boolean;
  showOwner?: boolean;
  userIsVip?: boolean;
  onAction: (bot: AdminBot, action: AdminBotAction) => void;
  onCheckReadiness: (bot: AdminBot) => void;
  onArchiveLeads: (bot: AdminBot) => void;
  onOpenGrant?: (bot: AdminBot) => void;
  onRevokeSubscription?: (bot: AdminBot) => void;
  onEditFunnel?: (bot: AdminBot) => void;
  onOpenIntegrations?: (bot: AdminBot) => void;
  onOpenWorkspace?: (bot: AdminBot) => void;
  onOpenSettings?: (bot: AdminBot) => void;
  onDelete?: (bot: AdminBot) => void;
}) {
  const isActive = bot.status === "active";
  const [menuOpen, setMenuOpen] = useState(false);

  const sub = bot.subscription;
  const isSubLifetime = sub?.is_lifetime || bot.has_lifetime_license;
  const hasActiveSub =
    isSubLifetime ||
    (sub?.status === "active" && (!sub?.ends_at || new Date(sub.ends_at) > new Date()));

  return (
    <article className={`rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/40 p-4 transition-all hover:bg-[var(--color-surface-2)]/70 ${menuOpen ? "relative z-30" : ""}`}>
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0 xl:pr-4">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="truncate text-base font-bold text-[var(--color-foreground)]">
              {bot.display_name}
            </h4>
            <StatusBadge tone={isActive ? "success" : bot.status === "archived" ? "danger" : "neutral"}>
              {isActive ? "Активен" : bot.status === "archived" ? "Архив" : "Черновик"}
            </StatusBadge>
            {userIsVip ? (
              <StatusBadge tone="success">
                <Crown size={12} className="mr-1 inline" aria-hidden="true" />
                Бесплатно (VIP)
              </StatusBadge>
            ) : isSubLifetime ? (
              <StatusBadge tone="success">
                <ShieldCheck size={12} className="mr-1 inline" aria-hidden="true" />
                Бессрочно
              </StatusBadge>
            ) : sub?.status === "active" && sub?.ends_at ? (
              <StatusBadge tone="success">
                <CheckCircle2 size={12} className="mr-1 inline" aria-hidden="true" />
                Подписка до {formatDate(sub.ends_at)}
              </StatusBadge>
            ) : sub?.ends_at ? (
              <StatusBadge tone="danger">
                <AlertCircle size={12} className="mr-1 inline" aria-hidden="true" />
                Истекла {formatDate(sub.ends_at)}
              </StatusBadge>
            ) : (
              <StatusBadge tone="neutral">
                <Clock size={12} className="mr-1 inline" aria-hidden="true" />
                Без подписки
              </StatusBadge>
            )}
          </div>
          <p className="mt-1 break-words text-xs leading-5 text-[var(--color-foreground-secondary)]">
            {bot.username ? `@${bot.username.replace(/^@/, "")}` : "Username не задан"}
            {bot.platform ? ` · ${bot.platform === "max" ? "MAX" : "Telegram"}` : ""}
            {showOwner ? ` · Владелец: ${bot.owner_telegram_id}` : ""} · Лидов в CRM: {bot.users_count}
          </p>
          <p className="mt-0.5 text-xs leading-5 text-[var(--color-foreground-secondary)]">
            {bot.payment_provider ? `Касса: ${bot.payment_provider}` : "Касса: не подключена"} · Воронка: {bot.funnel_complete ? "настроена" : "не заполнена"}
          </p>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {/* Кнопка прямого перехода в конструктор воронки */}
          {onEditFunnel ? (
            <button
              type="button"
              onClick={() => onEditFunnel(bot)}
              disabled={busy}
              className="inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-lg border border-[var(--color-primary)] bg-[var(--color-primary-soft)] px-2.5 text-xs font-bold text-[var(--color-primary)] transition-colors hover:bg-[var(--color-primary)] hover:text-white disabled:opacity-60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-primary)]"
              title="Открыть конструктор и настроить сценарий этого бота"
            >
              <Workflow size={15} aria-hidden="true" />
              Сценарий
            </button>
          ) : null}

          {/* Кнопка запуска */}
          <button
            type="button"
            onClick={() => onAction(bot, isActive ? "stop" : "start")}
            disabled={busy || bot.status === "archived"}
            className="size-9 rounded-lg flex items-center justify-center border transition-[background-color,border-color,color,transform] duration-150 ease-out active:scale-95 motion-reduce:transition-none shrink-0 disabled:opacity-60"
            style={{
              borderColor: isActive
                ? "var(--color-success-soft)"
                : "var(--color-border)",
              color: isActive
                ? "var(--color-success)"
                : "var(--color-foreground-tertiary)",
              background: isActive
                ? "var(--color-success-soft)"
                : "var(--color-surface)",
            }}
            title={isActive ? "Остановить бота" : "Запустить бота"}
            aria-label={isActive ? "Остановить бота" : "Запустить бота"}
            aria-busy={busy || undefined}
          >
            {busy ? <span className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:animate-none" aria-hidden="true" /> : <Power size={16} aria-hidden="true" />}
          </button>

          {/* Кнопка [ ••• ] с выпадающими действиями */}
          <div className={`relative ${menuOpen ? "z-50" : ""}`}>
            <button
              type="button"
              onClick={() => setMenuOpen((v) => !v)}
              disabled={busy}
              aria-label="Дополнительные действия"
              aria-expanded={menuOpen}
              className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-foreground-secondary)] transition-colors hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)] disabled:opacity-60"
            >
              <MoreHorizontal size={16} aria-hidden="true" />
            </button>
            {menuOpen && (
              <>
                <div className="fixed inset-0 z-40" role="presentation" onClick={() => setMenuOpen(false)} />
                <div className="absolute right-0 top-[calc(100%+6px)] z-50 w-56 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] p-1.5 shadow-xl">
                  {onDelete ? (
                    <button
                      type="button"
                      onClick={() => { setMenuOpen(false); onDelete(bot); }}
                      disabled={busy}
                      className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2.5 text-left text-xs font-semibold text-[var(--color-danger)] hover:bg-[var(--color-surface-2)] disabled:opacity-60"
                    >
                      <Trash2 size={14} aria-hidden="true" /> Удалить бота навсегда…
                    </button>
                  ) : null}

                  {/* • Проверить готовность */}
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onCheckReadiness(bot);
                    }}
                    disabled={busy}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-[var(--color-foreground)] transition-colors hover:bg-[var(--color-surface-2)] disabled:opacity-60"
                  >
                    <ScanSearch size={14} className="text-[var(--color-foreground-secondary)]" /> Проверить готовность
                  </button>

                  {onOpenIntegrations ? <button type="button" onClick={() => { setMenuOpen(false); onOpenIntegrations(bot); }} disabled={busy} className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-[var(--color-foreground)] transition-colors hover:bg-[var(--color-surface-2)] disabled:opacity-60"><CreditCard size={14} className="text-emerald-600 dark:text-emerald-400" />Платёжка и токен</button> : null}

                  {/* • + 3 мес */}
                  {onOpenGrant ? (
                    <button
                      type="button"
                      onClick={() => {
                        setMenuOpen(false);
                        onOpenGrant(bot);
                      }}
                      disabled={busy}
                      className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-[var(--color-foreground)] transition-colors hover:bg-[var(--color-surface-2)] disabled:opacity-60"
                    >
                      <Gift size={14} className="text-[var(--color-primary)]" /> + 3 мес
                    </button>
                  ) : null}

                  {/* • Переустановить Webhook */}
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onAction(bot, "reinstall_webhook");
                    }}
                    disabled={busy}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-[var(--color-foreground)] transition-colors hover:bg-[var(--color-surface-2)] disabled:opacity-60"
                  >
                    <Link2 size={14} className="text-[var(--color-foreground-secondary)]" /> Переустановить Webhook
                  </button>

                  <div className="my-1 border-t border-[var(--color-border)]" />

                  {/* • Очистить лиды CRM */}
                  <button
                    type="button"
                    onClick={() => {
                      setMenuOpen(false);
                      onArchiveLeads(bot);
                    }}
                    disabled={busy}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-[var(--color-danger)] transition-colors hover:bg-[var(--color-danger-soft)] disabled:opacity-60"
                  >
                    <Trash2Icon /> Очистить CRM
                  </button>

                  {/* Отозвать подписку бота (если активна) */}
                  {hasActiveSub && onRevokeSubscription ? (
                    <button
                      type="button"
                      onClick={() => {
                        setMenuOpen(false);
                        onRevokeSubscription(bot);
                      }}
                      disabled={busy}
                      className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-semibold text-[var(--color-danger)] transition-colors hover:bg-[var(--color-danger-soft)] disabled:opacity-60"
                    >
                      <ShieldAlert size={14} /> Отозвать подписку бота
                    </button>
                  ) : null}
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}

function Trash2Icon() {
  return <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 6h18" /><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></svg>;
}

function PaymentStatus({ status }: { status: AdminSaasPayment["status"] }) {
  return (
    <StatusBadge tone={status === "succeeded" ? "success" : status === "failed" ? "danger" : "warning"}>
      {status === "succeeded" ? "Оплачен" : status === "failed" ? "Ошибка" : "Ожидает"}
    </StatusBadge>
  );
}

function PaymentsSection({ payments, total, page, onPageChange, loading }: { payments: AdminSaasPayment[]; total: number; page: number; onPageChange: (page: number) => void; loading: boolean }) {
  return (
    <Section title="Подписки BotFlow" description="Оплаты подписок владельцев ботов. Статус подтверждает платёжная система.">
      {loading ? <RowsSkeleton count={5} /> : payments.length ? (
        <>
          <div className="@container">
            <ul className="divide-y divide-[var(--color-border)] @min-[760px]:hidden">
              {payments.map((payment) => (
                <li key={payment.id} className="py-3 first:pt-0 last:pb-0">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="min-w-0 break-words text-sm font-semibold tabular-nums text-[var(--color-foreground)]">
                      Telegram ID: {payment.user_telegram_id}
                    </p>
                    <PaymentStatus status={payment.status} />
                  </div>
                  <div className="mt-1 flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
                    <p className="min-w-0 break-words text-sm text-[var(--color-foreground)]">{productName[payment.product]}</p>
                    <p className="font-semibold tabular-nums text-[var(--color-foreground)]">{formatAmount(payment.amount, payment.currency)}</p>
                  </div>
                  <p className="mt-1 text-xs text-[var(--color-foreground-secondary)]">{formatDate(payment.paid_at ?? payment.created_at)}</p>
                </li>
              ))}
            </ul>
            <div className="mt-2 hidden @min-[760px]:block">
              <table className="w-full text-left text-sm">
                <thead className="border-b border-[var(--color-border)] text-xs font-semibold text-[var(--color-foreground-tertiary)]">
                  <tr>
                    <th scope="col" className="pb-3">Пользователь</th>
                    <th scope="col" className="pb-3">Продукт</th>
                    <th scope="col" className="pb-3">Сумма</th>
                    <th scope="col" className="pb-3">Статус</th>
                    <th scope="col" className="pb-3">Дата</th>
                  </tr>
                </thead>
                <tbody>
                  {payments.map((payment) => (
                    <tr key={payment.id} className="border-b border-[var(--color-border)] last:border-0">
                      <td className="py-4 font-semibold tabular-nums text-[var(--color-foreground)]">{payment.user_telegram_id}</td>
                      <td className="py-4 text-[var(--color-foreground)]">{productName[payment.product]}</td>
                      <td className="py-4 font-semibold tabular-nums text-[var(--color-foreground)]">{formatAmount(payment.amount, payment.currency)}</td>
                      <td className="py-4"><PaymentStatus status={payment.status} /></td>
                      <td className="py-4 text-[var(--color-foreground-secondary)]">{formatDate(payment.paid_at ?? payment.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          <Pagination page={page} total={total} onChange={onPageChange} />
        </>
      ) : <EmptyState icon={<CreditCard size={21} />} title="Платежей пока нет" description="После создания первого счёта здесь появится реальная история SaaS-платежей." />}
    </Section>
  );
}

function OperationsSection({ operations, total, page, onPageChange, loading, onRetryOperation, retryingOperationId }: { operations: AdminOperation[]; total: number; page: number; onPageChange: (page: number) => void; loading: boolean; onRetryOperation: (operation: AdminOperation) => void; retryingOperationId: string | null }) {
  return <Section title="Проблемы выдачи" description="Оплата подтверждена, но доступ или уведомление владельца не удалось выдать.">{loading ? <RowsSkeleton count={4} /> : operations.length ? <><div className="divide-y divide-[var(--color-border)]">{operations.map((operation) => <OperationRow key={operation.payment_id} operation={operation} expanded onRetry={onRetryOperation} busy={retryingOperationId === operation.payment_id} />)}</div><Pagination page={page} total={total} onChange={onPageChange} /></> : <EmptyState icon={<CheckCircle2 size={21} />} title="Ничего не требует действий" description="Все подтверждённые платежи обработаны или ожидают штатной очереди." />}</Section>;
}

function Pagination({ page, total, onChange }: { page: number; total: number; onChange: (page: number) => void }) {
  const pageCount = Math.ceil(total / 25);
  if (pageCount <= 1) return null;
  const first = (page - 1) * 25 + 1;
  const last = Math.min(page * 25, total);
  return <nav aria-label="Страницы списка" className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border)] pt-4">
    <p className="text-xs text-[var(--color-foreground-secondary)]">{first}–{last} из {total}</p>
    <div className="flex items-center gap-2">
      <button type="button" onClick={() => onChange(page - 1)} disabled={page <= 1} className="min-h-10 rounded-lg border border-[var(--color-border)] px-3 text-sm font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface-2)] disabled:cursor-not-allowed disabled:opacity-45">Назад</button>
      <span aria-live="polite" className="min-w-16 text-center text-xs text-[var(--color-foreground-secondary)]">{page} / {pageCount}</span>
      <button type="button" onClick={() => onChange(page + 1)} disabled={page >= pageCount} className="min-h-10 rounded-lg border border-[var(--color-border)] px-3 text-sm font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface-2)] disabled:cursor-not-allowed disabled:opacity-45">Далее</button>
    </div>
  </nav>;
}

function AccessLinksSection({ links, loading, onChanged }: { links: AccessLink[]; loading: boolean; onChanged: () => void }) {
  const safeLinks = Array.isArray(links) ? links : [];
  const { setToastMessage, setToastType } = useAppState();
  const { showConfirm } = useAlert();
  const [category, setCategory] = useState<"vip" | "free_bots">("vip");
  const [vipPreset, setVipPreset] = useState<"30" | "90" | "180" | "365" | "permanent" | "custom">("30");
  const [customDays, setCustomDays] = useState("30");
  const [freeBotsCount, setFreeBotsCount] = useState("1");
  const [freeBotsDuration, setFreeBotsDuration] = useState<"permanent" | "30" | "90" | "180" | "365" | "custom">("permanent");
  const [customFreeBotsDays, setCustomFreeBotsDays] = useState("30");
  const [people, setPeople] = useState("1");
  const [linkDays, setLinkDays] = useState("7");
  const [note, setNote] = useState("");
  const [creating, setCreating] = useState(false);
  const [lastLink, setLastLink] = useState<AccessLink | null>(null);

  // Основной бот платформы: username можно переопределить через VITE_MAIN_BOT_USERNAME.
  const botUsername = import.meta.env.VITE_MAIN_BOT_USERNAME ?? "BotFlowru_bot";
  const linkUrl = (token: string) => `https://t.me/${botUsername}?start=gl_${token}`;

  const effectiveDays = useMemo(() => {
    if (vipPreset === "permanent") return undefined;
    if (vipPreset === "custom") return Math.max(1, Number(customDays) || 30);
    return Number(vipPreset) || 30;
  }, [vipPreset, customDays]);

  const effectiveFreeBotsDays = useMemo(() => {
    if (freeBotsDuration === "permanent") return undefined;
    if (freeBotsDuration === "custom") return Math.max(1, Number(customFreeBotsDays) || 30);
    return Number(freeBotsDuration) || 30;
  }, [freeBotsDuration, customFreeBotsDays]);

  const create = async () => {
    if (creating) return;
    setCreating(true);
    try {
      const validDays = Number(linkDays);
      const isVip = category === "vip";
      const isPermanent = isVip && vipPreset === "permanent";
      const isFreeBotsPermanent = freeBotsDuration === "permanent";
      const body: Parameters<typeof apiService.createAccessLink>[0] = {
        kind: isVip ? "vip" : "free_bots",
        note,
        maxActivations: Math.max(1, Number(people) || 1),
        ...(validDays > 0
          ? { validUntil: new Date(Date.now() + validDays * 86_400_000).toISOString() }
          : {}),
        ...(isVip ? { isPermanent, days: isPermanent ? undefined : effectiveDays } : {}),
        ...(!isVip
          ? {
              freeBotsCount: Math.max(1, Number(freeBotsCount) || 1),
              isPermanent: isFreeBotsPermanent,
              days: isFreeBotsPermanent ? undefined : effectiveFreeBotsDays,
            }
          : {}),
      };
      const created = await apiService.createAccessLink(body);
      setLastLink(created);
      setNote("");
      setToastType("success");
      setToastMessage("Ссылка создана");
      onChanged();
    } catch (requestError) {
      setToastType("error");
      setToastMessage(requestError instanceof Error ? requestError.message : "Не удалось создать ссылку.");
    } finally {
      setCreating(false);
    }
  };

  const copyLink = async (token: string) => {
    try {
      await navigator.clipboard.writeText(linkUrl(token));
      setToastType("success");
      setToastMessage("Ссылка скопирована");
    } catch {
      setToastType("error");
      setToastMessage("Не удалось скопировать — скопируйте вручную: " + linkUrl(token));
    }
  };

  const deactivate = (link: AccessLink) => {
    showConfirm({
      title: "Закрыть ссылку?",
      message: "Она больше не будет активироваться. Уже выданный доступ сохранится.",
      type: "warning",
      confirmText: "Закрыть ссылку",
      cancelText: "Отмена",
      onConfirm: () => {
        void apiService
          .deactivateAccessLink(link.id)
          .then(() => {
            setToastType("success");
            setToastMessage("Ссылка закрыта");
            onChanged();
          })
          .catch((error) => {
            setToastType("error");
            setToastMessage(error instanceof Error ? error.message : "Не удалось закрыть ссылку.");
          });
      },
    });
  };

  const kindLabel = (link: AccessLink) => {
    if (link.kind === "vip") {
      return link.isPermanent ? "VIP навсегда (все боты)" : `VIP на ${link.days || 30} дн.`;
    }
    if (link.kind === "free_bots") {
      const count = link.freeBotsCount || 1;
      const word = count === 1 ? "бот" : count < 5 ? "бота" : "ботов";
      if (link.isPermanent) {
        return `${count} ${word} навсегда (слоты)`;
      }
      return `${count} ${word} на ${link.days || 30} дн.`;
    }
    if (link.kind === "one_bot") {
      return "1 бот навсегда бесплатно";
    }
    if (link.kind === "permanent") {
      return "Бессрочный VIP-доступ (все боты)";
    }
    return link.days ? `VIP на ${link.days} дн.` : "VIP-подписка до даты";
  };

  return (
    <div className="space-y-6">
      <Section title="Создать спец-ссылку" description="Человек открывает ссылку, жмёт START у главного бота BotFlow — и получает доступ. Ссылку можно выдать нескольким людям и ограничить срок её жизни.">
        <div className="space-y-4">
          <div>
            <p className="mb-2 text-xs font-semibold text-[var(--color-foreground-secondary)]">Категория доступа</p>
            <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Категория доступа">
              <button
                type="button"
                role="radio"
                aria-checked={category === "vip"}
                onClick={() => setCategory("vip")}
                className={`rounded-xl border p-4 text-left transition-all ${
                  category === "vip"
                    ? "border-amber-500 bg-amber-500/10 shadow-sm"
                    : "border-[var(--color-border)] hover:border-amber-500/40"
                }`}
              >
                <div className="flex items-center gap-2">
                  <Crown size={18} className="text-amber-500" />
                  <span className="text-sm font-bold text-[var(--color-foreground)]">VIP-доступ к аккаунту</span>
                </div>
                <span className="mt-1 block text-xs text-[var(--color-foreground-secondary)]">
                  Все боты пользователя бесплатны, пока действует VIP (на срок или бессрочно).
                </span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={category === "free_bots"}
                onClick={() => setCategory("free_bots")}
                className={`rounded-xl border p-4 text-left transition-all ${
                  category === "free_bots"
                    ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)] shadow-sm"
                    : "border-[var(--color-border)] hover:border-[var(--color-primary)]/40"
                }`}
              >
                <div className="flex items-center gap-2">
                  <Layers size={18} className="text-[var(--color-primary)]" />
                  <span className="text-sm font-bold text-[var(--color-foreground)]">Бесплатные боты (слоты)</span>
                </div>
                <span className="mt-1 block text-xs text-[var(--color-foreground-secondary)]">
                  Начисляет конкретное количество слотов навсегда. 1 слот = 1 бот бесплатно без подписки.
                </span>
              </button>
            </div>
          </div>

          {category === "vip" ? (
            <div>
              <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">Срок VIP-доступа</span>
              <div className="mt-2 flex flex-wrap gap-2">
                {[
                  ["30", "1 мес (30 дн.)"],
                  ["90", "3 мес (90 дн.)"],
                  ["180", "6 мес (180 дн.)"],
                  ["365", "1 год (365 дн.)"],
                  ["permanent", "Бессрочно навсегда"],
                  ["custom", "Своё число дней"],
                ].map(([preset, label]) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => setVipPreset(preset as typeof vipPreset)}
                    className={`rounded-xl px-3 py-2 text-xs font-bold transition-colors ${
                      vipPreset === preset
                        ? preset === "permanent"
                          ? "bg-amber-500 text-black shadow-sm"
                          : "bg-[var(--color-primary)] text-white shadow-sm"
                        : "border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-foreground)] hover:bg-[var(--color-surface)]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {vipPreset === "custom" && (
                <div className="mt-2 max-w-xs">
                  <label className="block text-xs text-[var(--color-foreground-secondary)]">
                    Число дней VIP:
                    <input
                      type="number"
                      min={1}
                      max={3650}
                      value={customDays}
                      onChange={(e) => setCustomDays(e.target.value.replace(/\D/g, ""))}
                      className="mt-1 h-10 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
                    />
                  </label>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              <div>
                <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">Количество бесплатных ботов (слотов)</span>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  {["1", "2", "3", "5", "10"].map((cnt) => (
                    <button
                      key={cnt}
                      type="button"
                      onClick={() => setFreeBotsCount(cnt)}
                      className={`rounded-xl px-3 py-2 text-xs font-bold transition-colors ${
                        freeBotsCount === cnt
                          ? "bg-[var(--color-primary)] text-white shadow-sm"
                          : "border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-foreground)] hover:bg-[var(--color-surface)]"
                      }`}
                    >
                      {cnt} {cnt === "1" ? "бот" : Number(cnt) < 5 ? "бота" : "ботов"}
                    </button>
                  ))}
                  <div className="flex items-center gap-2">
                    <span className="text-xs text-[var(--color-foreground-secondary)]">или:</span>
                    <input
                      type="number"
                      min={1}
                      max={1000}
                      value={freeBotsCount}
                      onChange={(e) => setFreeBotsCount(e.target.value.replace(/\D/g, ""))}
                      className="h-10 w-24 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-center text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
                    />
                  </div>
                </div>
              </div>

              <div>
                <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">Срок бесплатного доступа</span>
                <div className="mt-2 flex flex-wrap gap-2">
                  {[
                    ["permanent", "Бессрочно навсегда"],
                    ["30", "1 мес (30 дн.)"],
                    ["90", "3 мес (90 дн.)"],
                    ["180", "6 мес (180 дн.)"],
                    ["365", "1 год (365 дн.)"],
                    ["custom", "Своё число дней"],
                  ].map(([preset, label]) => (
                    <button
                      key={preset}
                      type="button"
                      onClick={() => setFreeBotsDuration(preset as typeof freeBotsDuration)}
                      className={`rounded-xl px-3 py-2 text-xs font-bold transition-colors ${
                        freeBotsDuration === preset
                          ? preset === "permanent"
                            ? "bg-emerald-600 text-white shadow-sm"
                            : "bg-[var(--color-primary)] text-white shadow-sm"
                          : "border border-[var(--color-border)] bg-[var(--color-surface-2)] text-[var(--color-foreground)] hover:bg-[var(--color-surface)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                {freeBotsDuration === "custom" && (
                  <div className="mt-2 max-w-xs">
                    <label className="block text-xs text-[var(--color-foreground-secondary)]">
                      Число дней доступа:
                      <input
                        type="number"
                        min={1}
                        max={3650}
                        value={customFreeBotsDays}
                        onChange={(e) => setCustomFreeBotsDays(e.target.value.replace(/\D/g, ""))}
                        className="mt-1 h-10 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
                      />
                    </label>
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <label className="block">
              <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">Сколько людей (активаций)</span>
              <input type="number" min={1} max={10000} value={people}
                onChange={(event) => setPeople(event.target.value.replace(/\D/g, ""))}
                className="mt-1 h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]" />
            </label>
            <label className="block">
              <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">Ссылка живёт, дней</span>
              <input type="number" min={0} max={365} value={linkDays}
                onChange={(event) => setLinkDays(event.target.value.replace(/\D/g, ""))}
                placeholder="0 — без срока"
                className="mt-1 h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm font-semibold text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]" />
            </label>
            <label className="block sm:col-span-2 lg:col-span-1">
              <span className="block text-xs font-semibold text-[var(--color-foreground-secondary)]">Заметка</span>
              <input type="text" value={note} onChange={(event) => setNote(event.target.value)} maxLength={255}
                placeholder="Кому и зачем"
                className="mt-1 h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 text-sm text-[var(--color-foreground)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]" />
            </label>
          </div>

          <button type="button" onClick={() => void create()} disabled={creating}
            className="h-11 w-full rounded-xl bg-[var(--color-primary)] px-5 text-sm font-bold text-white transition-opacity hover:opacity-90 disabled:opacity-60 sm:w-auto">
            {creating
              ? "Создаём…"
              : category === "vip"
                ? `Создать VIP-ссылку (${vipPreset === "permanent" ? "Бессрочно" : `${effectiveDays} дн.`})`
                : `Создать ссылку (${freeBotsCount} ${freeBotsCount === "1" ? "бот" : Number(freeBotsCount) < 5 ? "бота" : "ботов"} · ${freeBotsDuration === "permanent" ? "Бессрочно" : `${effectiveFreeBotsDays} дн.`})`}
          </button>
        </div>

        {lastLink ? (
          <div className="mt-4 rounded-xl border border-[var(--color-success)]/40 bg-[var(--color-success-soft)] p-4">
            <p className="text-sm font-bold text-[var(--color-foreground)]">
              {kindLabel(lastLink)} · до {lastLink.maxActivations} чел.
            </p>
            <code className="mt-2 block break-all rounded-lg bg-[var(--color-surface)] px-3 py-2 text-xs">
              {linkUrl(lastLink.token)}
            </code>
            <button type="button" onClick={() => void copyLink(lastLink.token)}
              className="mt-2 h-9 rounded-lg bg-[var(--color-primary)] px-3 text-xs font-bold text-white hover:opacity-90">Копировать</button>
          </div>
        ) : null}
      </Section>

      <Section title="Созданные ссылки" description="Счётчик показывает, сколько людей уже активировали ссылку. Выданный доступ не отзывается закрытием ссылки.">
        {loading ? <RowsSkeleton count={4} /> : safeLinks.length ? (
          <div className="divide-y divide-[var(--color-border)]">
            {safeLinks.map((link) => {
              const exhausted = link.activationsCount >= link.maxActivations;
              const expired = Boolean(link.validUntil && new Date(link.validUntil) <= new Date());
              return (
                <div key={link.id} className="flex flex-col gap-2 py-4 md:flex-row md:items-center md:justify-between">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge tone={link.isActive && !expired ? "success" : exhausted ? "neutral" : "warning"}>
                        {link.isActive && !expired ? "Активна" : expired ? "Истекла" : exhausted ? "Исчерпана" : "Закрыта"}
                      </StatusBadge>
                      <span className="text-sm font-semibold text-[var(--color-foreground)]">{kindLabel(link)}</span>
                      <span className="rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-xs font-bold tabular-nums text-[var(--color-foreground-secondary)]">
                        {link.activationsCount} / {link.maxActivations}
                      </span>
                      {link.note ? <span className="text-xs text-[var(--color-foreground-secondary)]">· {link.note}</span> : null}
                    </div>
                    <p className="mt-1 break-all text-xs text-[var(--color-foreground-secondary)]">
                      gl_{link.token}
                      {link.validUntil ? ` · ссылка до ${formatDate(link.validUntil)}` : ""}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <button type="button" onClick={() => void copyLink(link.token)}
                      className="h-9 rounded-lg border border-[var(--color-border)] px-3 text-xs font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface-2)]">Копировать</button>
                    {link.isActive ? (
                      <button type="button" onClick={() => deactivate(link)}
                        className="h-9 rounded-lg border border-[var(--color-danger)] px-3 text-xs font-semibold text-[var(--color-danger)] hover:bg-[var(--color-danger-soft)]">Закрыть</button>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <EmptyState icon={<CheckCircle2 size={21} />} title="Ссылок пока нет" description="Создайте первую — и отправьте её человеку в личку или в рассылке." />
        )}
      </Section>
    </div>
  );
}

interface LogItem {
  id: number;
  timestamp: string;
  iso_time: string;
  level: string;
  logger: string;
  message: string;
  exc_text?: string | null;
}

function LogsSection() {
  const [logs, setLogs] = useState<LogItem[]>([]);
  const [connectionStatus, setConnectionStatus] = useState<"connected" | "connecting" | "disconnected">("connecting");
  const [levelFilter, setLevelFilter] = useState<"ALL" | "INFO" | "WARNING" | "ERROR">("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [autoScroll, setAutoScroll] = useState(true);
  const [copied, setCopied] = useState(false);
  const [isClearing, setIsClearing] = useState(false);
  const [expandedTraceId, setExpandedTraceId] = useState<number | null>(null);
  const logContainerRef = useRef<HTMLDivElement>(null);
  const [reconnectCount, setReconnectCount] = useState(0);

  useEffect(() => {
    let isCancelled = false;
    const abortController = new AbortController();

    async function startStream() {
      setConnectionStatus("connecting");
      try {
        const initData = getInitData();
        const response = await fetch("/api/admin/logs/stream", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Telegram-Init-Data": initData,
          },
          body: JSON.stringify({ init_data: initData }),
          signal: abortController.signal,
        });

        if (!response.ok || !response.body) {
          throw new Error(`HTTP ${response.status}`);
        }

        if (isCancelled) return;
        setConnectionStatus("connected");

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (!abortController.signal.aborted) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split(/\r?\n\r?\n/);
          buffer = parts.pop() ?? "";

          for (const block of parts) {
            if (!block.trim()) continue;
            let eventType = "message";
            const dataLines: string[] = [];

            for (const line of block.split(/\r?\n/)) {
              if (line.startsWith(":")) continue;
              if (line.startsWith("event:")) {
                eventType = line.slice(6).trim();
              } else if (line.startsWith("data:")) {
                dataLines.push(line.slice(5).trim());
              }
            }

            if (dataLines.length > 0) {
              const rawData = dataLines.join("\n");
              try {
                const parsed = JSON.parse(rawData);
                if (eventType === "initial" && Array.isArray(parsed)) {
                  setLogs(parsed.slice(-100));
                } else if (eventType === "log" && parsed && typeof parsed === "object") {
                  setLogs((prev) => [...prev.slice(-99), parsed as LogItem]);
                }
              } catch {
                // ignore
              }
            }
          }
        }
      } catch {
        if (!isCancelled) {
          setConnectionStatus("disconnected");
        }
      }
    }

    void startStream();

    return () => {
      isCancelled = true;
      abortController.abort();
    };
  }, [reconnectCount]);

  useEffect(() => {
    if (autoScroll && logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight;
    }
  }, [logs, autoScroll]);

  const filteredLogs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return logs.filter((item) => {
      if (levelFilter !== "ALL" && item.level.toUpperCase() !== levelFilter) {
        return false;
      }
      if (q) {
        const matchesMsg = item.message.toLowerCase().includes(q);
        const matchesLogger = item.logger.toLowerCase().includes(q);
        const matchesExc = item.exc_text?.toLowerCase().includes(q) ?? false;
        if (!matchesMsg && !matchesLogger && !matchesExc) return false;
      }
      return true;
    });
  }, [logs, levelFilter, searchQuery]);

  const stats = useMemo(() => {
    let info = 0;
    let warn = 0;
    let err = 0;
    for (const l of logs) {
      const lev = l.level.toUpperCase();
      if (lev === "INFO") info++;
      else if (lev === "WARNING" || lev === "WARN") warn++;
      else if (lev === "ERROR" || lev === "CRITICAL") err++;
    }
    return { info, warn, err, total: logs.length };
  }, [logs]);

  const handleCopy = useCallback(() => {
    const text = filteredLogs
      .map(
        (l) =>
          `[${l.timestamp}] [${l.level}] [${l.logger}] ${l.message}${l.exc_text ? `\n${l.exc_text}` : ""}`
      )
      .join("\n");
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }, [filteredLogs]);

  const handleClear = useCallback(async () => {
    setIsClearing(true);
    try {
      await apiService.clearAdminLogs();
      setLogs([]);
    } catch {
      // ignore
    } finally {
      setIsClearing(false);
    }
  }, []);

  return (
    <div className="space-y-4">
      {/* Верхняя карточка с настройками и фильтрами */}
      <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 md:p-6 shadow-[var(--shadow-card)]">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div>
            <div className="flex items-center gap-2.5">
              <h2 className="text-base font-bold tracking-[-0.01em] text-[var(--color-foreground)] flex items-center gap-2">
                <Terminal size={18} className="text-[var(--color-primary)]" />
                Логи сервера в прямом эфире
              </h2>
              <span className="rounded-full bg-[var(--color-surface-2)] px-2 py-0.5 text-xs font-bold tabular-nums text-[var(--color-foreground-secondary)]">
                {logs.length} / 100
              </span>
            </div>
            <p className="mt-1 text-sm text-[var(--color-foreground-secondary)]">
              Стриминг запросов, вебхуков, оплат и ошибок в реальном времени (буфер до 100 записей).
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {/* Индикатор статуса соединения */}
            <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 text-xs font-medium text-[var(--color-foreground)]">
              <span className="relative flex h-2 w-2">
                {connectionStatus === "connected" && (
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
                )}
                <span
                  className={`relative inline-flex rounded-full h-2 w-2 ${
                    connectionStatus === "connected"
                      ? "bg-emerald-500"
                      : connectionStatus === "connecting"
                      ? "bg-amber-500 animate-pulse"
                      : "bg-rose-500"
                  }`}
                />
              </span>
              <span>
                {connectionStatus === "connected"
                  ? "Прямой эфир"
                  : connectionStatus === "connecting"
                  ? "Подключение..."
                  : "Отключено"}
              </span>
            </div>

            {connectionStatus === "disconnected" && (
              <button
                type="button"
                onClick={() => setReconnectCount((c) => c + 1)}
                className="h-8 rounded-lg border border-[var(--color-border)] px-2.5 text-xs font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface-2)] transition-colors"
              >
                Подключить
              </button>
            )}

            <button
              type="button"
              onClick={handleCopy}
              disabled={filteredLogs.length === 0}
              className="h-8 flex items-center gap-1.5 rounded-lg border border-[var(--color-border)] px-2.5 text-xs font-semibold text-[var(--color-foreground)] hover:bg-[var(--color-surface-2)] disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
              title="Скопировать логи"
            >
              {copied ? <Check size={14} className="text-emerald-500" /> : <Copy size={14} />}
              <span>{copied ? "Скопировано" : "Копировать"}</span>
            </button>

            <button
              type="button"
              onClick={() => setAutoScroll((v) => !v)}
              className={`h-8 flex items-center gap-1.5 rounded-lg border px-2.5 text-xs font-semibold transition-colors ${
                autoScroll
                  ? "border-[var(--color-primary)] bg-[var(--color-primary-soft)] text-[var(--color-primary)]"
                  : "border-[var(--color-border)] text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)]"
              }`}
              title="Автоскролл к новым сообщениям"
            >
              <ArrowDown size={14} />
              <span>Автоскролл</span>
            </button>

            <button
              type="button"
              onClick={handleClear}
              disabled={logs.length === 0 || isClearing}
              className="h-8 flex items-center gap-1.5 rounded-lg border border-[var(--color-danger)] text-[var(--color-danger)] px-2.5 text-xs font-semibold hover:bg-[var(--color-danger-soft)] disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
              title="Очистить лог"
            >
              <Trash2 size={14} />
              <span>{isClearing ? "Очистка…" : "Очистить"}</span>
            </button>
          </div>
        </div>

        {/* Панель фильтрации */}
        <div className="mt-4 flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between pt-3 border-t border-[var(--color-border)]">
          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              onClick={() => setLevelFilter("ALL")}
              className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition-colors ${
                levelFilter === "ALL"
                  ? "bg-[var(--color-foreground)] text-[var(--color-background)]"
                  : "bg-[var(--color-surface-2)] text-[var(--color-foreground-secondary)] hover:text-[var(--color-foreground)]"
              }`}
            >
              Все ({stats.total})
            </button>
            <button
              type="button"
              onClick={() => setLevelFilter("INFO")}
              className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition-colors ${
                levelFilter === "INFO"
                  ? "bg-sky-500 text-white"
                  : "bg-sky-500/10 text-sky-600 dark:text-sky-400 hover:bg-sky-500/20"
              }`}
            >
              INFO ({stats.info})
            </button>
            <button
              type="button"
              onClick={() => setLevelFilter("WARNING")}
              className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition-colors ${
                levelFilter === "WARNING"
                  ? "bg-amber-500 text-white"
                  : "bg-amber-500/10 text-amber-600 dark:text-amber-400 hover:bg-amber-500/20"
              }`}
            >
              WARNING ({stats.warn})
            </button>
            <button
              type="button"
              onClick={() => setLevelFilter("ERROR")}
              className={`px-2.5 py-1 rounded-lg text-xs font-semibold transition-colors ${
                levelFilter === "ERROR"
                  ? "bg-rose-500 text-white"
                  : "bg-rose-500/10 text-rose-600 dark:text-rose-400 hover:bg-rose-500/20"
              }`}
            >
              ERROR ({stats.err})
            </button>
          </div>

          <div className="w-full sm:w-64">
            <SearchInput
              value={searchQuery}
              onChange={setSearchQuery}
              placeholder="Фильтр по тексту..."
            />
          </div>
        </div>
      </section>

      {/* Окно терминала логов */}
      <section className="rounded-2xl border border-slate-800 bg-slate-950 p-3 sm:p-4 shadow-2xl font-mono text-xs select-text">
        <div
          ref={logContainerRef}
          className="max-h-[580px] overflow-y-auto space-y-1.5 pr-1 divide-y divide-slate-800/60"
        >
          {filteredLogs.length > 0 ? (
            filteredLogs.map((log) => {
              const level = log.level.toUpperCase();
              const isError = level === "ERROR" || level === "CRITICAL";
              const isWarn = level === "WARNING" || level === "WARN";
              const isInfo = level === "INFO";
              const isExpanded = expandedTraceId === log.id;

              return (
                <div key={log.id} className="pt-1.5 first:pt-0 leading-relaxed font-mono">
                  <div className="flex items-start gap-2 text-[11px] sm:text-xs">
                    {/* Время */}
                    <span className="text-slate-500 shrink-0 select-none">
                      {log.timestamp}
                    </span>

                    {/* Уровень лога */}
                    <span
                      className={`px-1.5 py-0.2 rounded text-[10px] font-bold uppercase tracking-wider shrink-0 select-none ${
                        isError
                          ? "bg-rose-500/20 text-rose-400 border border-rose-500/30"
                          : isWarn
                          ? "bg-amber-500/20 text-amber-400 border border-amber-500/30"
                          : isInfo
                          ? "bg-sky-500/20 text-sky-400 border border-sky-500/30"
                          : "bg-slate-800 text-slate-400 border border-slate-700"
                      }`}
                    >
                      {log.level}
                    </span>

                    {/* Имя логгера */}
                    <span className="text-slate-400 shrink-0 hidden sm:inline select-none">
                      [{log.logger}]
                    </span>

                    {/* Содержимое сообщения */}
                    <div className="min-w-0 flex-1 break-words">
                      <span
                        className={
                          isError
                            ? "text-rose-200 font-medium"
                            : isWarn
                            ? "text-amber-200"
                            : "text-slate-200"
                        }
                      >
                        {log.message}
                      </span>

                      {/* Трейсбек если есть */}
                      {log.exc_text && (
                        <div className="mt-1">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedTraceId((curr) => (curr === log.id ? null : log.id))
                            }
                            className="text-[10px] text-rose-400 hover:text-rose-300 underline underline-offset-2 flex items-center gap-1 cursor-pointer"
                          >
                            <span>{isExpanded ? "Скрыть стек вызовов" : "Показать стек вызовов"}</span>
                          </button>
                          {isExpanded && (
                            <pre className="mt-1.5 p-2.5 rounded-lg bg-rose-950/40 border border-rose-800/40 text-[10px] text-rose-300 overflow-x-auto whitespace-pre leading-normal">
                              {log.exc_text}
                            </pre>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              );
            })
          ) : (
            <div className="py-16 text-center text-slate-500 flex flex-col items-center justify-center gap-2">
              <Terminal size={24} className="opacity-40" />
              <p className="text-xs">
                {logs.length === 0
                  ? "Логи ещё не поступали. События сервера появятся здесь в прямом эфире."
                  : "Нет записей, соответствующих выбранным фильтрам."}
              </p>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

function SystemSection({ entries, systemStatus, loading }: { entries: AdminAuditEntry[]; systemStatus: AdminSystemStatus | null; loading: boolean }) {
  const jobLabel: Record<string, string> = { "bot-reminders": "Дожимы", "pro-renewals": "Продление подписок", "client-payment-fulfillment": "Выдача после оплаты" };
  return <div className="grid gap-6 2xl:grid-cols-[minmax(360px,0.8fr)_minmax(0,1.4fr)]"><Section title="Состояние системы" description="Состояние планировщика относится к текущему процессу приложения и не заменяет внешний мониторинг.">{loading ? <RowsSkeleton count={3} /> : systemStatus ? <div className="space-y-3"><SystemRow label="Планировщик" value={systemStatus.running ? "Запущен" : "Не запущен"} tone={systemStatus.running ? "success" : "danger"} />{systemStatus.jobs.map((job) => <SystemRow key={job.id} label={jobLabel[job.id] ?? job.id} value={job.last_error ? `Ошибка: ${job.last_error}` : job.last_finished_at ? `Последний запуск: ${formatDate(job.last_finished_at)}` : job.next_run_at ? `Первый запуск: ${formatDate(job.next_run_at)}` : "Нет данных о запуске"} tone={job.last_error ? "danger" : "neutral"} />)}</div> : <EmptyState icon={<AlertTriangle size={21} />} title="Статус процесса недоступен" description="Нажмите «Обновить», чтобы повторить запрос." />}</Section><Section title="Журнал действий" description="Изменения доступа, статусов и повторные операции записываются здесь.">{loading ? <RowsSkeleton count={4} /> : entries.length ? <ol className="max-h-[420px] divide-y divide-[var(--color-border)] overflow-y-auto pr-2 md:max-h-[560px]">{entries.map((entry) => <li key={entry.id} className="py-4 first:pt-0"><p className="font-semibold text-[var(--color-foreground)]">{auditActionLabel[entry.action] ?? entry.action}</p>{auditSummary(entry) ? <p className="mt-1 text-xs text-[var(--color-foreground-secondary)]">{auditSummary(entry)}</p> : null}<p className="mt-1 text-xs text-[var(--color-foreground-secondary)]">Администратор {entry.actor_telegram_id} · {entry.target_type}{entry.target_id ? ` №${entry.target_id}` : ""} · {formatDate(entry.created_at)}</p></li>)}</ol> : <EmptyState icon={<ClipboardList size={21} />} title="Журнал пока пуст" description="Он начнёт заполняться, когда будут добавлены административные действия." />}</Section></div>;
}

function OperationRow({ operation, expanded = false, onRetry, busy = false }: { operation: AdminOperation; expanded?: boolean; onRetry: (operation: AdminOperation) => void; busy?: boolean }) {
  const issue = operation.fulfillment_status !== "succeeded" ? "Выдача доступа" : "Уведомление владельца";
  const error = operation.fulfillment_status !== "succeeded" ? operation.fulfillment_error : operation.owner_notification_error;
  return <article className="flex flex-col gap-3 py-4 first:pt-0 md:flex-row md:items-center md:justify-between"><div className="min-w-0"><p className="font-semibold text-[var(--color-foreground)]">{operation.bot_name}</p><p className="mt-1 text-xs text-[var(--color-foreground-secondary)]">{issue} · {operation.provider} · {formatAmount(operation.amount, operation.currency)}</p>{expanded && error ? <p className="mt-2 break-words text-xs leading-5 text-[var(--color-danger)]">{error}</p> : null}</div><div className="flex items-center gap-2"><StatusBadge tone="warning">Требует проверки</StatusBadge><button type="button" onClick={() => onRetry(operation)} disabled={busy} className="h-9 rounded-lg border border-[var(--color-border)] px-3 text-xs font-semibold text-[var(--color-foreground)] transition-colors hover:bg-[var(--color-surface-2)] disabled:cursor-wait disabled:opacity-60">{busy ? "Повторяем…" : "Повторить"}</button></div></article>;
}

function SearchInput({ value, onChange, placeholder }: { value: string; onChange: (value: string) => void; placeholder: string }) {
  return (
    <label className="relative block flex-1">
      <span className="sr-only">Поиск</span>
      <Search size={17} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-foreground-tertiary)]" aria-hidden="true" />
      <input
        value={value}
        onChange={(event) => onChange(event.target.value)}
        type="search"
        placeholder={placeholder}
        className="h-11 w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] py-0 pl-10 pr-3 text-sm text-[var(--color-foreground)] outline-none transition-all placeholder:text-[var(--color-foreground-tertiary)] focus:border-[var(--color-primary)] focus:bg-[var(--color-surface)] focus:ring-2 focus:ring-[var(--color-primary-soft)]"
      />
    </label>
  );
}

function Section({ title, description, headerAction, children }: { title: string; description: string; headerAction?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 md:p-6 shadow-[var(--shadow-card)]">
      <header className="mb-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-bold tracking-[-0.01em] text-[var(--color-foreground)]">{title}</h2>
          {headerAction}
        </div>
        <p className="mt-1 max-w-2xl text-sm leading-6 text-[var(--color-foreground-secondary)]">{description}</p>
      </header>
      {children}
    </section>
  );
}

function StatusBadge({ tone, children }: { tone: "success" | "warning" | "danger" | "neutral"; children: ReactNode }) {
  const styles = { success: "bg-[var(--color-success-soft)] text-[var(--color-success)]", warning: "bg-[var(--color-warning-soft)] text-[var(--color-warning)]", danger: "bg-[var(--color-danger-soft)] text-[var(--color-danger)]", neutral: "bg-[var(--color-surface-2)] text-[var(--color-foreground-secondary)]" };
  return <span className={`inline-flex w-fit whitespace-nowrap items-center rounded-lg px-2.5 py-1 text-xs font-semibold ${styles[tone]}`}>{children}</span>;
}

function SystemRow({ label, value, tone }: { label: string; value: string; tone: "success" | "neutral" | "danger" }) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-4 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)]/60 p-4">
      <div className="min-w-0">
        <p className="text-sm font-semibold text-[var(--color-foreground)]">{label}</p>
        <p className="mt-1 break-words text-xs leading-5 text-[var(--color-foreground-secondary)]">{value}</p>
      </div>
      <StatusBadge tone={tone}>{tone === "success" ? "Активен" : tone === "danger" ? "Ошибка" : "Ожидает"}</StatusBadge>
    </div>
  );
}

function EmptyState({ icon, title, description }: { icon: ReactNode; title: string; description: string }) { return <div className="flex min-h-40 flex-col items-center justify-center px-4 py-8 text-center"><div className="mb-3 text-[var(--color-foreground-tertiary)]">{icon}</div><h3 className="text-sm font-bold text-[var(--color-foreground)]">{title}</h3><p className="mt-1 max-w-sm text-xs leading-5 text-[var(--color-foreground-secondary)]">{description}</p></div>; }

function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) { return <div className="rounded-2xl border border-[var(--color-danger)] bg-[var(--color-danger-soft)] p-5"><h2 className="font-bold text-[var(--color-foreground)]">Не удалось загрузить данные</h2><p className="mt-1 text-sm leading-6 text-[var(--color-foreground-secondary)]">{message}</p><button type="button" onClick={() => void onRetry()} className="mt-4 h-10 rounded-xl bg-[var(--color-foreground)] px-4 text-sm font-semibold text-[var(--color-background)]">Повторить</button></div>; }

function RowsSkeleton({ count }: { count: number }) { return <div className="space-y-3" aria-busy="true" aria-label="Загрузка данных">{Array.from({ length: count }, (_, index) => <div key={index} className="h-16 animate-pulse rounded-xl bg-[var(--color-surface-2)]" />)}</div>; }
