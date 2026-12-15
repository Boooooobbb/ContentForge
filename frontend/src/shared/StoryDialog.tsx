import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { convertMaterialToTopic } from '@/modules/sources/api';
import { apiRequest } from './api';
import { invalidateCache } from './cache';
import { Modal, Button } from './components/ui';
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

interface Props {
  material?: Pick<Material, 'id' | 'url'>;
  topicId?: number;
  disabled?: boolean;
}

const link = 'text-xs font-medium text-teal-800 hover:underline disabled:opacity-50';
const message = (e: unknown) => e instanceof Error ? e.message : '暂时无法加载，请重试';

function Preview({ id }: { id: string }) {
  const [data, setData] = useState<{ summary: string; original: string }>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<{ summary: string; original: string }>('/sources/reports/' + id, {
      signal: controller.signal,
    }).then(setData).catch(e => setError(message(e)));
    return () => controller.abort();
  }, [id]);
  return (
    <div className="mt-2 rounded-lg bg-stone-50 p-3 text-sm leading-6 text-stone-600">
      {data ? <>
        <p>AIHOT 摘要 · {data.summary}</p>
        {data.original && <a className={link} href={data.original} target="_blank" rel="noreferrer">打开媒体原文 ↗</a>}
      </> : error || '读取摘要中…'}
    </div>
  );
}

function Timeline({ id, topicId, close }: Omit<Props, 'material'> & { id: number; close: () => void }) {
  const navigate = useNavigate();
  const [event, setEvent] = useState<Story>();
  const [keys, setKeys] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const path = '/sources/materials/' + id;
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<Story>(path + '/story', { signal: controller.signal })
      .then(setEvent).catch(e => { if (!controller.signal.aborted) setError(message(e)); });
    return () => controller.abort();
  }, [path, attempt]);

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
          <span className="text-xs text-stone-600">已选 {keys.length} / 8 篇 · 使用报道摘要，确认后再生成</span>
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

function ReportDetails({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  return <>
    <button className={link} aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? '收起摘要' : '查看摘要与原文'}
    </button>
    {open && <Preview id={id} />}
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

export function ReportList({ reports, keys, setKeys, pending }: {
  reports: Story['reports'];
  keys: string[];
  setKeys: React.Dispatch<React.SetStateAction<string[]>>;
  pending: boolean;
}) {
  return (
    <ol className="ml-2 border-l border-stone-200">
      {reports.map(r => {
        const checked = keys.includes(r.key);
        return <li key={r.key} className="relative py-3 pl-5">
          <label className="block cursor-pointer">
            <input type="checkbox" checked={checked} disabled={pending || (!checked && keys.length >= 8)}
              className="absolute -left-2 top-4 size-4 accent-teal-700"
              onChange={() => setKeys(old => checked ? old.filter(k => k !== r.key) : [...old, r.key])}/>
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-stone-500">
              <strong className="break-words text-stone-700">{r.source}</strong>
              {r.primary && <span className="rounded bg-teal-50 px-1.5 py-0.5 text-teal-800">一手发布</span>}
              <time className="tabular-nums">{r.time}</time>
            </span>
            <span className="my-1 block break-words text-sm font-medium leading-5 text-stone-800">{r.title}</span>
          </label>
          <a className={link + ' float-right'} href={r.url} target="_blank" rel="noreferrer">AIHOT 报道 ↗</a>
          <ReportDetails id={r.key} />
        </li>;
      })}
    </ol>
  );
}
