import { useCallback, useEffect, useState, type KeyboardEvent, type ReactNode } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import {
  Compass,
  Feather,
  FileCheck2,
  LayoutTemplate,
  Loader2,
  Menu,
  Minus,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  PenTool,
  Plus,
  Rss,
  X,
} from 'lucide-react';
import { preloadRoute } from '@/routes';
import { checkBackendHealth } from '@/shared/api';
import { SectionLabel } from '@/shared/components/ui';
import {
  clampWeeklyTarget,
  fetchWeeklyTarget,
  MAX_WEEKLY_TARGET,
  MIN_WEEKLY_TARGET,
  parseWeeklyTargetInput,
  readCachedWeeklyTarget,
  subscribeWeeklyTargetUpdated,
  updateWeeklyTarget,
  WEEKLY_TARGET_PRESETS,
  writeCachedWeeklyTarget,
} from '@/shared/weeklyTarget';

interface NavItem {
  label: string;
  to: string;
  icon: typeof Compass;
}

const PRIMARY_NAV_ITEMS: NavItem[] = [
  { label: '今日选题', to: '/topics', icon: Compass },
  { label: '写作工作台', to: '/studio', icon: PenTool },
  { label: '稿件与复盘', to: '/articles', icon: FileCheck2 },
];

const ASSET_NAV_ITEMS: NavItem[] = [
  { label: '写作模板', to: '/templates', icon: LayoutTemplate },
  { label: '订阅与素材', to: '/sources', icon: Rss },
];

interface HealthState {
  checking: boolean;
  online: boolean;
  llmMode?: string;
  llmModel?: string;
  llmConfigured?: boolean;
  database?: string;
}

interface WeeklyGoalState {
  published: number;
  target: number;
}

const SIDEBAR_COLLAPSED_STORAGE_KEY = 'contentforge:sidebar_collapsed';

function readCachedSidebarCollapsed(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  try {
    return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function writeCachedSidebarCollapsed(collapsed: boolean): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    window.localStorage.setItem(
      SIDEBAR_COLLAPSED_STORAGE_KEY,
      collapsed ? '1' : '0'
    );
  } catch {
    // Ignore storage restriction
  }
}

export interface AppShellProps {
  children: ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const location = useLocation();
  const isStudio = location.pathname.startsWith('/studio');
  const isStudioFocus =
    isStudio && new URLSearchParams(location.search).get('focus') === '1';

  const [savedCollapsed, setRailCollapsed] = useState<boolean>(
    readCachedSidebarCollapsed
  );
  const [studioExpanded, setStudioExpanded] = useState(false);
  const railCollapsed = isStudio ? !studioExpanded : savedCollapsed;
  useEffect(() => {
    if (!isStudio) setStudioExpanded(false);
  }, [isStudio]);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [health, setHealth] = useState<HealthState>({
    checking: true,
    online: false,
  });
  const [weeklyGoal, setWeeklyGoal] = useState<WeeklyGoalState>(() => ({
    published: 0,
    target: readCachedWeeklyTarget(),
  }));
  const [editingTarget, setEditingTarget] = useState(false);
  const [draftTargetInput, setDraftTargetInput] = useState<string>(() =>
    String(readCachedWeeklyTarget())
  );
  const [savingTarget, setSavingTarget] = useState(false);
  const [targetError, setTargetError] = useState<string | null>(null);

  const toggleRailCollapsed = useCallback((nextCollapsed: boolean) => {
    if (isStudio) {
      setStudioExpanded(!nextCollapsed);
      return;
    }
    setRailCollapsed(nextCollapsed);
    writeCachedSidebarCollapsed(nextCollapsed);
  }, [isStudio]);

  const refreshHealth = useCallback(async () => {
    setHealth((prev) => ({ ...prev, checking: true }));
    const result = await checkBackendHealth();
    setHealth({
      checking: false,
      online: result.online,
      llmMode: result.llmMode,
      llmModel: result.llmModel,
      llmConfigured: result.llmConfigured,
      database: result.database,
    });
  }, []);

  useEffect(() => {
    let active = true;
    void checkBackendHealth().then((result) => {
      if (!active) return;
      setHealth({
        checking: false,
        online: result.online,
        llmMode: result.llmMode,
        llmModel: result.llmModel,
        llmConfigured: result.llmConfigured,
        database: result.database,
      });
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    void fetchWeeklyTarget()
      .then(({ data }) => {
        if (!active) return;
        const target =
          data.weekly_target > 0
            ? clampWeeklyTarget(data.weekly_target)
            : readCachedWeeklyTarget();
        if (data.weekly_target > 0) {
          writeCachedWeeklyTarget(target);
        }
        setWeeklyGoal({
          published: data.published_count,
          target,
        });
      })
      .catch(() => {
        // Keep last known weekly progress quietly
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    return subscribeWeeklyTargetUpdated((detail) => {
      setWeeklyGoal((prev) => ({
        published:
          typeof detail.publishedCount === 'number'
            ? detail.publishedCount
            : prev.published,
        target: detail.weeklyTarget,
      }));
      setDraftTargetInput(String(detail.weeklyTarget));
    });
  }, []);

  const openTargetEditor = () => {
    setDraftTargetInput(String(weeklyGoal.target));
    setTargetError(null);
    setEditingTarget(true);
  };

  const closeTargetEditor = () => {
    if (savingTarget) return;
    setEditingTarget(false);
    setTargetError(null);
  };

  const stepDraftTarget = (delta: number) => {
    const current = parseWeeklyTargetInput(draftTargetInput) ?? weeklyGoal.target;
    setDraftTargetInput(String(clampWeeklyTarget(current + delta)));
    setTargetError(null);
  };

  const handleSaveTarget = async () => {
    const parsed = parseWeeklyTargetInput(draftTargetInput);
    if (parsed === null) {
      setTargetError(`请输入 ${MIN_WEEKLY_TARGET}–${MAX_WEEKLY_TARGET} 的整数`);
      return;
    }

    setSavingTarget(true);
    setTargetError(null);
    try {
      const res = await updateWeeklyTarget(parsed);
      setWeeklyGoal({
        published: res.data.published_count,
        target: res.data.weekly_target,
      });
      setEditingTarget(false);
    } catch (err) {
      setTargetError(err instanceof Error ? err.message : '保存目标失败');
    } finally {
      setSavingTarget(false);
    }
  };

  const handleTargetInputKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      void handleSaveTarget();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeTargetEditor();
    }
  };

  const weeklyPercent = Math.min(
    100,
    Math.round((weeklyGoal.published / Math.max(1, weeklyGoal.target)) * 100)
  );
  const weeklyTargetReached = weeklyGoal.published >= weeklyGoal.target;
  const parsedDraftTarget = parseWeeklyTargetInput(draftTargetInput);

  const statusDotClass = health.checking
    ? 'animate-pulse bg-[#92918b]'
    : !health.online
      ? 'bg-[#92918b]'
      : health.llmConfigured === false
        ? 'bg-[#9a3412]'
        : 'bg-[#27251e]';

  const statusLabel = health.checking
    ? '检测服务中…'
    : !health.online
      ? '后端未连接'
      : health.llmConfigured === false
        ? '模型配置不完整'
        : `服务就绪 · ${health.llmModel || health.llmMode || '在线'}`;

  const statusTooltip = health.checking
    ? '正在检测后端服务与模型状态'
    : !health.online
      ? '无法连接后端，请检查网络和服务状态'
      : health.llmConfigured === false
        ? '请检查 LLM_MODE 和 LLM_API_KEY'
        : `后端运行中 · 当前模型：${health.llmModel || health.llmMode}${
            health.database ? ` · ${health.database}` : ''
          }`;

  const renderNavLink = (item: NavItem) => {
    const Icon = item.icon;
    return (
      <li key={item.to}>
        <NavLink
          to={item.to}
          onClick={() => setMobileMenuOpen(false)}
          onMouseEnter={() => preloadRoute(item.to)}
          onFocus={() => preloadRoute(item.to)}
          className={({ isActive }) =>
            [
              'flex items-center gap-3 rounded-[12px] px-3 py-2.5 text-[16px] leading-[1.5] font-normal transition-colors',
              isActive
                ? 'bg-[#016a71] text-[#faf8f5]'
                : 'text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]',
            ].join(' ')
          }
        >
          {({ isActive }) => (
            <>
              <Icon
                className={[
                  'h-[18px] w-[18px] shrink-0 transition-colors',
                  isActive ? 'text-[#faf8f5]' : 'text-[#72706b]',
                ].join(' ')}
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span className="truncate">{item.label}</span>
            </>
          )}
        </NavLink>
      </li>
    );
  };

  const renderCompactNavLink = (item: NavItem) => {
    const Icon = item.icon;
    return (
      <li key={item.to} className="flex justify-center">
        <NavLink
          to={item.to}
          title={item.label}
          aria-label={item.label}
          onMouseEnter={() => preloadRoute(item.to)}
          onFocus={() => preloadRoute(item.to)}
          className={({ isActive }) =>
            [
              'flex h-10 w-10 items-center justify-center rounded-[12px] transition-colors',
              isActive
                ? 'bg-[#016a71] text-[#faf8f5]'
                : 'text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]',
            ].join(' ')
          }
        >
          {({ isActive }) => (
            <Icon
              className={[
                'h-[18px] w-[18px] transition-colors',
                isActive ? 'text-[#faf8f5]' : 'text-[#72706b]',
              ].join(' ')}
              strokeWidth={1.75}
              aria-hidden="true"
            />
          )}
        </NavLink>
      </li>
    );
  };

  const sidebarContent = (
    <div className="flex h-full flex-col bg-[#f4f1ea]">
      {/* Brand Header */}
      <div className="flex items-center justify-between px-5 py-5">
        <Link
          to="/topics"
          onClick={() => setMobileMenuOpen(false)}
          className="flex items-center gap-2.5 text-[#27251e] focus:outline-none"
        >
          <Feather
            className="h-5 w-5 shrink-0 text-[#27251e]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <span className="text-[16px] leading-[1.5] font-medium text-[#27251e]">
            ContentForge
          </span>
        </Link>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => toggleRailCollapsed(true)}
            title="收起侧边导航栏"
            aria-label="收起侧边导航栏"
            className="hidden rounded-[6px] p-1.5 text-[#72706b] transition-colors hover:bg-[#ece8df] hover:text-[#27251e] lg:inline-flex"
          >
            <PanelLeftClose className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => setMobileMenuOpen(false)}
            aria-label="关闭导航菜单"
            className="rounded-[6px] p-1.5 text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e] lg:hidden"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Creator Navigation */}
      <nav
        aria-label="主导航"
        className="flex-1 space-y-6 overflow-y-auto px-3 py-2"
      >
        <ul className="space-y-1">{PRIMARY_NAV_ITEMS.map(renderNavLink)}</ul>

        <div className="space-y-1.5">
          <SectionLabel className="px-3">素材与结构</SectionLabel>
          <ul className="space-y-1">{ASSET_NAV_ITEMS.map(renderNavLink)}</ul>
        </div>
      </nav>

      {/* Quiet Footer: Weekly Goal + Whisper Status */}
      <div className="space-y-3 border-t border-[#d1d1cd] px-4 py-4">
        {editingTarget ? (
          <div className="space-y-2 rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] p-2.5">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[12px] leading-[1.43] font-medium text-[#27251e]">
                设置每周目标
              </span>
              <button
                type="button"
                onClick={closeTargetEditor}
                disabled={savingTarget}
                aria-label="取消修改每周目标"
                className="rounded-[6px] p-1 text-[#92918b] transition-colors hover:bg-[#ece8df] hover:text-[#27251e] disabled:opacity-50"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => stepDraftTarget(-1)}
                disabled={savingTarget || (parsedDraftTarget !== null && parsedDraftTarget <= MIN_WEEKLY_TARGET)}
                aria-label="减少每周目标"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] border border-[#d1d1cd] bg-[#faf8f5] text-[#27251e] transition-colors hover:bg-[#ece8df] disabled:opacity-45"
              >
                <Minus className="h-3 w-3" />
              </button>
              <input
                type="number"
                min={MIN_WEEKLY_TARGET}
                max={MAX_WEEKLY_TARGET}
                step={1}
                value={draftTargetInput}
                disabled={savingTarget}
                autoFocus
                onChange={(e) => {
                  setDraftTargetInput(e.target.value);
                  setTargetError(null);
                }}
                onKeyDown={handleTargetInputKeyDown}
                aria-label="每周目标篇数"
                className="h-7 w-full min-w-0 rounded-[8px] border border-[#d1d1cd] bg-[#faf8f5] px-2 text-center text-[13px] font-medium tabular-nums text-[#27251e] focus:border-[#016a71]/60 focus:outline-none focus:ring-2 focus:ring-[#016a71]/15"
              />
              <button
                type="button"
                onClick={() => stepDraftTarget(1)}
                disabled={savingTarget || (parsedDraftTarget !== null && parsedDraftTarget >= MAX_WEEKLY_TARGET)}
                aria-label="增加每周目标"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] border border-[#d1d1cd] bg-[#faf8f5] text-[#27251e] transition-colors hover:bg-[#ece8df] disabled:opacity-45"
              >
                <Plus className="h-3 w-3" />
              </button>
              <button
                type="button"
                onClick={() => void handleSaveTarget()}
                disabled={savingTarget}
                className="inline-flex h-7 shrink-0 items-center justify-center gap-1 rounded-[8px] bg-[#27251e] px-2.5 text-[12px] font-medium text-[#faf8f5] transition-colors hover:bg-[#27251e]/90 disabled:opacity-50"
              >
                {savingTarget ? (
                  <Loader2 className="h-3 w-3 animate-spin" />
                ) : (
                  '保存'
                )}
              </button>
            </div>

            <div className="flex items-center gap-1">
              {WEEKLY_TARGET_PRESETS.map((preset) => {
                const isSelected = parsedDraftTarget === preset;
                return (
                  <button
                    key={preset}
                    type="button"
                    disabled={savingTarget}
                    onClick={() => {
                      setDraftTargetInput(String(preset));
                      setTargetError(null);
                    }}
                    className={[
                      'flex-1 rounded-full border px-1.5 py-0.5 text-[11px] font-normal tabular-nums transition-colors',
                      isSelected
                        ? 'border-[#016a71] bg-[#016a71] text-[#faf8f5]'
                        : 'border-[#d1d1cd] bg-[#faf8f5] text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]',
                    ].join(' ')}
                  >
                    {preset} 篇
                  </button>
                );
              })}
            </div>

            {targetError ? (
              <p className="text-[11px] leading-[1.4] font-normal text-[#9a3412]">
                {targetError}
              </p>
            ) : null}
          </div>
        ) : (
          <div className="space-y-1.5 px-1.5 py-1">
            <div className="flex items-center justify-between gap-2 text-[12px] leading-[1.43]">
              <Link
                to="/articles"
                onClick={() => setMobileMenuOpen(false)}
                className="font-normal text-[#72706b] transition-colors hover:text-[#27251e]"
              >
                本周已发
              </Link>
              <button
                type="button"
                onClick={openTargetEditor}
                title="点击修改每周发布目标"
                aria-label="修改每周发布目标"
                className="group inline-flex items-center gap-1 rounded-[6px] px-1.5 py-0.5 font-medium tabular-nums text-[#27251e] transition-colors hover:bg-[#ece8df]"
              >
                <span>
                  {weeklyGoal.published} / {weeklyGoal.target} 篇
                </span>
                <Pencil
                  className="h-3 w-3 text-[#92918b] opacity-0 transition-opacity group-hover:opacity-100"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
              </button>
            </div>
            <Link
              to="/articles"
              onClick={() => setMobileMenuOpen(false)}
              className="block py-0.5"
              aria-label="查看稿件与复盘"
            >
              <div className="h-[3px] w-full overflow-hidden rounded-full bg-[#d1d1cd]">
                <div
                  className={[
                    'h-full rounded-full transition-all duration-300',
                    weeklyTargetReached ? 'bg-[#016a71]' : 'bg-[#27251e]',
                  ].join(' ')}
                  style={{ width: `${weeklyPercent}%` }}
                />
              </div>
            </Link>
          </div>
        )}

        <button
          type="button"
          onClick={() => void refreshHealth()}
          disabled={health.checking}
          title={`${statusTooltip}（点击刷新）`}
          aria-label={`${statusTooltip}（点击刷新）`}
          className="flex w-full items-center gap-2 rounded-[8px] px-1.5 py-1 text-left transition-colors hover:bg-[#ece8df] disabled:opacity-60"
        >
          <span
            className={[
              'h-1.5 w-1.5 shrink-0 rounded-full',
              statusDotClass,
            ].join(' ')}
            aria-hidden="true"
          />
          <span className="truncate text-[12px] leading-[1.43] font-normal text-[#72706b]">
            {statusLabel}
          </span>
        </button>
      </div>
    </div>
  );

  const compactSidebarContent = (
    <div className="flex h-full flex-col items-center bg-[#f4f1ea] py-4">
      <Link
        to="/topics"
        title="ContentForge"
        aria-label="ContentForge 首页"
        className="flex h-9 w-9 items-center justify-center rounded-[10px] text-[#27251e] transition-colors hover:bg-[#ece8df]"
      >
        <Feather className="h-5 w-5" strokeWidth={1.75} aria-hidden="true" />
      </Link>

      <button
        type="button"
        onClick={() => toggleRailCollapsed(false)}
        title="展开导航栏"
        aria-label="展开导航栏"
        className="mt-2 flex h-8 w-8 items-center justify-center rounded-[8px] text-[#72706b] transition-colors hover:bg-[#ece8df] hover:text-[#27251e]"
      >
        <PanelLeftOpen className="h-4 w-4" />
      </button>

      <nav aria-label="紧凑导航" className="mt-4 flex-1 space-y-2 overflow-y-auto px-1">
        <ul className="space-y-1.5">{PRIMARY_NAV_ITEMS.map(renderCompactNavLink)}</ul>
        <div className="mx-auto my-2 w-6 border-t border-[#d1d1cd]" />
        <ul className="space-y-1.5">{ASSET_NAV_ITEMS.map(renderCompactNavLink)}</ul>
      </nav>

      <div className="flex flex-col items-center gap-3 border-t border-[#d1d1cd] pt-3">
        <button
          type="button"
          onClick={() => {
            toggleRailCollapsed(false);
            openTargetEditor();
          }}
          title={`本周已发 ${weeklyGoal.published} / ${weeklyGoal.target} 篇（点击展开修改目标）`}
          aria-label="展开并修改每周发布目标"
          className="rounded-[8px] border border-[#d1d1cd] bg-[#fdfbfa] px-1.5 py-1 text-[11px] font-medium tabular-nums text-[#27251e] transition-colors hover:bg-[#ece8df]"
        >
          {weeklyGoal.published}/{weeklyGoal.target}
        </button>

        <button
          type="button"
          onClick={() => void refreshHealth()}
          title={statusTooltip}
          aria-label={statusTooltip}
          className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-[#ece8df]"
        >
          <span className={`h-2 w-2 rounded-full ${statusDotClass}`} />
        </button>
      </div>
    </div>
  );

  return (
    <div
      className={[
        'bg-[#faf8f5] text-[#27251e] font-normal',
        isStudio ? 'min-h-screen lg:h-screen lg:overflow-hidden' : 'min-h-screen',
      ].join(' ')}
    >
      {/* Desktop Fixed Left Rail (Hidden completely in Studio Focus mode, 60px collapsed or 248px expanded) */}
      {!isStudioFocus && (
        <aside
          className={[
            'hidden lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:flex lg:flex-col lg:border-r lg:border-[#d1d1cd] transition-[width] duration-150',
            railCollapsed ? 'lg:w-[60px]' : 'lg:w-[248px]',
          ].join(' ')}
        >
          {railCollapsed ? compactSidebarContent : sidebarContent}
        </aside>
      )}

      {/* Mobile Top Bar (Hidden in Studio Focus mode so dedicated editor commands stay unobstructed) */}
      {!isStudioFocus && (
        <div className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-[#d1d1cd] bg-[#f4f1ea] px-4 lg:hidden">
          <Link
            to="/topics"
            className="flex items-center gap-2 text-[#27251e]"
          >
            <Feather
              className="h-4 w-4 text-[#27251e]"
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span className="text-[16px] leading-[1.5] font-medium text-[#27251e]">
              ContentForge
            </span>
          </Link>
          <button
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="打开导航菜单"
            className="rounded-[6px] p-2 text-[#72706b] hover:bg-[#ece8df] hover:text-[#27251e]"
          >
            <Menu className="h-5 w-5" />
          </button>
        </div>
      )}

      {/* Mobile Drawer */}
      {mobileMenuOpen ? (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div
            className="fixed inset-0 bg-[#27251e]/25"
            onClick={() => setMobileMenuOpen(false)}
            aria-hidden="true"
          />
          <aside className="fixed inset-y-0 left-0 z-50 w-[248px] border-r border-[#d1d1cd]">
            {sidebarContent}
          </aside>
        </div>
      ) : null}

      {/* Main Content Canvas */}
      <main
        className={[
          'bg-[#faf8f5] transition-[padding] duration-150',
          isStudio
            ? 'flex min-h-[calc(100vh-3.5rem)] flex-col lg:h-screen lg:min-h-0 lg:overflow-hidden'
            : 'min-h-screen',
          isStudioFocus
            ? 'h-screen overflow-hidden lg:pl-0'
            : railCollapsed
              ? 'lg:pl-[60px]'
              : 'lg:pl-[248px]',
        ].join(' ')}
      >
        {isStudio ? (
          <div className="flex h-full min-h-0 w-full flex-1 flex-col">
            {children}
          </div>
        ) : (
          <div className="mx-auto w-full max-w-[900px] px-6 py-8">
            {children}
          </div>
        )}
      </main>
    </div>
  );
}
