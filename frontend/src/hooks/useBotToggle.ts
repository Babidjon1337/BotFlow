import { useState } from 'react';
import { useAppState } from '../providers/AppStateProvider';
import { useAlert } from '../components/AlertProvider';
import type { BotConfig } from '../types';
import { mapApiBot } from '../services/botMapper';

export const useBotToggle = () => {
  const { appState, setAppState, setToastMessage, setToastType, setActiveTab } = useAppState();
  const { showAlert, showConfirm } = useAlert();
  const [isToggling, setIsToggling] = useState<Record<string, boolean>>({});

  const toggleBot = async (bot: BotConfig) => {
    const botKey = String(bot.id);
    if (isToggling[botKey]) return; // Prevent double clicks
    const newStatus = bot.status === 'active' ? 'inactive' : 'active';
    
    if (newStatus === 'active' && String(appState.activeBot?.id) === botKey && appState.isDirty) {
      showAlert({
        title: 'Сначала сохраните воронку',
        message: 'У бота есть несохранённые изменения. Сохраните их перед запуском, чтобы бот использовал актуальный сценарий.',
        type: 'warning',
        confirmText: 'Понятно',
      });
      return;
    }

    const subscriptionUntil = bot.subscriptionEndsAt ? new Date(bot.subscriptionEndsAt).getTime() : 0;
    const dedicatedEntitlementIsCurrent = bot.subscriptionStatus === 'active' && subscriptionUntil > Date.now();
    const needsPaidActivation = newStatus === 'active'
      && !appState.isAdmin
      && appState.billingEnabled
      && !bot.hasLifetimeLicense
      && appState.subscriptionStatus !== 'active'
      && !dedicatedEntitlementIsCurrent;
    if (needsPaidActivation) {
      const { apiService } = await import('../services/api');
      try {
        const billing = await apiService.getBillingStatus();
        if (!billing.has_saved_payment_method) {
          showConfirm({
            title: 'Сначала оплатите подписку',
            message: 'Откройте раздел «Подписка», проверьте сумму и оплатите первый период. После успешной оплаты бот можно запустить.',
            type: 'warning',
            confirmText: 'Открыть подписку',
            cancelText: 'Позже',
            onConfirm: () => setActiveTab('subscription'),
          });
          return;
        }
        const amount = bot.subscriptionAmountRub ?? 990;
        showConfirm({
          type: 'warning',
          title: `Оплатить и запустить «${bot.name}»?`,
          message: `Сейчас будет списано ${amount.toLocaleString('ru-RU')} ₽ за 30 дней. Следующее автосписание — только пока бот включён. Если выключить его к дате продления, списания не будет. Продолжая, вы подтверждаете условия публичной оферты.`,
          confirmText: `Списать ${amount.toLocaleString('ru-RU')} ₽`,
          cancelText: 'Отмена',
          onConfirm: () => void (async () => {
            setIsToggling(prev => ({ ...prev, [botKey]: true }));
            try {
              const result = await apiService.activateBotWithSavedCard(bot.id, amount, true);
              if (result.status === 'payment_pending') {
                setToastType('success');
                setToastMessage('Платёж обрабатывается. После подтверждения снова нажмите «Запустить».');
                return;
              }
              const response = await apiService.getBots();
              const refreshedBots = response.bots.map(mapApiBot);
              setAppState(prev => ({
                ...prev,
                bots: refreshedBots,
                activeBot: prev.activeBot && String(prev.activeBot.id) === botKey
                  ? refreshedBots.find(item => String(item.id) === botKey) ?? prev.activeBot
                  : prev.activeBot,
              }));
              setToastType('success');
              setToastMessage('Оплата подтверждена, бот запущен.');
            } catch (error) {
              setToastType('error');
              setToastMessage(error instanceof Error ? error.message : 'Не удалось оплатить и запустить бота.');
            } finally {
              setIsToggling(prev => ({ ...prev, [botKey]: false }));
            }
          })(),
        });
      } catch (error) {
        setToastType('error');
        setToastMessage(error instanceof Error ? error.message : 'Не удалось проверить сохранённую карту.');
      }
      return;
    }

    setIsToggling(prev => ({ ...prev, [botKey]: true }));
    try {
      const { apiService } = await import('../services/api');
      const result = await apiService.toggleBot(bot.id, newStatus === 'active' ? 'start' : 'stop');
      const actualStatus: 'active' | 'inactive' = result.botStatus === 'active' ? 'active' : 'inactive';
      let refreshedBots: BotConfig[] | null = null;
      try {
        const response = await apiService.getBots();
        refreshedBots = response.bots.map(mapApiBot);
      } catch (refreshError) {
        console.warn('Bot list refresh after toggle failed', refreshError);
      }

      const tg = (window as Window & { Telegram?: { WebApp?: { HapticFeedback?: { notificationOccurred: (type: 'success') => void } } } }).Telegram?.WebApp;
      tg?.HapticFeedback?.notificationOccurred('success');

      setAppState(prev => {
        const targetBotId = String(bot.id);
        const updatedBots: BotConfig[] = (refreshedBots ?? prev.bots).map(item =>
          String(item.id) === targetBotId ? { ...item, status: actualStatus } : item
        );
        let updatedActiveBot: BotConfig | null = prev.activeBot;
        if (prev.activeBot && String(prev.activeBot.id) === targetBotId) {
          const fresh = refreshedBots?.find(item => String(item.id) === targetBotId);
          updatedActiveBot = {
            ...prev.activeBot,
            ...(fresh || {}),
            id: targetBotId,
            status: actualStatus,
          };
        }
        return {
          ...prev,
          bots: updatedBots,
          activeBot: updatedActiveBot,
        };
      });

      if (result.warning) {
        showAlert({
          title: 'Бот запущен в тестовом режиме',
          message: result.warning,
          type: 'warning',
          confirmText: 'Понятно',
        });
        setToastType('success');
        setToastMessage('Бот запущен (демо-режим оплаты)');
      } else {
        setToastType('success');
        setToastMessage(newStatus === 'active' ? 'Бот успешно запущен' : 'Бот остановлен');
      }
    } catch (error: unknown) {
      setToastType('error');
      const errorMsg = error instanceof Error
        ? error.message
        : (newStatus === 'active' ? 'Не удалось запустить бота' : 'Не удалось остановить бота');
      setToastMessage(errorMsg);
      showAlert({
        title: newStatus === 'active' ? 'Не удалось запустить бота' : 'Не удалось остановить бота',
        message: errorMsg,
        type: 'danger',
        confirmText: 'Понятно',
        cancelText: '',
      });
    } finally {
      setIsToggling(prev => ({ ...prev, [botKey]: false }));
    }
  };

  return { toggleBot, isToggling };
};
