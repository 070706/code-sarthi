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
  {id: 'patches', label: 'Patches', icon: Wrench},
  {id: 'models', label: 'AI Model', icon: Bot},
  {id: 'datasets', label: 'Datasets', icon: Database},
  {id: 'evaluation', label: 'Evaluation', icon: BarChart3},
  {id: 'activity', label: 'Activity', icon: Activity},
  {id: 'settings', label: 'Settings', icon: Settings},
];

export default function App() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [activeNav, setActiveNav] = useState<NavSection>('overview');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [status, setStatus] = useState<InfraStatus | null>(null);
  const [dataVersion, setDataVersion] = useState(0);
  const bumpDataVersion = () => setDataVersion((v) => v + 1);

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
    <div className="min-h-screen flex bg-[#F5F9FF] text-[#0B1220]">
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-30 bg-[#0B1220]/30 backdrop-blur-[1px] lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* White + Neon Blue Sidebar */}
      <aside
        className={`fixed lg:sticky top-0 left-0 z-40 h-screen w-60 shrink-0 bg-white border-r border-[#DCE8FA] flex flex-col justify-between transition-transform duration-200 lg:translate-x-0 ${
          mobileMenuOpen ? 'translate-x-0 shadow-xl' : '-translate-x-full'
        }`}
      >
        <div className="overflow-y-auto">
          <div className="h-14 px-5 border-b border-[#E6EFFC] flex items-center justify-between">
            <button
              type="button"
              onClick={() => setActiveNav('overview')}
              className="font-semibold text-[16px] tracking-tight text-[#0B1220] whitespace-nowrap shrink-0 cursor-pointer flex items-center gap-2"
            >
              <span className="w-2.5 h-2.5 rounded-sm bg-gradient-to-br from-[#0066FF] to-[#00B4FF] shadow-[0_0_10px_rgba(0,140,255,0.65)]" aria-hidden="true" />
              CodeSarthi
            </button>
            <button
              type="button"
              onClick={() => setMobileMenuOpen(false)}
              className="lg:hidden p-1 text-slate-500 hover:text-[#0066FF] cursor-pointer"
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
                  className={`w-full flex items-center gap-2.5 px-3 py-2 text-[13.5px] rounded-lg whitespace-nowrap shrink-0 cursor-pointer ${
                    active
                      ? 'bg-[#EBF3FF] text-[#0055E6] font-semibold shadow-[inset_0_0_0_1px_rgba(0,102,255,0.18)]'
                      : 'text-slate-600 hover:bg-[#F3F8FF] hover:text-[#0B1220]'
                  }`}
                >
                  <Icon className={`w-4 h-4 shrink-0 ${active ? 'text-[#0066FF]' : 'text-slate-400'}`} />
                  {item.label}
                </button>
              );
            })}
          </nav>
        </div>

        <div className="p-4 border-t border-[#E6EFFC] space-y-2.5">
          <div className="text-xs">
            <div className="font-semibold text-[#0B1220] truncate">{user.fullName}</div>
            <div className="text-slate-500 truncate">{user.email}</div>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            Sign Out
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="sticky top-0 z-20 h-14 bg-white/90 backdrop-blur-md border-b border-[#DCE8FA] px-5 lg:px-8 flex items-center justify-between gap-8">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden p-1.5 -ml-1.5 text-slate-500 hover:text-[#0066FF] cursor-pointer"
              aria-label="Open menu"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="flex items-center gap-2 text-sm min-w-0">
              <span className="text-slate-400 whitespace-nowrap">CodeSarthi</span>
              <span className="text-slate-300">/</span>
              <span className="font-semibold text-[#0B1220] truncate">{activeMeta.label}</span>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setActiveNav(activeNav === 'pull-requests' ? 'repositories' : 'pull-requests')}
            className="neon-btn px-3.5 py-1.5 text-xs font-semibold rounded-lg whitespace-nowrap shrink-0 cursor-pointer"
          >
            {activeNav === 'pull-requests' ? 'Repositories' : 'Review PR'}
          </button>
        </header>

        <main className="flex-1 p-5 lg:p-8 max-w-[1380px] w-full mx-auto">
          {activeNav === 'overview' && <OverviewPage onNavigate={setActiveNav} refreshKey={dataVersion} />}
          {activeNav === 'repositories' && <RepositoriesPage />}
          {activeNav === 'reviews' && <CodeReviewsPage refreshKey={dataVersion} />}
          {activeNav === 'pull-requests' && (
            <PullRequestsPage onReviewCompleted={setActiveNav} onDataChanged={bumpDataVersion} />
          )}
          {activeNav === 'findings' && (
            <FindingsPage
              onPatchCreated={setActiveNav}
              refreshKey={dataVersion}
              onDataChanged={bumpDataVersion}
            />
          )}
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
