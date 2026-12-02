import React, { useState } from 'react';
import { Check, AlertCircle } from 'lucide-react';
import { PublicPageLayout } from './PublicPageLayout';
import { api } from '../api';

interface ContactPageProps {
  onNavigate: (path: string) => void;
}

type InquiryType = 'general' | 'security' | 'privacy' | 'enterprise';

export const ContactPage: React.FC<ContactPageProps> = ({ onNavigate }) => {
  const [inquiryType, setInquiryType] = useState<InquiryType>('general');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState('');
  const [consentChecked, setConsentChecked] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [referenceId, setReferenceId] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!consentChecked || isSubmitting) return;
    setIsSubmitting(true);
    setError(null);
    try {
      const res = await api.submitContact({
        inquiry_type: inquiryType,
        name: name.trim(),
        email: email.trim(),
        message: message.trim(),
        consent_accepted: consentChecked,
      });
      setReferenceId(res.reference_id);
    } catch (err: any) {
      setError(err.message || 'Failed to submit inquiry. Please try again.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <PublicPageLayout onNavigate={onNavigate} activePath="/contact">
      <div className="max-w-[1040px] mx-auto px-6 py-16 grid grid-cols-1 lg:grid-cols-12 gap-12">
        {/* Left Info Column */}
        <div className="lg:col-span-5 space-y-8">
          <div>
            <div className="text-[11px] font-mono uppercase tracking-[0.08em] text-zinc-500 mb-3">
              Support &amp; Inquiries
            </div>
            <h1 className="text-3xl sm:text-5xl font-extrabold text-white tracking-[-0.035em] leading-[1.08]">
              Contact Us
            </h1>
            <p className="text-base text-zinc-400 mt-4 leading-relaxed">
              Reach out for product support, security vulnerability disclosures, privacy data requests, or team onboarding.
            </p>
          </div>

          <div className="border border-white/[0.08] rounded-xl bg-[#0F0F12] divide-y divide-white/[0.08] text-sm">
            <div className="p-4">
              <div className="text-[11px] font-mono text-zinc-500 mb-1">General Support</div>
              <div className="font-mono text-xs text-zinc-200">support@syncstate.dev</div>
            </div>
            <div className="p-4">
              <div className="text-[11px] font-mono text-zinc-500 mb-1">Security &amp; Disclosures</div>
              <div className="font-mono text-xs text-zinc-200">security@syncstate.dev</div>
            </div>
            <div className="p-4">
              <div className="text-[11px] font-mono text-zinc-500 mb-1">Privacy &amp; Data Deletion</div>
              <div className="font-mono text-xs text-zinc-200">privacy@syncstate.dev</div>
            </div>
          </div>
        </div>

        {/* Right Form Column */}
        <div className="lg:col-span-7">
          <div className="border border-white/[0.08] rounded-xl bg-[#0F0F12] p-6 sm:p-8">
            {referenceId ? (
              <div className="py-10 text-center space-y-4">
                <div className="w-10 h-10 rounded-full bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center mx-auto text-emerald-400">
                  <Check className="w-5 h-5" />
                </div>
                <h2 className="text-xl font-semibold text-white">Inquiry logged</h2>
                <p className="text-xs font-mono text-zinc-500">Reference: {referenceId}</p>
                <p className="text-sm text-zinc-400 max-w-md mx-auto leading-relaxed">
                  Thanks, {name || 'there'}. Your {inquiryType} request has been saved and routed for follow-up to <span className="text-zinc-200">{email}</span>.
                </p>
                <button
                  type="button"
                  onClick={() => {
                    setReferenceId(null);
                    setMessage('');
                  }}
                  className="px-4 py-2 rounded-lg bg-[#16161A] hover:bg-[#1E1E24] border border-white/[0.1] text-xs font-medium text-zinc-200 transition active:scale-[0.97]"
                >
                  Send another message
                </button>
              </div>
            ) : (
              <form onSubmit={handleSubmit} className="space-y-5">
                {error && (
                  <div className="p-3 rounded-[8px] bg-rose-500/10 border border-rose-500/25 flex items-start space-x-2 text-xs text-rose-300">
                    <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                    <span>{error}</span>
                  </div>
                )}

                <div>
                  <label className="text-xs font-medium text-zinc-400 block mb-2">
                    Topic
                  </label>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    {[
                      { id: 'general', label: 'General' },
                      { id: 'security', label: 'Security' },
                      { id: 'privacy', label: 'Privacy' },
                      { id: 'enterprise', label: 'Teams' },
                    ].map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setInquiryType(opt.id as InquiryType)}
                        className={`py-2 px-3 rounded-[6px] text-xs font-medium border transition active:scale-[0.97] ${
                          inquiryType === opt.id
                            ? 'bg-white text-black border-white'
                            : 'bg-[#16161A] text-zinc-300 border-white/[0.08] hover:border-white/[0.16]'
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label htmlFor="contact-name" className="text-xs font-medium text-zinc-400 block mb-1.5">
                      Name
                    </label>
                    <input
                      id="contact-name"
                      type="text"
                      required
                      value={name}
                      onChange={(e) => setName(e.target.value)}
                      placeholder="Alex Rivera"
                      className="w-full px-3.5 py-2 rounded-lg bg-[#09090B] border border-white/[0.1] focus:border-white/40 focus:outline-none text-base sm:text-sm text-white placeholder:text-zinc-600 transition"
                    />
                  </div>
                  <div>
                    <label htmlFor="contact-email" className="text-xs font-medium text-zinc-400 block mb-1.5">
                      Work Email
                    </label>
                    <input
                      id="contact-email"
                      type="email"
                      required
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="alex@company.com"
                      className="w-full px-3.5 py-2 rounded-lg bg-[#09090B] border border-white/[0.1] focus:border-white/40 focus:outline-none text-base sm:text-sm text-white placeholder:text-zinc-600 transition"
                    />
                  </div>
                </div>

                <div>
                  <label htmlFor="contact-message" className="text-xs font-medium text-zinc-400 block mb-1.5">
                    Message
                  </label>
                  <textarea
                    id="contact-message"
                    required
                    minLength={5}
                    rows={5}
                    value={message}
                    onChange={(e) => setMessage(e.target.value)}
                    placeholder="How can we help?"
                    className="w-full px-3.5 py-2.5 rounded-lg bg-[#09090B] border border-white/[0.1] focus:border-white/40 focus:outline-none text-base sm:text-sm text-white placeholder:text-zinc-600 transition resize-y"
                  />
                </div>

                <label className="flex items-start space-x-2.5 text-xs text-zinc-400 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    required
                    checked={consentChecked}
                    onChange={(e) => setConsentChecked(e.target.checked)}
                    className="mt-0.5 w-3.5 h-3.5 rounded bg-zinc-900 border-zinc-700 text-white focus:ring-white/30"
                  />
                  <span>
                    I consent to SyncState using this information solely to respond to my inquiry in accordance with the{' '}
                    <button
                      type="button"
                      onClick={() => onNavigate('/privacy')}
                      className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
                    >
                      Privacy Policy
                    </button>
                    .
                  </span>
                </label>

                <button
                  type="submit"
                  disabled={isSubmitting}
                  className="w-full py-2.5 rounded-lg bg-white hover:bg-zinc-200 text-black font-medium text-sm transition active:scale-[0.97] disabled:opacity-50"
                >
                  {isSubmitting ? 'Sending...' : 'Send message'}
                </button>
              </form>
            )}
          </div>
        </div>
      </div>
    </PublicPageLayout>
  );
};
