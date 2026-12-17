import { useState, useEffect } from 'react';

type TelegramWebApp = {
  viewportHeight?: number;
  onEvent?: (event: 'viewportChanged', handler: () => void) => void;
  offEvent?: (event: 'viewportChanged', handler: () => void) => void;
};

export const useViewportHeight = () => {
  const [vh, setVh] = useState(window.innerHeight);

  useEffect(() => {
    const tg = (window as Window & { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp;
    
    const update = () => {
      setVh(tg?.viewportHeight || window.visualViewport?.height || window.innerHeight);
    };

    if (tg && tg.onEvent) {
      tg.onEvent('viewportChanged', update);
    }
    
    window.visualViewport?.addEventListener('resize', update);
    window.addEventListener('resize', update);
    
    update(); // initial sync

    return () => {
      if (tg && tg.offEvent) {
        tg.offEvent('viewportChanged', update);
      }
      window.visualViewport?.removeEventListener('resize', update);
      window.removeEventListener('resize', update);
    };
  }, []);

  return vh;
};

/** Position a sheet inside the visible WebView, even if Telegram still reports its expanded height while typing. */
export function useSheetViewport() {
  const [viewport, setViewport] = useState({ height: window.innerHeight, top: 0 });
  useEffect(() => {
    const tg = (window as Window & { Telegram?: { WebApp?: TelegramWebApp } }).Telegram?.WebApp;
    const visible = window.visualViewport;
    const update = () => {
      const height = Math.min(tg?.viewportHeight || window.innerHeight, visible?.height || window.innerHeight);
      const top = Math.max(0, visible?.offsetTop ?? 0);
      setViewport(previous => previous.height === height && previous.top === top ? previous : { height, top });
    };
    update();
    tg?.onEvent?.('viewportChanged', update);
    window.addEventListener('resize', update);
    visible?.addEventListener('resize', update);
    visible?.addEventListener('scroll', update);
    return () => {
      tg?.offEvent?.('viewportChanged', update);
      window.removeEventListener('resize', update);
      visible?.removeEventListener('resize', update);
      visible?.removeEventListener('scroll', update);
    };
  }, []);
  return viewport;
}
