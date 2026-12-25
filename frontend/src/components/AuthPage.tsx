import React, { useState, useEffect, useRef } from 'react';
import {
  User,
  Mail,
  Eye,
  EyeOff,
  Layers,
  ArrowLeft,
  Loader2,
  AlertCircle,
} from 'lucide-react';
import { api, setActiveWorkspaceId, setAuthToken } from '../api';
import { AuthResponse, UserInfo } from '../types';
import GradientWaves from './GradientWaves';

interface Props {
  onNavigate: (path: string) => void;
  onAuthSuccess: (authData: AuthResponse) => void;
  currentUser: UserInfo | null;
  noticeMessage?: string;
  initialMode?: 'login' | 'signup';
}

/**
 * AuthPage (Full-Surface Shutter Wipe with Synchronized Traveling Laser Beam)
 * 
 * Mechanical physics:
 * 1. The glowing diagonal line follows along with BOTH the close AND open transition continuously.
 * 2. On Close (Phase 1): The line visibly and smoothly glides from its resting spot across the card
 *    to the edge, pulling the dark obsidian curtain across 100% of the card surface.
 * 3. Mid-Point Blanket: While the card is 100% covered and the line is safely off-screen,
 *    the form and editorial texts switch seamlessly underneath the darkness.
 * 4. On Open (Phase 2): The line enters from the opposite edge and sweeps into its new resting
 *    position, peeling open the curtain to reveal the new form with 100% visual continuity (zero popping).
 * 5. Web Animations API (element.animate) guarantees 60fps/120fps hardware-composited animation
 *    with zero CSS race conditions or sudden pops.
 * 6. Editorial texts stay stationary with zero horizontal shift to prevent eye fatigue.
 */
export const AuthPage: React.FC<Props> = ({
  onNavigate,
  onAuthSuccess,
  currentUser,
  noticeMessage,
  initialMode = 'login',
}) => {
  // Resolve initial mode from normalized URL or props
  const determineInitialMode = (): 'login' | 'signup' => {
    if (typeof window !== 'undefined') {
      const path = (window.location.pathname.replace(/\/+$/, '') || '/').toLowerCase();
      const search = new URLSearchParams(window.location.search);
      if (path === '/signup' || path === '/register' || search.get('mode') === 'signup') return 'signup';
      if (path === '/login' || path === '/signin' || search.get('mode') === 'login') return 'login';
    }
    return initialMode;
  };

  const initial = determineInitialMode();
  const [mode, setMode] = useState<'login' | 'signup'>(initial);
  const [textMode, setTextMode] = useState<'login' | 'signup'>(initial);
  const [isTextVisible, setIsTextVisible] = useState(true);

  // Form states
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [name, setName] = useState('');
  const [keepSignedIn, setKeepSignedIn] = useState(true);
  const [acceptedTerms, setAcceptedTerms] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);

  // Animation DOM refs
  const shutterRef = useRef<HTMLDivElement>(null);
  const beamRef = useRef<HTMLDivElement>(null);
  const isTransitioningRef = useRef(false);
  const activeAnimationsRef = useRef<Animation[]>([]);

  // Cleanup active animations on unmount
  useEffect(() => {
    return () => {
      activeAnimationsRef.current.forEach((anim) => {
        try {
          anim.cancel();
        } catch (_) {}
      });
      activeAnimationsRef.current = [];
    };
  }, []);

  // Sync with browser back/forward buttons
  useEffect(() => {
    const handlePopState = () => {
      const path = (window.location.pathname.replace(/\/+$/, '') || '/').toLowerCase();
      if (path === '/signup' || path === '/register') {
        triggerWipe('signup');
      } else if (path === '/login' || path === '/signin' || path === '/auth') {
        triggerWipe('login');
      }
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, [mode]);

  // Sync with initialMode prop updates
  useEffect(() => {
    if (initialMode && initialMode !== mode && !isTransitioningRef.current) {
      triggerWipe(initialMode);
    }
  }, [initialMode]);

  // Synchronized Shutter-Wipe Trigger
  const triggerWipe = (targetMode: 'login' | 'signup') => {
    if (targetMode === mode || isTransitioningRef.current) return;
    
    // If refs aren't mounted (e.g. mobile viewport), toggle state directly
    if (!shutterRef.current || !beamRef.current) {
      setMode(targetMode);
      setTextMode(targetMode);
      const targetUrl = targetMode === 'signup' ? '/signup' : '/login';
      if (window.location.pathname !== targetUrl) {
        window.history.replaceState({}, '', targetUrl);
      }
      return;
    }

    isTransitioningRef.current = true;
    setError(null);

    // Sync URL silently without reload
    const targetUrl = targetMode === 'signup' ? '/signup' : '/login';
    if (window.location.pathname !== targetUrl) {
      window.history.replaceState({}, '', targetUrl);
    }

    // Cancel any previous active animations
    activeAnimationsRef.current.forEach((anim) => {
      try {
        anim.cancel();
      } catch (_) {}
    });
    activeAnimationsRef.current = [];

    // Smoothly fade out stationary text during the closing sweep
    setIsTextVisible(false);

    const CLOSE_DUR = 340;
    const OPEN_DUR = 360;
    const CLOSE_EASING = 'cubic-bezier(0.4, 0, 0.2, 1)';
    const OPEN_EASING = 'cubic-bezier(0.16, 1, 0.3, 1)';

    if (targetMode === 'signup') {
      // =========================================================================
      // LOGIN -> SIGNUP WIPE
      // =========================================================================
      // Phase 1 (Close): Beam glides continuously from resting 48% across the form
      // all the way to -16% (off-screen left), pulling the obsidian curtain across
      // 100% of the card!
      const beamAnim1 = beamRef.current.animate(
        [{ left: '48%' }, { left: '-16%' }],
        { duration: CLOSE_DUR, easing: CLOSE_EASING, fill: 'forwards' }
      );
      const shutterAnim1 = shutterRef.current.animate(
        [
          { clipPath: 'polygon(48% 0%, 100% 0%, 100% 100%, 59% 100%)' },
          { clipPath: 'polygon(-16% 0%, 100% 0%, 100% 100%, -5% 100%)' },
        ],
        { duration: CLOSE_DUR, easing: CLOSE_EASING, fill: 'forwards' }
      );
      activeAnimationsRef.current = [beamAnim1, shutterAnim1];

      beamAnim1.onfinish = () => {
        // Step 2: Full Blanket Point (Card is 100% covered in obsidian dark)
        setMode('signup');
        setTextMode('signup');
        setIsTextVisible(true);

        // Step 3 (Open): Beam enters from 116% (off-screen right) and glides smoothly
        // into 45%, peeling open the curtain to reveal the Create Account form!
        const beamAnim2 = beamRef.current?.animate(
          [{ left: '116%' }, { left: '45%' }],
          { duration: OPEN_DUR, easing: OPEN_EASING, fill: 'forwards' }
        );
        const shutterAnim2 = shutterRef.current?.animate(
          [
            { clipPath: 'polygon(0% 0%, 116% 0%, 127% 100%, 0% 100%)' },
            { clipPath: 'polygon(0% 0%, 45% 0%, 56% 100%, 0% 100%)' },
          ],
          { duration: OPEN_DUR, easing: OPEN_EASING, fill: 'forwards' }
        );

        if (beamAnim2 && shutterAnim2) {
          activeAnimationsRef.current = [beamAnim2, shutterAnim2];

          beamAnim2.onfinish = () => {
            if (beamRef.current) beamRef.current.style.left = '45%';
            if (shutterRef.current) {
              shutterRef.current.style.clipPath =
                'polygon(0% 0%, 45% 0%, 56% 100%, 0% 100%)';
            }
            try {
              beamAnim1.cancel();
              shutterAnim1.cancel();
              beamAnim2.cancel();
              shutterAnim2.cancel();
            } catch (_) {}
            activeAnimationsRef.current = [];
            isTransitioningRef.current = false;
          };
        } else {
          isTransitioningRef.current = false;
        }
      };
    } else {
      // =========================================================================
      // SIGNUP -> LOGIN WIPE (VICE VERSA)
      // =========================================================================
      // Phase 1 (Close): Beam glides continuously from resting 45% across the form
      // all the way to 116% (off-screen right), pulling the obsidian curtain across
      // 100% of the card!
      const beamAnim1 = beamRef.current.animate(
        [{ left: '45%' }, { left: '116%' }],
        { duration: CLOSE_DUR, easing: CLOSE_EASING, fill: 'forwards' }
      );
      const shutterAnim1 = shutterRef.current.animate(
        [
          { clipPath: 'polygon(0% 0%, 45% 0%, 56% 100%, 0% 100%)' },
          { clipPath: 'polygon(0% 0%, 116% 0%, 127% 100%, 0% 100%)' },
        ],
        { duration: CLOSE_DUR, easing: CLOSE_EASING, fill: 'forwards' }
      );
      activeAnimationsRef.current = [beamAnim1, shutterAnim1];

      beamAnim1.onfinish = () => {
        // Step 2: Full Blanket Point (Card is 100% covered in obsidian dark)
        setMode('login');
        setTextMode('login');
        setIsTextVisible(true);

        // Step 3 (Open): Beam enters from -16% (off-screen left) and glides smoothly
        // into 48%, peeling open the curtain to reveal the Sign In form!
        const beamAnim2 = beamRef.current?.animate(
          [{ left: '-16%' }, { left: '48%' }],
          { duration: OPEN_DUR, easing: OPEN_EASING, fill: 'forwards' }
        );
        const shutterAnim2 = shutterRef.current?.animate(
          [
            { clipPath: 'polygon(-16% 0%, 100% 0%, 100% 100%, -5% 100%)' },
            { clipPath: 'polygon(48% 0%, 100% 0%, 100% 100%, 59% 100%)' },
          ],
          { duration: OPEN_DUR, easing: OPEN_EASING, fill: 'forwards' }
        );

        if (beamAnim2 && shutterAnim2) {
          activeAnimationsRef.current = [beamAnim2, shutterAnim2];

          beamAnim2.onfinish = () => {
            if (beamRef.current) beamRef.current.style.left = '48%';
            if (shutterRef.current) {
              shutterRef.current.style.clipPath =
                'polygon(48% 0%, 100% 0%, 100% 100%, 59% 100%)';
            }
            try {
              beamAnim1.cancel();
              shutterAnim1.cancel();
              beamAnim2.cancel();
              shutterAnim2.cancel();
            } catch (_) {}
            activeAnimationsRef.current = [];
            isTransitioningRef.current = false;
          };
        } else {
          isTransitioningRef.current = false;
        }
      };
    }
  };

  // Live password strength calculation
  const calculateStrength = (pwd: string): number => {
    if (!pwd) return 0;
    let score = 0;
    if (pwd.length >= 8) score += 1;
    if (/[0-9]/.test(pwd)) score += 1;
    if (/[a-z]/.test(pwd) && /[A-Z]/.test(pwd)) score += 1;
    if (/[^A-Za-z0-9]/.test(pwd)) score += 1;
    return score;
  };
  const passwordStrength = calculateStrength(password);

  // Form submit handler
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setInfoMessage(null);

    if (mode === 'signup' && !acceptedTerms) {
      setError('Please confirm that you are 16+ and accept the Terms of Service and Privacy Policy.');
      return;
    }

    setIsLoading(true);
    try {
      let res: AuthResponse;
      if (mode === 'login') {
        res = await api.login({ email, password });
      } else {
        res = await api.register({
          email,
          name,
          password,
          organization_name: `${name.split(' ')[0] || 'Core'}'s Engineering Org`,
        });
      }

      setAuthToken(res.access_token);
      setActiveWorkspaceId(res.active_workspace.id);
      localStorage.setItem('syncstate_user', JSON.stringify(res.user));
      onAuthSuccess(res);
      onNavigate('/app');
    } catch (err: any) {
      setError(err.message || `Failed to ${mode === 'login' ? 'sign in' : 'create account'}`);
    } finally {
      setIsLoading(false);
    }
  };

  const handleForgotPassword = async () => {
    setError(null);
    setInfoMessage(null);
    if (!email.trim() || !email.includes('@')) {
      setError('Enter your email address above first, then click Forgot password.');
      return;
    }
    try {
      const res = await api.forgotPassword(email.trim());
      setInfoMessage(res.message);
    } catch (err: any) {
      setError(err.message || 'Unable to process password reset request.');
    }
  };

  return (
    <div className="min-h-screen w-full bg-[#09090B] text-zinc-100 flex flex-col font-sans selection:bg-white/20 selection:text-white relative overflow-x-hidden">

      {/* Interactive Gradient Waves Background (CobaltSprite Orange #FF4D22) */}
      <div className="fixed inset-0 z-0 pointer-events-none">
        <GradientWaves
          horizonColor="#7A1C05"
          waveColor="#FF4D22"
          crestColor="#FFFFFF"
          speed={0.85}
          amplitude={2.5}
          relief={1}
          lightAngle={120}
          mouseInteraction
          swellOnClick
        />
        <div className="absolute inset-0 bg-black/25" />
      </div>

      {/* Top Header */}
      <header className="relative z-20 w-full px-6 lg:px-14 py-6 flex items-center justify-between">
        <button
          type="button"
          onClick={() => onNavigate('/homepage')}
          className="flex items-center space-x-2.5 cursor-pointer group active:scale-[0.97] transition-transform"
        >
          <div className="w-7 h-7 rounded-[6px] bg-[#16161A] border border-white/[0.12] flex items-center justify-center text-zinc-100">
            <Layers className="w-4 h-4" />
          </div>
          <span className="font-semibold text-sm tracking-tight text-white">
            SyncState
          </span>
        </button>

        <button
          onClick={() => onNavigate('/homepage')}
          className="flex items-center space-x-1.5 text-xs text-zinc-400 hover:text-zinc-200 transition font-medium px-3.5 py-1.5 rounded-full bg-[#16161A] hover:bg-[#1E1E24] border border-white/[0.08] active:scale-[0.97]"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          <span>Back to Homepage</span>
        </button>
      </header>

      {/* Main Content Area */}
      <main className="relative z-10 flex-1 flex flex-col items-center justify-center px-4 py-8 sm:py-12">
        
        {/* Notice Alert (if redirected) */}
        {noticeMessage && (
          <div className="mb-6 max-w-[920px] w-full px-4 py-2.5 rounded-[8px] bg-[#121314] border border-white/[0.08] flex items-center space-x-2.5 text-xs text-zinc-300 font-mono">
            <span className="w-1.5 h-1.5 rounded-full bg-zinc-400 shrink-0" />
            <span>{noticeMessage.replace('Authentication Required: ', '')}</span>
          </div>
        )}

        {/* =========================================================================
            THE AUTH CARD CONTAINER
            Stepped neutral surface with 1px hairline border
            ========================================================================= */}
        <div className="relative w-full max-w-[920px] min-h-[560px] md:min-h-[590px] rounded-2xl border border-white/[0.08] bg-[#0F0F12] overflow-hidden flex flex-col md:flex-row">

          {/* =======================================================================
              FULL-CARD SWEEPING SHUTTER OVERLAY (z-20)
              Wipes across 100% of the card during mid-sweep
              ======================================================================= */}
          <div
            ref={shutterRef}
            className="hidden md:block absolute inset-0 w-full h-full pointer-events-none z-20 select-none transform-gpu overflow-hidden"
            style={{
              clipPath:
                mode === 'signup'
                  ? 'polygon(0% 0%, 45% 0%, 56% 100%, 0% 100%)'
                  : 'polygon(48% 0%, 100% 0%, 100% 100%, 59% 100%)',
              background: '#16161A',
            }}
          >
            {/* Subtle top-down luminance gradient */}
            <div
              className="absolute inset-0 pointer-events-none"
              style={{
                background:
                  'radial-gradient(ellipse 80% 60% at 50% 0%, rgba(255, 255, 255, 0.04) 0%, transparent 75%)',
              }}
            />
          </div>

          {/* =======================================================================
              SYNCHRONIZED TRAVELING HAIRLINE BEAM (z-30)
              Physically glides across the card alongside the shutter wipe (60fps)
              ======================================================================= */}
          <div
            ref={beamRef}
            className="hidden md:block absolute top-0 bottom-0 pointer-events-none z-30 transform-gpu"
            style={{
              left: mode === 'signup' ? '45%' : '48%',
              width: '11%',
            }}
          >
            <svg
              className="w-full h-full overflow-visible"
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
            >
              <defs>
                <filter id="traveling-beam-glow" x="-100%" y="-20%" width="300%" height="140%">
                  <feGaussianBlur stdDeviation="2.5" result="blur1" />
                  <feMerge>
                    <feMergeNode in="blur1" />
                    <feMergeNode in="SourceGraphic" />
                  </feMerge>
                </filter>
              </defs>

              {/* Soft Edge Bloom */}
              <line
                x1="0"
                y1="0"
                x2="100"
                y2="100"
                stroke="rgba(255, 255, 255, 0.14)"
                strokeWidth="5"
                filter="url(#traveling-beam-glow)"
              />
              {/* Crisp Razor Core */}
              <line
                x1="0"
                y1="0"
                x2="100"
                y2="100"
                stroke="rgba(255, 255, 255, 0.45)"
                strokeWidth="1.2"
              />
            </svg>
          </div>

          {/* =======================================================================
              STATIONARY EDITORIAL TEXT LAYERS (z-25)
              Positioned above the blade. NEVER moves horizontally (zero eye strain).
              ======================================================================= */}
          
          {/* Left Editorial Text: "Start the first sync." (Visible in Signup Mode) */}
          <div
            className={`hidden md:flex absolute top-0 left-0 w-[46%] h-full p-10 lg:p-12 flex-col justify-center pointer-events-none z-[28] transition-opacity duration-300 ease-in-out ${
              textMode === 'signup' && isTextVisible ? 'opacity-100' : 'opacity-0'
            }`}
          >
            <div className="max-w-[320px]">
              <div className="text-[11px] font-mono tracking-[0.18em] text-[#FF6B47] uppercase mb-5 font-semibold">
                SyncState
              </div>
              <h3 className="font-['Instrument_Serif',serif] text-5xl lg:text-6xl text-white leading-[1.05] tracking-tight">
                Start the <br />
                <span className="italic text-zinc-300">
                  first sync.
                </span>
              </h3>
              <p className="text-sm text-zinc-300 mt-5 leading-relaxed">
                One workspace for every transcript, every decision, and every sprint your team runs.
              </p>
            </div>
          </div>

          {/* Right Editorial Text: "Welcome back." (Visible in Login Mode) */}
          <div
            className={`hidden md:flex absolute top-0 right-0 w-[46%] h-full p-10 lg:p-12 flex-col justify-center pointer-events-none z-[28] transition-opacity duration-300 ease-in-out ${
              textMode === 'login' && isTextVisible ? 'opacity-100' : 'opacity-0'
            }`}
          >
            <div className="max-w-[320px] ml-auto">
              <div className="text-[11px] font-mono tracking-[0.18em] text-[#FF6B47] uppercase mb-5 font-semibold">
                SyncState
              </div>
              <h3 className="font-['Instrument_Serif',serif] text-5xl lg:text-6xl text-white leading-[1.05] tracking-tight">
                Welcome <br />
                <span className="italic text-zinc-300">
                  back.
                </span>
              </h3>
              <p className="text-sm text-zinc-300 mt-5 leading-relaxed">
                Your meetings, action items, and engineering context are waiting right where you left them.
              </p>
            </div>
          </div>

          {/* =======================================================================
              MOBILE HERO BANNER (< 768px viewports)
              ======================================================================= */}
          <div
            className="md:hidden w-full h-[160px] p-7 flex flex-col justify-end relative overflow-hidden select-none bg-[#16161A] border-b border-white/[0.08]"
          >
            <div className="text-[10px] font-mono tracking-[0.2em] text-zinc-500 uppercase mb-2">
              SyncState
            </div>
            <h3 className="font-['Instrument_Serif',serif] text-3xl text-white leading-[1.05]">
              {mode === 'login' ? (
                <>
                  Welcome <span className="italic text-zinc-400">back.</span>
                </>
              ) : (
                <>
                  Start the <span className="italic text-zinc-400">first sync.</span>
                </>
              )}
            </h3>
          </div>

          {/* =======================================================================
              LEFT HALF: SIGN IN FORM (Stationary underneath shutter)
              ======================================================================= */}
          <div
            className={`w-full md:w-[48%] p-8 sm:p-10 md:p-12 flex flex-col justify-center transition-opacity duration-300 ${
              mode === 'login'
                ? 'relative z-10 flex opacity-100 pointer-events-auto'
                : 'hidden md:flex z-0 opacity-0 pointer-events-none md:absolute md:top-0 md:left-0 md:bottom-0'
            }`}
          >
            {/* Form Header */}
            <div className="mb-7">
              <h2 className="text-2xl font-bold text-white tracking-[-0.025em]">Sign in</h2>
              <p className="text-xs text-zinc-400 mt-1.5">
                Enter your credentials to open your workspace.
              </p>
            </div>

            {/* Error / Info Message */}
            {error && mode === 'login' && (
              <div className="mb-5 p-3 rounded-[8px] bg-rose-500/10 border border-rose-500/25 flex items-start space-x-2 text-xs text-rose-300">
                <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
            )}
            {infoMessage && mode === 'login' && (
              <div className="mb-5 p-3 rounded-[8px] bg-emerald-500/10 border border-emerald-500/25 text-xs text-emerald-300">
                {infoMessage}
              </div>
            )}

            {/* Sign In Form */}
            <form onSubmit={handleSubmit} className="space-y-5">
              
              {/* Email */}
              <div className="space-y-1.5 group">
                <label className="text-xs font-medium text-zinc-400 block">
                  Email
                </label>
                <div className="relative flex items-center border-b border-white/[0.12] group-focus-within:border-white/50 transition-colors pb-2">
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="alex@company.com"
                    className="w-full bg-transparent border-none p-0 text-base sm:text-sm text-white placeholder:text-zinc-600 focus:outline-none focus:ring-0"
                  />
                  <User className="w-4 h-4 text-zinc-600 group-focus-within:text-zinc-300 transition-colors ml-2 flex-shrink-0" />
                </div>
              </div>

              {/* Password */}
              <div className="space-y-1.5 group">
                <label className="text-xs font-medium text-zinc-400 block">
                  Password
                </label>
                <div className="relative flex items-center border-b border-white/[0.12] group-focus-within:border-white/50 transition-colors pb-2">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••••••"
                    className="w-full bg-transparent border-none p-0 text-base sm:text-sm text-white placeholder:text-zinc-600 focus:outline-none focus:ring-0"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="text-zinc-500 hover:text-zinc-200 ml-2 focus:outline-none flex-shrink-0 active:scale-[0.97]"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>
              </div>

              {/* Utility Row */}
              <div className="flex items-center justify-between text-xs text-zinc-400 pt-1">
                <label className="flex items-center space-x-2 cursor-pointer select-none group">
                  <input
                    type="checkbox"
                    checked={keepSignedIn}
                    onChange={(e) => setKeepSignedIn(e.target.checked)}
                    className="w-3.5 h-3.5 rounded bg-zinc-900 border-zinc-700 text-white focus:ring-white/30 focus:ring-offset-0 focus:ring-1"
                  />
                  <span className="text-zinc-400 group-hover:text-zinc-200 transition">Keep me signed in</span>
                </label>
                <button
                  type="button"
                  onClick={handleForgotPassword}
                  className="text-zinc-400 hover:text-white underline underline-offset-4 decoration-white/25 transition text-xs active:scale-[0.97]"
                >
                  Forgot password?
                </button>
              </div>

              {/* Explicit Legal & Age Consent Checkbox */}
              <label className="flex items-start space-x-2 text-xs text-zinc-400 cursor-pointer select-none pt-1">
                <input
                  type="checkbox"
                  checked={acceptedTerms}
                  onChange={(e) => setAcceptedTerms(e.target.checked)}
                  className="mt-0.5 w-3.5 h-3.5 rounded bg-zinc-900 border-zinc-700 text-white focus:ring-white/30"
                />
                <span className="leading-relaxed">
                  I am 16 or older and agree to the{' '}
                  <button
                    type="button"
                    onClick={() => onNavigate('/terms')}
                    className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
                  >
                    Terms
                  </button>{' '}
                  and{' '}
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

              {/* Primary CTA Button */}
              <button
                type="submit"
                disabled={isLoading}
                className="w-full py-2.5 rounded-lg bg-white hover:bg-zinc-200 text-black font-medium text-sm transition active:scale-[0.97] disabled:opacity-50 flex items-center justify-center space-x-2 mt-6"
              >
                {isLoading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>Signing in...</span>
                  </>
                ) : (
                  <span>Sign in</span>
                )}
              </button>

            </form>

            {/* State Switcher Footer */}
            <div className="text-left pt-6 text-xs text-zinc-500">
              <span>New to SyncState? </span>
              <button
                type="button"
                onClick={() => triggerWipe('signup')}
                className="font-medium text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white transition active:scale-[0.97]"
              >
                Create an account
              </button>
            </div>

          </div>

          {/* =======================================================================
              RIGHT HALF: CREATE ACCOUNT FORM (Stationary underneath shutter)
              ======================================================================= */}
          <div
            className={`w-full md:w-[48%] md:ml-auto p-8 sm:p-10 md:p-12 flex flex-col justify-center transition-opacity duration-300 ${
              mode === 'signup'
                ? 'relative z-10 flex opacity-100 pointer-events-auto'
                : 'hidden md:flex z-0 opacity-0 pointer-events-none md:absolute md:top-0 md:right-0 md:bottom-0'
            }`}
          >
            {/* Form Header */}
            <div className="mb-7">
              <h2 className="text-2xl font-bold text-white tracking-[-0.025em]">Create account</h2>
              <p className="text-xs text-zinc-400 mt-1.5">
                Set up your engineering workspace in seconds.
              </p>
            </div>

            {/* Error Message */}
            {error && mode === 'signup' && (
              <div className="mb-5 p-3 rounded-[8px] bg-rose-500/10 border border-rose-500/25 flex items-start space-x-2 text-xs text-rose-300">
                <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                <span>{error}</span>
              </div>
            )}

            {/* Create Account Form */}
            <form onSubmit={handleSubmit} className="space-y-5">
              
              {/* Full Name */}
              <div className="space-y-1.5 group">
                <label className="text-xs font-medium text-zinc-400 block">
                  Full name
                </label>
                <div className="relative flex items-center border-b border-white/[0.12] group-focus-within:border-white/50 transition-colors pb-2">
                  <input
                    type="text"
                    required
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="Alex Rivera"
                    className="w-full bg-transparent border-none p-0 text-base sm:text-sm text-white placeholder:text-zinc-600 focus:outline-none focus:ring-0"
                  />
                  <User className="w-4 h-4 text-zinc-600 group-focus-within:text-zinc-300 transition-colors ml-2 flex-shrink-0" />
                </div>
              </div>

              {/* Email Address */}
              <div className="space-y-1.5 group">
                <label className="text-xs font-medium text-zinc-400 block">
                  Email address
                </label>
                <div className="relative flex items-center border-b border-white/[0.12] group-focus-within:border-white/50 transition-colors pb-2">
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="alex@company.com"
                    className="w-full bg-transparent border-none p-0 text-base sm:text-sm text-white placeholder:text-zinc-600 focus:outline-none focus:ring-0"
                  />
                  <Mail className="w-4 h-4 text-zinc-600 group-focus-within:text-zinc-300 transition-colors ml-2 flex-shrink-0" />
                </div>
              </div>

              {/* Password + Live Strength Meter */}
              <div className="space-y-1.5 group">
                <label className="text-xs font-medium text-zinc-400 block">
                  Password
                </label>
                <div className="relative flex items-center border-b border-white/[0.12] group-focus-within:border-white/50 transition-colors pb-2">
                  <input
                    type={showPassword ? 'text' : 'password'}
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••••••"
                    className="w-full bg-transparent border-none p-0 text-base sm:text-sm text-white placeholder:text-zinc-600 focus:outline-none focus:ring-0"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword(!showPassword)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    className="text-zinc-500 hover:text-zinc-200 ml-2 focus:outline-none flex-shrink-0 active:scale-[0.97]"
                  >
                    {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                  </button>
                </div>

                {/* 4-Segment Horizontal Password Strength Indicator */}
                <div className="pt-2">
                  <div className="grid grid-cols-4 gap-1.5 mb-1.5">
                    {[1, 2, 3, 4].map((seg) => (
                      <div
                        key={seg}
                        className={`h-1 rounded-full transition-colors duration-200 ${
                          passwordStrength >= seg
                            ? passwordStrength <= 2
                              ? 'bg-amber-400'
                              : passwordStrength === 3
                              ? 'bg-zinc-300'
                              : 'bg-emerald-400'
                            : 'bg-white/[0.08]'
                        }`}
                      />
                    ))}
                  </div>
                  <p className="text-[11px] text-zinc-500 font-mono">
                    {password.length === 0
                      ? 'Use 8 characters or more.'
                      : passwordStrength < 2
                      ? 'Too weak — add numbers & symbols'
                      : passwordStrength < 4
                      ? 'Good password strength'
                      : 'Strong password'}
                  </p>
                </div>
              </div>

              {/* Explicit Legal & Age Consent Checkbox */}
              <label className="flex items-start space-x-2 text-xs text-zinc-400 cursor-pointer select-none pt-1">
                <input
                  type="checkbox"
                  checked={acceptedTerms}
                  onChange={(e) => setAcceptedTerms(e.target.checked)}
                  className="mt-0.5 w-3.5 h-3.5 rounded bg-zinc-900 border-zinc-700 text-white focus:ring-white/30"
                />
                <span className="leading-relaxed">
                  I am 16 or older and agree to the{' '}
                  <button
                    type="button"
                    onClick={() => onNavigate('/terms')}
                    className="text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white"
                  >
                    Terms
                  </button>{' '}
                  and{' '}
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

              {/* Primary CTA Button */}
              <button
                type="submit"
                disabled={isLoading}
                className="w-full py-2.5 rounded-lg bg-white hover:bg-zinc-200 text-black font-medium text-sm transition active:scale-[0.97] disabled:opacity-50 flex items-center justify-center space-x-2 mt-5"
              >
                {isLoading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>Creating account...</span>
                  </>
                ) : (
                  <span>Create account</span>
                )}
              </button>

            </form>

            {/* State Switcher Footer */}
            <div className="text-left pt-6 text-xs text-zinc-500">
              <span>Already have an account? </span>
              <button
                type="button"
                onClick={() => triggerWipe('login')}
                className="font-medium text-zinc-200 underline decoration-white/30 underline-offset-4 hover:text-white transition active:scale-[0.97]"
              >
                Sign in
              </button>
            </div>

          </div>

        </div>

      </main>

    </div>
  );
};
