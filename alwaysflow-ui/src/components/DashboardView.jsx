import React, { useEffect, useMemo, useState } from 'react';
import { RefreshCw, ShieldCheck, Sparkles, Zap, Search, CheckCircle2 } from 'lucide-react';

function fmtTok(n) {
  const num = Number(n || 0);
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(2)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`;
  return String(num);
}

export default function DashboardView({ apiBase, liveState, onOpenOnboarding }) {
  const [dash, setDash] = useState(null);
  const [catalog, setCatalog] = useState([]);
  const [loadingCatalog, setLoadingCatalog] = useState(false);
  const [filterMode, setFilterMode] = useState('curated');
  const [search, setSearch] = useState('');
  const [customSpec, setCustomSpec] = useState('');
  const [tab, setTab] = useState('models');

  const loadDashboard = async () => {
    try {
      const r = await fetch(`${apiBase}/api/dashboard`);
      const d = await r.json();
      setDash(d);
    } catch {}
  };

  useEffect(() => {
    loadDashboard();
  }, [liveState?.provider, liveState?.token_saver, liveState?.confirmations, liveState?.running]);

  const fetchCatalog = async () => {
    if (loadingCatalog) return;
    setLoadingCatalog(true);
    try {
      const r = await fetch(`${apiBase}/api/catalog`);
      const d = await r.json();
      if (Array.isArray(d.models)) {
        setCatalog(d.models);
      }
    } finally {
      setLoadingCatalog(false);
    }
  };

  const setConfig = async (patch) => {
    await fetch(`${apiBase}/api/config`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    await loadDashboard();
  };

  const state = dash?.state || liveState || {};
  const info = state?.model_info || {};
  const totals = dash?.totals || {};
  const eco = Boolean(state?.token_saver);
  const autoFree = Boolean(state?.auto_free);
  const askOn = Boolean(state?.confirmations);
  const quotaPct = Math.max(0, Math.min(100, Number(state?.quota?.pct ?? 100)));

  const visibleModels = useMemo(() => {
    const base = filterMode === 'curated' ? dash?.models || [] : [...(dash?.models || []), ...catalog];
    const seen = new Set();
    const out = [];
    const q = search.trim().toLowerCase();
    for (const m of base) {
      if (!m?.spec || seen.has(m.spec)) continue;
      seen.add(m.spec);
      if (filterMode === 'free' && !m.is_free) continue;
      if (q && !m.spec.toLowerCase().includes(q) && !(m.name || '').toLowerCase().includes(q)) continue;
      out.push(m);
    }
    return out;
  }, [dash, catalog, filterMode, search]);

  return (
    <div className="min-h-screen w-full bg-slate-950 text-slate-100 p-4 flex flex-col gap-3 overflow-y-auto select-text">
      {/* Header */}
      <div className="flex items-center justify-between bg-slate-900/90 border border-slate-800 rounded-2xl px-4 py-3">
        <div className="flex items-center gap-3">
          <img src="./alwaysflow_logo.png" alt="AlwaysFlow" className="w-10 h-10 object-contain" />
          <div>
            <h1 className="text-base font-bold text-white leading-tight">AlwaysFlow Dashboard</h1>
            <p className="text-xs text-slate-400">API Status · Free vs Paid Pricing · Token Optimizer</p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setConfig({ auto_free: !autoFree })}
            title="Automatically use $0 Free OpenRouter vision models and rotate automatically on rate limits"
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition ${
              autoFree
                ? 'bg-gradient-to-r from-[#fb7185]/20 via-[#a855f7]/25 to-[#22d3ee]/25 text-cyan-200 border-cyan-500/50 shadow-[0_0_12px_rgba(34,211,238,0.2)]'
                : 'bg-slate-800 text-slate-300 border-slate-700 hover:border-slate-500'
            }`}
          >
            <Sparkles className="w-3.5 h-3.5" />
            <span>{autoFree ? 'Auto Free: ON' : 'Auto Free: OFF'}</span>
          </button>

          <button
            type="button"
            onClick={() => setConfig({ token_saver: !eco })}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition ${
              eco
                ? 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70'
                : 'bg-slate-800 text-slate-300 border-slate-700'
            }`}
          >
            <Zap className="w-3.5 h-3.5" />
            <span>{eco ? 'Token Saver: ON (Eco)' : 'Token Saver: OFF'}</span>
          </button>

          <button
            type="button"
            onClick={() => setConfig({ confirmations: !askOn })}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition ${
              askOn
                ? 'bg-amber-950/80 text-amber-200 border-amber-700/70'
                : 'bg-emerald-950/80 text-emerald-300 border-emerald-700/70'
            }`}
          >
            <ShieldCheck className="w-3.5 h-3.5" />
            <span>{askOn ? 'Confirm: Ask' : 'Confirm: Auto'}</span>
          </button>

          <button
            type="button"
            onClick={onOpenOnboarding}
            className="flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-cyan-200 border border-slate-700"
          >
            <span>Setup Guide</span>
          </button>

          <button
            type="button"
            onClick={() => {
              fetch(`${apiBase}/api/quota/refresh`, { method: 'POST' });
              loadDashboard();
            }}
            className="flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-semibold bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Refresh</span>
          </button>
        </div>
      </div>

      {/* Active API & Quota Card */}
      <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-4 flex flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="text-sm font-bold text-white">Active Model: {state?.provider || '—'}</span>
            <span
              className={`px-2 py-0.5 rounded-full text-[11px] font-bold ${
                info.is_free ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-600/40' : 'bg-amber-500/20 text-amber-300 border border-amber-600/40'
              }`}
            >
              {info.tier || 'Checking'}
            </span>
            {info.supports_cache && (
              <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-indigo-500/20 text-indigo-300 border border-indigo-600/40">
                90% Prompt Cache ON
              </span>
            )}
          </div>
          <span className={`text-xs font-semibold ${info.key_ready ? 'text-emerald-400' : 'text-rose-400'}`}>
            {info.key_env}: {info.key_ready ? 'Ready' : 'Missing'}
          </span>
        </div>

        <div className="text-xs text-slate-300">
          API: <span className="text-white font-medium">{info.vendor_name}</span> ({info.base_url}) &nbsp;|&nbsp;
          Decider: <span className="text-emerald-300">{state?.decider_info?.spec} ({state?.decider_info?.tier})</span> &nbsp;|&nbsp;
          Voice: <span className="text-emerald-300">{state?.stt_label}</span>
        </div>

        <div className="pt-1">
          <div className="flex justify-between text-[11px] text-slate-400 mb-1">
            <span>{state?.quota?.short || 'OpenRouter quota'} &nbsp;({state?.quota?.detail || ''})</span>
            <span className="font-bold text-emerald-300">{quotaPct.toFixed(0)}% remaining</span>
          </div>
          <div className="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden">
            <div
              className={`h-full rounded-full transition-all ${quotaPct >= 50 ? 'bg-emerald-500' : quotaPct >= 20 ? 'bg-amber-400' : 'bg-rose-500'}`}
              style={{ width: `${Math.max(2, quotaPct)}%` }}
            />
          </div>
        </div>
      </div>

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-4 gap-3">
        <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold text-slate-400 uppercase">Tasks & Turns</div>
          <div className="text-lg font-bold text-sky-300 mt-1">
            {totals.total_runs || 0} / {totals.total_turns || 0}
          </div>
          <div className="text-[11px] text-slate-500">Logged local runs</div>
        </div>
        <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold text-slate-400 uppercase">Tokens Used</div>
          <div className="text-lg font-bold text-white mt-1">
            {fmtTok((totals.input_tokens || 0) + (totals.output_tokens || 0))}
          </div>
          <div className="text-[11px] text-slate-500">
            {fmtTok(totals.input_tokens)} in · {fmtTok(totals.output_tokens)} out
          </div>
        </div>
        <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold text-slate-400 uppercase">Tokens Saved</div>
          <div className="text-lg font-bold text-emerald-400 mt-1">{fmtTok(totals.saved_tokens)}</div>
          <div className="text-[11px] text-slate-500">{fmtTok(totals.cached_tokens)} cached hits</div>
        </div>
        <div className="bg-slate-900/80 border border-slate-800 rounded-xl p-3">
          <div className="text-[10px] font-bold text-slate-400 uppercase">Est. Spend (USD)</div>
          <div className="text-lg font-bold text-amber-300 mt-1">${Number(totals.total_cost_usd || 0).toFixed(4)}</div>
          <div className="text-[11px] text-slate-500">429 Auto-Failover Active</div>
        </div>
      </div>

      {/* Tabs */}
      <div className="flex items-center justify-between">
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setTab('models')}
            className={`px-3 py-1.5 rounded-xl text-xs font-bold transition ${
              tab === 'models' ? 'bg-blue-600 text-white' : 'bg-slate-900 text-slate-400 hover:text-white'
            }`}
          >
            Models & Free/Paid APIs
          </button>
          <button
            type="button"
            onClick={() => setTab('runs')}
            className={`px-3 py-1.5 rounded-xl text-xs font-bold transition ${
              tab === 'runs' ? 'bg-blue-600 text-white' : 'bg-slate-900 text-slate-400 hover:text-white'
            }`}
          >
            Run History ({dash?.runs?.length || 0})
          </button>
        </div>
      </div>

      {tab === 'models' ? (
        <div className="flex-1 flex flex-col gap-2 min-h-[240px]">
          <div className="flex flex-wrap items-center gap-2">
            {['curated', 'free', 'all'].map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => {
                  setFilterMode(m);
                  if (m !== 'curated' && !catalog.length) fetchCatalog();
                }}
                className={`px-2.5 py-1 rounded-lg text-xs font-semibold border ${
                  filterMode === m
                    ? 'bg-indigo-600 text-white border-indigo-500'
                    : 'bg-slate-900 text-slate-300 border-slate-700'
                }`}
              >
                {m === 'curated' ? 'Presets' : m === 'free' ? 'Free ($0) Only' : 'All Vision/Free'}
              </button>
            ))}

            <button
              type="button"
              onClick={fetchCatalog}
              disabled={loadingCatalog}
              className="flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white disabled:opacity-50"
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span>{loadingCatalog ? 'Fetching Live Catalog...' : 'Fetch Live OpenRouter Models'}</span>
            </button>

            <div className="flex-1 min-w-[160px] flex items-center bg-slate-900 border border-slate-700 rounded-lg px-2 py-1">
              <Search className="w-3.5 h-3.5 text-slate-500 mr-1.5" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter models..."
                className="w-full bg-transparent text-xs text-white focus:outline-none"
              />
            </div>
          </div>

          <div className="flex-1 bg-slate-900/80 border border-slate-800 rounded-xl overflow-auto max-h-[260px]">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 bg-slate-900 text-sky-300 border-b border-slate-800">
                <tr>
                  <th className="p-2.5">Model</th>
                  <th className="p-2.5">Spec</th>
                  <th className="p-2.5">API</th>
                  <th className="p-2.5">Free/Paid</th>
                  <th className="p-2.5">In / Out ($/1M)</th>
                  <th className="p-2.5">Key</th>
                  <th className="p-2.5"></th>
                </tr>
              </thead>
              <tbody>
                {visibleModels.map((m) => {
                  const active = m.spec === state?.provider;
                  return (
                    <tr key={m.spec} className="border-b border-slate-800/60 hover:bg-slate-800/50">
                      <td className="p-2 font-medium text-white">{m.name}</td>
                      <td className="p-2 font-mono text-[11px] text-slate-400">{m.spec}</td>
                      <td className="p-2 text-slate-300">{m.vendor_name}</td>
                      <td className="p-2">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                            m.is_free ? 'bg-emerald-500/20 text-emerald-300' : 'bg-amber-500/20 text-amber-300'
                          }`}
                        >
                          {m.tier}
                        </span>
                      </td>
                      <td className="p-2 text-slate-300">
                        {m.is_free
                          ? '$0 / $0'
                          : m.prompt_per_m != null
                            ? `$${m.prompt_per_m.toFixed(2)} / $${m.completion_per_m.toFixed(2)}`
                            : '—'}
                      </td>
                      <td className="p-2">
                        <span className={m.key_ready ? 'text-emerald-400' : 'text-rose-400'}>
                          {m.key_ready ? 'Ready' : `Need ${m.key_env}`}
                        </span>
                      </td>
                      <td className="p-2 text-right">
                        {active ? (
                          <span className="inline-flex items-center gap-1 text-emerald-400 font-bold">
                            <CheckCircle2 className="w-3.5 h-3.5" /> Active
                          </span>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfig({ provider: m.spec })}
                            className="px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-bold"
                          >
                            Use
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="flex items-center gap-2 bg-slate-900 border border-slate-800 rounded-xl p-2">
            <span className="text-xs text-slate-400">Custom model spec:</span>
            <input
              value={customSpec}
              onChange={(e) => setCustomSpec(e.target.value)}
              placeholder="e.g. openrouter:nvidia/nemotron-3.5-super-vl:free or gemini:gemini-3-flash-preview"
              className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1 text-xs text-white focus:outline-none"
            />
            <button
              type="button"
              onClick={() => {
                if (customSpec.trim()) {
                  setConfig({ provider: customSpec.trim() });
                  setCustomSpec('');
                }
              }}
              className="px-3 py-1 rounded-lg bg-slate-700 hover:bg-slate-600 text-xs font-bold text-white"
            >
              Apply
            </button>
          </div>
        </div>
      ) : (
        <div className="flex-1 bg-slate-900/80 border border-slate-800 rounded-xl overflow-auto max-h-[300px]">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-900 text-sky-300 border-b border-slate-800">
              <tr>
                <th className="p-2.5">Task</th>
                <th className="p-2.5">Model</th>
                <th className="p-2.5">Tier</th>
                <th className="p-2.5">Turns</th>
                <th className="p-2.5">In / Out</th>
                <th className="p-2.5">Saved</th>
                <th className="p-2.5">Cost ($)</th>
                <th className="p-2.5">Status</th>
              </tr>
            </thead>
            <tbody>
              {(dash?.runs || []).map((r) => (
                <tr key={r.session_id} className="border-b border-slate-800/60 hover:bg-slate-800/50">
                  <td className="p-2 text-white max-w-[220px] truncate">{r.task}</td>
                  <td className="p-2 font-mono text-[11px] text-slate-400">{r.provider.split(':').pop()}</td>
                  <td className="p-2 text-slate-300">{r.tier}</td>
                  <td className="p-2">{r.turns}</td>
                  <td className="p-2">{fmtTok(r.input_tokens)} / {fmtTok(r.output_tokens)}</td>
                  <td className="p-2 text-emerald-400">{fmtTok(r.saved_tokens)}</td>
                  <td className="p-2">{r.cost_usd != null ? `$${r.cost_usd.toFixed(4)}` : '—'}</td>
                  <td className="p-2 text-slate-300">{r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
