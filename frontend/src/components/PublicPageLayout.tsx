import React from 'react';
import { ArrowLeft, Layers } from 'lucide-react';

interface PublicPageLayoutProps {
  onNavigate: (path: string) => void;
  activePath: string;
  children: React.ReactNode;
}

export const PublicPageLayout: React.FC<PublicPageLayoutProps> = ({
  onNavigate,
  activePath,
  children,
}) => {
  const navLinks = [
    { path: '/docs', label: 'Docs' },
    { path: '/security', label: 'Security' },
    { path: '/privacy', label: 'Privacy' },
    { path: '/terms', label: 'Terms' },
    { path: '/contact', label: 'Contact' },
  ];

  return (
    <div
      style={{ zoom: 1.1 }}
      className="min-h-screen bg-[#09090B] text-zinc-100 flex flex-col font-sans selection:bg-white/20 selection:text-white"
    >
      {/* Top Navigation */}
      <header className="sticky top-0 z-40 w-full bg-[#09090B]/90 backdrop-blur-md border-b border-white/[0.08] px-6 lg:px-14 py-4">
        <div className="max-w-[1240px] mx-auto flex items-center justify-between gap-4">
          <div className="flex items-center space-x-6">
            <button
              type="button"
              onClick={() => onNavigate('/homepage')}
              className="flex items-center space-x-2.5 group active:scale-[0.97] transition-transform"
            >
              <div className="w-7 h-7 rounded-[6px] bg-[#16161A] border border-white/[0.12] flex items-center justify-center text-zinc-100">
                <Layers className="w-4 h-4" />
              </div>
              <span className="font-semibold text-sm tracking-tight text-white">
                SyncState
              </span>
            </button>

            <nav className="hidden md:flex items-center space-x-5 text-xs font-medium">
              {navLinks.map((item) => (
                <button
                  key={item.path}
                  type="button"
                  onClick={() => onNavigate(item.path)}
                  className={`transition-colors active:scale-[0.97] ${
                    activePath === item.path
                      ? 'text-white'
                      : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </nav>
          </div>

          <div className="flex items-center space-x-3">
            <button
              type="button"
              onClick={() => onNavigate('/homepage')}
              className="flex items-center space-x-1.5 text-xs text-zinc-400 hover:text-white px-3 py-1.5 rounded-full bg-[#16161A] hover:bg-[#1E1E24] border border-white/[0.08] transition active:scale-[0.97]"
            >
              <ArrowLeft className="w-3.5 h-3.5" />
              <span>Home</span>
            </button>
            <button
              type="button"
              onClick={() => onNavigate('/auth')}
              className="px-4 py-1.5 rounded-full bg-white hover:bg-zinc-200 text-black text-xs font-medium transition active:scale-[0.97]"
            >
              Open App
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 w-full">{children}</main>

      {/* Footer */}
      <footer className="border-t border-white/[0.08] bg-[#09090B] py-10 px-6 lg:px-14 text-xs text-zinc-500">
        <div className="max-w-[1240px] mx-auto flex flex-col md:flex-row items-start md:items-center justify-between gap-6">
          <div className="flex items-center space-x-2.5">
            <span className="font-semibold text-zinc-200">SyncState</span>
            <span>·</span>
            <span>Meeting governance for engineering teams</span>
          </div>

          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 font-mono">
            {navLinks.map((item) => (
              <button
                key={item.path}
                type="button"
                onClick={() => onNavigate(item.path)}
                className={`transition active:scale-[0.97] ${
                  activePath === item.path ? 'text-zinc-200' : 'hover:text-zinc-200'
                }`}
              >
                {item.label}
              </button>
            ))}
            <button
              type="button"
              onClick={() => onNavigate('/login')}
              className="hover:text-zinc-200 transition active:scale-[0.97]"
            >
              Log in
            </button>
          </div>
        </div>
      </footer>
    </div>
  );
};
