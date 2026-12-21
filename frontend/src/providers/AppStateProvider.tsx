/* eslint-disable react-refresh/only-export-components */
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { FunnelNode, TabType, AppState, SheetType } from '../types';
import { INITIAL_BLOCKS } from '../constants';
import { mapApiBot } from '../services/botMapper';
import { normalizeFunnelNodes } from '../services/funnelNormalizer';

interface AppContextType {
  appState: AppState;
  setAppState: React.Dispatch<React.SetStateAction<AppState>>;
  activeTab: TabType;
  setActiveTab: React.Dispatch<React.SetStateAction<TabType>>;
  blocks: FunnelNode[];
  setBlocks: React.Dispatch<React.SetStateAction<FunnelNode[]>>;
  selectedBlockId: string;
  setSelectedBlockId: React.Dispatch<React.SetStateAction<string>>;
  toastMessage: string | null;
  setToastMessage: React.Dispatch<React.SetStateAction<string | null>>;
  toastType: 'success' | 'error';
  setToastType: React.Dispatch<React.SetStateAction<'success' | 'error'>>;
  theme: 'light' | 'dark';
  setTheme: React.Dispatch<React.SetStateAction<'light' | 'dark'>>;
  setSheet: (sheet: SheetType | null, data?: AppState['sheetData']) => void;
  toggleTheme: () => void;
  updateBlock: <K extends keyof FunnelNode>(id: string, field: K, value: FunnelNode[K]) => void;
  updateBlockFields: (id: string, updates: Partial<FunnelNode>) => void;
  handleCreateBotClick: () => void;
  handlePurchaseSuccess: (plan: 'basic' | 'pro') => void;
  adminOrigin: boolean;
  setAdminOrigin: React.Dispatch<React.SetStateAction<boolean>>;
  adminIntegrationTarget: AdminIntegrationTarget | null;
  setAdminIntegrationTarget: React.Dispatch<React.SetStateAction<AdminIntegrationTarget | null>>;
  isAdmin: boolean;
  authError: string | null;
  funnelLoadState: FunnelLoadState;
  switchingBotId: string | null;
  retryFunnelLoad: () => Promise<void>;
  selectBot: (botId: string, discardDirty?: boolean) => Promise<BotSelectionResult>;
  getFunnelRevision: () => number;
  getFunnelWorkspaceGeneration: () => number;
  replaceFunnelWorkspace: (nodes: FunnelNode[]) => number;
  markFunnelSaved: (revision: number) => boolean;
}

export type AdminIntegrationTarget = { ownerId: number; botId: string };

export type FunnelLoadState = {
  botId: string | null;
  status: 'idle' | 'loading' | 'ready' | 'error';
  error: string | null;
};

export type BotSelectionResult =
  | { status: 'selected' | 'same' }
  | { status: 'dirty' }
  | { status: 'busy' }
  | { status: 'error'; message: string };

const AppContext = createContext<AppContextType | undefined>(undefined);

function getFunnelErrorMessage(error: unknown): string {
  if (!(error instanceof Error)) {
    return 'Не удалось связаться с сервером. Проверьте подключение и попробуйте снова.';
  }
  const normalized = error.message.toLowerCase();
  if (
    normalized.includes('failed to fetch') ||
    normalized.includes('networkerror') ||
    normalized.includes('load failed')
  ) {
    return 'Не удалось связаться с сервером. Проверьте подключение и попробуйте снова.';
  }
  return error.message;
}

function funnelFingerprint(value: unknown): string {
  if (value === null || typeof value !== 'object') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(funnelFingerprint).join(',')}]`;

  const record = value as Record<string, unknown>;
  return `{${Object.keys(record)
    .sort()
    .map(key => `${JSON.stringify(key)}:${funnelFingerprint(record[key])}`)
    .join(',')}}`;
}

export function AppStateProvider({ children }: { children: ReactNode }) {
  const [appState, setAppState] = useState<AppState>({
    activeBot: null,
    bots: [],
    subscriptionStatus: 'none',
    subscriptionUntil: null,
    slotsBought: 0,
    userEmail: '',
    activeSheet: null,
    isDirty: false,
    isLoading: true,
  });

  const [activeTab, setActiveTab] = useState<TabType>(() => {
    if (new URLSearchParams(window.location.search).get('billing') === '1') return 'subscription';
    return (localStorage.getItem('bot_father_activeTab') as TabType) || 'home';
  });
  const [blocks, setBlocks] = useState<FunnelNode[]>(INITIAL_BLOCKS);
  const [selectedBlockId, setSelectedBlockId] = useState<string>(() => {
    return localStorage.getItem('bot_father_selectedBlockId') || 'start';
  });
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [toastType, setToastType] = useState<'success' | 'error'>('success');
  const [authError, setAuthError] = useState<string | null>(null);
  const [funnelLoadState, setFunnelLoadState] = useState<FunnelLoadState>({
    botId: null,
    status: 'idle',
    error: null,
  });
  const [switchingBotId, setSwitchingBotId] = useState<string | null>(null);
  const funnelRequestIdRef = useRef(0);
  const loadedFunnelBotIdRef = useRef<string | null>(null);
  const botSelectionInProgressRef = useRef(false);
  const funnelRevisionRef = useRef(0);
  const funnelWorkspaceGenerationRef = useRef(0);
  const blocksRef = useRef<FunnelNode[]>(INITIAL_BLOCKS);
  const savedFunnelFingerprintRef = useRef(funnelFingerprint(INITIAL_BLOCKS));
  
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    return (localStorage.getItem('bot_father_theme') as 'light' | 'dark') || 'light';
  });

  const [adminOrigin, setAdminOrigin] = useState<boolean>(() => {
    return localStorage.getItem('bot_father_adminOrigin') === 'true';
  });

  const [adminIntegrationTarget, setAdminIntegrationTarget] = useState<AdminIntegrationTarget | null>(null);

  useEffect(() => {
    if (adminOrigin) {
      localStorage.setItem('bot_father_adminOrigin', 'true');
    } else {
      localStorage.removeItem('bot_father_adminOrigin');
      setAdminIntegrationTarget(null);
    }
  }, [adminOrigin]);

  const isAdmin = appState.isAdmin === true;

  useEffect(() => {
    let cancelled = false;
    void import('../services/api').then(({ apiService }) => apiService.auth()).then(async res => {
      if (!cancelled) {
        const mappedBots = res.bots.map(mapApiBot);
        
        const savedBotId = localStorage.getItem('bot_father_activeBotId');
        let restoredBot = mappedBots.find(b => b.id === savedBotId);

        // If savedBotId is not in user's own bots, but the user is an admin, fetch the bot as activeBot without adding to own bots list
        if (!restoredBot && savedBotId && res.user.is_admin) {
          try {
            const { apiService } = await import('../services/api');
            const apiBot = await apiService.getBot(savedBotId);
            if (String(apiBot.id) === savedBotId) {
              restoredBot = mapApiBot(apiBot);
            }
          } catch (e) {
            console.warn('Could not restore admin managed bot:', e);
          }
        }

        if (cancelled) return;
        if (!restoredBot && mappedBots.length > 0) {
          restoredBot = mappedBots[0];
        }
        
        setAppState(prev => ({
          ...prev,
          bots: mappedBots,
          activeBot: restoredBot || null,
          subscriptionStatus: res.user.subscription_status,
          subscriptionUntil: res.user.subscription_until,
          slotsBought: res.user.slots_bought,
          isAdmin: res.user.is_admin,
          subscriptionAutoRenew: res.user.subscription_auto_renew,
          subscriptionRetryCount: res.user.subscription_retry_count,
          billingEnabled: res.user.billing_enabled,
          userEmail: res.user.email || '',
          emailReceiptsEnabled: res.user.email_receipts_enabled,
          emailBillingNotificationsEnabled: res.user.email_billing_notifications_enabled,
          isLoading: false,
        }));
      }
    }).catch(err => {
      if (!cancelled) {
        console.error("Auth err", err);
        setAuthError(err.message || "Failed to authenticate");
        setAppState(prev => ({ ...prev, isLoading: false }));
      }
    });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    localStorage.setItem('bot_father_activeTab', activeTab);
  }, [activeTab]);

  useEffect(() => {
    localStorage.setItem('bot_father_selectedBlockId', selectedBlockId);
  }, [selectedBlockId]);

  useEffect(() => {
    if (appState.activeBot?.id) {
      localStorage.setItem('bot_father_activeBotId', appState.activeBot.id);
    }
  }, [appState.activeBot?.id]);

  const fetchFunnelNodes = useCallback(async (botId: string) => {
    const { apiService } = await import('../services/api');
    const response = await apiService.getFunnel(botId);
    return response.nodes?.length
      ? normalizeFunnelNodes(response.nodes)
      : INITIAL_BLOCKS;
  }, []);

  const loadActiveBotFunnel = useCallback(async (botId: string) => {
    const requestId = ++funnelRequestIdRef.current;
    setFunnelLoadState({ botId, status: 'loading', error: null });

    try {
      const nextBlocks = await fetchFunnelNodes(botId);
      if (requestId !== funnelRequestIdRef.current) return;

      loadedFunnelBotIdRef.current = botId;
      funnelRevisionRef.current += 1;
      funnelWorkspaceGenerationRef.current += 1;
      blocksRef.current = nextBlocks;
      savedFunnelFingerprintRef.current = funnelFingerprint(nextBlocks);
      setBlocks(nextBlocks);
      setSelectedBlockId('start');
      setFunnelLoadState({ botId, status: 'ready', error: null });
      setAppState(prev => prev.activeBot?.id === botId
        ? { ...prev, isDirty: false }
        : prev);
    } catch (error) {
      if (requestId !== funnelRequestIdRef.current) return;

      const message = getFunnelErrorMessage(error);
      console.error('Funnel load err', error);
      setFunnelLoadState({ botId, status: 'error', error: message });
    }
  }, [fetchFunnelNodes]);

  useEffect(() => {
    const activeBotId = appState.activeBot?.id ?? null;
    if (!activeBotId) {
      funnelRequestIdRef.current += 1;
      loadedFunnelBotIdRef.current = null;
      return;
    }

    if (loadedFunnelBotIdRef.current === activeBotId) {
      return;
    }

    void loadActiveBotFunnel(activeBotId);
  }, [appState.activeBot?.id, loadActiveBotFunnel]);

  const retryFunnelLoad = useCallback(async () => {
    const activeBotId = appState.activeBot?.id;
    if (!activeBotId) return;
    await loadActiveBotFunnel(activeBotId);
  }, [appState.activeBot?.id, loadActiveBotFunnel]);

  const selectBot = useCallback(async (
    botId: string,
    discardDirty = false,
  ): Promise<BotSelectionResult> => {
    const currentBotId = appState.activeBot?.id;
    if (botSelectionInProgressRef.current) return { status: 'busy' };
    if (currentBotId === botId) {
      if (discardDirty || funnelLoadState.botId !== botId || funnelLoadState.status !== 'ready') {
        await loadActiveBotFunnel(botId);
      }
      return { status: 'selected' };
    }
    if (appState.isDirty && !discardDirty) return { status: 'dirty' };
    if (funnelLoadState.botId === currentBotId && funnelLoadState.status === 'loading') {
      return { status: 'busy' };
    }
    botSelectionInProgressRef.current = true;
    setSwitchingBotId(botId);
    const sourceRevision = funnelRevisionRef.current;
    try {
      let targetBot = appState.bots.find(bot => bot.id === botId);
      const isForeignBot = !targetBot;
      if (!targetBot) {
        try {
          const { apiService } = await import('../services/api');
          const apiBot = await apiService.getBot(botId);
          if (String(apiBot.id) !== botId) {
            return { status: 'error', message: 'Выбранный бот больше недоступен.' };
          }
          targetBot = mapApiBot(apiBot);
        } catch {
          return { status: 'error', message: 'Выбранный бот больше недоступен.' };
        }
      }
      const nextBlocks = await fetchFunnelNodes(botId);
      if (funnelRevisionRef.current !== sourceRevision) {
        return {
          status: 'error',
          message: 'Воронка была изменена во время перехода. Переключение отменено, изменения сохранены в редакторе.',
        };
      }
      loadedFunnelBotIdRef.current = botId;
      funnelRevisionRef.current += 1;
      funnelWorkspaceGenerationRef.current += 1;
      blocksRef.current = nextBlocks;
      savedFunnelFingerprintRef.current = funnelFingerprint(nextBlocks);
      setBlocks(nextBlocks);
      setSelectedBlockId('start');
      setFunnelLoadState({ botId, status: 'ready', error: null });
      if (!isForeignBot) {
        localStorage.setItem('bot_father_activeBotId', botId);
      }
      setAppState(prev => ({
        ...prev,
        activeBot: targetBot,
        isDirty: false,
      }));
      return { status: 'selected' };
    } catch (error) {
      console.error('Bot selection funnel load err', error);
      return {
        status: 'error',
        message: getFunnelErrorMessage(error),
      };
    } finally {
      botSelectionInProgressRef.current = false;
      setSwitchingBotId(null);
    }
  }, [appState.activeBot?.id, appState.bots, appState.isDirty, fetchFunnelNodes, funnelLoadState.botId, funnelLoadState.status]);

  useEffect(() => {
    localStorage.setItem('bot_father_theme', theme);
  }, [theme]);

  useEffect(() => {
    if (theme === 'dark') {
      document.documentElement.classList.add('dark');
    } else {
      document.documentElement.classList.remove('dark');
    }
  }, [theme]);

  const setSheet = (sheet: SheetType | null, data?: AppState['sheetData']) =>
    setAppState(prev => ({ ...prev, activeSheet: sheet, sheetData: data }));

  const toggleTheme = () => {
    setTheme(prev => prev === 'light' ? 'dark' : 'light');
  };

  const updateBlock = <K extends keyof FunnelNode>(id: string, field: K, value: FunnelNode[K]) => {
    const currentBlocks = blocksRef.current;
    const existingBlock = currentBlocks.find(block => block.id === id);
    let nextBlocks: FunnelNode[] | null = null;

    if (existingBlock) {
      if (Object.is(existingBlock[field], value)) return;
      nextBlocks = currentBlocks.map(block => {
        if (block.id !== id) return block;
        const updated = { ...block, [field]: value };
        if (field === 'delay') {
          delete (updated as unknown as Record<string, unknown>).delay_seconds;
        }
        return updated;
      });
    } else {
      const defaultBlock = INITIAL_BLOCKS.find(block => block.id === id);
      if (!defaultBlock) return;
      const created = { ...defaultBlock, [field]: value };
      if (field === 'delay') {
        delete (created as unknown as Record<string, unknown>).delay_seconds;
      }
      nextBlocks = [...currentBlocks, created];
    }

    funnelRevisionRef.current += 1;
    blocksRef.current = nextBlocks;
    setBlocks(nextBlocks);
    setAppState(prev => ({
      ...prev,
      isDirty: funnelFingerprint(nextBlocks) !== savedFunnelFingerprintRef.current,
    }));
  };

  const updateBlockFields = (id: string, updates: Partial<FunnelNode>) => {
    const currentBlocks = blocksRef.current;
    const existingBlock = currentBlocks.find(block => block.id === id);
    let nextBlocks: FunnelNode[] | null = null;

    if (existingBlock) {
      nextBlocks = currentBlocks.map(block => {
        if (block.id !== id) return block;
        const updated = { ...block, ...updates };
        if ('delay' in updates) {
          delete (updated as unknown as Record<string, unknown>).delay_seconds;
        }
        return updated;
      });
    } else {
      const defaultBlock = INITIAL_BLOCKS.find(block => block.id === id);
      if (!defaultBlock) return;
      const created = { ...defaultBlock, ...updates };
      if ('delay' in updates) {
        delete (created as unknown as Record<string, unknown>).delay_seconds;
      }
      nextBlocks = [...currentBlocks, created];
    }

    funnelRevisionRef.current += 1;
    blocksRef.current = nextBlocks;
    setBlocks(nextBlocks);
    setAppState(prev => ({
      ...prev,
      isDirty: funnelFingerprint(nextBlocks) !== savedFunnelFingerprintRef.current,
    }));
  };

  const getFunnelRevision = useCallback(() => funnelRevisionRef.current, []);
  const getFunnelWorkspaceGeneration = useCallback(
    () => funnelWorkspaceGenerationRef.current,
    [],
  );
  const replaceFunnelWorkspace = useCallback((nodes: FunnelNode[]) => {
    funnelRevisionRef.current += 1;
    funnelWorkspaceGenerationRef.current += 1;
    blocksRef.current = nodes;
    setBlocks(nodes);
    setAppState(prev => ({
      ...prev,
      isDirty: funnelFingerprint(nodes) !== savedFunnelFingerprintRef.current,
    }));
    return funnelRevisionRef.current;
  }, []);

  const markFunnelSaved = useCallback((revision: number) => {
    if (funnelRevisionRef.current !== revision) return false;
    savedFunnelFingerprintRef.current = funnelFingerprint(blocksRef.current);
    setAppState(prev => ({ ...prev, isDirty: false }));
    return true;
  }, []);

  const handleCreateBotClick = () => {
    if (appState.isDirty) {
      setActiveTab('build');
      setToastMessage('Сохраните изменения воронки перед созданием нового бота.');
      return;
    }
    if (
      appState.activeBot &&
      funnelLoadState.status !== 'error' &&
      (funnelLoadState.status !== 'ready' || funnelLoadState.botId !== appState.activeBot.id)
    ) {
      setToastMessage('Дождитесь загрузки текущей воронки.');
      return;
    }
    setSheet('bot_create');
  };

  const handlePurchaseSuccess = () => {
    // Entitlements are granted only by the YooKassa webhook. Refresh instead of
    // presenting a local success state.
    window.location.reload();
  };

  return (
    <AppContext.Provider
      value={{
        appState,
        setAppState,
        activeTab,
        setActiveTab,
        blocks,
        setBlocks,
        selectedBlockId,
        setSelectedBlockId,
        toastMessage,
        setToastMessage,
        toastType,
        setToastType,
        theme,
        setTheme,
        setSheet,
        toggleTheme,
        updateBlock,
        updateBlockFields,
        handleCreateBotClick,
        handlePurchaseSuccess,
        adminOrigin,
        setAdminOrigin,
        adminIntegrationTarget,
        setAdminIntegrationTarget,
        isAdmin,
        authError,
        funnelLoadState,
        switchingBotId,
        retryFunnelLoad,
        selectBot,
        getFunnelRevision,
        getFunnelWorkspaceGeneration,
        replaceFunnelWorkspace,
        markFunnelSaved,
      }}
    >
      {children}
    </AppContext.Provider>
  );
}

export function useAppState() {
  const context = useContext(AppContext);
  if (context === undefined) {
    throw new Error('useAppState must be used within an AppStateProvider');
  }
  return context;
}
