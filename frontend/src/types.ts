export * from './types/tariff';

export interface Tariff {
  id: string;
  name: string;
  price: string | number;
  oldPrice?: string | number | null;
  description: string;
  managerUrl?: string | null;
  buttonText?: string | null;
  salesMode?: 'auto' | 'application' | 'hybrid';
  hasDelivery?: boolean;
  actionType: 'link' | 'group' | 'text' | 'file';
  actionData: string;
  chatAccessMode?: string;
  inviteExpiresHours?: number;
  chatType?: 'channel' | 'group' | 'supergroup';
  installments?: boolean;
  paymentType?: string;
  payment_type?: string;
  recurringPeriod?: string;
  recurring_period?: string;
  mediaFileId?: string | null;
  mediaAssetId?: string | null;
  mediaType?: 'photo' | 'video' | 'document' | null;
  mediaAssets?: NodeMediaAsset[] | null;
  deliverables?: import('./types/tariff').TariffDeliverable[];
}

/** Медиа в узле воронки: Telegram file_id + id ассета (до 10 на шаг). */
export interface NodeMediaAsset {
  mediaFileId: string;
  mediaAssetId: string;
  mediaType: 'photo' | 'video' | 'document';
  /** Локальное имя файла (для будущего файла, ещё не загруженного в ТГ). */
  fileName?: string;
}

export interface FunnelNode {
  id: string;
  step: string;
  subtitle: string;
  delay: string;
  kind: 'message' | 'reminder' | 'delivery' | 'payment';
  content: string;
  buttonText: string;
  buttonText2?: string;
  x: number;
  y: number;
  paymentMode?: 'auto' | 'application' | 'hybrid';
  managerText?: string;
  managerUrl?: string;
  tariffs?: Tariff[];
  tariffSelectionText?: string;
  media?: boolean;
  mediaFileId?: string | null;
  mediaAssetId?: string | null;
  mediaType?: 'photo' | 'video' | 'document' | null;
  /** Несколько медиа на шаг (фото/видео, до 10) — новый формат. */
  mediaAssets?: NodeMediaAsset[] | null;
}

export type TabType = 'home' | 'build' | 'flow' | 'integrations' | 'profile' | 'subscription' | 'manage' | 'admin_stats';
export type SheetType = 'bot_switcher' | 'bot_settings' | 'bot_create' | null;
export type PaymentProvider = 'yookassa' | 'robokassa' | 'prodamus';
export type DeliveryType = 'link' | 'invite' | 'file';

export type BotPlatform = 'telegram' | 'max';

export interface BotRevenueDay {
  date: string;
  revenueMinor: number;
}

export interface BotConfig {
  platform?: BotPlatform;
  adminIntegrationOwner?: { id: number; username?: string | null };
  isArchived?: boolean;
  id: string;
  name: string;
  username: string;
  status: 'active' | 'inactive'; // active means receiving traffic
  usersCount: number;
  isTokenLocked: boolean;
  /** Бот опубликован бесплатно (спец-ссылка «1 бот навсегда»). */
  hasLifetimeLicense?: boolean;
  /** Per-bot подписка (R3): null — подписки на бота нет (черновик/legacy/бесплатный). */
  subscriptionStatus?: string | null;
  subscriptionEndsAt?: string | null;
  subscriptionRetryAt?: string | null;
  subscriptionAmountRub?: number | null;
  subscriptionAutoRenew?: boolean | null;
  sales?: number;
  revenue?: number;
  revenue7d?: BotRevenueDay[] | null;
  token?: string;
  paymentProvider?: string;
  hasPaymentCredentials?: boolean;
  paymentKeys?: Record<string, string>;
  tokenPreview?: string;
  paymentCredentialsPreview?: Record<string, string>;
  paymentWebhookUrl?: string;
  offerUrl?: string;
  offerFileName?: string;
  offerFileUrl?: string;
  offerInstallments?: boolean;
  funnelComplete: boolean;
  mediaSyncDone?: boolean;
  botUrl?: string;
}

export interface AppState {
  activeBot: BotConfig | null;
  bots: BotConfig[];
  subscriptionStatus: 'none' | 'active' | 'expired';
  subscriptionUntil: string | null;
  slotsBought: number;
  isAdmin?: boolean;
  subscriptionAutoRenew?: boolean;
  subscriptionRetryCount?: number;
  /** Рубильник оплаты (тестовый период): false — кнопки оплаты скрываются. */
  billingEnabled?: boolean;
  userEmail: string;
  emailReceiptsEnabled?: boolean;
  emailBillingNotificationsEnabled?: boolean;
  activeSheet: SheetType;
  sheetData?: { botId: string };
  isDirty: boolean;
  isLoading?: boolean;
}
