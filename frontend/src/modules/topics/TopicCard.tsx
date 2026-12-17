import { loadStory, prepareReports, StoryButton } from '@/shared/StoryDialog';
import { useEffect, useState } from 'react';
import { Star } from 'lucide-react';
import { ActionMenu, Badge, Button, Card } from '@/shared/components/ui';
import type { TopicBriefing, TopicStatus } from '@/shared/types';
import { TOPIC_STATUS_LABELS } from '@/shared/types';
import type { TopicUpdatePayload } from './api';
import {
  extractHost,
  formatShortDateTime,
} from './utils';

interface TopicCardProps {
  topic: TopicBriefing;
  mergeMode: boolean;
  mergeSelected: boolean;
  mergeDisabled: boolean;
  busy: boolean;
  onToggleMergeSelect: (topicId: number) => void;
  onQuickUpdate: (topicId: number, patch: TopicUpdatePayload) => Promise<void>;
  onGoStudio: (topicId: number) => void;
}

export function TopicCard({
  topic,
  mergeMode,
  mergeSelected,
  mergeDisabled,
  busy,
  onToggleMergeSelect,
  onQuickUpdate,
  onGoStudio,
}: TopicCardProps) {
  const [sourcesExpanded, setSourcesExpanded] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draftTitle, setDraftTitle] = useState(topic.title);
  const [draftSummary, setDraftSummary] = useState(topic.one_line_summary);
  const [draftWhy, setDraftWhy] = useState(topic.why_worth_writing);
  const [savingInline, setSavingInline] = useState(false);

  const isStarred = topic.status === 'starred';
  const isIgnored = topic.status === 'ignored';
  const sourceListCount = Math.max(topic.source_count, topic.materials.length);
  const event = topic.materials.find(m => m.url?.startsWith('https://aihot.news/items/'));
  const eventId = event?.id;
  useEffect(() => {
    if (!eventId) return;
    // Warm the four public timelines after rendering. Only fetch briefs on intent.
    const timer = window.setTimeout(() => void loadStory(eventId).catch(() => {}), 300);
    return () => window.clearTimeout(timer);
  }, [eventId]);
  const prepareStudio = () => {
    if (eventId) prepareReports(eventId);
  };

  const handleStartEdit = () => {
    setDraftTitle(topic.title);
    setDraftSummary(topic.one_line_summary);
    setDraftWhy(topic.why_worth_writing);
    setEditing(true);
  };

  const handleSaveInline = async () => {
    if (!draftTitle.trim()) return;
    setSavingInline(true);
    try {
      await onQuickUpdate(topic.id, {
        title: draftTitle.trim(),
        one_line_summary: draftSummary.trim(),
        why_worth_writing: draftWhy.trim(),
      });
      setEditing(false);
    } finally {
      setSavingInline(false);
    }
  };

  const handleToggleStar = () => {
    const nextStatus: TopicStatus = isStarred ? 'pending' : 'starred';
    void onQuickUpdate(topic.id, { status: nextStatus });
  };

  const handleToggleIgnore = () => {
    const nextStatus: TopicStatus = isIgnored ? 'pending' : 'ignored';
    void onQuickUpdate(topic.id, { status: nextStatus });
  };

  return (
    <Card
      padding="sm"
      highlighted={mergeSelected}
      className={`flex h-full flex-col justify-between transition-colors hover:border-[#d1d1cd] ${
        isIgnored ? 'opacity-65' : ''
      }`}
    >
      <div className="flex h-full flex-col justify-between gap-3.5">
        <div className="space-y-3">
          {/* 顶部克制元信息行 */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              {mergeMode ? (
                <label
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] transition-colors ${
                    mergeSelected
                      ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                      : mergeDisabled
                        ? 'cursor-not-allowed border-[#e5e3de] text-[#92918b]'
                        : 'cursor-pointer border-[#d1d1cd] text-[#72706b] hover:border-[#27251e] hover:text-[#27251e]'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={mergeSelected}
                    disabled={mergeDisabled}
                    onChange={() => onToggleMergeSelect(topic.id)}
                    className="h-3 w-3 accent-[#016a71]"
                  />
                  <span>{mergeSelected ? '已选' : '选择'}</span>
                </label>
              ) : null}

              {topic.aihot_rank != null && (
                <Badge variant="teal">AIHOT 第 {topic.aihot_rank} 名</Badge>
              )}
              {topic.is_manual ? (
                <Badge variant="teal">手动</Badge>
              ) : topic.status !== 'pending' ? (
                <Badge variant="default">{TOPIC_STATUS_LABELS[topic.status]}</Badge>
              ) : null}

              {topic.recommended_template_name ? (
                <span className="text-[12px] text-[#72706b]">
                  {topic.recommended_template_name}
                </span>
              ) : null}

              {topic.merged_from_ids.length > 0 ? (
                <span className="text-[12px] text-[#92918b]">
                  · 已合并 {topic.merged_from_ids.length} 条
                </span>
              ) : null}
            </div>

          </div>

          {/* 标题、摘要与核心切入点（或轻编辑态） */}
          {editing ? (
            <div className="space-y-2.5 rounded-[12px] border border-[#d1d1cd] bg-[#faf8f5] p-3">
              <div className="flex items-center justify-between">
                <span className="text-[12px] font-medium text-[#27251e]">微调选题信息</span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setEditing(false)}
                    disabled={savingInline}
                  >
                    取消
                  </Button>
                  <Button
                    size="xs"
                    variant="primary"
                    loading={savingInline}
                    onClick={() => void handleSaveInline()}
                  >
                    保存
                  </Button>
                </div>
              </div>

              <input
                type="text"
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                placeholder="话题标题"
                className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-1.5 text-[14px] font-medium text-[#27251e] focus:border-[#016a71] focus:outline-none"
              />

              <textarea
                rows={2}
                value={draftSummary}
                onChange={(e) => setDraftSummary(e.target.value)}
                placeholder="一句话摘要"
                className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-1.5 text-[13px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
              />

              <textarea
                rows={2}
                value={draftWhy}
                onChange={(e) => setDraftWhy(e.target.value)}
                placeholder="为什么值得写"
                className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-1.5 text-[13px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
              />
            </div>
          ) : (
            <div className="space-y-2">
              <h3 className="text-[16px] font-medium leading-[1.4] text-[#27251e]">
                {topic.title}
              </h3>

              <p className="line-clamp-2 text-[14px] font-normal leading-[1.5] text-[#72706b]">
                {topic.one_line_summary}
              </p>

              {topic.why_worth_writing ? (
                <p className="line-clamp-1 text-[12px] leading-[1.45] text-[#92918b]">
                  {topic.why_worth_writing}
                </p>
              ) : null}

            </div>
          )}

          {/* 原始来源 */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-3 text-[12px] text-[#72706b]">
              <button
                type="button"
                onClick={() => setSourcesExpanded((prev) => !prev)}
                aria-expanded={sourcesExpanded}
                className="transition-colors hover:text-[#27251e]"
              >
                {sourcesExpanded ? '收起来源' : `来源 (${sourceListCount})`}
              </button>
              <StoryButton material={event} topicId={topic.id} disabled={busy} />
              {topic.aihot_rank != null && (
                <span>榜单 · {topic.aihot_source_count} 个信源 · 最新进展 {topic.aihot_latest}（北京时间）</span>
              )}
            </div>


            {sourcesExpanded ? (
              <div className="divide-y divide-[#e5e3de] rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] px-3 py-1">
                {topic.materials.length > 0 ? (
                  topic.materials.map((mat, idx) => (
                    <div
                      key={mat.id}
                      className="flex items-start justify-between gap-2 py-2 text-[12px]"
                    >
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="font-medium text-[#27251e]">
                          <span className="mr-1 text-[#92918b]">[{idx + 1}]</span>
                          {mat.title}
                        </div>
                        <div className="text-[11px] text-[#92918b]">
                          {mat.source_name || extractHost(mat.url)} ·{' '}
                          {formatShortDateTime(mat.published_at)}
                        </div>
                      </div>
                      {mat.url ? (
                        <a
                          href={mat.url}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-0.5 shrink-0 text-[11px] text-[#72706b] underline decoration-[#d1d1cd] underline-offset-4 hover:text-[#27251e]"
                        >
                          原文
                        </a>
                      ) : null}
                    </div>
                  ))
                ) : (
                  <p className="py-2 text-[12px] text-[#92918b]">
                    进入写作工作台后可按需勾选原始素材池条目。
                  </p>
                )}
              </div>
            ) : null}
          </div>
        </div>

        {/* 底部操作行：左 标星 + 更多操作 · 右 主按钮 */}
        <div className="flex items-center justify-between gap-2 border-t border-[#e5e3de] pt-3">
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={busy}
              onClick={handleToggleStar}
              title={isStarred ? '取消标星' : '标星收藏'}
              aria-label={isStarred ? '取消标星' : '标星收藏'}
              className="flex h-7 w-7 items-center justify-center rounded-[6px] text-[#72706b] transition-colors hover:bg-[#f2efe9] hover:text-[#27251e] disabled:opacity-50"
            >
              <Star
                className={`h-3.5 w-3.5 ${
                  isStarred ? 'fill-[#27251e] text-[#27251e]' : 'text-[#72706b]'
                }`}
              />
            </button>

            <ActionMenu
              size="xs"
              align="left"
              ariaLabel="选题卡片操作"
              items={[
                {
                  label: '微调标题与摘要',
                  disabled: busy || editing,
                  onClick: handleStartEdit,
                },
                {
                  label: isIgnored ? '取消忽略' : '忽略该选题',
                  disabled: busy,
                  onClick: handleToggleIgnore,
                },
              ]}
            />
          </div>

          <Button
            size="sm"
            variant="primary"
            onPointerEnter={prepareStudio}
            onFocus={prepareStudio}
            onClick={() => { prepareStudio(); onGoStudio(topic.id); }}
          >
            去写稿
          </Button>
        </div>
      </div>
    </Card>
  );
}
