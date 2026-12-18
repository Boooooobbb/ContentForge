import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { ArrowRight, Eye, EyeOff, Feather, Loader2 } from 'lucide-react';
import { apiRequest } from '@/shared/api';

type Session = { authenticated: boolean; configured: boolean };

export function TeamLogin({ children }: { children: ReactNode }) {
  const location = useLocation();
  const onLogin = location.pathname === '/login';
  const from = location.state?.from;
  const destination = from && ['/topics', '/articles', '/templates', '/studio', '/sources'].includes(from.pathname)
    ? from : { pathname: '/topics' };
  const latest = useRef(0);
  const [state, setState] = useState<'checking' | 'login' | 'ready' | 'expired' | 'offline' | 'missing'>('checking');
  const [visible, setVisible] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const ctrl = new AbortController();
    const check = () => {
      const id = ++latest.current;
      void apiRequest<Session>('/auth/session', { signal: ctrl.signal, cache: 'no-store' })
        .then(({ authenticated, configured }) => {
          if (ctrl.signal.aborted || id !== latest.current) return;
          setState(previous => {
            if (!configured) return 'missing';
            if (authenticated) return 'ready';
            return previous === 'ready' || previous === 'expired' ? 'expired' : 'login';
          });
        })
        .catch(() => setState(s => !ctrl.signal.aborted && s === 'checking' ? 'offline' : s));
    };
    check();
    const expire = () => {
      latest.current++;
      setState('expired');
    };
    const resume = (event: PageTransitionEvent) => { if (event.persisted) check(); };
    const channel = 'BroadcastChannel' in window ? new BroadcastChannel('contentforge:auth') : null;
    if (channel) channel.onmessage = () => window.location.reload();
    window.addEventListener('contentforge:session-expired', expire);
    window.addEventListener('pageshow', resume);
    window.addEventListener('focus', check);
    return () => {
      ctrl.abort();
      channel?.close();
      window.removeEventListener('contentforge:session-expired', expire);
      window.removeEventListener('pageshow', resume);
      window.removeEventListener('focus', check);
    };
  }, []);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const username = String(form.get('username') ?? '').trim();
    const password = form.get('password');
    setPending(true);
    setError('');
    try {
      await apiRequest('/auth/login', { method: 'POST', body: JSON.stringify({ username, password }) });
      latest.current++;
      setVisible(false);
      setState('ready');
    } catch (err) {
      setError(err instanceof Error ? err.message : '登录失败，请重试。');
    } finally {
      setPending(false);
    }
  }

  const ready = state === 'ready';
  const redirectToLogin = !onLogin && !ready && state !== 'checking' && state !== 'offline';
  return (
    <>
      {redirectToLogin && <Navigate to="/login" replace state={{ from: location }} />}
      {ready && onLogin && <Navigate to={destination} state={destination.state} replace />}
      {(ready || state === 'expired') && (
        <div hidden={!ready} inert={!ready}>
          {/* Keep the current editor mounted if the session expires mid-draft. */}
          <Routes location={onLogin ? destination : location}>
            <Route path="*" element={children} />
          </Routes>
        </div>
      )}
      {!ready && (
        <main className="fixed inset-0 z-[9999] flex min-h-dvh overflow-y-auto bg-[#faf8f5] px-6 py-12">
          <section className="m-auto w-full max-w-[340px]">
            <div className="mb-9 flex items-center gap-2.5 text-[17px] font-medium tracking-tight">
              <span className="grid h-9 w-9 place-items-center rounded-xl bg-[#016a71] text-white">
                <Feather size={20} strokeWidth={1.65} />
              </span>
              ContentForge
            </div>
            {state === 'checking' ? <Loader2 aria-label="正在连接" className="animate-spin text-[#016a71]" /> :
              state === 'offline' || state === 'missing' ? (
                <div role="alert" className="space-y-4 text-sm">
                  <p>{state === 'missing' ? '请联系管理员配置登录账号。' : '暂时无法连接工作台。'}</p>
                  <button className="text-[#016a71]" onClick={() => window.location.reload()}>重新连接</button>
                </div>
              ) : (
                <form onSubmit={login}>
                  <h1 className="mb-7 text-2xl font-medium">{state === 'expired' ? '请重新登录' : '登录写作工作台'}</h1>
                  <label className="text-sm text-[#57554f]" htmlFor="team-username">账号</label>
                  <div className="cf-hero-glow mb-4 mt-2 flex h-12 items-center rounded-xl border border-[#d1d1cd] bg-white">
                    <input autoFocus required id="team-username" type="text" name="username"
                      autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={128}
                      className="h-full w-full bg-transparent px-4 outline-none"
                      onChange={() => setError('')} aria-invalid={!!error} />
                  </div>
                  <label className="text-sm text-[#57554f]" htmlFor="team-password">密码</label>
                  <div className="cf-hero-glow mt-2 flex h-12 items-center rounded-xl border border-[#d1d1cd] bg-white">
                    <input required id="team-password" type={visible ? 'text' : 'password'}
                      name="password" autoComplete="current-password" maxLength={256}
                      className="h-full min-w-0 flex-1 bg-transparent pl-4 outline-none"
                      onChange={() => setError('')} aria-invalid={!!error} />
                    <button type="button" className="grid h-11 w-11 place-items-center text-[#72706b] hover:text-[#016a71]"
                      aria-label={visible ? '隐藏密码' : '显示密码'} onClick={() => setVisible(!visible)}>
                      {visible ? <EyeOff size={18} /> : <Eye size={18} />}
                    </button>
                  </div>
                  {error && <p className="mt-2 text-sm text-[#9a3412]" role="alert">{error}</p>}
                  <button type="submit" disabled={pending}
                    className="mt-5 flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#016a71] text-[15px] text-white transition hover:bg-[#00575e] disabled:opacity-60">
                    {pending ? <Loader2 size={17} className="animate-spin" /> : <>登录 <ArrowRight size={17} /></>}
                  </button>
                </form>
              )}
          </section>
        </main>
      )}
    </>
  );
}
