import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import {
  ArrowLeft,
  GitMerge,
  RefreshCw,
} from 'lucide-react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Button,
  Card,
  EmptyState,
  NoticeBanner,
} from '@/shared/components/ui';
import { invalidateCache, nextPoolReset, poolDay } from '@/shared/cache';
import type {
  Article,
  ManualTopicPayload,
  Template,
  TopicBriefing,
} from '@/shared/types';
import {
  createManualTopic,
  fetchLatestDraft,
  listActiveTemplates,
  mergeTopics,
  submitHeroInput,
  fetchRankedTopics,
  updateTopic,
  type HeroSubmitMode,
  type TopicMergePayload,
  type TopicUpdatePayload,
} from './api';
import { ManualTopicModal } from './ManualTopicModal';
import { MergeTopicsModal } from './MergeTopicsModal';
import { TopicCard } from './TopicCard';
import { formatChineseToday } from './utils';

type TopicsView = 'home' | 'recommended' | 'breaking';

interface FeedbackState {
  variant: 'info' | 'success' | 'warning' | 'error';
  title?: string;
  message: string;
  linkToSources?: boolean;
}

function ViewBackButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1.5 rounded-[8px] border border-[#d1d1cd] bg-transparent px-3 py-1.5 text-[13px] font-normal text-[#72706b] transition-colors hover:bg-[#f2efe9] hover:text-[#27251e] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#016a71]/35 focus-visible:ring-offset-1 focus-visible:ring-offset-[#faf8f5]"
    >
      <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
      <span>返回</span>
    </button>
  );
}

export function TopicsPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const viewParam = searchParams.get('view');
  const activeView: TopicsView =
    viewParam === 'recommended'
      ? 'recommended'
      : viewParam === 'breaking'
        ? 'breaking'
        : 'home';

  const [topics, setTopics] = useState<TopicBriefing[]>([]);
  const [activeTemplates, setActiveTemplates] = useState<Template[]>([]);
  const [latestDraft, setLatestDraft] = useState<Article | null>(null);
  const [loading, setLoading] = useState(true);

  // Hero quick-start input state
  const [heroText, setHeroText] = useState('');
  const [heroMode, setHeroMode] = useState<HeroSubmitMode>('studio');
  const [heroTemplateId, setHeroTemplateId] = useState<string>('');
  const [submittingHero, setSubmittingHero] = useState(false);

  // Actions state
  const [refreshing, setRefreshing] = useState(false);
  const [busyTopicId, setBusyTopicId] = useState<number | null>(null);

  // Merge mode state (hidden by default so cards stay airy)
  const [mergeMode, setMergeMode] = useState(false);
  const [selectedForMerge, setSelectedForMerge] = useState<number[]>([]);
  const [mergeModalOpen, setMergeModalOpen] = useState(false);
  const [merging, setMerging] = useState(false);

  // Optional full manual modal
  const [manualModalOpen, setManualModalOpen] = useState(false);
  const [manualSubmittingMode, setManualSubmittingMode] = useState<'stay' | 'studio' | null>(null);

  const [feedback, setFeedback] = useState<FeedbackState | null>(null);

  const requestId = useRef(0);
  const loadView = useCallback(async (refresh = false) => {
    const id = ++requestId.current;
    try {
      if (activeView === 'breaking') {
        const [templates, draft] = await Promise.all([listActiveTemplates(), fetchLatestDraft()]);
        if (id !== requestId.current) return;
        setActiveTemplates(templates.data);
        setLatestDraft(draft.data);
        return;
      }
      const { data } = await fetchRankedTopics(refresh);
      if (id !== requestId.current) return;
      setTopics(data.slice(0, 4));
      setSelectedForMerge([]);
      setMergeMode(false);
    } catch (err) {
      if (id !== requestId.current) return;
      setFeedback({
        variant: 'error',
        title: '读取今日选题失败',
        message: err instanceof Error ? err.message : '请确认本地服务正常运行',
      });
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [activeView]);

  useEffect(() => {
    if (activeView === 'home') return;
    setLoading(true);
    void loadView();
    let day = poolDay();
    let timer: number;
    const checkDay = () => {
      window.clearTimeout(timer);
      if (day !== poolDay()) {
        day = poolDay();
        setTopics([]);
        setLoading(true);
        void loadView();
      }
      timer = window.setTimeout(checkDay, nextPoolReset() + 25);
    };
    checkDay();
    document.addEventListener('visibilitychange', checkDay);
    return () => {
      requestId.current++;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', checkDay);
    };
  }, [activeView, loadView]);

  const openView = useCallback(
    (next: TopicsView) => {
      setFeedback(null);
      if (next === 'home') {
        setSearchParams({});
        setMergeMode(false);
        setSelectedForMerge([]);
        return;
      }
      setSearchParams({ view: next });
    },
    [setSearchParams],
  );

  // Auto-focus breaking input when entering breaking sub-view
  useEffect(() => {
    if (activeView === 'breaking') {
      textareaRef.current?.focus();
    }
  }, [activeView]);

  // Auto-grow Hero textarea smoothly
  useEffect(() => {
    if (activeView !== 'breaking') return;
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [heroText, activeView]);

  const selectedTopicPair = useMemo<[TopicBriefing, TopicBriefing] | null>(() => {
    if (selectedForMerge.length !== 2) return null;
    const first = topics.find((t) => t.id === selectedForMerge[0]);
    const second = topics.find((t) => t.id === selectedForMerge[1]);
    if (!first || !second) return null;
    return [first, second];
  }, [selectedForMerge, topics]);

  const handleHeroSubmit = async () => {
    const trimmed = heroText.trim();
    if (!trimmed || submittingHero) return;

    setSubmittingHero(true);
    setFeedback(null);
    try {
      const res = await submitHeroInput({
        text: trimmed,
        mode: heroMode,
        recommendedTemplateId: heroTemplateId ? Number(heroTemplateId) : null,
      });
      invalidateCache('topics:');
      invalidateCache('sources:');
      invalidateCache('studio:');
      setHeroText('');

      if (res.mode === 'studio' && res.createdTopicId !== null) {
        navigate(`/studio?topicId=${res.createdTopicId}`);
        return;
      }

      setFeedback({
        variant: 'success',
        title: res.wasUrl ? '网页链接已存入素材库' : '灵感已存入素材库',
        message: `已保存「${res.title}」，可在今日素材池查看或手动转为选题。`,
        linkToSources: true,
      });
    } catch (err) {
      setFeedback({
        variant: 'error',
        title: '快捷提交失败',
        message: err instanceof Error ? err.message : '请稍后重试，或点击「详细录入」补充内容',
      });
    } finally {
      setSubmittingHero(false);
    }
  };

  const handleHeroKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void handleHeroSubmit();
    }
  };

  const handleRefreshRanking = async () => {
    setRefreshing(true);
    try {
      invalidateCache('aihot:');
      invalidateCache('topics:');
      invalidateCache('sources:');
      invalidateCache('studio:');
      setFeedback(null);
      await loadView(true);
    } finally {
      setRefreshing(false);
    }
  };

  const handleQuickUpdate = async (topicId: number, patch: TopicUpdatePayload) => {
    setBusyTopicId(topicId);
    try {
      const res = await updateTopic(topicId, patch);
      invalidateCache('topics:');
      invalidateCache('studio:');
      setTopics((prev) => prev.map((item) => (item.id === topicId ? { ...item, ...res.data } : item)));
      if (patch.status === 'ignored') {
        setSelectedForMerge((prev) => prev.filter((id) => id !== topicId));
      }
    } catch (err) {
      setFeedback({
        variant: 'error',
        message: err instanceof Error ? err.message : '更新选题失败',
      });
    } finally {
      setBusyTopicId(null);
    }
  };

  const handleToggleMergeMode = () => {
    setMergeMode((prev) => {
      if (prev) {
        setSelectedForMerge([]);
      }
      return !prev;
    });
  };

  const handleToggleMergeSelect = (topicId: number) => {
    setSelectedForMerge((prev) => {
      if (prev.includes(topicId)) {
        return prev.filter((id) => id !== topicId);
      }
      if (prev.length >= 2) return prev;
      return [...prev, topicId];
    });
  };

  const handleConfirmMerge = async (payload: TopicMergePayload) => {
    setMerging(true);
    try {
      const res = await mergeTopics(payload);
      setMergeModalOpen(false);
      setSelectedForMerge([]);
      setMergeMode(false);
      invalidateCache('topics:');
      invalidateCache('studio:');
      await loadView();
      setFeedback({
        variant: 'success',
        title: '选题已合并',
        message: `已合并为「${res.data.title}」，双方原始素材已自动去重汇总。`,
      });
    } finally {
      setMerging(false);
    }
  };

  const handleCreateManualTopic = async (payload: ManualTopicPayload, goStudio: boolean) => {
    setManualSubmittingMode(goStudio ? 'studio' : 'stay');
    try {
      const res = await createManualTopic(payload);
      invalidateCache('topics:');
      invalidateCache('studio:');
      setManualModalOpen(false);

      if (goStudio) {
        navigate(`/studio?topicId=${res.data.id}`);
        return;
      }

      setFeedback({
        variant: 'success',
        title: '选题已保存',
        message: `「${res.data.title}」可在写作工作台中选择。`,
      });
    } finally {
      setManualSubmittingMode(null);
    }
  };

  const handleGoStudio = (topicId: number) => {
    navigate(`/studio?topicId=${topicId}`);
  };

  const feedbackNode = feedback ? (
    <NoticeBanner
      variant={feedback.variant}
      title={feedback.title}
      onDismiss={() => setFeedback(null)}
      action={
        feedback.linkToSources ? (
          <Link
            to="/sources"
            className="inline-flex items-center rounded-[6px] border border-[#d1d1cd] px-2.5 py-1 text-[12px] text-[#27251e] hover:bg-[#f2efe9]"
          >
            前往素材池 →
          </Link>
        ) : undefined
      }
    >
      {feedback.message}
    </NoticeBanner>
  ) : null;


  const draftHintNode = latestDraft ? (
    <Link
      to={`/studio?articleId=${latestDraft.id}`}
      className="inline-flex max-w-full items-center gap-1.5 rounded-full px-3 py-1 text-[13px] text-[#72706b] transition-colors hover:bg-[#f2efe9] hover:text-[#27251e]"
    >
      <span className="truncate">继续草稿：《{latestDraft.title}》 →</span>
    </Link>
  ) : null;

  return (
    <div className="space-y-6">
      {activeView === 'home' ? (
        /* 第一级：极简两按钮入口（无多余表单、卡片或干扰操作） */
        <section className="flex min-h-[62vh] flex-col items-center justify-center px-4">
          <div className="space-y-1.5 text-center">
            <h1 className="text-[24px] font-medium leading-[1.35] text-[#27251e] sm:text-[26px]">
              今天写点什么？
            </h1>
            <p className="text-[13px] font-normal leading-[1.5] text-[#92918b]">
              {formatChineseToday()}
            </p>
          </div>

          <div className="mt-8 flex w-full max-w-[500px] flex-col items-center justify-center gap-3.5 sm:flex-row">
            <button
              type="button"
              onClick={() => openView('recommended')}
              className="w-full rounded-[12px] border border-[#27251e] bg-[#27251e] px-7 py-3.5 text-[15px] font-medium text-[#faf8f5] shadow-subtle transition-colors hover:border-[#000000] hover:bg-[#000000] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#016a71]/35 focus-visible:ring-offset-2 focus-visible:ring-offset-[#faf8f5] sm:w-auto sm:min-w-[220px]"
            >
              看看今天推荐的选题
            </button>
            <button
              type="button"
              onClick={() => openView('breaking')}
              className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#e5e3de] px-7 py-3.5 text-[15px] font-medium text-[#27251e] transition-colors hover:bg-[#dad7cf] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#016a71]/35 focus-visible:ring-offset-2 focus-visible:ring-offset-[#faf8f5] sm:w-auto sm:min-w-[220px]"
            >
              粘贴突发内容
            </button>
          </div>
        </section>
      ) : activeView === 'breaking' ? (
        /* 第二级 B：粘贴突发内容 / 灵感工作区 */
        <section className="mx-auto max-w-[760px] space-y-5 pt-2">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#e5e3de] pb-4">
            <div className="flex items-start gap-3">
              <ViewBackButton onClick={() => openView('home')} />
              <div className="space-y-0.5">
                <h1 className="text-[20px] font-medium leading-[1.35] text-[#27251e]">
                  粘贴突发内容
                </h1>
                <p className="text-[13px] font-normal text-[#92918b]">
                  粘贴网页链接、突发热点或灵感，直接开始写稿或存入素材库
                </p>
              </div>
            </div>
          </div>

          <div className="cf-hero-glow rounded-[12px] border border-[#d1d1cd] bg-[#faf8f5] p-4 shadow-subtle transition-all">
            <textarea
              ref={textareaRef}
              rows={3}
              value={heroText}
              disabled={submittingHero}
              onChange={(e) => setHeroText(e.target.value)}
              onKeyDown={handleHeroKeyDown}
              placeholder="粘贴网页链接、突发热点，或写下一句今天想聊的想法…"
              className="w-full resize-none bg-transparent text-[16px] font-normal leading-[1.5] text-[#27251e] placeholder:text-[#72706b] focus:outline-none disabled:opacity-60"
            />

            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-[#e5e3de] pt-3">
              <div className="flex flex-wrap items-center gap-3">
                <div
                  role="group"
                  aria-label="提交方式"
                  className="inline-flex items-center gap-3 text-[12px]"
                >
                  <button
                    type="button"
                    onClick={() => setHeroMode('studio')}
                    className={
                      heroMode === 'studio'
                        ? 'font-medium text-[#27251e]'
                        : 'text-[#72706b] hover:text-[#27251e]'
                    }
                  >
                    去写稿
                  </button>
                  <span className="text-[#d1d1cd]">/</span>
                  <button
                    type="button"
                    onClick={() => setHeroMode('pool')}
                    className={
                      heroMode === 'pool'
                        ? 'font-medium text-[#27251e]'
                        : 'text-[#72706b] hover:text-[#27251e]'
                    }
                  >
                    存素材
                  </button>
                </div>

                {heroMode === 'studio' ? (
                  <select
                    aria-label="选择写作模板"
                    value={heroTemplateId}
                    onChange={(e) => setHeroTemplateId(e.target.value)}
                    className="max-w-[180px] truncate rounded-[6px] border border-[#d1d1cd] bg-transparent px-2 py-1 text-[12px] text-[#72706b] focus:border-[#016a71] focus:text-[#27251e] focus:outline-none"
                  >
                    <option value="">自动匹配模板</option>
                    {activeTemplates.map((tpl) => (
                      <option key={tpl.id} value={String(tpl.id)}>
                        {tpl.name}
                      </option>
                    ))}
                  </select>
                ) : null}
              </div>

              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => setManualModalOpen(true)}
                  className="text-[12px] text-[#92918b] underline-offset-2 transition-colors hover:text-[#27251e] hover:underline"
                >
                  详细录入
                </button>
                <Button
                  size="sm"
                  variant="primary"
                  loading={submittingHero}
                  disabled={!heroText.trim()}
                  onClick={() => void handleHeroSubmit()}
                >
                  {heroMode === 'studio' ? '开始写稿' : '存入素材'}
                </Button>
              </div>
            </div>
          </div>

          {feedbackNode}

          {draftHintNode ? <div className="flex justify-center">{draftHintNode}</div> : null}
        </section>
      ) : (
        /* 第二级 A：今日推荐选题 */
        <section className="space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#e5e3de] pb-4">
            <div className="flex items-center gap-3">
              <ViewBackButton onClick={() => openView('home')} />
              <div>
                <h1 className="text-[20px] font-medium leading-[1.35] text-[#27251e]">
                  今日推荐选题
                </h1>
                <p className="text-[12px] font-normal text-[#92918b]">{formatChineseToday()} · AIHOT 热点榜</p>
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                title="更新选题"
                aria-label="更新选题"
                disabled={loading || refreshing || merging}
                onClick={() => void handleRefreshRanking()}
                className="rounded-lg p-2 text-[#72706b] hover:bg-[#ece8df] hover:text-[#016a71] disabled:opacity-50"
              >
                <RefreshCw className={refreshing ? 'h-4 w-4 animate-spin' : 'h-4 w-4'} />
              </button>
              {topics.length > 1 && (
                <button
                  type="button"
                  title="合并选题"
                  aria-label="合并选题"
                  aria-pressed={mergeMode}
                  disabled={loading || refreshing || merging}
                  onClick={handleToggleMergeMode}
                  className="rounded-lg p-2 text-[#72706b] hover:bg-[#ece8df] hover:text-[#016a71] aria-pressed:bg-[#ece8df] aria-pressed:text-[#016a71]"
                >
                  <GitMerge className="h-4 w-4" />
                </button>
              )}
            </div>
          </div>

          {feedbackNode}

          <div className="space-y-4">
            {/* 合并模式浮动提示条（仅开启合并模式时出现） */}
            {mergeMode ? (
              <Card padding="sm" className="border-[#d1d1cd] bg-[#f4f1ea]">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-[#72706b]">
                  <span>
                    已勾选{' '}
                    <span className="font-medium text-[#27251e]">{selectedForMerge.length}</span> /
                    2 条选题，选满两条即可合并双方原始素材。
                  </span>
                  <div className="flex items-center gap-2">
                    {selectedForMerge.length > 0 ? (
                      <Button
                        size="xs"
                        variant="ghost"
                        onClick={() => setSelectedForMerge([])}
                      >
                        清空选择
                      </Button>
                    ) : null}
                    <Button size="xs" variant="ghost" onClick={handleToggleMergeMode}>
                      退出
                    </Button>
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={selectedForMerge.length !== 2}
                      onClick={() => setMergeModalOpen(true)}
                    >
                      合并所选 ({selectedForMerge.length}/2)
                    </Button>
                  </div>
                </div>
              </Card>
            ) : null}

            {/* 2 列 Soft Paper 建议卡片网格 */}
            {loading ? (
              <Card padding="lg">
                <div className="py-12 text-center text-[14px] text-[#72706b]">
                  正在整理今日选题…
                </div>
              </Card>
            ) : topics.length === 0 ? (
              <EmptyState
                title="暂无推荐选题"
                description="点击右上角的刷新按钮同步 AIHOT 热点榜，或在「订阅与素材」中启用热点榜。"
              />
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {topics.map((topic) => {
                  const isSelected = selectedForMerge.includes(topic.id);
                  const mergeDisabled =
                    (!isSelected && selectedForMerge.length >= 2) || topic.status === 'ignored';
                  return (
                    <TopicCard
                      key={topic.id}
                      topic={topic}
                      mergeMode={mergeMode}
                      mergeSelected={isSelected}
                      mergeDisabled={mergeDisabled}
                      busy={busyTopicId === topic.id}
                      onToggleMergeSelect={handleToggleMergeSelect}
                      onQuickUpdate={handleQuickUpdate}
                      onGoStudio={handleGoStudio}
                    />
                  );
                })}
              </div>
            )}
          </div>
        </section>
      )}

      <ManualTopicModal
        open={manualModalOpen}
        activeTemplates={activeTemplates}
        submittingMode={manualSubmittingMode}
        onClose={() => setManualModalOpen(false)}
        onSubmit={handleCreateManualTopic}
      />

      <MergeTopicsModal
        open={mergeModalOpen}
        selectedTopics={selectedTopicPair}
        submitting={merging}
        onClose={() => setMergeModalOpen(false)}
        onConfirm={handleConfirmMerge}
      />

    </div>
  );
}
