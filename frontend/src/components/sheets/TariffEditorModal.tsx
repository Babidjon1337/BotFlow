import { useState, useEffect, useRef, useCallback, type ChangeEvent } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  X,
  Plus,
  Megaphone,
  Users,
  FileText,
  Link2,
  RefreshCw,
  AlertCircle,
  Loader2,
  Zap,
  UserCheck,
  Layers,
  ArrowLeft,
} from 'lucide-react';
import type {
  TariffItem,
  TariffDeliverable,
  PaymentType,
  SalesMode,
  BillingPeriod,
} from '../../types/tariff';
import type { BotPlatform, NodeMediaAsset } from '../../types';
import { apiService } from '../../services/api';
import { TariffDescriptionEditor } from '../TariffDescriptionEditor';
import {
  formatBillingPeriod,
  parsePeriodIntoUnitAndValue,
  buildBillingPeriod,
} from '../../utils/tariffMappers';
import {
  MAX_CHANNEL_UNSUPPORTED_LABEL,
  MAX_GROUP_DELIVERY_HELP,
  MAX_GROUP_DELIVERY_LABEL,
  MAX_LINK_DELIVERY_HELP,
  MAX_LINK_DELIVERY_LABEL,
  tariffDeliveryBadge,
} from '../../utils/tariffDeliveryLabels';
import { getMediaFilesFromClipboard } from '../../utils/clipboardMedia';
import { getFileTypeInfo } from '../common/DocumentThumbnail';
import { ALLOWED_MEDIA_ACCEPT, validateMediaFile } from '../../utils/mediaValidation';

interface ConnectedChat {
  id: string;
  chatId: string;
  title: string;
  chatType: 'channel' | 'group' | 'supergroup';
}

interface TariffEditorModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSave: (tariff: TariffItem) => Promise<void> | void;
  tariff?: TariffItem | null;
  botId: string;
  platform?: BotPlatform;
}

let deliverableCounter = 0;
function createDeliverableId(): string {
  deliverableCounter += 1;
  return `del_${Date.now()}_${deliverableCounter}`;
}

function formatFileSize(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 КБ';
  if (bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
}

const BILLING_PRESETS = [
  { id: '1_week', label: '1 нед', value: 1, unit: 'week' as const },
  { id: '4_weeks', label: '4 нед', value: 4, unit: 'week' as const },
  { id: '6_weeks', label: '6 нед', value: 6, unit: 'week' as const },
  { id: '1_month', label: '1 мес', value: 1, unit: 'month' as const },
  { id: '3_months', label: '3 мес', value: 3, unit: 'month' as const },
  { id: '1_year', label: '1 год', value: 12, unit: 'month' as const },
];

function isPresetSelected(presetId: string, currentPeriod: string): boolean {
  if (!currentPeriod) return false;
  if (presetId === currentPeriod) return true;
  if (presetId === '1_week') {
    return currentPeriod === 'week' || currentPeriod === '1_week' || currentPeriod === '7_days' || currentPeriod === '7_day';
  }
  if (presetId === '4_weeks') {
    return currentPeriod === '4_weeks' || currentPeriod === '4_week' || currentPeriod === '28_days' || currentPeriod === '28_day';
  }
  if (presetId === '6_weeks') {
    return currentPeriod === '6_weeks' || currentPeriod === '6_week' || currentPeriod === '42_days' || currentPeriod === '42_day';
  }
  if (presetId === '1_month') {
    return currentPeriod === 'month' || currentPeriod === '1_month' || currentPeriod === '30_days' || currentPeriod === '30_day';
  }
  if (presetId === '3_months') {
    return currentPeriod === '3months' || currentPeriod === '3_months' || currentPeriod === '3_month' || currentPeriod === '90_days' || currentPeriod === '90_day';
  }
  if (presetId === '1_year') {
    return currentPeriod === 'year' || currentPeriod === '1_year' || currentPeriod === '12_months' || currentPeriod === '12_month' || currentPeriod === '365_days' || currentPeriod === '365_day';
  }
  return false;
}

const SALES_MODES: {
  id: SalesMode;
  label: string;
  icon: typeof Zap;
  description: string;
}[] = [
  {
    id: 'auto',
    label: 'Автопродажа',
    icon: Zap,
    description:
      'Онлайн-касса · Автоматический приём онлайн-платежей через ЮKassa или Robokassa. Если цена 0 ₽ — мгновенная бесплатная автовыдача без кассы.',
  },
  {
    id: 'application',
    label: 'Через менеджера',
    icon: UserCheck,
    description:
      'Без кассы · Идеально для оплаты переводом на карту или консультаций. Бот показывает цену и кнопку связи с менеджером (или заявку владельцу). Подключение кассы не требуется.',
  },
  {
    id: 'hybrid',
    label: 'Гибрид',
    icon: Layers,
    description:
      'Две кнопки: моментальная онлайн-оплата картой через кассу + связь с менеджером.',
  },
];

interface TariffEditorFormProps {
  onClose: () => void;
  onSave: (tariff: TariffItem) => Promise<void> | void;
  tariff?: TariffItem | null;
  botId: string;
  platform?: BotPlatform;
}

function TariffEditorForm({
  onClose,
  onSave,
  tariff,
  botId,
  platform,
}: TariffEditorFormProps) {
  const isMax = platform === 'max';
  const platformLabel = isMax ? 'MAX' : 'Telegram';
  const isEditing = Boolean(tariff);

  const [name, setName] = useState(tariff?.name || '');
  const [description, setDescription] = useState(tariff?.description || '');
  const [price, setPrice] = useState(
    tariff?.price !== undefined && tariff.price !== null ? String(tariff.price) : ''
  );
  const [oldPrice, setOldPrice] = useState(tariff?.oldPrice ? String(tariff.oldPrice) : '');
  const [paymentType, setPaymentType] = useState<PaymentType>(tariff?.paymentType || 'subscription');
  const [billingPeriod, setBillingPeriod] = useState<BillingPeriod>(tariff?.billingPeriod || '1_month');
  const [customValue, setCustomValue] = useState<number>(() => {
    return parsePeriodIntoUnitAndValue(tariff?.billingPeriod || '1_month').value;
  });
  const [customUnit, setCustomUnit] = useState<'day' | 'week' | 'month'>(() => {
    return parsePeriodIntoUnitAndValue(tariff?.billingPeriod || '1_month').unit;
  });
  const [isCustomMode, setIsCustomMode] = useState<boolean>(() => {
    const period = tariff?.billingPeriod || '1_month';
    return !BILLING_PRESETS.some((p) => isPresetSelected(p.id, period));
  });
  const [salesMode, setSalesMode] = useState<SalesMode>(tariff?.salesMode || 'auto');
  const [isActiveInFunnel, setIsActiveInFunnel] = useState(tariff?.isActiveInFunnel !== false);
  const [managerUrl, setManagerUrl] = useState<string>(tariff?.managerUrl || '');
  const [buttonText, setButtonText] = useState<string>(tariff?.buttonText || '');
  const [mediaType, setMediaType] = useState<'photo' | 'video' | 'document' | null>(tariff?.mediaType || null);
  const [mediaFileId, setMediaFileId] = useState<string | null>(tariff?.mediaFileId || null);
  const [mediaAssetId, setMediaAssetId] = useState<string | null>(tariff?.mediaAssetId || null);
  const [mediaAssets, setMediaAssets] = useState<NodeMediaAsset[]>(() => {
    if (tariff?.mediaAssets && tariff.mediaAssets.length > 0) {
      return [...tariff.mediaAssets];
    }
    if (tariff?.mediaAssetId && tariff?.mediaFileId) {
      return [
        {
          mediaAssetId: tariff.mediaAssetId,
          mediaFileId: tariff.mediaFileId,
          mediaType: tariff.mediaType || 'photo',
        },
      ];
    }
    return [];
  });

  const [deliverables, setDeliverables] = useState<TariffDeliverable[]>(() =>
    tariff?.deliverables ? [...tariff.deliverables] : []
  );

  useEffect(() => {
    setName(tariff?.name || '');
    setDescription(tariff?.description || '');
    setPrice(tariff?.price !== undefined && tariff.price !== null ? String(tariff.price) : '');
    setOldPrice(tariff?.oldPrice ? String(tariff.oldPrice) : '');
    setPaymentType(tariff?.paymentType || 'subscription');
    const parsed = parsePeriodIntoUnitAndValue(tariff?.billingPeriod || '1_month');
    setCustomValue(parsed.value);
    setCustomUnit(parsed.unit);
    setBillingPeriod(tariff?.billingPeriod || '1_month');
    setSalesMode(tariff?.salesMode || 'auto');
    setIsActiveInFunnel(tariff?.isActiveInFunnel !== false);
    setManagerUrl(tariff?.managerUrl || '');
    setButtonText(tariff?.buttonText || '');
    setMediaType(tariff?.mediaType || null);
    setMediaFileId(tariff?.mediaFileId || null);
    setMediaAssetId(tariff?.mediaAssetId || null);
    setDeliverables(tariff?.deliverables ? [...tariff.deliverables] : []);
    const initialAssets: NodeMediaAsset[] =
      tariff?.mediaAssets && tariff.mediaAssets.length > 0
        ? [...tariff.mediaAssets]
        : tariff?.mediaAssetId && tariff?.mediaFileId
        ? [
            {
              mediaAssetId: tariff.mediaAssetId,
              mediaFileId: tariff.mediaFileId,
              mediaType: tariff.mediaType || 'photo',
            },
          ]
        : [];
    setMediaAssets(initialAssets);
  }, [tariff]);

  // Deliverables Sub-Modal State
  const [isDeliverableModalOpen, setIsDeliverableModalOpen] = useState(false);
  const [pickerStep, setPickerStep] = useState<'menu' | 'channel' | 'group' | 'link'>('menu');
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Connected Chats
  const [connectedChats, setConnectedChats] = useState<ConnectedChat[]>([]);
  const [isLoadingChats, setIsLoadingChats] = useState(false);
  const [chatLoadError, setChatLoadError] = useState<string | null>(null);

  // Custom link sub-view
  const [linkTitle, setLinkTitle] = useState('');
  const [linkUrl, setLinkUrl] = useState('');
  const [linkError, setLinkError] = useState('');

  // File upload state
  const [isUploadingFile, setIsUploadingFile] = useState(false);

  // Validation
  const [formError, setFormError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<{
    name?: string;
    price?: string;
    oldPrice?: string;
  }>({});
  const [pendingMedia, setPendingMedia] = useState(0);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Close on Escape key
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (isDeliverableModalOpen) {
          setIsDeliverableModalOpen(false);
          setPickerStep('menu');
        } else {
          onClose();
        }
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose, isDeliverableModalOpen]);

  // Load connected chats
  const loadConnectedChats = async () => {
    if (!botId) return;
    setIsLoadingChats(true);
    setChatLoadError(null);
    try {
      const res = await apiService.getConnectedChats(botId);
      setConnectedChats(Array.isArray(res?.chats) ? (res.chats as ConnectedChat[]) : []);
    } catch (err) {
      setChatLoadError(err instanceof Error ? err.message : 'Не удалось загрузить чаты');
    } finally {
      setIsLoadingChats(false);
    }
  };

  const handleOpenDeliverablesModal = () => {
    setPickerStep('menu');
    setIsDeliverableModalOpen(true);
  };

  const handleSelectChatType = (type: 'channel' | 'group') => {
    setPickerStep(type);
    void loadConnectedChats();
  };

  const handleSelectChat = (chat: ConnectedChat) => {
    const isChannel = chat.chatType === 'channel';
    if (deliverables.some((d) => d.chatId === chat.chatId)) {
      setFormError(`Этот ${isChannel ? 'канал' : 'чат'} уже добавлен в выдачу этого тарифа`);
      setIsDeliverableModalOpen(false);
      setPickerStep('menu');
      return;
    }
    const newDeliverable: TariffDeliverable = {
      id: createDeliverableId(),
      type: isChannel ? 'channel' : 'group',
      title: `${isChannel ? 'Канал' : 'Чат'} «${chat.title}»`,
      chatId: chat.chatId,
      chatType: chat.chatType,
      accessNote: isMax ? undefined : 'Персональная ссылка (1 вход)',
    };
    setDeliverables((prev) => [...prev, newDeliverable]);
    setIsDeliverableModalOpen(false);
    setPickerStep('menu');
  };

  const handleFileClick = () => {
    setIsDeliverableModalOpen(false);
    setPickerStep('menu');
    fileInputRef.current?.click();
  };

  const handleFileChange = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;

    const val = validateMediaFile(file);
    if (!val.valid) {
      setFormError(val.error || 'Недопустимый формат файла');
      if (fileInputRef.current) fileInputRef.current.value = '';
      return;
    }

    setIsUploadingFile(true);
    setFormError(null);
    try {
      const res = await apiService.uploadTariffFile(botId, file);
      const newDeliverable: TariffDeliverable = {
        id: createDeliverableId(),
        type: 'file',
        title: file.name,
        fileName: file.name,
        fileSize: file.size,
        fileSizeFormatted: formatFileSize(file.size),
        fileUrl: res.filePath || res.url,
      };
      setDeliverables((prev) => [...prev, newDeliverable]);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Не удалось загрузить файл');
    } finally {
      setIsUploadingFile(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleAddLink = () => {
    const trimmedUrl = linkUrl.trim();
    if (!trimmedUrl) {
      setLinkError('Введите ссылку');
      return;
    }
    if (!trimmedUrl.startsWith('http://') && !trimmedUrl.startsWith('https://')) {
      setLinkError('Ссылка должна начинаться с http:// или https://');
      return;
    }
    const title = linkTitle.trim() || trimmedUrl;
    const newDeliverable: TariffDeliverable = {
      id: createDeliverableId(),
      type: 'link',
      title,
      url: trimmedUrl,
    };
    setDeliverables((prev) => [...prev, newDeliverable]);
    setLinkTitle('');
    setLinkUrl('');
    setLinkError('');
    setIsDeliverableModalOpen(false);
    setPickerStep('menu');
  };

  const handleRemoveDeliverable = (id: string) => {
    setDeliverables((prev) => prev.filter((d) => d.id !== id));
  };

  const handleUploadLargeMedia = async (_file?: File) => {
    if (!botId) return;
    const tariffId = tariff?.id || 'new';
    try {
      const session = await apiService.createMediaUploadSession(botId, `tariff:${tariffId}`);
      const tg = (window as any).Telegram?.WebApp;
      if (tg?.openTelegramLink) {
        tg.openTelegramLink(session.deepLink);
      } else {
        window.open(session.deepLink, '_blank');
      }
      setFormError(null);

      const applyAssets = (
        assets: Array<{
          mediaAssetId: string;
          mediaFileId: string;
          mediaType: 'photo' | 'video' | 'document';
        }>
      ) => {
        setMediaAssets((prev) => {
          const existingIds = new Set(prev.map((a) => a.mediaAssetId));
          const newItems: NodeMediaAsset[] = assets
            .filter((a) => !existingIds.has(a.mediaAssetId))
            .map((a) => ({
              mediaAssetId: a.mediaAssetId,
              mediaFileId: a.mediaFileId,
              mediaType: a.mediaType,
            }));
          if (newItems.length > 0) {
            const merged = [...prev, ...newItems].slice(-10);
            setMediaType(merged[0].mediaType);
            setMediaFileId(merged[0].mediaFileId);
            setMediaAssetId(merged[0].mediaAssetId);
            return merged;
          }
          return prev;
        });
      };

      // Subscribe to SSE event for upload completion
      const { eventStream } = await import('../../services/eventStream');
      let isDone = false;
      const unsub = eventStream.subscribe<{
        sessionId: string;
        nodeId: string;
        mediaAssets: Array<{ mediaAssetId: string; mediaFileId: string; mediaType: 'photo' | 'video' | 'document' }>;
      }>('media:upload_completed', (data) => {
        if (data.sessionId !== session.sessionId || data.nodeId !== `tariff:${tariffId}`) return;
        if (data.mediaAssets?.length) {
          isDone = true;
          applyAssets(data.mediaAssets);
        }
        unsub();
      });

      let attempts = 0;
      const pollTimer = setInterval(async () => {
        if (isDone || attempts > 10) {
          clearInterval(pollTimer);
          unsub();
          return;
        }
        attempts += 1;
        try {
          const status = await apiService.getMediaUploadSession(botId, session.sessionId);
          if (status.isCompleted && Array.isArray(status.mediaAssets) && status.mediaAssets.length > 0) {
            isDone = true;
            clearInterval(pollTimer);
            unsub();
            applyAssets(status.mediaAssets);
          }
        } catch {
          // ignore
        }
      }, 3000);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Не удалось открыть бота для загрузки');
    }
  };

  const handleUploadTariffMedia = useCallback(async (file: File) => {
    if (!botId) return;
    if (isMax && (!/\.(?:jpe?g|png)$/i.test(file.name) || !file.size || file.size > 10 * 1024 * 1024)) {
      setFormError('Для MAX выберите фото JPG или PNG до 10 МБ.');
      return;
    }
    const val = validateMediaFile(file);
    if (!val.valid) {
      setFormError(val.error || 'Недопустимый формат файла');
      return;
    }
    if (file.size > 50 * 1024 * 1024) {
      void handleUploadLargeMedia(file);
      return;
    }
    setPendingMedia(n => n + 1);
    try {
      const tariffId = tariff?.id || 'new';
      const media = await apiService.uploadBotMedia(
        botId,
        `tariff:${tariffId}`,
        file
      );
      setMediaAssets((prev) => {
        const uploadedItem: NodeMediaAsset = {
          mediaFileId: media.fileId,
          mediaAssetId: media.id,
          mediaType: (media.mediaType as 'photo' | 'video' | 'document') || val.mediaType,
          fileName: (media as any).fileName || file.name,
        };

        const combined = [
          ...prev.filter((a) => a.mediaAssetId !== media.id),
          uploadedItem,
        ];
        if (media.mediaAssets && media.mediaAssets.length > 0) {
          for (const sAsset of media.mediaAssets as NodeMediaAsset[]) {
            if (!combined.some((a) => a.mediaAssetId === sAsset.mediaAssetId)) {
              combined.unshift(sAsset);
            }
          }
        }
        const newAssets = combined.slice(-10);

        if (newAssets.length > 0) {
          setMediaType(newAssets[0].mediaType);
          setMediaFileId(newAssets[0].mediaFileId);
          setMediaAssetId(newAssets[0].mediaAssetId);
        }
        return newAssets;
      });
      setFormError(null);
    } catch (err: any) {
      if (!isMax && (file.size > 20 * 1024 * 1024 || /размер|слишком|large|413|entity too large/i.test(err?.message || ""))) {
        void handleUploadLargeMedia(file);
        return;
      }
      setFormError(err instanceof Error ? err.message : 'Не удалось загрузить медиа');
    } finally {
      setPendingMedia(n => n - 1);
    }
  }, [botId, tariff?.id, isMax]);

  useEffect(() => {
    const handleGlobalPaste = async (e: ClipboardEvent) => {
      if (e.defaultPrevented) return;
      const mediaFiles = getMediaFilesFromClipboard(e);
      if (mediaFiles.length === 0) return;

      e.preventDefault();
      e.stopPropagation();
      for (const file of mediaFiles) {
        await handleUploadTariffMedia(file);
      }
    };

    window.addEventListener('paste', handleGlobalPaste);
    return () => window.removeEventListener('paste', handleGlobalPaste);
  }, [handleUploadTariffMedia]);

  const handleRemoveMedia = (assetIdToRemove?: string) => {
    if (assetIdToRemove && mediaAssets.length > 0) {
      const remaining = mediaAssets.filter((a) => a.mediaAssetId !== assetIdToRemove);
      setMediaAssets(remaining);
      if (remaining.length > 0) {
        setMediaType(remaining[0].mediaType);
        setMediaFileId(remaining[0].mediaFileId);
        setMediaAssetId(remaining[0].mediaAssetId);
        return;
      }
    }
    setMediaAssets([]);
    setMediaType(null);
    setMediaFileId(null);
    setMediaAssetId(null);
  };

  const handleReorderMedia = (newAssets: NodeMediaAsset[]) => {
    setMediaAssets(newAssets);
    if (newAssets.length > 0) {
      setMediaType(newAssets[0].mediaType);
      setMediaFileId(newAssets[0].mediaFileId);
      setMediaAssetId(newAssets[0].mediaAssetId);
    }
  };

  const handleSubmit = async () => {
    setFormError(null);
    const newErrors: { name?: string; price?: string; oldPrice?: string } = {};

    const trimmedName = name.trim();
    if (!trimmedName) {
      newErrors.name = 'Укажите название тарифа';
    }

    const trimmedPrice = price.trim();
    const parsedPrice = parseFloat(trimmedPrice.replace(/\s+/g, ''));
    if (!trimmedPrice || isNaN(parsedPrice) || parsedPrice < 0) {
      newErrors.price = 'Укажите стоимость (0 — для бесплатной автовыдачи)';
    }

    const parsedOldPrice = oldPrice.trim()
      ? parseFloat(oldPrice.replace(/\s+/g, ''))
      : null;

    if (parsedOldPrice !== null && !isNaN(parsedPrice) && parsedOldPrice <= parsedPrice) {
      newErrors.oldPrice = 'Старая цена должна быть больше текущей стоимости';
    }

    if (Object.keys(newErrors).length > 0) {
      setFieldErrors(newErrors);
      setFormError('Пожалуйста, заполните обязательные поля, выделенные красным');
      return;
    }
    setFieldErrors({});

    const payload: TariffItem = {
      id: tariff?.id || `t_${Date.now()}`,
      name: trimmedName,
      description: description.trim() || undefined,
      price: parsedPrice,
      oldPrice: parsedOldPrice,
      paymentType,
      billingPeriod: paymentType === 'subscription' ? billingPeriod : undefined,
      salesMode,
      isActiveInFunnel,
      managerUrl: managerUrl.trim() || null,
      buttonText: buttonText.trim() || null,
      mediaType: mediaAssets.length > 0 ? (mediaAssets[0].mediaType as 'photo' | 'video' | 'document') : mediaType,
      mediaFileId: mediaAssets.length > 0 ? mediaAssets[0].mediaFileId : mediaFileId,
      mediaAssetId: mediaAssets.length > 0 ? mediaAssets[0].mediaAssetId : mediaAssetId,
      mediaAssets,
      buyersCount: tariff?.buyersCount || 0,
      revenue: tariff?.revenue || 0,
      deliverables,
      createdAt: tariff?.createdAt,
      updatedAt: new Date().toISOString(),
    };

    setIsSubmitting(true);
    try {
      await onSave(payload);
      onClose();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Ошибка при сохранении тарифа');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[140] flex flex-col bg-background sm:bg-black/60 sm:items-center sm:justify-center sm:p-4 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <motion.div
        initial={{ opacity: 0, y: 30 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: 30 }}
        transition={{ duration: 0.2, ease: 'easeOut' }}
        className="flex h-full w-full flex-col overflow-hidden bg-card sm:h-auto sm:max-h-[92vh] sm:max-w-3xl sm:rounded-[20px] sm:border sm:border-border sm:shadow-2xl"
      >
        {/* Modal Header */}
        <div className="sticky top-0 z-10 flex shrink-0 items-center justify-between border-b border-border bg-card px-4 py-3 sm:px-6 sm:py-4">
          <div className="flex items-center gap-2 min-w-0">
            <button
              type="button"
              onClick={onClose}
              className="flex items-center gap-1 text-sm font-medium text-fg-secondary hover:text-foreground sm:hidden -ml-1 pr-1.5"
            >
              <ArrowLeft className="size-5" />
              <span>Назад</span>
            </button>
            <h2 className="truncate text-base sm:text-lg font-bold text-foreground">
              {isEditing ? `Редактирование: ${tariff?.name}` : 'Создание нового тарифа'}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="hidden sm:flex size-8 shrink-0 items-center justify-center rounded-full text-fg-secondary transition-colors hover:bg-muted hover:text-foreground"
          >
            <X className="size-5" />
          </button>
        </div>

        {/* Modal Content */}
        <div className="flex-1 space-y-5 sm:space-y-6 overflow-y-auto p-4 sm:p-6 text-foreground">
          {formError && (
            <div className="flex items-center gap-2 rounded-xl border border-danger/30 bg-danger-soft p-3 text-xs font-medium text-danger">
              <AlertCircle className="size-4 shrink-0" />
              <span>{formError}</span>
            </div>
          )}

          {/* 1. Name & Prices Grid */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-12">
            <div className="sm:col-span-6">
              <label className="mb-2 flex h-5 items-center text-sm font-semibold text-foreground">
                Название тарифа <span className="ml-1 text-danger">*</span>
              </label>
              <input
                type="text"
                value={name}
                onChange={(e) => {
                  setName(e.target.value);
                  if (fieldErrors.name && e.target.value.trim()) {
                    setFieldErrors((prev) => ({ ...prev, name: undefined }));
                  }
                }}
                placeholder="например, VIP-клуб с наставничеством"
                className={`h-10 w-full rounded-xl border px-3.5 text-sm text-foreground placeholder:text-fg-tertiary focus:outline-none transition-all ${
                  fieldErrors.name
                    ? 'border-danger bg-danger/5 ring-1 ring-danger'
                    : 'border-border bg-card focus:border-primary focus:ring-1 focus:ring-primary'
                }`}
              />
              {fieldErrors.name && (
                <p className="mt-1 flex items-center gap-1 text-xs text-danger font-medium">
                  <AlertCircle className="size-3.5 shrink-0" />
                  {fieldErrors.name}
                </p>
              )}
            </div>
            <div className="sm:col-span-3">
              <label className="mb-2 flex h-5 items-center text-sm font-semibold text-foreground">
                Цена, ₽ <span className="ml-1 text-danger">*</span>
              </label>
              <input
                type="text"
                value={price}
                onChange={(e) => {
                  const val = e.target.value.replace(/[^\d\s]/g, '');
                  setPrice(val);
                  if (fieldErrors.price && val.trim() !== '') {
                    setFieldErrors((prev) => ({ ...prev, price: undefined }));
                  }
                }}
                placeholder="0"
                className={`font-accent tabular-nums h-10 w-full rounded-xl border px-3.5 text-sm text-foreground placeholder:text-fg-tertiary focus:outline-none transition-all ${
                  fieldErrors.price
                    ? 'border-danger bg-danger/5 ring-1 ring-danger'
                    : 'border-border bg-card focus:border-primary focus:ring-1 focus:ring-primary'
                }`}
              />
              {fieldErrors.price ? (
                <p className="mt-1 flex items-center gap-1 text-xs text-danger font-medium">
                  <AlertCircle className="size-3.5 shrink-0" />
                  {fieldErrors.price}
                </p>
              ) : (
                <p className="mt-1 text-[11px] text-fg-tertiary">0 — бесплатно</p>
              )}
            </div>
            <div className="sm:col-span-3">
              <label className="mb-2 flex h-5 items-center text-sm font-semibold text-fg-secondary whitespace-nowrap">
                Старая цена, ₽{' '}
                <span className="ml-1 text-xs font-normal text-fg-tertiary">(зачёрк.)</span>
              </label>
              <input
                type="text"
                value={oldPrice}
                onChange={(e) => {
                  const val = e.target.value.replace(/[^\d\s]/g, '');
                  setOldPrice(val);
                  if (fieldErrors.oldPrice) {
                    setFieldErrors((prev) => ({ ...prev, oldPrice: undefined }));
                  }
                }}
                placeholder="2 990"
                className={`font-accent tabular-nums h-10 w-full rounded-xl border px-3.5 text-sm text-foreground placeholder:text-fg-tertiary focus:outline-none transition-all ${
                  fieldErrors.oldPrice
                    ? 'border-danger bg-danger/5 ring-1 ring-danger'
                    : 'border-border bg-card focus:border-primary focus:ring-1 focus:ring-primary'
                }`}
              />
              {fieldErrors.oldPrice && (
                <p className="mt-1 flex items-center gap-1 text-xs text-danger font-medium">
                  <AlertCircle className="size-3.5 shrink-0" />
                  {fieldErrors.oldPrice}
                </p>
              )}
            </div>
          </div>

          {/* 2. Description (Formatted Telegram Rich Text + Photo/Video) */}
          <div className="space-y-1.5">
            <label className="block text-sm font-semibold text-foreground">
              Описание тарифа{' '}
              <span className="text-xs font-normal text-fg-tertiary">
                {isMax ? "(можно добавить фото)" : "(можно добавить фото или видео)"}
              </span>
            </label>
            <TariffDescriptionEditor
              value={description}
              onChange={setDescription}
              botId={botId}
              mediaFileId={mediaFileId}
              mediaAssetId={mediaAssetId}
              mediaType={mediaType}
              mediaAssets={mediaAssets}
              onUploadMedia={handleUploadTariffMedia}
              maxPhotosOnly={isMax}
              mediaButtonLabel="Фото тарифа"
              onUploadLargeMedia={isMax ? undefined : handleUploadLargeMedia}
              onRemoveMedia={handleRemoveMedia}
              onReorderMedia={handleReorderMedia}
              placeholder="Опишите, что входит в тариф..."
              helperText={`Клиент увидит описание при выборе тарифа в ${platformLabel}`}
              mediaHint={isMax ? "Фото до оплаты · JPG или PNG до 10 МБ" : "Фото или видео в предложении до оплаты"}
            />
          </div>

          {/* 3. Payment Type & Recurring Period */}
          <div className="space-y-3">
            <label className="block text-sm font-semibold text-foreground">
              Условия оплаты
            </label>
            <div className="flex rounded-xl bg-muted p-1">
              <button
                type="button"
                onClick={() => setPaymentType('one_time')}
                className={`flex-1 rounded-lg py-2 text-xs font-semibold transition-all ${
                  paymentType === 'one_time'
                    ? 'bg-card text-foreground shadow-xs'
                    : 'text-fg-secondary hover:text-foreground'
                }`}
              >
                Разовый платёж
              </button>
              <button
                type="button"
                onClick={() => setPaymentType('subscription')}
                className={`flex-1 rounded-lg py-2 text-xs font-semibold transition-all ${
                  paymentType === 'subscription'
                    ? 'bg-card text-primary shadow-xs'
                    : 'text-fg-secondary hover:text-foreground'
                }`}
              >
                Регулярная подписка
              </button>
            </div>

            {paymentType === 'subscription' && (
              <div className="rounded-xl border border-border/80 bg-muted/20 p-3 space-y-2.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-foreground">Период списания</span>
                  <span className="text-primary font-medium">
                    {formatBillingPeriod(billingPeriod).label}
                    {!String(billingPeriod).includes('day') && (
                      <span className="text-fg-tertiary ml-1.5 font-normal">
                        ({formatBillingPeriod(billingPeriod).daysDesc})
                      </span>
                    )}
                  </span>
                </div>

                {/* Presets and Custom Chips */}
                <div className="flex flex-wrap gap-1.5">
                  {BILLING_PRESETS.map((p) => {
                    const isSelected = !isCustomMode && isPresetSelected(p.id, billingPeriod);
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => {
                          setIsCustomMode(false);
                          setBillingPeriod(p.id);
                          setCustomValue(p.value);
                          setCustomUnit(p.unit);
                        }}
                        className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all ${
                          isSelected
                            ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                            : 'bg-card border border-border text-fg-secondary hover:text-foreground hover:border-border-strong'
                        }`}
                      >
                        {p.label}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    onClick={() => {
                      setIsCustomMode(true);
                      setBillingPeriod(buildBillingPeriod(customValue || 1, customUnit));
                    }}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all ${
                      isCustomMode
                        ? 'bg-primary text-primary-foreground font-semibold shadow-xs'
                        : 'bg-card border border-border text-fg-secondary hover:text-foreground hover:border-border-strong'
                    }`}
                  >
                    Свой срок
                  </button>
                </div>

                {/* Inline custom interval row */}
                {isCustomMode && (
                  <div className="flex items-center gap-2 pt-2 border-t border-border/40 text-xs">
                    <span className="text-fg-secondary shrink-0">Каждые:</span>
                    <input
                      id="custom-period-val"
                      type="number"
                      min={1}
                      max={365}
                      value={customValue || ''}
                      onChange={(e) => {
                        const val = parseInt(e.target.value, 10);
                        const safeVal = isNaN(val) ? 1 : Math.max(1, Math.min(365, val));
                        setCustomValue(safeVal);
                        setBillingPeriod(buildBillingPeriod(safeVal, customUnit));
                      }}
                      className="h-8 w-16 rounded-lg border border-border bg-card text-center font-bold text-sm text-foreground focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
                      placeholder="1"
                    />
                    <div className="inline-flex rounded-lg border border-border bg-muted/60 p-0.5 shrink-0">
                      {(['day', 'week', 'month'] as const).map((unit) => {
                        const unitLabels = { day: 'дней', week: 'недель', month: 'месяцев' };
                        const isUnitSelected = customUnit === unit;
                        return (
                          <button
                            key={unit}
                            type="button"
                            onClick={() => {
                              setCustomUnit(unit);
                              setBillingPeriod(buildBillingPeriod(customValue || 1, unit));
                            }}
                            className={`px-2.5 py-1 text-xs rounded-md transition-all ${
                              isUnitSelected
                                ? 'bg-card text-foreground font-semibold shadow-xs'
                                : 'text-fg-secondary hover:text-foreground'
                            }`}
                          >
                            {unitLabels[unit]}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 4. Sales Mode */}
          <div className="space-y-2.5">
            <label className="block text-sm font-semibold text-foreground">
              Способ продажи тарифа
            </label>
            <div className="grid grid-cols-3 gap-2">
              {SALES_MODES.map((m) => {
                const isSelected = salesMode === m.id;
                const Icon = m.icon;
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => setSalesMode(m.id)}
                    className={`flex items-center justify-center gap-1.5 rounded-xl border px-2 py-2.5 text-xs font-semibold transition-all ${
                      isSelected
                        ? 'border-primary bg-primary/10 text-primary shadow-xs'
                        : 'border-border bg-card text-fg-secondary hover:border-border-strong hover:text-foreground'
                    }`}
                  >
                    <Icon className="size-3.5 shrink-0" />
                    <span className="truncate">{m.label}</span>
                  </button>
                );
              })}
            </div>
            <div className="rounded-xl border border-border/60 bg-muted/40 p-3 text-xs leading-relaxed text-fg-secondary">
              {SALES_MODES.find((m) => m.id === salesMode)?.description}
            </div>

            {salesMode === 'application' && (
              <div className="rounded-xl border border-primary/25 bg-primary/5 p-3 text-xs leading-relaxed text-fg-secondary">
                <span className="font-semibold text-primary">💡 Касса не требуется:</span> вы можете указать любую стоимость (например, 1 500 ₽). Клиент увидит тариф и кнопку связи для перевода на карту или консультации. Бот запускается в работу сразу!
              </div>
            )}

            {salesMode === 'auto' && (price.trim() === '0' || price.trim() === '') && (
              <div className="rounded-xl border border-success/25 bg-success/5 p-3 text-xs leading-relaxed text-fg-secondary">
                <span className="font-semibold text-success">🎁 Бесплатная автовыдача:</span> при цене 0 ₽ бот мгновенно выдаст клиенту доступ без онлайн-кассы по кнопке «Получить доступ».
              </div>
            )}
          </div>

          {/* 4b. Manager URL (shown when sales mode requires manager contact) */}
          {(salesMode === 'application' || salesMode === 'hybrid') && (
            <div className="space-y-1.5">
              <label className="block text-sm font-semibold text-foreground">
                Ссылка на менеджера{' '}
                <span className="text-xs font-normal text-fg-tertiary">(необязательно)</span>
              </label>
              <input
                type="text"
                value={managerUrl}
                onChange={(e) => setManagerUrl(e.target.value)}
                placeholder={isMax ? "https://max.ru/…" : "@username или https://t.me/username"}
                className="h-10 w-full rounded-xl border border-border bg-card px-3.5 text-sm text-foreground placeholder:text-fg-tertiary focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
              />
              <p className="text-xs text-fg-secondary">
                {isMax ? 'Укажите полную ссылку, по которой клиент сможет связаться с менеджером.' : 'Укажите контакт для связи. Если оставить поле пустым, бот будет автоматически присылать вам заявки с контактами клиента и выбранным тарифом в личные сообщения Telegram.'}
              </p>
            </div>
          )}

          {/* 4c. Custom button text */}
          <div className="space-y-1.5">
            <label className="block text-sm font-semibold text-fg-secondary">
              Текст кнопки{' '}
              <span className="text-xs font-normal text-fg-tertiary">(необязательно)</span>
            </label>
            <input
              type="text"
              value={buttonText}
              onChange={(e) => setButtonText(e.target.value)}
              placeholder="Купить за ₽ / Оформить / Связаться..."
              className="h-10 w-full rounded-xl border border-border bg-card px-3.5 text-sm text-foreground placeholder:text-fg-tertiary focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary"
            />
          </div>

          {/* 5. Deliverables */}
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-foreground">
                Выдача доступа ({deliverables.length})
              </h3>
              <span className="text-xs text-fg-secondary">Что получит клиент</span>
            </div>

            {/* Hidden file input */}
            <input
              ref={fileInputRef}
              type="file"
              accept={ALLOWED_MEDIA_ACCEPT}
              className="hidden"
              onChange={handleFileChange}
            />

            {/* Existing Deliverables List */}
            {deliverables.length > 0 && (
              <div className="space-y-2">
                {deliverables.map((del) => {
                  const fileInfo = del.type === 'file' ? getFileTypeInfo(del.fileName || del.title) : null;

                  return (
                    <div
                      key={del.id}
                      className="flex items-center justify-between rounded-xl border border-border bg-card p-3 shadow-2xs"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        {del.type === 'file' && fileInfo ? (
                          <div
                            className={`flex size-8 shrink-0 items-center justify-center rounded-lg font-bold text-[9px] shadow-2xs ${fileInfo.badgeBg} ${fileInfo.badgeText}`}
                          >
                            {fileInfo.extension}
                          </div>
                        ) : (
                          <div className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                            {del.type === 'channel' && <Megaphone className="size-4" />}
                            {del.type === 'group' && <Users className="size-4" />}
                            {del.type === 'link' && <Link2 className="size-4" />}
                          </div>
                        )}
                        <div className="min-w-0">
                          <div className="truncate text-sm font-medium text-foreground">
                            {del.title}
                          </div>
                          <div className="truncate text-xs text-fg-secondary">
                            {del.type === 'channel' && (isMax ? MAX_CHANNEL_UNSUPPORTED_LABEL : 'Канал Telegram · персональная ссылка')}
                            {del.type === 'group' && (isMax ? tariffDeliveryBadge(del, platform) : 'Чат / Группа Telegram · персональная ссылка')}
                            {del.type === 'file' && `${fileInfo?.label || 'Файл'} ${del.fileSizeFormatted ? `· ${del.fileSizeFormatted}` : ''}`}
                            {del.type === 'link' && (isMax
                              ? `${MAX_LINK_DELIVERY_LABEL}${del.url ? ` · ${del.url}` : ''}`
                              : (del.url || 'Внешняя ссылка'))}
                          </div>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleRemoveDeliverable(del.id)}
                        className="ml-2 flex size-7 shrink-0 items-center justify-center rounded-lg text-fg-tertiary transition-colors hover:bg-danger-soft hover:text-danger"
                        title="Удалить выдачу"
                      >
                        <X className="size-4" />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
            {deliverables.length === 0 && (
              <div className="rounded-xl border border-dashed border-border/80 bg-muted/20 p-3 text-center text-xs text-fg-tertiary">
                {isMax ? 'Выберите автодобавление в закрытую группу MAX или отправку обычной ссылки. Автовыдачи в закрытый канал нет.' : 'Материалы ещё не добавлены. Добавьте закрытый канал, чат, файл или ссылку, которые получит клиент.'}
              </div>
            )}

            {/* Add Deliverable Trigger Button */}
            <button
              type="button"
              onClick={handleOpenDeliverablesModal}
              className="flex h-10 w-full items-center justify-center gap-2 rounded-xl border border-dashed border-border text-xs font-semibold text-primary transition-colors hover:bg-primary/5 focus:outline-none"
            >
              <Plus className="size-3.5" />
              Добавить выдачу доступа
            </button>

            {isUploadingFile && (
              <div className="flex items-center gap-2 text-xs text-primary">
                <Loader2 className="size-3.5 animate-spin" />
                <span>Загрузка файла...</span>
              </div>
            )}
          </div>

          {/* 6. Active in Funnel Toggle */}
          <div className="flex items-center justify-between rounded-xl border border-border bg-muted/40 p-4">
            <div>
              <div className="text-sm font-semibold text-foreground">
                Использовать в воронке продаж
              </div>
              <div className="text-xs text-fg-secondary">
                Тариф будет доступен клиентам на шаге выбора тарифов
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={isActiveInFunnel}
              onClick={() => setIsActiveInFunnel((prev) => !prev)}
              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                isActiveInFunnel ? 'bg-primary' : 'bg-muted-foreground/30'
              }`}
            >
              <span
                className={`pointer-events-none inline-block size-5 transform rounded-full bg-white shadow-sm ring-0 transition duration-200 ease-in-out ${
                  isActiveInFunnel ? 'translate-x-5' : 'translate-x-0'
                }`}
              />
            </button>
          </div>
        </div>

        {/* Modal Footer */}
        <div className="sticky bottom-0 z-10 flex shrink-0 items-center justify-end gap-2.5 border-t border-border bg-card sm:bg-muted/30 px-4 py-3 sm:px-6 sm:py-3.5">
          <button
            type="button"
            onClick={onClose}
            disabled={isSubmitting}
            className="hidden sm:inline-flex h-10 rounded-xl px-4 text-xs font-semibold text-fg-secondary transition-colors hover:bg-muted"
          >
            Отмена
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            disabled={isSubmitting || pendingMedia > 0}
            className="inline-flex h-10 w-full sm:w-auto items-center justify-center gap-2 rounded-xl bg-primary px-5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-primary-hover disabled:opacity-50"
          >
            {isSubmitting ? (
              <>
                <Loader2 className="size-3.5 animate-spin" />
                Сохранение...
              </>
            ) : (
              pendingMedia > 0 ? 'Загрузка вложения…' : 'Сохранить тариф'
            )}
          </button>
        </div>
      </motion.div>

      {/* ─── Deliverables Sub-Modal Overlay (Поверх окна) ─── */}
      <AnimatePresence>
        {isDeliverableModalOpen && (
          <div
            className="fixed inset-0 z-[150] flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
            onClick={(e) => {
              if (e.target === e.currentTarget) {
                setIsDeliverableModalOpen(false);
                setPickerStep('menu');
              }
            }}
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.95 }}
              transition={{ duration: 0.18 }}
              className="w-full max-w-md rounded-2xl border border-border bg-card p-5 shadow-2xl text-foreground"
            >
              {/* Menu Step */}
              {pickerStep === 'menu' && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-base font-bold text-foreground">
                        Добавить выдачу доступа
                      </h3>
                      <p className="text-xs text-fg-secondary mt-0.5">
                        Выберите, что получит клиент после оплаты или заявки
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setIsDeliverableModalOpen(false)}
                      className="flex size-7 items-center justify-center rounded-full text-fg-secondary hover:bg-muted"
                    >
                      <X className="size-4" />
                    </button>
                  </div>

                  <div className="space-y-2">
                    {!isMax && <button
                      type="button"
                      onClick={() => handleSelectChatType('channel')}
                      className="flex w-full items-center gap-3.5 rounded-xl border border-border p-3 text-left transition-all hover:border-primary hover:bg-primary/5 group"
                    >
                      <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                        <Megaphone className="size-4" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-semibold text-foreground group-hover:text-primary transition-colors">
                          Канал Telegram
                        </div>
                        <div className="text-xs text-fg-secondary">
                          Бот создаст персональную ссылку на 1 вход в закрытый канал
                        </div>
                      </div>
                    </button>}

                    {/* Group */}
                    <button
                      type="button"
                      onClick={() => handleSelectChatType('group')}
                      className="flex w-full items-center gap-3.5 rounded-xl border border-border p-3 text-left transition-all hover:border-primary hover:bg-primary/5 group"
                    >
                      <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-blue-500/10 text-blue-500">
                        <Users className="size-4" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-semibold text-foreground group-hover:text-primary transition-colors">
                          {isMax ? MAX_GROUP_DELIVERY_LABEL : 'Группа / Чат Telegram'}
                        </div>
                        <div className="text-xs text-fg-secondary">
                          {isMax ? MAX_GROUP_DELIVERY_HELP : 'Персональная пригласительная ссылка в закрытое сообщество'}
                        </div>
                      </div>
                    </button>

                    {!isMax && <button
                      type="button"
                      onClick={handleFileClick}
                      className="flex w-full items-center gap-3.5 rounded-xl border border-border p-3 text-left transition-all hover:border-primary hover:bg-primary/5 group"
                    >
                      <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-purple-500/10 text-purple-500">
                        <FileText className="size-4" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-semibold text-foreground group-hover:text-primary transition-colors">
                          Файл любого формата
                        </div>
                        <div className="text-xs text-fg-secondary">
                          PDF, чек-лист, таблица, архив с загрузкой с устройства
                        </div>
                      </div>
                    </button>}

                    {/* Link */}
                    <button
                      type="button"
                      onClick={() => setPickerStep('link')}
                      className="flex w-full items-center gap-3.5 rounded-xl border border-border p-3 text-left transition-all hover:border-primary hover:bg-primary/5 group"
                    >
                      <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-amber-500/10 text-amber-500">
                        <Link2 className="size-4" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <div className="text-sm font-semibold text-foreground group-hover:text-primary transition-colors">
                          {isMax ? MAX_LINK_DELIVERY_LABEL : 'Внешняя ссылка'}
                        </div>
                        <div className="text-xs text-fg-secondary">
                          {isMax ? MAX_LINK_DELIVERY_HELP : 'Ссылка на курс, Notion, Google Drive или личный кабинет'}
                        </div>
                      </div>
                    </button>
                  </div>
                </div>
              )}

              {/* Channel / Group Picker Step */}
              {(pickerStep === 'channel' || pickerStep === 'group') && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <button
                      type="button"
                      onClick={() => setPickerStep('menu')}
                      className="flex items-center gap-1 text-xs font-semibold text-fg-secondary hover:text-foreground"
                    >
                      <ArrowLeft className="size-3.5" />
                      Назад
                    </button>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={loadConnectedChats}
                        disabled={isLoadingChats}
                        className="flex items-center gap-1 text-xs text-primary hover:underline"
                      >
                        <RefreshCw className={`size-3 ${isLoadingChats ? 'animate-spin' : ''}`} />
                        Обновить
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setIsDeliverableModalOpen(false);
                          setPickerStep('menu');
                        }}
                        className="flex size-7 items-center justify-center rounded-full text-fg-secondary hover:bg-muted"
                      >
                        <X className="size-4" />
                      </button>
                    </div>
                  </div>

                  <div>
                    <h3 className="text-base font-bold text-foreground">
                      Выберите {pickerStep === 'channel' ? 'канал' : 'группу'}
                    </h3>
                    <p className="text-xs text-fg-secondary mt-0.5">
                      {isMax ? 'Бот MAX должен быть администратором закрытой группы с правом добавлять и удалять участников' : 'Бот должен быть администратором с правом приглашения'}
                    </p>
                  </div>

                  {isLoadingChats ? (
                    <div className="flex items-center justify-center py-8">
                      <Loader2 className="size-6 animate-spin text-primary" />
                    </div>
                  ) : chatLoadError ? (
                    <div className="text-xs text-danger p-3 rounded-xl bg-danger-soft">
                      {chatLoadError}
                    </div>
                  ) : (() => {
                    const availableChats = connectedChats.filter((c) =>
                      pickerStep === 'channel'
                        ? c.chatType === 'channel'
                        : c.chatType === 'group' || c.chatType === 'supergroup'
                    );

                    if (availableChats.length === 0) {
                      const isChannel = pickerStep === 'channel';
                      return (
                        <div className="space-y-3 rounded-xl border border-border bg-muted/30 p-4 text-xs text-fg-secondary">
                          <p className="font-semibold text-foreground">
                            Подключённые {isChannel ? 'каналы' : 'группы'} не найдены
                          </p>
                          <ol className="list-decimal pl-4 space-y-1">
                            <li>Откройте {isChannel ? 'канал' : isMax ? 'закрытую группу' : 'чат'} в {platformLabel}.</li>
                            <li>
                              Добавьте бота в администраторы с правом добавления участников.
                            </li>
                            <li>Нажмите кнопку «Обновить» выше.</li>
                          </ol>
                        </div>
                      );
                    }

                    return (
                      <div className="max-h-60 space-y-2 overflow-y-auto">
                        {availableChats.map((chat) => (
                          <button
                            key={chat.chatId}
                            type="button"
                            onClick={() => handleSelectChat(chat)}
                            className="flex w-full items-center justify-between rounded-xl border border-border p-3 text-left transition-colors hover:border-primary hover:bg-primary/5"
                          >
                            <span className="text-sm font-medium text-foreground truncate">
                              {chat.title}
                            </span>
                            <span className="text-xs font-semibold text-primary shrink-0 ml-2">
                              Выбрать →
                            </span>
                          </button>
                        ))}
                      </div>
                    );
                  })()}
                </div>
              )}

              {/* Link Step */}
              {pickerStep === 'link' && (
                <div className="space-y-4">
                  <div className="flex items-center justify-between">
                    <button
                      type="button"
                      onClick={() => setPickerStep('menu')}
                      className="flex items-center gap-1 text-xs font-semibold text-fg-secondary hover:text-foreground"
                    >
                      <ArrowLeft className="size-3.5" />
                      Назад
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setIsDeliverableModalOpen(false);
                        setPickerStep('menu');
                      }}
                      className="flex size-7 items-center justify-center rounded-full text-fg-secondary hover:bg-muted"
                    >
                      <X className="size-4" />
                    </button>
                  </div>

                  <div>
                    <h3 className="text-base font-bold text-foreground">
                      {isMax ? MAX_LINK_DELIVERY_LABEL : 'Добавить ссылку'}
                    </h3>
                    <p className="text-xs text-fg-secondary mt-0.5">
                      {isMax ? MAX_LINK_DELIVERY_HELP : 'Укажите название и адрес внешней ссылки'}
                    </p>
                  </div>

                  <div className="space-y-3">
                    <div>
                      <label className="block text-xs font-semibold text-foreground mb-1">
                        Название ссылки
                      </label>
                      <input
                        type="text"
                        value={linkTitle}
                        onChange={(e) => setLinkTitle(e.target.value)}
                        placeholder="например, База знаний или Личный кабинет"
                        className="h-10 w-full rounded-xl border border-border bg-card px-3 text-xs text-foreground focus:border-primary focus:outline-none"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-foreground mb-1">
                        URL ссылки <span className="text-danger">*</span>
                      </label>
                      <input
                        type="text"
                        value={linkUrl}
                        onChange={(e) => {
                          setLinkUrl(e.target.value);
                          if (linkError) setLinkError('');
                        }}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault();
                            handleAddLink();
                          }
                        }}
                        placeholder="https://example.com/course"
                        className="h-10 w-full rounded-xl border border-border bg-card px-3 text-xs text-foreground focus:border-primary focus:outline-none"
                      />
                      {linkError && (
                        <span className="mt-1 block text-xs text-danger">
                          {linkError}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex justify-end gap-2 pt-2">
                    <button
                      type="button"
                      onClick={() => setPickerStep('menu')}
                      className="h-9 rounded-xl px-3 text-xs font-semibold text-fg-secondary hover:bg-muted"
                    >
                      Отмена
                    </button>
                    <button
                      type="button"
                      onClick={handleAddLink}
                      className="h-9 rounded-xl bg-primary px-4 text-xs font-semibold text-white hover:bg-primary-hover shadow-xs"
                    >
                      Добавить
                    </button>
                  </div>
                </div>
              )}
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function TariffEditorModal({
  isOpen,
  onClose,
  onSave,
  tariff,
  botId,
  platform,
}: TariffEditorModalProps) {
  return (
    <AnimatePresence>
      {isOpen && (
        <TariffEditorForm
          key={`${botId}:${tariff?.id || 'new'}`}
          onClose={onClose}
          onSave={onSave}
          tariff={tariff}
          botId={botId}
          platform={platform}
        />
      )}
    </AnimatePresence>
  );
}
