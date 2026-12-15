import { useEffect, useState, type FormEvent } from 'react';
import {
  CheckCircle2,
  ExternalLink,
  PlugZap,
  Sparkles,
  Wand2,
} from 'lucide-react';
import { Badge, Button, Modal, NoticeBanner } from '@/shared/components/ui';
import type { Source, SourcePayload, SourceType } from '@/shared/types';
import { testRssFeed } from './api';
import type { RecommendedFeedPreset, TestFeedResult } from './types';
import {
  formatShortDateTime,
  formatTagsInput,
  parseTagsInput,
  RECOMMENDED_RSS_PRESETS,
} from './utils';

interface SourceFormModalProps {
  open: boolean;
  initialSource: Source | null;
  submitting: boolean;
  onClose: () => void;
  onSubmit: (payload: SourcePayload) => Promise<void>;
}

const INTERVAL_PRESETS = [
  { value: 60, label: '每 1 小时' },
  { value: 180, label: '每 3 小时（推荐）' },
  { value: 240, label: '每 4 小时' },
  { value: 360, label: '每 6 小时' },
  { value: 720, label: '每 12 小时' },
  { value: 1440, label: '每日 1 次' },
];

const INPUT_CLASS =
  'w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[14px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none';

export function SourceFormModal({
  open,
  initialSource,
  submitting,
  onClose,
  onSubmit,
}: SourceFormModalProps) {
  const [name, setName] = useState('');
  const [sourceType, setSourceType] = useState<SourceType>('rss');
  const [url, setUrl] = useState('');
  const [intervalMinutes, setIntervalMinutes] = useState(180);
  const [tagsRaw, setTagsRaw] = useState('');
  const [ipTopic, setIpTopic] = useState('AI 提效实战派');
  const [weight, setWeight] = useState(8);
  const [isActive, setIsActive] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [testingFeed, setTestingFeed] = useState(false);
  const [feedTestResult, setFeedTestResult] = useState<TestFeedResult | null>(null);

  useEffect(() => {
    if (!open) return;
    setErrorMsg(null);
    setFeedTestResult(null);
    setTestingFeed(false);
    if (initialSource) {
      setName(initialSource.name);
      setSourceType(initialSource.source_type);
      setUrl(initialSource.url);
      setIntervalMinutes(initialSource.fetch_interval_minutes);
      setTagsRaw(formatTagsInput(initialSource.tags));
      setIpTopic(initialSource.ip_topic);
      setWeight(initialSource.weight);
      setIsActive(initialSource.is_active);
    } else {
      setName('');
      setSourceType('rss');
      setUrl('');
      setIntervalMinutes(180);
      setTagsRaw('AI工具, 行业观察');
      setIpTopic('AI 提效实战派');
      setWeight(8);
      setIsActive(true);
    }
  }, [open, initialSource]);

  const handleApplyPreset = (preset: RecommendedFeedPreset) => {
    setSourceType('rss');
    setName(preset.name);
    setUrl(preset.url);
    setTagsRaw(formatTagsInput(preset.tags));
    setIpTopic(preset.ip_topic);
    setWeight(preset.weight);
    setIntervalMinutes(preset.fetch_interval_minutes);
    setFeedTestResult(null);
    setErrorMsg(null);
  };

  const handleTestFeed = async () => {
    setErrorMsg(null);
    if (!url.trim()) {
      setErrorMsg('请先填写 RSS / Atom 订阅地址，再测试连通性');
      return;
    }
    setTestingFeed(true);
    try {
      const res = await testRssFeed(url.trim());
      setFeedTestResult(res.data);
    } catch (err) {
      setFeedTestResult({
        reachable: false,
        feed_title: '',
        feed_format: 'unknown',
        item_count: 0,
        sample_items: [],
        error: err instanceof Error ? err.message : '测试连通性失败，请稍后重试',
      });
    } finally {
      setTestingFeed(false);
    }
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);

    if (!name.trim()) {
      setErrorMsg('请输入订阅源名称');
      return;
    }
    if (sourceType === 'rss' && !url.trim()) {
      setErrorMsg('RSS 订阅源需要填写有效的 Feed URL');
      return;
    }
    if (!ipTopic.trim()) {
      setErrorMsg('请填写所属 IP / 主题定位');
      return;
    }

    const payload: SourcePayload = {
      name: name.trim(),
      source_type: sourceType,
      url: url.trim(),
      fetch_interval_minutes: sourceType === 'manual' ? 1440 : Math.max(15, intervalMinutes),
      tags: parseTagsInput(tagsRaw),
      ip_topic: ipTopic.trim(),
      weight: Math.min(10, Math.max(1, weight)),
      is_active: isActive,
    };

    try {
      await onSubmit(payload);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '保存订阅源失败，请稍后重试');
    }
  };

  const formId = 'cf-source-form';

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="xl"
      title={initialSource ? '编辑订阅源' : '新增订阅源'}
      description="配置 RSS 自动抓取源或人工补料通道；支持先测试 Feed 连通性并预览最新条目，权重与所属 IP 会参与每日选题排序。"
      footer={
        <>
          <Button variant="outline" onClick={onClose} disabled={submitting}>
            取消
          </Button>
          <Button type="submit" form={formId} loading={submitting}>
            {initialSource ? '保存修改' : '确认创建'}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="space-y-4">
        {errorMsg ? (
          <NoticeBanner variant="error" onDismiss={() => setErrorMsg(null)}>
            {errorMsg}
          </NoticeBanner>
        ) : null}

        {/* 新建模式：已验证高质量 RSS 推荐模板 */}
        {!initialSource ? (
          <div className="space-y-2 rounded-[16px] border border-[#e5e3de] bg-[#f4f1ea] p-3.5">
            <div className="flex items-center gap-1.5 text-[12px] font-medium text-[#27251e]">
              <Sparkles className="h-3.5 w-3.5 text-[#72706b]" />
              常用高质量 AI / 科技 RSS 推荐模板（点击一键填入）
            </div>
            <div className="flex flex-wrap gap-2">
              {RECOMMENDED_RSS_PRESETS.map((preset) => (
                <button
                  key={preset.url}
                  type="button"
                  onClick={() => handleApplyPreset(preset)}
                  title={preset.description}
                  className="inline-flex items-center gap-1.5 rounded-full border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-1 text-[12px] text-[#27251e] transition-colors hover:border-[#016a71] hover:bg-[#f2efe9]"
                >
                  <span>+ {preset.name}</span>
                  <span className="text-[11px] text-[#92918b]">权重 {preset.weight}</span>
                </button>
              ))}
            </div>
          </div>
        ) : null}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              订阅源名称 <span className="text-[#9a3412]">*</span>
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：阮一峰的网络日志"
              className={INPUT_CLASS}
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              信源类型 <span className="text-[#9a3412]">*</span>
            </label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setSourceType('rss')}
                className={`rounded-[12px] border px-3 py-2 text-[12px] transition-colors ${
                  sourceType === 'rss'
                    ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                    : 'border-[#d1d1cd] bg-[#fdfbfa] text-[#72706b] hover:bg-[#f2efe9] hover:text-[#27251e]'
                }`}
              >
                RSS 优先（自动抓取）
              </button>
              <button
                type="button"
                onClick={() => {
                  setSourceType('manual');
                  setFeedTestResult(null);
                }}
                className={`rounded-[12px] border px-3 py-2 text-[12px] transition-colors ${
                  sourceType === 'manual'
                    ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                    : 'border-[#d1d1cd] bg-[#fdfbfa] text-[#72706b] hover:bg-[#f2efe9] hover:text-[#27251e]'
                }`}
              >
                手动录入通道
              </button>
            </div>
          </div>
        </div>

        {/* RSS URL + 测试连通并预览 */}
        <div className="space-y-2.5">
          <label className="block text-[12px] font-medium text-[#27251e]">
            订阅源 URL{' '}
            {sourceType === 'rss' ? <span className="text-[#9a3412]">*</span> : '（可选）'}
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              type="text"
              value={url}
              onChange={(e) => {
                setUrl(e.target.value);
                setFeedTestResult(null);
              }}
              placeholder={
                sourceType === 'rss'
                  ? 'https://example.com/rss.xml'
                  : '可留空，或填写常用资讯入口页链接'
              }
              className={`flex-1 ${INPUT_CLASS}`}
            />
            {sourceType === 'rss' ? (
              <Button
                variant="outline"
                icon={<PlugZap className="h-4 w-4" />}
                loading={testingFeed}
                disabled={!url.trim() || submitting}
                onClick={() => void handleTestFeed()}
              >
                测试连通并预览
              </Button>
            ) : null}
          </div>

          {/* 测试连通与条目预览区 */}
          {feedTestResult ? (
            feedTestResult.reachable ? (
              <div className="space-y-2.5 rounded-[16px] border border-[#d1d1cd] bg-[#f4f1ea] p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2 text-[12px]">
                    <CheckCircle2 className="h-4 w-4 text-[#27251e]" />
                    <span className="font-medium text-[#27251e]">Feed 连通验证通过</span>
                    <Badge variant="teal">
                      {feedTestResult.feed_format === 'atom'
                        ? 'Atom Feed'
                        : feedTestResult.feed_format === 'rss'
                          ? 'RSS 2.0'
                          : feedTestResult.feed_format === 'aihot' ? 'AIHOT 热点榜' : 'XML Feed'}
                    </Badge>
                    <Badge variant="slate">解析到 {feedTestResult.item_count} 条内容</Badge>
                  </div>

                  {feedTestResult.feed_title ? (
                    <Button
                      size="xs"
                      variant="outline"
                      icon={<Wand2 className="h-3 w-3" />}
                      onClick={() => setName(feedTestResult.feed_title)}
                    >
                      采用此源标题：{feedTestResult.feed_title.slice(0, 18)}
                    </Button>
                  ) : null}
                </div>

                {feedTestResult.sample_items.length > 0 ? (
                  <div className="divide-y divide-[#e5e3de] rounded-[12px] border border-[#e5e3de] bg-[#fdfbfa] px-3 py-1">
                    {feedTestResult.sample_items.slice(0, 3).map((item, idx) => (
                      <div key={`${item.url}-${idx}`} className="space-y-0.5 py-2 text-[12px]">
                        <div className="flex items-start justify-between gap-2">
                          <span className="font-medium text-[#27251e]">
                            {idx + 1}. {item.title}
                          </span>
                          <div className="flex shrink-0 items-center gap-2 text-[11px] text-[#92918b]">
                            {item.published_at ? (
                              <span>{formatShortDateTime(item.published_at)}</span>
                            ) : null}
                            {item.url ? (
                              <a
                                href={item.url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-[#72706b] hover:text-[#27251e]"
                                aria-label="打开预览链接"
                              >
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : null}
                          </div>
                        </div>
                        {item.summary ? (
                          <p className="text-[11px] text-[#72706b] line-clamp-1">{item.summary}</p>
                        ) : null}
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : (
              <NoticeBanner variant="error" title="Feed 连通测试未通过">
                {feedTestResult.error ||
                  '目标地址当前无法访问或不是有效的 RSS/Atom XML 格式，请检查链接或改用「手动录入素材」。'}
              </NoticeBanner>
            )
          ) : null}
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              所属 IP / 主题 <span className="text-[#9a3412]">*</span>
            </label>
            <input
              type="text"
              value={ipTopic}
              onChange={(e) => setIpTopic(e.target.value)}
              placeholder="AI 提效实战派"
              className={INPUT_CLASS}
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">抓取频率</label>
            <select
              value={intervalMinutes}
              disabled={sourceType === 'manual'}
              onChange={(e) => setIntervalMinutes(Number(e.target.value))}
              className={`${INPUT_CLASS} disabled:bg-[#f4f1ea] disabled:text-[#92918b]`}
            >
              {INTERVAL_PRESETS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 flex items-center justify-between text-[12px] font-medium text-[#27251e]">
              <span>信源权重（1–10）</span>
              <span className="text-[#27251e]">{weight}</span>
            </label>
            <input
              type="range"
              min={1}
              max={10}
              value={weight}
              onChange={(e) => setWeight(Number(e.target.value))}
              className="mt-2 w-full accent-[#27251e]"
            />
          </div>
        </div>

        <div>
          <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
            标签（逗号或空格分隔）
          </label>
          <input
            type="text"
            value={tagsRaw}
            onChange={(e) => setTagsRaw(e.target.value)}
            placeholder="例如：大模型, Agent, 实测, 工程实战"
            className={INPUT_CLASS}
          />
        </div>

        <label className="flex cursor-pointer items-center justify-between rounded-[12px] border border-[#e5e3de] bg-[#f4f1ea] px-4 py-3">
          <div>
            <p className="text-[14px] font-medium text-[#27251e]">启用状态</p>
            <p className="text-[12px] text-[#72706b]">
              启用后将在定时调度、到期抓取和「全部立即抓取」中自动拉取更新
            </p>
          </div>
          <input
            type="checkbox"
            checked={isActive}
            onChange={(e) => setIsActive(e.target.checked)}
            className="h-4 w-4 accent-[#016a71]"
          />
        </label>
      </form>
    </Modal>
  );
}
