import type { BotConfig, BotPlatform } from "../types";

export interface ApiBot {
  platform?: BotPlatform;
  id: number | string;
  displayName?: string;
  username?: string | null;
  status?: string;
  usersCount?: number;
  sales?: number;
  revenue?: number;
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

/** Converts the public API representation to the shape consumed by the UI. */
export function mapApiBot(bot: ApiBot): BotConfig {
  return {
    id: String(bot.id),
    platform: bot.platform ?? "telegram",
    name: bot.displayName || "Без имени",
    username: bot.username || "@unknown",
    status: bot.status === "active" ? "active" : "inactive",
    usersCount: bot.usersCount || 0,
    sales: bot.sales || 0,
    revenue: bot.revenue || 0,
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
