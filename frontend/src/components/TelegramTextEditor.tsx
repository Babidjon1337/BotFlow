import React, {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Reorder } from "framer-motion";
import {
  Bold,
  Italic,
  Strikethrough,
  Underline,
  EyeOff,
  Code,
  FileCode,
  Quote,
  Link2,
  Image as ImageIcon,
  ImagePlus,
  X,
  Play,
} from "lucide-react";
import {
  escapeHtml,
  getPlainTextLength,
  insertHtmlAtSelection,
  normalizePasteInput,
  toTelegramHtml,
} from "../lib/telegramHtml";
import { apiService } from "../services/api";
import type { NodeMediaAsset } from "../types";
import { getMediaFilesFromClipboard } from "../utils/clipboardMedia";
import { DocumentThumbnail } from "./common/DocumentThumbnail";
import { MAX_STEP_ACCEPT, maxSelectionIssue } from '../utils/maxNativeMedia';
import { MaxStoredMedia } from './common/MaxStoredMedia';
import { ALLOWED_MEDIA_ACCEPT, validateMediaFile } from "../utils/mediaValidation";

function captureFirstFrame(videoUrl: string): Promise<string> {
  return new Promise((resolve) => {
    const video = document.createElement("video");
    video.preload = "metadata";
    video.muted = true;
    video.playsInline = true;
    video.src = videoUrl;
    video.onloadeddata = () => {
      video.currentTime = 0.1;
    };
    video.onseeked = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = video.videoWidth || 640;
        canvas.height = video.videoHeight || 360;
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
          resolve(canvas.toDataURL("image/jpeg", 0.85));
          return;
        }
      } catch {
        // ignore
      }
      resolve(videoUrl);
    };
    video.onerror = () => resolve(videoUrl);
  });
}

export const SyncedMediaPreview = ({
  botId,
  assetId,
  mediaType,
  fileName,
  compact,
}: {
  botId: string;
  assetId: string;
  mediaType?: "photo" | "video" | "document" | null;
  fileName?: string;
  compact?: boolean;
}) => {
  const [mediaState, setMediaState] = useState<{
    assetId: string;
    url: string | null;
    error: boolean;
    mimeType?: string;
    detectedFileName?: string;
    isDocument?: boolean;
  }>({
    assetId,
    url: null,
    error: false,
    mimeType: undefined,
    detectedFileName: fileName,
    isDocument: mediaType === "document",
  });

  useEffect(() => {
    let objectUrl: string | null = null;
    let cancelled = false;

    apiService
      .getBotMediaPreview(botId, assetId)
      .then(async (blob) => {
        if (cancelled) return;
        const detectedName = (blob as any).fileName || fileName;
        const detectedMediaType = (blob as any).mediaType || mediaType;
        const isDoc =
          detectedMediaType === "document" ||
          (!blob.type.startsWith("image/") && !blob.type.startsWith("video/"));

        if (isDoc) {
          setMediaState({
            assetId,
            url: null,
            error: false,
            mimeType: blob.type,
            detectedFileName: detectedName,
            isDocument: true,
          });
          return;
        }

        if (blob.type.startsWith("video/") || detectedMediaType === "video") {
          const tempUrl = URL.createObjectURL(blob);
          try {
            const frameUrl = await captureFirstFrame(tempUrl);
            URL.revokeObjectURL(tempUrl);
            if (!cancelled) {
              setMediaState({
                assetId,
                url: frameUrl,
                error: false,
                mimeType: blob.type,
                detectedFileName: detectedName,
                isDocument: false,
              });
            }
          } catch {
            URL.revokeObjectURL(tempUrl);
            if (!cancelled) {
              setMediaState({
                assetId,
                url: null,
                error: true,
                mimeType: blob.type,
                detectedFileName: detectedName,
              });
            }
          }
        } else {
          objectUrl = URL.createObjectURL(blob);
          setMediaState({
            assetId,
            url: objectUrl,
            error: false,
            mimeType: blob.type,
            detectedFileName: detectedName,
            isDocument: false,
          });
        }
      })
      .catch(() => {
        if (!cancelled) {
          setMediaState({ assetId, url: null, error: true });
        }
      });

    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [assetId, botId, fileName, mediaType]);

  const isDoc = mediaType === "document" || mediaState.isDocument;
  const currentFileName = fileName || mediaState.detectedFileName;

  if (isDoc) {
    return (
      <DocumentThumbnail
        fileName={currentFileName}
        mimeType={mediaState.mimeType}
        compact={compact}
      />
    );
  }

  const previewUrl = mediaState.assetId === assetId ? mediaState.url : null;
  const previewError = mediaState.assetId === assetId ? mediaState.error : false;

  if (compact) {
    if (previewError || !previewUrl) {
      return (
        <div className="w-full h-full bg-[var(--color-surface-2)] flex items-center justify-center">
          <ImageIcon size={16} className="text-[var(--color-foreground-tertiary)]" />
        </div>
      );
    }
    return (
      <div className="relative w-full h-full select-none overflow-hidden pointer-events-none">
        <img
          src={previewUrl}
          alt="Медиа"
          draggable={false}
          className="w-full h-full object-cover select-none pointer-events-none"
          onError={() => setMediaState((prev) => ({ ...prev, isDocument: true }))}
        />
        {mediaType === "video" && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/25">
            <Play size={13} className="fill-white text-white drop-shadow-sm translate-x-0.5" />
          </div>
        )}
      </div>
    );
  }

  if (previewError) {
    return (
      <p className="text-[11px] text-[var(--color-danger)]">
        Не удалось загрузить предпросмотр. Файл остаётся привязан к сообщению.
      </p>
    );
  }
  if (!previewUrl) {
    return <p className="text-[11px] text-[var(--color-foreground-tertiary)]">Загружаем предпросмотр…</p>;
  }

  return (
    <div className="relative overflow-hidden rounded-lg bg-black/90 flex items-center justify-center select-none">
      <img
        src={previewUrl}
        alt="Медиа"
        className="max-h-44 w-full rounded-lg object-contain bg-black/50"
        onError={() => setMediaState((prev) => ({ ...prev, isDocument: true }))}
      />
      {mediaType === "video" && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/20">
          <div className="flex size-10 items-center justify-center rounded-full bg-black/60 text-white backdrop-blur-xs shadow-md">
            <Play size={18} className="fill-white translate-x-0.5" />
          </div>
        </div>
      )}
    </div>
  );
};

const keepMobileFieldVisible = (element: HTMLElement) => {
  if (typeof window === "undefined" || window.innerWidth >= 1024) return;
  const scrollElement = () => {
    const rect = element.getBoundingClientRect();
    const viewport = window.visualViewport;
    const visibleHeight = viewport ? viewport.height : window.innerHeight;
    // Target top of element at ~22% of visible viewport (well above virtual keyboard, below top header)
    const targetTop = Math.max(70, Math.min(130, visibleHeight * 0.22));
    const offset = rect.top - targetTop;
    if (Math.abs(offset) > 15) {
      window.scrollBy({ top: offset, behavior: "smooth" });
    }
  };
  requestAnimationFrame(scrollElement);
  window.setTimeout(scrollElement, 150);
  window.setTimeout(scrollElement, 350);
  const viewport = window.visualViewport;
  if (!viewport) return;
  const onResize = () => {
    scrollElement();
    viewport.removeEventListener("resize", onResize);
  };
  viewport.addEventListener("resize", onResize, { once: true });
};

export interface TelegramTextEditorProps {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  hasMedia?: boolean;
  botId?: string;
  mediaFileId?: string | null;
  mediaAssetId?: string | null;
  mediaType?: "photo" | "video" | "document" | null;
  mediaAssets?: NodeMediaAsset[];
  onUploadMedia?: (file: File) => Promise<void>;
  onUploadLargeMedia?: (file?: File) => void;
  onRemoveMedia?: (assetId?: string) => void;
  onReorderMedia?: (newAssets: NodeMediaAsset[]) => void;
  attachment?: ReactNode;
  toolbarAccessory?: ReactNode;
  mediaHint?: string;
  maxPhotosOnly?: boolean;
  maxStepMedia?: boolean;
  mediaButtonLabel?: string;
  maxCharacters?: number;
  className?: string;
  minHeight?: string;
  maxHeight?: string;
}

export const TelegramTextEditor = ({
  value,
  onChange,
  placeholder,
  hasMedia = false,
  botId,
  mediaFileId,
  mediaAssetId,
  mediaType,
  mediaAssets = [],
  onUploadMedia,
  onUploadLargeMedia,
  onRemoveMedia,
  onReorderMedia,
  attachment,
  toolbarAccessory,
  mediaHint,
  maxPhotosOnly = false,
  maxStepMedia = false,
  mediaButtonLabel,
  maxCharacters,
  className = "",
  minHeight = "min-h-[88px]",
  maxHeight = "max-h-[360px]",
}: TelegramTextEditorProps) => {
  const editorRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const editorId = useId();
  const [mediaIssue, setMediaIssue] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [isDraggingOver, setIsDraggingOver] = useState(false);
  const [isEditorFocused, setIsEditorFocused] = useState(false);
  const [isKeyboardOpen, setIsKeyboardOpen] = useState(false);
  const [toolbarTop, setToolbarTop] = useState<number | null>(null);

  useEffect(() => {
    const updateViewport = () => {
      if (typeof window === "undefined") return;
      const isMobile = window.innerWidth < 1024;
      if (!isMobile) {
        setIsKeyboardOpen(false);
        setToolbarTop(null);
        return;
      }
      const vv = window.visualViewport;
      if (vv) {
        setToolbarTop(Math.round(vv.offsetTop + vv.height - 44));
        setIsKeyboardOpen(true);
      } else {
        setToolbarTop(null);
        setIsKeyboardOpen(true);
      }
    };

    updateViewport();
    window.visualViewport?.addEventListener("resize", updateViewport);
    window.visualViewport?.addEventListener("scroll", updateViewport);
    window.addEventListener("resize", updateViewport);
    window.addEventListener("scroll", updateViewport);
    return () => {
      window.visualViewport?.removeEventListener("resize", updateViewport);
      window.visualViewport?.removeEventListener("scroll", updateViewport);
      window.removeEventListener("resize", updateViewport);
      window.removeEventListener("scroll", updateViewport);
    };
  }, []);

  // Active formatting state for toolbar highlights
  const [activeFormats, setActiveFormats] = useState<{
    bold: boolean;
    italic: boolean;
    strikeThrough: boolean;
    underline: boolean;
    spoiler: boolean;
    code: boolean;
    pre: boolean;
    blockquote: boolean;
    link: boolean;
  }>({
    bold: false,
    italic: false,
    strikeThrough: false,
    underline: false,
    spoiler: false,
    code: false,
    pre: false,
    blockquote: false,
    link: false,
  });

  // Modal for adding/editing links
  const [isLinkModalOpen, setIsLinkModalOpen] = useState(false);
  const [linkText, setLinkText] = useState("");
  const [linkUrl, setLinkUrl] = useState("");
  const [isEditingExistingLink, setIsEditingExistingLink] = useState(false);
  const savedRangeRef = useRef<Range | null>(null);
  const editingAnchorRef = useRef<HTMLAnchorElement | null>(null);
  const linkTextInputRef = useRef<HTMLInputElement>(null);
  const linkUrlInputRef = useRef<HTMLInputElement>(null);

  const updateActiveFormats = useCallback(() => {
    if (typeof document === "undefined" || !editorRef.current) return;
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || !editorRef.current.contains(sel.getRangeAt(0).commonAncestorContainer)) {
      return;
    }

    let isSpoiler = false;
    let isCode = false;
    let isPre = false;
    let isQuote = false;
    let isLink = false;

    let node: Node | null = sel.getRangeAt(0).commonAncestorContainer;
    if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
    while (node && node !== editorRef.current) {
      if (node instanceof HTMLElement) {
        const tag = node.tagName.toLowerCase();
        if (tag === "span" && node.classList.contains("tg-spoiler")) isSpoiler = true;
        if (tag === "tg-spoiler") isSpoiler = true;
        if (tag === "code") isCode = true;
        if (tag === "pre") isPre = true;
        if (tag === "blockquote") isQuote = true;
        if (tag === "a") isLink = true;
      }
      node = node.parentElement;
    }

    setActiveFormats({
      bold: document.queryCommandState("bold"),
      italic: document.queryCommandState("italic"),
      strikeThrough: document.queryCommandState("strikeThrough"),
      underline: document.queryCommandState("underline"),
      spoiler: isSpoiler,
      code: isCode,
      pre: isPre,
      blockquote: isQuote,
      link: isLink,
    });
  }, []);

  useEffect(() => {
    if (editorRef.current && document.activeElement !== editorRef.current) {
      const cleanValue = toTelegramHtml(value || "");
      if (!cleanValue) {
        if (editorRef.current.innerHTML !== "") {
          editorRef.current.innerHTML = "";
        }
      } else if (toTelegramHtml(editorRef.current.innerHTML) !== cleanValue) {
        editorRef.current.innerHTML = cleanValue;
      }
    }
  }, [value]);

  // Global Escape handler when modal is open
  useEffect(() => {
    if (!isLinkModalOpen) return;
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setIsLinkModalOpen(false);
      }
    };
    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, [isLinkModalOpen]);

  const handleInput = () => {
    if (editorRef.current) {
      const clean = toTelegramHtml(editorRef.current.innerHTML);
      onChange(clean);
      updateActiveFormats();
    }
  };

  const rejectMaxBatch = (files: File[]) => {
    if (!maxStepMedia || !files.length) return false;
    const issue = maxSelectionIssue(files, allAssets.map(asset => asset.mediaType), 'step', true);
    setMediaIssue(issue);
    return !!issue;
  };

  const handlePaste = (event: React.ClipboardEvent<HTMLDivElement>) => {
    // 1. Проверяем вставку медиафайлов из буфера обмена (картинки, видео, документы)
    const rawFiles = getMediaFilesFromClipboard(event);
    if (rejectMaxBatch(rawFiles)) { event.preventDefault(); event.stopPropagation(); return; }
    const mediaFiles: File[] = [];
    for (const f of rawFiles) {
      const val = validateMediaFile(f);
      if (!val.valid) {
        if (val.error) alert(val.error);
        continue;
      }
      mediaFiles.push(f);
    }

    if (mediaFiles.length > 0 && onUploadMedia) {
      event.preventDefault();
      event.stopPropagation();
      setIsUploading(true);
      (async () => {
        try {
          for (const mediaFile of mediaFiles) {
            if (!maxStepMedia && !maxPhotosOnly && mediaFile.size > 50 * 1024 * 1024) {
              if (onUploadLargeMedia) {
                onUploadLargeMedia(mediaFile);
              } else {
                alert("Файл слишком большой для прямой отправки. Отправьте его напрямую в Telegram-бота.");
              }
              break;
            }
            try {
              await onUploadMedia(mediaFile);
            } catch (err) {
              if (onUploadLargeMedia) {
                onUploadLargeMedia(mediaFile);
                break;
              }
              throw err;
            }
          }
        } finally {
          setIsUploading(false);
        }
      })();
      return;
    }

    // 2. Обычная вставка форматированного текста, если событие произошло в поле ввода
    const isTargetingEditor =
      editorRef.current &&
      (editorRef.current === event.target || editorRef.current.contains(event.target as Node));

    if (isTargetingEditor) {
      event.preventDefault();
      const htmlData = event.clipboardData.getData("text/html");
      const plainText = event.clipboardData.getData("text/plain");
      const cleanHtml = normalizePasteInput(htmlData, plainText);
      if (cleanHtml) {
        insertHtmlAtSelection(cleanHtml);
        handleInput();
      }
    }
  };

  const handleDragOver = (e: React.DragEvent) => {
    if (e.dataTransfer.types.includes("Files")) {
      e.preventDefault();
      setIsDraggingOver(true);
    }
  };

  const handleDragLeave = (e: React.DragEvent) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node)) {
      setIsDraggingOver(false);
    }
  };

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    setIsDraggingOver(false);
    const rawFiles = Array.from(e.dataTransfer.files || []);
    if (rejectMaxBatch(rawFiles)) return;
    const files: File[] = [];
    for (const f of rawFiles) {
      const val = validateMediaFile(f);
      if (!val.valid) {
        if (val.error) alert(val.error);
        continue;
      }
      files.push(f);
    }
    if (files.length > 0 && onUploadMedia) {
      setIsUploading(true);
      try {
        for (const mediaFile of files) {
          if (!maxStepMedia && !maxPhotosOnly && mediaFile.size > 50 * 1024 * 1024) {
            if (onUploadLargeMedia) {
              onUploadLargeMedia(mediaFile);
            } else {
              alert("Файл слишком большой для прямой отправки. Отправьте его напрямую в Telegram-бота.");
            }
            break;
          }
          try {
            await onUploadMedia(mediaFile);
          } catch (err) {
            if (onUploadLargeMedia) {
              onUploadLargeMedia(mediaFile);
              break;
            }
            throw err;
          }
        }
      } finally {
        setIsUploading(false);
      }
    }
  };

  const keepEditorSelection = (event: React.MouseEvent<HTMLButtonElement>) => {
    event.preventDefault();
  };

  const execFormat = (type: "bold" | "italic" | "strikeThrough" | "underline" | "spoiler" | "code" | "pre" | "blockquote") => {
    if (editorRef.current && document.activeElement !== editorRef.current) {
      editorRef.current.focus();
    }

    if (type === "bold" || type === "italic" || type === "strikeThrough" || type === "underline") {
      document.execCommand(type, false);
      handleInput();
      updateActiveFormats();
      editorRef.current?.focus();
      return;
    }

    const sel = window.getSelection();
    if (!sel || !editorRef.current) return;

    if (sel.rangeCount === 0 || !editorRef.current.contains(sel.getRangeAt(0).commonAncestorContainer)) {
      const range = document.createRange();
      range.selectNodeContents(editorRef.current);
      range.collapse(false);
      sel.removeAllRanges();
      sel.addRange(range);
    }

    const range = sel.getRangeAt(0);

    const toggleWrapper = (
      tagName: string,
      className?: string,
      defaultPlaceholder: string = "текст"
    ) => {
      let node: Node | null = range.commonAncestorContainer;
      if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;

      let targetEl: HTMLElement | null = null;
      while (node && node !== editorRef.current) {
        if (node instanceof HTMLElement) {
          const matchesTag = node.tagName.toLowerCase() === tagName.toLowerCase();
          const matchesClass = className ? node.classList.contains(className) : true;
          if (matchesTag && matchesClass) {
            targetEl = node;
            break;
          }
        }
        node = node.parentElement;
      }

      if (targetEl) {
        const parent = targetEl.parentNode;
        if (parent) {
          while (targetEl.firstChild) {
            parent.insertBefore(targetEl.firstChild, targetEl);
          }
          parent.removeChild(targetEl);
          handleInput();
          updateActiveFormats();
        }
        return;
      }

      const wrapperClass = className ? ` class="${className}"` : "";
      if (range.collapsed) {
        insertHtmlAtSelection(`<${tagName}${wrapperClass}>${defaultPlaceholder}</${tagName}>`);
      } else {
        const div = document.createElement("div");
        div.appendChild(range.cloneContents());
        insertHtmlAtSelection(`<${tagName}${wrapperClass}>${div.innerHTML}</${tagName}>`);
      }
      handleInput();
      updateActiveFormats();
    };

    if (type === "spoiler") {
      toggleWrapper("span", "tg-spoiler", "спойлер");
    } else if (type === "code") {
      toggleWrapper("code", undefined, "код");
    } else if (type === "pre") {
      toggleWrapper("pre", undefined, "блок кода");
    } else if (type === "blockquote") {
      toggleWrapper("blockquote", undefined, "цитата");
    }

    editorRef.current?.focus();
  };

  const handleOpenLinkModal = () => {
    const sel = window.getSelection();
    let text = "";
    let url = "";
    let isExisting = false;
    let foundAnchor: HTMLAnchorElement | null = null;

    if (sel && sel.rangeCount > 0 && editorRef.current?.contains(sel.getRangeAt(0).commonAncestorContainer)) {
      const range = sel.getRangeAt(0);
      savedRangeRef.current = range.cloneRange();
      text = range.toString();

      let node: Node | null = range.commonAncestorContainer;
      if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
      while (node && node !== editorRef.current) {
        if (node instanceof HTMLAnchorElement) {
          foundAnchor = node;
          url = node.getAttribute("href") || "";
          if (!text) text = node.textContent || "";
          isExisting = true;
          break;
        }
        node = node.parentElement;
      }
    } else {
      savedRangeRef.current = null;
    }

    editingAnchorRef.current = foundAnchor;
    setLinkText(text);
    setLinkUrl(url);
    setIsEditingExistingLink(isExisting);
    setIsLinkModalOpen(true);

    setTimeout(() => {
      if (!text) {
        linkTextInputRef.current?.focus();
      } else {
        linkUrlInputRef.current?.focus();
        linkUrlInputRef.current?.select();
      }
    }, 60);
  };

  const handleApplyLink = () => {
    let url = linkUrl.trim();
    if (!url) return;

    if (!/^(https?:\/\/|tg:\/\/)/i.test(url)) {
      url = "https://" + url;
    }

    const textToDisplay = linkText.trim() || url;

    // Focus editor first so DOM/Range operations apply to the editor
    if (editorRef.current) {
      editorRef.current.focus();
    }

    // Direct anchor update if we targeted an existing element
    const anchor = editingAnchorRef.current;
    if (anchor && editorRef.current?.contains(anchor)) {
      anchor.setAttribute("href", url);
      anchor.textContent = textToDisplay;
      handleInput();
      setIsLinkModalOpen(false);
      editingAnchorRef.current = null;
      editorRef.current?.focus();
      return;
    }

    // Restore saved selection
    const sel = window.getSelection();
    if (savedRangeRef.current && sel && editorRef.current) {
      try {
        sel.removeAllRanges();
        sel.addRange(savedRangeRef.current);
      } catch {
        // Fallback handled below
      }
    } else if (sel && editorRef.current && (!sel.rangeCount || !editorRef.current.contains(sel.getRangeAt(0).commonAncestorContainer))) {
      const range = document.createRange();
      range.selectNodeContents(editorRef.current);
      range.collapse(false);
      sel.removeAllRanges();
      sel.addRange(range);
    }

    // Check if restored selection is inside an anchor
    let existingAnchor: HTMLAnchorElement | null = null;
    const currentSel = window.getSelection();
    if (currentSel && currentSel.rangeCount > 0 && editorRef.current?.contains(currentSel.getRangeAt(0).commonAncestorContainer)) {
      let node: Node | null = currentSel.getRangeAt(0).commonAncestorContainer;
      if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
      while (node && node !== editorRef.current) {
        if (node instanceof HTMLAnchorElement) {
          existingAnchor = node;
          break;
        }
        node = node.parentElement;
      }
    }

    if (existingAnchor) {
      existingAnchor.setAttribute("href", url);
      existingAnchor.textContent = textToDisplay;
      handleInput();
    } else {
      const linkHtml = `<a href="${escapeHtml(url)}">${escapeHtml(textToDisplay)}</a>`;
      insertHtmlAtSelection(linkHtml);
      handleInput();
    }

    setIsLinkModalOpen(false);
    editingAnchorRef.current = null;
    editorRef.current?.focus();
  };

  const handleRemoveLink = () => {
    if (editorRef.current) {
      editorRef.current.focus();
    }

    const anchor = editingAnchorRef.current;
    if (anchor && editorRef.current?.contains(anchor)) {
      const parent = anchor.parentNode;
      if (parent) {
        while (anchor.firstChild) {
          parent.insertBefore(anchor.firstChild, anchor);
        }
        parent.removeChild(anchor);
        handleInput();
      }
      setIsLinkModalOpen(false);
      editingAnchorRef.current = null;
      editorRef.current?.focus();
      return;
    }

    const sel = window.getSelection();
    if (savedRangeRef.current && sel && editorRef.current) {
      try {
        sel.removeAllRanges();
        sel.addRange(savedRangeRef.current);
      } catch {
        // Selection restoration failed, proceed with fallback
      }
    }

    const currentSel = window.getSelection();
    if (currentSel && currentSel.rangeCount > 0 && editorRef.current?.contains(currentSel.getRangeAt(0).commonAncestorContainer)) {
      let node: Node | null = currentSel.getRangeAt(0).commonAncestorContainer;
      if (node.nodeType === Node.TEXT_NODE) node = node.parentElement;
      while (node && node !== editorRef.current) {
        if (node instanceof HTMLAnchorElement) {
          const parent = node.parentNode;
          if (parent) {
            while (node.firstChild) {
              parent.insertBefore(node.firstChild, node);
            }
            parent.removeChild(node);
            handleInput();
          }
          break;
        }
        node = node.parentElement;
      }
    }

    setIsLinkModalOpen(false);
    editingAnchorRef.current = null;
    editorRef.current?.focus();
  };

  const handleEditorClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement | null;
    const anchor = target?.closest("a");
    if (anchor && editorRef.current?.contains(anchor)) {
      e.preventDefault();
      const range = document.createRange();
      range.selectNodeContents(anchor);
      const sel = window.getSelection();
      if (sel) {
        sel.removeAllRanges();
        sel.addRange(range);
      }
      savedRangeRef.current = range;
      editingAnchorRef.current = anchor as HTMLAnchorElement;
      setLinkText(anchor.textContent || "");
      setLinkUrl(anchor.getAttribute("href") || "");
      setIsEditingExistingLink(true);
      setIsLinkModalOpen(true);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      handleOpenLinkModal();
    }
  };

  const allAssets: NodeMediaAsset[] =
    mediaAssets.length > 0
      ? mediaAssets
      : (mediaAssetId || mediaFileId)
      ? [
          {
            mediaFileId: mediaFileId || "",
            mediaAssetId: mediaAssetId || "",
            mediaType: (mediaType || "photo") as "photo" | "video" | "document",
          },
        ]
      : [];

  const hasAnyMedia = hasMedia || allAssets.length > 0 || Boolean(attachment);
  const offerDescription = mediaButtonLabel != null;
  const effectiveLimit = offerDescription ? (maxCharacters || 3000) : hasAnyMedia ? 1024 : (maxCharacters || 4096);
  const charCount = getPlainTextLength(value);
  const isOverLimit = charCount > effectiveLimit;
  const isEmpty = !value || charCount === 0;

  const handleFileChange = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const rawFiles = Array.from(event.target.files || []);
    event.target.value = "";
    if (rawFiles.length === 0 || !onUploadMedia) return;
    if (rejectMaxBatch(rawFiles)) return;
    const selectedFiles: File[] = [];
    for (const f of rawFiles) {
      const val = validateMediaFile(f);
      if (!val.valid) {
        if (val.error) alert(val.error);
        continue;
      }
      selectedFiles.push(f);
    }
    if (selectedFiles.length === 0) return;

    setIsUploading(true);
    try {
      for (const selectedFile of selectedFiles) {
        if (!maxStepMedia && !maxPhotosOnly && selectedFile.size > 50 * 1024 * 1024) {
          if (onUploadLargeMedia) {
            onUploadLargeMedia(selectedFile);
          } else {
            alert("Файл слишком большой для прямой отправки. Отправьте его напрямую в Telegram-бота.");
          }
          break;
        }
        try {
          await onUploadMedia(selectedFile);
        } catch (err) {
          if (onUploadLargeMedia) {
            onUploadLargeMedia(selectedFile);
            break;
          }
          throw err;
        }
      }
    } finally {
      setIsUploading(false);
    }
  };

  const getFormatBtnClass = (isActive: boolean) =>
    `flex size-7 items-center justify-center rounded-md transition-all ${
      isActive
        ? "bg-[var(--color-primary-soft)] text-[var(--color-primary)] font-semibold shadow-xs"
        : "text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface)] hover:text-[var(--color-foreground)]"
    }`;

  return (
    <div
      tabIndex={-1}
      onPaste={handlePaste}
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
      className={`flex flex-col overflow-hidden rounded-[var(--radius-sm)] border bg-[var(--color-surface)] shadow-2xs transition-all outline-none ${
        isDraggingOver
          ? "border-[var(--color-primary)] ring-2 ring-[var(--color-primary-soft)]"
          : isOverLimit
          ? "border-[var(--color-danger)]"
          : "border-[var(--color-border)] focus-within:border-[var(--color-primary)]"
      } ${className}`}
    >
      {maxStepMedia && mediaIssue && <p role="alert" className="px-3 py-1 text-xs text-[var(--color-danger)]">{mediaIssue}</p>}
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept={maxPhotosOnly ? "image/jpeg,image/png" : maxStepMedia ? MAX_STEP_ACCEPT : ALLOWED_MEDIA_ACCEPT}
        className="sr-only"
        onChange={handleFileChange}
      />

      {/* ── Сверху: Медиа-ряд ── */}
      {attachment}
      {!attachment && (onUploadMedia || onUploadLargeMedia) && (
        <div className="border-b border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2">
          <div className="flex items-center gap-2.5 overflow-x-auto pt-2 px-1 pb-1">
            {allAssets.length > 0 && (
              <Reorder.Group
                axis="x"
                values={allAssets}
                onReorder={(newOrder) => onReorderMedia?.(newOrder)}
                className="flex items-center gap-2.5 shrink-0"
              >
                {allAssets.map((asset, idx) => (
                  <Reorder.Item
                    key={asset.mediaAssetId || `asset-${idx}`}
                    value={asset}
                    drag="x"
                    dragListener={allAssets.length > 1 && !!onReorderMedia}
                    dragConstraints={{ top: 0, bottom: 0 }}
                    dragElastic={0.05}
                    whileDrag={{
                      scale: 1.05,
                      zIndex: 40,
                      boxShadow: "0 10px 25px -5px rgba(0, 0, 0, 0.4)",
                      cursor: "grabbing",
                    }}
                    title={
                      allAssets.length > 1
                        ? "Перетащите блок вправо или влево для смены порядка"
                        : undefined
                    }
                    className={`relative size-16 shrink-0 select-none touch-none ${
                      allAssets.length > 1 && onReorderMedia
                        ? "cursor-grab active:cursor-grabbing"
                        : ""
                    }`}
                  >
                    <div className="relative flex size-full items-center justify-center overflow-hidden rounded-xl border border-[var(--color-border)] bg-[var(--color-surface)] pointer-events-none select-none">
                      {asset.mediaFileId?.startsWith("max:") ? (
                        <MaxStoredMedia type={asset.mediaType} name={asset.fileName} compact />
                      ) : botId && asset.mediaAssetId ? (
                        <SyncedMediaPreview
                          botId={botId}
                          assetId={asset.mediaAssetId}
                          mediaType={asset.mediaType}
                          fileName={asset.fileName}
                          compact
                        />
                      ) : asset.mediaType === "document" ? (
                        <DocumentThumbnail fileName={asset.fileName} compact />
                      ) : (
                        <ImageIcon size={18} className="text-[var(--color-foreground-tertiary)]" />
                      )}
                    </div>

                    {onRemoveMedia && (
                      <button
                        type="button"
                        onPointerDown={(e) => e.stopPropagation()}
                        onMouseDown={(e) => {
                          e.stopPropagation();
                          keepEditorSelection(e);
                        }}
                        onClick={(e) => {
                          e.stopPropagation();
                          onRemoveMedia(asset.mediaAssetId);
                        }}
                        aria-label="Убрать медиа"
                        title="Удалить этот файл"
                        className="absolute -top-1.5 -right-1.5 flex size-5 items-center justify-center rounded-full bg-black/75 text-red-500 backdrop-blur-xs transition-all hover:bg-black/90 hover:scale-110 active:scale-90 shadow-md cursor-pointer z-20 ring-1 ring-white/30 hover:text-red-400"
                      >
                        <X className="size-3.5 stroke-[2.5]" aria-hidden />
                      </button>
                    )}
                  </Reorder.Item>
                ))}
              </Reorder.Group>
            )}

            {allAssets.length < 10 && (onUploadMedia || onUploadLargeMedia) && (
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => fileInputRef.current?.click()}
                disabled={isUploading}
                title={mediaButtonLabel || "Добавить фото, видео или документ (или вставьте из буфера Ctrl+V)"}
                aria-label={mediaButtonLabel || "Добавить медиафайл"}
                className="flex size-16 cursor-pointer flex-col items-center justify-center gap-0.5 rounded-xl border border-dashed border-[var(--color-border-strong)] text-[var(--color-foreground-tertiary)] transition-colors hover:border-[var(--color-primary)] hover:text-[var(--color-primary)] disabled:opacity-50 shrink-0"
              >
                {isUploading ? (
                  <span
                    className="size-4 animate-spin rounded-full border-2 border-current border-t-transparent"
                    aria-hidden
                  />
                ) : (
                  <ImagePlus className="size-5" aria-hidden />
                )}
                <span className="text-[10px] font-semibold">{isUploading ? "…" : mediaButtonLabel || "+ медиа"}</span>
              </button>
            )}
          </div>
          <p className="mt-1.5 text-[11px] text-[var(--color-foreground-tertiary)]">
            {mediaHint
              ? `${mediaHint} · можно вставить Ctrl+V`
              : (allAssets.length > 1
                ? "Перетаскивайте блоки вправо или влево для смены порядка · вставка Ctrl+V"
                : allAssets.length === 1
                ? "Медиа над текстом · до 10 файлов (фото, видео, документы) · можно вставить Ctrl+V"
                : "Фото, видео или документы над текстом · до 10 файлов · можно вставить Ctrl+V")}
          </p>
        </div>
      )}

      {/* ── Текстовая область ── */}
      <div
        id={editorId}
        ref={editorRef}
        contentEditable
        role="textbox"
        aria-multiline="true"
        aria-label={placeholder || "Текст сообщения"}
        onInput={handleInput}
        onClick={handleEditorClick}
        onKeyUp={updateActiveFormats}
        onMouseUp={updateActiveFormats}
        onSelect={updateActiveFormats}
        onFocus={(event) => {
          setIsEditorFocused(true);
          keepMobileFieldVisible(event.currentTarget);
          updateActiveFormats();
        }}
        onBlur={(e) => {
          if (
            e.relatedTarget &&
            (e.currentTarget.contains(e.relatedTarget as Node) ||
              (e.relatedTarget as HTMLElement).closest?.('[role="dialog"]'))
          ) {
            return;
          }
          setIsEditorFocused(false);
          handleInput();
        }}
        onPaste={handlePaste}
        onKeyDown={handleKeyDown}
        className={`p-3 ${minHeight} ${maxHeight} overflow-y-auto outline-none text-[14px] rich-text-editor scroll-my-24`}
        style={{
          color: "var(--color-foreground)",
          wordBreak: "break-word",
          overflowWrap: "anywhere",
          whiteSpace: "pre-wrap",
          width: "100%",
          boxSizing: "border-box",
        }}
        data-placeholder={placeholder}
        data-empty={isEmpty ? "true" : undefined}
      />

      {/* ── Снизу: Панель форматирования Telegram HTML (на десктопе) ── */}
      <div className="hidden lg:flex items-center justify-between gap-1 border-t border-[var(--color-border)] bg-[var(--color-surface-2)] px-2 py-1.5 overflow-x-auto shrink-0">
        <div
          className="flex items-center gap-0.5 shrink-0"
          role="toolbar"
          aria-label="Форматирование текста Telegram"
        >
          {/* Bold */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("bold")}
            className={getFormatBtnClass(activeFormats.bold)}
            title="Жирный (Ctrl+B)"
            aria-label="Жирный"
          >
            <Bold size={13} />
          </button>

          {/* Italic */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("italic")}
            className={getFormatBtnClass(activeFormats.italic)}
            title="Курсив (Ctrl+I)"
            aria-label="Курсив"
          >
            <Italic size={13} />
          </button>

          {/* Strikethrough */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("strikeThrough")}
            className={getFormatBtnClass(activeFormats.strikeThrough)}
            title="Зачёркнутый"
            aria-label="Зачёркнутый"
          >
            <Strikethrough size={13} />
          </button>

          {/* Underline */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("underline")}
            className={getFormatBtnClass(activeFormats.underline)}
            title="Подчёркнутый (Ctrl+U)"
            aria-label="Подчёркнутый"
          >
            <Underline size={13} />
          </button>

          <div className="w-px h-3.5 bg-[var(--color-border)] mx-0.5 shrink-0" />

          {/* Spoiler */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("spoiler")}
            className={getFormatBtnClass(activeFormats.spoiler)}
            title="Спойлер"
            aria-label="Спойлер"
          >
            <EyeOff size={13} />
          </button>

          {/* Code */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("code")}
            className={getFormatBtnClass(activeFormats.code)}
            title="Моноширинный код"
            aria-label="Моноширинный код"
          >
            <Code size={13} />
          </button>

          {/* Pre */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("pre")}
            className={getFormatBtnClass(activeFormats.pre)}
            title="Блок кода"
            aria-label="Блок кода"
          >
            <FileCode size={13} />
          </button>

          {/* Blockquote */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={() => execFormat("blockquote")}
            className={getFormatBtnClass(activeFormats.blockquote)}
            title="Цитата"
            aria-label="Цитата"
          >
            <Quote size={13} />
          </button>

          <div className="w-px h-3.5 bg-[var(--color-border)] mx-0.5 shrink-0" />

          {/* Link */}
          <button
            type="button"
            onMouseDown={keepEditorSelection}
            onClick={handleOpenLinkModal}
            className={getFormatBtnClass(activeFormats.link)}
            title="Добавить ссылку (Ctrl+K)"
            aria-label="Добавить ссылку"
          >
            <Link2 size={13} />
          </button>
        </div>

        {/* Правая часть: аксессуар (если передан) и Счётчик символов */}
        <div className="flex items-center gap-2 shrink-0 ml-auto pl-1">
          {toolbarAccessory}
          <div
            className={`flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-semibold tabular-nums select-none transition-colors ${
              isOverLimit
                ? "bg-red-500/15 text-red-500 font-bold ring-1 ring-red-500/30"
                : charCount > effectiveLimit * 0.9
                ? "bg-amber-500/15 text-amber-500 font-bold"
                : "text-[var(--color-foreground-tertiary)]"
            }`}
            title={
              offerDescription ? `Лимит описания: ${effectiveLimit} символов` : hasAnyMedia
                ? `Лимит Telegram с медиа: 1 024 символа (сейчас ${charCount})`
                : `Лимит Telegram без медиа: 4 096 символов (сейчас ${charCount})`
            }
          >
            <span>{charCount.toLocaleString("ru-RU")}</span>
            <span className="opacity-40">/</span>
            <span>{effectiveLimit.toLocaleString("ru-RU")}</span>
          </div>
        </div>
      </div>

      {/* Предупреждение о превышении лимита Telegram */}
      {isOverLimit && (
        <div className="border-t border-red-500/20 bg-red-500/10 px-3 py-1.5 text-[11px] font-medium text-red-500 flex items-center justify-between shrink-0">
          <span>
            {offerDescription ? `Лимит описания: ${effectiveLimit} символов` : hasAnyMedia
              ? `Лимит подписи к медиа в Telegram — 1 024 символа (сейчас ${charCount})`
              : `Лимит сообщения в Telegram — 4 096 символов (сейчас ${charCount})`}
          </span>
          <span className="font-bold">+{charCount - effectiveLimit} лишних</span>
        </div>
      )}

      {/* ── Кастомная модалка добавления / редактирования ссылки через Portal ── */}
      {isLinkModalOpen && typeof document !== "undefined" && createPortal(
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4 animate-in fade-in duration-150"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setIsLinkModalOpen(false);
            }
          }}
        >
          <div
            className="relative w-full max-w-sm rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface)] p-5 shadow-2xl space-y-4 animate-in zoom-in-95 duration-150"
            role="dialog"
            aria-modal="true"
            aria-labelledby="link-dialog-title"
          >
            <div className="flex items-center justify-between">
              <div
                className="flex items-center gap-2 text-[15px] font-semibold text-[var(--color-foreground)]"
                id="link-dialog-title"
              >
                <Link2 className="size-4 text-[var(--color-primary)]" />
                <span>{isEditingExistingLink ? "Редактировать ссылку" : "Добавить ссылку"}</span>
              </div>
              <button
                type="button"
                onClick={() => setIsLinkModalOpen(false)}
                aria-label="Закрыть"
                className="flex size-7 items-center justify-center rounded-lg text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)] transition-colors"
              >
                <X className="size-4" />
              </button>
            </div>

            <div className="space-y-3">
              <div>
                <label className="text-xs font-medium text-[var(--color-foreground-secondary)] mb-1 block">
                  Текст ссылки
                </label>
                <input
                  ref={linkTextInputRef}
                  type="text"
                  value={linkText}
                  onChange={(e) => setLinkText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      if (!linkUrl.trim() && linkUrlInputRef.current) {
                        linkUrlInputRef.current.focus();
                      } else {
                        handleApplyLink();
                      }
                    } else if (e.key === "Escape") {
                      e.preventDefault();
                      setIsLinkModalOpen(false);
                    }
                  }}
                  placeholder="Текст для перехода"
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2 text-sm text-[var(--color-foreground)] placeholder:text-[var(--color-foreground-tertiary)] outline-none focus:border-[var(--color-primary)] transition-colors"
                />
              </div>

              <div>
                <label className="text-xs font-medium text-[var(--color-foreground-secondary)] mb-1 block">
                  Ссылка (URL)
                </label>
                <input
                  ref={linkUrlInputRef}
                  type="text"
                  value={linkUrl}
                  onChange={(e) => setLinkUrl(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      handleApplyLink();
                    } else if (e.key === "Escape") {
                      e.preventDefault();
                      setIsLinkModalOpen(false);
                    }
                  }}
                  placeholder="https://example.com или t.me/..."
                  className="w-full rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2 text-sm text-[var(--color-foreground)] placeholder:text-[var(--color-foreground-tertiary)] outline-none focus:border-[var(--color-primary)] transition-colors"
                />
              </div>
            </div>

            <div className="flex items-center justify-between pt-1">
              {isEditingExistingLink ? (
                <button
                  type="button"
                  onClick={handleRemoveLink}
                  className="text-xs font-medium text-[var(--color-danger)] hover:underline"
                >
                  Удалить ссылку
                </button>
              ) : (
                <span />
              )}
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setIsLinkModalOpen(false)}
                  className="rounded-xl px-4 py-2 text-sm font-medium text-[var(--color-foreground-secondary)] hover:bg-[var(--color-surface-2)] transition-colors"
                >
                  Отмена
                </button>
                <button
                  type="button"
                  disabled={!linkUrl.trim()}
                  onClick={handleApplyLink}
                  className="rounded-xl bg-[var(--color-primary)] px-4 py-2 text-sm font-semibold text-white shadow-sm hover:opacity-90 transition-opacity disabled:opacity-40"
                >
                  Применить
                </button>
              </div>
            </div>
          </div>
        </div>,
        document.body
      )}

      {/* ── На мобильном: Панель форматирования, прикреплённая к виртуальной клавиатуре ── */}
      {typeof document !== "undefined" &&
        isEditorFocused &&
        isKeyboardOpen &&
        createPortal(
          <div
            style={
              toolbarTop !== null
                ? { top: `${toolbarTop}px`, bottom: "auto" }
                : { bottom: 0 }
            }
            className="fixed inset-x-0 z-[9999] flex h-11 items-center justify-between gap-1 border-t border-b border-[var(--color-border)] bg-[var(--color-surface)] px-2 shadow-2xl backdrop-blur-md select-none lg:hidden"
            onMouseDown={(e) => e.preventDefault()}
            onPointerDown={(e) => e.preventDefault()}
          >
            {/* Кнопки форматирования */}
            <div
              className="flex items-center gap-0.5 overflow-x-auto no-scrollbar py-0.5 shrink-0"
              role="toolbar"
              aria-label="Форматирование текста Telegram"
            >
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("bold")}
                className={getFormatBtnClass(activeFormats.bold)}
                title="Жирный"
              >
                <Bold size={14} />
              </button>
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("italic")}
                className={getFormatBtnClass(activeFormats.italic)}
                title="Курсив"
              >
                <Italic size={14} />
              </button>
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("strikeThrough")}
                className={getFormatBtnClass(activeFormats.strikeThrough)}
                title="Зачёркнутый"
              >
                <Strikethrough size={14} />
              </button>
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("underline")}
                className={getFormatBtnClass(activeFormats.underline)}
                title="Подчёркнутый"
              >
                <Underline size={14} />
              </button>

              <div className="w-px h-3.5 bg-[var(--color-border)] mx-0.5 shrink-0" />

              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("spoiler")}
                className={getFormatBtnClass(activeFormats.spoiler)}
                title="Спойлер"
              >
                <EyeOff size={14} />
              </button>
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("code")}
                className={getFormatBtnClass(activeFormats.code)}
                title="Моноширинный"
              >
                <Code size={14} />
              </button>
              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={() => execFormat("blockquote")}
                className={getFormatBtnClass(activeFormats.blockquote)}
                title="Цитата"
              >
                <Quote size={14} />
              </button>

              <div className="w-px h-3.5 bg-[var(--color-border)] mx-0.5 shrink-0" />

              <button
                type="button"
                onMouseDown={keepEditorSelection}
                onClick={handleOpenLinkModal}
                className={getFormatBtnClass(activeFormats.link)}
                title="Ссылка"
              >
                <Link2 size={14} />
              </button>
            </div>

            {/* Правая часть: Счётчик + Кнопка Готово */}
            <div className="flex items-center gap-1.5 shrink-0 ml-auto pl-1">
              <div
                className={`px-1.5 py-0.5 rounded text-[10px] font-semibold tabular-nums select-none ${
                  isOverLimit
                    ? "bg-red-500/15 text-red-500 font-bold"
                    : "text-[var(--color-foreground-tertiary)]"
                }`}
              >
                {charCount} / {effectiveLimit}
              </div>
              <button
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                  editorRef.current?.blur();
                  setIsEditorFocused(false);
                }}
                className="px-2 py-0.5 text-xs font-semibold text-primary hover:text-primary-hover active:scale-95 transition-all cursor-pointer"
                title="Закрыть клавиатуру"
              >
                Готово
              </button>
            </div>
          </div>,
          document.body
        )}
    </div>
  );
};
