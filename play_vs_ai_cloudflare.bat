@echo off
TITLE Splendor Duel - Play vs AI over Cloudflare

:: 1. cloudflared makes the public link; it needs no Cloudflare account
where cloudflared >nul 2>&1
if errorlevel 1 (
    echo cloudflared is not installed. Install it with:
    echo     winget install --id Cloudflare.cloudflared
    echo then run this file again.
    pause
    exit /b 1
)

:: 2. Build the engine, the protocol and the browser client, which the server hosts
echo Building the game...
call npm run build --workspace=packages/game-engine --workspace=packages/protocol --workspace=packages/client
if errorlevel 1 (
    echo Build failed. Aborting.
    pause
    exit /b 1
)

:: 3. Start the game server
echo Starting game server on port 3001...
start "Splendor Server" cmd /k "npm run dev --workspace=packages/server"
timeout /t 4 /nobreak > nul

:: 4. Start the AI bot using the project venv (creates session, prints session ID)
echo Starting AI bot...
start "AI Bot" cmd /k ".venv\Scripts\play-vs-ai.exe"

:: 5. Open the tunnel
echo Opening the Cloudflare tunnel...
start "Cloudflare Tunnel" cmd /k "cloudflared tunnel --url http://localhost:3001"

echo.
echo All systems launched.
echo 1. Open the https://....trycloudflare.com link from the "Cloudflare Tunnel" window on any device.
echo 2. Type your name and the session ID from the "AI Bot" window, then press Join.
echo Anyone with the link can reach the game. Close the "Cloudflare Tunnel" window to take it down.
pause
