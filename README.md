<div align="center">
  <img src="assets/alwaysflow_hero.gif" alt="AlwaysFlow Animated Mascot and Floating Prism Pill" width="100%" />

  <p align="center">
    <a href="SETUP.md"><img src="https://img.shields.io/badge/Setup-Human_%26_AI_Agent-22d3ee?style=for-the-badge" alt="Setup Guide"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-a855f7?style=for-the-badge" alt="MIT License"></a>
    <img src="https://img.shields.io/badge/Windows-Electron_%2B_Python-0078D4?style=for-the-badge" alt="Windows Electron + Python">
    <img src="https://img.shields.io/badge/macOS_%26_Linux-Supported-1e293b?style=for-the-badge" alt="macOS and Linux">
  </p>
</div>

---

**AlwaysFlow** is a free, open-source (MIT) **alternative to OpenAI Skydive** built around a calm, floating **Prism Search Pill** and a **Liquid Breathing Mascot Orb**. Type a task or speak into the mic — AlwaysFlow morphs into its floating mascot while executing, shows a **live visual pointer arrow** where it interacts, targets real OS & browser UI elements via **Windows UI Automation**, and works with any AI model (OpenRouter `$0` Auto-Free, Claude, Gemini, OpenAI, or local Ollama).

> **Set up in 1 step with an AI Agent (or manually):** Open **[SETUP.md](SETUP.md)** and hand it to Antigravity, Cursor, Claude Code, Codex, or follow the 5-minute steps yourself.

---

## What is AlwaysFlow? (Open-Source Alternative to OpenAI Skydive)

AlwaysFlow is an open-source, MIT-licensed desktop voice and screen automation agent for **Windows, macOS, and Linux** — designed as a model-agnostic, `$0`-friendly alternative to OpenAI Skydive (which launched locked to macOS + OpenAI paid plans). Unlike tools that lock you to one vendor or blindly guess screen coordinates, AlwaysFlow reads live native UI controls and Chromium webpage DOM elements (`#N` targeting) via Windows UI Automation while automatically masking password fields (`role: "password"`). It pairs an Electron + React + Tailwind Floating Prism Pill (auto-collapsing into a breathing mascot orb after 5 seconds idle) with an **Eco Token Saver** that cuts prompt tokens by ~55%, ephemeral prompt caching, and **Auto-Free OpenRouter failover** (`429`, `402`, `503`) so workflows keep running free or completely offline with Ollama.

---

## AlwaysFlow vs OpenAI Skydive

| Feature | AlwaysFlow (Open Source) | OpenAI Skydive |
| --- | --- | --- |
| **Platforms** | **Windows** (Electron + UIA), macOS, Linux | macOS-first at launch (Windows pending) |
| **License & Price** | **Free / MIT Open Source** (`$0` with Auto-Free or Ollama) | Closed-source, requires `$100+/mo` ChatGPT Pro or Business Premium |
| **Supported Models** | **Any model:** OpenRouter `:free`, Gemini, Claude, OpenAI, **Ollama Local** | OpenAI models only |
| **Floating UI** | **Prism Search Pill** + **Breathing Mascot Orb** + Touch Arrow | Desktop overlay |
| **Token Optimization** | **Eco Token Saver** (~55% fewer tokens) + 429/402 Auto-Free rotation | Managed cloud usage |
| **Privacy & Control** | UIA password stripping, local OS env keys, offline Ollama mode | Cloud OpenAI account required |

---

## Highlights

- **Floating Prism Search Pill (Electron + React + Tailwind)**
  - Obsidian glass capsule with an animated **coral → violet → cyan** prism border matched to the AlwaysFlow mascot.
  - Press **Enter** to run right away — zero clutter, draggable anywhere on screen, with an expandable response/approval drawer.
  - Offline **Voice-to-Textbox**: speak into the mic and inspect/edit your transcribed command directly inside the input box before running.
  - Inline **`FREE`** chip to toggle **Auto Free (`$0`)** mode in one click, plus a live quota progress hairline along the bottom rim.
- **Breathing Liquid Mascot Orb**
  - When a task starts, the Pill smoothly collapses into the AlwaysFlow floating mascot with a contour-hugging glow (no box or hard border ring).
  - Click the mascot anytime to expand back into the Pill, pause, stop, or read progress.
- **Touch Arrow Overlay & Windows UI Automation (`#N` Targeting)**
  - Draws a crisp non-intrusive visual arrow overlay showing where AlwaysFlow clicks or types.
  - Queries Windows UI Automation + Chromium DOM (`UIA_DOCUMENT`) directly so vision models target exact `#N` buttons, fields, and webpage links reliably across Chrome, Edge, desktop apps, and Electron windows—while masking password fields automatically (`role: "password"`).

<div align="center">
  <img src="assets/alwaysflow_pill_to_orb.gif" alt="AlwaysFlow Pill morphing into Floating Orb and clicking UIA #1 target with Touch Arrow" width="760" />
</div>

- **Auto-Free Rotation & Token Optimizer (`Eco`)**
  - Built-in **Auto Free** mode rotates cleanly through `:free` OpenRouter vision models on HTTP `429`, `402` (insufficient credits), or `502`/`503` provider errors so tasks keep moving.
  - **Eco Token Saver** cuts input tokens by ~55% using adaptive `1024px` frames, 75-element filtering, compact prompts, and OpenRouter/Anthropic/Gemini prompt caching (`cache_control: ephemeral`).
- **3-Step Onboarding & Live API Dashboard**
  - First-launch **Onboarding Wizard** lets you choose **Auto Free (`$0`)**, **Fast Paid APIs**, or **100% Offline Ollama**, and saves keys safely to your local Windows Environment (`HKCU\Environment` — never committed to Git).
  - **Dashboard** shows active vendor/model, Free vs. Paid pricing (`$/1M`), live OpenRouter daily free quota/USD credits, run history, tokens saved, and one-click model switching.

<div align="center">
  <img src="assets/alwaysflow_dashboard_anim.gif" alt="AlwaysFlow Eco Token Saver and Auto-Free Failover Live Dashboard" width="760" />
</div>

---

## Quick Start

### Option A — Ask an AI Coding Agent

Copy and paste this into your AI agent:

```text
Read SETUP.md in https://github.com/yaagnik-patel/alwaysflow and set up AlwaysFlow step by step in my workspace.
```

### Option B — Manual Setup (Windows)

```powershell
git clone https://github.com/yaagnik-patel/alwaysflow.git
cd alwaysflow

# 1. Python environment
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 2. Build the React + Tailwind Electron UI
cd alwaysflow-ui
npm install
npm run build
cd ..

# 3. Launch AlwaysFlow (Pill + Onboarding + Dashboard)
.\alwaysflow.cmd
```

See **[SETUP.md](SETUP.md)** for full Windows, macOS, Linux, Ollama offline, and verification commands.

---

## Supported Backends

| Backend | Format Example | Notes |
| --- | --- | --- |
| **OpenRouter (Auto Free `$0`)** | `openrouter:google/gemma-4-31b-it:free` | Automatic rotation on `429` / `402` / downtime |
| **OpenRouter (Paid / Cached)** | `openrouter:anthropic/claude-haiku-5.5` | Prompt caching + automatic fallback to `:free` on credit limit |
| **Google Gemini** | `gemini:gemini-3-flash-preview` | Direct Gemini API or `gemini-live:` |
| **Anthropic / OpenAI** | `anthropic:claude-sonnet-4.6`, `openai:gpt-4o-mini` | Direct vendor APIs (`ANTHROPIC_API_KEY` / `OPENAI_API_KEY`) |
| **Ollama (Offline Local)** | `ollama:qwen2.5vl:7b` | Zero API key, zero internet |

---

## CLI & MCP Usage

```powershell
# Launch desktop UI (Pill + Orb + Dashboard + Onboarding)
.\.venv\Scripts\python.exe -m alwaysflow.cli ui

# Run a single CLI task (dry-run by default; add --live to act)
.\.venv\Scripts\python.exe -m alwaysflow.cli run --dry-run --text "scroll down"

# Check API keys, providers, and system readiness
.\.venv\Scripts\python.exe -m alwaysflow.cli doctor

# Expose AlwaysFlow over MCP (stdio)
.\.venv\Scripts\python.exe -m alwaysflow.cli mcp
```

---

## Architecture Overview

```text
alwaysflow/
├── alwaysflow-ui/            # Electron + React + Tailwind (PillView, OrbView, OnboardingView, DashboardView)
├── src/alwaysflow/
│   ├── ui_server.py          # Starlette HTTP + WebSocket bridge (127.0.0.1:8788)
│   ├── token_opt.py          # Eco Token Saver, OpenRouter /key quota, pricing & run analytics
│   ├── act/
│   │   ├── win_uia.py        # Windows UIA + Chromium UIA_DOCUMENT element scanner
│   │   ├── open_win.py       # URL/app launcher with foreground settle detection
│   │   └── windows.py        # DPI-aware SendInput input injection
│   ├── win_overlay.py        # Floating target arrow overlay
│   ├── win_speech.py         # Offline Windows Speech microphone capture & transcription
│   ├── brain/                # Streaming planner loop, prompt builder, change gating
│   └── providers/            # Thin HTTP adapters (OpenRouter, Gemini, Anthropic, OpenAI, Ollama)
├── assets/                   # Mascot PNG/ICO & showcase artwork
├── SETUP.md                  # Step-by-step workspace setup for humans & AI agents
└── CONTRIBUTING.md           # PR guidelines, test suite & security rules
```

---

## Privacy & Safety

- **No Secrets in Repo:** API keys are read strictly from environment variables and ignored by `.gitignore` (`runs/`, `.env`, `*prefs*.json`, `*.log`).
- **Password Protection:** Windows UIA strips all password fields into `role: "password"` with blank values so secrets are never captured in element tables.
- **User Control:** Click the floating Orb anytime to pause, resume, or stop; press **`Esc`** twice to abort all active actions immediately.

---

## How Does AlwaysFlow Cut Token Costs & Switch Free Models?

| Mode / Feature | Frame & UI Scan Budget | API Cost / Fallback Behavior | Best For |
| --- | --- | --- | --- |
| **Auto Free (`$0`)** | 1024px adaptive + 75 UIA elements | Automatically rotates OpenRouter `:free` vision models on `429` / `402` / `503` | Everyday tasks at zero cost |
| **Eco Token Saver (`ON`)** | Compact prompt + 5-turn window + caching | Cuts input tokens by ~55% with Anthropic/Gemini prompt caching | Maximum speed & minimal spend |
| **Ollama Local (`$0`)** | Runs against local `127.0.0.1:11434` | 100% offline (`ollama:qwen2.5vl:7b`), zero external network egress | Strict offline privacy |
| **Full / Unthrottled** | >=1280px frames + 150 UIA elements | Paid APIs with automatic `:free` safety fallback on credit limit (`402`) | Dense UI layouts |

---

## Frequently Asked Questions (FAQ)

### What is the best free open-source alternative to OpenAI Skydive on Windows?
**AlwaysFlow** is a free, MIT-licensed open-source alternative to OpenAI Skydive that runs natively on Windows (with an Electron Floating Prism Pill, Windows UI Automation `#N` element targeting, Touch Arrow overlay, and offline voice-to-textbox), as well as macOS and Linux — with support for `$0` OpenRouter free vision models and local Ollama models.

### How do I run AlwaysFlow for free without paying API fees?
Click the **`FREE`** chip inside the Floating Prism Pill (or enable **Auto Free** in the Onboarding Wizard / Dashboard). AlwaysFlow automatically uses `$0` OpenRouter `:free` vision models and rotates to backup `:free` models if one hits a `429` rate limit. You can also run 100% offline with Ollama (`ollama:qwen2.5vl:7b`).

### Does AlwaysFlow protect passwords and API keys?
Yes. Windows UI Automation marks password inputs as `role: "password"` with blank text, API keys stay inside OS environment variables (`HKCU\Environment` on Windows) rather than repository files, and `.gitignore` excludes `.env`, `runs/`, and local preferences.

### How can an AI coding agent set up AlwaysFlow for me?
Hand **[SETUP.md](SETUP.md)** to Antigravity, Cursor, Claude Code, or Codex — it contains a copy-paste prompt and verified build steps for `.venv`, `alwaysflow-ui`, and `pytest`.

### How do developers contribute to AlwaysFlow?
1. **Fork** [yaagnik-patel/alwaysflow](https://github.com/yaagnik-patel/alwaysflow) on GitHub.
2. Create a feature branch (`git checkout -b feat/my-improvement`) and follow **[SETUP.md](SETUP.md)**.
3. Add or update unit tests and run `pytest` cleanly.
4. Open a **Pull Request** targeting `main` using [CONTRIBUTING.md](CONTRIBUTING.md) (`main` is protected for maintainer-reviewed merges).

---

## Contributing

Contributions are welcome! Check open issues or pick up UI components, provider adapters, or Windows/macOS/Linux automation improvements via **[CONTRIBUTING.md](CONTRIBUTING.md)**. Please run `pytest` before opening a Pull Request targeting `main`.
