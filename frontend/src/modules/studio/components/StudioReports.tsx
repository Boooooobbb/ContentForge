import { useEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, Images, ListFilter, LoaderCircle, RefreshCw, Sparkles, X } from 'lucide-react';
import { apiRequest } from '@/shared/api';
import { dedupeInFlight, getCached, invalidateCache, setCached } from '@/shared/cache';
import { ZoomImage } from '@/shared/components/ZoomImage';
import { cachedStory, loadStory, ReportList, reportsBySource, SelectReports, type ImagePick, type Story } from '@/shared/StoryDialog';
import type { Material, TopicBriefing } from '@/shared/types';

export function getStudioEventId(topic: TopicBriefing | null) {
  return topic?.materials.find(m => m.url?.startsWith('https://aihot.news/items/'))?.id;
}

interface Recommendations {
  items: (ImagePick & { source: string; thumbnail: string; alt: string; reason: string })[];
  report_count: number;
  image_count: number;
  skipped_reports: number;
  skipped_images: number;
}

interface WritingContext {
  title: string;
  personal_viewpoint: string;
  outline: string;
}

interface CachedRecommendation {
  signature: string;
  result: Recommendations;
}

export function useStudioReports(id: number | undefined, initialKeys?: string[]) {
  const [story, setStory] = useState<Story | null>(() => id ? cachedStory(id) : null);
  // Undefined means default to every source. An empty list is a deliberate deselection.
  const [selection, updateKeys] = useState<string[] | undefined>(initialKeys);
  const explicitKeys = useMemo(() => selection ?? reportsBySource(story?.reports ?? []).map(r => r.key),
    [selection, story]);
  const [images, setImages] = useState<(ImagePick & { automatic?: boolean })[]>([]);
  // Removing the last recommended image releases only reports added for that image.
  const keys = useMemo(() => [...new Set([...explicitKeys, ...images.map(item => item.reportKey)])],
    [explicitKeys, images]);
  const [recommendations, setRecommendations] = useState<Recommendations | null>(null);
  const [recommendError, setRecommendError] = useState('');
  const [recommending, setRecommending] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [reused, setReused] = useState(false);
  const recommendationKey = 'studio:recommendation:' + id + ':';
  const pending = useRef<AbortController | null>(null);
  const [error, setError] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const path = '/sources/materials/' + id;
  const [eventId, setEventId] = useState(id);

  if (id !== eventId) {
    setEventId(id);
    updateKeys(initialKeys);
    setImages([]);
    setRecommendations(null);
    setRecommendError('');
    setRecommending(false);
    setPreparing(false);
    setReused(false);
    setAttempt(0);
    setRefreshing(false);
    setStory(id ? cachedStory(id) : null);
    setError('');
  }

  function setKeys(next: string[], all = false) {
    updateKeys(all ? next : next.filter(key => explicitKeys.includes(key) || !keys.includes(key)));
    setImages(prev => prev.filter(item => next.includes(item.reportKey)));
  }

  function toggleImage(pick: ImagePick) {
    setImages(prev => prev.some(item => item.id === pick.id)
      ? prev.filter(item => item.id !== pick.id)
      : [...prev, pick]);
  }

  useEffect(() => () => {
    pending.current?.abort();
    pending.current = null;
  }, [id]);

  useEffect(() => {
    if (!id || refreshing || !story?.reports.length) return;
    let active = true;
    // Only prepare public previews here. A model call always requires a click.
    const timer = window.setTimeout(() => {
      if (pending.current || getCached(recommendationKey, 180_000)) return;
      setPreparing(true);
      const url = '/studio/events/' + id + '/image-candidates';
      void dedupeInFlight(url, () => apiRequest(url))
        .catch(() => {}) // A failed warmup is retried by the normal recommendation request.
        .finally(() => { if (active) setPreparing(false); });
    }, 600);
    return () => {
      active = false;
      window.clearTimeout(timer);
      setPreparing(false);
    };
  }, [id, story, recommendationKey, refreshing]);

  async function recommend(context: WritingContext) {
    if (!story || !id || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setRecommending(true);
    setRecommendError('');
    try {
      const signature = JSON.stringify([context, story.reports.map(r => r.key), [...explicitKeys].sort()]);
      const saved = getCached<CachedRecommendation>(recommendationKey, 180_000);
      const cached = saved?.signature === signature ? saved.result : null;
      const result = cached ?? await apiRequest<Recommendations>('/studio/events/' + id + '/recommend-images', {
          method: 'POST', signal: controller.signal,
          body: JSON.stringify({ ...context, selected_keys: explicitKeys }),
        });
      if (controller.signal.aborted) return;
      if (result.items.some(item => !story.reports.some(r => r.key === item.reportKey))) {
        throw new Error('报道列表已更新，请刷新后重新推荐。');
      }
      if (!cached && result.items.length && !result.skipped_images && !result.skipped_reports) {
        setCached(recommendationKey, { signature, result });
      }
      setReused(!!cached);
      setRecommendations(result);
      setImages(prev => {
        const manual = prev.filter(item => !item.automatic);
        const selected = new Set(manual.map(item => item.url));
        const additions = result.items.filter(item => !selected.has(item.url));
        return [...manual, ...additions.map(item => ({ ...item, automatic: true }))];
      });
    } catch (e) {
      if (!controller.signal.aborted) setRecommendError(e instanceof Error ? e.message : '推荐失败，请重试');
    } finally {
      if (pending.current === controller) {
        pending.current = null;
        setRecommending(false);
      }
    }
  }

  useEffect(() => {
    if (!id) return;
    let current = true;
    setRefreshing(true);
    loadStory(id, attempt > 0).then(data => {
      if (current) setStory(data);
    }).catch(e => {
      if (current) setError(e instanceof Error ? e.message : '报道加载失败');
    }).finally(() => { if (current) setRefreshing(false); });
    return () => { current = false; };
  }, [id, attempt]);

  function retry() {
    invalidateCache(recommendationKey);
    setRecommendations(null);
    setRecommendError('');
    for (const key of keys) invalidateCache('aihot:report:' + key);
    setError('');
    setAttempt(a => a + 1);
  }

  async function resolve() {
    if (!story || keys.some(key => !story.reports.some(r => r.key === key))) {
      throw new Error('报道列表未就绪或已变化，请在参考素材中重新选择。');
    }
    const reports = await apiRequest<Material[]>(path + '/reports', {
      method: 'POST', body: JSON.stringify(keys),
    });
    invalidateCache('sources:');
    invalidateCache('studio:');
    return reports.map(r => r.id);
  }

  return {
    story, keys, setKeys, images, toggleImage, clearImages: () => setImages([]), error, retry, resolve,
    recommendations, recommend, recommending, recommendError, preparing, reused, refreshing,
  };
}

export function StudioReports({ timeline, disabled: busy, context }: {
  timeline: ReturnType<typeof useStudioReports>;
  disabled: boolean;
  context: WritingContext;
}) {
  const { story, keys, setKeys, images, toggleImage, clearImages, error, retry } = timeline;
  const { recommendations: result, recommend, recommending, recommendError, preparing, reused, refreshing } = timeline;
  const disabled = busy || recommending;
  const [showAll, setShowAll] = useState(false);
  const reports = story?.reports ?? [];
  const visible = showAll ? reports : reportsBySource(reports, keys);
  const hasMore = new Set(reports.map(r => r.source)).size < reports.length;
  const iconButton = 'inline-flex size-8 items-center justify-center rounded-lg text-stone-500 hover:bg-stone-200/70 hover:text-teal-800 disabled:opacity-40';
  const filterLabel = showAll ? '按信源精简' : '查看全部 ' + reports.length + ' 篇报道';
  const missing = story && keys.some(k => !story.reports.some(r => r.key === k));
  return (
    <section data-report-scroll aria-label="同一事件的报道" className="h-full overflow-y-auto px-3.5 pb-4 text-xs text-stone-600">
      <div className="sticky top-0 z-20 border-b border-stone-200 bg-[#faf8f5] py-2">
        <div className="flex items-center justify-between gap-1">
          {story ? (
            <SelectReports reports={visible} keys={keys} setKeys={next => setKeys(next, true)} disabled={disabled}
              compactLabel={showAll ? '报道' : '信源'} />
          ) : <span>参考报道</span>}
          <div className="flex items-center gap-0.5">
            {!!images.length && (
              <button type="button" title="清空选图，恢复自动配图" aria-label={'清空已选的 ' + images.length + ' 张图片'}
                className="flex h-7 items-center gap-1 rounded-full bg-teal-50 px-2 text-teal-800 hover:bg-teal-100"
                disabled={disabled} onClick={clearImages}>
                <Images size={13} />{images.length}<X size={12} />
              </button>
            )}
            {hasMore && (
              <button type="button" aria-label={filterLabel} title={filterLabel} aria-expanded={showAll}
                className={iconButton + (showAll ? '' : ' bg-teal-50 !text-teal-800')}
                onClick={() => setShowAll(!showAll)}>
                <ListFilter size={16} />
              </button>
            )}
            {story && <a href={story.url} target="_blank" rel="noreferrer" aria-label="打开 AIHOT 事件页"
              title="打开 AIHOT 事件页" className={iconButton}><ExternalLink size={15} /></a>}
            <button type="button" onClick={retry} disabled={disabled || refreshing || (!story && !error)}
              title="刷新报道" aria-label="刷新报道" className={iconButton}>
              <RefreshCw size={15} className={refreshing ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>
        {story && error && <p role="status" className="text-stone-500">更新失败，暂时显示上次的报道。</p>}
        {missing && <button disabled={disabled} className="text-red-700" onClick={() => setKeys([])}>所选报道已变化，点击清空重选</button>}
      </div>
      {story && !missing && (
        <div className="space-y-2 border-b border-stone-200 py-2.5">
          <div className="flex flex-wrap items-center justify-between gap-1">
            <button type="button" disabled={disabled}
              title="比较全部信源的图片，按内容推荐并勾选对应报道，保留手选图"
              className="inline-flex items-center gap-1.5 rounded-lg bg-teal-50 px-2.5 py-2 font-medium text-teal-800 hover:bg-teal-100 disabled:opacity-60"
              onClick={() => void recommend(context)}>
              {recommending ? <LoaderCircle size={14} className="animate-spin" /> : <Sparkles size={14} />}
              {recommending ? (preparing ? '正在整理图片…' : 'AI 正在选图…') : 'AI 推荐配图'}
            </button>
            <span role="status" className="text-[11px] text-stone-500">
              {result && !recommending
                ? (reused ? '已复用 · ' : '比较 ' + result.image_count + ' 张 · ') + '推荐 ' + result.items.length + ' 张'
                : preparing && !recommending ? '正在整理原图…' : '全部信源 · 按需推荐'}
            </span>
          </div>
          {recommendError && <p role="alert" className="text-red-700">{recommendError}</p>}
          {result && !recommending && <>
            {result.items.map(item => {
              const match = images.find(p => p.url === item.url);
              const checked = match?.id === item.id;
              return (
                <div key={item.id} className="flex items-center gap-2">
                  <div className="w-[72px] shrink-0 overflow-hidden rounded-md bg-white">
                    <ZoomImage src={item.url} thumbnail={item.thumbnail} alt={item.alt || item.source}
                      className="h-14 w-full object-contain" />
                  </div>
                  <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
                    <span className="min-w-0 flex-1 leading-4">
                      <span className="block truncate text-[11px] text-stone-500">{item.source}</span>
                      {item.reason}
                    </span>
                    <input type="checkbox" checked={checked} aria-label={'选用推荐图 ' + item.reason}
                      className="size-4 shrink-0 accent-teal-700"
                      disabled={disabled || (!checked && !!match)}
                      onChange={() => toggleImage(item)} />
                  </label>
                </div>
              );
            })}
            <p className="text-[11px] leading-4 text-stone-500">
              {result.items.length ? '勾选图片会同时选中对应报道。' : result.image_count ? '没有匹配的图片。' : '暂无可比较的报道图片。'}
              {!!(result.skipped_reports || result.skipped_images) &&
                '部分素材未参与比较（' + result.skipped_reports + ' 篇、' + result.skipped_images + ' 张）。'}
            </p>
          </>}
        </div>
      )}
      {story ? (
        <ReportList reports={visible} keys={keys} setKeys={setKeys} pending={disabled}
          picker={{ selected: images, toggle: toggleImage, disabled }} />
      ) : (
        <p role="status" className="py-4 leading-5">{error || '正在读取 AIHOT 事件报道…'}</p>
      )}
    </section>
  );
}
