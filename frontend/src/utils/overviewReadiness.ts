import type { FunnelNode } from '../types';

/** Whether offers in the visible flow are set up for paid, automatic checkout. */
export function hasOnlinePaidOffer(payment?: FunnelNode): boolean {
  if (!payment || payment.paymentMode === 'application') return false;
  return (payment.tariffs ?? []).some(tariff => {
    const price = Number(String(tariff.price).replace(/\s/g, '').replace(',', '.'));
    return price > 0 && tariff.salesMode !== 'application';
  });
}
