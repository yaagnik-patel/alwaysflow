# AlwaysFlow Setup Guide (Humans & AI Agents)

Give this file directly to an AI coding agent (Antigravity, Cursor, Claude Code, Codex, Windsurf) **or** follow the steps below yourself to set up and run **AlwaysFlow** in minutes.

---

## Prompt for Your AI Coding Agent

Copy and paste this into your AI agent:

```text
Read SETUP.md in https://github.com/yaagnik-patel/alwaysflow and set up AlwaysFlow in my workspace step by step. Install Python dependencies in .venv, build the Electron React/Tailwind UI in alwaysflow-ui/, verify core tests pass, launch AlwaysFlow so Onboarding opens, and never commit any API keys or personal files.
```

---

## Prerequisites

- **Git**
- **Python 3.11+** (3.12 or 3.13 recommended)
- **Node.js 20+ & npm** (for the Windows/Electron Floating Pill, Breathing Orb, Onboarding & Dashboard UI)
- **An AI Provider (Pick One):**
  - **Free ($0):** OpenRouter account with `OPENROUTER_API_KEY` (AlwaysFlow includes **Auto Free** automatic failover across `:free` vision models)
  - **Paid / Fast:** OpenRouter, OpenAI, Anthropic, or Google Gemini API key
  - **100% Local Offline ($0):** [Ollama](https://ollama.com) with a local vision model (`ollama pull qwen2.5vl:7b`)

---

## 1. Clone the Repository

```bash
git clone https://github.com/yaagnik-patel/alwaysflow.git
cd alwaysflow
```

---

## 2. Set Up Python Backend (`.venv`)

### Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

*(If `setuptools` is not installed in offline/editable mode, add a `.pth` file manually:)*

```powershell
Set-Content -Path ".\.venv\Lib\site-packages\alwaysflow.pth" -Value "..\..\..\src" -Encoding Ascii
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

---

## 3. Build the Desktop UI (`alwaysflow-ui` — Pill, Orb, Onboarding & Dashboard)

```bash
cd alwaysflow-ui
npm install
npm run build
cd ..
```

---

## 4. Configure API Keys (Optional — Can Also Be Done Inside Onboarding)

Never put real API keys into `.env.example` or commit `.env` to Git. Either:

- **Option A (Recommended):** Launch AlwaysFlow and paste your key directly in the **Onboarding Wizard** (`Save Key`) — it writes safely to your local OS environment (`HKCU\Environment` on Windows), or turn on **Auto Free ($0)**.
- **Option B (Terminal):**
  - Windows PowerShell (user environment):
    ```powershell
    setx OPENROUTER_API_KEY "<your-key-here>"
    ```
  - macOS / Linux shell:
    ```bash
    export OPENROUTER_API_KEY="<your-key-here>"
    ```

---

## 5. Run AlwaysFlow

### Windows (Floating Prism Pill + Breathing Mascot + Touch Arrow + Onboarding)

Double-click **`alwaysflow.cmd`** or run:

```powershell
.\alwaysflow.cmd
```

On first launch, **AlwaysFlow Onboarding** opens automatically so you can choose **Auto Free ($0)**, paste an API key, or use **Local Ollama**, toggle **Eco Token Saver (~55% fewer tokens)**, and start the Pill.

### macOS

```bash
make app
open app/build/AlwaysFlow.app
```

---

## 6. Verify Everything Works (Agent Checklist)

Run the core test suite and confirm the local backend responds:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_alwaysflow_server.py tests/test_token_opt.py tests/test_win_pill.py tests/test_win_uia.py -q
```

When `alwaysflow.cmd` is running, verify health:

```powershell
Invoke-RestMethod http://127.0.0.1:8788/api/health
# Expected: @{ ok = True; app = "AlwaysFlow" }
```

---

## Security & Contributor Rules

- Never commit `.env`, `runs/`, `*prefs*.json`, logs, or personal paths (all blocked by `.gitignore`).
- Pull Requests target `main`; check [CONTRIBUTING.md](CONTRIBUTING.md) before submitting changes.
