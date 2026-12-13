import { useEffect, useState, type FormEvent } from 'react';
import {
  CheckCircle2,
  Link2,
  MessageSquareText,
  Minus,
  ThumbsDown,
  ThumbsUp,
} from 'lucide-react';
import { Badge, Button, Modal, PillChip, SectionLabel } from '@/shared/components/ui';
import {
  ARTICLE_STATUS_LABELS,
  SELF_RATING_LABELS,
  type Article,
  type ArticleStatus,
  type SelfRating,
} from '@/shared/types';
import { apiRequest } from '@/shared/api';
import { memoryId, type FinalState } from '@/shared/WritingMemory';
import type { PublishBackfillPayload } from '../api';

interface PublishBackfillModalProps {
  open: boolean;
  article: Article | null;
  submitting: boolean;
  onClose: () => void;
  onSubmit: (
    articleId: number,
    payload: PublishBackfillPayload,
  ) => Promise<void>;
}

const STATUS_OPTIONS: ArticleStatus[] = [
  'draft',
  'in_review',
  'ready',
  'published',
];

const RATING_OPTIONS: Array<{
  value: SelfRating;
  label: string;
  icon: typeof ThumbsUp;
}> = [
  {
    value: 'good',
    label: SELF_RATING_LABELS.good,
    icon: ThumbsUp,
  },
  {
    value: 'average',
    label: SELF_RATING_LABELS.average,
    icon: Minus,
  },
  {
    value: 'poor',
    label: SELF_RATING_LABELS.poor,
    icon: ThumbsDown,
  },
];

export function PublishBackfillModal({
  open,
  article,
  submitting,
  onClose,
  onSubmit,
}: PublishBackfillModalProps) {
  const [status, setStatus] = useState<ArticleStatus>('published');
  const [publishUrl, setPublishUrl] = useState<string>('');
  const [selfRating, setSelfRating] = useState<SelfRating | null>(null);
  const [reviewNote, setReviewNote] = useState<string>('');
  const [snapshot, setSnapshot] = useState<FinalState | null>(null);
  const [failed, setFailed] = useState(false);
  const [learn, setLearn] = useState(true);
  const [source, setSource] = useState('workspace');
  const [body, setBody] = useState('');
  const [title, setTitle] = useState('');
  const [validationError, setValidationError] = useState<string>('');

  useEffect(() => {
    if (!article || !open) return;
    // Default to 'published' so marking an article as published is 1-click smooth
    setStatus('published');
    setPublishUrl(article.publish_url || '');
    setSelfRating(article.self_rating);
    setReviewNote(article.review_note || '');
    setValidationError('');
    setFailed(false);
    setSnapshot(null);
    let active = true;
    apiRequest<FinalState>('/articles/' + article.id + '/final').then(data => {
      if (!active) return;
      setLearn(data.final?.learning ?? data.has_draft);
      setSource(data.final ? 'saved' : 'workspace');
      setTitle(data.final?.title ?? article.title);
      setBody(data.final?.body ?? '');
      setSnapshot(data);
    }).catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [article, open]);

  if (!article) return null;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmedUrl = publishUrl.trim();

    if (status === 'published' && !trimmedUrl) {
      setValidationError(
        '状态设为「已发」时，必须回填公众号正式发布链接作为真实发布证明。',
      );
      return;
    }

    if (
      trimmedUrl &&
      !trimmedUrl.startsWith('http://') &&
      !trimmedUrl.startsWith('https://')
    ) {
      setValidationError('发布链接请以 https:// 或 http:// 开头。');
      return;
    }

    setValidationError('');
    if (status === 'published' && source === 'external' && (!body.trim() || !title.trim())) {
      setValidationError('请填写实际发布的标题和正文。');
      return;
    }
    await onSubmit(article.id, {
      ...(status === 'published' && snapshot ? {
        expected_updated_at: snapshot.updated_at,
        ...(source !== 'saved' || learn !== snapshot.final?.learning
          ? {memory_id: memoryId, learn_style: learn && !!memoryId} : {}),
        use_workspace: source === 'workspace',
        ...(source === 'external' ? {final_title: title.trim(), final_body: body.trim()} : {}),
      } : {}),
      status,
      publish_url: trimmedUrl,
      self_rating: selfRating,
      review_note: reviewNote.trim(),
    }).catch(err => setValidationError(err instanceof Error ? err.message : '终稿保存失败'));
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="md"
      title="发布与复盘"
      description="留存公众号正式发布链接，并记录一句轻量复盘备注用于后续模板迭代。"
      footer={
        <>
          <Button variant="outline" size="sm" onClick={onClose}>
            取消
          </Button>
          <Button
            type="submit"
            form="publish-backfill-form"
            variant="primary"
            size="sm"
            disabled={status === 'published' && !snapshot}
            loading={submitting}
            icon={<CheckCircle2 className="h-3.5 w-3.5" />}
          >
            保存发布与复盘
          </Button>
        </>
      }
    >
      <form
        id="publish-backfill-form"
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-5"
      >
        {/* Article context summary */}
        <div className="rounded-[12px] border border-[#e5e3de] bg-[#fdfbfa] p-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="default">#{article.id}</Badge>
            {article.template_name && (
              <Badge variant="default">{article.template_name}</Badge>
            )}
          </div>
          <p className="mt-2 text-[15px] font-medium leading-[1.45] text-[#27251e]">
            {article.title}
          </p>
        </div>

        {/* Status selector */}
        <div className="space-y-2">
          <SectionLabel>当前稿件状态</SectionLabel>
          <div className="flex flex-wrap items-center gap-2">
            {STATUS_OPTIONS.map((opt) => (
              <PillChip
                key={opt}
                active={status === opt}
                onClick={() => {
                  setStatus(opt);
                  setValidationError('');
                }}
                className="px-3.5 py-1.5 text-[13px]"
              >
                {ARTICLE_STATUS_LABELS[opt]}
              </PillChip>
            ))}
          </div>
        </div>

        {/* Publish URL */}
        <div className="space-y-1.5">
          <label
            htmlFor="publish-url-input"
            className="flex items-center gap-1.5 text-[12px] font-normal text-[#72706b]"
          >
            <Link2 className="h-3.5 w-3.5 text-[#72706b]" />
            公众号正式发布链接
            {status === 'published' && (
              <span className="text-[#9a3412]">* 已发必填</span>
            )}
          </label>
          <input
            id="publish-url-input"
            type="url"
            value={publishUrl}
            onChange={(e) => {
              setPublishUrl(e.target.value);
              if (validationError) setValidationError('');
            }}
            placeholder="https://mp.weixin.qq.com/s/..."
            className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3.5 py-2.5 text-[14px] font-normal text-[#27251e] placeholder:text-[#92918b] transition-colors focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
          />
          <p className="text-[12px] font-normal text-[#92918b]">
            外部完成群发后粘贴永久链接，作为本周已发进度的真实证明。
          </p>
        </div>

        {status === 'published' && (
          <div className="min-w-0 space-y-2 rounded-xl border border-[#dce5df] bg-[#f4f8f5] p-3 text-[13px] leading-5 text-[#494c46]">
            <h3 className="font-medium text-[#016a71]">确认终稿 · 写作记忆</h3>
            {failed ? <p role="alert">无法读取终稿，请检查网络后重新打开。</p> : !snapshot ? <p>正在核对版本…</p> : <>
              <select value={source} aria-label="终稿来源" onChange={e => setSource(e.target.value)}
                className="w-full rounded-lg border border-[#d1d1cd] bg-white p-2">
                {snapshot.final && <option value="saved">保留上次确认的终稿</option>}
                <option value="workspace">使用已保存的工作台稿件</option>
                <option value="external">在公众号里又改过，粘贴实际终稿</option>
              </select>
              {source === 'external' && <>
                <input aria-label="终稿标题" value={title} maxLength={300} placeholder="发布标题"
                  onChange={e => setTitle(e.target.value)} className="w-full rounded-lg border p-2" />
                <textarea aria-label="终稿正文" rows={5} maxLength={200000} value={body}
                  onChange={e => setBody(e.target.value)} placeholder="粘贴发布正文，不含标题"
                  className="w-full resize-y rounded-lg border p-2" />
              </>}
              {source === 'saved' && snapshot.final && <details>
                <summary className="cursor-pointer text-[#016a71]">查看终稿与改动</summary>
                {snapshot.original && <details className="my-2">
                  <summary className="cursor-pointer">对照原始初稿 · {snapshot.original.label}</summary>
                  <p className="my-1 break-words font-medium">{snapshot.original.title}</p>
                  <div className="max-h-44 overflow-auto whitespace-pre-wrap rounded-lg bg-white p-3 [overflow-wrap:anywhere]">{snapshot.original.content_markdown}</div>
                </details>}
                <p className="my-2 break-words font-medium">终稿 · {snapshot.final.title}</p>
                {snapshot.final.changes.before_length != null && <p>
                  第 {snapshot.final.generation} 轮 · 正文 {snapshot.final.changes.before_length} → {snapshot.final.changes.after_length} 字
                  {snapshot.final.changes.title_changed && ' · 已改标题'}
                  <br />新增 {snapshot.final.changes.added_lines} 行 · 移除 {snapshot.final.changes.removed_lines} 行
                </p>}
                <p>{snapshot.final.signals.join(' · ')}</p>
                <div className="mt-2 max-h-44 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-white p-3 [overflow-wrap:anywhere]">{snapshot.final.body}</div>
              </details>}
              {snapshot.has_draft && memoryId ? <>
                <label className="flex items-center gap-2">
                  <input type="checkbox" checked={learn} onChange={e => setLearn(e.target.checked)}
                    className="accent-[#016a71]" /> 从这篇终稿学习我的表达
                </label>
                <p className="text-xs text-[#72706b]">仅计入当前浏览器的同一 IP 和文体。取消勾选后本篇不参与学习。</p>
              </> : <p>缺少原始初稿或浏览器存储不可用，本次仅留存终稿。</p>}
            </>}
          </div>
        )}

        {/* Self rating */}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <SectionLabel>效果自评</SectionLabel>
            {selfRating && (
              <button
                type="button"
                onClick={() => setSelfRating(null)}
                className="text-[12px] font-normal text-[#92918b] transition-colors hover:text-[#27251e]"
              >
                清除自评
              </button>
            )}
          </div>
          <div className="grid grid-cols-3 gap-2">
            {RATING_OPTIONS.map((item) => {
              const Icon = item.icon;
              const isSelected = selfRating === item.value;
              const isPoorSelected = isSelected && item.value === 'poor';
              return (
                <button
                  key={item.value}
                  type="button"
                  onClick={() => setSelfRating(item.value)}
                  className={`flex items-center justify-center gap-1.5 rounded-full border px-3 py-2 text-[13px] font-medium transition-colors ${
                    isPoorSelected
                      ? 'border-[#dec7ba] bg-[#f7f0eb] text-[#9a3412]'
                      : isSelected
                        ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                        : 'border-[#d1d1cd] bg-transparent text-[#27251e] hover:bg-[#f2efe9]'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  {item.label}
                </button>
              );
            })}
          </div>
          <p className="text-[12px] font-normal text-[#92918b]">
            评为「好」的稿件可一键送回模板库提炼结构；多次「差」可在周复盘里去停用该模板。
          </p>
        </div>

        {/* One-line review note */}
        <div className="space-y-1.5">
          <label
            htmlFor="review-note-input"
            className="flex items-center gap-1.5 text-[12px] font-normal text-[#72706b]"
          >
            <MessageSquareText className="h-3.5 w-3.5 text-[#72706b]" />
            一句复盘备注
          </label>
          <textarea
            id="review-note-input"
            rows={3}
            value={reviewNote}
            onChange={(e) => setReviewNote(e.target.value)}
            placeholder="例如：反差数字开头完读率明显拉高，但第三段案例偏长，下次控制在 200 字内..."
            className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3.5 py-2.5 text-[14px] font-normal leading-[1.5] text-[#27251e] placeholder:text-[#92918b] transition-colors focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
          />
        </div>

        {validationError && (
          <div className="rounded-[12px] border border-[#dec7ba] bg-[#f7f0eb] px-3.5 py-2.5 text-[13px] font-normal text-[#9a3412]">
            {validationError}
          </div>
        )}
      </form>
    </Modal>
  );
}
