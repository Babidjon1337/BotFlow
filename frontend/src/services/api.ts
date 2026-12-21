import type { BotPlatform, BotRevenueDay, FunnelNode, TariffItem, TariffMetrics } from "../types";
import type { ApiBot } from "./botMapper";

export type SubscriptionStatus = "none" | "active" | "expired";

export interface MaxConnectionResult {
  connected: boolean;
  botId: number;
  maxBotId: string | null;
  username?: string | null;
  botUrl?: string | null;
}

type AdminCredentialUpdate =
  | { token: string }
  | { paymentProvider: "yookassa" | "robokassa" | "prodamus"; paymentCreds: Record<string, string> };

export interface BillingState {
  cards?: { id: string; title: string; primary: boolean }[];
  payments?: { id: string; name: string; amount: number; status: string; renewal: boolean; date: string; url?: string | null; botId: number | null }[];
  telegram_id: number;
  subscription_status: SubscriptionStatus;
  subscription_until: string | null;
  slots_bought: number;
  subscription_auto_renew: boolean;
  subscription_retry_count: number;
  billing_enabled: boolean;
  is_admin: boolean;
  email: string | null;
  email_receipts_enabled: boolean;
  email_billing_notifications_enabled: boolean;
  has_saved_payment_method: boolean;
  payment_method_title: string | null;
}

export interface BillingProduct {
  id: "basic" | "pro";
  name: string;
  price: number;
  period: "lifetime" | "month";
}

export interface GatewayConnection {
  id: string;
  provider: 'yookassa' | 'robokassa' | 'prodamus';
  displayName: string;
  status: string;
  verifiedAt: string | null;
  createdAt: string;
}

export type AudienceFilter = "all" | "paid" | "unpaid";

export interface AudienceSummary {
  all: number;
  paid: number;
  unpaid: number;
}

export interface PurchasedTariffSummary {
  paymentId: string;
  tariffId: string;
  name: string;
  amount: number;
  paymentType: 'one_time' | 'subscription' | 'recurring';
  billingPeriod?: string;
  paidAt?: string;
}

export interface AudienceLead {
  id: number;
  telegramId: number;
  username: string | null;
  firstName: string | null;
  currentStep: string;
  hasPurchased: boolean;
  purchasedTariffs?: PurchasedTariffSummary[];
  totalPaid?: number;
  createdAt: string | null;
}

export interface LeadPaymentGrant {
  id: string;
  chatId: string;
  status: string;
  inviteLink: string;
  expiresAt?: string | null;
}

export interface LeadPaymentDetail {
  id: string;
  tariffId: string;
  name: string;
  amount: number;
  currency: string;
  provider: string;
  status: 'pending' | 'succeeded' | 'refunded' | 'cancelled';
  paidAt?: string | null;
  createdAt?: string | null;
  paymentType: 'one_time' | 'subscription' | 'recurring';
  billingPeriod?: string;
  autoRenew?: boolean;
  subscriptionStatus?: string | null;
  canResumeAutoRenew?: boolean;
  hiddenFromPurchaseHistory?: boolean;
  canHidePurchase?: boolean;
  deliverables?: Array<{
    id: string;
    type: 'channel' | 'group' | 'file' | 'link';
    title: string;
    url?: string;
  }>;
  grants?: LeadPaymentGrant[];
}

export interface LeadDetailResponse {
  lead: AudienceLead;
  payments: LeadPaymentDetail[];
}

export type BroadcastStatus =
  | "draft"
  | "queued"
  | "scheduled"
  | "sending"
  | "sent"
  | "failed"
  | "cancelled";

export type BroadcastButton =
  | { type: "consult"; text: string; url: string }
  | { type: "tariffs"; tariffIds: string[] };

export interface Broadcast {
  id: string;
  status: BroadcastStatus;
  audience: AudienceFilter;
  text: string;
  platform: string;
  totalRecipients: number;
  sentCount: number;
  failedCount: number;
  scheduledAt: string | null;
  createdAt: string | null;
  completedAt: string | null;
  lastError: string | null;
  button?: BroadcastButton | null;
}

export interface AdminOverview {
  users_total: number;
  bots_total: number;
  bots_active: number;
  saas_payments_succeeded: number;
  saas_revenue: number;
  operations_requiring_attention: number;
}

export interface AdminUser {
  id: number;
  telegram_id: number;
  username: string | null;
  bots_count: number;
  lifetime_slots: number;
  subscription_ends_at: string | null;
  subscription_auto_renew: boolean;
  subscription_retry_count: number;
  is_disabled: boolean;
  is_platform_admin?: boolean;
  created_at: string | null;
  is_vip?: boolean;
  is_vip_permanent?: boolean;
  vip_type?: "none" | "period" | "permanent";
  vip_ends_at?: string | null;
  free_slots_total?: number;
  free_slots_used?: number;
  free_slots_available?: number;
}

export interface AdminUserDetail {
  user: AdminUser;
  bots: AdminBot[];
}

export interface AdminBotSubscription {
  status: "active" | "inactive" | "expiring";
  ends_at: string | null;
  auto_renew: boolean;
  amount_rub: number | null;
  is_lifetime: boolean;
}

export interface AdminBot {
  id: number;
  owner_id: number;
  owner_telegram_id: number;
  display_name: string;
  platform?: BotPlatform;
  username: string | null;
  tg_bot_id: number | null;
  status: "draft" | "active" | "archived";
  users_count: number;
  is_token_locked: boolean;
  has_lifetime_license: boolean;
  funnel_complete: boolean;
  media_sync_done: boolean;
  payment_provider: string | null;
  has_payment_credentials: boolean;
  created_at: string | null;
  subscription?: AdminBotSubscription | null;
}

export type AdminBotAction = "start" | "stop" | "reinstall_webhook";

export interface AdminBotActionResult {
  status: string;
  message: string;
  botStatus: AdminBot["status"];
  webhookUrl?: string | null;
}

export interface AdminSaasPayment {
  id: string;
  user_id: number;
  user_telegram_id: number;
  product: "license" | "pro_initial" | "pro_renewal";
  amount: number;
  currency: string;
  status: "pending" | "succeeded" | "failed";
  attempt: number;
  paid_at: string | null;
  created_at: string | null;
}

export interface AdminOperation {
  payment_id: string;
  bot_id: number;
  bot_name: string;
  lead_id: number;
  provider: string;
  amount: number;
  currency: string;
  paid_at: string | null;
  fulfillment_status: string;
  fulfillment_attempts: number;
  fulfillment_error: string | null;
  owner_notification_status: string;
  owner_notification_attempts: number;
  owner_notification_error: string | null;
}

export interface AdminAuditEntry {
  id: string;
  actor_telegram_id: number;
  action: string;
  target_type: string;
  target_id: string | null;
  details: Record<string, unknown>;
  created_at: string | null;
}

export interface AdminSystemStatus {
  running: boolean;
  jobs: Array<{
    id: string;
    next_run_at: string | null;
    last_finished_at: string | null;
    last_error: string | null;
  }>;
}

export interface AccessLink {
  id: string;
  token: string;
  note: string | null;
  kind: "vip" | "free_bots" | "period" | "permanent" | "one_bot";
  days: number | null;
  expiresAt: string | null;
  maxActivations: number;
  activationsCount: number;
  validUntil: string | null;
  freeBotsCount?: number;
  isPermanent?: boolean;
  isActive: boolean;
  activatedBy: number | null;
  activatedAt: string | null;
  createdAt: string;
}

export const BASE_URL = import.meta.env.VITE_API_URL || "";

export function getInitData(): string {
  // @ts-expect-error Telegram injects WebApp into the browser window.
  return window.Telegram?.WebApp?.initData || "";
}

async function fetchApi<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Telegram-Init-Data": getInitData(),
    ...(options.headers as Record<string, string>),
  };

  if (options.body && options.body instanceof FormData) {
    delete headers["Content-Type"];
  }

  const response = await fetch(`${BASE_URL}${endpoint}`, {
    ...options,
    headers,
  });
  const responseBody = await response.text();
  const contentType = response.headers.get("content-type") || "";
  const isJson = contentType.includes("application/json");

  const getErrorDetail = (): string | null => {
    if (!isJson || !responseBody) return null;

    try {
      const payload: unknown = JSON.parse(responseBody);
      if (payload && typeof payload === "object") {
        const obj = payload as Record<string, unknown>;
        if (typeof obj.message === "string" && obj.message.trim()) {
          return obj.message.trim();
        }
        if (typeof obj.detail === "string" && obj.detail.trim()) {
          return obj.detail.trim();
        }
        if (obj.detail && typeof obj.detail === "object") {
          const det = obj.detail as Record<string, unknown>;
          if (typeof det.message === "string" && det.message.trim()) {
            return det.message.trim();
          }
          if (typeof det.detail === "string" && det.detail.trim()) {
            return det.detail.trim();
          }
        }
      }
    } catch {
      // The response is marked as JSON but is malformed.
    }

    return null;
  };

  if (!response.ok) {
    throw new Error(
      getErrorDetail() || `Ошибка сервера (${response.status}). Повторите попытку.`
    );
  }

  if (!isJson) {
    console.error("API returned a non-JSON response", {
      endpoint,
      status: response.status,
      contentType,
    });
    throw new Error(
      "Сервер вернул неожиданный ответ вместо данных. Обновите Mini App и повторите сохранение."
    );
  }

  try {
    return JSON.parse(responseBody) as T;
  } catch {
    console.error("API returned malformed JSON", { endpoint, status: response.status });
    throw new Error(
      "Сервер вернул некорректные данные. Обновите Mini App и повторите попытку."
    );
  }
}

export const apiService = {
  async getAdminOverview() {
    return fetchApi<AdminOverview>("/api/admin/overview");
  },

  async getAdminUsers(query?: string, page: number = 1, limit: number = 25) {
    const params = new URLSearchParams({ page: String(page), limit: String(limit) });
    if (query?.trim()) params.set("query", query.trim());
    return fetchApi<{ users: AdminUser[]; total: number; page: number; limit: number }>(
      `/api/admin/users?${params.toString()}`
    );
  },

  async getAdminUserDetail(userId: number) {
    return fetchApi<AdminUserDetail>(`/api/admin/users/${userId}`);
  },

  async setAdminUserAccess(
    userId: number,
    data: { disabled: boolean; stopActiveBots: boolean },
  ) {
    return fetchApi<{ user_id: number; is_disabled: boolean; stopped_active_bots: number; changed: boolean }>(
      `/api/admin/users/${userId}/access`,
      { method: "POST", body: JSON.stringify(data) },
    );
  },

  async changeAdminLifetimeLicenses(
    userId: number,
    data: { direction: "grant" | "revoke"; quantity: number },
  ) {
    return fetchApi<{ user_id: number; lifetime_slots: number; used_lifetime_licenses: number }>(
      `/api/admin/users/${userId}/lifetime-licenses`,
      { method: "POST", body: JSON.stringify(data) },
    );
  },

  async extendAdminUserPro(userId: number, days: number) {
    return fetchApi<{ user_id: number; subscription_ends_at: string }>(
      `/api/admin/users/${userId}/pro`,
      { method: "POST", body: JSON.stringify({ days }) },
    );
  },

  async disableAdminUserAutoRenew(userId: number) {
    return fetchApi<{ user_id: number; subscription_auto_renew: boolean; changed: boolean }>(
      `/api/admin/users/${userId}/cancel-auto-renew`,
      { method: "POST" },
    );
  },

  async grantAdminUserBotPeriod(
    userId: number,
    payload: { botId?: number; days?: number; isLifetime?: boolean } = {}
  ) {
    return fetchApi<{ status: string; message: string; subscription?: AdminBotSubscription }>(
      `/api/admin/users/${userId}/grant-bot-subscription`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  async grantAdminBotSubscription(
    botId: number,
    payload: { days?: number; isLifetime?: boolean } = {}
  ) {
    return fetchApi<{ status: string; message: string; subscription?: AdminBotSubscription }>(
      `/api/admin/bots/${botId}/subscription`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  async revokeAdminBotSubscription(botId: number) {
    return fetchApi<{ status: string; message: string }>(
      `/api/admin/bots/${botId}/subscription`,
      { method: "DELETE" },
    );
  },

  async createAdminOwnerBot(ownerId: number, data: { displayName: string; platform: BotPlatform }) {
    return fetchApi<AdminBot>(`/api/admin/users/${ownerId}/bots`, {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async deleteAdminOwnerBot(ownerId: number, botId: number) {
    return fetchApi<{ status: string; botId: number; message: string }>(
      `/api/admin/users/${ownerId}/bots/${botId}/delete`,
      { method: "POST", body: JSON.stringify({ confirmBotId: botId }) },
    );
  },

  async getAdminBots(filters: { query?: string; status?: AdminBot["status"]; page?: number; limit?: number } = {}) {
    const params = new URLSearchParams({ page: String(filters.page ?? 1), limit: String(filters.limit ?? 25) });
    if (filters.query?.trim()) params.set("query", filters.query.trim());
    if (filters.status) params.set("status", filters.status);
    return fetchApi<{ bots: AdminBot[]; total: number; page: number; limit: number }>(
      `/api/admin/bots?${params.toString()}`
    );
  },

  async runAdminBotAction(botId: number, action: AdminBotAction) {
    return fetchApi<AdminBotActionResult>(`/api/admin/bots/${botId}/action`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
  },

  async getAdminBotReadiness(botId: number) {
    return fetchApi<{ isReady: boolean; reasons: string[]; summary?: string }>(
      `/api/admin/bots/${botId}/readiness`,
    );
  },

  async archiveAdminBotLeads(botId: number) {
    return fetchApi<{ status: "ok"; archivedCount: number; archivedBroadcasts: number }>(
      `/api/admin/bots/${botId}/archive-leads`,
      { method: "POST" },
    );
  },

  async getAdminPayments(status?: AdminSaasPayment["status"], page: number = 1, limit: number = 25) {
    const params = new URLSearchParams({ page: String(page), limit: String(limit) });
    if (status) params.set("status", status);
    return fetchApi<{ payments: AdminSaasPayment[]; total: number; page: number; limit: number }>(
      `/api/admin/payments?${params.toString()}`
    );
  },

  async getAdminOperations(page: number = 1, limit: number = 25) {
    return fetchApi<{ operations: AdminOperation[]; total: number; page: number; limit: number }>(
      `/api/admin/operations?page=${page}&limit=${limit}`
    );
  },

  async retryAdminOperation(paymentId: string) {
    return fetchApi<{
      status: "ok";
      fulfillment_requeued: boolean;
      owner_notification_requeued: boolean;
      access_delivered: boolean;
      owner_notified: boolean;
    }>(`/api/admin/operations/${paymentId}/retry`, { method: "POST" });
  },

  async getAdminAuditLog(page: number = 1, limit: number = 25) {
    return fetchApi<{ entries: AdminAuditEntry[]; total: number; page: number; limit: number }>(
      `/api/admin/audit-log?page=${page}&limit=${limit}`
    );
  },

  async getAdminSystemStatus() {
    return fetchApi<AdminSystemStatus>("/api/admin/system");
  },

  async clearAdminLogs() {
    return fetchApi<{ status: string; message: string }>("/api/admin/logs", {
      method: "DELETE",
    });
  },

  async listAccessLinks() {
    return fetchApi<{ links: AccessLink[] }>("/api/admin/access-links");
  },

  async createAccessLink(body: {
    kind: "vip" | "free_bots" | "period" | "permanent" | "one_bot";
    days?: number;
    expiresAt?: string;
    note?: string;
    maxActivations?: number;
    validUntil?: string;
    freeBotsCount?: number;
    isPermanent?: boolean;
  }) {
    return fetchApi<AccessLink>("/api/admin/access-links", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  async deactivateAccessLink(linkId: string) {
    return fetchApi<{ status: string }>(
      `/api/admin/access-links/${linkId}/deactivate`,
      { method: "POST", body: JSON.stringify({}) }
    );
  },

  async changeUserVip(userId: number, body: { action: "grant" | "revoke"; days?: number; isPermanent?: boolean }) {
    return fetchApi<{ user_id: number; is_vip: boolean; is_vip_permanent: boolean; message: string }>(
      `/api/admin/users/${userId}/vip`,
      { method: "POST", body: JSON.stringify(body) }
    );
  },

  async changeUserFreeSlots(userId: number, body: { direction: "grant" | "revoke"; quantity: number }) {
    return fetchApi<{ user_id: number; lifetime_slots: number; used_lifetime_licenses: number }>(
      `/api/admin/users/${userId}/lifetime-licenses`,
      { method: "POST", body: JSON.stringify(body) }
    );
  },

  async revokeBotSubscription(botId: number) {
    return fetchApi<{ status: string; message: string }>(
      `/api/admin/bots/${botId}/subscription`,
      { method: "DELETE" }
    );
  },

  async updateNotificationSettings(data: {
    email?: string;
    emailReceiptsEnabled: boolean;
    emailBillingNotificationsEnabled: boolean;
  }) {
    return fetchApi<BillingState>("/api/profile/notification-settings", {
      method: "PUT",
      body: JSON.stringify(data),
    });
  },
  async auth(initData?: string) {
    return fetchApi<{
      status: string;
      user: BillingState;
      bots: ApiBot[];
    }>("/api/auth", {
      method: "POST",
      body: JSON.stringify({ init_data: initData || getInitData() }),
    });
  },

  async getBots() {
    return fetchApi<{ bots: ApiBot[] }>("/api/bots");
  },

  async getGatewayConnections() {
    return fetchApi<{ connections: GatewayConnection[] }>("/api/gateway-connections");
  },

  async createGatewayConnection(data: { provider: GatewayConnection['provider']; displayName: string; credentials: Record<string, string> }) {
    return fetchApi<GatewayConnection>("/api/gateway-connections", { method: "POST", body: JSON.stringify(data) });
  },

  async createBot(data: {
    token?: string;
    displayName: string;
    platform?: BotPlatform;
    paymentProvider?: string;
    paymentCreds?: Record<string, unknown>;
    offerUrl?: string;
    offerInstallments?: boolean;
    ownerUserId?: number;
  }) {
    return fetchApi<ApiBot>("/api/bots", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  async getBot(botId: string | number) {
    return fetchApi<ApiBot>(`/api/bots/${botId}`);
  },

  async updateBot(
    botId: string | number,
    data: {
      token?: string;
      displayName?: string;
      paymentProvider?: string;
      paymentCreds?: Record<string, unknown>;
      offerUrl?: string;
      offerInstallments?: boolean;
    }
  ) {
    return fetchApi<ApiBot>(`/api/bots/${botId}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  },

  async connectMax(botId: string | number, token: string) {
    return fetchApi<MaxConnectionResult>(`/api/bots/${botId}/max`, {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  },

  async adminConnectMax(ownerId: number, botId: string, token: string) {
    return fetchApi<MaxConnectionResult>(`/api/admin/users/${ownerId}/bots/${botId}/integrations/max`, {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  },

  async adminUpdateBotCredentials(ownerId: number, botId: string, data: AdminCredentialUpdate) {
    return fetchApi<ApiBot>(`/api/admin/users/${ownerId}/bots/${botId}/integrations`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  },

  async deleteBot(botId: string | number) {
    return fetchApi<{ status: string; message: string }>(`/api/bots/${botId}`, {
      method: "DELETE",
    });
  },

  async resetBotLeads(botId: string | number) {
    return fetchApi<{ status: string; archivedCount: number; archivedBroadcasts: number; revenue7d?: BotRevenueDay[] }>(`/api/bots/${botId}/leads`, {
      method: "DELETE",
    });
  },

  async toggleBot(botId: string | number, action: "start" | "stop") {
    return fetchApi<{
      status: string;
      message: string;
      botStatus: "active" | "draft";
      webhookUrl?: string;
      botUrl?: string;
      warning?: string | null;
    }>(`/api/bots/${botId}/toggle`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
  },

  async getFunnel(botId: string | number) {
    return fetchApi<{
      version: number;
      nodes: FunnelNode[];
      funnelComplete: boolean;
    }>(`/api/bots/${botId}/funnel`);
  },

  async getBotReadiness(botId: string | number) {
    return fetchApi<{ isReady: boolean; reasons: string[]; summary?: string }>(
      `/api/bots/${botId}/readiness`
    );
  },

  async verifyChatDelivery(
    botId: string | number,
    chatId: string,
    accessMode: string
  ) {
    return fetchApi<{ status: string; chatTitle: string; chatType: string }>(
      `/api/bots/${botId}/chat-delivery/verify`,
      { method: "POST", body: JSON.stringify({ chatId, accessMode }) }
    );
  },

  async getConnectedChats(botId: string | number) {
    return fetchApi<{ chats: Array<{ id: string; chatId: string; title: string; chatType: string }> }>(
      `/api/bots/${botId}/connected-chats`
    );
  },

  async deleteConnectedChat(botId: string | number, chatId: string) {
    return fetchApi<{ status: string }>(
      `/api/bots/${botId}/connected-chats/${chatId}`,
      { method: "DELETE" }
    );
  },

  async getBotChartData(botId: string | number, period: 'week' | 'month') {
    return fetchApi<{ points: Array<{ date: string; sales: number; users: number }> }>(
      `/api/bots/${botId}/stats/chart?period=${period}`
    );
  },

  async saveFunnel(
    botId: string | number,
    nodes: FunnelNode[],
    funnelComplete: boolean = true
  ) {
    return fetchApi<{
      status: string;
      message: string;
      funnelComplete: boolean;
      readinessReasons: string[];
      readinessSummary?: string;
      botStatus: "active" | "draft";
      stopped: boolean;
    }>(`/api/bots/${botId}/funnel`, {
      method: "PUT",
      body: JSON.stringify({
        version: 2,
        nodes,
        funnelComplete,
      }),
    });
  },

  async syncMedia(botId: string | number) {
    return fetchApi<{ status: string; mediaSyncDone: boolean }>(
      `/api/bots/${botId}/media-sync`,
      {
        method: "POST",
      }
    );
  },

  async uploadBotMedia(botId: string | number, nodeId: string, file: File) {
    const formData = new FormData();
    formData.append("file", file);
    return fetchApi<{
      id: string;
      nodeId: string;
      mediaType: "photo" | "video" | "document";
      fileId: string;
      mediaAssets?: import("../types").NodeMediaAsset[];
    }>(
      `/api/bots/${botId}/media?node_id=${encodeURIComponent(nodeId)}`,
      { method: "POST", body: formData }
    );
  },

  async uploadOfferFile(botId: string | number, file: File) {
    const formData = new FormData();
    formData.append("file", file);
    return fetchApi<ApiBot>(`/api/bots/${botId}/offer-file`, { method: "POST", body: formData });
  },

  async deleteOfferFile(botId: string | number) {
    return fetchApi<ApiBot>(`/api/bots/${botId}/offer-file`, { method: "DELETE" });
  },

  async getBotMediaPreview(botId: string | number, assetId: string) {
    const response = await fetch(`${BASE_URL}/api/bots/${botId}/media/${assetId}/preview`, {
      headers: { "X-Telegram-Init-Data": getInitData() },
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "Не удалось загрузить предпросмотр файла.");
    }
    const blob = await response.blob();
    const rawHeader = response.headers.get("X-File-Name");
    const rawMediaType = response.headers.get("X-Media-Type");
    if (rawHeader) {
      try {
        (blob as any).fileName = decodeURIComponent(rawHeader);
      } catch {
        (blob as any).fileName = rawHeader;
      }
    }
    if (rawMediaType) {
      (blob as any).mediaType = rawMediaType;
    }
    return blob;
  },

  async createMediaUploadSession(botId: string | number, nodeId: string) {
    return fetchApi<{
      sessionId: string;
      botUsername: string;
      deepLink: string;
      nodeTitle: string;
    }>(`/api/bots/${botId}/media-upload-session`, {
      method: "POST",
      body: JSON.stringify({ node_id: nodeId }),
    });
  },

  async getMediaUploadSession(botId: string | number, sessionId: string) {
    return fetchApi<{
      sessionId: string;
      nodeId: string;
      isCompleted: boolean;
      isCancelled: boolean;
      mediaAssets: Array<{
        mediaFileId: string;
        mediaAssetId: string;
        mediaType: "photo" | "video" | "document";
      }>;
    }>(`/api/bots/${botId}/media-upload-session/${sessionId}`);
  },

  async getLeads(
    botId: string | number,
    search?: string,
    page: number = 1,
    limit: number = 20
  ) {
    const params = new URLSearchParams();
    if (search) params.append("search", search);
    params.append("page", str(page));
    params.append("limit", str(limit));
    return fetchApi<{ leads: Array<Record<string, unknown>>; total: number }>(
      `/api/bots/${botId}/leads?${params.toString()}`
    );
  },

  async getStats(botId: string | number) {
    return fetchApi<{
      views: number;
      clicks: number;
      sales: number;
      paid_users: number;
      conversion: number;
      revenue: number;
      funnel_data: { name: string; value: number }[];
    }>(`/api/bots/${botId}/stats`);
  },

  async sendInvoice(
    botId: string | number,
    leadTelegramId: number,
    tariffIds: string[]
  ) {
    return fetchApi<{ status: string; message: string }>(
      `/api/bots/${botId}/invoices`,
      {
        method: "POST",
        body: JSON.stringify({ leadTelegramId, tariffIds }),
      }
    );
  },

  async getAudienceSummary(botId: string | number) {
    return fetchApi<AudienceSummary>(
      `/api/bots/${botId}/audience/summary`
    );
  },

  async getAudience(
    botId: string | number,
    audience: AudienceFilter,
    page: number = 1,
    limit: number = 20,
    search?: string
  ) {
    const params = new URLSearchParams({
      audience,
      page: String(page),
      limit: String(limit),
    });
    if (search && search.trim()) {
      params.set("search", search.trim());
    }
    return fetchApi<{ leads: AudienceLead[]; total: number }>(
      `/api/bots/${botId}/audience?${params.toString()}`
    );
  },

  async getBroadcasts(botId: string | number) {
    return fetchApi<{ broadcasts: Broadcast[] }>(
      `/api/bots/${botId}/broadcasts`
    );
  },

  async createBroadcast(
    botId: string | number,
    text: string,
    audience: AudienceFilter,
    options: { scheduledAt?: string; mediaAssetIds?: string[]; button?: BroadcastButton } = {}
  ) {
    const { scheduledAt, mediaAssetIds, button } = options;
    const payload: Record<string, unknown> = { text, audience };
    if (scheduledAt) payload.scheduledAt = scheduledAt;
    if (mediaAssetIds?.length) payload.mediaAssetIds = mediaAssetIds;
    if (button) payload.button = button;
    return fetchApi<Broadcast>(`/api/bots/${botId}/broadcasts`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async cancelBroadcast(broadcastId: string) {
    return fetchApi<Broadcast>(`/api/broadcasts/${broadcastId}/cancel`, {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  async getBroadcast(broadcastId: string) {
    return fetchApi<Broadcast>(`/api/broadcasts/${broadcastId}`);
  },

  async retryBroadcast(broadcastId: string) {
    return fetchApi<Broadcast>(`/api/broadcasts/${broadcastId}/retry`, {
      method: "POST",
      body: JSON.stringify({}),
    });
  },

  async createBillingCheckout(
    product: "basic" | "pro",
    email: string,
    botId: string | number,
    offerAccepted: boolean, autoRenew: boolean, confirmedAmountRub: number
  ) {
    return fetchApi<{ paymentId: string; confirmationUrl: string }>(
      "/api/billing/checkout",
      {
        method: "POST",
        body: JSON.stringify({ product, email, botId, offerAccepted, autoRenew, confirmedAmountRub }),
      }
    );
  },

  async getBillingCatalog() {
    return fetchApi<{ products: BillingProduct[] }>("/api/billing/catalog");
  },

  async getBillingStatus() {
    return fetchApi<BillingState>("/api/billing/status");
  },

  async cancelBilling(botId?: string | number) {
    return fetchApi<BillingState>("/api/billing/cancel", {
      method: "POST",
      body: JSON.stringify(botId ? { botId } : {}),
    });
  },

  async setBillingAutoRenew(botId?: string | number, enabled: boolean = true) {
    return fetchApi<BillingState>("/api/billing/auto-renew", {
      method: "POST",
      body: JSON.stringify(botId ? { botId, enabled } : { enabled }),
    });
  },

  async startPaymentMethodSetup(recurringAccepted: boolean) {
    return fetchApi<{ setupId: string; confirmationUrl: string }>("/api/billing/payment-method/setup", {
      method: "POST",
      body: JSON.stringify({ recurringAccepted }),
    });
  },

  async confirmPaymentMethodSetup(setupId: string) {
    return fetchApi<BillingState>("/api/billing/payment-method/confirm", {
      method: "POST",
      body: JSON.stringify({ setupId }),
    });
  },

  async updateCard(cardId: string, primary: boolean) {
    return fetchApi<BillingState>("/api/billing/payment-method/remove", { method: "POST", body: JSON.stringify({cardId,primary}) });
  },

  async activateBotWithSavedCard(botId: string | number, confirmedAmountRub: number, offerAccepted: boolean, email: string, autoRenew: boolean, cardId: string) {
    return fetchApi<{ status: string; message?: string; botStatus?: "active" | "draft" }>("/api/billing/activate-bot", {
      method: "POST",
      body: JSON.stringify({ botId, confirmedAmountRub, offerAccepted, email, autoRenew, cardId }),
    });
  },

  async getTariffs(botId: string | number) {
    return fetchApi<{ tariffs: TariffItem[]; metrics?: TariffMetrics } | TariffItem[]>(
      `/api/bots/${botId}/tariffs`
    );
  },

  async createTariff(botId: string | number, payload: Partial<TariffItem>) {
    return fetchApi<TariffItem>(`/api/bots/${botId}/tariffs`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async updateTariff(botId: string | number, tariffId: string, payload: Partial<TariffItem>) {
    return fetchApi<TariffItem>(`/api/bots/${botId}/tariffs/${tariffId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  async deleteTariff(botId: string | number, tariffId: string) {
    return fetchApi<{ status: string }>(`/api/bots/${botId}/tariffs/${tariffId}`, {
      method: "DELETE",
    });
  },

  async uploadTariffFile(botId: string | number, file: File) {
    const formData = new FormData();
    formData.append("file", file);
    return fetchApi<{
      id?: string;
      url?: string;
      filePath?: string;
      filename?: string;
      fileName?: string;
      originalName?: string;
      size?: number;
      sizeBytes?: number;
    }>(`/api/bots/${botId}/tariffs/upload-file`, {
      method: "POST",
      body: formData,
    });
  },

  async getLeadDetail(botId: string | number, leadId: string | number) {
    return fetchApi<LeadDetailResponse>(`/api/bots/${botId}/leads/${leadId}`);
  },

  async refundLeadPayment(
    botId: string | number,
    leadId: string | number,
    paymentId: string
  ) {
    return fetchApi<{ status: string; message: string }>(
      `/api/bots/${botId}/leads/${leadId}/payments/${paymentId}/refund`,
      { method: "POST" }
    );
  },

  async cancelLeadSubscription(
    botId: string | number,
    leadId: string | number,
    paymentId: string
  ) {
    return fetchApi<{ status: string; message: string }>(
      `/api/bots/${botId}/leads/${leadId}/payments/${paymentId}/cancel-subscription`,
      { method: "POST" }
    );
  },

  async revokeLeadAccess(botId: string | number, leadId: string | number) {
    return fetchApi<{
      status: string;
      message: string;
      revokedGrants: number;
      removedFromChats: number;
    }>(`/api/bots/${botId}/leads/${leadId}/access/revoke`, { method: "POST" });
  },
  async manageLeadSubscription(botId: string, leadId: string | number, paymentId: string, action: "resume" | "terminate" | "hide") {
    const operation = action === "hide" ? "hide-subscription-purchase" : `${action}-subscription`;
    return fetchApi<{ status: string; message: string }>(
      `/api/bots/${botId}/leads/${leadId}/payments/${paymentId}/${operation}`,
      { method: "POST" },
    );
  },
};

function str(val: unknown): string {
  return String(val);
}
