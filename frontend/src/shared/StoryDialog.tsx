import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { convertMaterialToTopic } from '@/modules/sources/api';
import { apiRequest } from './api';
import { dedupeInFlight, getCached, invalidateCache, setCached } from './cache';
import { Modal, Button } from './components/ui';
import { ZoomImage } from './components/ZoomImage';
import type { Material } from './types';

interface Report {
  key: string;
  title: string;
  source: string;
  primary: boolean;
  time: string;
  url: string;
}

export interface Story {
  title: string;
  summary: string;
  url: string;
  source_count: number;
  report_count: number;
  reports: Report[];
}

// AIHOT orders reports newest first. Preserve explicit picks even from the same outlet.
export function reportsBySource(reports: Story['reports'], keys: string[] = []) {
  const chosen = new Set(keys);
  const seen = new Set(reports.filter(r => chosen.has(r.key)).map(r => r.source));
  return reports.filter(report => {
    if (chosen.has(report.key)) return true;
    if (seen.has(report.source)) return false;
    seen.add(report.source);
    return true;
  });
}

interface Props {
  material?: Pick<Material, 'id' | 'url'>;
  topicId?: number;
  disabled?: boolean;
}

const link = 'text-xs font-medium text-teal-800 hover:underline disabled:opacity-50';
const message = (e: unknown) => e instanceof Error ? e.message : '暂时无法加载，请重试';

interface ReportImage {
  id: string;
  url: string;
  thumbnail?: string;
  alt: string;
}

interface ReportBrief {
  summary: string;
  original: string;
  images: ReportImage[];
}

export interface TimelinePreview {
  material_id: number;
  story: Story;
  fresh_ms: number;
  briefs?: Record<string, ReportBrief>;
}

const storyCacheKey = (id: number) => 'aihot:story:' + id;
// Show a recently visited timeline immediately while revalidating after one minute.
const storyEntry = (id: number) => getCached<{ story: Story; freshUntil: number }>(storyCacheKey(id));
export const cachedStory = (id: number) => storyEntry(id)?.story ?? null;

export function loadStory(id: number, refresh = false): Promise<Story> {
  const key = storyCacheKey(id);
  if (refresh) invalidateCache(key);
  const cached = storyEntry(id);
  if (cached && cached.freshUntil > Date.now()) return Promise.resolve(cached.story);
  return dedupeInFlight(key, async () => {
    const story = await apiRequest<Story>('/sources/materials/' + id + '/story' + (refresh ? '?refresh=true' : ''));
    setCached(key, { story, freshUntil: Date.now() + 60_000 });
    return story;
  });
}

const briefCacheKey = (id: string) => 'aihot:report:' + id;
const cachedBrief = (id: string) => getCached<ReportBrief>(briefCacheKey(id), 300_000);
export function loadBrief(id: string): Promise<ReportBrief> {
  const cached = cachedBrief(id);
  if (cached) return Promise.resolve(cached);
  const key = briefCacheKey(id);
  return dedupeInFlight(key, async () => setCached(key,
    await apiRequest<ReportBrief>('/sources/reports/' + id)));
}

export function prepareReports(id: number, preview?: TimelinePreview | null) {
  // Seed before the editor mounts. A newer local result takes precedence.
  if (preview?.material_id === id) {
    if (!storyEntry(id)) {
      setCached(storyCacheKey(id), { story: preview.story, freshUntil: Date.now() + preview.fresh_ms });
    }
    for (const [key, detail] of Object.entries(preview.briefs ?? {})) {
      setCached(briefCacheKey(key), detail);
    }
  }
  void loadStory(id).then(story => {
    for (const report of reportsBySource(story.reports).slice(0, 3)) {
      void loadBrief(report.key).catch(() => {});
    }
  }).catch(() => {});
}

export interface ImagePick {
  reportKey: string;
  id: string;
  url: string;
}

interface Picker {
  selected: ImagePick[];
  toggle: (pick: ImagePick) => void;
  disabled: boolean;
}

function ImageChoice({ image, index, reportKey, picker }: {
  image: ReportImage;
  index: number;
  reportKey: string;
  picker: Picker;
}) {
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const match = picker.selected.find(p => p.url === image.url);
  const checked = match?.id === image.id;
  const label = match && !checked ? '其他报道已选' : failed ? '加载失败' : '图 ' + index;
  return (
    <div className="min-w-0">
      <div className={'relative overflow-hidden rounded-lg border-2 bg-white ' +
        (checked ? 'border-[#016a71]' : 'border-stone-200 hover:border-teal-600')}>
        <input type="checkbox" className="absolute left-1.5 top-1.5 z-10 size-5 cursor-pointer accent-teal-700"
          checked={checked} aria-label={'插入报道图片 ' + index + ' ' + image.alt}
          disabled={picker.disabled || (!checked && (!loaded || !!match))}
          onChange={() => picker.toggle({ reportKey, id: image.id, url: image.url })} />
        <ZoomImage className="h-24 w-full object-contain" src={image.url} thumbnail={image.thumbnail}
          alt={image.alt || '报道图片 ' + index}
          onLoad={() => setLoaded(true)} onError={() => setFailed(true)} />
      </div>
      <div className="mt-1 flex justify-between gap-1 text-[11px] text-stone-500">
        <span>{label}</span>
        <a href={image.url} target="_blank" rel="noreferrer" className={link}>原图 ↗</a>
      </div>
    </div>
  );
}

function Preview({ id, open, picker }: { id: string; open: boolean; picker?: Picker }) {
  const [data, setData] = useState<ReportBrief | null>(() => cachedBrief(id));
  const placeholder = useRef<HTMLParagraphElement>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (data) return;
    let current = true;
    const load = () => loadBrief(id).then(result => {
      if (current) setData(result);
    }).catch(e => { if (current) setError(message(e)); });
    let observer: IntersectionObserver | undefined;
    if (open || !placeholder.current || typeof IntersectionObserver === 'undefined') {
      void load();
    } else {
      // Selecting every source should only request images near the scroll position.
      observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) {
          observer?.disconnect();
          void load();
        }
      }, { root: placeholder.current.closest('[data-report-scroll]'), rootMargin: '360px' });
      observer.observe(placeholder.current);
    }
    return () => { current = false; observer?.disconnect(); };
  }, [id, attempt, open, data]);
  if (!data) return (
    <p ref={placeholder} role="status" className="mt-2 text-xs text-stone-500">
      {error || (picker ? '正在读取报道图片…' : '读取摘要中…')}
      {error && <button className={link} onClick={() => { setError(''); setAttempt(n => n + 1); }}>重试</button>}
    </p>
  );
  const images = data.images ?? [];
  return (
    <>
      {open && (
        <div className="mt-2 rounded-lg bg-stone-50 p-3 text-sm leading-6 text-stone-600">
          <p>AIHOT 摘要 · {data.summary}</p>
          {data.original && <a className={link} href={data.original} target="_blank" rel="noreferrer">打开媒体原文 ↗</a>}
        </div>
      )}
      {picker && (images.length ? (
        <fieldset className="mt-3">
          <legend className="mb-1.5 text-xs font-medium text-stone-600">勾选后发给写作模型看图排版 · {images.length} 张</legend>
          <div className="grid grid-cols-2 gap-2">
            {images.map((image, i) => (
              <ImageChoice key={image.id} image={image} index={i + 1} reportKey={id} picker={picker} />
            ))}
          </div>
        </fieldset>
      ) : <p className="mt-2 text-xs text-stone-500">该报道暂无可用原图</p>)}
    </>
  );
}

function Timeline({ id, topicId, close }: Omit<Props, 'material'> & { id: number; close: () => void }) {
  const navigate = useNavigate();
  const [event, setEvent] = useState<Story | null>(() => cachedStory(id));
  const [selection, setKeys] = useState<string[]>();
  const keys = selection ?? reportsBySource(event?.reports ?? []).map(r => r.key);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    loadStory(id).then(data => { if (current) setEvent(data); })
      .catch(e => { if (current) setError(message(e)); });
    return () => { current = false; };
  }, [id, attempt]);

  async function apply() {
    setPending(true);
    setError('');
    try {
      const target = topicId ?? (await convertMaterialToTopic(id)).data.topic_id;
      invalidateCache('topics:');
      navigate('/studio?topicId=' + target, { state: { topicId: target, reportKeys: keys } });
      close();
    } catch (e) {
      setError(message(e));
      setPending(false);
    }
  }

  return (
    <Modal open title="事件综述与报道时间线" size="xl" onClose={() => { if (!pending) close(); }}
      footer={<div className="w-full">
        {error && <p role="alert" className="mb-2 text-sm text-red-700">{error}</p>}
        <div className="flex flex-wrap items-center justify-between gap-2">
          {event && <SelectReports reports={event.reports} keys={keys} setKeys={setKeys} disabled={pending} />}
          <span className="text-xs text-stone-600">已选 {keys.length} / {event?.reports.length ?? 0} 篇</span>
          {!event && error
            ? <Button onClick={() => { setError(''); setAttempt(n => n + 1); }}>重试</Button>
            : <Button disabled={!keys.length || pending} onClick={apply}>
              {pending ? '进入工作台…' : topicId ? '用所选报道写稿' : '转为选题并写稿'}
            </Button>}
        </div>
      </div>}>
      {!event ? (error ? null : <p role="status">正在读取 AIHOT 事件…</p>) : <>
        <h3 className="font-semibold">{event.title}</h3>
        <div className="my-2 flex flex-wrap gap-3 text-xs text-stone-500">
          <span>事件共 {event.source_count} 个信源 · {event.report_count} 篇报道</span>
          <a href={event.url} target="_blank" rel="noreferrer" className={link}>AIHOT 事件页 ↗</a>
        </div>
        <p className="whitespace-pre-line text-sm leading-7 text-stone-700">{event.summary}</p>
        <h4 className="mt-5 border-t pt-4 text-sm font-semibold">报道时间线 · 北京时间
          {event.report_count > event.reports.length && ' · 仅展示最新 ' + event.reports.length + ' 篇'}
        </h4>
        <ReportList reports={event.reports} keys={keys} setKeys={setKeys} pending={pending} />
      </>}
    </Modal>
  );
}

function ReportDetails({ id, picker }: { id: string; picker?: Picker }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className={link} aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? '收起摘要' : '查看摘要与原文'}
    </button>
    {(open || picker) && <Preview id={id} open={open} picker={picker} />}
  </>;
}

export function StoryButton({ material, ...props }: Props) {
  const [open, setOpen] = useState(false);
  if (!material?.url?.startsWith('https://aihot.news/items/')) return null;
  return <>
    <button type="button" disabled={props.disabled} className={link} onClick={() => setOpen(true)}>事件与报道时间线</button>
    {open && createPortal(<Timeline key={material.id} id={material.id} {...props} close={() => setOpen(false)} />, document.body)}
  </>;
}

export function SelectReports({ reports, keys, setKeys, disabled, compactLabel }: {
  reports: Story['reports'];
  keys: string[];
  setKeys: (next: string[]) => void;
  disabled: boolean;
  compactLabel?: string;
}) {
  const all = reports.length > 0 && reports.every(report => keys.includes(report.key));
  const label = all ? '取消全选' : '全选';
  const toggle = () => setKeys(all ? [] : reports.map(report => report.key));
  if (compactLabel) return (
    <label className="flex cursor-pointer items-center gap-2 whitespace-nowrap py-1 text-stone-700" title={label}>
      <input type="checkbox" className="size-4 cursor-pointer accent-teal-700" aria-label={label}
        checked={all} disabled={disabled || !reports.length} onChange={toggle}
        ref={el => { if (el) el.indeterminate = !all && keys.length > 0; }} />
      <span className="font-medium">{compactLabel}</span>
      <span aria-live="polite" className="tabular-nums text-stone-500">
        <span className="sr-only">已选</span>{keys.length} / {reports.length}
      </span>
    </label>
  );
  return <button type="button" className={link} disabled={disabled || !reports.length} onClick={toggle}>{label}</button>;
}

export function ReportList({ reports, keys, setKeys, pending, picker }: {
  reports: Story['reports'];
  keys: string[];
  setKeys: (keys: string[]) => void;
  pending: boolean;
  picker?: Picker;
}) {
  return (
    <ol className="ml-2 border-l border-stone-200">
      {reports.map(r => {
        const checked = keys.includes(r.key);
        return <li key={r.key} className="relative py-3 pl-5">
          <label className="block cursor-pointer">
            <input type="checkbox" checked={checked} disabled={pending}
              className="absolute -left-2 top-4 size-4 accent-teal-700"
              onChange={() => setKeys(checked ? keys.filter(k => k !== r.key) : [...keys, r.key])}/>
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-stone-500">
              <strong className="break-words text-stone-700">{r.source}</strong>
              {r.primary && <span className="rounded bg-teal-50 px-1.5 py-0.5 text-teal-800">一手发布</span>}
              <time className="tabular-nums">{r.time}</time>
            </span>
            <span className="my-1 block break-words text-sm font-medium leading-5 text-stone-800">{r.title}</span>
          </label>
          <a className={link + ' float-right'} href={r.url} target="_blank" rel="noreferrer">AIHOT 报道 ↗</a>
          <ReportDetails id={r.key} picker={checked ? picker : undefined} />
        </li>;
      })}
    </ol>
  );
}
