import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { memoryId, publicationMessage, WritingMemory } from '@/shared/WritingMemory';
import { PublishBackfillModal } from '@/modules/articles/components/PublishBackfillModal';
import { backfillArticlePublish, type PublishBackfillPayload } from '@/modules/articles/api';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { dedupeInFlight, getCached, invalidateCache, setCached } from '@/shared/cache';
import { apiRequest } from '@/shared/api';
import { prepareReports } from '@/shared/StoryDialog';
import {
  ArrowLeft,
  Loader2,
  PanelLeft,
  PanelRight,
  X,
} from 'lucide-react';
import {
  ActionMenu,
  Button,
  NoticeBanner,
  SectionLabel,
  UnderlineTabs,
} from '@/shared/components/ui';
import {
  ARTICLE_STATUS_LABELS,
  TEMPLATE_CATEGORY_LABELS,
  type Article,
  type ArticleAnnotation,
  type ArticleStatus,
  type DraftVariant,
  type Material,
  type StudioContext,
  type StudioGeneratedImage,
  type StudioImageConfig,
  type Template,
  type TopicBriefing,
  type WritingLengthPreset,
  type WritingStylePreset,
} from '@/shared/types';
import {
  applyAllStudioArticleAnnotations,
  applyStudioArticleAnnotation,
  createStudioArticleAnnotation,
  deleteStudioArticleAnnotation,
  exportStudioArticleWechat,
  fetchStudioContext,
  fetchStudioMaterialDetail,
  fetchTopicsForStudio,
  generateStudioImage,
  startStudioDraft,
  resolveStudioAnnotationRange,
  saveStudioArticle,
  selectStudioArticleVariant,
  type CreateAnnotationPayload,
  type GenerateImagePayload,
  type SaveArticlePayload,
} from './api';
import { draftCharCount, insertImage, lastImageRemoved } from './components/previewImages';
import { mergeDraftVariants, remainingImages } from './draftStream';
import { DraftEditorPane, type FocusSelectionRequest } from './components/DraftEditorPane';
import { SourceTracePane } from './components/SourceTracePane';
import { FocusAnnotationsDrawer, type StudioAnnotationsPanelProps } from './components/StudioAnnotationsPanel';
import { StudioImagePanel } from './components/StudioImagePanel';
import { getStudioEventId, StudioReports, useStudioReports } from './components/StudioReports';
import { StudioInspectorPane, type StudioInspectorTab } from './components/StudioInspectorPane';
import {
  copyWechatRichText,
  downloadMarkdownFile,
} from './wechatExport';

interface FeedbackBanner {
  variant: 'info' | 'success' | 'warning' | 'error';
  message: string;
}

const STATUS_OPTIONS: ArticleStatus[] = [
  'draft',
  'in_review',
  'ready',
  'published',
];

const LENGTH_PRESET_OPTIONS: Array<{
  value: WritingLengthPreset;
  label: string;
}> = [
  { value: 'standard', label: '标准 · 4000 字' },
  { value: 'concise', label: '精炼 · 1000 字' },
  { value: 'deep', label: '深拆 · 2500 字' },
];

const STYLE_PRESET_OPTIONS: Array<{
  value: WritingStylePreset;
  label: string;
}> = [
  { value: 'balanced', label: '模板默认' },
  { value: 'conversational', label: '口语松弛' },
  { value: 'sharp', label: '犀利克制' },
  { value: 'pragmatic', label: '实战手册' },
];

const EMPTY_ANNOTATIONS: ArticleAnnotation[] = [];

interface StudioPageCache {
  ctx: StudioContext;
  topics: TopicBriefing[];
}

function makeStudioCacheKey(topicId: number | null, articleId: number | null): string {
  return `studio:ctx:${topicId ?? 'none'}:${articleId ?? 'none'}`;
}

function resolveDefaultTemplateId(
  strictlyActive: Template[],
  article: Article | null,
  recommendedTemplateId: number | null,
): number | null {
  return (
    (article?.template_id && strictlyActive.some((t) => t.id === article.template_id)
      ? article.template_id
      : null) ??
    (recommendedTemplateId && strictlyActive.some((t) => t.id === recommendedTemplateId)
      ? recommendedTemplateId
      : null) ??
    strictlyActive[0]?.id ??
    null
  );
}

function parsePositiveInt(raw: string | null): number | null {
  if (!raw) return null;
  const num = Number(raw);
  return Number.isInteger(num) && num > 0 ? num : null;
}

export function StudioPage() {
  const navigate = useNavigate();
  const [useMemory, setUseMemory] = useState(true);
  const [publishOpen, setPublishOpen] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [memoryVersion, setMemoryVersion] = useState(0);
  const incoming = useRef(useLocation().state as { topicId: number; reportKeys: string[] } | null);
  const [searchParams, setSearchParams] = useSearchParams();

  const queryTopicId = parsePositiveInt(searchParams.get('topicId'));
  const queryArticleId = parsePositiveInt(searchParams.get('articleId'));
  const focusMode = searchParams.get('focus') === '1';
  const initialCache = getCached<StudioPageCache>(
    makeStudioCacheKey(queryTopicId, queryArticleId),
  );
  const initialArticle = initialCache?.ctx.article ?? null;
  const initialStrictlyActive = useMemo(
    () =>
      (initialCache?.ctx.active_templates ?? []).filter(
        (tpl) => tpl.status === 'active',
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const [loading, setLoading] = useState<boolean>(() => !initialCache);
  const [allTopics, setAllTopics] = useState<TopicBriefing[]>(
    () => initialCache?.topics ?? [],
  );
  const [topic, setTopic] = useState<TopicBriefing | null>(
    () => initialCache?.ctx.topic ?? null,
  );
  const [availableMaterials, setAvailableMaterials] = useState<Material[]>(
    () => initialCache?.ctx.available_materials ?? [],
  );
  const [selectedMaterialIds, setSelectedMaterialIds] = useState<number[]>(
    () => initialCache?.ctx.selected_material_ids ?? [],
  );
  const [activeTemplates, setActiveTemplates] = useState<Template[]>(
    () => initialStrictlyActive,
  );
  const [selectedTemplateId, setSelectedTemplateId] = useState<number | null>(() =>
    initialCache
      ? resolveDefaultTemplateId(
          initialStrictlyActive,
          initialArticle,
          initialCache.ctx.recommended_template_id,
        )
      : null,
  );
  const [recommendedTemplateId, setRecommendedTemplateId] = useState<number | null>(
    () => initialCache?.ctx.recommended_template_id ?? null,
  );
  const [personalViewpoint, setPersonalViewpoint] = useState<string>(
    () => initialArticle?.personal_viewpoint || '',
  );
  const [lengthPreset, setLengthPreset] =
    useState<WritingLengthPreset>('standard');
  const [stylePreset, setStylePreset] =
    useState<WritingStylePreset>('balanced');

  // Editable article state
  const [article, setArticle] = useState<Article | null>(() => initialArticle);
  const [draftTitle, setDraftTitle] = useState<string>(() => initialArticle?.title ?? '');
  const [draftOutline, setDraftOutline] = useState<string[]>(
    () => initialArticle?.outline ?? [],
  );
  const [draftMarkdown, setDraftMarkdown] = useState<string>(
    () => initialArticle?.content_markdown ?? '',
  );
  const [draftStatus, setDraftStatus] = useState<ArticleStatus>(
    () => initialArticle?.status ?? 'draft',
  );
  const [activeAnnotationId, setActiveAnnotationId] = useState<string | null>(null);
  const [focusSelectionRequest, setFocusSelectionRequest] = useState<FocusSelectionRequest | null>(null);
  const [loadingMaterialId, setLoadingMaterialId] = useState<number | null>(null);

  // Citation trace synchronization
  const [activeRefIndex, setActiveRefIndex] = useState<number | null>(null);
  const [highlightToken, setHighlightToken] = useState<number>(0);

  // Codex 3-pane & focus drawer UI state
  const [leftPaneOpen, setLeftPaneOpen] = useState<boolean>(true);
  const [rightPaneOpen, setRightPaneOpen] = useState<boolean>(true);
  const [leftTab, setLeftTab] = useState<'sources' | 'setup'>('sources');
  const [rightTab, setRightTab] = useState<StudioInspectorTab>('assistant');
  const [mobilePane, setMobilePane] = useState<'left' | 'center' | 'right'>(
    'center',
  );
  const [focusSourceDrawerOpen, setFocusSourceDrawerOpen] =
    useState<boolean>(false);
  const [focusImageDrawerOpen, setFocusImageDrawerOpen] =
    useState<boolean>(false);
  const [focusAnnotationsDrawerOpen, setFocusAnnotationsDrawerOpen] = useState(false);

  // AI image generation
  const [imageConfig, setImageConfig] = useState<StudioImageConfig | null>(
    () => initialCache?.ctx.image_config ?? null,
  );
  useEffect(() => {
    const update = () => {
      void apiRequest<StudioImageConfig>('/studio/image-config')
        .then(setImageConfig)
        .catch(() => setFeedback({ variant: 'error', message: '生图配置刷新失败，请稍后刷新页面。' }));
    };
    window.addEventListener('contentforge:image-config', update);
    return () => window.removeEventListener('contentforge:image-config', update);
  }, []);
  const [articleImages, setArticleImages] = useState<StudioGeneratedImage[]>(
    () => initialCache?.ctx.images ?? [],
  );
  const [isGeneratingImage, setIsGeneratingImage] = useState<boolean>(false);
  const [editorCursorPos, setEditorCursorPos] = useState<number | null>(null);

  // Async action states
  const [isGenerating, setIsGenerating] = useState<boolean>(false);
  const [isRegenerating, setIsRegenerating] = useState<boolean>(false);
  const [progress, setProgress] = useState<{
    variants: DraftVariant[];
    pending: boolean;
  } | null>(null);
  const [isSaving, setIsSaving] = useState<boolean>(false);
  const imageUndo = useRef<{ articleId: number; after: string; file: Blob | null } | null>(null);
  const [isSwitchingVariant, setIsSwitchingVariant] = useState(false);
  const [isCreatingAnnotation, setIsCreatingAnnotation] = useState(false);
  const [applyingAnnotationId, setApplyingAnnotationId] = useState<string | null>(null);
  const [isApplyingAllAnnotations, setIsApplyingAllAnnotations] = useState(false);
  const [annotationAction, setAnnotationAction] = useState<{ kind: 'delete' | 'undo'; id: string } | null>(null);
  const [isExportingWechat, setIsExportingWechat] = useState<boolean>(false);
  const [justCopiedWechat, setJustCopiedWechat] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<FeedbackBanner | null>(null);
  const contextVersion = useRef(0);
  const createdArticleId = useRef<number | null>(null);
  const articleMutation = useRef<number | null>(null);
  const restoredAnnotations = useRef(new Set<string>());

  const startArticleMutation = useCallback(() => {
    if (articleMutation.current !== null) return false;
    articleMutation.current = contextVersion.current;
    return true;
  }, []);
  const isCurrentMutation = useCallback(() => articleMutation.current === contextVersion.current, []);

  const actionsDisabled = loading || isGenerating || isRegenerating || isSaving ||
    isExportingWechat || isSwitchingVariant || isCreatingAnnotation || applyingAnnotationId !== null ||
    isApplyingAllAnnotations || annotationAction !== null;
  const selectedVariantId = article?.selected_variant_id ?? null;
  const draftVariants = useMemo(() => {
    return mergeDraftVariants(article?.draft_variants, progress?.variants).map(variant =>
      variant.id === selectedVariantId
        ? { ...variant, title: draftTitle, outline: draftOutline, content_markdown: draftMarkdown }
        : variant,
    );
  }, [progress, article?.draft_variants, selectedVariantId, draftTitle, draftOutline, draftMarkdown]);
  const pendingVariants = Boolean(progress?.pending && draftVariants.length < 3);
  const activeVariant = useMemo(
    () => draftVariants.find((v) => v.id === selectedVariantId),
    [draftVariants, selectedVariantId],
  );
  const annotations = article?.annotations ?? EMPTY_ANNOTATIONS;
  const activeVariantAnnotations = useMemo(() => annotations.filter((annotation) =>
    selectedVariantId === null || annotation.variant_id === selectedVariantId,
  ), [annotations, selectedVariantId]);
  const openAnnotationCount = activeVariantAnnotations.filter((annotation) => annotation.status === 'open').length;
  const hasUnsavedChanges = Boolean(article && (
    draftTitle !== article.title || draftMarkdown !== article.content_markdown ||
    draftStatus !== article.status || personalViewpoint !== (article.personal_viewpoint || '') ||
    draftOutline.length !== article.outline.length ||
    draftOutline.some((item, index) => item !== article.outline[index])
  ));

  const applyArticleToEditor = useCallback((nextArticle: Article | null) => {
    imageUndo.current = null;
    setArticle(nextArticle);
    if (nextArticle) {
      setDraftTitle(nextArticle.title);
      setDraftOutline(nextArticle.outline);
      setDraftMarkdown(nextArticle.content_markdown);
      setDraftStatus(nextArticle.status);
      setPersonalViewpoint(nextArticle.personal_viewpoint || '');
    } else {
      setDraftTitle('');
      setDraftOutline([]);
      setDraftMarkdown('');
      setDraftStatus('draft');
      setPersonalViewpoint('');
    }
    setActiveRefIndex(null);
    setActiveAnnotationId(null);
    setFocusSelectionRequest(null);
    setEditorCursorPos(null);
  }, []);

  const applyStudioState = useCallback(
    (
      ctx: StudioContext,
      topicsData: TopicBriefing[],
    ) => {
      const strictlyActive = ctx.active_templates.filter(
        (tpl) => tpl.status === 'active',
      );
      setAllTopics(topicsData);
      setTopic(ctx.topic);
      setAvailableMaterials(ctx.available_materials);
      setSelectedMaterialIds(ctx.selected_material_ids);
      setActiveTemplates(strictlyActive);
      setRecommendedTemplateId(ctx.recommended_template_id);
      setImageConfig(ctx.image_config ?? null);
      setSelectedTemplateId(
        resolveDefaultTemplateId(strictlyActive, ctx.article, ctx.recommended_template_id),
      );
      applyArticleToEditor(ctx.article);
      const eventId = getStudioEventId(ctx.topic);
      setLeftTab(ctx.article || eventId ? 'sources' : 'setup');
      if (eventId && !ctx.article) setMobilePane('left');
      setArticleImages(ctx.images ?? []);
    },
    [applyArticleToEditor],
  );

  const loadContext = useCallback(
    async (opts: { topicId?: number | null; articleId?: number | null }, signal: AbortSignal) => {
      contextVersion.current += 1;
      setProgress(null);
      const cacheKey = makeStudioCacheKey(opts.topicId ?? null, opts.articleId ?? null);
      const cached = getCached<StudioPageCache>(cacheKey);
      if (cached) {
        applyStudioState(cached.ctx, cached.topics);
        setLoading(false);
      } else {
        setLoading(true);
      }
      setFeedback(null);
      try {
        // The topic switcher is independent of the editor and AIHOT timeline.
        const options = dedupeInFlight('studio:topic-options', fetchTopicsForStudio)
          .then(result => result.data, () => cached?.topics ?? []);
        const { data: ctx } = await dedupeInFlight(cacheKey, () => fetchStudioContext(opts));
        if (signal.aborted) return;
        const id = getStudioEventId(ctx.topic);
        if (id) prepareReports(id);
        const initial = cached?.topics ?? (ctx.topic ? [ctx.topic] : []);
        applyStudioState(ctx, initial);
        setCached<StudioPageCache>(cacheKey, { ctx, topics: initial });
        void options.then(topics => {
          if (signal.aborted || !topics.length) return;
          setAllTopics(topics);
          setCached<StudioPageCache>(cacheKey, { ctx, topics });
        });
      } catch (err) {
        if (signal.aborted) return;
        const msg =
          err instanceof Error ? err.message : '加载写作工作台上下文失败';
        setFeedback({ variant: 'error', message: msg });
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    },
    [applyStudioState],
  );

  useEffect(() => {
    // The first available variant is already in the editor. Do not refetch it
    // over edits made while the URL changes from a topic to the saved article.
    if (queryArticleId && queryArticleId === createdArticleId.current) {
      createdArticleId.current = null;
      return;
    }
    const controller = new AbortController();
    void loadContext({ topicId: queryTopicId, articleId: queryArticleId }, controller.signal);
    return () => controller.abort();
  }, [queryTopicId, queryArticleId, loadContext]);

  useEffect(() => {
    if (!focusMode) {
      setFocusSourceDrawerOpen(false);
      setFocusImageDrawerOpen(false);
      setFocusAnnotationsDrawerOpen(false);
    }
  }, [focusMode]);

  useEffect(() => {
    if (!focusSourceDrawerOpen && !focusImageDrawerOpen) return;
    const handleEsc = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setFocusSourceDrawerOpen(false);
        setFocusImageDrawerOpen(false);
      }
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [focusSourceDrawerOpen, focusImageDrawerOpen]);

  const linkedMaterialIds = useMemo(
    () => (topic?.materials ?? []).map((m) => m.id),
    [topic],
  );

  const selectedTemplate = useMemo(
    () => activeTemplates.find((t) => t.id === selectedTemplateId) ?? null,
    [activeTemplates, selectedTemplateId],
  );


  const charCount = draftCharCount(draftMarkdown);

  const setFocusMode = (nextFocus: boolean) => {
    const nextParams = new URLSearchParams(searchParams);
    if (nextFocus) {
      nextParams.set('focus', '1');
    } else {
      nextParams.delete('focus');
    }
    setSearchParams(nextParams, { replace: true });
  };

  const handleTopicSwitch = (nextTopicIdRaw: string) => {
    const nextTopicId = Number(nextTopicIdRaw);
    if (!nextTopicId || actionsDisabled) return;
    const nextParams = new URLSearchParams();
    nextParams.set('topicId', String(nextTopicId));
    if (focusMode) {
      nextParams.set('focus', '1');
    }
    setSearchParams(nextParams);
  };

  const handleToggleMaterial = (materialId: number) => {
    setSelectedMaterialIds((prev) =>
      prev.includes(materialId)
        ? prev.filter((id) => id !== materialId)
        : [...prev, materialId],
    );
  };

  const handleSelectLinkedOnly = () => {
    if (linkedMaterialIds.length > 0) {
      setSelectedMaterialIds(linkedMaterialIds);
    }
  };

  const handleExpandStudioMaterial = useCallback(async (material: Material) => {
    if (material.content && material.content.length > 0) {
      return;
    }
    setLoadingMaterialId(material.id);
    try {
      const res = await fetchStudioMaterialDetail(material.id);
      if (res.data) {
        const fullMat = res.data;
        setAvailableMaterials((prev) =>
          prev.map((item) => (item.id === material.id ? fullMat : item)),
        );
      }
    } finally {
      setLoadingMaterialId((prev) => (prev === material.id ? null : prev));
    }
  }, []);

  const handleCitationClick = (refIndex: number) => {
    setActiveRefIndex(refIndex);
    setHighlightToken((n) => n + 1);
    if (focusMode) {
      setFocusImageDrawerOpen(false);
      setFocusAnnotationsDrawerOpen(false);
      setFocusSourceDrawerOpen(true);
    } else {
      setLeftPaneOpen(true);
      setLeftTab('sources');
      setMobilePane('left');
    }
  };

  const eventId = getStudioEventId(topic);
  const timeline = useStudioReports(
    eventId,
    topic && incoming.current?.topicId === topic.id ? incoming.current.reportKeys : undefined,
  );
  const checkedReports = useMemo(
    () => timeline.story?.reports.filter(report => timeline.keys.includes(report.key)) ?? [],
    [timeline.story, timeline.keys],
  );
  const citedIds = article?.citations.flatMap(c => c.material_id == null ? [] : [c.material_id]) ?? [];
  const selectedCount = !eventId ? selectedMaterialIds.length
    : !timeline.story && timeline.error ? citedIds.length : timeline.keys.length;
  const availableCount = eventId ? timeline.story?.reports.length ?? 0 : availableMaterials.length;
  const reportImageIds = timeline.images.map(image => image.id);
  const imageFeedback = (result: Article) => {
    if (!eventId) return '';
    const count = result.content_markdown.match(/^!\[[^\]]*\]\(\S+\)$/gm)?.length ?? 0;
    const fallback = result.draft_variants?.find(v => v.id === result.selected_variant_id)?.fallback_image_count;
    if (fallback) return '已插入 ' + count + ' 张原图，其中 ' + fallback + ' 张由系统补排。';
    return count
      ? '当前方案已' + (reportImageIds.length ? '由写作模型排版原图 ' : '自动配图 ') + count + ' 张。'
      : '当前方案未匹配到合适的报道原图。';
  };
  const resolveMaterialIds = async () => {
    if (!eventId) return selectedMaterialIds;
    if (!timeline.story && timeline.error) return citedIds;
    const ids = await timeline.resolve();
    if (!isCurrentMutation()) throw new Error('当前选题已更换');
    return ids;
  };

  const showSources = () => {
    if (focusMode) {
      setFocusSourceDrawerOpen(true);
      return;
    }
    setLeftTab('sources');
    setLeftPaneOpen(true);
    setMobilePane('left');
  };

  const followDraft = async ({ data, events }: Awaited<ReturnType<typeof startStudioDraft>>) => {
    const version = contextVersion.current;
    const removeOldImages = (released?: string[]) => {
      if (!released?.length) return;
      invalidateCache('studio:originals:' + data.id + ':');
      if (version === contextVersion.current) {
        setArticleImages(images => remainingImages(images, data.id, released));
      }
    };
    removeOldImages(data.released_images);
    const variants = [...(data.draft_variants ?? [])];
    setProgress({ variants: [...variants], pending: true });
    try {
      for await (const event of events) {
        invalidateCache('studio:ctx:');
        invalidateCache('articles:');
        if (!('variant' in event)) continue;
        removeOldImages(event.released_images);
        if (version !== contextVersion.current) continue;
        variants.push(event.variant);
        setProgress({ variants: [...variants], pending: true });
      }
      if (version === contextVersion.current && variants.length < 3) {
        setFeedback({ variant: 'warning', message: `已保存 ${variants.length} 套初稿，其余方案未生成成功。` });
      }
    } catch (err) {
      if (version === contextVersion.current) {
        setFeedback({ variant: 'warning', message: err instanceof Error ? err.message : '连接中断，已完成的方案已保存。' });
      }
    } finally {
      if (version === contextVersion.current) setProgress({ variants, pending: false });
    }
  };

  const handleGenerateDraft = async () => {
    if (actionsDisabled || pendingVariants || timeline.recommending) return;
    if (!topic) {
      setFeedback({
        variant: 'warning',
        message: '请先选择一个选题，或从「今日选题」进入写作。',
      });
      return;
    }
    if (!selectedTemplateId) {
      setFeedback({
        variant: 'warning',
        message: '当前没有处于「启用」状态的模板，请先在「写作模板」中启用至少一套模板。',
      });
      return;
    }
    if (!selectedCount) {
      showSources();
      setFeedback({
        variant: 'warning',
        message: '请至少勾选 1 条参考素材再起草初稿（模板负责结构 · 素材负责事实）。',
      });
      return;
    }

    if (!startArticleMutation()) return;
    setIsGenerating(true);
    setFeedback(null);
    try {
      const inputs = {
        material_ids: await resolveMaterialIds(),
        report_image_ids: reportImageIds,
        template_id: selectedTemplateId,
        personal_viewpoint: personalViewpoint.trim(),
        length_preset: lengthPreset,
        style_preset: stylePreset,
        memory_id: useMemory ? memoryId : undefined,
      };

      const res = article
        ? await startStudioDraft(inputs, article.id)
        : await startStudioDraft({ ...inputs, topic_id: topic.id });
      if (!isCurrentMutation()) return;
      invalidateCache('studio:');
      invalidateCache('articles:');
      invalidateCache('topics:');
      applyArticleToEditor(res.data);
      void followDraft(res);
      if (!article) {
        createdArticleId.current = res.data.id;
        const next = new URLSearchParams(searchParams);
        next.delete('topicId');
        next.set('articleId', String(res.data.id));
        setSearchParams(next, { replace: true });
      }
      setLeftTab('sources');
      setMobilePane('center');
      setFeedback({
        variant: 'success',
        message: `初稿已保存（v${res.data.generation_count}），可以开始编辑。` + imageFeedback(res.data),
      });
    } catch (err) {
      if (!isCurrentMutation()) return;
      const msg = err instanceof Error ? err.message : '生成初稿失败';
      setFeedback({ variant: 'error', message: msg });
    } finally {
      articleMutation.current = null;
      setIsGenerating(false);
    }
  };

  const handleRegenerateArticle = async (nextTemplateId: number | null, instruction?: string) => {
    if (!selectedCount) {
      showSources();
      setFeedback({ variant: 'error', message: '请至少选择一条参考素材。' });
      return;
    }
    if (!article || actionsDisabled || pendingVariants || timeline.recommending || !startArticleMutation()) return;
    const targetTemplate =
      activeTemplates.find((t) => t.id === nextTemplateId) ?? selectedTemplate;

    setIsRegenerating(true);
    setFeedback(null);
    try {
      const res = await startStudioDraft(
        {
          template_id: nextTemplateId ?? undefined,
          personal_viewpoint: personalViewpoint.trim(),
          instruction,
          material_ids: await resolveMaterialIds(),
          report_image_ids: reportImageIds,
          length_preset: lengthPreset,
          style_preset: stylePreset,
          memory_id: useMemory ? memoryId : undefined,
        },
        article.id,
      );
      if (!isCurrentMutation()) return;
      invalidateCache('studio:');
      invalidateCache('articles:');
      if (nextTemplateId !== null) setSelectedTemplateId(nextTemplateId);
      applyArticleToEditor(res.data);
      void followDraft(res);
      setFeedback({
        variant: 'success',
        message: (instruction
          ? `已按补充指令重新起草，当前为 v${res.data.generation_count}。`
          : `已切换模板「${targetTemplate?.name ?? ''}」重写初稿，当前为 v${res.data.generation_count}。`) + imageFeedback(res.data),
      });
    } catch (err) {
      if (!isCurrentMutation()) return;
      const msg = err instanceof Error ? err.message : '重写初稿失败';
      setFeedback({ variant: 'error', message: msg });
    } finally {
      articleMutation.current = null;
      setIsRegenerating(false);
    }
  };

  const persistEditor = useCallback(async (currentArticle: Article, imageMarkdown?: string, undo = false) => {
    const payload: SaveArticlePayload = imageMarkdown !== undefined ? {
      expected_updated_at: currentArticle.updated_at,
      content_markdown: imageMarkdown,
    } : {
      expected_updated_at: currentArticle.updated_at,
      title: draftTitle.trim() || currentArticle.title,
      outline: draftOutline.filter((item) => item.trim().length > 0),
      content_markdown: draftMarkdown,
      status: draftStatus,
      personal_viewpoint: personalViewpoint.trim(),
    };
    let restore: Blob | undefined;
    const previous = imageUndo.current;
    if (undo && previous?.articleId === currentArticle.id && previous.after === currentArticle.content_markdown) {
      if (!previous.file) throw new Error('本次操作没有可用的图片副本，请从参考素材重新插入。');
      restore = previous.file;
    }
    const path = !undo && imageMarkdown !== undefined && lastImageRemoved(currentArticle, imageMarkdown);
    const file = path ? await fetch(path, { cache: 'force-cache', signal: AbortSignal.timeout(5000) })
      .then(response => response.ok && response.headers.get('content-type')?.startsWith('image/')
        ? response.blob() : null).catch(() => null) : null;
    if (!isCurrentMutation()) return null;
    const res = await saveStudioArticle(currentArticle.id, payload, restore);
    invalidateCache('studio:ctx:');
    if (res.data.released_images) invalidateCache('studio:originals:' + currentArticle.id + ':');
    invalidateCache('articles:');
    if (!isCurrentMutation()) return null;
    if (res.data.images) setArticleImages(res.data.images);
    if (imageMarkdown !== undefined) {
      imageUndo.current = !undo && res.data.released_images?.length
        ? { articleId: currentArticle.id, after: res.data.content_markdown, file }
        : null;
      if (imageUndo.current && !file) {
        setFeedback({ variant: 'warning', message: '图片已删除。浏览器未能保留副本，无法撤销本次操作。' });
      }
    }
    setArticle(res.data);
    // An image edit only saves the body. Leave unsaved sidebar and title edits alone.
    if (imageMarkdown !== undefined) {
      setDraftMarkdown(current => undo || current === imageMarkdown ? res.data.content_markdown : current);
      return res.data;
    }
    setDraftTitle(res.data.title);
    setDraftOutline(res.data.outline);
    setDraftMarkdown(res.data.content_markdown);
    setDraftStatus(res.data.status);
    setPersonalViewpoint(res.data.personal_viewpoint || '');
    return res.data;
  }, [draftTitle, draftOutline, draftMarkdown, draftStatus, personalViewpoint, isCurrentMutation]);

  const handleSave = useCallback(async (imageMarkdown?: string, undo = false) => {
    if (!article || actionsDisabled || !startArticleMutation()) return false;
    setIsSaving(true);
    setFeedback(null);
    if (imageMarkdown !== undefined && !undo) {
      setDraftMarkdown(imageMarkdown);
      setEditorCursorPos(null);
    }
    try {
      if (!await persistEditor(article, imageMarkdown, undo)) return false;
      if (imageMarkdown === undefined) setFeedback({
        variant: 'success',
        message: '稿件修改与状态已保存。',
      });
      return true;
    } catch (err) {
      if (!isCurrentMutation()) return false;
      const msg = err instanceof Error ? err.message : '保存修改失败';
      setFeedback({ variant: 'error', message: msg });
      return false;
    } finally {
      articleMutation.current = null;
      setIsSaving(false);
    }
  }, [article, actionsDisabled, startArticleMutation, isCurrentMutation, persistEditor]);

  const openPublication = async () => {
    if (!article || actionsDisabled || (hasUnsavedChanges && !await handleSave())) return;
    setPublishOpen(true);
  };

  const publish = async (id: number, payload: PublishBackfillPayload) => {
    if (!article || publishing) return;
    setPublishing(true);
    try {
      const res = await backfillArticlePublish(id, payload);
      const updated = res.data;
      setArticle({ ...article, ...updated });
      setDraftStatus(updated.status);
      invalidateCache('articles:');
      invalidateCache('studio:');
      setMemoryVersion(v => v + 1);
      setPublishOpen(false);
      setFeedback({ variant: 'success', message: publicationMessage(updated.writing_report) });
    } catch (error) {
      setFeedback({variant: 'error', message: error instanceof Error ? error.message : '终稿保存失败'});
      throw error;
    } finally {
      setPublishing(false);
    }
  };

  // Global Ctrl+S / Cmd+S shortcut
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!publishOpen && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault();
        void handleSave();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleSave, publishOpen]);

  const handleOpenDedicatedPage = async () => {
    if (actionsDisabled) return;
    if (article && hasUnsavedChanges && !await handleSave()) return;
    const nextParams = new URLSearchParams();
    if (article) {
      nextParams.set('articleId', String(article.id));
    } else if (topic) {
      nextParams.set('topicId', String(topic.id));
    }
    nextParams.set('focus', '1');
    const url = `/studio?${nextParams.toString()}`;
    window.open(url, '_blank', 'noopener,noreferrer');
  };

  const handleCopyWechat = async () => {
    if (!article || actionsDisabled || !startArticleMutation()) return;
    setIsExportingWechat(true);
    try {
      const saved = hasUnsavedChanges ? await persistEditor(article) : article;
      if (!saved) return;

      const exportRes = await exportStudioArticleWechat(article.id);
      if (!isCurrentMutation()) return;

      const mode = await copyWechatRichText(
        exportRes.data.html,
        exportRes.data.plain_text,
      );
      if (!isCurrentMutation()) return;
      setJustCopiedWechat(true);
      window.setTimeout(() => setJustCopiedWechat(false), 2600);
      setFeedback({
        variant: 'success',
        message:
          mode === 'rich'
            ? '已复制带排版样式的公众号富文本，可直接粘贴到公众号编辑器。'
            : '当前浏览器不支持富文本剪贴板，已自动降级复制纯文本内容。',
      });
    } catch (err) {
      if (!isCurrentMutation()) return;
      const msg = err instanceof Error ? err.message : '复制到公众号失败';
      setFeedback({ variant: 'error', message: msg });
    } finally {
      articleMutation.current = null;
      setIsExportingWechat(false);
    }
  };

  const handleSelectVariant = async (variantId: string) => {
    if (!article || actionsDisabled) return false;
    if (variantId === selectedVariantId) return true;
    if (!startArticleMutation()) return false;
    setIsSwitchingVariant(true);
    setFeedback(null);
    try {
      const res = await selectStudioArticleVariant(article.id, {
        variant_id: variantId,
        expected_updated_at: article.updated_at,
        current_title: draftTitle,
        current_title_options: article.title_options,
        current_outline: draftOutline,
        current_content_markdown: draftMarkdown,
      });
      if (!isCurrentMutation()) return false;
      invalidateCache('studio:');
      imageUndo.current = null;
      if (res.data.images) setArticleImages(res.data.images);
      setArticle({ ...res.data, annotations: res.data.annotations ?? annotations });
      setDraftTitle(res.data.title);
      setDraftOutline(res.data.outline);
      setDraftMarkdown(res.data.content_markdown);
      setActiveRefIndex(null);
      setActiveAnnotationId(null);
      setFocusSelectionRequest(null);
      setEditorCursorPos(null);
      return true;
    } catch (err) {
      if (isCurrentMutation()) {
        const message = err instanceof Error ? err.message : '切换初稿方案失败';
        setFeedback({ variant: 'error', message });
      }
      return false;
    } finally {
      articleMutation.current = null;
      setIsSwitchingVariant(false);
    }
  };

  const handleOpenAnnotationsPanel = () => {
    if (focusMode) {
      setFocusSourceDrawerOpen(false);
      setFocusImageDrawerOpen(false);
      setFocusAnnotationsDrawerOpen(true);
    } else {
      setRightPaneOpen(true);
      setRightTab('annotations');
      setMobilePane('right');
    }
  };

  const handlePreviewAnnotationClick = (annotation: ArticleAnnotation) => {
    setActiveAnnotationId(annotation.id);
    handleOpenAnnotationsPanel();
  };

  const handleJumpToAnnotation = (annotation: ArticleAnnotation) => {
    const range = resolveStudioAnnotationRange(draftMarkdown, annotation);
    setFocusAnnotationsDrawerOpen(false);
    if (!range) {
      setFeedback({ variant: 'warning', message: '当前正文中找不到该标注片段，可能已被编辑。' });
      return;
    }
    setActiveAnnotationId(annotation.id);
    setMobilePane('center');
    setFocusSelectionRequest(range);
  };

  const updateAnnotationRevision = (
    data: { article: Article; annotations: ArticleAnnotation[] },
    hasRevision: boolean,
  ) => {
    invalidateCache('studio:');
    setArticle({ ...data.article, annotations: data.annotations });
    if (hasRevision) {
      setDraftMarkdown(data.article.content_markdown);
      setFocusSelectionRequest(null);
      setEditorCursorPos(null);
    }
  };

  const handleCreateAnnotation = async (payload: CreateAnnotationPayload, rewrite: boolean) => {
    if (!article || actionsDisabled || !startArticleMutation()) return false;
    setIsCreatingAnnotation(true);
    setFeedback(null);
    let created = false;
    try {
      const res = await createStudioArticleAnnotation(article.id, { ...payload, variant_id: selectedVariantId });
      if (!isCurrentMutation()) return false;
      created = true;
      const nextAnnotations = [...annotations, res.data];
      const annotatedArticle = { ...article, annotations: nextAnnotations };
      invalidateCache('studio:');
      setArticle(annotatedArticle);
      setActiveAnnotationId(res.data.id);
      setRightTab('annotations');
      if (!rewrite) {
        setFeedback({ variant: 'success', message: '标注已添加，可在「标注修改」中查看。' });
        return true;
      }

      setApplyingAnnotationId(res.data.id);
      setIsCreatingAnnotation(false);
      const applied = await applyStudioArticleAnnotation(
        article.id, res.data.id, { content_markdown: draftMarkdown }
      );
      if (!isCurrentMutation()) return false;
      updateAnnotationRevision(applied.data, true);
      setFeedback({ variant: 'success', message: '已改写选中片段。' });
      return true;
    } catch (err) {
      if (isCurrentMutation()) {
        const message = err instanceof Error ? err.message : (created ? '改写失败' : '添加标注失败');
        setFeedback({ variant: 'error', message: created ? `标注已保存，可在「标注修改」中重试。 ${message}` : message });
      }
      return created;
    } finally {
      articleMutation.current = null;
      setIsCreatingAnnotation(false);
      setApplyingAnnotationId(null);
    }
  };

  const handleApplyAnnotation = async (annotation: ArticleAnnotation, comment: string) => {
    if (!article || actionsDisabled || !startArticleMutation()) return;
    setApplyingAnnotationId(annotation.id);
    setFeedback(null);
    try {
      const res = await applyStudioArticleAnnotation(
        article.id, annotation.id, { content_markdown: draftMarkdown, comment }
      );
      if (!isCurrentMutation()) return;
      updateAnnotationRevision(res.data, true);
      setActiveAnnotationId(annotation.id);
      setFeedback({ variant: 'success', message: '已按建议改写此段。' });
    } catch (err) {
      if (isCurrentMutation()) {
        const message = err instanceof Error ? err.message : '应用标注失败';
        setFeedback({ variant: 'error', message });
      }
    } finally {
      articleMutation.current = null;
      setApplyingAnnotationId(null);
    }
  };

  const handleApplyAllAnnotations = async () => {
    if (!article || actionsDisabled || !openAnnotationCount || !startArticleMutation()) return;
    setIsApplyingAllAnnotations(true);
    setFeedback(null);
    try {
      const res = await applyAllStudioArticleAnnotations(
        article.id, { content_markdown: draftMarkdown, variant_id: selectedVariantId }
      );
      if (!isCurrentMutation()) return;
      const { applied_count: appliedCount, skipped_ids: skippedIds } = res.data;
      updateAnnotationRevision(res.data, appliedCount > 0);
      setFeedback({
        variant: skippedIds.length ? 'warning' : 'success',
        message: skippedIds.length
          ? `已改写 ${appliedCount} 处，另有 ${skippedIds.length} 条标注未能应用。`
          : `已批量改写 ${appliedCount} 处。`,
      });
    } catch (err) {
      if (isCurrentMutation()) {
        const message = err instanceof Error ? err.message : '批量应用标注失败';
        setFeedback({ variant: 'error', message });
      }
    } finally {
      articleMutation.current = null;
      setIsApplyingAllAnnotations(false);
    }
  };

  const handleRemoveAnnotation = async (annotation: ArticleAnnotation, kind: 'delete' | 'undo') => {
    if (!article || actionsDisabled || !startArticleMutation()) return;
    setAnnotationAction({ kind, id: annotation.id });
    setFeedback(null);
    let currentArticle = article;
    const undoKey = `${article.id}:${annotation.id}`;
    try {
      if (kind === 'undo' && !restoredAnnotations.current.has(undoKey)) {
        const range = resolveStudioAnnotationRange(draftMarkdown, annotation);
        if (!range) throw new Error('当前正文中找不到改写后的片段，可能已被编辑。');
        const restoredMarkdown = draftMarkdown.slice(0, range.start) + annotation.selected_text + draftMarkdown.slice(range.end);
        // Persist the restored text before removing the applied record, so a failed save keeps undo available.
        const saved = await saveStudioArticle(article.id, {
          expected_updated_at: article.updated_at,
          content_markdown: restoredMarkdown,
        });
        restoredAnnotations.current.add(undoKey);
        if (!isCurrentMutation()) return;
        currentArticle = saved.data;
        invalidateCache('studio:');
        setArticle(currentArticle);
        setDraftMarkdown(currentArticle.content_markdown);
        setFocusSelectionRequest(null);
        setEditorCursorPos(null);
      }

      const res = await deleteStudioArticleAnnotation(article.id, annotation.id);
      if (!res.data.deleted && res.data.annotations.some((item) => item.id === annotation.id)) {
        throw new Error('未能删除该标注，请重试。');
      }
      restoredAnnotations.current.delete(undoKey);
      if (!isCurrentMutation()) return;
      invalidateCache('studio:');
      setArticle({ ...currentArticle, annotations: res.data.annotations });
      setActiveAnnotationId((current) => current === annotation.id ? null : current);
      setFeedback({ variant: 'success', message: kind === 'undo' ? '已恢复改写前的文字。' : '已删除标注。' });
    } catch (err) {
      if (isCurrentMutation()) {
        const message = err instanceof Error ? err.message : '处理标注失败';
        setFeedback({
          variant: 'error',
          message: kind === 'undo' && restoredAnnotations.current.has(undoKey) ? `文字已恢复，可重试清除标注。 ${message}` : message,
        });
      }
    } finally {
      articleMutation.current = null;
      setAnnotationAction(null);
    }
  };

  const handleDownloadMarkdown = () => {
    if (!article) return;
    downloadMarkdownFile(
      draftTitle.trim() || article.title,
      draftMarkdown,
    );
    setFeedback({
      variant: 'info',
      message: `已导出 Markdown：${draftTitle.trim() || article.title}.md`,
    });
  };

  const handleOpenImagesPanel = () => {
    if (focusMode) {
      setFocusSourceDrawerOpen(false);
      setFocusAnnotationsDrawerOpen(false);
      setFocusImageDrawerOpen(true);
    } else {
      setRightPaneOpen(true);
      setRightTab('images');
      setMobilePane('right');
    }
  };

  const handleGenerateImage = async (payload: GenerateImagePayload) => {
    setIsGeneratingImage(true);
    setFeedback(null);
    try {
      const res = await generateStudioImage(payload);
      invalidateCache('studio:');
      setArticleImages((prev) => [res.data, ...prev]);
      setFeedback({
        variant: 'success',
        message: '配图生成完成，可插入文首或正文光标处。',
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : '生成配图失败';
      setFeedback({ variant: 'error', message: msg });
    } finally {
      setIsGeneratingImage(false);
    }
  };

  const handleInsertImageMarkdown = (
    markdownSnippet: string,
    placement: 'top' | 'cursor' | 'end',
  ) => {
    if (actionsDisabled || articleMutation.current !== null) return;
    if (!article) {
      setFeedback({
        variant: 'warning',
        message: '请先生成初稿，再将配图插入正文。',
      });
      return;
    }

    const firstHeading = draftMarkdown.match(/^#\s[^\r\n]+(?:\r?\n)*/)?.[0];
    const offset = placement === 'top' ? firstHeading?.length ?? 0
      : placement === 'cursor' ? editorCursorPos ?? draftMarkdown.length : draftMarkdown.length;
    void handleSave(insertImage(draftMarkdown, offset, markdownSnippet));
    setMobilePane('center');
    setFocusImageDrawerOpen(false);
  };

  const sourcePane = eventId ? (
    <StudioReports
      key={eventId}
      timeline={timeline}
      context={{
        title: (draftTitle || topic?.title || '').slice(0, 500),
        personal_viewpoint: personalViewpoint.trim().slice(0, 1000),
        outline: draftOutline.join('\n').slice(0, 1500),
      }}
      disabled={actionsDisabled}
    />
  ) : (
    <SourceTracePane
      availableMaterials={availableMaterials}
      linkedMaterialIds={linkedMaterialIds}
      selectedMaterialIds={selectedMaterialIds}
      citations={article?.citations ?? []}
      activeRefIndex={activeRefIndex}
      highlightToken={highlightToken}
      embedded
      loadingMaterialId={loadingMaterialId}
      onExpandMaterial={(mat) => void handleExpandStudioMaterial(mat)}
      onToggleMaterial={handleToggleMaterial}
      onSelectMaterials={setSelectedMaterialIds}
      onSelectLinkedOnly={handleSelectLinkedOnly}
      onClearActiveRef={() => setActiveRefIndex(null)}
    />
  );

  const annotationPanel: StudioAnnotationsPanelProps = {
    annotations: activeVariantAnnotations,
    activeAnnotationId,
    applyingAnnotationId,
    annotationAction,
    applyingAll: isApplyingAllAnnotations,
    actionsDisabled,
    onJumpToAnnotation: handleJumpToAnnotation,
    onApplyAnnotation: handleApplyAnnotation,
    onApplyAll: handleApplyAllAnnotations,
    onDeleteAnnotation: (annotation) => void handleRemoveAnnotation(annotation, 'delete'),
    onUndoAnnotation: (annotation) => void handleRemoveAnnotation(annotation, 'undo'),
  };

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-[#faf8f5]">
      {/* Slim Top Command Bar */}
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[#d1d1cd] bg-[#f4f1ea]/85 px-4 py-2">
        {/* Left: Back Navigation + Context Title & Status */}
        <div className="flex min-w-0 flex-wrap items-center gap-2.5">
          {focusMode ? (
            <Button
              variant="ghost"
              size="xs"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => setFocusMode(false)}
            >
              返回三栏
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="xs"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/topics')}
            >
              选题
            </Button>
          )}

          <div className="hidden h-4 w-px bg-[#d1d1cd] sm:block" />

          <div className="flex min-w-0 items-center gap-2">
            <h1 className="max-w-[200px] truncate text-[14px] font-medium text-[#27251e] sm:max-w-[300px]">
              {draftTitle || topic?.title || '写作工作台'}
            </h1>

            {article && (
              <>
                <span className="hidden text-[11px] font-normal text-[#92918b] tabular-nums sm:inline">
                  {charCount.toLocaleString('zh-CN')} 字 ·{' '}
                  <span className={hasUnsavedChanges ? 'text-[#016a71]' : undefined}>
                    {isSaving ? '保存中…' : hasUnsavedChanges ? '未保存' : '已保存'}
                  </span>
                </span>

                <select
                  value={draftStatus}
                  disabled={actionsDisabled}
                  onChange={(e) => {
                    if (e.target.value === 'published') void openPublication();
                    else setDraftStatus(e.target.value as ArticleStatus);
                  }}
                  aria-label="稿件状态"
                  className="rounded-[6px] border border-[#d1d1cd] bg-[#fdfbfa] px-2 py-0.5 text-[11px] font-normal text-[#27251e] transition-colors focus:border-[#016a71]/60 focus:outline-none"
                >
                  {STATUS_OPTIONS.map((statusKey) => (
                    <option key={statusKey} value={statusKey}>
                      {ARTICLE_STATUS_LABELS[statusKey]}
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>
        </div>

        {/* Right: Quiet Pane Toggles + Overflow Menu + Save & Copy */}
        <div className="flex flex-wrap items-center gap-1.5">
          {!focusMode && (
            <>
              <button
                type="button"
                onClick={() => setLeftPaneOpen((prev) => !prev)}
                title={leftPaneOpen ? '收起左侧素材栏' : '展开左侧素材栏'}
                aria-label={leftPaneOpen ? '收起左侧素材栏' : '展开左侧素材栏'}
                aria-pressed={leftPaneOpen}
                className={`hidden h-7 w-7 items-center justify-center rounded-[6px] transition-colors lg:inline-flex ${
                  leftPaneOpen
                    ? 'bg-[#ece8df] text-[#27251e]'
                    : 'text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]'
                }`}
              >
                <PanelLeft className="h-4 w-4" />
              </button>
              <button
                type="button"
                onClick={() => setRightPaneOpen((prev) => !prev)}
                title={rightPaneOpen ? '收起右侧助手栏' : '展开右侧助手栏'}
                aria-label={rightPaneOpen ? '收起右侧助手栏' : '展开右侧助手栏'}
                aria-pressed={rightPaneOpen}
                className={`hidden h-7 w-7 items-center justify-center rounded-[6px] transition-colors lg:inline-flex ${
                  rightPaneOpen
                    ? 'bg-[#ece8df] text-[#27251e]'
                    : 'text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]'
                }`}
              >
                <PanelRight className="h-4 w-4" />
              </button>
            </>
          )}

          <ActionMenu
            size="xs"
            ariaLabel="工作台更多操作"
            items={[
              {
                label: '查看素材溯源',
                hidden: !focusMode,
                onClick: () => {
                  setFocusImageDrawerOpen(false);
                  setFocusAnnotationsDrawerOpen(false);
                  setFocusSourceDrawerOpen(true);
                },
              },
              {
                label: `标注修改 (${openAnnotationCount})`,
                hidden: !focusMode || !article,
                onClick: handleOpenAnnotationsPanel,
              },
              {
                label: articleImages.length > 0 ? `AI 配图 (${articleImages.length})` : 'AI 配图',
                hidden: !focusMode,
                onClick: handleOpenImagesPanel,
              },
              {
                label: focusMode ? '退出专注模式' : '专注模式',
                onClick: () => setFocusMode(!focusMode),
              },
              {
                label: '新标签页编辑',
                disabled: actionsDisabled,
                onClick: () => void handleOpenDedicatedPage(),
              },
              {
                label: '导出 Markdown',
                hidden: !article,
                onClick: handleDownloadMarkdown,
              },
              {
                label: '发布与复盘',
                hidden: !article,
                disabled: actionsDisabled,
                onClick: () => void openPublication(),
              },
            ]}
          />

          {article && (
            <>
              <Button
                variant="outline"
                size="xs"
                loading={isSaving}
                disabled={actionsDisabled}
                onClick={() => void handleSave()}
                title="保存修改（快捷键 Ctrl+S / Cmd+S）"
              >
                保存
              </Button>
              <Button
                variant="primary"
                size="xs"
                loading={isExportingWechat}
                disabled={actionsDisabled}
                onClick={() => void handleCopyWechat()}
              >
                {justCopiedWechat ? '已复制' : '复制到公众号'}
              </Button>
            </>
          )}
        </div>
      </header>

      {/* Slim Dismissible Notice Strip */}
      <PublishBackfillModal open={publishOpen} article={article} submitting={publishing}
        onClose={() => setPublishOpen(false)} onSubmit={publish} />
      {feedback && (
        <div className="shrink-0 space-y-2 border-b border-[#e5e3de] bg-[#faf8f5] px-4 py-2">
          {feedback && (
            <NoticeBanner
              variant={feedback.variant}
              onDismiss={() => setFeedback(null)}
            >
              {feedback.message}
            </NoticeBanner>
          )}
        </div>
      )}

      {/* Mobile Pane Switcher (when not in Focus Mode) */}
      {!focusMode && !loading && (
        <div className="shrink-0 border-b border-[#e5e3de] bg-[#f4f1ea]/50 px-4 lg:hidden">
          <UnderlineTabs
            size="sm"
            value={mobilePane}
            onChange={(next) => setMobilePane(next as 'left' | 'center' | 'right')}
            items={[
              { value: 'left', label: '素材', count: selectedCount },
              { value: 'center', label: '正文' },
              { value: 'right', label: '助手' },
            ]}
          />
        </div>
      )}

      {/* Main Codex 3-Pane Body */}
      {loading ? (
        <div className="flex min-h-0 flex-1 items-center justify-center gap-2 text-[14px] font-normal text-[#72706b]">
          <Loader2 className="h-4 w-4 animate-spin text-[#27251e]" />
          正在载入写作工作台上下文...
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden lg:flex-row">
          {/* LEFT PANE: Topic & Setup + Traceable Sources */}
          {!focusMode && (
            <aside
              className={[
                'min-h-0 flex-col border-b border-[#d1d1cd] bg-[#faf8f5] lg:w-[310px] lg:shrink-0 lg:border-b-0 lg:border-r xl:w-[340px]',
                leftPaneOpen ? 'lg:flex' : 'lg:hidden',
                mobilePane === 'left' ? 'flex flex-1 lg:flex-none' : 'hidden',
              ].join(' ')}
            >
              {/* Left Sub-Tabs */}
              <div className="shrink-0 border-b border-[#e5e3de] px-3.5">
                <UnderlineTabs
                  size="sm"
                  value={leftTab}
                  onChange={(next) => setLeftTab(next as 'sources' | 'setup')}
                  items={[
                    { value: 'sources', label: '参考素材', count: availableCount },
                    { value: 'setup', label: '选题与起草' },
                  ]}
                />
              </div>

              {leftTab === 'sources' ? (
                <div className="min-h-0 flex-1">
                  {sourcePane}
                </div>
              ) : (
                <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3.5">
                  <div className="space-y-1.5">
                    <SectionLabel>
                      <label htmlFor="studio-topic-select">当前选题</label>
                    </SectionLabel>
                    <select
                      id="studio-topic-select"
                      value={topic?.id ?? ''}
                      onChange={(e) => handleTopicSwitch(e.target.value)}
                      className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[13px] font-normal text-[#27251e] transition-colors focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
                    >
                      {allTopics.length === 0 && (
                        <option value="">暂无可用选题</option>
                      )}
                      {allTopics.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.title}
                        </option>
                      ))}
                    </select>
                    {topic?.why_worth_writing && (
                      <p className="rounded-[10px] border border-[#e5e3de] bg-[#f4f1ea]/70 px-3 py-2 text-[12px] leading-[1.5] text-[#72706b]">
                        切入参考：{topic.why_worth_writing}
                      </p>
                    )}
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <SectionLabel>
                        <label htmlFor="studio-template-select">
                          结构模板（仅启用）
                        </label>
                      </SectionLabel>
                      <span className="text-[11px] font-normal text-[#92918b]">
                        可用 {activeTemplates.length} 套
                      </span>
                    </div>
                    <select
                      id="studio-template-select"
                      value={selectedTemplateId ?? ''}
                      onChange={(e) =>
                        setSelectedTemplateId(
                          e.target.value ? Number(e.target.value) : null,
                        )
                      }
                      className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[13px] font-normal text-[#27251e] transition-colors focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
                    >
                      {activeTemplates.length === 0 ? (
                        <option value="">暂无已启用模板</option>
                      ) : (
                        activeTemplates.map((tpl) => (
                          <option key={tpl.id} value={tpl.id}>
                            【{TEMPLATE_CATEGORY_LABELS[tpl.category]}】
                            {tpl.name}
                            {tpl.id === recommendedTemplateId ? ' · 推荐' : ''}
                          </option>
                        ))
                      )}
                    </select>
                  </div>

                  <div className="space-y-1.5">
                    <SectionLabel>
                      <label htmlFor="studio-viewpoint-input">
                        个人观点或切入角度（可选）
                      </label>
                    </SectionLabel>
                    <textarea
                      id="studio-viewpoint-input"
                      rows={3}
                      value={personalViewpoint}
                      readOnly={actionsDisabled}
                      onChange={(e) => setPersonalViewpoint(e.target.value)}
                      placeholder="例如：真正拖慢更新速度的不是文笔，而是缺少模板与素材拆开管理..."
                      className="w-full resize-none rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[13px] font-normal leading-[1.5] text-[#27251e] placeholder:text-[#92918b] transition-colors focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-2 border-t border-[#e5e3de] pt-3">
                    <div className="space-y-1">
                      <SectionLabel>
                        <label htmlFor="studio-length-select">篇幅</label>
                      </SectionLabel>
                      <select
                        id="studio-length-select"
                        value={lengthPreset}
                        disabled={actionsDisabled}
                        onChange={(e) =>
                          setLengthPreset(e.target.value as WritingLengthPreset)
                        }
                        className="w-full rounded-[10px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] font-normal text-[#27251e] focus:border-[#016a71]/60 focus:outline-none"
                      >
                        {LENGTH_PRESET_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="space-y-1">
                      <SectionLabel>
                        <label htmlFor="studio-style-select">风格</label>
                      </SectionLabel>
                      <select
                        id="studio-style-select"
                        value={stylePreset}
                        disabled={actionsDisabled}
                        onChange={(e) =>
                          setStylePreset(e.target.value as WritingStylePreset)
                        }
                        className="w-full rounded-[10px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] font-normal text-[#27251e] focus:border-[#016a71]/60 focus:outline-none"
                      >
                        {STYLE_PRESET_OPTIONS.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>

                  <WritingMemory key={memoryVersion} templateId={selectedTemplateId}
                    enabled={useMemory} onChange={setUseMemory} disabled={actionsDisabled} />

                  <div className="space-y-2 border-t border-[#e5e3de] pt-3">
                    <div className="flex items-center justify-between text-[12px] font-normal text-[#72706b]">
                      <span>已选素材</span>
                      <span className="font-medium tabular-nums text-[#27251e]">
                        {eventId ? `${selectedCount} 篇报道 · ${reportImageIds.length ? '已选 ' + reportImageIds.length + ' 张' : '自动配图'}` : `${selectedCount} / ${availableCount} 条`}
                      </span>
                    </div>
                    <Button
                      variant="primary"
                      size="md"
                      loading={isGenerating}
                      disabled={actionsDisabled || pendingVariants || timeline.recommending}
                      onClick={() => void handleGenerateDraft()}
                      className="w-full"
                    >
                      {pendingVariants ? '其余方案生成中…' : article ? '按当前选择重生成 3 套方案' : '生成 3 套初稿方案'}
                    </Button>
                  </div>
                </div>
              )}
            </aside>
          )}

          {/* CENTER PANE: Distraction-Free Long-Form Writing / Split Preview */}
          <section
            className={[
              'min-h-0 min-w-0 flex-1 flex-col bg-[#fdfbfa]',
              focusMode
                ? 'flex'
                : mobilePane === 'center'
                  ? 'flex'
                  : 'hidden lg:flex',
            ].join(' ')}
          >
            <DraftEditorPane
              key={[article?.id, article?.generation_count, selectedVariantId].join('-')}
              article={article}
              selectedTemplate={selectedTemplate}
              draftTitle={draftTitle}
              draftMarkdown={draftMarkdown}
              activeRefIndex={activeRefIndex}
              focusMode={focusMode}
              isGenerating={isGenerating}
              variants={draftVariants}
              pendingVariants={pendingVariants}
              selectedVariantId={selectedVariantId}
              switchingVariant={isSwitchingVariant}
              annotations={activeVariantAnnotations}
              activeAnnotationId={activeAnnotationId}
              focusSelectionRequest={focusSelectionRequest}
              isCreatingAnnotation={isCreatingAnnotation}
              isApplyingAnnotationId={applyingAnnotationId}
              actionsDisabled={actionsDisabled || timeline.recommending}
              onSelectVariant={handleSelectVariant}
              onCreateAnnotation={(selection) => handleCreateAnnotation(selection, false)}
              onQuickRewriteSelection={(selection) => handleCreateAnnotation(selection, true)}
              onAnnotationClick={handlePreviewAnnotationClick}
              onTitleChange={setDraftTitle}
              checkedReports={checkedReports}
              onImageChange={handleSave}
              isSaving={isSaving}
              onMarkdownChange={setDraftMarkdown}
              onCursorChange={setEditorCursorPos}
              onCitationClick={handleCitationClick}
              onGenerateFirstDraft={() => void handleGenerateDraft()}
            />
          </section>

          {/* RIGHT PANE: Copilot / AI Image / Title Options / Outline Inspector */}
          {!focusMode && (
            <aside
              className={[
                'min-h-0 flex-col border-t border-[#d1d1cd] bg-[#faf8f5] lg:w-[300px] lg:shrink-0 lg:border-l lg:border-t-0 xl:w-[330px]',
                rightPaneOpen ? 'lg:flex' : 'lg:hidden',
                mobilePane === 'right' ? 'flex flex-1 lg:flex-none' : 'hidden',
              ].join(' ')}
            >
              <StudioInspectorPane
                article={article}
                qualityReport={activeVariant?.quality_report ?? article?.quality_report}
                editorialPlan={activeVariant?.editorial_plan ?? article?.editorial_plan}
                activeTemplates={activeTemplates}
                selectedTemplate={selectedTemplate}
                draftTitle={draftTitle}
                draftOutline={draftOutline}
                personalViewpoint={personalViewpoint}
                isRegenerating={isRegenerating}
                pendingVariants={pendingVariants}
                actionsDisabled={actionsDisabled || timeline.recommending}
                activeTab={rightTab}
                annotationPanel={annotationPanel}
                openAnnotationCount={openAnnotationCount}
                imageConfig={imageConfig}
                articleImages={articleImages}
                isGeneratingImage={isGeneratingImage}
                onTabChange={setRightTab}
                onTitleChange={setDraftTitle}
                onOutlineChange={setDraftOutline}
                onPersonalViewpointChange={setPersonalViewpoint}
                onRegenerateWithTemplate={(tplId) =>
                  void handleRegenerateArticle(tplId)
                }
                onRegenerateWithInstruction={(inst) =>
                  void handleRegenerateArticle(selectedTemplateId, inst)
                }
                onGenerateImage={handleGenerateImage}
                onInsertImageMarkdown={handleInsertImageMarkdown}
                onGoToTemplates={() => navigate('/templates')}
              />
            </aside>
          )}
        </div>
      )}

      <FocusAnnotationsDrawer
        open={focusMode && focusAnnotationsDrawerOpen}
        onClose={() => setFocusAnnotationsDrawerOpen(false)}
        feedback={feedback}
        onDismissFeedback={() => setFeedback(null)}
        panelProps={annotationPanel}
      />

      {/* Focus Mode Slide-Over AI Image Drawer */}
      {focusMode && focusImageDrawerOpen && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div
            className="fixed inset-0 bg-[#27251e]/25"
            onClick={() => setFocusImageDrawerOpen(false)}
            aria-hidden="true"
          />
          <div className="relative z-10 flex h-full w-[380px] max-w-[92vw] flex-col border-l border-[#d1d1cd] bg-[#faf8f5]">
            <div className="flex shrink-0 items-center justify-between border-b border-[#e5e3de] px-4 py-3">
              <span className="text-[14px] font-medium text-[#27251e]">
                AI 配图工作台
              </span>
              <button
                type="button"
                onClick={() => setFocusImageDrawerOpen(false)}
                aria-label="关闭配图抽屉"
                className="rounded-[6px] p-1 text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
              <StudioImagePanel
                articleId={article?.id ?? null}
                draftTitle={draftTitle}
                draftOutline={draftOutline}
                imageConfig={imageConfig}
                images={articleImages}
                generating={isGeneratingImage}
                onGenerateImage={handleGenerateImage}
                onInsertMarkdown={handleInsertImageMarkdown}
              />
            </div>
          </div>
        </div>
      )}

      {/* Focus Mode Slide-Over Source Trace Drawer */}
      {focusMode && focusSourceDrawerOpen && (
        <div className="fixed inset-0 z-50 flex">
          <div
            className="fixed inset-0 bg-[#27251e]/25"
            onClick={() => setFocusSourceDrawerOpen(false)}
            aria-hidden="true"
          />
          <div className="relative z-10 flex h-full w-[400px] max-w-[92vw] flex-col border-r border-[#d1d1cd] bg-[#faf8f5]">
            <div className="flex shrink-0 items-center justify-between border-b border-[#e5e3de] px-4 py-3">
              <span className="text-[14px] font-medium text-[#27251e]">
                参考素材与出处核验
              </span>
              <button
                type="button"
                onClick={() => setFocusSourceDrawerOpen(false)}
                aria-label="关闭素材抽屉"
                className="rounded-[6px] p-1 text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1">
              {sourcePane}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
