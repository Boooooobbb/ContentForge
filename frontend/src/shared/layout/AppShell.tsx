import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import {
  Compass,
  Feather,
  FileCheck2,
  LayoutTemplate,
  LogOut,
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  PenTool,
  Rss,
  Settings,
  X,
} from 'lucide-react';
import { ModelSettings } from './ModelSettings';
import { preloadRoute } from '@/routes';
import { apiRequest, checkBackendHealth } from '@/shared/api';
import { SectionLabel } from '@/shared/components/ui';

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
  const [settingsOpen, setSettingsOpen] = useState(false);
  useEffect(() => {
    const open = () => setSettingsOpen(true);
    window.addEventListener('contentforge:open-settings', open);
    return () => window.removeEventListener('contentforge:open-settings', open);
  }, []);
  const [health, setHealth] = useState<HealthState>({
    checking: true,
    online: false,
  });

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
        ? '未配置写作 API'
        : `写作 · ${health.llmModel || health.llmMode || '在线'}`;

  const statusTooltip = health.checking
    ? '正在检测后端服务与模型状态'
    : !health.online
      ? '无法连接后端，请检查网络和服务状态'
      : health.llmConfigured === false
        ? '请在设置中配置写作 API'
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

  const logoutButton = (
    <button
      type="button"
      title="退出登录"
      aria-label="退出登录"
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] text-[#72706b] transition-colors hover:bg-[#ece8df] hover:text-[#016a71]"
      onClick={async () => {
        try {
          await apiRequest('/auth/logout', { method: 'POST' });
          if ('BroadcastChannel' in window) {
            const channel = new BroadcastChannel('contentforge:auth');
            channel.postMessage('logout');
            channel.close();
          }
          window.location.replace('/login');
        } catch {
          window.alert('退出失败，请检查网络后重试。');
        }
      }}
    >
      <LogOut className="h-[18px] w-[18px]" strokeWidth={1.75} />
    </button>
  );

  const settingsButton = (
    <button
      type="button"
      title="设置"
      aria-label="设置"
      aria-haspopup="dialog"
      onClick={() => {
        setMobileMenuOpen(false);
        setSettingsOpen(true);
      }}
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] text-[#72706b] transition-colors hover:bg-[#ece8df] hover:text-[#016a71]"
    >
      <Settings className="h-[18px] w-[18px]" strokeWidth={1.75} />
    </button>
  );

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

      <div className="flex items-center justify-between gap-1 border-t border-[#d1d1cd] p-3">
        <button
          type="button"
          onClick={() => void refreshHealth()}
          disabled={health.checking}
          title={`${statusTooltip}（点击刷新）`}
          aria-label={`${statusTooltip}（点击刷新）`}
          className="flex min-w-0 items-center gap-2 rounded-[8px] px-1.5 py-1 text-left transition-colors hover:bg-[#ece8df] disabled:opacity-60"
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
        <div className="flex">{logoutButton}{settingsButton}</div>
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
          onClick={() => void refreshHealth()}
          title={statusTooltip}
          aria-label={statusTooltip}
          className="flex h-6 w-6 items-center justify-center rounded-full hover:bg-[#ece8df]"
        >
          <span className={`h-2 w-2 rounded-full ${statusDotClass}`} />
        </button>
        {logoutButton}
        {settingsButton}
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
      {settingsOpen && (
        <ModelSettings
          onClose={() => setSettingsOpen(false)}
          onSaved={() => {
            setSettingsOpen(false);
            void refreshHealth();
          }}
        />
      )}
    </div>
  );
}
