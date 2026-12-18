import { useCallback, useEffect, useRef, useState, type ChangeEvent } from 'react';
import { Check, ImagePlus, Loader2, Undo2, X } from 'lucide-react';
import { Badge, Button, EmptyState, PillChip } from '@/shared/components/ui';
import {
  TEMPLATE_CATEGORY_LABELS,
  type Article,
  type ArticleAnnotation,
  type DraftVariant,
  type Template,
} from '@/shared/types';
import { findNearestTextRange, toStudioOffset, type CreateAnnotationPayload } from '../api';
import { DRAFT_VARIANT_SLOTS } from '../draftStream';
import { DraftVariantsBar } from './DraftVariantsBar';
import type { Story } from '@/shared/StoryDialog';
import { ReportImagePicker } from './ReportImagePicker';
import { insertImage, removeOrMoveImage, type PreviewImage } from './previewImages';
import { getMarkdownPreviewSelection, MarkdownPreview } from './MarkdownPreview';
import { useImageMove } from './useImageMove';

type EditorViewMode = 'edit' | 'split' | 'preview';

export interface FocusSelectionRequest {
  start: number;
  end: number;
}

type SelectionAnnotation = Omit<CreateAnnotationPayload, 'variant_id'>;

interface SelectedExcerpt extends FocusSelectionRequest {
  text: string;
  markdown: string;
  documentKey: string | null;
  comment: string;
}

const REWRITE_SUGGESTIONS = ['精简口语化', '补充数据论据', '增强开头张力', '改为清单体', '语气更克制'];

function scrollTextareaToSelection(textarea: HTMLTextAreaElement, start: number) {
  // Measure wrapped lines with the same typography and available width as the textarea.
  const computed = window.getComputedStyle(textarea);
  const mirror = document.createElement('div');
  Object.assign(mirror.style, {
    position: 'fixed',
    top: '0',
    left: '0',
    visibility: 'hidden',
    pointerEvents: 'none',
    whiteSpace: 'pre-wrap',
    overflowWrap: 'break-word',
    boxSizing: 'border-box',
    width: `${textarea.clientWidth}px`,
    padding: computed.padding,
    fontFamily: computed.fontFamily,
    fontSize: computed.fontSize,
    fontWeight: computed.fontWeight,
    lineHeight: computed.lineHeight,
    letterSpacing: computed.letterSpacing,
    tabSize: computed.tabSize,
  });
  const marker = document.createElement('span');
  marker.textContent = textarea.value.slice(start) || '\u200b';
  mirror.append(textarea.value.slice(0, start), marker);
  document.body.append(mirror);
  const offset = marker.getBoundingClientRect().top - mirror.getBoundingClientRect().top;
  mirror.remove();
  textarea.scrollIntoView({ block: 'nearest' });
  textarea.scrollTop = Math.max(0, offset - textarea.clientHeight / 3);
}

function rawOffset(markdown: string, textareaOffset: number): number {
  let offset = textareaOffset;
  for (const match of markdown.matchAll(/\r\n/g)) {
    if (match.index >= offset) break;
    offset += 1;
  }
  return offset;
}

interface DraftEditorPaneProps {
  article: Article | null;
  selectedTemplate: Template | null;
  draftTitle: string;
  draftMarkdown: string;
  activeRefIndex: number | null;
  focusMode: boolean;
  isGenerating: boolean;
  pendingVariants: boolean;
  variants: DraftVariant[];
  selectedVariantId: string | null;
  switchingVariant: boolean;
  annotations: ArticleAnnotation[];
  activeAnnotationId: string | null;
  focusSelectionRequest: FocusSelectionRequest | null;
  isCreatingAnnotation: boolean;
  isApplyingAnnotationId: string | null;
  actionsDisabled: boolean;
  onSelectVariant: (variantId: string) => Promise<boolean>;
  onCreateAnnotation: (selection: SelectionAnnotation) => Promise<boolean>;
  onQuickRewriteSelection: (selection: SelectionAnnotation) => Promise<boolean>;
  onAnnotationClick: (annotation: ArticleAnnotation) => void;
  onTitleChange: (next: string) => void;
  checkedReports: Story['reports'];
  onImageChange: (next: string, undo?: boolean) => Promise<boolean>;
  isSaving: boolean;
  onMarkdownChange: (next: string) => void;
  onCursorChange?: (cursorPos: number) => void;
  onCitationClick: (refIndex: number) => void;
  onGenerateFirstDraft: () => void;
}

export function DraftEditorPane({
  article,
  selectedTemplate,
  draftTitle,
  draftMarkdown,
  activeRefIndex,
  focusMode,
  isGenerating,
  pendingVariants,
  variants,
  selectedVariantId,
  switchingVariant,
  annotations,
  activeAnnotationId,
  focusSelectionRequest,
  isCreatingAnnotation,
  isApplyingAnnotationId,
  actionsDisabled,
  onSelectVariant,
  onCreateAnnotation,
  onQuickRewriteSelection,
  onAnnotationClick,
  onTitleChange,
  checkedReports,
  onImageChange,
  isSaving,
  onMarkdownChange,
  onCursorChange,
  onCitationClick,
  onGenerateFirstDraft,
}: DraftEditorPaneProps) {
  const [viewMode, setViewMode] = useState<EditorViewMode>(() =>
    /^!\[[^\]]*\]\(\S+\)$/m.test(draftMarkdown) ? 'preview' : 'edit',
  );
  const [selectedExcerpt, setSelectedExcerpt] = useState<SelectedExcerpt | null>(null);
  const [picker, setPicker] = useState<{ offset: number; image?: PreviewImage } | null>(null);
  const [imageEdit, setImageEdit] = useState<{ before?: string; after: string } | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const previewRef = useRef<HTMLDivElement>(null);
  const selectingPreview = useRef(false);
  const barRef = useRef<HTMLFormElement>(null);
  const handledRequest = useRef<FocusSelectionRequest | null>(null);
  const [submitting, setSubmitting] = useState<'create' | 'rewrite' | null>(null);
  const documentKey = article && `${article.id}:${article.generation_count}:${selectedVariantId ?? ''}`;
  const selection = selectedExcerpt?.markdown === draftMarkdown && selectedExcerpt.documentKey === documentKey
    ? selectedExcerpt
    : null;
  const selectedCount = selection ? Array.from(selection.text).length : 0;
  const selectionTooLong = selectedCount > 4000;

  const captureRange = useCallback((start: number, end: number) => {
    const rawText = draftMarkdown.slice(start, end);
    const text = rawText.trim();
    if (Array.from(text).length < 2) {
      setSelectedExcerpt(null);
      return;
    }
    const from = start + rawText.length - rawText.trimStart().length;
    const to = from + text.length;
    setSelectedExcerpt((current) => current?.start === from && current.end === to &&
      current.markdown === draftMarkdown && current.documentKey === documentKey
      ? current
      : { start: from, end: to, text, markdown: draftMarkdown, documentKey, comment: '' });
  }, [draftMarkdown, documentKey]);

  const captureTextareaSelection = (textarea: HTMLTextAreaElement) => {
    const start = rawOffset(draftMarkdown, textarea.selectionStart);
    const end = rawOffset(draftMarkdown, textarea.selectionEnd);
    onCursorChange?.(start);
    captureRange(start, end);
  };

  const capturePreviewSelection = useCallback((clearCollapsed = false) => {
    if (selectingPreview.current || barRef.current?.contains(document.activeElement)) return;
    const container = previewRef.current;
    const browserSelection = window.getSelection();
    if (!container || !browserSelection) return;
    if (browserSelection.isCollapsed) {
      if (clearCollapsed) setSelectedExcerpt(null);
      return;
    }

    const mapped = getMarkdownPreviewSelection(container, browserSelection);
    if (!mapped) return;
    const nearest = findNearestTextRange(draftMarkdown, browserSelection.toString().trim(), mapped.start);
    const range = nearest && nearest.start >= mapped.start && nearest.end <= mapped.end ? nearest : mapped;
    captureRange(range.start, range.end);
  }, [captureRange, draftMarkdown]);

  useEffect(() => {
    if (viewMode === 'edit') return;
    const onSelectionChange = () => capturePreviewSelection();
    const finishPointerSelection = (event: PointerEvent) => {
      if (!selectingPreview.current) return;
      selectingPreview.current = false;
      capturePreviewSelection(event.target instanceof Node && Boolean(previewRef.current?.contains(event.target)));
    };
    document.addEventListener('selectionchange', onSelectionChange);
    window.addEventListener('pointerup', finishPointerSelection);
    window.addEventListener('pointercancel', finishPointerSelection);
    return () => {
      selectingPreview.current = false;
      document.removeEventListener('selectionchange', onSelectionChange);
      window.removeEventListener('pointerup', finishPointerSelection);
      window.removeEventListener('pointercancel', finishPointerSelection);
    };
  }, [capturePreviewSelection, viewMode]);

  useEffect(() => {
    if (!focusSelectionRequest || handledRequest.current === focusSelectionRequest) return;
    if (viewMode === 'preview') {
      setViewMode('edit');
      return;
    }
    const textarea = textareaRef.current;
    if (!textarea) return;
    const { start, end } = focusSelectionRequest;
    const normalizeOffset = (offset: number) => draftMarkdown.slice(0, offset).replace(/\r\n/g, '\n').length;
    const frame = window.requestAnimationFrame(() => {
      handledRequest.current = focusSelectionRequest;
      textarea.focus({ preventScroll: true });
      textarea.setSelectionRange(normalizeOffset(start), normalizeOffset(end));
      scrollTextareaToSelection(textarea, textarea.selectionStart);
      onCursorChange?.(start);
      captureRange(start, end);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [captureRange, draftMarkdown, focusSelectionRequest, onCursorChange, viewMode]);

  const clearSelection = () => {
    setSelectedExcerpt(null);
    const textarea = textareaRef.current;
    if (textarea) textarea.setSelectionRange(textarea.selectionEnd, textarea.selectionEnd);
    const browserSelection = window.getSelection();
    if (browserSelection && previewRef.current?.contains(browserSelection.anchorNode)) browserSelection.removeAllRanges();
  };

  const selectView = (mode: EditorViewMode) => {
    if (viewMode !== mode) {
      placement.cancel();
      clearSelection();
    }
    setViewMode(mode);
  };

  function editImage(next: string, undo = false) {
    if (actionsDisabled || next === draftMarkdown) return;
    clearSelection();
    if (undo) {
      void onImageChange(next, true).then(saved => {
        if (saved) setImageEdit({ after: next });
      });
    } else {
      setImageEdit({ before: draftMarkdown, after: next });
      void onImageChange(next);
    }
  }

  function chooseImage(url: string) {
    if (!picker) return;
    const { offset, image } = picker;
    setPicker(null);
    const snippet = '![](' + url + ')';
    if (!image) {
      editImage(insertImage(draftMarkdown, offset, snippet));
    } else if (draftMarkdown.slice(offset, offset + image.text.length) === image.text) {
      const next = draftMarkdown.slice(0, offset) + snippet + draftMarkdown.slice(offset + image.text.length);
      editImage(next);
    }
  }

  const placement = useImageMove(draftMarkdown, actionsDisabled || viewMode === 'edit' ? undefined :
    (image, offset) => editImage(removeOrMoveImage(draftMarkdown, image, offset)));
  const imageActions = {
    disabled: actionsDisabled,
    insert: (offset: number) => {
      placement.cancel();
      setPicker({ offset });
    },
    replace: (image: PreviewImage) => setPicker({ image, offset: image.offset }),
    remove: (image: PreviewImage) => editImage(removeOrMoveImage(draftMarkdown, image)),
  };

  const handleMarkdownChange = (event: ChangeEvent<HTMLTextAreaElement>) => {
    setSelectedExcerpt(null);
    setImageEdit(null);
    onMarkdownChange(event.target.value);
    onCursorChange?.(event.currentTarget.selectionStart);
  };

  const setSelectionComment = (comment: string) => {
    setSelectedExcerpt((current) => current ? { ...current, comment } : current);
  };

  const submitSelection = async (mode: 'create' | 'rewrite') => {
    if (!selection || selectionTooLong || actionsDisabled || submitting) return;
    const comment = selection.comment.trim() || (mode === 'rewrite' ? '精简口语化，保留原意与引用' : '');
    if (!comment) return;
    const submit = mode === 'create' ? onCreateAnnotation : onQuickRewriteSelection;
    setSubmitting(mode);
    try {
      const created = await submit({
        selected_text: selection.text,
        start_offset: toStudioOffset(draftMarkdown, selection.start),
        end_offset: toStudioOffset(draftMarkdown, selection.end),
        comment,
      });
      if (created) clearSelection();
    } finally {
      setSubmitting(null);
    }
  };

  if (!article) {
    return (
      <div className="flex h-full min-h-0 flex-1 flex-col overflow-y-auto bg-[#fdfbfa] p-6">
        <div className="mx-auto flex w-full max-w-[680px] flex-1 flex-col justify-center">
          <EmptyState
            title="尚未起草初稿 · 选好左侧素材与模板即可开始"
            description={isGenerating ? '正在同时起草，先完成的方案会自动打开。' : '一篇从事实写起，一篇先给出判断。生成后可对比两篇初稿，选择一篇继续编辑。'}
            action={
              <Button
                variant="primary"
                size="lg"
                loading={isGenerating}
                onClick={onGenerateFirstDraft}
              >
                生成 {DRAFT_VARIANT_SLOTS.length} 套初稿方案
              </Button>
            }
          />

          {selectedTemplate && (
            <div className="mt-5 rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[13px] font-medium text-[#27251e]">
                  已选结构：{selectedTemplate.name}
                </span>
                <Badge variant="default">
                  {TEMPLATE_CATEGORY_LABELS[selectedTemplate.category]}
                </Badge>
              </div>
              <p className="mt-2 text-[12px] leading-[1.55] text-[#72706b]">
                开头钩子：{selectedTemplate.opening_hook.hook_type} ·{' '}
                {selectedTemplate.opening_hook.writing_instruction}
              </p>
            </div>
          )}
        </div>
      </div>
    );
  }

  const preview = (
    <div ref={previewRef} onPointerDown={event => { selectingPreview.current = event.pointerType === 'mouse'; }}>
      <MarkdownPreview
        imageActions={imageActions}
        move={placement}
        markdown={draftMarkdown}
        citations={article.citations}
        activeRefIndex={activeRefIndex}
        onCitationClick={onCitationClick}
        annotations={annotations}
        activeAnnotationId={activeAnnotationId}
        onAnnotationClick={onAnnotationClick}
        seamless
      />
    </div>
  );

  return (
    <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col bg-[#fdfbfa]">
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#e5e3de] px-4 py-2 sm:px-6">
        <div
          role="group"
          aria-label="编辑视图"
          className="inline-flex items-center rounded-[8px] border border-[#e5e3de] bg-[#f4f1ea] p-0.5"
        >
          <button
            type="button"
            onClick={() => selectView('edit')}
            aria-pressed={viewMode === 'edit'}
            className={`rounded-[6px] px-2.5 py-1 text-[12px] transition-colors ${
              viewMode === 'edit'
                ? 'bg-[#fdfbfa] font-medium text-[#27251e] shadow-subtle'
                : 'text-[#72706b] hover:text-[#27251e]'
            }`}
          >
            编辑
          </button>
          <button
            type="button"
            onClick={() => selectView('split')}
            aria-pressed={viewMode === 'split'}
            className={`hidden rounded-[6px] px-2.5 py-1 text-[12px] transition-colors md:inline-flex ${
              viewMode === 'split'
                ? 'bg-[#fdfbfa] font-medium text-[#27251e] shadow-subtle'
                : 'text-[#72706b] hover:text-[#27251e]'
            }`}
          >
            对照
          </button>
          <button
            type="button"
            onClick={() => selectView('preview')}
            aria-pressed={viewMode === 'preview'}
            className={`rounded-[6px] px-2.5 py-1 text-[12px] transition-colors ${
              viewMode === 'preview'
                ? 'bg-[#fdfbfa] font-medium text-[#27251e] shadow-subtle'
                : 'text-[#72706b] hover:text-[#27251e]'
            }`}
          >
            预览
          </button>
          {viewMode !== 'edit' && (
            <button type="button" disabled={actionsDisabled}
              aria-label="插入图片" aria-pressed={placement.inserting}
              title={placement.inserting ? '点击段间虚线插图，按 Esc 退出' : '在段落之间插入报道原图'}
              className={'ml-1 grid size-7 place-items-center rounded-md transition-colors disabled:opacity-50 ' +
                (placement.inserting ? 'bg-teal-700 text-white' : 'text-stone-500 hover:bg-white hover:text-teal-800')}
              onClick={() => {
                clearSelection();
                placement.toggleInsert();
              }}>
              <ImagePlus size={16} aria-hidden />
            </button>
          )}
          {imageEdit?.after === draftMarkdown && (
            <div className="ml-1 flex items-center gap-1 border-l border-stone-300 pl-1 text-xs text-teal-700">
              <span role="status">
                {isSaving ? <Loader2 size={14} aria-label="保存中" className="animate-spin" />
                  : draftMarkdown === article.content_markdown
                    ? <Check size={15} aria-label="图片已自动保存" />
                    : <button type="button" disabled={actionsDisabled} className="text-red-700 underline"
                        onClick={() => void onImageChange(draftMarkdown)}>重试保存</button>}
              </span>
              {imageEdit.before !== undefined && (
                <button type="button" disabled={actionsDisabled} aria-label="撤销图片操作" title="撤销图片操作"
                  className="rounded p-1 hover:bg-white disabled:opacity-50"
                  onClick={() => editImage(imageEdit.before!, true)}>
                  <Undo2 size={15} />
                </button>
              )}
            </div>
          )}
        </div>

        {variants.length > 0 && (
          <DraftVariantsBar
            pending={pendingVariants}
            variants={variants}
            selectedVariantId={selectedVariantId}
            switchingVariant={switchingVariant}
            disabled={actionsDisabled}
            inline
            onSelectVariant={onSelectVariant}
          />
        )}
      </div>

      {picker && (
        <ReportImagePicker article={article} checkedReports={checkedReports}
          current={picker.image?.url} markdown={draftMarkdown}
          onChoose={chooseImage} onClose={() => setPicker(null)} />
      )}
      {selection && (
        <form
          ref={barRef}
          aria-label="选中文本操作"
          onSubmit={(event) => {
            event.preventDefault();
            void submitSelection('create');
          }}
          className="w-full min-w-0 max-w-full shrink-0 space-y-2 overflow-hidden border-b border-[#d1d1cd] bg-[#f4f1ea] px-4 py-2.5 sm:px-6"
        >
          <div className="flex items-center justify-between gap-2">
            <p className="min-w-0 truncate text-[13px] font-medium text-[#27251e]" title={selection.text}>
              已选中 {selectedCount} 字：「{selection.text}」
            </p>
            <Button variant="ghost" size="xs" icon={<X className="h-3.5 w-3.5" />} aria-label="清除选区" onClick={clearSelection} />
          </div>
          <div className="flex gap-1 overflow-x-auto pb-0.5">
            {REWRITE_SUGGESTIONS.map((suggestion) => (
              <PillChip
                key={suggestion}
                active={selection.comment === suggestion}
                disabled={actionsDisabled}
                onClick={() => setSelectionComment(suggestion)}
                className="px-2 py-0.5 text-[11px]"
              >
                {suggestion}
              </PillChip>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <input
              value={selection.comment}
              onChange={(event) => setSelectionComment(event.target.value)}
              maxLength={1000}
              aria-label="标注或改写建议"
              placeholder="输入修改建议，或选择上方指令"
              readOnly={actionsDisabled}
              className="h-8 min-w-0 basis-[160px] flex-1 rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 text-[13px] text-[#27251e] placeholder:text-[#72706b] focus:border-[#016a71] focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
            />
            <Button
              type="submit"
              variant="outline"
              size="sm"
              disabled={actionsDisabled || selectionTooLong || !selection.comment.trim()}
              loading={submitting === 'create' && isCreatingAnnotation}
            >
              添加标注
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={actionsDisabled || selectionTooLong}
              loading={submitting === 'rewrite' && (isCreatingAnnotation || isApplyingAnnotationId !== null)}
              onClick={() => void submitSelection('rewrite')}
            >
              选中即改
            </Button>
          </div>
          {selectionTooLong && <p className="text-[12px] text-[#72706b]">每条标注最多选择 4000 字。</p>}
        </form>
      )}

      {viewMode === 'edit' && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div
            className={`mx-auto flex min-h-full w-full flex-col px-5 py-6 sm:px-8 ${
              focusMode ? 'max-w-[860px] sm:py-8' : 'max-w-[780px]'
            }`}
          >
            <input
              id="studio-title-input"
              type="text"
              value={draftTitle}
              readOnly={actionsDisabled}
              onChange={(e) => onTitleChange(e.target.value)}
              placeholder="输入或精修最终文章标题..."
              aria-label="文章标题"
              className="shrink-0 border-b border-[#e5e3de] bg-transparent pb-3 text-[22px] font-medium leading-[1.35] text-[#27251e] placeholder:text-[#92918b] transition-colors focus:border-[#016a71] focus:outline-none"
            />
            <textarea
              ref={textareaRef}
              value={draftMarkdown}
              readOnly={actionsDisabled}
              onChange={handleMarkdownChange}
              onSelect={(e) => captureTextareaSelection(e.currentTarget)}
              onClick={(e) => captureTextareaSelection(e.currentTarget)}
              onKeyUp={(e) => captureTextareaSelection(e.currentTarget)}
              placeholder="在此专注撰写与精修长文正文..."
              aria-label="正文 Markdown 编辑器"
              className="mt-4 min-h-[480px] flex-1 w-full resize-none bg-transparent pb-12 text-[15px] font-normal leading-[1.85] text-[#27251e] placeholder:text-[#92918b] focus:outline-none"
            />
          </div>
        </div>
      )}

      {viewMode === 'split' && (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="shrink-0 border-b border-[#e5e3de] px-5 py-3 sm:px-6">
            <input
              id="studio-title-input"
              type="text"
              value={draftTitle}
              readOnly={actionsDisabled}
              onChange={(e) => onTitleChange(e.target.value)}
              placeholder="输入或精修最终文章标题..."
              aria-label="文章标题"
              className="w-full bg-transparent text-[19px] font-medium leading-[1.35] text-[#27251e] placeholder:text-[#92918b] focus:outline-none"
            />
          </div>

          <div className="grid min-h-0 flex-1 grid-cols-1 grid-rows-2 divide-y divide-[#e5e3de] lg:grid-cols-2 lg:grid-rows-1 lg:divide-x lg:divide-y-0">
            <div className="flex min-h-0 flex-col bg-[#faf8f5]/45">
              <div className="shrink-0 border-b border-[#e5e3de] px-5 py-2 text-[11px] font-normal text-[#92918b]">
                Markdown 编辑区
              </div>
              <textarea
                ref={textareaRef}
                value={draftMarkdown}
                readOnly={actionsDisabled}
                onChange={handleMarkdownChange}
                onSelect={(e) => captureTextareaSelection(e.currentTarget)}
                onClick={(e) => captureTextareaSelection(e.currentTarget)}
                onKeyUp={(e) => captureTextareaSelection(e.currentTarget)}
                placeholder="在此精修正文 Markdown..."
                aria-label="正文 Markdown 编辑器"
                className="min-h-0 flex-1 w-full resize-none overflow-y-auto bg-transparent px-5 py-4 font-mono text-[14px] font-normal leading-[1.75] text-[#27251e] placeholder:text-[#92918b] focus:outline-none"
              />
            </div>

            <div data-preview-scroll className="min-h-0 overflow-y-auto bg-[#fdfbfa] px-6 py-5">
              <div className="mb-3 text-[11px] font-normal text-[#92918b]">
                实时阅读预览
              </div>
              {preview}
            </div>
          </div>
        </div>
      )}

      {viewMode === 'preview' && (
        <div data-preview-scroll className="min-h-0 flex-1 overflow-y-auto px-5 py-6 sm:px-8">
          <div
            className={`mx-auto w-full pb-12 ${
              focusMode ? 'max-w-[820px] sm:py-2' : 'max-w-[740px]'
            }`}
          >
            {draftMarkdown.split('\n', 1)[0].trim() !== '# ' + (draftTitle || article.title) && (
              <h1 className="border-b border-[#e5e3de] pb-3.5 text-[22px] font-medium leading-[1.35] text-[#27251e]">
                {draftTitle || article.title}
              </h1>
            )}
            <div className="pt-5">{preview}</div>
          </div>
        </div>
      )}
    </div>
  );
}
