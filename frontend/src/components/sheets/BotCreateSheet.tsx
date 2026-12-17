import { useEffect, useId, useRef, useState, type CSSProperties, type FormEvent, type KeyboardEvent } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { Check, LockKeyhole, Workflow, X } from 'lucide-react';
import type { BotPlatform } from '../../types';
import { useSheetViewport } from '../../hooks';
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
  { id: 'telegram', title: 'Telegram', description: 'Доступ в закрытые группы и каналы.' },
  { id: 'max', title: 'MAX', description: 'В закрытые каналы — вручную.' },
] as const;

export const BotCreateSheet = ({ onClose, onCreate, onError, onBusyChange }: BotCreateSheetProps) => {
  const titleId = useId();
  const platformHelpId = useId();
  const nameInputId = useId();
  const [name, setName] = useState('');
  const [platform, setPlatform] = useState<BotPlatform | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { height: viewportHeight, top: viewportTop } = useSheetViewport();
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
        className="pointer-events-none fixed inset-x-0 z-[101] flex items-end justify-center pt-[max(8px,calc(max(env(safe-area-inset-top,0px),var(--tg-content-safe-area-inset-top,0px))_-_var(--sheet-viewport-top)_+_8px))] sm:items-center sm:p-4"
        style={{
          height: viewportHeight > 0 ? viewportHeight : '100dvh',
          top: viewportTop,
          '--sheet-viewport-top': viewportTop + 'px',
        } as CSSProperties}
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
          className="pointer-events-auto flex max-h-full w-full flex-col overflow-hidden rounded-t-[var(--radius-sheet)] border-t border-border bg-card shadow-float sm:max-w-[560px] sm:rounded-[var(--radius-sheet)] sm:border"
        >
          <header className="flex min-h-13 shrink-0 items-center justify-between gap-2 border-b border-border px-4 sm:px-6">
            <h2 id={titleId} className="text-title font-semibold">Создать бота</h2>
            <button type="button" ref={closeRef} onClick={onClose} disabled={isCreating} aria-label="Закрыть создание бота" className="-mr-1 grid size-11 shrink-0 place-items-center rounded-xl text-fg-secondary hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary disabled:opacity-50">
              <X className="size-5" aria-hidden="true" />
            </button>
          </header>

          <form onSubmit={createBot} className="flex min-h-0 flex-[0_1_auto] flex-col" aria-busy={isCreating}>
            <div className="min-h-0 flex-[0_1_auto] space-y-2.5 overflow-y-auto overscroll-contain px-4 py-2.5 sm:space-y-4 sm:px-6 sm:py-4">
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
                  className="input mt-1.5 min-h-11 w-full text-base"
                />
              </div>

              <fieldset disabled={isCreating} aria-describedby={platformHelpId}>
                <legend className="text-body-sm font-semibold">Мессенджер</legend>
                <p id={platformHelpId} className="mt-1.5 flex items-start gap-1.5 text-meta text-fg-secondary">
                  <LockKeyhole className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                  Поменять после создания нельзя.
                </p>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  {platforms.map(({ id, title, description }) => (
                    <label key={id} className="flex min-h-11 min-w-0 cursor-pointer flex-col gap-1.5 rounded-xl border border-border p-2.5 transition-colors hover:bg-muted has-checked:border-primary has-checked:bg-accent has-focus-visible:ring-2 has-focus-visible:ring-primary">
                      <input className="sr-only" type="radio" name="platform" value={id} checked={platform === id} required onChange={() => {setPlatform(id);setError(null);}} aria-label={title} aria-describedby={titleId + '-' + id} />
                      <span className="flex min-w-0 items-center gap-1.5">
                        <span className="grid size-6 shrink-0 place-items-center rounded-md border border-border bg-card" aria-hidden="true"><PlatformGlyph platform={id} size={16} /></span>
                        <span className="min-w-0 flex-1 text-body-sm font-semibold">{title}</span>
                        {platform === id ? <Check className="size-3.5 shrink-0 text-primary" aria-hidden="true" /> : <span className="size-3.5 shrink-0 rounded-full border border-border" aria-hidden="true" />}
                      </span>
                      <span id={titleId + '-' + id} className="text-meta text-fg-secondary">{description}</span>
                    </label>
                  ))}
                </div>
              </fieldset>

              <div className="flex min-w-0 items-start gap-2.5 rounded-xl border border-border bg-muted/40 p-2.5">
                <Workflow className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <h3 className="text-body-sm font-semibold">Сценарий: воронка продаж</h3>
                  <p className="mt-0.5 text-meta text-fg-secondary max-[359px]:sr-only">Приветствие, заявка или оплата.</p>
                </div>
              </div>
            </div>

            <footer className="shrink-0 border-t border-border bg-card px-4 pb-[max(8px,env(safe-area-inset-bottom,0px),var(--tg-content-safe-area-inset-bottom,0px))] pt-2.5 sm:px-6 sm:pb-4">
              {error && <p role="alert" className="mb-2 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-body-sm text-danger">{error}</p>}
              <Button type="submit" disabled={!name.trim() || !platform || isCreating} className="min-h-11 w-full">
                {isCreating ? 'Создаём черновик…' : 'Создать черновик'}
              </Button>
              <p className="mt-2 text-center text-xs leading-4 text-fg-secondary">
                {isAdmin ? 'Для администратора списаний нет.' : 'Черновик бесплатный.'}
                <br />Создавая бота, вы принимаете{' '}
                <a href="/legal/offer" target="_blank" rel="noreferrer" className="font-medium text-primary underline-offset-2 hover:underline">оферту</a>.
              </p>
            </footer>
          </form>
        </motion.section>
      </div>
    </>
  );
};
