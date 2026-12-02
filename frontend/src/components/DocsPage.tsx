import React, { useState } from 'react';
import { PublicPageLayout } from './PublicPageLayout';

interface DocsPageProps {
  onNavigate: (path: string) => void;
}

const DOC_SECTIONS = [
  { id: 'overview', label: '1. Overview' },
  { id: 'quickstart', label: '2. Quickstart Guide' },
  { id: 'memory-ledger', label: '3. Memory Ledger' },
  { id: 'conflicts', label: '4. Conflict Detection' },
  { id: 'live-listener', label: '5. Live Voice Listener' },
  { id: 'lineage-github', label: '6. Action Lineage & GitHub' },
  { id: 'shortcuts', label: '7. Shortcuts & Modes' },
] as const;

export const DocsPage: React.FC<DocsPageProps> = ({ onNavigate }) => {
  const [activeId, setActiveId] = useState<string>('overview');

  const scrollToSection = (id: string) => {
    setActiveId(id);
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  return (
    <PublicPageLayout onNavigate={onNavigate} activePath="/docs">
      <div className="max-w-[1240px] mx-auto px-6 lg:px-14 py-12 lg:py-16 grid grid-cols-1 lg:grid-cols-12 gap-10">
        {/* Sidebar Navigation */}
        <aside className="lg:col-span-3">
          <div className="lg:sticky lg:top-24 border border-white/[0.08] rounded-xl bg-[#0F0F12] p-4 space-y-1">
            <div className="text-[11px] font-mono uppercase tracking-[0.08em] text-zinc-500 px-2.5 pb-2">
              Documentation
            </div>
            {DOC_SECTIONS.map((sec) => (
              <button
                key={sec.id}
                type="button"
                onClick={() => scrollToSection(sec.id)}
                className={`w-full text-left px-2.5 py-1.5 rounded-[6px] text-xs transition active:scale-[0.98] ${
                  activeId === sec.id
                    ? 'bg-white/[0.08] text-white font-medium'
                    : 'text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.03]'
                }`}
              >
                {sec.label}
              </button>
            ))}
          </div>
        </aside>

        {/* Main Documentation Content */}
        <article className="lg:col-span-9 max-w-[780px] space-y-12">
          {/* Header */}
          <header className="pb-8 border-b border-white/[0.08]">
            <div className="text-[11px] font-mono uppercase tracking-[0.08em] text-zinc-500 mb-3">
              Product Guide · Reference
            </div>
            <h1 className="text-3xl sm:text-5xl font-extrabold text-white tracking-[-0.035em] leading-[1.08]">
              SyncState Documentation
            </h1>
            <p className="text-base text-zinc-400 mt-4 leading-relaxed">
              Everything you need to know about turning engineering meetings into a searchable decision logbook, catching conflicting plans early, and creating clean GitHub issues.
            </p>
          </header>

          {/* 1. Overview */}
          <section id="overview" className="scroll-mt-24 space-y-3">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              1. What is SyncState?
            </h2>
            <p className="text-sm text-zinc-400 leading-relaxed">
              In fast-moving teams, decisions get buried in hour-long video calls and chat threads. Two weeks later, someone accidentally suggests reversing an agreed database, moving a release freeze, or reassigning a task someone else already owns.
            </p>
            <p className="text-sm text-zinc-400 leading-relaxed">
              SyncState solves this in three simple steps: it reads or listens to your meetings, remembers what your team already agreed on, and checks every new proposal against that history before tasks are sent to GitHub.
            </p>
          </section>

          {/* 2. Quickstart */}
          <section id="quickstart" className="scroll-mt-24 pt-8 border-t border-white/[0.08] space-y-4">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              2. Quickstart Guide
            </h2>
            <div className="border border-white/[0.08] rounded-xl bg-[#0F0F12] divide-y divide-white/[0.08]">
              <div className="p-5">
                <div className="text-[11px] font-mono text-zinc-500 mb-1">Step 01</div>
                <h3 className="text-sm font-semibold text-white mb-1">Open your workspace</h3>
                <p className="text-sm text-zinc-400 leading-relaxed">
                  Create an account or sign in. Every workspace keeps its own isolated set of meetings, decisions, and tasks.
                </p>
              </div>
              <div className="p-5">
                <div className="text-[11px] font-mono text-zinc-500 mb-1">Step 02</div>
                <h3 className="text-sm font-semibold text-white mb-1">Add a meeting</h3>
                <p className="text-sm text-zinc-400 leading-relaxed">
                  Click <strong className="text-zinc-200 font-medium">Ingest Meeting</strong> (<code className="font-mono text-xs text-zinc-300">⌘I</code>) to upload a transcript (`.vtt`, `.srt`, `.txt`, `.json`) or audio file, paste meeting notes, or open <strong className="text-zinc-200 font-medium">Live Listener</strong> (<code className="font-mono text-xs text-zinc-300">⌘L</code>) to transcribe a live call.
                </p>
              </div>
              <div className="p-5">
                <div className="text-[11px] font-mono text-zinc-500 mb-1">Step 03</div>
                <h3 className="text-sm font-semibold text-white mb-1">Review &amp; commit to GitHub</h3>
                <p className="text-sm text-zinc-400 leading-relaxed">
                  Inspect extracted decisions and tasks on the right panel. If SyncState spots a conflict with an older meeting, resolve it first, then click <strong className="text-zinc-200 font-medium">Commit Staged Items</strong> (<code className="font-mono text-xs text-zinc-300">⌘↵</code>) to save to memory and dispatch GitHub issues.
                </p>
              </div>
            </div>
          </section>

          {/* 3. Memory Ledger */}
          <section id="memory-ledger" className="scroll-mt-24 pt-8 border-t border-white/[0.08] space-y-3">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              3. Memory Ledger
            </h2>
            <p className="text-sm text-zinc-400 leading-relaxed">
              The <strong className="text-zinc-200 font-medium">Memory Ledger</strong> is your team&apos;s searchable logbook of past decisions stored in your workspace&apos;s SQLite database. Every entry records:
            </p>
            <ul className="list-disc pl-5 text-sm text-zinc-400 space-y-1.5 leading-relaxed">
              <li>What was decided (e.g., &quot;Use PostgreSQL for primary storage&quot;).</li>
              <li>Who said it, which meeting it came from, and the exact spoken quote.</li>
              <li>Whether the decision is active or was later superseded by a newer agreement.</li>
            </ul>
            <p className="text-sm text-zinc-400 leading-relaxed">
              Clicking any decision or action item inside the workspace jumps directly to the exact line in the transcript where it was spoken.
            </p>
          </section>

          {/* 4. Conflict Detection */}
          <section id="conflicts" className="scroll-mt-24 pt-8 border-t border-white/[0.08] space-y-4">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              4. Conflict Detection
            </h2>
            <p className="text-sm text-zinc-400 leading-relaxed">
              Whenever you ingest a meeting, SyncState checks new proposals against your Memory Ledger and flags five common types of team drift:
            </p>
            <div className="border border-white/[0.08] rounded-xl bg-[#0F0F12] divide-y divide-white/[0.08] text-sm">
              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
                <span className="font-medium text-zinc-100">Tech Stack Reversal</span>
                <span className="text-zinc-400 text-xs sm:text-sm">Switching databases, frameworks, or core tools without an agreed migration plan.</span>
              </div>
              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
                <span className="font-medium text-zinc-100">Timeline Slip</span>
                <span className="text-zinc-400 text-xs sm:text-sm">Moving a release freeze or launch date that conflicts with an earlier commitment.</span>
              </div>
              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
                <span className="font-medium text-zinc-100">Contract Inversion</span>
                <span className="text-zinc-400 text-xs sm:text-sm">Changing an API format (like REST to gRPC) after teams agreed on a standard.</span>
              </div>
              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
                <span className="font-medium text-zinc-100">Dependency Deadlock</span>
                <span className="text-zinc-400 text-xs sm:text-sm">Scheduling a task (like load testing) before its prerequisite feature is due.</span>
              </div>
              <div className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-1">
                <span className="font-medium text-zinc-100">Owner Dispute</span>
                <span className="text-zinc-400 text-xs sm:text-sm">Assigning the same feature to two different people without an explicit handoff.</span>
              </div>
            </div>
            <p className="text-sm text-zinc-400 leading-relaxed">
              While any conflict remains unresolved, the commit bar stays locked so contradictory tasks cannot slip into GitHub by accident. You can choose to <strong className="text-zinc-200 font-medium">Override Past Decision</strong>, <strong className="text-zinc-200 font-medium">Edit Proposed Stance</strong>, or <strong className="text-zinc-200 font-medium">Dismiss</strong>.
            </p>
          </section>

          {/* 5. Live Voice Listener */}
          <section id="live-listener" className="scroll-mt-24 pt-8 border-t border-white/[0.08] space-y-3">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              5. Live Voice Listener
            </h2>
            <p className="text-sm text-zinc-400 leading-relaxed">
              Open <strong className="text-zinc-200 font-medium">Live Listener</strong> (<code className="font-mono text-xs text-zinc-300">⌘L</code>) during a call to capture speech directly from your browser microphone. You can tag who is speaking in real time using speaker chips, and SyncState automatically filters out casual small talk before extracting tasks.
            </p>
          </section>

          {/* 6. Action Lineage & GitHub */}
          <section id="lineage-github" className="scroll-mt-24 pt-8 border-t border-white/[0.08] space-y-3">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              6. Action Lineage &amp; GitHub Dispatch
            </h2>
            <p className="text-sm text-zinc-400 leading-relaxed">
              Tasks don&apos;t disappear after one meeting. <strong className="text-zinc-200 font-medium">Action Lineage</strong> tracks when a task was created, handed off to another teammate, or marked completed in a follow-up meeting.
            </p>
            <p className="text-sm text-zinc-400 leading-relaxed">
              When you commit approved tasks, SyncState formats them into clean GitHub issues with assignee details, deadlines, and the original meeting quote.
            </p>
          </section>

          {/* 7. Shortcuts & Settings */}
          <section id="shortcuts" className="scroll-mt-24 pt-8 border-t border-white/[0.08] space-y-4">
            <h2 className="text-xl font-semibold text-white tracking-[-0.02em]">
              7. Keyboard Shortcuts &amp; Execution Modes
            </h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs font-mono">
              <div className="p-3.5 rounded-[8px] bg-[#0F0F12] border border-white/[0.08] flex items-center justify-between">
                <span className="text-zinc-300 font-sans">Command Palette</span>
                <kbd className="px-2 py-0.5 rounded bg-white/[0.06] text-zinc-200">⌘K / Ctrl+K</kbd>
              </div>
              <div className="p-3.5 rounded-[8px] bg-[#0F0F12] border border-white/[0.08] flex items-center justify-between">
                <span className="text-zinc-300 font-sans">Ingest Meeting</span>
                <kbd className="px-2 py-0.5 rounded bg-white/[0.06] text-zinc-200">⌘I / Ctrl+I</kbd>
              </div>
              <div className="p-3.5 rounded-[8px] bg-[#0F0F12] border border-white/[0.08] flex items-center justify-between">
                <span className="text-zinc-300 font-sans">Open Live Listener</span>
                <kbd className="px-2 py-0.5 rounded bg-white/[0.06] text-zinc-200">⌘L / Ctrl+L</kbd>
              </div>
              <div className="p-3.5 rounded-[8px] bg-[#0F0F12] border border-white/[0.08] flex items-center justify-between">
                <span className="text-zinc-300 font-sans">Commit &amp; Dispatch</span>
                <kbd className="px-2 py-0.5 rounded bg-white/[0.06] text-zinc-200">⌘↵ / Ctrl+Enter</kbd>
              </div>
            </div>
            <p className="text-sm text-zinc-400 leading-relaxed">
              In <strong className="text-zinc-200 font-medium">Settings</strong> (requires sign-in), you can switch between <strong className="text-zinc-200 font-medium">Mock Mode</strong> (safe offline/demo ticket simulation) and <strong className="text-zinc-200 font-medium">Live API Mode</strong> (using your own Google Gemini API key and GitHub Personal Access Token). For production hosting, mount a persistent disk at <code className="font-mono text-xs text-zinc-300">DATABASE_PATH</code> so records persist across server restarts.
            </p>
          </section>
        </article>
      </div>
    </PublicPageLayout>
  );
};
