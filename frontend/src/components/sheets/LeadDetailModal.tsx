import React, { useEffect, useId, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import {
  X,
  ChevronDown,
  ExternalLink,
  CreditCard,
  RotateCcw,
  ReceiptText,
  AlertCircle,
  CheckCircle2,
  XCircle,
  Loader2,
  Megaphone,
  Users,
  FileText,
  Link2,
  Calendar,
  Send,
  ShieldCheck,
  ShieldOff,
} from 'lucide-react';
import { apiService } from '../../services/api';
import type {
  AudienceLead,
  LeadDetailResponse,
  LeadPaymentDetail,
} from '../../services/api';
import type { TariffItem } from '../../types/tariff';
import { useAlert } from '../AlertProvider';
import { useAppState } from '../../providers/AppStateProvider';
import { mapBackendTariff } from '../../utils/tariffMappers';

import type { BotPlatform } from '../../types';

interface LeadDetailModalProps {
  isOpen: boolean;
  lead: AudienceLead | null;
  botId: string;
  platform?: BotPlatform;
  onClose: () => void;
  onLeadUpdated?: () => void;
}

function formatDate(iso?: string | null): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('ru-RU', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function formatNumber(num?: number | null): string {
  if (num === null || num === undefined || isNaN(num)) return '0';
  return num.toLocaleString('ru-RU');
}

export const LeadDetailModal: React.FC<LeadDetailModalProps> = ({
  isOpen,
  lead,
  botId,
  platform,
  onClose,
  onLeadUpdated,
}) => {
  const platformLabel = platform === 'max' ? 'MAX' : 'Telegram';
  const { showConfirm } = useAlert();
  const { setToastMessage, setToastType } = useAppState();

  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);
  const leadId = lead?.id;

  useEffect(() => {
    if (!isOpen || leadId === undefined) return;
    const previouslyFocused = document.activeElement;
    const frame = window.requestAnimationFrame(() => closeRef.current?.focus());
    return () => {
      window.cancelAnimationFrame(frame);
      if (previouslyFocused instanceof HTMLElement && previouslyFocused.isConnected) {
        previouslyFocused.focus({ preventScroll: true });
      }
    };
  }, [isOpen, leadId]);

  const handleDialogKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== 'Tab') return;
    const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), summary, input:not([disabled]), select:not([disabled]), textarea:not([disabled])'
    )).filter((control) => control.getClientRects().length > 0);
    const first = controls[0];
    const last = controls[controls.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  };

  const [detail, setDetail] = useState<LeadDetailResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Actions in progress
  const [refundingPaymentId, setRefundingPaymentId] = useState<string | null>(null);
  const [cancellingPaymentId, setCancellingPaymentId] = useState<string | null>(null);
  const [isRestrictingAccess, setIsRestrictingAccess] = useState(false);

  // Available tariffs for invoice
  const [availableTariffs, setAvailableTariffs] = useState<TariffItem[]>([]);
  const [selectedTariffIds, setSelectedTariffIds] = useState<string[]>([]);
  const [isSendingInvoice, setIsSendingInvoice] = useState(false);

  // Load lead details and tariffs
  useEffect(() => {
    if (!isOpen || !lead || !botId) return;

    let cancelled = false;
    setIsLoading(true);
    setError(null);
    setSelectedTariffIds([]);

    // 1. Fetch lead detail
    apiService
      .getLeadDetail(botId, lead.id)
      .then((res) => {
        if (!cancelled) {
          setDetail(res);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Не удалось загрузить данные клиента');
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    // 2. Fetch available tariffs for invoicing
    apiService
      .getTariffs(botId)
      .then((res) => {
        if (cancelled) return;
        const rawList = Array.isArray(res) ? res : res?.tariffs;
        if (Array.isArray(rawList)) {
          const mapped = rawList.map((t, idx) =>
            mapBackendTariff(t as unknown as Record<string, unknown>, idx)
          );
          setAvailableTariffs(mapped);
        }
      })
      .catch(() => {
        // Fallback to empty if tariffs endpoint fails
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen, lead, botId]);

  if (!isOpen || !lead) return null;

  const currentLead = detail?.lead || lead;
  const allPayments = detail?.payments || [];
  // Show ONLY actual purchases/refunds — exclude all pending/abandoned checkouts
  const succeededPayments = allPayments.filter((p) => p.status === 'succeeded');
  const purchasedPayments = allPayments.filter(
    (p) => !p.hiddenFromPurchaseHistory && (p.status === 'succeeded' || p.status === 'refunded'),
  );
  const totalPaidSum = detail?.lead?.totalPaid ?? succeededPayments.reduce((sum, p) => sum + p.amount, 0);

  const selectedTotal = availableTariffs
    .filter((t) => selectedTariffIds.includes(t.id))
    .reduce((sum, t) => sum + Number(t.price || 0), 0);
  const activeGrantsCount = allPayments.reduce(
    (count, payment) => count + (payment.grants || []).filter(
      (grant) => grant.status !== 'revoked' && grant.status !== 'revoking',
    ).length,
    0
  );

  const handleRefund = (payment: LeadPaymentDetail) => {
    showConfirm({
      title: 'Вернуть деньги через ЮKassa?',
      message: `ЮKassa вернёт ${formatNumber(payment.amount)} ₽ на исходный способ оплаты. После подтверждения будут отменены подписка и доступ к закрытым чатам.`,
      confirmText: 'Вернуть деньги',
      cancelText: 'Назад',
      onConfirm: async () => {
        setRefundingPaymentId(payment.id);
        try {
          await apiService.refundLeadPayment(botId, lead.id, payment.id);
          setToastType?.('success');
          setToastMessage(`ЮKassa подтвердила возврат ${formatNumber(payment.amount)} ₽`);
          const updated = await apiService.getLeadDetail(botId, lead.id);
          setDetail(updated);
          onLeadUpdated?.();
        } catch (err) {
          setToastType?.('error');
          setToastMessage(err instanceof Error ? err.message : 'ЮKassa не подтвердила возврат');
        } finally {
          setRefundingPaymentId(null);
        }
      },
    });
  };

  // Handle Cancel Subscription
  const handleCancelSubscription = (payment: LeadPaymentDetail) => {
    showConfirm({
      title: 'Отменить автосписание?',
      message: `Автопродление подписки «${payment.name}» будет отключено. Клиент сохранит оплаченный доступ до окончания периода.`,
      confirmText: 'Отменить автосписание',
      cancelText: 'Назад',
      onConfirm: async () => {
        setCancellingPaymentId(payment.id);
        try {
          await apiService.cancelLeadSubscription(botId, lead.id, payment.id);
          setToastType?.('success');
          setToastMessage('Автопродление подписки успешно отключено');

          const updated = await apiService.getLeadDetail(botId, lead.id);
          setDetail(updated);
          onLeadUpdated?.();
        } catch (err) {
          setToastType?.('error');
          setToastMessage(err instanceof Error ? err.message : 'Не удалось отменить автосписание');
        } finally {
          setCancellingPaymentId(null);
        }
      },
    });
  };

  const manageSubscription = (payment: LeadPaymentDetail, action: 'resume' | 'terminate' | 'hide') => {
    const resumes = action === 'resume';
    const hides = action === 'hide';
    const label = hides ? 'Скрыть из истории' : resumes ? 'Возобновить автопродление' : 'Прекратить подписку';
    showConfirm({
      title: `${label}?`,
      message: hides
        ? 'Старая подписка исчезнет из списка купленных тарифов. Оплата останется в учёте, доступ клиента не изменится.'
        : resumes
        ? 'Клиент снова будет оплачивать подписку автоматически. Следующее списание пройдёт по расписанию.'
        : 'Автопродление остановится, а доступ к чатам и каналам по этому тарифу будет отозван сразу. Оплата останется в истории, деньги не вернутся.',
      confirmText: label,
      cancelText: 'Назад',
      onConfirm: async () => {
        setCancellingPaymentId(payment.id);
        try {
          const result = await apiService.manageLeadSubscription(botId, lead.id, payment.id, action);
          setToastType(result.status === 'ok' ? 'success' : 'error');
          setToastMessage(result.message);
          setDetail(await apiService.getLeadDetail(botId, lead.id));
          onLeadUpdated?.();
        } catch (err) {
          setToastType('error');
          setToastMessage(err instanceof Error ? err.message : 'Не удалось изменить подписку');
        } finally {
          setCancellingPaymentId(null);
        }
      },
    });
  };

  const handleRestrictAccess = () => {
    showConfirm({
      title: 'Ограничить доступ клиенту?',
      message: 'Клиент будет исключён из закрытых чатов по всем покупкам. Деньги и автопродление подписок не изменятся.',
      confirmText: 'Ограничить доступ',
      cancelText: 'Назад',
      onConfirm: async () => {
        setIsRestrictingAccess(true);
        try {
          const result = await apiService.revokeLeadAccess(botId, lead.id);
          setToastType?.('success');
          setToastMessage(result.message);
          const updated = await apiService.getLeadDetail(botId, lead.id);
          setDetail(updated);
          onLeadUpdated?.();
        } catch (err) {
          setToastType?.('error');
          setToastMessage(err instanceof Error ? err.message : 'Не удалось ограничить доступ');
        } finally {
          setIsRestrictingAccess(false);
        }
      },
    });
  };

  // Toggle invoice tariff selection
  const toggleTariffSelect = (tariffId: string) => {
    setSelectedTariffIds((prev) =>
      prev.includes(tariffId) ? prev.filter((id) => id !== tariffId) : [...prev, tariffId]
    );
  };

  // Handle Send Invoice
  const handleSendInvoice = async () => {
    if (selectedTariffIds.length === 0 || isSendingInvoice) return;
    setIsSendingInvoice(true);
    try {
      await apiService.sendInvoice(botId, lead.telegramId, selectedTariffIds);
      setToastType?.('success');
      setToastMessage(`Счёт отправлен клиенту в ${platformLabel}`);
      setSelectedTariffIds([]);

      // Refresh lead details in background
      const updated = await apiService.getLeadDetail(botId, lead.id);
      setDetail(updated);
      onLeadUpdated?.();
    } catch (err) {
      setToastType?.('error');
      setToastMessage(err instanceof Error ? err.message : 'Не удалось отправить счёт');
    } finally {
      setIsSendingInvoice(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[120] flex items-end justify-center bg-black/60 p-0 backdrop-blur-xs sm:items-center sm:p-4"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={handleDialogKeyDown}
        initial={{ opacity: 0, y: 30 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: 30 }}
        transition={{ duration: 0.2, ease: 'easeOut' }}
        className="flex max-h-[92dvh] w-full flex-col overflow-hidden rounded-t-[24px] border border-border bg-card shadow-2xl sm:max-w-2xl sm:w-full sm:rounded-[24px]"
      >
        {/* Header */}
        <div className="sticky top-0 z-10 flex shrink-0 items-center justify-between border-b border-border bg-card px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <div className="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary/10 text-primary font-bold text-base">
              {(currentLead.firstName || currentLead.username || '?').slice(0, 1).toUpperCase()}
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <h2 id={titleId} className="min-w-0 break-words text-base font-bold text-foreground">
                  Карточка клиента: {currentLead.firstName || currentLead.username || `ID ${currentLead.telegramId}`}
                </h2>
                {currentLead.username && platform === 'max' && <span className="min-w-0 break-all text-xs text-fg-secondary">@{currentLead.username}</span>}
                {currentLead.username && platform !== 'max' && (
                  <a
                    href={`https://t.me/${currentLead.username}`}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex min-w-0 max-w-full items-center gap-1 break-all text-xs text-primary hover:underline"
                    title="Открыть в Telegram"
                  >
                    <span className="min-w-0 break-all">@{currentLead.username}</span>
                    <ExternalLink aria-hidden="true" size={11} className="shrink-0" />
                  </a>
                )}
              </div>
              <p className="text-xs text-fg-secondary">
                ID в {platformLabel}: <span className="font-mono">{currentLead.telegramId}</span> · В боте с {formatDate(currentLead.createdAt)}
              </p>
            </div>
          </div>
          <button
            type="button"
            ref={closeRef}
            aria-label="Закрыть карточку клиента"
            onClick={onClose}
            className="flex size-11 shrink-0 items-center justify-center rounded-full text-fg-secondary transition-colors hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        </div>

        {/* Content */}
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain p-4 text-foreground sm:p-6">
          {/* Summary Pills */}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-border bg-muted/40 p-3">
              <div className="text-[11px] font-medium text-fg-secondary">Всего покупок</div>
              <div className="font-accent tabular-nums text-lg font-bold text-foreground mt-0.5">
                {succeededPayments.length}
              </div>
            </div>
            <div className="rounded-xl border border-border bg-muted/40 p-3">
              <div className="text-[11px] font-medium text-fg-secondary">Сумма оплат</div>
              <div className="font-accent tabular-nums text-lg font-bold text-success mt-0.5">
                {formatNumber(totalPaidSum)} ₽
              </div>
            </div>
            <div className="rounded-xl border border-border bg-muted/40 p-3 col-span-2 sm:col-span-1">
              <div className="text-[11px] font-medium text-fg-secondary">Шаг в воронке</div>
              <div className="text-xs font-semibold text-foreground truncate mt-1">
                {currentLead.currentStep || 'node_start'}
              </div>
            </div>
          </div>

          {/* Loading state */}
          {isLoading && (
            <div role="status" className="flex items-center justify-center py-8 text-fg-secondary gap-2">
              <Loader2 className="size-5 animate-spin text-primary" />
              <span className="text-sm">Загрузка информации о покупках…</span>
            </div>
          )}

          {error && (
            <div role="alert" className="flex items-center gap-2 rounded-xl border border-danger/30 bg-danger-soft p-3 text-xs font-medium text-danger">
              <AlertCircle className="size-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {/* Section 1: Купленные тарифы и доступы */}
          {!isLoading && (
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-bold uppercase tracking-wider text-fg-secondary flex items-center gap-1.5">
                  <CreditCard size={15} className="text-primary" />
                  Купленные тарифы ({purchasedPayments.length})
                </h3>
              </div>

              {purchasedPayments.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-border bg-muted/20 p-5 text-center">
                  <p className="text-xs text-fg-secondary">
                    У этого клиента пока нет оплаченных тарифов в боте.
                  </p>
                </div>
              ) : (
                <div className="space-y-3">
                  {purchasedPayments.map((p) => {
                    const isSucceeded = p.status === 'succeeded';
                    const isRefunded = p.status === 'refunded';
                    const isSub = p.paymentType === 'subscription' || p.paymentType === 'recurring';
                    const hasAutoRenew = isSub && p.autoRenew !== false;
                    const terminated = p.subscriptionStatus === 'terminated';
                    const revokePending = p.grants?.some((grant) => grant.status === 'revoking');

                    return (
                      <div
                        key={p.id}
                        className={`rounded-2xl border p-4 transition-all ${
                          isSucceeded
                            ? 'border-border bg-card shadow-2xs'
                            : 'border-danger/30 bg-danger-soft/20'
                        }`}
                      >
                        {/* Top: Name & Price & Status */}
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex min-w-0 flex-wrap items-center gap-2">
                            <h4 className="min-w-0 break-words text-sm font-bold text-foreground">
                              {p.name}
                            </h4>
                            <span className="inline-flex items-center rounded-md bg-muted px-2 py-0.5 text-[11px] font-medium text-fg-secondary">
                              {isSub ? 'Подписка' : 'Разовый платёж'}
                            </span>
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <span className="font-accent tabular-nums text-sm font-bold text-foreground">
                              {formatNumber(p.amount)} ₽
                            </span>

                            {isSucceeded && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-success-soft px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-success">
                                <CheckCircle2 size={11} /> Оплачен
                              </span>
                            )}
                            {isRefunded && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-danger-soft px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-danger">
                                <XCircle size={11} /> Возврат
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Date and Details */}
                        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg-secondary">
                          <span className="flex items-center gap-1">
                            <Calendar size={12} className="text-fg-tertiary" />
                            Оплата: {formatDate(p.paidAt || p.createdAt)}
                          </span>
                          {p.provider && (
                            <span className="capitalize text-fg-tertiary">
                              Платёжка: {p.provider}
                            </span>
                          )}
                          {isSub && (
                            <span
                              className={`font-medium ${
                                !terminated && hasAutoRenew ? 'text-success' : 'text-fg-secondary'
                              }`}
                            >
                              {terminated ? 'Подписка прекращена' : hasAutoRenew ? '✓ Автосписание активно' : 'Автосписание выключено'}
                            </span>
                          )}
                        </div>

                        {/* Grants info if revoked or active */}
                        {p.grants && p.grants.length > 0 && (
                          <div className="mt-2 flex flex-wrap items-center gap-2">
                            {p.grants.map((g) => (
                              <span
                                key={g.id}
                                className={`inline-flex max-w-full flex-wrap items-center gap-1 rounded px-2 py-1 text-xs ${
                                  g.status === 'revoked' || g.status === 'revoking'
                                    ? 'bg-danger-soft text-danger'
                                    : 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
                                }`}
                              >
                                <ShieldCheck size={11} />
                                Чат ID {g.chatId}: {g.status === 'revoking' ? 'Отзыв не подтверждён' : g.status === 'revoked' ? 'Доступ отозван' : 'Доступ активен'}
                                {g.expiresAt && g.status !== 'revoked' && g.status !== 'revoking' && (
                                  <span className="whitespace-normal">· до {formatDate(g.expiresAt)}</span>
                                )}
                              </span>
                            ))}
                          </div>
                        )}

                        {/* Deliverables summary */}
                        {p.deliverables && p.deliverables.length > 0 && (
                          <div className="mt-3 pt-2.5 border-t border-border flex flex-wrap items-center gap-1.5">
                            <span className="text-[11px] font-medium text-fg-tertiary mr-1">
                              Выдано:
                            </span>
                            {p.deliverables.map((d, dIdx) => (
                              <span
                                key={d.id || dIdx}
                                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium bg-muted text-fg-secondary"
                              >
                                {d.type === 'channel' && <Megaphone size={11} className="text-emerald-500" />}
                                {d.type === 'group' && <Users size={11} className="text-blue-500" />}
                                {d.type === 'file' && <FileText size={11} className="text-purple-500" />}
                                {d.type === 'link' && <Link2 size={11} className="text-amber-500" />}
                                <span className="truncate max-w-[150px]">{d.title}</span>
                              </span>
                            ))}
                          </div>
                        )}

                        {(p.canHidePurchase || (isSucceeded && (hasAutoRenew || (isSub && !terminated) || (isSub && revokePending) || p.provider === 'yookassa'))) && (
                          <details className="group mt-3 border-t border-border pt-1.5">
                            <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-2 rounded-lg px-2 text-sm font-semibold text-fg-secondary hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary [&::-webkit-details-marker]:hidden">
                              Действия с покупкой
                              <ChevronDown aria-hidden="true" size={16} className="group-open:rotate-180" />
                            </summary>
                            {isSucceeded && (
                              <div className="flex flex-wrap gap-2 pt-2">
                                {/* Cancel auto-renew if subscription is active */}
                                {hasAutoRenew && (
                                  <button
                                    type="button"
                                    disabled={cancellingPaymentId === p.id}
                                    onClick={() => handleCancelSubscription(p)}
                                    className="inline-flex items-center gap-1.5 min-h-11 px-3 py-2 rounded-lg border border-border text-xs font-semibold text-fg-secondary hover:text-foreground hover:bg-muted transition-colors disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-primary"
                                  >
                                    {cancellingPaymentId === p.id ? (
                                      <Loader2 size={12} className="animate-spin" />
                                    ) : (
                                      <RotateCcw size={12} />
                                    )}
                                    Отменить автосписание
                                  </button>
                                )}
                                {isSub && !terminated && !hasAutoRenew && p.canResumeAutoRenew && (
                                  <button type="button" disabled={cancellingPaymentId !== null}
                                    onClick={() => manageSubscription(p, 'resume')}
                                    className="rounded-lg border border-border min-h-11 px-3 py-2 text-xs font-semibold hover:bg-muted disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-primary">
                                    Возобновить автопродление
                                  </button>
                                )}
                                {isSub && (!terminated || revokePending) && (
                                  <button type="button" disabled={cancellingPaymentId !== null}
                                    onClick={() => manageSubscription(p, 'terminate')}
                                    className="rounded-lg border border-danger/30 min-h-11 px-3 py-2 text-xs font-semibold text-danger hover:bg-danger-soft disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-primary">
                                    {revokePending ? 'Повторить отзыв доступа' : 'Прекратить без возврата'}
                                  </button>
                                )}
                                {p.provider === 'yookassa' && (
                                  <button
                                    type="button"
                                    disabled={refundingPaymentId === p.id}
                                    onClick={() => handleRefund(p)}
                                    className="inline-flex items-center gap-1.5 rounded-lg border border-danger/30 min-h-11 px-3 py-2 text-xs font-semibold text-danger transition-colors hover:bg-danger-soft disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-primary"
                                  >
                                    {refundingPaymentId === p.id ? (
                                      <Loader2 size={12} className="animate-spin" />
                                    ) : (
                                      <RotateCcw size={12} />
                                    )}
                                    Вернуть деньги
                                  </button>
                                )}
                              </div>
                            )}
                            {p.canHidePurchase && (
                              <button type="button" disabled={cancellingPaymentId !== null}
                                onClick={() => manageSubscription(p, 'hide')}
                                className="rounded-lg min-h-11 px-3 py-2 text-xs font-semibold text-fg-secondary hover:bg-muted disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-primary">
                                Скрыть из истории
                              </button>
                            )}
                          </details>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {/* Section 2: Выставить счёт с выбором тарифов */}
          <details className="group space-y-3 border-t border-border pt-2">
            <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-lg px-2 text-sm font-semibold focus-visible:ring-2 focus-visible:ring-primary [&::-webkit-details-marker]:hidden">
              <ReceiptText aria-hidden="true" size={16} className="text-primary" />
              Выставить счёт клиенту
              <ChevronDown aria-hidden="true" size={16} className="ml-auto group-open:rotate-180" />
            </summary>
            <p className="text-xs text-fg-secondary">
              Бот отправит сообщение с оплатой в {platformLabel}.
            </p>

            {availableTariffs.length === 0 ? (
              <p className="text-xs text-fg-secondary rounded-xl bg-muted/40 p-3">
                В боте пока нет тарифов. Создайте тариф во вкладке «Тарифы», чтобы выставлять счета клиентам.
              </p>
            ) : (
              <div className="space-y-2.5">
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {availableTariffs.map((t) => {
                    const isSelected = selectedTariffIds.includes(t.id);
                    return (
                      <button
                        type="button"
                        key={t.id}
                        aria-pressed={isSelected}
                        onClick={() => toggleTariffSelect(t.id)}
                        className={`flex min-h-11 items-center justify-between rounded-xl border p-3 text-left transition-colors focus-visible:ring-2 focus-visible:ring-primary ${
                          isSelected
                            ? 'border-primary bg-primary-soft/30 shadow-2xs ring-1 ring-primary'
                            : 'border-border bg-card hover:border-border-strong hover:bg-muted/40'
                        }`}
                      >
                        <div className="flex items-center gap-2.5 min-w-0 pr-2">
                          <div
                            className={`flex size-4.5 shrink-0 items-center justify-center rounded-md border transition-colors ${
                              isSelected
                                ? 'border-primary bg-primary text-white'
                                : 'border-border bg-background'
                            }`}
                          >
                            {isSelected && <CheckCircle2 size={13} className="text-white" />}
                          </div>
                          <div className="min-w-0">
                            <p className="text-xs font-semibold text-foreground truncate">
                              {t.name}
                            </p>
                            <p className="text-[11px] text-fg-secondary">
                              {t.paymentType === 'subscription' ? 'Подписка' : 'Разовый'}
                            </p>
                          </div>
                        </div>
                        <div className="font-accent tabular-nums text-xs font-bold text-primary shrink-0">
                          {formatNumber(t.price)} ₽
                        </div>
                      </button>
                    );
                  })}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                  <div className="text-xs text-fg-secondary">
                    Выбрано: <strong>{selectedTariffIds.length}</strong>
                    {selectedTariffIds.length > 0 && (
                      <span className="ml-2 font-bold text-foreground">
                        на сумму {formatNumber(selectedTotal)} ₽
                      </span>
                    )}
                  </div>
                  <button
                    type="button"
                    disabled={selectedTariffIds.length === 0 || isSendingInvoice}
                    onClick={handleSendInvoice}
                    className="inline-flex min-h-11 items-center gap-2 rounded-xl bg-primary px-4 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover disabled:opacity-40"
                  >
                    {isSendingInvoice ? (
                      <>
                        <Loader2 size={13} className="animate-spin" />
                        Отправка…
                      </>
                    ) : (
                      <>
                        <Send size={13} />
                        Отправить счёт в {platformLabel}
                      </>
                    )}
                  </button>
                </div>
              </div>
            )}
          </details>

          {activeGrantsCount > 0 && (
            <button
              type="button"
              disabled={isRestrictingAccess}
              onClick={handleRestrictAccess}
              className="inline-flex min-h-11 max-w-full items-center justify-start gap-2 rounded-xl border border-danger/30 px-3 py-2 text-xs font-semibold text-danger transition-colors hover:bg-danger-soft disabled:opacity-50"
            >
              {isRestrictingAccess ? <Loader2 size={14} className="animate-spin" /> : <ShieldOff size={14} />}
              Ограничить доступ к закрытым чатам ({activeGrantsCount})
            </button>
          )}
        </div>

        {/* Footer */}
        <div className="sticky bottom-0 z-10 flex shrink-0 justify-end border-t border-border bg-muted/30 px-6 py-3">
          <button
            type="button"
            onClick={onClose}
            className="min-h-11 rounded-xl px-4 text-xs font-semibold text-fg-secondary transition-colors hover:bg-muted"
          >
            Закрыть
          </button>
        </div>
      </motion.div>
    </div>
  );
};
