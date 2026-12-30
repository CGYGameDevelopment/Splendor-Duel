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

Builds the engine and protocol, starts the server, and opens two CLI client windows:

```bash
start_cli_client.bat
```

Or manually:

```bash
npm run build --workspace=packages/game-engine --workspace=packages/protocol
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
npm run build --workspace=packages/game-engine --workspace=packages/protocol
npm run dev --workspace=packages/server        # port 3001
npm run dev:lan --workspace=packages/client    # port 5173, reachable from your network
```

Open the `Network:` address Vite prints (e.g. `http://192.168.1.20:5173`) on the phone.
The lobby fills in the matching server address. If the page does not load, allow ports
5173 and 3001 through the computer's firewall.

`dev:lan` exposes the dev server to everyone on the network, so use it only on one you trust.

---

## Play Against the AI

### In the browser, with nothing else running

`packages/client` can play the AI by itself: open the page and press **Play the AI**. The rules,
the network and the search all run on the device, so the built page works from any static host. The
first game downloads the network (4 MB). The game is kept in the browser's storage and survives a
reload or a closed tab. The start screen sets who goes first and how long the AI may think per
decision.

```bash
npm run build --workspace=packages/game-engine --workspace=packages/protocol --workspace=packages/client
npm run preview --workspace=packages/client
```

To host it on Cloudflare Pages, use that build command and the output folder `packages/client/dist`.
Online games against a person still need the server; enter its address on the start screen.

Cloudflare rebuilds the site each time something reaches `main`. If it says the project is
disconnected from Git, give its GitHub app access to this repository again (GitHub → Settings →
Applications → Cloudflare Workers and Pages → Configure). The next change to `main` starts a build.

To see how well a phone copes, open `/check.html` on it. It measures how many positions per second the
AI looks at with 1 to 4 workers and, in the full check, whether the phone slows down over 10 minutes.

### With the Python bot

A trained model ships in `packages/ai-trainer/models/`. Install the Python package once:

```bash
cd packages/ai-trainer
pip install -e .
```

Then start the server, start the bot, and join its session from the CLI or browser client:

```bash
npm run dev --workspace=packages/server        # port 3001
play-vs-ai                                     # prints a session ID
npm run dev --workspace=packages/cli-client
```

Or use `play_vs_ai.bat`, which does all of that. `play-vs-ai --rounds N` sets how far the bot
looks ahead: higher is stronger and slower, `0` plays on instinct alone. The default, 512, takes
about a second per decision on a 4-core machine; try 128 if that is too slow.

### From anywhere, through Cloudflare

[cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)
gives the game on your computer a temporary public link, with no Cloudflare account. Install it,
then run `play_vs_ai_cloudflare.bat`, or by hand:

```bash
npm run build --workspace=packages/game-engine --workspace=packages/protocol --workspace=packages/client
npm run dev --workspace=packages/server              # port 3001, hosts the page and the game
play-vs-ai                                           # prints a session ID
cloudflared tunnel --url http://localhost:3001       # prints the link
```

Open the `https://....trycloudflare.com` link on any device and join with the session ID. Anyone
with the link can reach the game until you stop `cloudflared`.

The bot saves finished games to `packages/ai-trainer/games/` (no names; not committed; turn it off
with `--no-save-games`). `human-games` reports how well the network reads them.

---

## AI Training

Training needs only the Python package; the game runs inside the trainer process.

```bash
train --iterations 1000                                  # fresh run
train --resume checkpoints/latest.pt --iterations 500    # continue one
play-vs-ai checkpoints/best.pt                           # play the result
```

`train` learns without looking ahead, which is the quick way to a decent network. `train-search`
takes over from there and teaches the network what its own look-ahead search finds. It starts from
the shipped model, runs on the CPU's cores, and needs hours:

```bash
train-search --generations 20
train-search --resume checkpoints/search/latest.pt --generations 20
```

Other machines can help by making games: `scripts/make_games.py` writes them to a file, and
`train-search --extra <folder>` learns from every such file in the folder.

`benchmark` measures a player against the fixed models in `models/rivals/`, or any other:

```bash
benchmark checkpoints/search/best.pt:16x32               # with search: 16 worlds x 32 rounds
benchmark checkpoints/search/best.pt:16x32 --against models/splendor-duel.pt:16x32
```

Or use the interactive launcher for `train`, `start_the_ai_trainer.bat`. Add `--bf16` to any of them on a GPU, or on a CPU
with AVX512-BF16 or AMX: it is faster there and slower elsewhere.

How the AI works:

| Module | Role |
|---|---|
| `engine.py` | Compiled (Numba) port of the game rules, about a thousand times faster than the TypeScript engine |
| `observation.py` | What the network sees: only what a player could see at the table |
| `model.py` | Policy + value network |
| `self_play.py`, `ppo.py`, `train.py` | Reinforcement learning by self-play (PPO) with a league of past snapshots |
| `search.py` | Look-ahead search the bot runs on top of the network |
| `expert_play.py`, `expert.py` | Training on the results of that search (`train-search`) |
| `benchmark.py` | Matches against fixed rivals, with search on, over all cores |
| `game_log.py` | Games people played against the bot, for testing |

The TypeScript engine remains the authority on the rules. After changing it, regenerate the
recordings the port is tested against, and update `engine.py` if they no longer replay:

```bash
npm run build -w packages/game-engine -w packages/protocol
node packages/ai-trainer/scripts/generate_action_fixture.js
node packages/ai-trainer/scripts/generate_engine_fixture.js
npm run test:python
```

### The AI in the browser

`packages/client/src/ai` ports the bot to TypeScript, on top of the real `game-engine`:

| File | Port of |
|---|---|
| `observation.ts`, `actionSpace.ts` | `observation.py`, `action_space.py` |
| `clientState.ts` | `client_state.py`, and dealing the hidden cards from `search.py` |
| `search.ts` | `search.py`, without tree reuse, root noise and bf16 |
| `chooseAction.ts` | `choose_action` in `bot_client.py`; shares the worlds out over the workers |
| `wasm/network.c` | `model.py`, the only part not in TypeScript |

Workers cannot share memory on a plain static host, so each searches its own worlds and their visit
counts are added up. The bot is given only what `toClientState` shows its seat, plus the cards it saw
reserved from the pyramid.

The files in `wasm/` are committed because the hosting build has only Node. `export_network.py` drops
neurons that hardly ever fire and rounds the big matrices to 8 bits, which makes the bot about three
times faster and leaves its judgement all but unchanged.
After training a new model or changing `network.c`, remake them and the test's fixture, then check
the port against Python:

```bash
pip install -e packages/ai-trainer ziglang==0.17.1
python packages/client/scripts/build_wasm.py
python packages/client/scripts/export_network.py
npx tsx packages/client/scripts/match.ts --deals 4 --record situations.jsonl
python packages/client/scripts/make_parity.py situations.jsonl parity.json.gz
npx tsx packages/client/scripts/check_parity.ts parity.json.gz
python packages/client/scripts/make_parity.py situations.jsonl packages/client/src/ai/__tests__/parity.json.gz 40
```

`match.ts` plays the browser bot against the Python bot; see its header for the options.

The pictures of the gems, tokens and wood in `src/components/Gem/art` are committed too. They are made
by `python packages/client/scripts/render_gems.py`, which needs `numpy` and `pillow`.

---

## Packages

| Package | Description |
|---|---|
| `packages/game-engine` | Core game logic — types, reducer, legal moves, helpers |
| `packages/protocol` | Shared client/server WebSocket message and sanitized-state types |
| `packages/server` | Express + WebSocket multiplayer server |
| `packages/cli-client` | Terminal client for local play |
| `packages/ai-trainer` | Python reinforcement learning pipeline, trained model and bot |
| `packages/client` | React + Vite frontend: online games, and the AI in the browser |
