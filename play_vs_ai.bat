@echo off
TITLE Splendor Duel — Play vs AI

:: 1. Build the engine first (sync)
echo Building game engine...
call npm run build --workspace=packages/game-engine --workspace=packages/protocol
if errorlevel 1 (
    echo Build failed. Aborting.
    pause
    exit /b 1
)

:: 2. Start the WebSocket game server
echo Starting game server on port 3001...
start "Splendor Server" cmd /k "npm run dev --workspace=packages/server"

:: Wait for the server to initialize
timeout /t 4 /nobreak > nul

:: 3. Start the AI bot using the project venv (creates session, prints session ID).
::    It plays the model in packages\ai-trainer\models; pass a checkpoint path to use another.
echo Starting AI bot...
start "AI Bot" cmd /k ".venv\Scripts\play-vs-ai.exe"

:: Wait for bot to create the session and print the ID (the first run also compiles its engine)
timeout /t 10 /nobreak > nul

:: 4. Open the human CLI client
echo Opening human player CLI...
start "Human Player" cmd /k "npm run dev --workspace=packages/cli-client"

echo.
echo All systems launched.
echo Look at the "AI Bot" window for the session ID, then enter it in the "Human Player" window.
pause
