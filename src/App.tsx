import {useEffect, useState} from 'react';
import {
  Activity,
  BarChart3,
  Bot,
  Database,
  FileWarning,
  FolderGit2,
  GitPullRequest,
  LayoutDashboard,
  LogOut,
  Menu,
  SearchCode,
  Settings,
  Wrench,
  X,
} from 'lucide-react';
import {AuthGate} from './components/AuthGate';
import {ActivityLogsPage} from './components/pages/ActivityLogsPage';
import {AiModelPage} from './components/pages/AiModelPage';
import {CodeReviewsPage} from './components/pages/CodeReviewsPage';
import {DatasetsPage} from './components/pages/DatasetsPage';
import {EvaluationPage} from './components/pages/EvaluationPage';
import {FindingsPage} from './components/pages/FindingsPage';
import {OverviewPage} from './components/pages/OverviewPage';
import {PatchTestingPage} from './components/pages/PatchTestingPage';
import {PullRequestsPage} from './components/pages/PullRequestsPage';
import {RepositoriesPage} from './components/pages/RepositoriesPage';
import {SettingsPage} from './components/pages/SettingsPage';
import {apiFetch, setAuthToken} from './lib/api';
import type {AuthUser, InfraStatus, NavSection} from './types';

const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  icon: typeof LayoutDashboard;
}> = [
  {id: 'overview', label: 'Overview', icon: LayoutDashboard},
  {id: 'repositories', label: 'Repositories', icon: FolderGit2},
  {id: 'reviews', label: 'Code Reviews', icon: SearchCode},
  {id: 'pull-requests', label: 'Pull Requests', icon: GitPullRequest},
  {id: 'findings', label: 'Findings', icon: FileWarning},
  {id: 'patches', label: 'Patch Testing', icon: Wrench},
  {id: 'models', label: 'AI Model', icon: Bot},
  {id: 'datasets', label: 'Datasets', icon: Database},
  {id: 'evaluation', label: 'Evaluation', icon: BarChart3},
  {id: 'activity', label: 'Activity Logs', icon: Activity},
  {id: 'settings', label: 'Settings', icon: Settings},
];

export default function App() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [activeNav, setActiveNav] = useState<NavSection>('overview');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [status, setStatus] = useState<InfraStatus | null>(null);

  useEffect(() => {
    apiFetch<InfraStatus>('/api/status')
      .then((res) => setStatus(res))
      .catch(() => undefined);
  }, [user]);

  const handleLogout = async () => {
    try {
      await apiFetch('/api/auth/logout', {method: 'POST'});
    } catch {
      // Ignore logout network error
    }
    setAuthToken(null);
    setUser(null);
    setActiveNav('overview');
  };

  if (!user) {
    return <AuthGate onAuthenticated={(u) => setUser(u)} />;
  }

  const activeMeta = NAV_ITEMS.find((i) => i.id === activeNav) || NAV_ITEMS[0];

  return (
    <div className="min-h-screen flex bg-[#090D16] text-slate-100">
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/60 lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* 11-Item Dark-First Sidebar */}
      <aside
        className={`fixed lg:sticky top-0 left-0 z-40 h-screen w-60 shrink-0 bg-[#0C121D] border-r border-slate-800 flex flex-col justify-between transition-transform duration-200 lg:translate-x-0 ${
          mobileMenuOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="overflow-y-auto">
          <div className="h-14 px-5 border-b border-slate-800 flex items-center justify-between">
            <span className="font-semibold text-[15px] tracking-tight text-white whitespace-nowrap shrink-0">
              CodeSarthi
            </span>
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              className="lg:hidden p-1 text-slate-400 hover:text-white cursor-pointer"
              aria-label="Close menu"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <nav className="p-3 space-y-0.5" aria-label="Primary navigation">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = activeNav === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    setActiveNav(item.id);
                    setMobileMenuOpen(false);
                  }}
                  className={`w-full flex items-center gap-2.5 px-3 py-2 text-[13px] rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                    active
                      ? 'bg-blue-600/15 text-blue-400 font-medium'
                      : 'text-slate-400 hover:bg-slate-800/60 hover:text-slate-200'
                  }`}
                >
                  <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-blue-400' : 'text-slate-500'}`} />
                  {item.label}
                </button>
              );
            })}
          </nav>
        </div>

        <div className="p-4 border-t border-slate-800 space-y-2.5">
          <div className="text-xs">
            <div className="font-medium text-slate-200 truncate">{user.fullName}</div>
            <div className="text-slate-500 truncate">{user.email}</div>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs text-slate-300 bg-[#151D2E] border border-slate-700 hover:bg-slate-800 rounded-md cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            Sign Out
          </button>
        </div>
      </aside>

      {/* Main Area */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="sticky top-0 z-20 h-14 bg-[#0C121D]/95 backdrop-blur border-b border-slate-800 px-5 lg:px-7 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden p-1.5 -ml-1.5 text-slate-400 hover:text-white cursor-pointer"
              aria-label="Open menu"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="flex items-center gap-2 text-sm min-w-0">
              <span className="text-slate-500 whitespace-nowrap">CodeSarthi</span>
              <span className="text-slate-700">/</span>
              <span className="font-medium text-white truncate">{activeMeta.label}</span>
            </div>
          </div>

          <div className="flex items-center gap-4 text-xs text-slate-400 shrink-0">
            <span className="hidden sm:inline whitespace-nowrap">
              GitHub: {status?.githubTokenConfigured ? 'token connected' : 'public API mode'}
            </span>
            <span className="hidden md:inline whitespace-nowrap">
              Model: {status?.vllmConfigured ? 'vLLM connected' : 'dev AST engine'}
            </span>
          </div>
        </header>

        <main className="flex-1 p-5 lg:p-7 max-w-[1400px] w-full mx-auto">
          {activeNav === 'overview' && <OverviewPage onNavigate={setActiveNav} />}
          {activeNav === 'repositories' && <RepositoriesPage />}
          {activeNav === 'reviews' && <CodeReviewsPage />}
          {activeNav === 'pull-requests' && <PullRequestsPage onReviewCompleted={setActiveNav} />}
          {activeNav === 'findings' && <FindingsPage onPatchCreated={setActiveNav} />}
          {activeNav === 'patches' && <PatchTestingPage status={status} />}
          {activeNav === 'models' && <AiModelPage />}
          {activeNav === 'datasets' && <DatasetsPage />}
          {activeNav === 'evaluation' && <EvaluationPage />}
          {activeNav === 'activity' && <ActivityLogsPage />}
          {activeNav === 'settings' && (
            <SettingsPage user={user} status={status} onUserUpdated={setUser} />
          )}
        </main>
      </div>
    </div>
  );
}
