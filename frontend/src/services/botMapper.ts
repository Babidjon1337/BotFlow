import type { BotConfig, BotPlatform, BotRevenueDay } from "../types";

export interface ApiBot {
  platform?: BotPlatform;
  adminIntegrationOwner?: BotConfig["adminIntegrationOwner"];
  id: number | string;
  displayName?: string;
  username?: string | null;
  status?: string;
  usersCount?: number;
  sales?: number;
  revenue?: number;
  revenue7d?: BotRevenueDay[] | null;
  isTokenLocked?: boolean;
  hasLifetimeLicense?: boolean;
  subscriptionStatus?: string | null;
  subscriptionEndsAt?: string | null;
  subscriptionRetryAt?: string | null;
  subscriptionAmountRub?: number | null;
  subscriptionAutoRenew?: boolean | null;
  paymentProvider?: string;
  hasPaymentCredentials?: boolean;
  tokenPreview?: string;
  paymentCredentialsPreview?: Record<string, string>;
  paymentWebhookUrl?: string;
  offerUrl?: string;
  offerFileName?: string | null;
  offerFileUrl?: string | null;
  offerInstallments?: boolean;
  funnelComplete?: boolean;
  mediaSyncDone?: boolean;
  botUrl?: string;
  token_changed?: boolean;
}

const DAY_MS = 86_400_000;

export function mapRevenueDays(raw: ApiBot["revenue7d"]): BotRevenueDay[] | null {
  if (!Array.isArray(raw) || raw.length !== 7) return null;
  let previousDate: number | undefined;
  let total = 0;
  for (const point of raw) {
    if (!point || typeof point.date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(point.date)) return null;
    const day = Date.parse(point.date + "T00:00:00Z");
    if (!Number.isFinite(day) || new Date(day).toISOString().slice(0, 10) !== point.date) return null;
    if (previousDate !== undefined && day - previousDate !== DAY_MS) return null;
    if (!Number.isSafeInteger(point.revenueMinor) || point.revenueMinor < 0) return null;
    total += point.revenueMinor;
    if (!Number.isSafeInteger(total)) return null;
    previousDate = day;
  }
  return raw;
}

/** Converts the public API representation to the shape consumed by the UI. */
export function mapApiBot(bot: ApiBot): BotConfig {
  const owner = bot.adminIntegrationOwner;
  return {
    id: String(bot.id),
    platform: bot.platform ?? "telegram",
    adminIntegrationOwner: owner && Number.isSafeInteger(owner.id) && owner.id > 0
      ? { id: owner.id, username: typeof owner.username === "string" ? owner.username : null }
      : undefined,
    name: bot.displayName || "Без имени",
    username: bot.username || "@unknown",
    status: bot.status === "active" ? "active" : "inactive",
    isArchived: bot.status === "archived",
    usersCount: bot.usersCount || 0,
    sales: bot.sales || 0,
    revenue: bot.revenue || 0,
    revenue7d: mapRevenueDays(bot.revenue7d),
    isTokenLocked: bot.isTokenLocked === true,
    hasLifetimeLicense: bot.hasLifetimeLicense === true,
    subscriptionStatus: bot.subscriptionStatus ?? null,
    subscriptionEndsAt: bot.subscriptionEndsAt ?? null,
    subscriptionRetryAt: bot.subscriptionRetryAt,
    subscriptionAmountRub: bot.subscriptionAmountRub ?? null,
    subscriptionAutoRenew: bot.subscriptionAutoRenew ?? null,
    paymentProvider: bot.paymentProvider,
    hasPaymentCredentials: bot.hasPaymentCredentials === true,
    tokenPreview: bot.tokenPreview,
    paymentCredentialsPreview: bot.paymentCredentialsPreview,
    paymentWebhookUrl: bot.paymentWebhookUrl,
    offerUrl: bot.offerUrl,
    offerFileName: bot.offerFileName ?? undefined,
    offerFileUrl: bot.offerFileUrl ?? undefined,
    offerInstallments: bot.offerInstallments === true,
    funnelComplete: bot.funnelComplete === true,
    mediaSyncDone: bot.mediaSyncDone === true,
    botUrl: bot.botUrl,
  };
}
