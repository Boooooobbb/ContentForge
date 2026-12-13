import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { getCached, invalidateCache, setCached } from '@/shared/cache';
import {
  ActionMenu,
  Badge,
  Button,
  Card,
  EmptyState,
  NoticeBanner,
  PageHeader,
  UnderlineTabs,
} from '@/shared/components/ui';
import type {
  Article,
  Template,
  TemplateCategory,
  TemplatePayload,
  TemplateStatus,
  TopicBriefing,
} from '@/shared/types';
import { TEMPLATE_STATUS_LABELS } from '@/shared/types';
import {
  createTemplate,
  deleteTemplate,
  fetchArticleById,
  listTemplates,
  listTopicsForTrial,
  seedPresetTemplates,
  updateTemplate,
  updateTemplateStatus,
} from './api';
import { ExtractTemplateModal } from './ExtractTemplateModal';
import { TemplateEditorModal } from './TemplateEditorModal';
import { TrialPreviewModal } from './TrialPreviewModal';
import {
  CATEGORY_OPTIONS,
  getNumberedCategoryLabel,
  STATUS_FILTER_OPTIONS,
} from './utils';

interface FeedbackState {
  variant: 'info' | 'success' | 'warning' | 'error';
  title?: string;
  message: string;
}

const TEMPLATES_CACHE_KEY = 'templates:list';

interface TemplatesCache {
  templates: Template[];
  isMockMode: boolean;
}

export function TemplatesPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const cachedInit = getCached<TemplatesCache>(TEMPLATES_CACHE_KEY);

  const [templates, setTemplates] = useState<Template[]>(() => cachedInit?.templates ?? []);
  const [topics, setTopics] = useState<TopicBriefing[]>(
    () => getCached<TopicBriefing[]>('topics:lite') ?? [],
  );
  const [loading, setLoading] = useState(() => !cachedInit);
  const [isMockMode, setIsMockMode] = useState(() => cachedInit?.isMockMode ?? false);

  const [categoryFilter, setCategoryFilter] = useState<TemplateCategory | 'all'>('all');
  const [statusFilter, setStatusFilter] = useState<TemplateStatus | 'all'>('all');

  const [extractModalOpen, setExtractModalOpen] = useState(false);
  const [prefillArticle, setPrefillArticle] = useState<Article | null>(null);

  const [editorOpen, setEditorOpen] = useState(false);
  const [editingTemplate, setEditingTemplate] = useState<Template | null>(null);
  const [savingTemplate, setSavingTemplate] = useState(false);
  const [deletingTemplate, setDeletingTemplate] = useState(false);

  const [trialTemplate, setTrialTemplate] = useState<Template | null>(null);
  const [togglingTemplateId, setTogglingTemplateId] = useState<number | null>(null);
  const [seedingPresets, setSeedingPresets] = useState(false);

  const [focusedTemplateId, setFocusedTemplateId] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<FeedbackState | null>(null);

  const handledExtractArticleRef = useRef<string | null>(null);

  const ensureTopicsLoaded = useCallback(async () => {
    const cachedTopics = getCached<TopicBriefing[]>('topics:lite');
    if (cachedTopics && cachedTopics.length > 0) {
      setTopics(cachedTopics);
      return;
    }
    try {
      const topicRes = await listTopicsForTrial();
      setTopics(topicRes.data);
      setCached('topics:lite', topicRes.data);
      if (topicRes.fromMock) {
        setIsMockMode(true);
      }
    } catch {
      // Non-blocking: trial & extract modals degrade cleanly when topic selector is empty
    }
  }, []);

  const loadData = useCallback(async (opts?: { background?: boolean }) => {
    const showLoading = !opts?.background && !getCached<TemplatesCache>(TEMPLATES_CACHE_KEY);
    if (showLoading) {
      setLoading(true);
    }
    try {
      const tplRes = await listTemplates();
      setTemplates(tplRes.data);
      setIsMockMode(tplRes.fromMock);
      setCached<TemplatesCache>(TEMPLATES_CACHE_KEY, {
        templates: tplRes.data,
        isMockMode: tplRes.fromMock,
      });
    } catch (err) {
      setFeedback({
        variant: 'error',
        title: '加载写作模板失败',
        message: err instanceof Error ? err.message : '请检查本地服务状态',
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData({ background: Boolean(getCached<TemplatesCache>(TEMPLATES_CACHE_KEY)) });
  }, [loadData]);

  // 跨模块闭环入口 1：来自「稿件与复盘」送回提炼 (?extractFromArticleId=<id>)
  const extractFromArticleIdParam = searchParams.get('extractFromArticleId');
  useEffect(() => {
    if (!extractFromArticleIdParam) {
      handledExtractArticleRef.current = null;
      return;
    }
    if (handledExtractArticleRef.current === extractFromArticleIdParam) {
      return;
    }
    handledExtractArticleRef.current = extractFromArticleIdParam;

    const articleId = Number(extractFromArticleIdParam);
    if (Number.isNaN(articleId) || articleId <= 0) return;

    let cancelled = false;
    void ensureTopicsLoaded();
    void (async () => {
      try {
        const res = await fetchArticleById(articleId);
        if (cancelled) return;
        if (res.fromMock) setIsMockMode(true);
        if (res.data) {
          setPrefillArticle(res.data);
          setExtractModalOpen(true);
        } else {
          setFeedback({
            variant: 'warning',
            title: '未找到指定回流稿件',
            message: `未能定位稿件 #${articleId}，已为你打开「从爆款图文提炼」以便手动粘贴正文。`,
          });
          setPrefillArticle(null);
          setExtractModalOpen(true);
        }
      } catch (err) {
        if (cancelled) return;
        setFeedback({
          variant: 'error',
          title: '加载回流稿件失败',
          message: err instanceof Error ? err.message : '无法读取稿件正文',
        });
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [extractFromArticleIdParam]);

  // 跨模块闭环入口 2：来自周度复盘聚焦停用 (?focusTemplateId=<id>)
  const focusTemplateIdParam = searchParams.get('focusTemplateId');
  useEffect(() => {
    if (!focusTemplateIdParam) return;
    const numericId = Number(focusTemplateIdParam);
    if (Number.isNaN(numericId) || numericId <= 0) return;

    setCategoryFilter('all');
    setStatusFilter('all');
    setFocusedTemplateId(numericId);
  }, [focusTemplateIdParam]);

  useEffect(() => {
    if (focusedTemplateId === null || loading) return;
    const timer = window.setTimeout(() => {
      const el = document.getElementById(`template-card-${focusedTemplateId}`);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }, 120);
    return () => window.clearTimeout(timer);
  }, [focusedTemplateId, loading]);

  const countsByCategory = useMemo(() => {
    const map: Record<TemplateCategory | 'all', number> = {
      all: templates.length,
      quick_comment: 0,
      deep_dive: 0,
      tool_review: 0,
      opinion_clash: 0,
    };
    for (const tpl of templates) {
      map[tpl.category] += 1;
    }
    return map;
  }, [templates]);

  const filteredTemplates = useMemo(() => {
    return templates.filter((tpl) => {
      if (categoryFilter !== 'all' && tpl.category !== categoryFilter) return false;
      if (statusFilter !== 'all' && tpl.status !== statusFilter) return false;
      return true;
    });
  }, [templates, categoryFilter, statusFilter]);

  const clearUrlParam = (key: string) => {
    const next = new URLSearchParams(searchParams);
    next.delete(key);
    setSearchParams(next, { replace: true });
  };

  const handleCloseExtractModal = () => {
    setExtractModalOpen(false);
    setPrefillArticle(null);
    if (searchParams.has('extractFromArticleId')) {
      clearUrlParam('extractFromArticleId');
    }
  };

  const handleDismissFocus = () => {
    setFocusedTemplateId(null);
    if (searchParams.has('focusTemplateId')) {
      clearUrlParam('focusTemplateId');
    }
  };

  const handleOpenManualCreate = () => {
    setEditingTemplate(null);
    setEditorOpen(true);
  };

  const handleOpenEdit = (tpl: Template) => {
    setEditingTemplate(tpl);
    setEditorOpen(true);
  };

  const handleSaveTemplate = async (payload: TemplatePayload, existingId: number | null) => {
    setSavingTemplate(true);
    try {
      if (existingId !== null) {
        const res = await updateTemplate(existingId, payload);
        if (res.fromMock) setIsMockMode(true);
        invalidateCache('templates:');
        invalidateCache('studio:');
        invalidateCache('topics:');
        setTemplates((prev) => prev.map((item) => (item.id === existingId ? res.data : item)));
        setFeedback({
          variant: 'success',
          message: `已保存模板「${res.data.name}」的骨架与风格修改`,
        });
      } else {
        const res = await createTemplate(payload);
        if (res.fromMock) setIsMockMode(true);
        invalidateCache('templates:');
        invalidateCache('studio:');
        invalidateCache('topics:');
        setTemplates((prev) => [...prev, res.data]);
        setFeedback({
          variant: 'success',
          title: '模板创建成功',
          message: `已新建模板「${res.data.name}」（状态：${TEMPLATE_STATUS_LABELS[res.data.status]}），可点击「试写验证」预览效果。`,
        });
      }
      setEditorOpen(false);
    } finally {
      setSavingTemplate(false);
    }
  };

  const handleDeleteTemplate = async (tpl: Template) => {
    setDeletingTemplate(true);
    try {
      const res = await deleteTemplate(tpl.id);
      if (res.fromMock) setIsMockMode(true);
      invalidateCache('templates:');
      invalidateCache('studio:');
      invalidateCache('topics:');
      setTemplates((prev) => prev.filter((item) => item.id !== tpl.id));
      if (focusedTemplateId === tpl.id) {
        handleDismissFocus();
      }
      setEditorOpen(false);
      setFeedback({
        variant: 'info',
        message: `已删除模板「${tpl.name}」`,
      });
    } finally {
      setDeletingTemplate(false);
    }
  };

  const handleToggleStatus = async (tpl: Template, targetStatus: TemplateStatus) => {
    setTogglingTemplateId(tpl.id);
    try {
      const res = await updateTemplateStatus(tpl.id, targetStatus);
      if (res.fromMock) setIsMockMode(true);
      invalidateCache('templates:');
      invalidateCache('studio:');
      invalidateCache('topics:');
      setTemplates((prev) => prev.map((item) => (item.id === tpl.id ? res.data : item)));
      setFeedback({
        variant: targetStatus === 'active' ? 'success' : 'info',
        message: `模板「${res.data.name}」状态已切换为「${TEMPLATE_STATUS_LABELS[targetStatus]}」`,
      });
    } catch (err) {
      setFeedback({
        variant: 'error',
        message: err instanceof Error ? err.message : '切换模板状态失败',
      });
    } finally {
      setTogglingTemplateId(null);
    }
  };

  const handleTemplateCreatedFromExtract = (created: Template) => {
    invalidateCache('templates:');
    invalidateCache('studio:');
    invalidateCache('topics:');
    setTemplates((prev) => [...prev, created]);
    setFeedback({
      variant: 'success',
      title: '爆款结构已沉淀为草稿模板',
      message: `「${created.name}」已保存为草稿待验证，完成试写预览后即可一键上线启用。`,
    });
  };

  const handleTemplateActivated = (activated: Template) => {
    invalidateCache('templates:');
    invalidateCache('studio:');
    invalidateCache('topics:');
    setTemplates((prev) => prev.map((item) => (item.id === activated.id ? activated : item)));
    setFeedback({
      variant: 'success',
      title: '模板已正式启用上线',
      message: `「${activated.name}」现已进入写作工作台的可用模板列表。`,
    });
  };

  const handleSeedPresets = async () => {
    setSeedingPresets(true);
    try {
      const res = await seedPresetTemplates();
      if (res.fromMock) setIsMockMode(true);
      invalidateCache('templates:');
      invalidateCache('studio:');
      invalidateCache('topics:');
      setTemplates(res.data.templates);
      setFeedback({
        variant: 'success',
        title:
          res.data.inserted_count > 0
            ? `已导入 ${res.data.inserted_count} 套体裁范式`
            : '4 套体裁范式均已在库中',
        message:
          res.data.inserted_count > 0
            ? `新增导入 ${res.data.inserted_count} 套标准体裁模板（跳过已存在 ${res.data.skipped_count} 套），可直接用于写作或再校准。`
            : '快讯速评、深度拆解、工具实测、观点对垒 4 套基础体裁范式均已就绪，无需重复导入。',
      });
    } catch (err) {
      setFeedback({
        variant: 'error',
        message: err instanceof Error ? err.message : '导入 4 套体裁范式失败，请稍后重试',
      });
    } finally {
      setSeedingPresets(false);
    }
  };

  const focusedTemplate = useMemo(
    () =>
      focusedTemplateId !== null
        ? templates.find((item) => item.id === focusedTemplateId) ?? null
        : null,
    [focusedTemplateId, templates],
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="写作模板"
        description="沉淀你的爆款结构与表达风格，支持从标杆好文中提炼复用骨架"
        actions={
          <>
            <Button
              variant="outline"
              onClick={handleOpenManualCreate}
            >
              新建模板
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                setPrefillArticle(null);
                setExtractModalOpen(true);
                void ensureTopicsLoaded();
              }}
            >
              公众号拆解提炼
            </Button>
            <ActionMenu
              size="sm"
              ariaLabel="模板库更多操作"
              items={[
                {
                  label: seedingPresets ? '正在导入范式…' : '导入 4 套体裁范式',
                  disabled: seedingPresets,
                  onClick: () => void handleSeedPresets(),
                },
              ]}
            />
          </>
        }
      />

      {isMockMode ? (
        <p className="text-[12px] text-[#92918b]">
          当前正在使用内置示例模板预览，支持完整体验「公众号拆解提炼」与试写验证。
        </p>
      ) : null}

      {/* 来自周度复盘的聚焦定位快捷操作条 */}
      {focusedTemplate ? (
        <NoticeBanner
          variant="warning"
          title={`来自周度复盘定位：模板「${focusedTemplate.name}」`}
          onDismiss={handleDismissFocus}
          action={
            <div className="flex flex-wrap items-center gap-1.5">
              {focusedTemplate.status !== 'disabled' ? (
                <Button
                  size="xs"
                  variant="danger"
                  loading={togglingTemplateId === focusedTemplate.id}
                  onClick={() => void handleToggleStatus(focusedTemplate, 'disabled')}
                >
                  立即停用
                </Button>
              ) : (
                <Badge variant="slate">已停用</Badge>
              )}
              <Button size="xs" variant="outline" onClick={() => handleOpenEdit(focusedTemplate)}>
                编辑调优
              </Button>
            </div>
          }
        >
          已自动定位该模板卡片。若周度复盘表现偏弱，可直接点击右侧「立即停用」，或进入编辑调优结构。
        </NoticeBanner>
      ) : null}

      {feedback ? (
        <NoticeBanner
          variant={feedback.variant}
          title={feedback.title}
          onDismiss={() => setFeedback(null)}
        >
          {feedback.message}
        </NoticeBanner>
      ) : null}

      {/* 单行分类 Tab + 状态下拉 */}
      <div className="flex flex-col gap-3 border-b border-[#e5e3de] pb-2 sm:flex-row sm:items-end sm:justify-between">
        <UnderlineTabs
          size="sm"
          value={categoryFilter}
          onChange={(next) => setCategoryFilter(next as TemplateCategory | 'all')}
          items={[
            { value: 'all', label: '全部', count: countsByCategory.all },
            ...CATEGORY_OPTIONS.map((opt) => ({
              value: opt.value,
              label: opt.numberedLabel,
              count: countsByCategory[opt.value],
            })),
          ]}
        />

        <div className="pb-1">
          <select
            aria-label="按模板状态筛选"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as TemplateStatus | 'all')}
            className="rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-2.5 py-1.5 text-[12px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
          >
            {STATUS_FILTER_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                状态：{opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* 模板卡片网格 */}
      {loading ? (
        <Card padding="lg">
          <div className="py-12 text-center text-[14px] text-[#72706b]">正在加载写作模板…</div>
        </Card>
      ) : filteredTemplates.length === 0 ? (
        <EmptyState
          title="当前筛选条件下暂无模板"
          description="点击「公众号拆解提炼」粘贴文章链接或导入 4 套体裁范式，快速抽离零品牌专有名词的可复用结构骨架。"
          action={
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button
                variant="primary"
                onClick={() => {
                  setPrefillArticle(null);
                  setExtractModalOpen(true);
                  void ensureTopicsLoaded();
                }}
              >
                公众号拆解提炼
              </Button>
              <Button
                variant="outline"
                onClick={() => {
                  setCategoryFilter('all');
                  setStatusFilter('all');
                }}
              >
                重置筛选
              </Button>
            </div>
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {filteredTemplates.map((tpl) => {
            const isFocused = focusedTemplateId === tpl.id;
            const isToggling = togglingTemplateId === tpl.id;
            const isDisabled = tpl.status === 'disabled';

            return (
              <Card
                key={tpl.id}
                id={`template-card-${tpl.id}`}
                padding="sm"
                highlighted={isFocused}
                className={isDisabled ? 'opacity-65' : undefined}
              >
                <div className="flex h-full flex-col justify-between gap-4">
                  <div className="space-y-2.5">
                    {/* 顶部定位与状态 */}
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-[16px] font-medium leading-[1.4] text-[#27251e]">
                            {tpl.name}
                          </h3>
                          {tpl.status !== 'active' ? (
                            <Badge variant="slate">
                              {TEMPLATE_STATUS_LABELS[tpl.status]}
                            </Badge>
                          ) : null}
                        </div>
                        <p className="text-[12px] text-[#92918b]">
                          {getNumberedCategoryLabel(tpl.category)} · 适用 IP：{tpl.target_ip}
                          {tpl.source_article_id ? ' · 自身爆文沉淀' : ''}
                        </p>
                      </div>

                      {isFocused ? (
                        <button
                          type="button"
                          onClick={handleDismissFocus}
                          aria-label="取消高亮聚焦"
                          className="shrink-0 rounded-full border border-[#d1d1cd] bg-[#f4f1ea] px-2.5 py-0.5 text-[11px] text-[#27251e] hover:bg-[#e5e3de]"
                        >
                          复盘定位 ×
                        </button>
                      ) : null}
                    </div>

                    {/* 精简排版摘要（去掉嵌套线框盒与多余图标） */}
                    <div className="space-y-1.5 border-t border-[#e5e3de] pt-2.5 text-[12px] leading-[1.5]">
                      <div className="text-[#27251e]">
                        <span className="text-[#92918b]">结构：</span>
                        {tpl.opening_hook.hook_type}（约 {tpl.opening_hook.suggested_words} 字）·{' '}
                        {tpl.argument_slots.length} 段骨架
                      </div>

                      <div className="truncate text-[#72706b]" title={tpl.title_formulas[0]}>
                        <span className="text-[#92918b]">例题：</span>
                        {tpl.title_formulas[0] || '暂无标题公式'}
                      </div>

                      <p className="line-clamp-2 text-[#72706b]">
                        <span className="text-[#92918b]">语气：</span>
                        {tpl.tone_style}
                      </p>
                    </div>
                  </div>

                  {/* 底部操作栏：编辑 + 试写 + 更多操作 */}
                  <div className="flex items-center justify-between gap-2 border-t border-[#e5e3de] pt-3">
                    <div className="flex items-center gap-1.5">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => handleOpenEdit(tpl)}
                      >
                        编辑
                      </Button>

                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setTrialTemplate(tpl);
                          void ensureTopicsLoaded();
                        }}
                      >
                        试写
                      </Button>
                    </div>

                    <ActionMenu
                      size="sm"
                      ariaLabel={`模板 ${tpl.name} 更多操作`}
                      items={[
                        {
                          label:
                            tpl.status === 'active'
                              ? '停用模板'
                              : tpl.status === 'draft_pending'
                                ? '启用模板'
                                : '重新启用',
                          disabled: isToggling,
                          onClick: () =>
                            void handleToggleStatus(
                              tpl,
                              tpl.status === 'active' ? 'disabled' : 'active',
                            ),
                        },
                      ]}
                    />
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <ExtractTemplateModal
        open={extractModalOpen}
        topics={topics}
        prefillArticle={prefillArticle}
        onClose={handleCloseExtractModal}
        onTemplateCreated={handleTemplateCreatedFromExtract}
        onTemplateActivated={handleTemplateActivated}
      />

      <TemplateEditorModal
        open={editorOpen}
        initialTemplate={editingTemplate}
        submitting={savingTemplate}
        deleting={deletingTemplate}
        onClose={() => setEditorOpen(false)}
        onSave={handleSaveTemplate}
        onDelete={handleDeleteTemplate}
      />

      <TrialPreviewModal
        open={trialTemplate !== null}
        template={trialTemplate}
        topics={topics}
        onClose={() => setTrialTemplate(null)}
        onActivateTemplate={async (tpl) => {
          await handleToggleStatus(tpl, 'active');
        }}
      />
    </div>
  );
}
