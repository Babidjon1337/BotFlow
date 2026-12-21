import { FileText, Image, Play } from 'lucide-react';

export function MaxStoredMedia({ type, name, compact }: { type?: 'photo' | 'video' | 'document' | null; name?: string; compact?: boolean }) {
  const label = type === 'document' ? 'Документ' : type === 'video' ? 'Видео' : 'Фото';
  const Icon = type === 'document' ? FileText : type === 'video' ? Play : Image;
  // No provider URL or preview fetch: MAX provided a reusable attachment, not a local file.
  return <span title={name || label} className={compact
    ? 'flex w-full min-w-0 flex-col items-center gap-1 px-1 text-[10px]'
    : 'flex min-w-0 items-center gap-2 rounded-lg bg-[var(--color-surface-2)] p-2 text-xs'}>
    <Icon size={16} aria-hidden="true" />
    <span className="max-w-full truncate">{name || label}</span>
    <span className="shrink-0 text-[var(--color-foreground-tertiary)]">MAX</span>
  </span>;
}
