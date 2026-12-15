import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import { publicationMessage } from '@/shared/WritingMemory';
import { useNavigate } from 'react-router-dom';
import { getCached, invalidateCache, setCached } from '@/shared/cache';
import {
  Loader2,
  Minus,
  Plus,
  Trash2,
  X,
} from 'lucide-react';
import {
  ActionMenu,
  Badge,
  Button,
  Card,
  EmptyState,
  Modal,
  NoticeBanner,
  PageHeader,
  PillChip,
  UnderlineTabs,
} from '@/shared/components/ui';
import {
  ARTICLE_STATUS_LABELS,
  SELF_RATING_LABELS,
  TEMPLATE_CATEGORY_LABELS,
  type Article,
  type ArticleStatus,
  type SelfRating,
  type Template,
  type WeeklyReviewGroup,
} from '@/shared/types';
import {
  backfillArticlePublish,
  deleteArticle,
  fetchArticlesList,
  fetchTemplatesForFilter,
  fetchWeeklyReview,
  type PublishBackfillPayload,
} from './api';
import {
  clampWeeklyTarget,
  emitWeeklyTargetUpdated,
  MAX_WEEKLY_TARGET,
  MIN_WEEKLY_TARGET,
  parseWeeklyTargetInput,
  readCachedWeeklyTarget,
  subscribeWeeklyTargetUpdated,
  updateWeeklyTarget,
  WEEKLY_TARGET_PRESETS,
  writeCachedWeeklyTarget,
} from '@/shared/weeklyTarget';
import { PublishBackfillModal } from './components/PublishBackfillModal';
import { WeeklyReviewTab } from './components/WeeklyReviewTab';

type ViewTab = 'list' | 'weekly';

const STATUS_FILTER_TABS: Array<{ value: ArticleStatus | ''; label: string }> = [
  { value: '', label: '全部' },
  { value: 'draft', label: ARTICLE_STATUS_LABELS.draft },
  { value: 'in_review', label: ARTICLE_STATUS_LABELS.in_review },
  { value: 'ready', label: ARTICLE_STATUS_LABELS.ready },
  { value: 'published', label: ARTICLE_STATUS_LABELS.published },
];

function renderSelfRatingBadge(rating: SelfRating | null) {
  if (!rating) return null;
  if (rating === 'good') {
    return <Badge variant="teal">自评：{SELF_RATING_LABELS.good}</Badge>;
  }
  if (rating === 'poor') {
    return (
      <span className="inline-flex items-center rounded-full border border-[#dec7ba] bg-[#f7f0eb] px-2.5 py-0.5 text-[11px] font-medium leading-[1.43] text-[#9a3412]">
        自评：{SELF_RATING_LABELS.poor}
      </span>
    );
  }
  return <Badge variant="default">自评：{SELF_RATING_LABELS.average}</Badge>;
}

function formatUpdatedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 16);
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  const hour = String(date.getHours()).padStart(2, '0');
  const min = String(date.getMinutes()).padStart(2, '0');
  return `${month}-${day} ${hour}:${min}`;
}

const ARTICLES_LIST_CACHE_KEY = 'articles:list';
const ARTICLES_WEEKLY_CACHE_KEY = 'articles:weekly';

interface ArticlesListCache {
  items: Article[];
  meta: {
    total: number;
    published_count: number;
    weekly_target: number;
  };
  templates: Template[];
}

export function ArticlesPage() {
  const navigate = useNavigate();
  const cachedInit = getCached<ArticlesListCache>(ARTICLES_LIST_CACHE_KEY);
  const cachedWeeklyInit = getCached<WeeklyReviewGroup[]>(ARTICLES_WEEKLY_CACHE_KEY);

  const [activeTab, setActiveTab] = useState<ViewTab>('list');
  const [statusFilter, setStatusFilter] = useState<ArticleStatus | ''>('');
  const [templateFilter, setTemplateFilter] = useState<string>('');

  const [articles, setArticles] = useState<Article[]>(() => cachedInit?.items ?? []);
  const [meta, setMeta] = useState<{
    total: number;
    published_count: number;
    weekly_target: number;
  }>(() =>
    cachedInit?.meta ?? {
      total: 0,
      published_count: 0,
      weekly_target: readCachedWeeklyTarget(),
    },
  );
  const [templates, setTemplates] = useState<Template[]>(() => cachedInit?.templates ?? []);
  const [weeklyGroups, setWeeklyGroups] = useState<WeeklyReviewGroup[]>(
    () => cachedWeeklyInit ?? [],
  );

  const [loadingList, setLoadingList] = useState<boolean>(() => !cachedInit);
  const [loadingWeekly, setLoadingWeekly] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<{
    variant: 'info' | 'success' | 'error';
    message: string;
  } | null>(null);

  // Weekly target popover state
  const targetPopoverRef = useRef<HTMLDivElement | null>(null);
  const [targetPopoverOpen, setTargetPopoverOpen] = useState<boolean>(false);
  const [draftTargetInput, setDraftTargetInput] = useState<string>(() =>
    String(readCachedWeeklyTarget()),
  );
  const [savingTarget, setSavingTarget] = useState<boolean>(false);
  const [targetError, setTargetError] = useState<string | null>(null);

  const [deleteTarget, setDeleteTarget] = useState<Article | null>(null);
  const [deleting, setDeleting] = useState(false);

  // Publish backfill modal state
  const [editingArticle, setEditingArticle] = useState<Article | null>(null);
  const [isSubmittingBackfill, setIsSubmittingBackfill] =
    useState<boolean>(false);

  const parsedTemplateId = useMemo(
    () => (templateFilter ? Number(templateFilter) : null),
    [templateFilter],
  );

  const loadListData = useCallback(async () => {
    const isUnfiltered = !statusFilter && parsedTemplateId == null;
    const hasCache = isUnfiltered && Boolean(getCached<ArticlesListCache>(ARTICLES_LIST_CACHE_KEY));
    if (!hasCache) {
      setLoadingList(true);
    }
    try {
      const [listRes, tplRes] = await Promise.all([
        fetchArticlesList({
          status: statusFilter,
          templateId: parsedTemplateId,
        }),
        fetchTemplatesForFilter(),
      ]);

      setArticles(listRes.data.items);
      setMeta(listRes.data.meta);
      if (listRes.data.meta.weekly_target > 0) {
        writeCachedWeeklyTarget(listRes.data.meta.weekly_target);
      }
      setTemplates(tplRes.data);

      if (isUnfiltered) {
        setCached<ArticlesListCache>(ARTICLES_LIST_CACHE_KEY, {
          items: listRes.data.items,
          meta: listRes.data.meta,
          templates: tplRes.data,
        });
      }
      return listRes.data.meta;
    } catch (err) {
      const msg = err instanceof Error ? err.message : '加载稿件列表失败';
      setFeedback({ variant: 'error', message: msg });
      return null;
    } finally {
      setLoadingList(false);
    }
  }, [statusFilter, parsedTemplateId]);

  const loadWeeklyData = useCallback(
    async () => {
      if (!getCached<WeeklyReviewGroup[]>(ARTICLES_WEEKLY_CACHE_KEY)) {
        setLoadingWeekly(true);
      }
      try {
        const res = await fetchWeeklyReview();
        setWeeklyGroups(res.data);
        setCached(ARTICLES_WEEKLY_CACHE_KEY, res.data);
      } catch (err) {
        const msg = err instanceof Error ? err.message : '加载周度复盘失败';
        setFeedback({ variant: 'error', message: msg });
      } finally {
        setLoadingWeekly(false);
      }
    },
    [],
  );

  useEffect(() => {
    void loadListData();
  }, [loadListData]);

  useEffect(() => {
    if (activeTab === 'weekly') {
      void loadWeeklyData();
    }
  }, [activeTab, loadWeeklyData]);

  useEffect(() => {
    return subscribeWeeklyTargetUpdated((detail) => {
      setMeta((prev) => ({
        ...prev,
        weekly_target: detail.weeklyTarget,
        ...(typeof detail.publishedCount === 'number'
          ? { published_count: detail.publishedCount }
          : {}),
      }));
      if (!targetPopoverOpen) {
        setDraftTargetInput(String(detail.weeklyTarget));
      }
    });
  }, [targetPopoverOpen]);

  useEffect(() => {
    if (!targetPopoverOpen) return;

    const handleMouseDown = (event: MouseEvent) => {
      if (savingTarget) return;
      if (
        targetPopoverRef.current &&
        !targetPopoverRef.current.contains(event.target as Node)
      ) {
        setTargetPopoverOpen(false);
        setTargetError(null);
      }
    };

    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape' && !savingTarget) {
        setTargetPopoverOpen(false);
        setTargetError(null);
      }
    };

    document.addEventListener('mousedown', handleMouseDown);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleMouseDown);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [targetPopoverOpen, savingTarget]);

  const toggleTargetPopover = () => {
    if (targetPopoverOpen) {
      if (savingTarget) return;
      setTargetPopoverOpen(false);
      setTargetError(null);
      return;
    }
    setDraftTargetInput(String(meta.weekly_target));
    setTargetError(null);
    setTargetPopoverOpen(true);
  };

  const closeTargetPopover = () => {
    if (savingTarget) return;
    setTargetPopoverOpen(false);
    setTargetError(null);
  };

  const stepDraftTarget = (delta: number) => {
    const current = parseWeeklyTargetInput(draftTargetInput) ?? meta.weekly_target;
    setDraftTargetInput(String(clampWeeklyTarget(current + delta)));
    setTargetError(null);
  };

  const handleSaveTarget = async () => {
    const parsed = parseWeeklyTargetInput(draftTargetInput);
    if (parsed === null) {
      setTargetError(`请输入 ${MIN_WEEKLY_TARGET}–${MAX_WEEKLY_TARGET} 之间的整数`);
      return;
    }

    setSavingTarget(true);
    setTargetError(null);
    try {
      const res = await updateWeeklyTarget(parsed);
      setMeta((prev) => ({
        ...prev,
        weekly_target: res.data.weekly_target,
        published_count: res.data.published_count,
      }));
      setTargetPopoverOpen(false);
      setFeedback({
        variant: 'success',
        message: `每周发布目标已更新为 ${res.data.weekly_target} 篇。`,
      });
    } catch (err) {
      setTargetError(err instanceof Error ? err.message : '保存每周目标失败');
    } finally {
      setSavingTarget(false);
    }
  };

  const handleTargetInputKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      void handleSaveTarget();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeTargetPopover();
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    setFeedback(null);
    try {
      await deleteArticle(deleteTarget);
      setDeleteTarget(null);
      setArticles(prev => prev.filter(a => a.id !== deleteTarget.id));
      setWeeklyGroups([]);
      for (const key of ['articles:', 'topics:', 'studio:', 'templates:']) invalidateCache(key);
      setFeedback({ variant: 'success', message: '已删除《' + deleteTarget.title + '》及其复盘记录。' });
      const refreshed = await loadListData();
      if (refreshed) {
        emitWeeklyTargetUpdated({
          weeklyTarget: refreshed.weekly_target,
          publishedCount: refreshed.published_count,
        });
      }
      if (activeTab === 'weekly') await loadWeeklyData();
    } catch (err) {
      setDeleteTarget(null);
      setFeedback({ variant: 'error', message: err instanceof Error ? err.message : '删除稿件失败' });
    } finally {
      setDeleting(false);
    }
  };

  const handleSubmitBackfill = async (
    articleId: number,
    payload: PublishBackfillPayload,
  ) => {
    if (!editingArticle) return;
    setIsSubmittingBackfill(true);
    setFeedback(null);

    try {
      const res = await backfillArticlePublish(articleId, payload);
      const updated = res.data;

      setArticles((prev) => {
        const next = prev.map((item) =>
          item.id === updated.id ? { ...item, ...updated } : item,
        );
        if (statusFilter) {
          return next.filter((item) => item.status === statusFilter);
        }
        return next;
      });

      const refreshedMeta = await loadListData();
      invalidateCache('articles:');
      invalidateCache('topics:');
      invalidateCache('studio:');
      if (refreshedMeta) {
        emitWeeklyTargetUpdated({
          weeklyTarget: refreshedMeta.weekly_target,
          publishedCount: refreshedMeta.published_count,
        });
      }

      if (activeTab === 'weekly') {
        await loadWeeklyData();
      }

      setEditingArticle(null);
      setFeedback({
        variant: 'success',
        message:
          updated.status === 'published'
            ? publicationMessage(updated.writing_report)
            : `《${updated.title}》状态与复盘信息已更新。`,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : '回填发布信息失败';
      setFeedback({ variant: 'error', message: msg });
      throw err;
    } finally {
      setIsSubmittingBackfill(false);
    }
  };

  const targetReached = meta.published_count >= meta.weekly_target;
  const parsedDraftTarget = parseWeeklyTargetInput(draftTargetInput);

  return (
    <div className="space-y-6">
      <PageHeader
        title="稿件与复盘"
        description="跟踪成稿进度、留存发布链接，并按模板做轻量周度复盘"
        actions={
          <div ref={targetPopoverRef} className="relative">
            <button
              type="button"
              onClick={toggleTargetPopover}
              aria-expanded={targetPopoverOpen}
              aria-haspopup="dialog"
              title="点击自定义每周发布目标"
              className={`inline-flex items-center rounded-full border px-3 py-1.5 text-[12px] font-medium tabular-nums transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#016a71]/35 focus-visible:ring-offset-1 focus-visible:ring-offset-[#faf8f5] ${
                targetReached
                  ? 'border-[#27251e] bg-[#27251e] text-[#faf8f5] hover:bg-[#27251e]/90'
                  : 'border-[#d1d1cd] bg-[#fdfbfa] text-[#27251e] hover:border-[#27251e]/40 hover:bg-[#f4f1ea]/60'
              }`}
            >
              本周已发 {meta.published_count} / {meta.weekly_target} 篇
            </button>

            {targetPopoverOpen && (
              <div
                role="dialog"
                aria-label="设置每周发布目标"
                className="absolute right-0 top-full z-30 mt-2 w-[272px] space-y-3 rounded-[16px] border border-[#d1d1cd] bg-[#fdfbfa] p-4 shadow-subtle"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="space-y-0.5">
                    <h2 className="text-[14px] font-medium leading-[1.4] text-[#27251e]">
                      设置每周目标
                    </h2>
                    <p className="text-[12px] font-normal leading-[1.4] text-[#72706b]">
                      按自己的更新节奏设定（{MIN_WEEKLY_TARGET}–
                      {MAX_WEEKLY_TARGET} 篇/周）
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={closeTargetPopover}
                    disabled={savingTarget}
                    aria-label="关闭设置弹窗"
                    className="rounded-[6px] p-1 text-[#92918b] transition-colors hover:bg-[#f2efe9] hover:text-[#27251e] disabled:opacity-50"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {WEEKLY_TARGET_PRESETS.map((preset) => (
                    <PillChip
                      key={preset}
                      active={parsedDraftTarget === preset}
                      disabled={savingTarget}
                      onClick={() => {
                        setDraftTargetInput(String(preset));
                        setTargetError(null);
                      }}
                      className="px-2.5 py-1 text-[12px]"
                    >
                      {preset} 篇
                    </PillChip>
                  ))}
                </div>

                <div className="flex items-center gap-2">
                  <div className="flex flex-1 items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => stepDraftTarget(-1)}
                      disabled={
                        savingTarget ||
                        (parsedDraftTarget !== null &&
                          parsedDraftTarget <= MIN_WEEKLY_TARGET)
                      }
                      aria-label="减少每周目标"
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] border border-[#d1d1cd] bg-[#faf8f5] text-[#27251e] transition-colors hover:bg-[#ece8df] disabled:opacity-45"
                    >
                      <Minus className="h-3.5 w-3.5" />
                    </button>
                    <input
                      type="number"
                      min={MIN_WEEKLY_TARGET}
                      max={MAX_WEEKLY_TARGET}
                      step={1}
                      value={draftTargetInput}
                      disabled={savingTarget}
                      autoFocus
                      onChange={(e) => {
                        setDraftTargetInput(e.target.value);
                        setTargetError(null);
                      }}
                      onKeyDown={handleTargetInputKeyDown}
                      aria-label="每周目标篇数"
                      className="h-8 w-full min-w-0 rounded-[12px] border border-[#d1d1cd] bg-[#faf8f5] px-2.5 text-center text-[14px] font-medium tabular-nums text-[#27251e] focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
                    />
                    <button
                      type="button"
                      onClick={() => stepDraftTarget(1)}
                      disabled={
                        savingTarget ||
                        (parsedDraftTarget !== null &&
                          parsedDraftTarget >= MAX_WEEKLY_TARGET)
                      }
                      aria-label="增加每周目标"
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] border border-[#d1d1cd] bg-[#faf8f5] text-[#27251e] transition-colors hover:bg-[#ece8df] disabled:opacity-45"
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <span className="shrink-0 text-[12px] font-normal text-[#72706b]">
                    篇 / 周
                  </span>
                </div>

                {targetError && (
                  <p className="text-[12px] font-normal leading-[1.4] text-[#9a3412]">
                    {targetError}
                  </p>
                )}

                <div className="flex items-center justify-end gap-2 border-t border-[#e5e3de] pt-2.5">
                  <Button
                    variant="ghost"
                    size="xs"
                    disabled={savingTarget}
                    onClick={closeTargetPopover}
                  >
                    取消
                  </Button>
                  <Button
                    variant="primary"
                    size="xs"
                    loading={savingTarget}
                    onClick={() => void handleSaveTarget()}
                  >
                    保存目标
                  </Button>
                </div>
              </div>
            )}
          </div>
        }
      />


      {feedback && (
        <NoticeBanner
          variant={feedback.variant}
          onDismiss={() => setFeedback(null)}
        >
          {feedback.message}
        </NoticeBanner>
      )}

      {/* Underline View Switcher */}
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-[#e5e3de]">
        <UnderlineTabs
          value={activeTab}
          onChange={(next) => setActiveTab(next as ViewTab)}
          items={[
            { value: 'list', label: '全部稿件', count: meta.total },
            { value: 'weekly', label: '周度复盘', count: meta.published_count },
          ]}
        />

        <div className="pb-1.5">
          <Button
            variant="outline"
            size="sm"
            onClick={() => navigate('/studio')}
          >
            去写稿
          </Button>
        </div>
      </div>

      {/* Tab 1: 全部稿件 */}
      {activeTab === 'list' && (
        <div className="space-y-4">
          {/* Clean Filter Strip */}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-3">
              {STATUS_FILTER_TABS.map((tab) => {
                const active = statusFilter === tab.value;
                return (
                  <button
                    key={tab.value || 'all'}
                    type="button"
                    onClick={() => setStatusFilter(tab.value)}
                    className={`text-[13px] transition-colors ${
                      active
                        ? 'font-medium text-[#27251e]'
                        : 'font-normal text-[#72706b] hover:text-[#27251e]'
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>

            <select
              id="articles-template-filter"
              aria-label="按模板筛选稿件"
              value={templateFilter}
              onChange={(e) => setTemplateFilter(e.target.value)}
              className="rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] font-normal text-[#27251e] transition-colors focus:border-[#016a71]/60 focus:outline-none"
            >
              <option value="">全部模板</option>
              {templates.map((tpl) => (
                <option key={tpl.id} value={tpl.id}>
                  【{TEMPLATE_CATEGORY_LABELS[tpl.category]}】{tpl.name}
                </option>
              ))}
            </select>
          </div>

          {/* Serene Soft Paper Editorial List */}
          {loadingList ? (
            <div className="flex items-center justify-center gap-2 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] py-14 text-[14px] font-normal text-[#72706b] shadow-subtle">
              <Loader2 className="h-4 w-4 animate-spin text-[#27251e]" />
              正在加载稿件列表...
            </div>
          ) : articles.length === 0 ? (
            <EmptyState
              title="当前筛选条件下暂无稿件"
              description="可以清空状态或模板筛选，或前往「今日选题 / 写作工作台」起草新稿。"
              action={
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setStatusFilter('');
                    setTemplateFilter('');
                  }}
                >
                  重置筛选
                </Button>
              }
            />
          ) : (
            <Card padding="none">
              <div className="divide-y divide-[#e5e3de]">
                {articles.map((article) => {
                  const isPublished = article.status === 'published';

                  return (
                    <article
                      key={article.id}
                      className="flex flex-col gap-3 px-5 py-4 transition-colors first:rounded-t-[16px] last:rounded-b-[16px] hover:bg-[#f4f1ea]/45 sm:flex-row sm:items-start sm:justify-between"
                    >
                      {/* Main editorial info */}
                      <div className="min-w-0 flex-1 space-y-1.5">
                        {/* Status + Self-rating + Version + Timestamp */}
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge
                            variant={isPublished ? 'ink' : 'default'}
                            dot
                          >
                            {ARTICLE_STATUS_LABELS[article.status]}
                          </Badge>

                          {renderSelfRatingBadge(article.self_rating)}

                          <span className="text-[12px] font-normal text-[#92918b] tabular-nums">
                            v{article.generation_count} · {formatUpdatedAt(article.updated_at)}
                          </span>
                        </div>

                        {/* Title */}
                        <div>
                          <button
                            type="button"
                            onClick={() =>
                              navigate(`/studio?articleId=${article.id}`)
                            }
                            className="text-left text-[16px] font-medium leading-[1.45] text-[#27251e] transition-colors hover:text-[#016a71]"
                          >
                            {article.title}
                          </button>
                        </div>

                        {/* Quiet metadata line: Topic · Template · Publish Link */}
                        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[13px] font-normal text-[#72706b]">
                          {article.topic_title && (
                            <span className="max-w-md truncate">
                              {article.topic_title}
                            </span>
                          )}

                          {article.topic_title && article.template_name && (
                            <span className="text-[#d1d1cd]">·</span>
                          )}

                          {article.template_name && (
                            <span>
                              {article.template_name}
                              {article.template_category
                                ? `（${TEMPLATE_CATEGORY_LABELS[article.template_category]}）`
                                : ''}
                            </span>
                          )}

                          {article.publish_url ? (
                            <>
                              <span className="text-[#d1d1cd]">·</span>
                              <a
                                href={article.publish_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="text-[#27251e] underline decoration-[#d1d1cd] underline-offset-4 transition-colors hover:text-[#016a71] hover:decoration-[#016a71]"
                              >
                                公众号原文
                              </a>
                            </>
                          ) : (
                            <>
                              <span className="text-[#d1d1cd]">·</span>
                              <span className="text-[#92918b]">
                                未回填发布链接
                              </span>
                            </>
                          )}
                        </div>

                        {/* Review note quote */}
                        {article.review_note && (
                          <p className="border-l-2 border-[#d1d1cd] pl-3 text-[13px] font-normal leading-[1.5] text-[#72706b]">
                            {article.review_note}
                          </p>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <Button
                          variant="outline"
                          size="xs"
                          onClick={() =>
                            isPublished
                              ? setEditingArticle(article)
                              : navigate(`/studio?articleId=${article.id}`)
                          }
                        >
                          {isPublished ? '发布与复盘' : '继续编辑'}
                        </Button>

                        <Button variant="ghost" size="xs" className="text-red-700 hover:bg-red-50"
                          icon={<Trash2 size={14} />} onClick={() => setDeleteTarget(article)}>
                          删除
                        </Button>
                        <ActionMenu
                          size="xs"
                          ariaLabel={`稿件 ${article.title} 更多操作`}
                          items={[
                            {
                              label: '继续编辑',
                              onClick: () => navigate(`/studio?articleId=${article.id}`),
                            },
                            {
                              label: '发布与复盘',
                              onClick: () => setEditingArticle(article),
                            },
                            {
                              label: '送回提炼模板',
                              hidden: !isPublished,
                              onClick: () =>
                                navigate(
                                  `/templates?extractFromArticleId=${article.id}`,
                                ),
                            },
                          ]}
                        />
                      </div>
                    </article>
                  );
                })}
              </div>
            </Card>
          )}
        </div>
      )}

      {/* Tab 2: 周度复盘 */}
      {activeTab === 'weekly' && (
        <WeeklyReviewTab
          groups={weeklyGroups}
          loading={loadingWeekly}
          onFocusTemplateToDisable={(templateId) =>
            navigate(`/templates?focusTemplateId=${templateId}`)
          }
          onSendArticleToExtract={(articleId) =>
            navigate(`/templates?extractFromArticleId=${articleId}`)
          }
          onDeleteArticle={setDeleteTarget}
          onEditArticle={(articleId) =>
            navigate(`/studio?articleId=${articleId}`)
          }
        />
      )}

      <Modal open={!!deleteTarget} title="删除稿件？" size="md"
        onClose={() => { if (!deleting) setDeleteTarget(null); }}
        footer={<>
          <Button variant="outline" disabled={deleting} onClick={() => setDeleteTarget(null)}>取消</Button>
          <Button variant="danger" disabled={deleting} onClick={() => void handleDelete()}>
            {deleting ? '删除中…' : '确认删除'}
          </Button>
        </>}>
        <p className="break-words text-sm font-medium text-stone-900">《{deleteTarget?.title}》</p>
        <p className="mt-3 text-sm leading-6 text-stone-600">
          将永久删除这篇稿件的所有方案、批注、配图记录和复盘，无法撤销。参考素材和模板会保留。
          {deleteTarget?.status === 'published' && '外部平台已发布的文章不受影响。'}
        </p>
      </Modal>

      {/* Publish Backfill Modal */}
      <PublishBackfillModal
        open={editingArticle !== null}
        article={editingArticle}
        submitting={isSubmittingBackfill}
        onClose={() => setEditingArticle(null)}
        onSubmit={handleSubmitBackfill}
      />
    </div>
  );
}
