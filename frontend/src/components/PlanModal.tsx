import React, { useEffect, useState } from 'react';
import { X, AlertTriangle, ShieldCheck } from 'lucide-react';
import { api } from '../api';
import { PlanTier, WorkspacePlanInfo } from '../types';

interface Props {
  plan: WorkspacePlanInfo | null;
  onClose: () => void;
  onPlanUpdated: (updated: WorkspacePlanInfo) => void;
}

interface TierSpec {
  id: PlanTier;
  role: string;
  name: string;
  price: string;
  tagline: string;
  features: string[];
}

const TIERS: TierSpec[] = [
  {
    id: 'free',
    role: 'tier_free',
    name: 'Free',
    price: '$0',
    tagline: 'Zero-cost local voiceprint & rule pipeline',
    features: [
      '20 audio minutes / month',
      'Up to 5 min per audio recording',
      '3 enrolled workspace voiceprints',
      '1 owned workspace',
      'Local rule extraction & semantic vectors',
      'Simulated Mock issue dispatch',
    ],
  },
  {
    id: 'pro',
    role: 'tier_pro',
    name: 'Pro',
    price: '$24',
    tagline: 'Gemini multimodal accuracy & live tracker sync',
    features: [
      '1,200 audio minutes / month (20 hrs)',
      'Up to 60 min per audio recording',
      '25 enrolled workspace voiceprints',
      '3 owned workspaces',
      'Gemini Multimodal Audio & LLM Audit role',
      'Live GitHub & Linear issue dispatch',
    ],
  },
  {
    id: 'max',
    role: 'tier_max',
    name: 'Max',
    price: '$99',
    tagline: 'Multi-hour governance & automated digests',
    features: [
      '10,000 audio minutes / month',
      'Up to 3 hours (180 min) chunked audio',
      '250 enrolled workspace voiceprints',
      '20 owned workspaces',
      'Full Gemini AI model suite role',
      'Live GitHub & Linear issue dispatch',
      'Automated weekly digest webhook URL',
    ],
  },
];

export const PlanModal: React.FC<Props> = ({ plan, onClose, onPlanUpdated }) => {
  const [livePlan, setLivePlan] = useState<WorkspacePlanInfo | null>(plan);
  const [busyTier, setBusyTier] = useState<PlanTier | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  useEffect(() => {
    api.getWorkspacePlan()
      .then((res) => {
        setLivePlan(res);
        onPlanUpdated(res);
      })
      .catch(() => {
        /* keep snapshot if unreachable */
      });
  }, []);

  const handlePlanAction = async (targetTier: PlanTier) => {
    setNotice(null);
    setBusyTier(targetTier);
    try {
      if (targetTier === 'free') {
        const updated = await api.downgradeToFreePlan();
        setLivePlan(updated);
        onPlanUpdated(updated);
      } else {
        const session = await api.createBillingCheckout(targetTier);
        if (session.checkout_url) {
          window.location.href = session.checkout_url;
          return;
        }
        setNotice('Checkout URL was not returned by the billing provider.');
      }
    } catch (err) {
      setNotice(
        err instanceof Error
          ? err.message
          : 'Unable to process plan change. Paid roles require verified payment confirmation.'
      );
    } finally {
      setBusyTier(null);
    }
  };

  const activeTier: PlanTier = livePlan?.plan_tier ?? 'free';
  const activeRole = livePlan?.entitlement_role ?? 'tier_free';
  const audioUsed = livePlan?.audio_minutes_used_this_month ?? 0;
  const audioCap = Math.max(1, livePlan?.max_audio_minutes_per_month ?? 20);
  const audioPct = Math.min(100, Math.round((audioUsed / audioCap) * 100));

  const vpUsed = livePlan?.voiceprints_used ?? 0;
  const vpCap = Math.max(1, livePlan?.max_voiceprint_profiles ?? 3);
  const vpPct = Math.min(100, Math.round((vpUsed / vpCap) * 100));

  return (
    <div
      className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="bg-[#09090B] border border-white/[0.1] rounded-[10px] w-full max-w-4xl max-h-[90vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-6 py-4 border-b border-white/[0.08] bg-[#0F0F12] flex items-center justify-between">
          <div>
            <div className="flex items-center gap-2.5">
              <h2 className="text-sm font-semibold text-zinc-100 tracking-[-0.02em]">
                Workspace role &amp; monthly quotas
              </h2>
              <span className="font-mono text-[10px] px-2 py-0.5 rounded-[4px] bg-white/[0.06] border border-white/[0.08] text-zinc-200">
                {activeRole}
              </span>
              {livePlan?.entitlement_status && livePlan.entitlement_status !== 'free' && (
                <span className="font-mono text-[10px] px-2 py-0.5 rounded-[4px] bg-emerald-500/10 border border-emerald-500/20 text-emerald-300">
                  {livePlan.entitlement_status}
                </span>
              )}
            </div>
            <p className="text-xs text-zinc-400 mt-0.5">
              Model access and workspace quotas are enforced server-side from your signed payment role
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04] rounded-[5px] transition-colors flex items-center gap-1"
          >
            <X className="w-4 h-4" />
            <kbd className="hidden sm:inline-block text-[10px] font-mono text-zinc-500 bg-white/[0.06] px-1.5 py-0.5 rounded-[4px] select-none">
              ESC
            </kbd>
          </button>
        </div>

        {/* Body */}
        <div className="p-6 space-y-5 overflow-y-auto bg-[#09090B]">
          {notice && (
            <div className="p-3 rounded-[6px] bg-amber-500/10 border border-amber-500/20 text-xs text-amber-200 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400" />
              <span>{notice}</span>
            </div>
          )}

          {/* Monthly Usage Bar */}
          {livePlan && (
            <div className="space-y-3 p-4 rounded-[8px] bg-[#0F0F12] border border-white/[0.08]">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-zinc-400">Monthly audio</span>
                    <span className="font-mono tabular-nums text-zinc-200">
                      {audioUsed.toFixed(1)} / {audioCap} min
                    </span>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                    <div
                      className={`h-full transition-all duration-200 ${
                        audioPct >= 90 ? 'bg-amber-400' : 'bg-emerald-400'
                      }`}
                      style={{ width: `${audioPct}%` }}
                    />
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="text-zinc-400">Enrolled voiceprints</span>
                    <span className="font-mono tabular-nums text-zinc-200">
                      {vpUsed} / {vpCap}
                    </span>
                  </div>
                  <div className="h-1.5 w-full rounded-full bg-white/[0.06] overflow-hidden">
                    <div
                      className="h-full bg-zinc-200 transition-all duration-200"
                      style={{ width: `${vpPct}%` }}
                    />
                  </div>
                </div>

                <div className="flex items-center justify-between md:justify-end md:gap-4 text-[11px]">
                  <span className="text-zinc-400">Meetings this month</span>
                  <span className="font-mono tabular-nums text-base font-semibold text-zinc-100">
                    {livePlan.meetings_this_month}
                  </span>
                </div>
              </div>

              {livePlan.permissions?.length > 0 && (
                <div className="pt-3 border-t border-white/[0.06] flex flex-wrap items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5 text-emerald-400 mr-1" />
                  <span className="text-[11px] text-zinc-400 mr-1">Active permissions:</span>
                  {livePlan.permissions.map((perm) => (
                    <span
                      key={perm}
                      className="font-mono text-[10px] px-1.5 py-0.5 rounded-[4px] bg-white/[0.04] border border-white/[0.08] text-zinc-300"
                    >
                      {perm}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Tier Columns */}
          <div className="grid grid-cols-1 md:grid-cols-3 border border-white/[0.08] rounded-[8px] overflow-hidden divide-y md:divide-y-0 md:divide-x divide-white/[0.08]">
            {TIERS.map((tier) => {
              const isCurrent = activeTier === tier.id;
              const isBusy = busyTier === tier.id;
              const isDowngrade = tier.id === 'free' && activeTier !== 'free';

              return (
                <div
                  key={tier.id}
                  className={`p-5 flex flex-col justify-between space-y-5 ${
                    isCurrent ? 'bg-[#16161A]' : 'bg-[#0F0F12]'
                  }`}
                >
                  <div className="space-y-4">
                    <div className="flex items-start justify-between">
                      <div>
                        <div className="flex items-center gap-2">
                          <h3 className="text-sm font-semibold text-zinc-100 tracking-[-0.02em]">
                            {tier.name}
                          </h3>
                          <span className="font-mono text-[10px] text-zinc-500">{tier.role}</span>
                        </div>
                        <p className="text-[11px] text-zinc-400 mt-0.5">{tier.tagline}</p>
                      </div>
                      <div className="text-right">
                        <span className="font-mono tabular-nums text-lg font-semibold text-zinc-100">
                          {tier.price}
                        </span>
                        <span className="text-[10px] text-zinc-500 block">/month</span>
                      </div>
                    </div>

                    <ul className="space-y-2 border-t border-white/[0.06] pt-4">
                      {tier.features.map((feat) => (
                        <li key={feat} className="flex items-start gap-2 text-xs text-zinc-300">
                          <span className="font-mono text-emerald-400 shrink-0 select-none">+</span>
                          <span>{feat}</span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  {isCurrent ? (
                    <button
                      type="button"
                      disabled
                      className="w-full py-2 px-3 rounded-[6px] text-xs font-medium bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 cursor-default"
                    >
                      Current active role
                    </button>
                  ) : tier.id === 'free' ? (
                    <button
                      type="button"
                      disabled={!isDowngrade || busyTier !== null}
                      onClick={() => handlePlanAction('free')}
                      className="w-full py-2 px-3 rounded-[6px] text-xs font-medium bg-white/[0.06] hover:bg-white/[0.1] border border-white/[0.08] text-zinc-200 disabled:opacity-40 transition-colors"
                    >
                      {isBusy ? 'Downgrading...' : 'Downgrade to Free'}
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={busyTier !== null}
                      onClick={() => handlePlanAction(tier.id)}
                      className="w-full py-2 px-3 rounded-[6px] text-xs font-medium bg-zinc-100 hover:bg-white text-zinc-950 transition-colors disabled:opacity-50"
                    >
                      {isBusy ? 'Starting checkout...' : `Upgrade to ${tier.name}`}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
