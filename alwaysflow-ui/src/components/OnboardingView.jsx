import React, { useState } from 'react';
import {
  ArrowRight,
  CheckCircle2,
  KeyRound,
  Lock,
  Mic,
  ShieldCheck,
  Sparkles,
  Zap,
} from 'lucide-react';

const VENDORS = [
  { id: 'openrouter', label: 'OpenRouter', hint: 'sk-or-v1-... (Free + Paid models)' },
  { id: 'gemini', label: 'Google Gemini', hint: 'AIza...' },
  { id: 'anthropic', label: 'Anthropic', hint: 'sk-ant-...' },
  { id: 'openai', label: 'OpenAI', hint: 'sk-...' },
];

export default function OnboardingView({ apiBase, liveState, onFinish }) {
  const [step, setStep] = useState(0);
  const [vendor, setVendor] = useState('openrouter');
  const [apiKey, setApiKey] = useState('');
  const [keyStatus, setKeyStatus] = useState('');
  const [savingKey, setSavingKey] = useState(false);

  const info = liveState?.model_info || {};
  const autoFree = Boolean(liveState?.auto_free);
  const eco = Boolean(liveState?.token_saver);
  const askOn = Boolean(liveState?.confirmations);

  const post = async (path, body) => {
    const r = await fetch(`${apiBase}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return r.json();
  };

  const saveKey = async () => {
    if (!apiKey.trim()) return;
    setSavingKey(true);
    setKeyStatus('');
    try {
      const res = await post('/api/key', { vendor, key: apiKey.trim() });
      if (res.ok) {
        setApiKey('');
        setKeyStatus(`Saved securely to Windows Environment (${res.env}).`);
      } else {
        setKeyStatus(res.error || 'Could not save key.');
      }
    } catch {
      setKeyStatus('Failed to reach AlwaysFlow backend.');
    } finally {
      setSavingKey(false);
    }
  };

  const pickPreset = async (mode) => {
    if (mode === 'free') {
      await post('/api/config', { auto_free: true });
    } else if (mode === 'fast') {
      await post('/api/config', { auto_free: false, provider: 'openrouter:anthropic/claude-haiku-5.5' });
    } else if (mode === 'ollama') {
      await post('/api/config', { auto_free: false, provider: 'ollama:qwen2.5vl:7b' });
    }
  };

  const complete = async () => {
    await post('/api/config', { onboarded: true });
    onFinish?.();
  };

  return (
    <div className="min-h-screen w-full bg-[#090b12] text-slate-100 p-6 flex flex-col justify-between select-none relative overflow-hidden">
      {/* Ambient mascot aura matching coral -> violet -> cyan */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -top-24 -left-24 w-72 h-72 rounded-full bg-[#fb7185]/15 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -bottom-24 -right-24 w-80 h-80 rounded-full bg-[#22d3ee]/15 blur-3xl"
      />

      {/* Top progress header */}
      <div className="relative z-10 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 rounded-2xl p-[1.5px] alwaysflow-prism-ring shadow-[0_0_18px_rgba(168,85,247,0.3)]">
            <div className="w-full h-full rounded-[14px] bg-[#0e101a] flex items-center justify-center">
              <img src="./alwaysflow_logo.png" alt="AlwaysFlow" className="w-8 h-8 object-contain" />
            </div>
          </div>
          <div>
            <h1 className="text-lg font-bold tracking-tight text-white">Welcome to AlwaysFlow</h1>
            <p className="text-xs text-slate-400">Your floating voice &amp; screen desktop agent</p>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          {[0, 1, 2].map((i) => (
            <button
              key={i}
              type="button"
              onClick={() => setStep(i)}
              className={`h-2 rounded-full transition-all ${
                step === i
                  ? 'w-7 bg-gradient-to-r from-[#fb7185] via-[#a855f7] to-[#22d3ee]'
                  : i < step
                    ? 'w-2.5 bg-cyan-400/70'
                    : 'w-2.5 bg-slate-700'
              }`}
              title={`Step ${i + 1}`}
            />
          ))}
        </div>
      </div>

      {/* Main Step Content */}
      <div className="relative z-10 my-4 flex-1 flex flex-col justify-center">
        {step === 0 && (
          <div className="space-y-4">
            <div className="rounded-2xl p-[1px] bg-gradient-to-r from-[#fb7185]/40 via-[#a855f7]/40 to-[#22d3ee]/40">
              <div className="rounded-[15px] bg-[#0f1320]/95 p-5 space-y-3">
                <h2 className="text-base font-semibold text-white">How AlwaysFlow Works</h2>
                <div className="grid grid-cols-3 gap-3 text-xs">
                  <div className="rounded-xl bg-white/[0.04] border border-white/10 p-3 space-y-1">
                    <div className="text-[#fb7185] font-bold">1. Ask or Speak</div>
                    <p className="text-slate-300 leading-relaxed">
                      Type any task in the floating Pill or click the Mic to speak offline.
                    </p>
                  </div>
                  <div className="rounded-xl bg-white/[0.04] border border-white/10 p-3 space-y-1">
                    <div className="text-[#c084fc] font-bold">2. Visual Arrow</div>
                    <p className="text-slate-300 leading-relaxed">
                      Morphs into the floating Orb while acting and shows an arrow where it clicks.
                    </p>
                  </div>
                  <div className="rounded-xl bg-white/[0.04] border border-white/10 p-3 space-y-1">
                    <div className="text-[#22d3ee] font-bold">3. Stay in Control</div>
                    <p className="text-slate-300 leading-relaxed">
                      Click the Orb anytime to pause, stop, inspect, or switch models.
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <div className="rounded-2xl bg-slate-900/70 border border-slate-800 p-4 flex items-start gap-3">
              <Lock className="w-5 h-5 text-[#22d3ee] shrink-0 mt-0.5" />
              <div className="text-xs text-slate-300 leading-relaxed">
                <span className="text-white font-semibold">Privacy First:</span> Password fields are
                automatically masked as <code className="text-cyan-300">password</code> with zero text
                captured. Screenshots and prompts go only to the AI provider you pick, and API keys stay
                in your local Windows Environment—never inside git or project files.
              </div>
            </div>
          </div>
        )}

        {step === 1 && (
          <div className="space-y-3">
            <h2 className="text-base font-semibold text-white">Choose Your AI Engine &amp; Key</h2>

            <div className="grid grid-cols-3 gap-2.5 text-xs">
              <button
                type="button"
                onClick={() => pickPreset('free')}
                className={`text-left rounded-xl p-3 border transition ${
                  autoFree || info.tier === 'FREE'
                    ? 'bg-gradient-to-br from-[#fb7185]/15 via-[#a855f7]/15 to-[#22d3ee]/20 border-[#22d3ee]/70'
                    : 'bg-slate-900/80 border-slate-800 hover:border-slate-600'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-[#22d3ee]">Auto Free ($0)</span>
                  {(autoFree || info.tier === 'FREE') && <CheckCircle2 className="w-4 h-4 text-[#22d3ee]" />}
                </div>
                <p className="text-slate-400 mt-1">Rotates free OpenRouter vision models on limits.</p>
              </button>

              <button
                type="button"
                onClick={() => pickPreset('fast')}
                className={`text-left rounded-xl p-3 border transition ${
                  !autoFree && info.tier === 'PAID'
                    ? 'bg-violet-500/15 border-violet-400/70'
                    : 'bg-slate-900/80 border-slate-800 hover:border-slate-600'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-violet-300">Fast Pro API</span>
                  {!autoFree && info.tier === 'PAID' && <CheckCircle2 className="w-4 h-4 text-violet-300" />}
                </div>
                <p className="text-slate-400 mt-1">Claude Haiku / Gemini Flash with 429 &rarr; Free fallback.</p>
              </button>

              <button
                type="button"
                onClick={() => pickPreset('ollama')}
                className={`text-left rounded-xl p-3 border transition ${
                  info.tier === 'LOCAL FREE'
                    ? 'bg-emerald-500/15 border-emerald-400/70'
                    : 'bg-slate-900/80 border-slate-800 hover:border-slate-600'
                }`}
              >
                <div className="flex items-center justify-between">
                  <span className="font-bold text-emerald-300">Ollama Offline</span>
                  {info.tier === 'LOCAL FREE' && <CheckCircle2 className="w-4 h-4 text-emerald-300" />}
                </div>
                <p className="text-slate-400 mt-1">100% local vision on your PC (no API key needed).</p>
              </button>
            </div>

            <div className="rounded-2xl bg-slate-900/80 border border-slate-800 p-4 space-y-2.5">
              <div className="flex items-center justify-between text-xs">
                <span className="flex items-center gap-1.5 font-semibold text-white">
                  <KeyRound className="w-4 h-4 text-[#fb7185]" />
                  API Key ({info.key_env || 'OPENROUTER_API_KEY'})
                </span>
                <span className={`font-bold ${info.key_ready ? 'text-emerald-400' : 'text-amber-300'}`}>
                  {info.key_ready ? 'Connected' : 'Missing Key'}
                </span>
              </div>

              <div className="flex gap-2">
                <select
                  value={vendor}
                  onChange={(e) => setVendor(e.target.value)}
                  className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none"
                >
                  {VENDORS.map((v) => (
                    <option key={v.id} value={v.id}>
                      {v.label}
                    </option>
                  ))}
                </select>
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={VENDORS.find((v) => v.id === vendor)?.hint || 'Paste key...'}
                  className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none focus:border-cyan-400"
                />
                <button
                  type="button"
                  onClick={saveKey}
                  disabled={savingKey || !apiKey.trim()}
                  className="px-3 py-1.5 rounded-lg bg-gradient-to-r from-[#fb7185] via-[#a855f7] to-[#22d3ee] text-slate-950 text-xs font-bold disabled:opacity-40"
                >
                  {savingKey ? 'Saving...' : 'Save Key'}
                </button>
              </div>
              {keyStatus && <p className="text-[11px] text-cyan-300">{keyStatus}</p>}
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-3">
            <h2 className="text-base font-semibold text-white">Optimize Speed, Voice &amp; Safety</h2>

            <div className="space-y-2.5 text-xs">
              <div className="rounded-xl bg-slate-900/80 border border-slate-800 p-3.5 flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <Zap className="w-5 h-5 text-emerald-400 shrink-0" />
                  <div>
                    <div className="font-semibold text-white">Eco Token Saver (~55% Fewer Tokens)</div>
                    <div className="text-slate-400">1024px frames, 75 UI elements, compact prompt &amp; prompt caching.</div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => post('/api/config', { token_saver: !eco })}
                  className={`px-3 py-1 rounded-full font-bold ${
                    eco ? 'bg-emerald-500 text-slate-950' : 'bg-slate-800 text-slate-300'
                  }`}
                >
                  {eco ? 'ON' : 'OFF'}
                </button>
              </div>

              <div className="rounded-xl bg-slate-900/80 border border-slate-800 p-3.5 flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <ShieldCheck className="w-5 h-5 text-amber-300 shrink-0" />
                  <div>
                    <div className="font-semibold text-white">Risky Action Confirmation</div>
                    <div className="text-slate-400">Ask before sending messages, deleting files, or typing into passwords.</div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => post('/api/config', { confirmations: !askOn })}
                  className={`px-3 py-1 rounded-full font-bold ${
                    askOn ? 'bg-amber-400 text-slate-950' : 'bg-cyan-500/20 text-cyan-200 border border-cyan-500/40'
                  }`}
                >
                  {askOn ? 'Ask First' : 'Auto'}
                </button>
              </div>

              <div className="rounded-xl bg-slate-900/80 border border-slate-800 p-3.5 flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <Mic className="w-5 h-5 text-[#22d3ee] shrink-0" />
                  <div>
                    <div className="font-semibold text-white">Offline Voice Transcription</div>
                    <div className="text-slate-400">{liveState?.stt_label || 'Windows Speech (Offline FREE)'}</div>
                  </div>
                </div>
                <span className="px-2.5 py-1 rounded-full bg-white/10 text-cyan-300 font-semibold">Ready</span>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* Footer navigation */}
      <div className="relative z-10 flex items-center justify-between pt-3 border-t border-white/10">
        <button
          type="button"
          onClick={complete}
          className="text-xs text-slate-400 hover:text-white transition"
        >
          Skip setup for now
        </button>

        <div className="flex items-center gap-2">
          {step > 0 && (
            <button
              type="button"
              onClick={() => setStep((s) => s - 1)}
              className="px-3.5 py-1.5 rounded-full bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-white transition"
            >
              Back
            </button>
          )}
          {step < 2 ? (
            <button
              type="button"
              onClick={() => setStep((s) => s + 1)}
              className="flex items-center gap-1.5 px-4 py-1.5 rounded-full bg-gradient-to-r from-[#fb7185] via-[#a855f7] to-[#22d3ee] text-slate-950 text-xs font-bold hover:brightness-110 transition"
            >
              <span>Continue</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </button>
          ) : (
            <button
              type="button"
              onClick={complete}
              className="flex items-center gap-1.5 px-4 py-1.5 rounded-full bg-gradient-to-r from-[#fb7185] via-[#a855f7] to-[#22d3ee] text-slate-950 text-xs font-bold hover:brightness-110 transition"
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span>Launch AlwaysFlow Pill</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
