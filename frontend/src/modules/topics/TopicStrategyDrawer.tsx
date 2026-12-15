import { useEffect, useState, type KeyboardEvent } from 'react';
import { Plus, RefreshCw, RotateCcw, SlidersHorizontal, X } from 'lucide-react';
import { Badge, Button, NoticeBanner, PillChip } from '@/shared/components/ui';
import type {
  TopicScreeningStrategy,
  TopicScreeningWeights,
  TopicStrategyPreset,
  TopicStrategyState,
} from '@/shared/types';
import {
  DEFAULT_TOPIC_SCREENING_STRATEGY,
  DEFAULT_TOPIC_STRATEGY_PRESETS,
} from './api';
import { formatShortDateTime, getPresetDisplayLabel } from './utils';

export type StrategySavingMode = 'save' | 'save_and_rerun' | 'reset' | null;

export interface TopicStrategyDrawerProps {
  open: boolean;
  strategyState: TopicStrategyState | null;
  loading?: boolean;
  savingMode: StrategySavingMode;
  onClose: () => void;
  onSave: (patch: Partial<TopicScreeningStrategy>, rerun: boolean) => Promise<void>;
  onResetBalanced: () => Promise<void>;
}

const WINDOW_HOUR_OPTIONS = [6, 12, 24] as const;

const WEIGHT_DIMENSIONS: Array<{
  key: keyof TopicScreeningWeights;
  label: string;
  barColor: string;
}> = [
  { key: 'heat', label: '热度', barColor: '#27251e' },
  { key: 'timeliness', label: '时效', barColor: '#016a71' },
  { key: 'relevance', label: '契合', barColor: '#5c5a54' },
  { key: 'depth', label: '扎实', barColor: '#8a8882' },
  { key: 'novelty', label: '新颖', barColor: '#4b8386' },
  { key: 'track_record', label: '历史', barColor: '#c5c3bd' },
];

function parseKeywordInput(raw: string): string[] {
  return raw
    .split(/[,，、;\n]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function mergeKeywords(existing: string[], additions: string[]): string[] {
  const seen = new Set(existing.map((item) => item.toLowerCase()));
  const next = [...existing];
  for (const term of additions) {
    const cleaned = term.trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    next.push(cleaned);
  }
  return next;
}

function computeBarWidthPercent(value: number, total: number): number {
  if (total <= 0 || value <= 0) return 0;
  return Math.max(8, Math.min(100, Math.round((value / total) * 100)));
}

export function TopicStrategyDrawer({
  open,
  strategyState,
  loading = false,
  savingMode,
  onClose,
  onSave,
  onResetBalanced,
}: TopicStrategyDrawerProps) {
  const presets: TopicStrategyPreset[] =
    strategyState && strategyState.presets.length > 0
      ? strategyState.presets
      : DEFAULT_TOPIC_STRATEGY_PRESETS;

  const [preset, setPreset] = useState<string>(DEFAULT_TOPIC_SCREENING_STRATEGY.preset);
  const [windowHours, setWindowHours] = useState<number>(
    DEFAULT_TOPIC_SCREENING_STRATEGY.window_hours,
  );
  const [maxDailyTopics, setMaxDailyTopics] = useState<number>(
    DEFAULT_TOPIC_SCREENING_STRATEGY.max_daily_topics,
  );
  const [perSourceCap, setPerSourceCap] = useState<number>(
    DEFAULT_TOPIC_SCREENING_STRATEGY.per_source_cap,
  );
  const [focusKeywords, setFocusKeywords] = useState<string[]>([]);
  const [focusInput, setFocusInput] = useState('');
  const [muteKeywords, setMuteKeywords] = useState<string[]>([]);
  const [muteInput, setMuteInput] = useState('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const isBusy = savingMode !== null;

  useEffect(() => {
    if (!open) return;
    const current = strategyState?.strategy ?? DEFAULT_TOPIC_SCREENING_STRATEGY;
    setPreset(current.preset || 'balanced');
    setWindowHours(current.window_hours);
    setMaxDailyTopics(Math.max(3, Math.min(8, current.max_daily_topics)));
    setPerSourceCap(Math.max(3, Math.min(15, current.per_source_cap)));
    setFocusKeywords([...current.focus_keywords]);
    setFocusInput('');
    setMuteKeywords([...current.mute_keywords]);
    setMuteInput('');
    setErrorMsg(null);
  }, [open, strategyState]);

  useEffect(() => {
    if (!open) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const handleKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape' && !isBusy) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [open, isBusy, onClose]);

  if (!open) return null;

  const commitFocusInput = () => {
    const parsed = parseKeywordInput(focusInput);
    if (parsed.length > 0) {
      setFocusKeywords((prev) => mergeKeywords(prev, parsed));
    }
    setFocusInput('');
  };

  const commitMuteInput = () => {
    const parsed = parseKeywordInput(muteInput);
    if (parsed.length > 0) {
      setMuteKeywords((prev) => mergeKeywords(prev, parsed));
    }
    setMuteInput('');
  };

  const handleKeywordKeyDown = (
    event: KeyboardEvent<HTMLInputElement>,
    kind: 'focus' | 'mute',
  ) => {
    const value = kind === 'focus' ? focusInput : muteInput;
    if (
      (event.key === 'Enter' || event.key === ',' || event.key === '，') &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault();
      if (kind === 'focus') {
        commitFocusInput();
      } else {
        commitMuteInput();
      }
      return;
    }
    if (event.key === 'Backspace' && value === '') {
      if (kind === 'focus') {
        setFocusKeywords((prev) => prev.slice(0, -1));
      } else {
        setMuteKeywords((prev) => prev.slice(0, -1));
      }
    }
  };

  const handleSubmit = async (rerun: boolean) => {
    setErrorMsg(null);
    const finalFocus = mergeKeywords(focusKeywords, parseKeywordInput(focusInput));
    const finalMute = mergeKeywords(muteKeywords, parseKeywordInput(muteInput));
    setFocusKeywords(finalFocus);
    setFocusInput('');
    setMuteKeywords(finalMute);
    setMuteInput('');

    const matchedPreset = presets.find((item) => item.id === preset);
    const patch: Partial<TopicScreeningStrategy> = {
      preset,
      window_hours: windowHours,
      max_daily_topics: maxDailyTopics,
      per_source_cap: perSourceCap,
      focus_keywords: finalFocus,
      mute_keywords: finalMute,
      ...(matchedPreset ? { weights: { ...matchedPreset.weights } } : {}),
    };

    try {
      await onSave(patch, rerun);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '保存选题策略失败，请稍后重试');
    }
  };

  const handleReset = async () => {
    setErrorMsg(null);
    try {
      await onResetBalanced();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '恢复默认策略失败，请稍后重试');
    }
  };

  const feedbackProfile = strategyState?.feedback_profile ?? {
    positive_terms: [],
    negative_terms: [],
    starred_count: 0,
    ignored_count: 0,
  };
  const lastRun = strategyState?.last_run ?? null;
  const focusLowerSet = new Set(focusKeywords.map((item) => item.toLowerCase()));
  const muteLowerSet = new Set(muteKeywords.map((item) => item.toLowerCase()));
  const isCustomWindow = !WINDOW_HOUR_OPTIONS.includes(
    windowHours as (typeof WINDOW_HOUR_OPTIONS)[number],
  );

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-labelledby="cf-strategy-drawer-title"
    >
      {/* 背景遮罩 */}
      <div
        className="fixed inset-0 bg-[#27251e]/25 transition-opacity"
        onClick={() => {
          if (!isBusy) onClose();
        }}
        aria-hidden="true"
      />

      {/* 右侧羊皮纸抽屉面板 */}
      <div className="relative z-10 flex h-full w-full max-w-[600px] flex-col border-l border-[#d1d1cd] bg-[#faf8f5] shadow-subtle">
        {/* 顶部栏 */}
        <div className="flex items-start justify-between gap-4 border-b border-[#e5e3de] px-6 py-4">
          <div className="min-w-0 space-y-1">
            <div className="flex items-center gap-2">
              <SlidersHorizontal
                className="h-4 w-4 shrink-0 text-[#72706b]"
                aria-hidden="true"
              />
              <h2
                id="cf-strategy-drawer-title"
                className="text-[16px] font-medium leading-[1.4] text-[#27251e]"
              >
                选题策略与筛选漏斗
              </h2>
            </div>
            <p className="text-[12px] font-normal leading-[1.45] text-[#72706b]">
              调节六维评分预设、时间窗与降噪规则，并查看最近一次 4 阶段科学筛选明细。
            </p>
          </div>
          <button
            type="button"
            disabled={isBusy}
            onClick={onClose}
            aria-label="关闭策略抽屉"
            className="rounded-[6px] p-1.5 text-[#72706b] transition-colors hover:bg-[#f2efe9] hover:text-[#27251e] disabled:opacity-50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* 主内容区 */}
        <div className="flex-1 space-y-6 overflow-y-auto px-6 py-5">
          {errorMsg ? (
            <NoticeBanner variant="error" onDismiss={() => setErrorMsg(null)}>
              {errorMsg}
            </NoticeBanner>
          ) : null}

          {loading && !strategyState ? (
            <div className="rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] px-4 py-10 text-center text-[13px] text-[#72706b]">
              正在读取当前筛选策略与漏斗记录…
            </div>
          ) : (
            <>
              {/* 1. 策略预设切换 */}
              <section className="space-y-3">
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className="text-[13px] font-medium text-[#27251e]">
                    策略预设切换
                  </h3>
                  <span className="text-[11px] text-[#92918b]">
                    六维权重自动归一
                  </span>
                </div>

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  {presets.map((item) => {
                    const active = preset === item.id;
                    const maxWeight = Math.max(
                      ...WEIGHT_DIMENSIONS.map((d) => item.weights[d.key] ?? 0),
                    );
                    return (
                      <button
                        key={item.id}
                        type="button"
                        disabled={isBusy}
                        onClick={() => setPreset(item.id)}
                        className={`flex flex-col justify-between gap-2.5 rounded-[14px] border p-3.5 text-left transition-colors disabled:opacity-60 ${
                          active
                            ? 'border-[#016a71] bg-[#fdfbfa] ring-1 ring-[#016a71]/25'
                            : 'border-[#e5e3de] bg-[#fdfbfa] hover:border-[#d1d1cd] hover:bg-[#f2efe9]/50'
                        }`}
                      >
                        <div className="space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-[14px] font-medium text-[#27251e]">
                              {item.label}
                            </span>
                            {active ? <Badge variant="teal">当前预设</Badge> : null}
                          </div>
                          <p className="text-[12px] font-normal leading-[1.45] text-[#72706b]">
                            {item.description}
                          </p>
                        </div>

                        <div className="space-y-2 pt-1">
                          {/* 六维权重分布堆叠条 */}
                          <div className="flex h-2 w-full overflow-hidden rounded-full bg-[#e5e3de]">
                            {WEIGHT_DIMENSIONS.map((dim) => {
                              const pct = Math.round((item.weights[dim.key] ?? 0) * 100);
                              return (
                                <div
                                  key={dim.key}
                                  title={`${dim.label} ${pct}%`}
                                  style={{
                                    width: `${pct}%`,
                                    backgroundColor: dim.barColor,
                                  }}
                                  className="h-full transition-all duration-200"
                                />
                              );
                            })}
                          </div>

                          <div className="grid grid-cols-3 gap-x-2 gap-y-1 text-[11px] tabular-nums">
                            {WEIGHT_DIMENSIONS.map((dim) => {
                              const rawWeight = item.weights[dim.key] ?? 0;
                              const pct = Math.round(rawWeight * 100);
                              const isLead = rawWeight >= maxWeight && maxWeight > 0;
                              return (
                                <span
                                  key={dim.key}
                                  className={`inline-flex items-center gap-1 ${
                                    isLead
                                      ? 'font-medium text-[#27251e]'
                                      : 'font-normal text-[#72706b]'
                                  }`}
                                >
                                  <span
                                    className="h-1.5 w-1.5 shrink-0 rounded-full"
                                    style={{ backgroundColor: dim.barColor }}
                                    aria-hidden="true"
                                  />
                                  <span>{dim.label}</span>
                                  <span>{pct}%</span>
                                </span>
                              );
                            })}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </section>

              {/* 2. 科学筛选阈值 */}
              <section className="space-y-3">
                <h3 className="text-[13px] font-medium text-[#27251e]">
                  科学筛选阈值
                </h3>

                <div className="space-y-4 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-4">
                  {/* 回溯窗口 */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[12px] font-medium text-[#27251e]">
                        素材回溯窗口
                      </span>
                      <span className="text-[11px] tabular-nums text-[#92918b]">
                        {isCustomWindow
                          ? `仅使用今天入库的素材`
                          : `仅纳入今天近 ${windowHours} 小时的素材`}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {WINDOW_HOUR_OPTIONS.map((hours) => (
                        <PillChip
                          key={hours}
                          active={windowHours === hours}
                          disabled={isBusy}
                          onClick={() => setWindowHours(hours)}
                          className="px-3 py-1 text-[12px]"
                        >
                          {hours === 24 ? "今日全部" : hours + " 小时"}
                        </PillChip>
                      ))}
                    </div>
                  </div>

                  {/* 每日上限 & 单源防刷屏上限 */}
                  <div className="grid grid-cols-1 gap-4 border-t border-[#e5e3de] pt-4 sm:grid-cols-2">
                    <div className="space-y-2">
                      <div className="flex items-center justify-between text-[12px]">
                        <label
                          htmlFor="cf-max-daily-topics"
                          className="font-medium text-[#27251e]"
                        >
                          每日精选上限
                        </label>
                        <span className="font-medium tabular-nums text-[#27251e]">
                          {maxDailyTopics} 条
                        </span>
                      </div>
                      <input
                        id="cf-max-daily-topics"
                        type="range"
                        min={3}
                        max={8}
                        step={1}
                        disabled={isBusy}
                        value={maxDailyTopics}
                        onChange={(e) => setMaxDailyTopics(Number(e.target.value))}
                        className="w-full cursor-pointer accent-[#016a71] disabled:cursor-not-allowed"
                      />
                      <div className="flex justify-between text-[11px] tabular-nums text-[#92918b]">
                        <span>3 条（极致精简）</span>
                        <span>8 条（广覆盖）</span>
                      </div>
                    </div>

                    <div className="space-y-2">
                      <div className="flex items-center justify-between text-[12px]">
                        <label
                          htmlFor="cf-per-source-cap"
                          className="font-medium text-[#27251e]"
                        >
                          单源防刷屏上限
                        </label>
                        <span className="font-medium tabular-nums text-[#27251e]">
                          {perSourceCap} 条 / 源
                        </span>
                      </div>
                      <input
                        id="cf-per-source-cap"
                        type="range"
                        min={3}
                        max={15}
                        step={1}
                        disabled={isBusy}
                        value={perSourceCap}
                        onChange={(e) => setPerSourceCap(Number(e.target.value))}
                        className="w-full cursor-pointer accent-[#016a71] disabled:cursor-not-allowed"
                      />
                      <div className="flex justify-between text-[11px] tabular-nums text-[#92918b]">
                        <span>3 条（强均衡）</span>
                        <span>15 条（宽松）</span>
                      </div>
                    </div>
                  </div>

                  {/* 重点关注词 */}
                  <div className="space-y-1.5 border-t border-[#e5e3de] pt-4">
                    <div className="flex items-center justify-between gap-2">
                      <label
                        htmlFor="cf-focus-keywords-input"
                        className="text-[12px] font-medium text-[#27251e]"
                      >
                        重点关注词
                      </label>
                      <span className="text-[11px] text-[#92918b]">
                        回车或逗号添加，留空沿用订阅源默认词
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 rounded-[12px] border border-[#d1d1cd] bg-[#faf8f5] px-2.5 py-2 focus-within:border-[#016a71]">
                      {focusKeywords.map((kw) => (
                        <span
                          key={kw}
                          className="inline-flex items-center gap-1 rounded-full border border-[#d1d1cd] bg-[#f4f1ea] px-2.5 py-0.5 text-[12px] font-normal text-[#27251e]"
                        >
                          <span>{kw}</span>
                          <button
                            type="button"
                            disabled={isBusy}
                            aria-label={`移除重点关注词 ${kw}`}
                            onClick={() =>
                              setFocusKeywords((prev) =>
                                prev.filter((item) => item !== kw),
                              )
                            }
                            className="rounded-full p-0.5 text-[#72706b] hover:bg-[#e5e3de] hover:text-[#27251e]"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </span>
                      ))}
                      <input
                        id="cf-focus-keywords-input"
                        type="text"
                        disabled={isBusy}
                        value={focusInput}
                        onChange={(e) => setFocusInput(e.target.value)}
                        onKeyDown={(e) => handleKeywordKeyDown(e, 'focus')}
                        onBlur={commitFocusInput}
                        placeholder={
                          focusKeywords.length === 0
                            ? '例如：Agent、MCP、工作流、开源…'
                            : '继续添加…'
                        }
                        className="min-w-[120px] flex-1 bg-transparent py-0.5 text-[13px] text-[#27251e] placeholder:text-[#92918b] focus:outline-none"
                      />
                    </div>
                  </div>

                  {/* 屏蔽降噪词 */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <label
                        htmlFor="cf-mute-keywords-input"
                        className="text-[12px] font-medium text-[#27251e]"
                      >
                        屏蔽降噪词
                      </label>
                      <span className="text-[11px] text-[#92918b]">
                        命中素材将在初筛阶段直接过滤
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5 rounded-[12px] border border-[#d1d1cd] bg-[#faf8f5] px-2.5 py-2 focus-within:border-[#016a71]">
                      {muteKeywords.map((kw) => (
                        <span
                          key={kw}
                          className="inline-flex items-center gap-1 rounded-full border border-[#e5e3de] bg-[#f4f1ea] px-2.5 py-0.5 text-[12px] font-normal text-[#72706b]"
                        >
                          <span>{kw}</span>
                          <button
                            type="button"
                            disabled={isBusy}
                            aria-label={`移除屏蔽降噪词 ${kw}`}
                            onClick={() =>
                              setMuteKeywords((prev) =>
                                prev.filter((item) => item !== kw),
                              )
                            }
                            className="rounded-full p-0.5 text-[#72706b] hover:bg-[#e5e3de] hover:text-[#27251e]"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </span>
                      ))}
                      <input
                        id="cf-mute-keywords-input"
                        type="text"
                        disabled={isBusy}
                        value={muteInput}
                        onChange={(e) => setMuteInput(e.target.value)}
                        onKeyDown={(e) => handleKeywordKeyDown(e, 'mute')}
                        onBlur={commitMuteInput}
                        placeholder={
                          muteKeywords.length === 0
                            ? '例如：招聘、广告、抽奖、活动预告…'
                            : '继续添加…'
                        }
                        className="min-w-[120px] flex-1 bg-transparent py-0.5 text-[13px] text-[#27251e] placeholder:text-[#92918b] focus:outline-none"
                      />
                    </div>
                  </div>
                </div>
              </section>

              {/* 3. 隐式偏好画像 */}
              <section className="space-y-3">
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className="text-[13px] font-medium text-[#27251e]">
                    隐式偏好画像
                  </h3>
                  <span className="text-[11px] tabular-nums text-[#92918b]">
                    基于历史 {feedbackProfile.starred_count} 次标星 ·{' '}
                    {feedbackProfile.ignored_count} 次忽略自动提炼
                  </span>
                </div>

                <div className="space-y-3 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-4">
                  <div className="space-y-1.5">
                    <div className="text-[12px] font-normal text-[#72706b]">
                      高频偏好词（点击可一键加入重点关注）
                    </div>
                    {feedbackProfile.positive_terms.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {feedbackProfile.positive_terms.map((term) => {
                          const alreadyAdded = focusLowerSet.has(term.toLowerCase());
                          return (
                            <button
                              key={term}
                              type="button"
                              disabled={isBusy || alreadyAdded}
                              onClick={() =>
                                setFocusKeywords((prev) => mergeKeywords(prev, [term]))
                              }
                              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[12px] font-normal transition-colors ${
                                alreadyAdded
                                  ? 'border-[#e5e3de] bg-[#f4f1ea]/60 text-[#92918b]'
                                  : 'border-[#d1d1cd] bg-[#f4f1ea] text-[#27251e] hover:border-[#27251e] hover:bg-[#f2efe9]'
                              }`}
                            >
                              {!alreadyAdded ? (
                                <Plus className="h-3 w-3 text-[#72706b]" />
                              ) : null}
                              <span>{term}</span>
                              {alreadyAdded ? (
                                <span className="text-[10px]">已关注</span>
                              ) : null}
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="text-[12px] text-[#92918b]">
                        当你对心仪选题点击「标星」后，系统会自动汇总高频主题特征并温和加分。
                      </p>
                    )}
                  </div>

                  <div className="space-y-1.5 border-t border-[#e5e3de] pt-3">
                    <div className="text-[12px] font-normal text-[#72706b]">
                      屏蔽降噪参考（点击可一键加入屏蔽词）
                    </div>
                    {feedbackProfile.negative_terms.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {feedbackProfile.negative_terms.map((term) => {
                          const alreadyMuted = muteLowerSet.has(term.toLowerCase());
                          return (
                            <button
                              key={term}
                              type="button"
                              disabled={isBusy || alreadyMuted}
                              onClick={() =>
                                setMuteKeywords((prev) => mergeKeywords(prev, [term]))
                              }
                              className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[12px] font-normal transition-colors ${
                                alreadyMuted
                                  ? 'border-[#e5e3de] bg-[#f4f1ea]/60 text-[#92918b]'
                                  : 'border-[#e5e3de] bg-[#faf8f5] text-[#72706b] hover:border-[#d1d1cd] hover:bg-[#f2efe9] hover:text-[#27251e]'
                              }`}
                            >
                              {!alreadyMuted ? (
                                <Plus className="h-3 w-3 text-[#92918b]" />
                              ) : null}
                              <span>{term}</span>
                              {alreadyMuted ? (
                                <span className="text-[10px]">已屏蔽</span>
                              ) : null}
                            </button>
                          );
                        })}
                      </div>
                    ) : (
                      <p className="text-[12px] text-[#92918b]">
                        暂无足够忽略样本，当你跳过不感兴趣选题后将自动提炼参考词。
                      </p>
                    )}
                  </div>
                </div>
              </section>

              {/* 4. 最近一次 4 阶段漏斗报告 */}
              <section className="space-y-3">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-[13px] font-medium text-[#27251e]">
                    最近一次 4 阶段漏斗报告
                  </h3>
                  {lastRun ? (
                    <span className="text-[11px] tabular-nums text-[#92918b]">
                      {formatShortDateTime(lastRun.ran_at)} ·{' '}
                      {getPresetDisplayLabel(lastRun.preset, presets)}
                    </span>
                  ) : null}
                </div>

                <div className="rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-4">
                  {lastRun ? (
                    <div className="space-y-3.5">
                      {/* 顶部紧凑概览链 */}
                      <div className="flex flex-wrap items-center gap-1.5 rounded-[10px] border border-[#e5e3de] bg-[#f4f1ea]/80 px-3 py-2 text-[11px] tabular-nums text-[#72706b]">
                        <span>
                          扫描{' '}
                          <span className="font-medium text-[#27251e]">
                            {lastRun.scanned}
                          </span>
                        </span>
                        <span className="text-[#92918b]">→</span>
                        <span>
                          窗口内{' '}
                          <span className="font-medium text-[#27251e]">
                            {lastRun.in_window}
                          </span>
                        </span>
                        <span className="text-[#92918b]">→</span>
                        <span>
                          入围精筛{' '}
                          <span className="font-medium text-[#27251e]">
                            {lastRun.kept_for_clustering}
                          </span>
                        </span>
                        <span className="text-[#92918b]">→</span>
                        <span>
                          预聚类{' '}
                          <span className="font-medium text-[#27251e]">
                            {lastRun.pregroups_count}
                          </span>
                        </span>
                        <span className="text-[#92918b]">→</span>
                        <span>
                          AI 聚合{' '}
                          <span className="font-medium text-[#27251e]">
                            {lastRun.llm_clusters}
                          </span>
                        </span>
                        <span className="text-[#92918b]">→</span>
                        <span>
                          精选出题{' '}
                          <span className="font-medium text-[#27251e]">
                            {lastRun.created_topics}
                          </span>{' '}
                          条
                        </span>
                      </div>

                      {lastRun.used_fallback_window ? (
                        <p className="text-[11px] text-[#72706b]">
                          说明：设定回溯窗口内素材偏少，本次已自动启用兜底时间窗补齐最新素材。
                        </p>
                      ) : null}

                      {/* 4 阶段横向阶梯条 */}
                      <div className="space-y-3">
                        {/* Stage 1 */}
                        <div className="space-y-1">
                          <div className="flex items-baseline justify-between gap-2 text-[12px]">
                            <span className="font-medium text-[#27251e]">
                              阶段 1 · 时间窗截取
                            </span>
                            <span className="tabular-nums text-[#72706b]">
                              扫描 {lastRun.scanned} 条 → 窗口内{' '}
                              <span className="font-medium text-[#27251e]">
                                {lastRun.in_window}
                              </span>{' '}
                              条
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-[#e5e3de]">
                            <div
                              className="h-full rounded-full bg-[#27251e] transition-all duration-300"
                              style={{
                                width: `${computeBarWidthPercent(
                                  lastRun.in_window,
                                  Math.max(lastRun.scanned, 1),
                                )}%`,
                              }}
                            />
                          </div>
                        </div>

                        {/* Stage 2 */}
                        <div className="space-y-1.5">
                          <div className="flex items-baseline justify-between gap-2 text-[12px]">
                            <span className="font-medium text-[#27251e]">
                              阶段 2 · 规则清洗与单源限流
                            </span>
                            <span className="tabular-nums text-[#72706b]">
                              入围精筛{' '}
                              <span className="font-medium text-[#27251e]">
                                {lastRun.kept_for_clustering}
                              </span>{' '}
                              条
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-[#e5e3de]">
                            <div
                              className="h-full rounded-full bg-[#5c5a54] transition-all duration-300"
                              style={{
                                width: `${computeBarWidthPercent(
                                  lastRun.kept_for_clustering,
                                  Math.max(lastRun.scanned, 1),
                                )}%`,
                              }}
                            />
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 text-[11px] tabular-nums text-[#72706b]">
                            <span className="rounded-full border border-[#e5e3de] bg-[#faf8f5] px-2 py-0.5">
                              低质 -{lastRun.filtered_low_quality}
                            </span>
                            <span className="rounded-full border border-[#e5e3de] bg-[#faf8f5] px-2 py-0.5">
                              降噪词 -{lastRun.filtered_muted}
                            </span>
                            <span className="rounded-full border border-[#e5e3de] bg-[#faf8f5] px-2 py-0.5">
                              重复 -{lastRun.filtered_duplicate}
                            </span>
                            <span className="rounded-full border border-[#e5e3de] bg-[#faf8f5] px-2 py-0.5">
                              单源限流 -{lastRun.filtered_source_cap}
                            </span>
                          </div>
                        </div>

                        {/* Stage 3 */}
                        <div className="space-y-1">
                          <div className="flex items-baseline justify-between gap-2 text-[12px]">
                            <span className="font-medium text-[#27251e]">
                              阶段 3 · 语义预聚类与 AI 聚合
                            </span>
                            <span className="tabular-nums text-[#72706b]">
                              预聚类 {lastRun.pregroups_count} 组 → AI 聚合{' '}
                              <span className="font-medium text-[#27251e]">
                                {lastRun.llm_clusters}
                              </span>{' '}
                              簇
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-[#e5e3de]">
                            <div
                              className="h-full rounded-full bg-[#4b8386] transition-all duration-300"
                              style={{
                                width: `${computeBarWidthPercent(
                                  lastRun.llm_clusters,
                                  Math.max(lastRun.scanned, 1),
                                )}%`,
                              }}
                            />
                          </div>
                        </div>

                        {/* Stage 4 */}
                        <div className="space-y-1">
                          <div className="flex items-baseline justify-between gap-2 text-[12px]">
                            <span className="font-medium text-[#27251e]">
                              阶段 4 · 新颖度去重与精选出题
                            </span>
                            <span className="tabular-nums text-[#72706b]">
                              当日去重 -{lastRun.deduped_against_today} 条 → 精选{' '}
                              <span className="font-medium text-[#27251e]">
                                {lastRun.created_topics}
                              </span>{' '}
                              条
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-[#e5e3de]">
                            <div
                              className="h-full rounded-full bg-[#016a71] transition-all duration-300"
                              style={{
                                width: `${computeBarWidthPercent(
                                  lastRun.created_topics,
                                  Math.max(lastRun.scanned, 1),
                                )}%`,
                              }}
                            />
                          </div>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <p className="py-3 text-center text-[12px] leading-[1.5] text-[#92918b]">
                      尚未记录科学筛选漏斗数据。点击下方「保存并立即重筛」或首页「同步并更新选题」后将在此展示完整过程。
                    </p>
                  )}
                </div>
              </section>
            </>
          )}
        </div>

        {/* 底部操作栏 */}
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-[#e5e3de] bg-[#f4f1ea]/80 px-6 py-3.5">
          <Button
            size="sm"
            variant="ghost"
            icon={<RotateCcw className="h-3.5 w-3.5" />}
            loading={savingMode === 'reset'}
            disabled={isBusy}
            onClick={() => void handleReset()}
          >
            恢复均衡默认
          </Button>

          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              loading={savingMode === 'save'}
              disabled={isBusy}
              onClick={() => void handleSubmit(false)}
            >
              仅保存设置
            </Button>
            <Button
              size="sm"
              variant="primary"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              loading={savingMode === 'save_and_rerun'}
              disabled={isBusy}
              onClick={() => void handleSubmit(true)}
            >
              保存并立即重筛
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
