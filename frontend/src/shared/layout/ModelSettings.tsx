import { useEffect, useState, type FormEvent } from 'react';
import { CheckCircle2, ImageIcon, Loader2, PenTool, RotateCcw, Trash2, Zap } from 'lucide-react';
import { apiRequest } from '@/shared/api';
import { invalidateCache } from '@/shared/cache';
import { Button, Modal } from '@/shared/components/ui';

const services = [
  { kind: 'writing', label: '写作', icon: PenTool },
  { kind: 'image', label: '生图', icon: ImageIcon },
] as const;
type Kind = typeof services[number]['kind'];
type Fields = { base_url: string; model: string; api_key: string };
type Settings = Record<Kind, Omit<Fields, 'api_key'>> & {
  defaults: Record<Kind, string> & { base_url: string; configured: boolean };
};
type TestResult = { pending?: boolean; error?: string; preview?: string };
const endpoint = '/settings/models';
const inputClass = 'mt-1 h-10 w-full rounded-lg border border-[#d1d1cd] bg-[#fdfbfa] px-3 text-sm text-[#27251e] placeholder:text-[#99968f] focus:border-[#016a71] focus:outline-none focus:ring-2 focus:ring-[#016a71]/10';

export function ModelSettings({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [saved, setSaved] = useState<Settings>();
  const [edits, setEdits] = useState<Partial<Record<Kind, Fields | null>>>({});
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [tests, setTests] = useState<Partial<Record<Kind, TestResult>>>({});
  const testing = services.some(({ kind }) => tests[kind]?.pending);

  useEffect(() => {
    const controller = new AbortController();
    void apiRequest<Settings>(endpoint, { signal: controller.signal })
      .then(setSaved)
      .catch(err => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, []);

  function update(kind: Kind, fields: Fields | null | undefined) {
    setError('');
    setTests(prev => ({ ...prev, [kind]: undefined }));
    setEdits(prev => {
      const next = { ...prev };
      if (fields === undefined) delete next[kind];
      else next[kind] = fields;
      return next;
    });
  }

  async function test(kind: Kind, fields: Fields | null) {
    if (tests[kind]?.pending) return;
    const show = (result: TestResult) => setTests(prev => ({ ...prev, [kind]: result }));
    show({ pending: true });
    try {
      const result = await apiRequest<{ connected: boolean; image_url?: string }>(
        endpoint + '/' + kind + '/test', { method: 'POST', body: JSON.stringify(fields) },
      );
      if (!result.connected) throw new Error('服务未返回有效结果。');
      if (kind === 'image') {
        if (!result.image_url) throw new Error('接口没有返回图片。');
        const image = new Image();
        image.referrerPolicy = 'no-referrer';
        image.src = result.image_url;
        let timer: number | undefined;
        try {
          await Promise.race([
            image.decode().catch(() => {
              throw new Error('接口已响应，但图片无法加载，请检查图片地址或格式。');
            }),
            new Promise<never>((_, reject) => {
              timer = window.setTimeout(() => {
                reject(new Error('接口已响应，但加载测试图超时。请检查图片链接是否可访问。'));
                image.removeAttribute('src');
              }, 15000);
            }),
          ]);
        } finally {
          window.clearTimeout(timer);
        }
      }
      show({ preview: result.image_url });
    } catch (err) {
      show({ error: err instanceof Error ? err.message : '连接失败，请检查配置。' });
    }
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || testing || !saved) return;
    setError('');
    setSaving(true);
    try {
      await apiRequest(endpoint, { method: 'PATCH', body: JSON.stringify(edits) });
      const actual = await apiRequest<Settings>(endpoint);
      for (const { kind } of services) {
        const expected = edits[kind];
        if (expected === undefined) continue;
        if (actual[kind].model !== (expected?.model.trim() ?? '') ||
            actual[kind].base_url !== (expected?.base_url.trim().replace(/\/+$/, '') ?? '')) {
          throw new Error('未能保存设置，请确认浏览器允许本站使用 Cookie。');
        }
      }
      if ('writing' in edits) invalidateCache('studio:recommendation:');
      if ('image' in edits) {
        invalidateCache('studio:ctx:');
        window.dispatchEvent(new Event('contentforge:image-config'));
      }
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存设置失败');
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open
      title="API 设置"
      description={saved?.defaults.configured
        ? '可直接使用站点默认模型。自定义模型需填写自己的密钥，仅在当前浏览器生效。'
        : '支持 OpenAI 兼容接口。个人配置加密保存在当前浏览器中。'}
      size="md"
      onClose={() => { if (!saving) onClose(); }}
      footer={
        <>
          {error && <p role="alert" className="w-full text-xs text-[#9a3412]">{error}</p>}
          <Button variant="ghost" disabled={saving} onClick={onClose}>取消</Button>
          <Button type="submit" form="model-settings" loading={saving}
            disabled={testing || !saved || !Object.keys(edits).length}>保存设置</Button>
        </>
      }
    >
      {!saved ? (!error && <Loader2 className="mx-auto h-5 w-5 animate-spin" />) : (
        <form id="model-settings" onSubmit={save} autoComplete="off"
          className="divide-y divide-[#e5e3de] text-xs text-[#72706b]">
          {services.map(({ kind, label, icon: Icon }) => {
            const original = saved[kind];
            const draft = edits[kind];
            const preset = { base_url: saved.defaults.base_url, model: saved.defaults[kind], api_key: '' };
            const fields = draft ?? (original.model && draft !== null ? { ...original, api_key: '' } : preset);
            const keepKey = draft !== null && original.base_url && original.base_url === fields.base_url.trim().replace(/\/+$/, '');
            const editing = draft !== undefined && draft !== null;
            const useDefault = saved.defaults.configured && !editing && !keepKey;
            const testResult = tests[kind];
            const ready = useDefault || (fields.base_url.trim() && fields.model.trim() && (keepKey || fields.api_key.trim()));
            return (
              <fieldset key={kind} disabled={saving || testResult?.pending} aria-label={label + ' API'}
                className="min-w-0 space-y-2.5 py-4 first:pt-0 last:pb-0">
                <div className="flex items-center gap-2">
                  <Icon className="h-4 w-4 shrink-0 text-[#016a71]" />
                  <h4 className="shrink-0 text-sm font-medium text-[#27251e]">{label} API</h4>
                  <span className="truncate">
                    {draft === null ? (useDefault ? '待恢复默认' : '待清除') :
                      editing ? '待保存' : original.model ? '自定义' : useDefault ? '站点默认' : '未配置'}
                  </span>
                  {(original.model || editing) && (
                    <button type="button" className="ml-auto flex shrink-0 items-center gap-1 rounded px-1 py-1 hover:bg-[#ece8df] hover:text-[#016a71]"
                      onClick={() => update(kind, draft === undefined ? null : undefined)}>
                      {draft !== undefined
                        ? <><RotateCcw className="h-3 w-3" />撤销</>
                        : saved.defaults.configured
                          ? <><RotateCcw className="h-3 w-3" />恢复默认</>
                          : <><Trash2 className="h-3 w-3" />清除</>}
                    </button>
                  )}
                </div>
                <label className="block">接口地址
                  <input className={inputClass} type="url" spellCheck={false} required={editing}
                    value={fields.base_url} placeholder={preset.base_url}
                    onChange={e => update(kind, { ...fields, base_url: e.target.value, api_key: '' })} />
                </label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label>模型名
                    <input className={inputClass} spellCheck={false} required={editing}
                      placeholder={preset.model} value={fields.model}
                      onChange={e => update(kind, { ...fields, model: e.target.value })} />
                  </label>
                  <label>API Key
                    <input className={inputClass} type="password" autoComplete="new-password"
                      placeholder={keepKey ? '已设置，留空保留' : useDefault ? '使用站点默认' : '输入个人密钥'}
                      value={fields.api_key} required={editing && !keepKey}
                      onChange={e => update(kind, { ...fields, api_key: e.target.value })} />
                  </label>
                </div>
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  <Button variant="secondary" size="sm" loading={testResult?.pending}
                    disabled={!ready} onClick={() => void test(kind, useDefault ? null : fields)}
                    icon={<Zap className="h-3.5 w-3.5" />}>
                    {testResult?.pending ? '测试中…' : '测试连接'}
                  </Button>
                  {testResult && !testResult.pending && !testResult.error && (
                    <span role="status" className="inline-flex items-center gap-1 text-[#016a71]">
                      <CheckCircle2 className="h-3.5 w-3.5" />连接成功
                      {testResult.preview && <img src={testResult.preview} referrerPolicy="no-referrer"
                        alt="生图测试结果" className="ml-1 h-9 w-9 rounded-md object-cover" />}
                    </span>
                  )}
                  <span className="ml-auto text-[11px]">
                    {kind === 'image' ? '将生成 1 张测试图，可能计费' : '将发送简短测试请求，可能计费'}
                  </span>
                </div>
                {testResult?.error && <p role="alert" className="text-[#9a3412]">{testResult.error}</p>}
              </fieldset>
            );
          })}
        </form>
      )}
    </Modal>
  );
}
