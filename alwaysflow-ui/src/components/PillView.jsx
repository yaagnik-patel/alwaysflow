import React, { useEffect, useRef, useState } from 'react';
import { BarChart3, Check, Copy, Mic, Minus, Pause, Play, Square, X } from 'lucide-react';

export default function PillView({
  state,
  micLevel,
  voiceDraft,
  onRunTask,
  onStop,
  onPause,
  onResume,
  onConfirm,
  onStartMic,
  onStopMic,
  onToggleAutoFree,
  onCollapseOrb,
  onOpenDashboard,
  onQuit,
  onResizeHeight,
}) {
  const [input, setInput] = useState('');
  const [history, setHistory] = useState([]);
  const [histIdx, setHistIdx] = useState(-1);
  const [showDrawer, setShowDrawer] = useState(false);
  const [copied, setCopied] = useState(false);
  const [hovered, setHovered] = useState(false);
  const [activityTick, setActivityTick] = useState(0);
  const inputRef = useRef(null);
  const dragRef = useRef({ down: false, sx: 0, sy: 0, moved: false });

  const running = Boolean(state?.running);
  const paused = Boolean(state?.paused);
  const recording = Boolean(state?.recording);
  const isAsk = state?.status === 'ask' && Boolean(state?.confirm_text);
  const message = isAsk
    ? state.confirm_text
    : running && state?.status_text
      ? state.status_text
      : state?.last_message || '';

  const bumpActivity = () => setActivityTick((n) => n + 1);

  useEffect(() => {
    if (running || recording || isAsk || hovered || input.trim()) return;
    const timer = setTimeout(() => {
      onCollapseOrb?.();
    }, 5000);
    return () => clearTimeout(timer);
  }, [running, recording, isAsk, hovered, input, activityTick, onCollapseOrb]);

  useEffect(() => {
    if (message) {
      setShowDrawer(true);
    }
  }, [message, state?.status]);

  useEffect(() => {
    setTimeout(() => inputRef.current?.focus(), 40);
  }, []);

  useEffect(() => {
    if (voiceDraft?.text) {
      setInput(voiceDraft.text);
      setTimeout(() => {
        inputRef.current?.focus();
        const len = voiceDraft.text.length;
        inputRef.current?.setSelectionRange(len, len);
      }, 40);
    }
  }, [voiceDraft]);

  useEffect(() => {
    if (!showDrawer || !message) {
      onResizeHeight?.(62);
      return;
    }
    const lineCount = Math.min(8, Math.max(2, message.split('\n').length + Math.floor(message.length / 46)));
    onResizeHeight?.(66 + 22 + lineCount * 18 + (isAsk ? 30 : 12));
  }, [showDrawer, message, isAsk]);

  const startDrag = (e) => {
    if (e.button !== 0) return;
    dragRef.current = { down: true, sx: e.screenX, sy: e.screenY, moved: false };
    window.alwaysflowDesktop?.dragStart?.();
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const onDrag = (e) => {
    const d = dragRef.current;
    if (!d.down) return;
    if (Math.abs(e.screenX - d.sx) > 4 || Math.abs(e.screenY - d.sy) > 4) {
      d.moved = true;
    }
    if (d.moved) {
      window.alwaysflowDesktop?.dragStep?.();
    }
  };

  const endDrag = (e, onTap) => {
    const d = dragRef.current;
    if (!d.down) return;
    d.down = false;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
    if (!d.moved && onTap) {
      onTap();
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (recording) {
        onStopMic?.();
        return;
      }
      const txt = input.trim();
      if (!txt) return;
      setHistory((prev) => [...prev.slice(-24), txt]);
      setHistIdx(-1);
      setInput('');
      onRunTask?.(txt);
    } else if (e.key === 'ArrowUp' && history.length) {
      e.preventDefault();
      const next = Math.min(history.length - 1, histIdx + 1);
      setHistIdx(next);
      setInput(history[history.length - 1 - next]);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (histIdx > 0) {
        const next = histIdx - 1;
        setHistIdx(next);
        setInput(history[history.length - 1 - next]);
      } else {
        setHistIdx(-1);
        setInput('');
      }
    } else if (e.key === 'Escape') {
      if (running) onStop?.();
      else if (recording) onStopMic?.();
      else setInput('');
    }
  };

  const copyMessage = async () => {
    if (!message) return;
    try {
      await navigator.clipboard.writeText(message);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {}
  };

  const quotaPct = Math.max(0, Math.min(100, Number(state?.quota?.pct ?? 100)));
  const quotaBarGrad =
    quotaPct >= 50
      ? 'bg-gradient-to-r from-[#fb7185] via-[#a855f7] to-[#22d3ee]'
      : quotaPct >= 20
        ? 'bg-gradient-to-r from-amber-400 to-orange-500'
        : 'bg-gradient-to-r from-rose-500 to-red-500';
  const isError = state?.status === 'error';
  const isActive = running || recording;

  return (
    <div
      onMouseEnter={() => {
        setHovered(true);
        bumpActivity();
      }}
      onMouseLeave={() => {
        setHovered(false);
        bumpActivity();
      }}
      onPointerDown={bumpActivity}
      onKeyDown={bumpActivity}
      className="w-[420px] px-2 pt-2 pb-2 box-border select-none"
    >
      {/* Unique AlwaysFlow Iridescent Liquid-Prism Capsule matching mascot gradient (coral -> violet -> cyan) */}
      <div
        className={`relative rounded-full p-[1.75px] transition-all duration-300 ${
          isError
            ? 'bg-gradient-to-r from-rose-500 via-orange-400 to-rose-500 shadow-[0_6px_22px_rgba(244,63,94,0.38)]'
            : `alwaysflow-prism-ring ${
                isActive
                  ? 'alwaysflow-prism-ring-fast shadow-[0_6px_24px_rgba(168,85,247,0.42),0_0_16px_rgba(34,211,238,0.28)]'
                  : 'shadow-[0_8px_22px_rgba(0,0,0,0.58),0_0_14px_rgba(139,92,246,0.24)]'
              }`
        }`}
      >
        {/* Outer soft multi-hue glow halo */}
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute -inset-[2px] rounded-full blur-[6px] transition-opacity duration-300 ${
            isError
              ? 'bg-rose-500/30 opacity-90'
              : `alwaysflow-prism-ring ${isActive ? 'alwaysflow-prism-ring-fast opacity-55' : 'opacity-28'}`
          }`}
        />

        {/* Deep obsidian glass capsule interior */}
        <div className="relative w-full h-[43px] rounded-full bg-[#0e101a]/95 backdrop-blur-2xl flex items-center pl-2 pr-2.5 gap-2 overflow-hidden">
          {/* Subtle internal ambient light refraction matching the mascot: warm flame left, cool cyan right */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-full"
            style={{
              background:
                'radial-gradient(circle at 8% 50%, rgba(251, 113, 133, 0.16), transparent 36%), radial-gradient(circle at 52% 0%, rgba(168, 85, 247, 0.11), transparent 55%), radial-gradient(circle at 92% 55%, rgba(34, 211, 238, 0.14), transparent 38%)',
            }}
          />

          {/* Top specular glass rim highlight */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute top-0 left-6 right-6 h-[1px] bg-gradient-to-r from-transparent via-white/25 to-transparent"
          />

          {/* Live fluid sheen sweep while running or listening */}
          {isActive && (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 w-28 bg-gradient-to-r from-transparent via-white/10 to-transparent animate-sheen"
            />
          )}

          {/* Drag anywhere on mascot or tap to morph into floating liquid orb */}
          <div
            onPointerDown={startDrag}
            onPointerMove={onDrag}
            onPointerUp={(e) => endDrag(e, onCollapseOrb)}
            title="Drag anywhere · Click to collapse to AlwaysFlow orb"
            className="relative z-10 shrink-0 w-8 h-8 rounded-full flex items-center justify-center cursor-grab active:cursor-grabbing group"
          >
            <div
              aria-hidden="true"
              className={`absolute inset-0 rounded-full bg-gradient-to-tr from-[#fb7185]/30 via-[#a855f7]/25 to-[#22d3ee]/30 blur-[3px] transition-transform duration-300 group-hover:scale-110 ${
                isActive ? 'animate-pulse scale-110' : ''
              }`}
            />
            <img
              src="./alwaysflow_logo.png"
              alt="AlwaysFlow"
              draggable={false}
              className={`relative w-6 h-6 object-contain pointer-events-none transition-transform duration-300 group-hover:scale-110 ${
                running ? 'animate-liquid-breathe' : ''
              }`}
            />
          </div>

          {/* Clean command input */}
          <input
            ref={inputRef}
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              recording
                ? `Listening ${'▁▂▃▄▅▆▇'[Math.min(6, Math.floor((micLevel || 0) * 40))]}`
                : 'Ask AlwaysFlow...'
            }
            className="relative z-10 flex-1 min-w-0 bg-transparent text-[13.5px] font-medium tracking-[-0.01em] text-white placeholder:text-slate-400/85 focus:outline-none caret-[#22d3ee]"
          />

          {/* Compact frosted action cluster */}
          <div className="relative z-10 flex items-center gap-0.5 shrink-0 pl-1 border-l border-white/10">
            {running && (
              <>
                <button
                  type="button"
                  onClick={() => (paused ? onResume?.() : onPause?.())}
                  title={paused ? 'Resume' : 'Pause'}
                  className="p-1.5 rounded-full text-amber-300 hover:bg-amber-400/15 transition"
                >
                  {paused ? <Play className="w-3.5 h-3.5" /> : <Pause className="w-3.5 h-3.5" />}
                </button>
                <button
                  type="button"
                  onClick={onStop}
                  title="Stop"
                  className="p-1.5 rounded-full text-rose-400 hover:bg-rose-500/20 transition"
                >
                  <Square className="w-3.5 h-3.5" />
                </button>
              </>
            )}

            {/* Auto-Free toggle */}
            <button
              type="button"
              onClick={onToggleAutoFree}
              disabled={running}
              title={
                state?.auto_free
                  ? `Auto Free ON (${state?.provider || 'free model'}) — auto-switches on rate limit`
                  : 'Click to auto-switch to Free ($0) model with automatic failover'
              }
              className={`px-1.5 py-0.5 rounded-full text-[9px] font-bold tracking-wider uppercase transition shrink-0 ${
                state?.auto_free
                  ? 'bg-gradient-to-r from-[#fb7185]/30 via-[#a855f7]/35 to-[#22d3ee]/35 text-[#22d3ee] border border-[#22d3ee]/45 shadow-[0_0_8px_rgba(34,211,238,0.28)]'
                  : 'text-slate-400/80 hover:text-white hover:bg-white/10 border border-white/10'
              } disabled:opacity-40`}
            >
              FREE
            </button>

            {/* Voice mic */}
            <button
              type="button"
              onClick={() => (recording ? onStopMic?.() : onStartMic?.())}
              disabled={running}
              title={state?.quota?.short || 'Speak command'}
              className={`p-1.5 rounded-full transition shrink-0 ${
                recording
                  ? 'text-[#22d3ee] bg-gradient-to-tr from-[#fb7185]/25 via-[#a855f7]/25 to-[#22d3ee]/30 shadow-[0_0_10px_rgba(34,211,238,0.45)] animate-pulse'
                  : 'text-slate-300/80 hover:text-[#22d3ee] hover:bg-white/10'
              } disabled:opacity-40`}
            >
              <Mic className="w-[16px] h-[16px]" />
            </button>

            {/* Dashboard */}
            <button
              type="button"
              onClick={onOpenDashboard}
              title={`${state?.provider || 'AlwaysFlow'} · ${state?.quota?.short || 'Open Dashboard'}`}
              className="p-1.5 rounded-full text-slate-300/80 hover:text-[#c084fc] hover:bg-white/10 transition shrink-0"
            >
              <BarChart3 className="w-[15px] h-[15px]" />
            </button>

            {/* Close */}
            <button
              type="button"
              onClick={() => {
                if (!running) onQuit?.();
              }}
              title={running ? 'Stop task before closing' : 'Close AlwaysFlow'}
              className="p-1.5 rounded-full text-slate-400/80 hover:text-[#fb7185] hover:bg-white/10 transition shrink-0"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          {/* Signature coral -> violet -> cyan quota progress hairline along bottom edge */}
          <div
            title={state?.quota?.short || 'Remaining quota'}
            className="pointer-events-none absolute bottom-0 left-6 right-6 h-[2px] bg-white/10 rounded-full overflow-hidden z-10"
          >
            <div
              className={`h-full transition-all duration-500 ${quotaBarGrad}`}
              style={{ width: `${Math.max(3, quotaPct)}%` }}
            />
          </div>
        </div>
      </div>

      {/* Expandable logo-matched glass drawer for responses & confirmations */}
      {showDrawer && message && (
        <div className="relative mt-2 rounded-2xl p-[1px] bg-gradient-to-r from-[#fb7185]/45 via-[#a855f7]/45 to-[#22d3ee]/45 shadow-[0_12px_28px_rgba(0,0,0,0.6)]">
          <div className="rounded-[15px] bg-[#0e101a]/95 backdrop-blur-2xl px-3.5 py-2.5 flex items-start gap-2.5">
            <div className="flex-1 max-h-36 overflow-y-auto text-xs text-slate-100 whitespace-pre-wrap leading-relaxed">
              {message}
            </div>
            <div className="flex items-center gap-1 shrink-0">
              {isAsk ? (
                <>
                  <button
                    type="button"
                    onClick={() => onConfirm?.(true)}
                    className="px-2.5 py-1 rounded-full bg-gradient-to-r from-[#22d3ee] to-[#38bdf8] text-slate-950 text-[11px] font-bold hover:brightness-110 transition"
                  >
                    Allow
                  </button>
                  <button
                    type="button"
                    onClick={() => onConfirm?.(false)}
                    className="px-2.5 py-1 rounded-full bg-gradient-to-r from-[#fb7185] to-rose-500 text-white text-[11px] font-bold hover:brightness-110 transition"
                  >
                    Deny
                  </button>
                </>
              ) : (
                <>
                  <button
                    type="button"
                    onClick={copyMessage}
                    title="Copy"
                    className="p-1.5 rounded-full bg-white/5 text-slate-300 hover:text-[#22d3ee] hover:bg-white/10 transition"
                  >
                    {copied ? <Check className="w-3 h-3 text-emerald-400" /> : <Copy className="w-3 h-3" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => setShowDrawer(false)}
                    title="Hide"
                    className="p-1.5 rounded-full bg-white/5 text-slate-400 hover:text-[#fb7185] hover:bg-white/10 transition"
                  >
                    <Minus className="w-3 h-3" />
                  </button>
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
