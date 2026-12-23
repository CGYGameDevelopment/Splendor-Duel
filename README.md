# Splendor Duel

A TypeScript monorepo implementation of the **Splendor Duel** board game, with a Python reinforcement learning training pipeline.

See `CLAUDE.md` for architecture principles, coding conventions, and game rules guidance.  
See `rulebook.md` for the authoritative game rules.

---

## Prerequisites

- **Node.js** v20+
- **npm** v10+
- **Python** 3.11+ (AI trainer only)

---

## Install & Build

```bash
npm install
npm run build       # builds all packages
npm run test        # runs all tests
```

---

## Play Locally (2 players)

Builds the engine, starts the server, and opens two CLI client windows:

```bash
start_cli_client.bat
```

Or manually:

```bash
npm run build --workspace=packages/game-engine
npm run dev --workspace=packages/server        # port 3001
npm run dev --workspace=packages/cli-client    # repeat for player 2
```

To play in the browser instead (server + Vite dev server on port 5173, opens two tabs):

```bash
start_gui_client.bat
```

### On your phone

With the phone on the same Wi-Fi as the computer:

```bash
npm run build --workspace=packages/game-engine
npm run build --workspace=packages/protocol
npm run dev --workspace=packages/server        # port 3001
npm run dev:lan --workspace=packages/client    # port 5173, reachable from your network
```

Open the `Network:` address Vite prints (e.g. `http://192.168.1.20:5173`) on the phone.
The lobby fills in the matching server address. If the page does not load, allow ports
5173 and 3001 through the computer's firewall.

`dev:lan` exposes the dev server to everyone on the network, so use it only on one you trust.

---

## AI Training

Requires the game sim server running alongside the Python trainer.

**1. Start the AI game sim server:**
```bash
npm run dev --workspace=packages/ai-game-sim   # HTTP server for Python env
```

**2. Install the Python package (once):**
```bash
cd packages/ai-trainer
pip install -e .
```

**3. Run training:**
```bash
train
```

Or use the interactive launcher (starts the game sim, then offers fresh/resume training):
```bash
start_the_ai_trainer.bat
```

**4. Play against the trained bot:**
```bash
.venv\Scripts\play-vs-ai.exe checkpoints\best.pt
```

Or use the convenience launcher (starts all servers + CLI in separate windows):
```bash
play_vs_ai.bat
```

---

## Packages

| Package | Description |
|---|---|
| `packages/game-engine` | Core game logic — types, reducer, legal moves, helpers |
| `packages/protocol` | Shared client/server WebSocket message and sanitized-state types |
| `packages/server` | Express + WebSocket multiplayer server |
| `packages/cli-client` | Terminal client for local play |
| `packages/ai-game-sim` | HTTP server wrapping game-engine for Python AI training |
| `packages/ai-trainer` | Python PPO reinforcement learning pipeline |
| `packages/client` | React + Vite frontend (not actively developed) |
