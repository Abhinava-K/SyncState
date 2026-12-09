import React from 'react';
import { PublicPageLayout } from './PublicPageLayout';

interface LegalPageProps {
  onNavigate: (path: string) => void;
}

const Section: React.FC<{ title: string; children: React.ReactNode }> = ({ title, children }) => (
  <section className="py-7 border-t border-white/[0.08] space-y-3">
    <h2 className="text-lg font-semibold text-white tracking-[-0.015em]">{title}</h2>
    <div className="text-sm text-zinc-400 leading-relaxed space-y-3">{children}</div>
  </section>
);

export const PrivacyPage: React.FC<LegalPageProps> = ({ onNavigate }) => {
  return (
    <PublicPageLayout onNavigate={onNavigate} activePath="/privacy">
      <article className="max-w-[820px] mx-auto px-6 py-16">
        <div className="mb-10">
          <div className="text-[11px] font-mono uppercase tracking-[0.08em] text-zinc-500 mb-3">
            Legal · Effective December 2, 2026
          </div>
          <h1 className="text-3xl sm:text-5xl font-extrabold text-white tracking-[-0.035em] leading-[1.08]">
            Privacy Policy
          </h1>
          <p className="text-base text-zinc-400 mt-4 leading-relaxed">
            This policy explains what information SyncState collects, how meeting transcripts and audio are processed, and how you can delete your data at any time.
          </p>
        </div>

        <Section title="1. Information We Collect">
          <p>
            We collect only the minimum data required to run your governance workspace:
          </p>
          <ul className="list-disc pl-5 space-y-1.5">
            <li><strong className="text-zinc-200 font-medium">Account Details:</strong> Your name, email address, workspace membership, and a PBKDF2-HMAC-SHA256 password hash (120,000 iterations with a unique 16-byte random salt). Plain-text passwords are never stored.</li>
            <li><strong className="text-zinc-200 font-medium">Meeting Content:</strong> Transcripts you paste or upload (`.vtt`, `.srt`, `.txt`, `.json`), uploaded audio recordings, extracted decisions, action items, and conflict logs.</li>
            <li><strong className="text-zinc-200 font-medium">Optional Speaker Voiceprints (Opt-In Biometrics):</strong> If an administrator explicitly checks biometric consent when renaming a speaker, SyncState stores a mathematical 30-dimensional acoustic voiceprint vector scoped strictly to that workspace (`workspace_id`) so returning speakers can be recognized in future sessions. Raw voice recordings are not retained just to maintain a voiceprint, and any saved voiceprint can be deleted in one click from the transcript Voiceprints menu.</li>
            <li><strong className="text-zinc-200 font-medium">Optional Integration Credentials:</strong> If you enable Live API mode, your Google Gemini API key and GitHub Personal Access Token are stored server-side for your workspace and masked in UI responses.</li>
          </ul>
        </Section>

        <Section title="2. Live Microphone &amp; Browser Audio">
          <p>
            The Live Voice Listener captures audio in your browser and optionally converts audio to 16 kHz mono WAV for speaker clustering and transcription when submitted. Speaker diarization within a single recording assigns anonymous sequential labels (`Speaker 1`, `Speaker 2`, etc.) unless you explicitly opt in to save a named voiceprint for your workspace.
          </p>
        </Section>

        <Section title="3. AI Processing & Third-Party Disclosure">
          <p>
            SyncState supports two execution modes that you control in Settings:
          </p>
          <ul className="list-disc pl-5 space-y-1.5">
            <li><strong className="text-zinc-200 font-medium">Mock / Local Mode:</strong> Transcript parsing, conflict checks, and ticket previews run deterministically without sending data to external AI providers.</li>
            <li><strong className="text-zinc-200 font-medium">Live API Mode:</strong> When you supply a Google Gemini API key, transcript turns or uploaded audio are transmitted over TLS to Google&apos;s Gemini API for diarization, extraction, and contradiction reasoning. When you approve GitHub dispatch with a GitHub token, approved tasks are sent to the GitHub REST API to create issues in your chosen repository.</li>
          </ul>
          <p>
            We never sell your meeting data or use your private workspace transcripts to train third-party advertising models.
          </p>
        </Section>

        <Section title="4. Cookies & Local Browser Storage">
          <p>
            SyncState does not use third-party advertising or cross-site tracking cookies. We use strictly necessary browser `localStorage` entries (`syncstate_token`, `syncstate_user`, and `syncstate_workspace_id`) solely to keep you signed in and remember your active workspace.
          </p>
        </Section>

        <Section title="5. Data Retention &amp; Self-Serve Deletion">
          <p>
            Your workspace data remains stored in your isolated workspace partition (`workspace_id`) until you delete it. Deleting an individual meeting immediately purges its transcript, decisions, action items, conflict logs, acoustic clusters, and any speaker voiceprint derived exclusively from that meeting (or recomputes multi-meeting voiceprints without the deleted meeting&apos;s audio). Clicking <strong className="text-zinc-200 font-medium">Clean Slate</strong> wipes all workspace meetings and all saved speaker voiceprints for your workspace; calling <code className="font-mono text-xs text-zinc-300">DELETE /api/auth/me</code> permanently deletes your account and all owned workspace records and voiceprints, or you can submit a deletion request via our{' '}
            <button
              type="button"
              onClick={() => onNavigate('/contact')}
              className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
            >
              Contact page
            </button>
            . Deleted records are purged from active database tables immediately.
          </p>
        </Section>

        <Section title="6. Children&apos;s Privacy">
          <p>
            SyncState is built for engineering teams and is not directed to children under 16 (or the applicable age of digital consent in your jurisdiction). We do not knowingly collect personal data from minors.
          </p>
        </Section>

        <Section title="7. Contact for Privacy Requests">
          <p>
            For GDPR, CCPA, or data deletion inquiries, contact{' '}
            <span className="font-mono text-zinc-200">privacy@syncstate.dev</span> or use the{' '}
            <button
              type="button"
              onClick={() => onNavigate('/contact')}
              className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
            >
              Contact form
            </button>
            .
          </p>
        </Section>
      </article>
    </PublicPageLayout>
  );
};

export const SecurityPage: React.FC<LegalPageProps> = ({ onNavigate }) => {
  return (
    <PublicPageLayout onNavigate={onNavigate} activePath="/security">
      <article className="max-w-[820px] mx-auto px-6 py-16">
        <div className="mb-10">
          <div className="text-[11px] font-mono uppercase tracking-[0.08em] text-zinc-500 mb-3">
            Security Architecture · Updated December 2, 2026
          </div>
          <h1 className="text-3xl sm:text-5xl font-extrabold text-white tracking-[-0.035em] leading-[1.08]">
            Security Policy
          </h1>
          <p className="text-base text-zinc-400 mt-4 leading-relaxed">
            How SyncState protects meeting transcripts, workspace credentials, institutional decision logs, and downstream GitHub integrations.
          </p>
        </div>

        <Section title="1. Encryption in Transit & at Rest">
          <ul className="list-disc pl-5 space-y-1.5">
            <li><strong className="text-zinc-200 font-medium">In Transit:</strong> All traffic between your browser, the SyncState web client, and the FastAPI backend is encrypted using HTTPS / TLS 1.3. Plain HTTP requests are upgraded automatically.</li>
            <li><strong className="text-zinc-200 font-medium">At Rest:</strong> Production persistent volumes are encrypted at the storage layer using AES-256 disk encryption.</li>
          </ul>
        </Section>

        <Section title="2. Authentication, Signed Tokens & Password Protection">
          <p>
            User passwords are never stored in plain text or reversible encryption. Each account generates a unique 16-byte cryptographic random salt (`os.urandom(16)`), and credentials are stretched using <strong className="text-zinc-200 font-medium">PBKDF2-HMAC-SHA256</strong> (120,000 iterations) and verified with constant-time comparison (`hmac.compare_digest`).
          </p>
          <p>
            Authenticated sessions use <strong className="text-zinc-200 font-medium">HMAC-SHA256 signed bearer tokens</strong> with expiration checks. Protected endpoints (account profile, account deletion, workspace creation, settings, and workspace reset) validate the bearer token signature before processing any request.
          </p>
        </Section>

        <Section title="3. Multi-Tenant Workspace Isolation & Abuse Protection">
          <p>
            Meetings, extracted decisions, action item histories, and conflict records are strictly scoped by `workspace_id`. Workspace-destructive operations (such as <strong className="text-zinc-200 font-medium">Clean Slate</strong>) verify that the authenticated user is a member of the target workspace and only delete rows matching that `workspace_id`.
          </p>
          <p>
            Authentication, password reset, and contact endpoints enforce sliding-window rate limiting, and Cross-Origin Resource Sharing (CORS) is restricted to explicit allowlisted origins.
          </p>
        </Section>

        <Section title="4. Human-in-the-Loop Safety Gate">
          <p>
            SyncState never mutates external issue trackers autonomously without human sign-off. Whenever the Conflict Engine flags a contradiction (such as a tech stack reversal, timeline slip, or owner dispute), the circuit breaker locks GitHub dispatch until an engineer explicitly resolves or overrides the conflict.
          </p>
        </Section>

        <Section title="5. API Key & Token Hygiene">
          <p>
            Third-party credentials (`GEMINI_API_KEY`, `GITHUB_TOKEN`) are stored server-side, never bundled into public frontend JavaScript, and masked in configuration responses so secrets cannot be read back through the UI.
          </p>
        </Section>

        <Section title="6. Responsible Vulnerability Disclosure">
          <p>
            If you discover a security vulnerability in SyncState, please report it responsibly to{' '}
            <span className="font-mono text-zinc-200">security@syncstate.dev</span> or via our{' '}
            <button
              type="button"
              onClick={() => onNavigate('/contact')}
              className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
            >
              Security Contact form
            </button>
            . Please avoid testing against other users&apos; workspaces or exfiltrating data. We acknowledge reports within 48 hours.
          </p>
        </Section>
      </article>
    </PublicPageLayout>
  );
};

export const TermsPage: React.FC<LegalPageProps> = ({ onNavigate }) => {
  return (
    <PublicPageLayout onNavigate={onNavigate} activePath="/terms">
      <article className="max-w-[820px] mx-auto px-6 py-16">
        <div className="mb-10">
          <div className="text-[11px] font-mono uppercase tracking-[0.08em] text-zinc-500 mb-3">
            Legal · Effective December 2, 2026
          </div>
          <h1 className="text-3xl sm:text-5xl font-extrabold text-white tracking-[-0.035em] leading-[1.08]">
            Terms of Service
          </h1>
        </div>

        <Section title="1. Acceptance of Terms">
          <p>
            By creating a SyncState account or accessing the workspace console, you agree to these Terms of Service and our{' '}
            <button
              type="button"
              onClick={() => onNavigate('/privacy')}
              className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
            >
              Privacy Policy
            </button>
            .
          </p>
        </Section>

        <Section title="2. Your Content & Ownership">
          <p>
            You retain 100% ownership of all meeting transcripts, audio files, architectural decisions, and action items you upload or generate in SyncState. We claim no intellectual property rights over your team&apos;s data.
          </p>
        </Section>

        <Section title="3. AI-Assisted Outputs & Human Review">
          <p>
            SyncState uses automated parsing and optional AI models to extract decisions, detect potential contradictions, and draft GitHub issues. Automated analysis can occasionally misinterpret conversational nuance; therefore, you are responsible for reviewing staged items before clicking <strong className="text-zinc-200 font-medium">Commit</strong> or dispatching issues to GitHub.
          </p>
        </Section>

        <Section title="4. Acceptable Use">
          <p>
            You agree to obtain any legally required participant consent before recording or transcribing live meetings in your jurisdiction. You may not use SyncState to probe unauthorized workspaces, bypass authentication controls, or distribute unlawful content.
          </p>
        </Section>

        <Section title="5. Pricing, Free Tier & Cancellation">
          <p>
            SyncState is currently offered as a free software platform with no paid subscriptions, hidden fees, or auto-renewing trial charges. You may stop using SyncState and delete your workspace data or account at any time without lock-in or cancellation barriers.
          </p>
        </Section>

        <Section title="6. Disclaimer & Limitation of Liability">
          <p>
            SyncState is provided on an &quot;as is&quot; and &quot;as available&quot; basis. To the maximum extent permitted by law, SyncState and its maintainers are not liable for indirect, incidental, or consequential damages arising from missed meeting detections or downstream third-party API outages (such as GitHub or Google Gemini downtime).
          </p>
        </Section>

        <Section title="7. Governing Law & Contact">
          <p>
            These Terms are governed by applicable laws in the jurisdiction of the service operator, without regard to conflict-of-law principles. Legal notices and inquiries may be sent to <span className="font-mono text-zinc-200">support@syncstate.dev</span> or submitted via our{' '}
            <button
              type="button"
              onClick={() => onNavigate('/contact')}
              className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
            >
              Contact page
            </button>
            .
          </p>
        </Section>
      </article>
    </PublicPageLayout>
  );
};
