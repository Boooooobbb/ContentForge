import { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from '@/shared/layout/AppShell';
import { TeamLogin } from '@/shared/layout/TeamLogin';
import {
  loadArticlesPage,
  loadSourcesPage,
  loadStudioPage,
  loadTemplatesPage,
  loadTopicsPage,
} from '@/routes';

const SourcesPage = lazy(() =>
  loadSourcesPage().then((mod) => ({ default: mod.SourcesPage }))
);
const TopicsPage = lazy(() =>
  loadTopicsPage().then((mod) => ({ default: mod.TopicsPage }))
);
const TemplatesPage = lazy(() =>
  loadTemplatesPage().then((mod) => ({ default: mod.TemplatesPage }))
);
const StudioPage = lazy(() =>
  loadStudioPage().then((mod) => ({ default: mod.StudioPage }))
);
const ArticlesPage = lazy(() =>
  loadArticlesPage().then((mod) => ({ default: mod.ArticlesPage }))
);

function RouteLoadingFallback() {
  return (
    <div className="flex min-h-[240px] items-center justify-center text-[14px] text-[#72706b]">
      正在加载板块…
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <TeamLogin>
        <Workspace />
      </TeamLogin>
    </BrowserRouter>
  );
}

function Workspace() {
  return (
    <AppShell>
      <Suspense fallback={<RouteLoadingFallback />}>
        <Routes>
          <Route path="/" element={<Navigate to="/topics" replace />} />
          <Route path="/sources" element={<SourcesPage />} />
          <Route path="/topics" element={<TopicsPage />} />
          <Route path="/templates" element={<TemplatesPage />} />
          <Route path="/studio" element={<StudioPage />} />
          <Route path="/articles" element={<ArticlesPage />} />
          <Route path="*" element={<Navigate to="/topics" replace />} />
        </Routes>
      </Suspense>
    </AppShell>
  );
}

export default App;
