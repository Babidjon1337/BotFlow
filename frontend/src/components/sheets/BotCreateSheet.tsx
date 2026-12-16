import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { Check, LockKeyhole, Workflow, X } from 'lucide-react';
import type { BotPlatform } from '../../types';
import { useViewportHeight } from '../../hooks';
import { PlatformGlyph } from '../common/platform';
import { useAppState } from '../../providers/AppStateProvider';
import { Button } from '../ui/button';

interface BotCreateSheetProps {
  onClose: () => void;
  onCreate: (botData: { displayName: string; platform: BotPlatform }) => Promise<void>;
  onError?: (message: string) => void;
  onBusyChange?: (busy: boolean) => void;
}

type TelegramWebApp = {
  BackButton?: { show: () => void; hide: () => void; onClick: (handler: () => void) => void; offClick: (handler: () => void) => void };
  HapticFeedback?: { notificationOccurred: (type: 'success' | 'error' | 'warning') => void };
};

const platforms = [
  { id: 'telegram', title: 'Telegram', description: 'Токен от @BotFather. Подходит для платного доступа к закрытым группам и каналам.' },
  { id: 'max', title: 'MAX', description: 'Токен из кабинета MAX. Доступ в закрытые каналы бот не выдаёт.' },
] as const;

export const BotCreateSheet = ({ onClose, onCreate, onError, onBusyChange }: BotCreateSheetProps) => {
  const titleId = useId();
  const platformHelpId = useId();
  const nameInputId = useId();
  const [name, setName] = useState('');
  const [platform, setPlatform] = useState<BotPlatform | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const viewportHeight = useViewportHeight();
  const reducedMotion = useReducedMotion();
  const { isAdmin } = useAppState();
  const closeRef = useRef<HTMLButtonElement>(null);
  const submitting = useRef(false);

  useEffect(() => {
    const previouslyFocused = document.activeElement;
    const frame = window.requestAnimationFrame(() => closeRef.current?.focus({ preventScroll: true }));
    return () => {
      window.cancelAnimationFrame(frame);
      if (previouslyFocused instanceof HTMLElement && previouslyFocused.isConnected) {
        previouslyFocused.focus({ preventScroll: true });
      }
    };
  }, []);

  useEffect(() => {
    const backButton = (window as Window & { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp?.BackButton;
    if (!backButton) return;
    const close = () => {
      if (!submitting.current) onClose();
    };
    backButton.show();
    backButton.onClick(close);
    return () => {
      backButton.offClick(close);
      backButton.hide();
    };
  }, [onClose]);

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      if (!submitting.current) onClose();
      return;
    }
    if (event.key !== 'Tab') return;
    const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), a[href]'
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

  const createBot = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const displayName = name.trim();
    if (submitting.current || !displayName || !platform) return;
    setError(null);
    if (!navigator.onLine) {
      setError('Нет подключения к интернету. Проверьте сеть и повторите.');
      return;
    }
    submitting.current = true;
    setIsCreating(true);
    onBusyChange?.(true);
    try {
      await onCreate({ displayName, platform });
      (window as Window & { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp?.HapticFeedback?.notificationOccurred('success');
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : 'Не удалось создать бота.';
      setError(message);
      onError?.(message);
    } finally {
      submitting.current = false;
      setIsCreating(false);
      onBusyChange?.(false);
    }
  };

  return (
    <>
      <motion.div
        aria-hidden="true"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        onClick={() => { if (!submitting.current) onClose(); }}
        className="fixed inset-0 z-[100] bg-[color:var(--overlay)]"
      />
      <div
        className="pointer-events-none fixed inset-x-0 top-0 z-[101] flex h-full items-end justify-center sm:items-center sm:p-4"
        style={{ height: viewportHeight ? `${viewportHeight}px` : '100dvh' }}
      >
        <motion.section
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
          onKeyDown={handleKeyDown}
          initial={{ opacity: 0, y: reducedMotion ? 0 : 12 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: reducedMotion ? 0 : 12 }}
          transition={{ duration: reducedMotion ? 0 : 0.18 }}
          className="pointer-events-auto flex h-full w-full flex-col overflow-hidden bg-card sm:h-auto sm:max-h-full sm:max-w-[560px] sm:rounded-[var(--radius-sheet)] sm:border sm:border-border sm:shadow-float"
        >
          <header className="relative shrink-0 border-b border-border px-4 pb-3 pt-[max(16px,env(safe-area-inset-top,0px))] sm:px-6 sm:pb-4">
            <h2 id={titleId} className="pr-12 text-title font-semibold">Создать бота</h2>
            <p className="mt-1 pr-12 text-body-sm text-fg-secondary">Сначала черновик. Сообщения и оплату настроите после создания.</p>
            <button type="button" ref={closeRef} onClick={onClose} disabled={isCreating} aria-label="Закрыть создание бота" className="absolute right-3 top-[max(8px,env(safe-area-inset-top,0px))] grid size-11 place-items-center rounded-xl text-fg-secondary hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-50">
              <X className="size-5" aria-hidden="true" />
            </button>
          </header>

          <form onSubmit={createBot} className="flex min-h-0 flex-1 flex-col" aria-busy={isCreating}>
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto overscroll-contain px-4 py-4 sm:px-6">
              <div>
                <label htmlFor={nameInputId} className="text-body-sm font-semibold">Название бота</label>
                <input
                  id={nameInputId}
                  name="displayName"
                  type="text"
                  required
                  maxLength={255}
                  disabled={isCreating}
                  autoComplete="off"
                  placeholder="Например, магазин одежды…"
                  value={name}
                  onChange={(event) => { setName(event.target.value); setError(null); }}
                  className="input mt-2 min-h-11 w-full text-base"
                />
                <p className="mt-1.5 text-meta text-fg-secondary">Это название видно в вашем кабинете BotFlow.</p>
              </div>

              <fieldset disabled={isCreating} aria-describedby={platformHelpId}>
                <legend className="text-body-sm font-semibold">Мессенджер</legend>
                <p id={platformHelpId} className="mt-1.5 flex items-start gap-1.5 text-meta text-fg-secondary">
                  <LockKeyhole className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                  После создания мессенджер изменить нельзя.
                </p>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  {platforms.map(({ id, title, description }) => (
                    <label key={id} className="flex min-w-0 cursor-pointer items-start gap-3 rounded-xl border border-border p-3 transition-colors hover:bg-muted has-checked:border-primary has-checked:bg-accent has-focus-visible:ring-2 has-focus-visible:ring-primary">
                      <input className="sr-only" type="radio" name="platform" value={id} checked={platform === id} required onChange={() => {setPlatform(id);setError(null);}} aria-label={title} aria-describedby={`${titleId}-${id}`} />
                      <span className="grid size-9 shrink-0 place-items-center rounded-lg border border-border bg-card" aria-hidden="true"><PlatformGlyph platform={id} size={22} /></span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center justify-between gap-2 text-body-sm font-semibold">
                          {title}
                          {platform === id ? <Check className="size-4 shrink-0 text-primary" aria-hidden="true" /> : <span className="size-4 shrink-0 rounded-full border border-border" aria-hidden="true" />}
                        </span>
                        <span id={`${titleId}-${id}`} className="mt-1 block text-meta leading-relaxed text-fg-secondary">{description}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>

              <div className="space-y-2">
                <h3 className="text-body-sm font-semibold">Сценарий</h3>
                <div className="flex min-w-0 items-start gap-3 rounded-xl border border-border bg-muted/40 p-3">
                  <Workflow className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <p className="text-body-sm font-semibold">Воронка продаж</p>
                    <p className="mt-1 text-meta leading-relaxed text-fg-secondary">Приветствие, кнопки и переход к заявке или оплате.</p>
                  </div>
                  <span className="rounded-full bg-card px-2 py-1 text-micro text-fg-secondary">Выбран</span>
                </div>
                <p className="text-meta text-fg-secondary">Отдельные шаблоны «Приём заявок» и «Mini App» пока недоступны.</p>
              </div>
            </div>

            <footer className="shrink-0 border-t border-border bg-card px-4 pb-[max(12px,env(safe-area-inset-bottom,0px))] pt-3 sm:px-6 sm:pb-4">
              {error && <p role="alert" className="mb-2 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-body-sm text-danger">{error}</p>}
              <Button type="submit" disabled={!name.trim() || !platform || isCreating} className="min-h-12 w-full">
                {isCreating ? 'Создаём черновик…' : 'Создать черновик'}
              </Button>
              <p className="mt-2 text-center text-meta text-fg-secondary">
                {isAdmin ? 'Для администратора списаний нет.' : 'Сейчас бесплатно. Стоимость будет указана перед запуском.'}
                <br />Создавая бота, вы принимаете условия{' '}
                <a href="/legal/offer" target="_blank" rel="noreferrer" className="font-medium text-primary underline-offset-2 hover:underline">публичной оферты</a>.
              </p>
            </footer>
          </form>
        </motion.section>
      </div>
    </>
  );
};
