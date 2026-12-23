import React, { useEffect, useRef, useState } from 'react';
import OrbView from './components/OrbView';
import PillView from './components/PillView';
import DashboardView from './components/DashboardView';
import OnboardingView from './components/OnboardingView';

const API_BASE = window.alwaysflowDesktop?.apiBase || 'http://127.0.0.1:8788';
const WS_URL = window.alwaysflowDesktop?.wsBase || 'ws://127.0.0.1:8788/ws';

export default function App() {
  const view = new URLSearchParams(window.location.search).get('view') || 'pill';
  const [state, setState] = useState(null);
  const [mode, setMode] = useState('pill'); // 'pill' | 'orb'
  const [micLevel, setMicLevel] = useState(0);
  const [voiceDraft, setVoiceDraft] = useState(null);
  const prevRunning = useRef(false);

  const post = async (path, body) => {
    try {
      await fetch(`${API_BASE}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : '{}',
      });
    } catch {}
  };

  useEffect(() => {
    let ws;
    let closed = false;

    const loadInitial = async () => {
      try {
        const r = await fetch(`${API_BASE}/api/state`);
        const s = await r.json();
        setState(s);
      } catch {}
    };

    const connect = () => {
      if (closed) return;
      ws = new WebSocket(WS_URL);
      ws.onmessage = (evt) => {
        try {
          const msg = JSON.parse(evt.data);
          if (msg.state) {
            setState(msg.state);
          }
          if (msg.type === 'mic_level') {
            setMicLevel(msg.level || 0);
          } else if (msg.type === 'voice_result' && msg.text) {
            setVoiceDraft({ text: msg.text, ts: Date.now() });
            if (view === 'pill') {
              setMode('pill');
              window.alwaysflowDesktop?.setMode('pill', 120);
            }
          } else if (msg.type === 'confirm' && view === 'pill') {
            setMode('pill');
            window.alwaysflowDesktop?.setMode('pill', 128);
          } else if (msg.type === 'done' && view === 'pill') {
            setMode('pill');
            window.alwaysflowDesktop?.setMode('pill', 128);
          }
        } catch {}
      };
      ws.onclose = () => {
        if (!closed) setTimeout(connect, 800);
      };
    };

    loadInitial();
    connect();
    return () => {
      closed = true;
      try {
        ws?.close();
      } catch {}
    };
  }, [view]);

  useEffect(() => {
    if (view !== 'pill' || !state) return;
    const nowRunning = Boolean(state.running);
    if (nowRunning && !prevRunning.current) {
      setMode('orb');
      window.alwaysflowDesktop?.setMode('orb');
    }
    prevRunning.current = nowRunning;
  }, [state?.running, view]);

  if (view === 'dashboard') {
    return (
      <DashboardView
        apiBase={API_BASE}
        liveState={state}
        onOpenOnboarding={() => window.alwaysflowDesktop?.openOnboarding?.()}
      />
    );
  }

  if (view === 'onboarding') {
    return (
      <OnboardingView
        apiBase={API_BASE}
        liveState={state}
        onFinish={() => window.alwaysflowDesktop?.finishOnboarding?.()}
      />
    );
  }

  if (mode === 'orb') {
    return (
      <OrbView
        running={Boolean(state?.running)}
        paused={Boolean(state?.paused)}
        statusText={state?.status_text}
        onExpand={() => {
          setMode('pill');
          window.alwaysflowDesktop?.setMode('pill', state?.running ? 124 : 62);
        }}
      />
    );
  }

  return (
    <PillView
      state={state}
      micLevel={micLevel}
      voiceDraft={voiceDraft}
      onRunTask={(text) => {
        setMode('orb');
        window.alwaysflowDesktop?.setMode('orb');
        post('/api/run', { text });
      }}
      onStop={() => post('/api/stop')}
      onPause={() => post('/api/pause')}
      onResume={() => post('/api/resume')}
      onConfirm={(allow) => post('/api/confirm', { allow })}
      onStartMic={() => post('/api/mic/start')}
      onStopMic={() => post('/api/mic/stop')}
      onSwitchModel={(provider) => post('/api/config', { provider })}
      onToggleAutoFree={() => post('/api/config', { auto_free: !state?.auto_free })}
      onCollapseOrb={() => {
        setMode('orb');
        window.alwaysflowDesktop?.setMode('orb');
      }}
      onOpenDashboard={() => window.alwaysflowDesktop?.openDashboard()}
      onQuit={() => window.alwaysflowDesktop?.quitApp()}
      onResizeHeight={(h) => {
        if (mode === 'pill') {
          window.alwaysflowDesktop?.setMode('pill', h);
        }
      }}
    />
  );
}
