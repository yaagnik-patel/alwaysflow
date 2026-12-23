import React, { useRef } from 'react';

export default function OrbView({ running, paused, statusText, onExpand }) {
  const dragRef = useRef({ down: false, sx: 0, sy: 0, moved: false });

  const onPointerDown = (e) => {
    if (e.button !== 0) return;
    dragRef.current = { down: true, sx: e.screenX, sy: e.screenY, moved: false };
    window.alwaysflowDesktop?.dragStart?.();
    e.currentTarget.setPointerCapture(e.pointerId);
  };

  const onPointerMove = (e) => {
    const d = dragRef.current;
    if (!d.down) return;
    const dx = e.screenX - d.sx;
    const dy = e.screenY - d.sy;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
      d.moved = true;
    }
    if (d.moved) {
      window.alwaysflowDesktop?.dragStep?.();
    }
  };

  const onPointerUp = (e) => {
    const d = dragRef.current;
    if (!d.down) return;
    d.down = false;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {}
    if (!d.moved) {
      onExpand?.();
    }
  };

  const active = running && !paused;

  return (
    <div
      className="w-[168px] h-[168px] flex items-center justify-center cursor-pointer bg-transparent"
      title={statusText || 'Click to open AlwaysFlow input bar · Drag to move'}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
    >
      {/* Subtle organic SVG liquid wobble filter active only while working */}
      <svg className="absolute w-0 h-0 pointer-events-none" aria-hidden="true">
        <defs>
          <filter id="liquid-wobble" x="-15%" y="-15%" width="130%" height="130%">
            <feTurbulence
              type="fractalNoise"
              baseFrequency="0.018 0.026"
              numOctaves="2"
              seed="3"
              result="noise"
            >
              {active && (
                <animate
                  attributeName="baseFrequency"
                  dur="3.2s"
                  values="0.014 0.022; 0.024 0.032; 0.014 0.022"
                  repeatCount="indefinite"
                />
              )}
            </feTurbulence>
            <feDisplacementMap
              in="SourceGraphic"
              in2="noise"
              scale={active ? 3.2 : 0}
              xChannelSelector="R"
              yChannelSelector="G"
            />
          </filter>
        </defs>
      </svg>

      {/* No box, no circle ring — glow strictly hugs the logo's own silhouette */}
      <div className="relative w-[92px] h-[92px] flex items-center justify-center">
        {/* Soft outer aura shaped exactly like the flame-orb silhouette */}
        <img
          src="./alwaysflow_logo.png"
          alt=""
          aria-hidden="true"
          draggable={false}
          className={`absolute inset-0 w-full h-full object-contain pointer-events-none ${
            active
              ? 'animate-contour-glow'
              : 'opacity-45 scale-[1.06] blur-[9px] saturate-150 brightness-110 transition-all duration-500'
          }`}
        />

        {/* Tight inner contour halo around flame tips + glasses + hand */}
        <div
          className={`relative w-full h-full flex items-center justify-center ${
            active ? 'animate-liquid-breathe' : 'transition-transform duration-300 hover:scale-105'
          }`}
          style={{
            filter: active
              ? 'url(#liquid-wobble) drop-shadow(0 0 6px rgba(255,95,126,0.85)) drop-shadow(0 0 12px rgba(34,211,238,0.75))'
              : 'drop-shadow(0 0 5px rgba(99,102,241,0.55))',
          }}
        >
          <img
            src="./alwaysflow_logo.png"
            alt="AlwaysFlow"
            draggable={false}
            className="w-full h-full object-contain pointer-events-none"
          />

          {/* Liquid glass sheen masked cleanly inside the mascot silhouette */}
          {active && (
            <div
              className="absolute inset-0 logo-silhouette-mask pointer-events-none overflow-hidden"
              style={{
                WebkitMaskImage: "url('./alwaysflow_logo.png')",
                maskImage: "url('./alwaysflow_logo.png')",
              }}
            >
              <div className="w-1/2 h-full bg-gradient-to-r from-transparent via-white/35 to-transparent animate-sheen" />
            </div>
          )}
        </div>

        {paused && (
          <span className="absolute -bottom-2 px-2 py-0.5 rounded-full bg-slate-950/90 border border-amber-500/60 text-[8px] font-bold text-amber-300 tracking-wider shadow">
            PAUSED
          </span>
        )}
      </div>
    </div>
  );
}
