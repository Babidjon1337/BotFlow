import type { BotPlatform } from '../types';
import type { TariffDeliverable } from '../types/tariff';

export const MAX_GROUP_DELIVERY_LABEL = 'Автодобавление в группу (MAX)';
export const MAX_LINK_DELIVERY_LABEL = 'Обычная ссылка';
export const MAX_CHANNEL_UNSUPPORTED_LABEL = 'Автовыдача в канал MAX недоступна';
export const MAX_GROUP_DELIVERY_HELP =
  'После подтверждения оплаты бот попробует добавить покупателя и проверит участие в MAX. При отказе выдача не завершится: бот попробует сообщить об ожидании.';
export const MAX_LINK_DELIVERY_HELP =
  'Бот отправит указанную ссылку после подтверждения оплаты. Её можно переслать. ' +
  'Для закрытого канала используйте ссылку с заявками: одобряйте их и снимайте доступ по окончании подписки вручную. ' +
  'Если выбрана и группа, ссылка придёт только после подтверждения участия, а не вместо него.';

export function tariffDeliveryBadge(
  deliverable: Pick<TariffDeliverable, 'type' | 'chatType' | 'accessNote'>,
  platform?: BotPlatform,
): string | undefined {
  if (platform !== 'max') return deliverable.accessNote ? '1 вход' : undefined;
  if (deliverable.type === 'channel' || (deliverable.type === 'group' && deliverable.chatType === 'channel')) {
    return MAX_CHANNEL_UNSUPPORTED_LABEL;
  }
  if (deliverable.type === 'group') return MAX_GROUP_DELIVERY_LABEL;
  if (deliverable.type === 'link') return MAX_LINK_DELIVERY_LABEL;
}

export function confirmedPaymentNotice(tariffName: string, platform?: BotPlatform): string {
  if (platform === 'max') {
    return `Платёж за тариф «${tariffName}» подтверждён. Результат выдачи проверьте в сообщениях бота.`;
  }
  return `Тариф «${tariffName}» уже активирован. Электронный чек отправлен на указанную почту.`;
}
