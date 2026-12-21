// BotFlow deliberately supports a smaller subset than the MAX platform.
// The backend checks the bytes, actual MP3 duration and bot ownership.
export type MaxMediaKind = 'photo' | 'video' | 'audio' | 'document';
export const MAX_STEP_ACCEPT = 'image/jpeg,image/png,video/mp4,application/pdf,text/plain,.jpg,.jpeg,.png,.mp4,.pdf,.txt';
export const MAX_BROADCAST_ACCEPT = MAX_STEP_ACCEPT + ',audio/mpeg,.mp3';
export const MAX_STEP_HINT = 'JPG, PNG, MP4 или один PDF/TXT. До 10 МБ на файл.';
const formats: Record<string, [MaxMediaKind, string]> = {
  jpg: ['photo','image/jpeg'], jpeg: ['photo','image/jpeg'], png: ['photo','image/png'],
  mp4: ['video','video/mp4'], mp3: ['audio','audio/mpeg'],
  pdf: ['document','application/pdf'], txt: ['document','text/plain'],
};
export function maxFileKind(name: string): MaxMediaKind | undefined {
  const ext = name.toLowerCase().split('.').pop() || '';
  return Object.hasOwn(formats, ext) ? formats[ext][0] : undefined;
}
export function maxSelectionIssue(files: readonly File[], existing: readonly MaxMediaKind[],
                                  scope: 'broadcast' | 'step' | 'payment', hasButton: boolean) {
  const kinds = [...existing];
  for (const f of files) {
    if (!f.size) return 'Файл пуст. Выберите другой файл.';
    if (f.size > 10 * 1024 * 1024) return 'Для MAX размер каждого файла не должен превышать 10 МБ.';
    if (Array.from(f.name).length > 200) return 'Сократите имя файла до 200 символов.';
    const ext = f.name.toLowerCase().split('.').pop() || '';
    const spec = Object.hasOwn(formats, ext) ? formats[ext] : undefined;
    if (!f.name.includes('.') || !spec || (scope === 'payment' && spec[0] !== 'photo')) {
      if (scope === 'payment') return 'В блок оплаты MAX можно добавить только фото JPG или PNG.';
      return scope === 'step' ? MAX_STEP_HINT : 'Выберите JPG, PNG, MP4, MP3, PDF или TXT.';
    }
    const mime = f.type.toLowerCase().split(';')[0].trim();
    if (mime && mime !== 'application/octet-stream' && mime !== spec[1] && !(spec[0] === 'audio' && mime === 'audio/mp3')) {
      return 'Формат файла не соответствует его расширению.';
    }
    kinds.push(spec[0]);
  }
  if (kinds.includes('audio') && (scope !== 'broadcast' || hasButton)) {
    return 'MP3 можно отправить в рассылке без кнопки. Для сообщения с кнопкой выберите другой файл.';
  }
  if (kinds.length > 1 && (kinds.includes('audio') || kinds.includes('document'))) {
    return 'MP3, PDF и TXT отправляются по одному. Уберите другие вложения или создайте отдельное сообщение.';
  }
  return kinds.length > 10 ? 'В одно сообщение можно добавить до 10 фото или видео.' : null;
}
