import { useState, useEffect } from 'react';
import {
  Plus,
  Megaphone,
  Users,
  Link2,
  Pencil,
  Trash2,
  Loader2,
  Layers,
  AlertTriangle,
} from 'lucide-react';
import type { BotConfig, Tariff } from '../../types';
import type { TariffItem } from '../../types/tariff';
import { apiService } from '../../services/api';
import { useAppState } from '../../providers/AppStateProvider';
import { PageHeader } from '../common/PageHeader';
import { TariffEditorModal } from '../sheets/TariffEditorModal';
import {
  toBackendPayload,
  mapBackendTariff,
  tariffItemToTariff,
  stripTelegramHtml,
  getPeriodSuffix,
} from '../../utils/tariffMappers';
import { getFileTypeInfo } from '../common/DocumentThumbnail';
import { tariffDeliveryBadge } from '../../utils/tariffDeliveryLabels';

interface BotTariffsScreenProps {
  bot: BotConfig;
  initialOpenCreate?: boolean;
  onResetInitialOpenCreate?: () => void;
}

function formatNumber(num: number | undefined | null): string {
  if (num === null || num === undefined || isNaN(num)) return '0';
  return num.toLocaleString('ru-RU');
}

function pluralizeBuyers(count: number): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod100 >= 11 && mod100 <= 19) return 'покупателей';
  if (mod10 === 1) return 'покупатель';
  if (mod10 >= 2 && mod10 <= 4) return 'покупателя';
  return 'покупателей';
}

export function BotTariffsScreen({
  bot,
  initialOpenCreate,
  onResetInitialOpenCreate,
}: BotTariffsScreenProps) {
  const { setToastMessage, setToastType } = useAppState();

  const [tariffs, setTariffs] = useState<TariffItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);

  // Editor Modal State
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [selectedTariff, setSelectedTariff] = useState<TariffItem | null>(null);

  // Delete Dialog State
  const [tariffToDelete, setTariffToDelete] = useState<TariffItem | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  // Auto-open create modal if navigated from another screen
  useEffect(() => {
    if (initialOpenCreate) {
      setSelectedTariff(null);
      setIsEditorOpen(true);
      onResetInitialOpenCreate?.();
    }
  }, [initialOpenCreate, onResetInitialOpenCreate]);

  // Load tariffs with graceful fallback
  useEffect(() => {
    let cancelled = false;

    const fetchTariffs = async () => {
      try {
        const [res, funnel] = await Promise.all([
          apiService.getTariffs(bot.id).catch(() => null),
          apiService.getFunnel(bot.id).catch(() => null),
        ]);
        if (cancelled) return;

        let activeFunnelIds: Set<string> | null = null;
        if (funnel) {
          const nodes = Array.isArray(funnel) ? funnel : (funnel?.nodes as unknown as unknown[]);
          if (Array.isArray(nodes)) {
            const paymentNode = nodes.find(
              (n) => typeof n === 'object' && n !== null && (n as { id?: string }).id === 'payment'
            ) as { tariffs?: Array<{ id: string }> } | undefined;
            if (paymentNode?.tariffs && Array.isArray(paymentNode.tariffs)) {
              activeFunnelIds = new Set(paymentNode.tariffs.map((t) => String(t.id)));
            }
          }
        }

        const rawList = res ? (Array.isArray(res) ? res : res.tariffs) : null;
        if (Array.isArray(rawList)) {
          const mapped = rawList.map((t, i) => {
            const item = mapBackendTariff(t as unknown as Record<string, unknown>, i);
            if (activeFunnelIds !== null) {
              item.isActiveInFunnel = activeFunnelIds.has(item.id);
            }
            return item;
          });
          setTariffs(mapped);
          setIsLoading(false);
          return;
        }

        // Fallback to reading funnel schema if dedicated tariffs endpoint failed
        if (activeFunnelIds !== null && funnel) {
          const nodes = Array.isArray(funnel) ? funnel : (funnel?.nodes as unknown as unknown[]);
          if (Array.isArray(nodes)) {
            const paymentNode = nodes.find(
              (n) => typeof n === 'object' && n !== null && (n as { id?: string }).id === 'payment'
            ) as { tariffs?: Array<Record<string, unknown>> } | undefined;

            if (paymentNode?.tariffs && Array.isArray(paymentNode.tariffs)) {
              const mappedTariffs: TariffItem[] = paymentNode.tariffs.map((t, idx) =>
                mapBackendTariff(t, idx)
              );
              setTariffs(mappedTariffs);
            } else {
              setTariffs([]);
            }
          }
        }
      } catch (err) {
        console.error('Failed to load tariffs:', err);
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    };

    void fetchTariffs();

    return () => {
      cancelled = true;
    };
  }, [bot.id]);

  // Handle Save (Create or Update)
  const handleSaveTariff = async (tariffItem: TariffItem) => {
    try {
      const exists = tariffs.some((t) => t.id === tariffItem.id);
      const backendPayload = toBackendPayload(tariffItem);

      // Try dedicated API first
      let savedItem = tariffItem;
      try {
        if (exists) {
          const res = await apiService.updateTariff(
            bot.id,
            tariffItem.id,
            backendPayload as unknown as Partial<TariffItem>
          );
          if (res) savedItem = mapBackendTariff(res as unknown as Record<string, unknown>);
        } else {
          const res = await apiService.createTariff(
            bot.id,
            backendPayload as unknown as Partial<TariffItem>
          );
          if (res) savedItem = mapBackendTariff(res as unknown as Record<string, unknown>);
        }
      } catch (saveErr: unknown) {
        const msg = saveErr instanceof Error ? saveErr.message : String(saveErr);
        if (msg.includes('404')) {
          // Dedicated endpoint not yet available, fallback to funnel
        } else {
          throw saveErr;
        }
      }

      // Sync state locally
      const updatedTariffs = exists
        ? tariffs.map((t) => (t.id === tariffItem.id ? savedItem : t))
        : [...tariffs, savedItem];

      setTariffs(updatedTariffs);

      // Keep funnel payment node synchronized
      try {
        const funnel = await apiService.getFunnel(bot.id);
        const rawNodes = Array.isArray(funnel) ? funnel : (funnel?.nodes || []);
        const nodes = Array.isArray(rawNodes) ? [...rawNodes] : [];
        const paymentIdx = nodes.findIndex((n) => n.id === 'payment');
        if (paymentIdx >= 0) {
          const paymentNode = { ...nodes[paymentIdx] };
          const currentFunnelTariffs = Array.isArray(paymentNode.tariffs) ? [...paymentNode.tariffs] : [];
          let nextFunnelTariffs: Tariff[];
          if (!savedItem.isActiveInFunnel) {
            nextFunnelTariffs = currentFunnelTariffs.filter((t) => t.id !== savedItem.id);
          } else {
            const idxInFunnel = currentFunnelTariffs.findIndex((t) => t.id === savedItem.id);
            const converted = tariffItemToTariff(savedItem);
            if (idxInFunnel >= 0) {
              nextFunnelTariffs = currentFunnelTariffs.map((t) => (t.id === savedItem.id ? converted : t));
            } else {
              nextFunnelTariffs = [...currentFunnelTariffs, converted];
            }
          }
          paymentNode.tariffs = nextFunnelTariffs;
          nodes[paymentIdx] = paymentNode;
          await apiService.saveFunnel(bot.id, nodes, false);
        }
      } catch (e) {
        console.warn('Funnel sync error in handleSaveTariff:', e);
      }

      setToastType?.('success');
      setToastMessage(exists ? 'Тариф успешно обновлён' : 'Тариф успешно создан');
    } catch (err) {
      setToastType?.('error');
      setToastMessage(err instanceof Error ? err.message : 'Ошибка при сохранении тарифа');
      throw err;
    }
  };

  // Handle Delete
  const handleConfirmDelete = async () => {
    if (!tariffToDelete) return;
    setIsDeleting(true);
    try {
      try {
        await apiService.deleteTariff(bot.id, tariffToDelete.id);
      } catch (delErr: unknown) {
        const msg = delErr instanceof Error ? delErr.message : String(delErr);
        if (!msg.includes('404')) {
          throw delErr;
        }
      }

      const updated = tariffs.filter((t) => t.id !== tariffToDelete.id);
      setTariffs(updated);

      // Keep funnel payment node in sync after delete
      try {
        const funnel = await apiService.getFunnel(bot.id);
        const rawNodes = Array.isArray(funnel) ? funnel : (funnel?.nodes || []);
        const nodes = Array.isArray(rawNodes) ? [...rawNodes] : [];
        const paymentIdx = nodes.findIndex((n) => n.id === 'payment');
        if (paymentIdx >= 0) {
          const paymentNode = { ...nodes[paymentIdx] };
          const currentFunnelTariffs = Array.isArray(paymentNode.tariffs) ? [...paymentNode.tariffs] : [];
          paymentNode.tariffs = currentFunnelTariffs.filter((t) => t.id !== tariffToDelete.id);
          nodes[paymentIdx] = paymentNode;
          await apiService.saveFunnel(bot.id, nodes, false);
        }
      } catch (e) {
        console.warn('Funnel sync error on delete:', e);
      }

      setToastType?.('success');
      setToastMessage('Тариф удалён');
      setTariffToDelete(null);
    } catch (err) {
      setToastType?.('error');
      setToastMessage(err instanceof Error ? err.message : 'Не удалось удалить тариф');
    } finally {
      setIsDeleting(false);
    }
  };

  const handleOpenCreate = () => {
    setSelectedTariff(null);
    setIsEditorOpen(true);
  };

  const handleOpenEdit = (tariff: TariffItem) => {
    setSelectedTariff(tariff);
    setIsEditorOpen(true);
  };

  return (
    <div className="w-full max-w-6xl mx-auto flex flex-col gap-6 pb-20">
      {/* 1. Header */}
      <PageHeader
        kicker="Тарифы"
        tone="blue"
        title="Тарифы и продукты"
        hint={`${bot.name} · Продукты, цены и выдача доступов`}
        action={
          <button
            type="button"
            onClick={handleOpenCreate}
            className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-primary px-3.5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover"
          >
            <Plus className="size-3.5" />
            Создать тариф
          </button>
        }
      />


      {/* 3. Catalog Grid or Loading / Empty state */}
      {isLoading ? (
        <div className="flex min-h-[300px] w-full items-center justify-center">
          <Loader2 className="size-8 animate-spin text-primary" />
        </div>
      ) : tariffs.length === 0 ? (
        /* Empty State */
        <div className="flex min-h-[340px] flex-col items-center justify-center rounded-2xl border border-dashed border-border bg-card/50 p-8 text-center">
          <div className="mb-4 flex size-14 items-center justify-center rounded-2xl bg-primary/10 text-primary">
            <Layers className="size-7" />
          </div>
          <h3 className="text-lg font-bold text-foreground">Нет созданных тарифов</h3>
          <p className="mt-1.5 max-w-md text-sm text-fg-secondary">
            Создайте первый тариф, чтобы настроить платную подписку или разовую оплату за доступ к
            материалам и закрытым сообществам.
          </p>
          <button
            type="button"
            onClick={handleOpenCreate}
            className="mt-5 inline-flex h-10 items-center gap-2 rounded-xl bg-primary px-4 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover"
          >
            <Plus className="size-3.5" />
            Создать тариф
          </button>
        </div>
      ) : (
        /* Responsive 3-column Catalog Grid */
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
          {tariffs.map((tariff) => {
            const isSubscription = tariff.paymentType === 'subscription';

            return (
              <div
                key={tariff.id}
                className={`group relative flex flex-col rounded-2xl border border-border bg-card p-4 sm:p-6 shadow-xs transition-all hover:border-primary hover:shadow-lg ${
                  !tariff.isActiveInFunnel ? 'opacity-85 hover:opacity-100' : ''
                }`}
              >
                <div className="flex flex-1 flex-col space-y-3 sm:space-y-4">
                  {/* Top Row: Status pill & Sales mode badge */}
                  <div className="space-y-1.5 sm:space-y-2">
                    <div className="flex items-center justify-between">
                      {tariff.isActiveInFunnel ? (
                        <span className="flex items-center gap-1.5 rounded-full bg-success-soft px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-success">
                          <span className="size-1.5 rounded-full bg-success" />В воронке
                        </span>
                      ) : (
                        <span className="flex items-center gap-1.5 rounded-full bg-amber-500/10 border border-amber-500/25 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wider text-amber-500 dark:text-amber-400">
                          <span className="size-1.5 rounded-full bg-amber-500" />
                          Не продаётся
                        </span>
                      )}

                      {tariff.salesMode === 'auto' && (
                        <span className="rounded-md border border-primary/20 bg-primary/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-primary">
                          Автопродажа
                        </span>
                      )}
                      {tariff.salesMode === 'application' && (
                        <span className="rounded-md border border-border bg-muted px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-fg-secondary">
                          По заявкам
                        </span>
                      )}
                      {tariff.salesMode === 'hybrid' && (
                        <span className="rounded-md border border-purple-500/20 bg-purple-500/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-purple-600 dark:text-purple-400">
                          Гибрид
                        </span>
                      )}
                    </div>

                    {/* Title */}
                    <h3 className="text-base sm:text-lg font-bold leading-snug text-foreground">
                      {tariff.name}
                    </h3>

                    {/* Description preview */}
                    {tariff.description && stripTelegramHtml(tariff.description) && (
                      <p className="text-xs text-fg-secondary line-clamp-2 leading-relaxed">
                        {stripTelegramHtml(tariff.description)}
                      </p>
                    )}
                  </div>

                  {/* Price Section */}
                  <div className="flex flex-wrap items-baseline gap-2">
                    <span className="font-accent tabular-nums text-xl sm:text-2xl font-bold text-foreground">
                      {formatNumber(tariff.price)} ₽
                    </span>
                    {isSubscription && (
                      <span className="text-xs sm:text-sm text-fg-secondary">
                        {getPeriodSuffix(tariff.billingPeriod)}
                      </span>
                    )}
                    {Boolean(tariff.oldPrice) && (
                      <span className="font-accent tabular-nums text-xs sm:text-sm text-fg-tertiary line-through">
                        {formatNumber(tariff.oldPrice)} ₽
                      </span>
                    )}
                    <span className="inline-flex rounded-md bg-muted px-1.5 sm:px-2 py-0.5 text-[10px] sm:text-[11px] font-medium text-fg-secondary">
                      {isSubscription ? 'Подписка' : 'Разовый платёж'}
                    </span>
                  </div>

                  {/* Divider */}
                  <div className="my-0.5 h-px w-full bg-border" />

                  {/* Deliverables Section */}
                  <div className="space-y-2 sm:space-y-3">
                    <div className="text-[10px] font-bold uppercase tracking-widest text-fg-tertiary">
                      Выдача доступа
                    </div>

                    {tariff.deliverables && tariff.deliverables.length > 0 ? (
                      tariff.deliverables.map((del) => {
                        const deliveryBadge = tariffDeliveryBadge(del, bot.platform);
                        const formattedSize =
                          del.fileSizeFormatted ||
                          (del.fileSize ? formatNumber(Math.round(del.fileSize / 1024)) + ' КБ' : undefined);

                        return (
                          <div
                            key={del.id}
                            className="flex items-center gap-2 text-xs text-fg-secondary"
                          >
                            {del.type === 'channel' && (
                              <Megaphone className="size-3.5 sm:size-4 shrink-0 text-fg-tertiary" />
                            )}
                            {del.type === 'group' && (
                              <Users className="size-3.5 sm:size-4 shrink-0 text-fg-tertiary" />
                            )}
                            {del.type === 'file' && (
                              (() => {
                                const fileInfo = getFileTypeInfo(del.fileName || del.title);
                                return (
                                  <span className={`inline-flex items-center justify-center rounded px-1 py-0.5 text-[8px] font-bold shrink-0 ${fileInfo.badgeBg} ${fileInfo.badgeText}`}>
                                    {fileInfo.extension}
                                  </span>
                                );
                              })()
                            )}
                            {del.type === 'link' && (
                              <Link2 className="size-3.5 sm:size-4 shrink-0 text-fg-tertiary" />
                            )}

                            <span className="truncate">
                              {del.title}
                              {deliveryBadge && (
                                <span className="text-fg-tertiary"> · {deliveryBadge}</span>
                              )}
                              {del.type === 'file' && formattedSize && (
                                <span className="text-fg-tertiary">
                                  {' '}
                                  ({formattedSize})
                                </span>
                              )}
                            </span>
                          </div>
                        );
                      })
                    ) : (
                      <div className="text-xs italic text-fg-tertiary">
                        Доступ не настроен
                      </div>
                    )}
                  </div>
                </div>

                {/* Divider */}
                <div className="my-3 sm:my-4 h-px w-full bg-border" />

                {/* Footer: Buyers count & actions */}
                <div className="flex shrink-0 items-center justify-between">
                  <div className="flex items-center gap-1 text-xs text-fg-secondary">
                    <span className="font-accent tabular-nums font-bold text-foreground">
                      {tariff.buyersCount || 0}
                    </span>{' '}
                    {pluralizeBuyers(tariff.buyersCount || 0)}
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleOpenEdit(tariff)}
                      className="flex size-8 sm:size-9 items-center justify-center rounded-xl border border-border text-fg-secondary transition-all hover:border-primary hover:bg-muted hover:text-primary"
                      title="Редактировать"
                    >
                      <Pencil className="size-4 sm:size-[18px]" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setTariffToDelete(tariff)}
                      className="flex size-8 sm:size-9 items-center justify-center rounded-xl border border-border text-danger transition-all hover:border-danger hover:bg-danger-soft"
                      title="Удалить"
                    >
                      <Trash2 className="size-4 sm:size-[18px]" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Editor Modal */}
      <TariffEditorModal
        isOpen={isEditorOpen}
        onClose={() => setIsEditorOpen(false)}
        onSave={handleSaveTariff}
        tariff={selectedTariff}
        botId={bot.id}
        platform={bot.platform}
      />

      {/* Delete Confirmation Dialog */}
      {tariffToDelete && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-xs">
          <div className="w-full max-w-sm rounded-2xl border border-border bg-card p-6 shadow-2xl text-foreground">
            <div className="mb-4 flex size-12 items-center justify-center rounded-xl bg-danger-soft text-danger">
              <AlertTriangle className="size-6" />
            </div>
            <h3 className="text-lg font-bold">Удалить тариф?</h3>
            <p className="mt-2 text-sm text-fg-secondary">
              Вы уверены, что хотите удалить тариф «{tariffToDelete.name}»? Это действие нельзя отменить.
            </p>
            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                onClick={() => setTariffToDelete(null)}
                disabled={isDeleting}
                className="h-10 rounded-xl px-4 text-sm font-medium text-fg-secondary hover:bg-muted"
              >
                Отмена
              </button>
              <button
                type="button"
                onClick={handleConfirmDelete}
                disabled={isDeleting}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-danger px-4 text-sm font-medium text-white hover:bg-danger/90 disabled:opacity-50"
              >
                {isDeleting ? <Loader2 className="size-4 animate-spin" /> : null}
                Удалить
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
