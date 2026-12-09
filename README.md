# VoiceScribe – Real-time Multilingual Speech-to-Text

Stack: FastAPI + WebSocket, faster-whisper (open source Whisper), SQLAlchemy (SQLite / PostgreSQL), vanilla JS UI.

## Run
```bash
python -m venv venv
venv\Scripts\activate          # Windows   (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env         # Mac/Linux: cp .env.example .env
uvicorn app.main:app --reload
```
Open http://localhost:8000 in Chrome/Edge and allow the microphone.
First start downloads the Whisper model (~500 MB for `small`) – one time only.

## PostgreSQL
`pip install psycopg2-binary`, create a DB (`createdb voicescribe`) and set in `.env`:
`DATABASE_URL=postgresql+psycopg2://postgres:password@localhost:5432/voicescribe`
Tables are created automatically.

## How it works
Browser mic -> AudioWorklet (16 kHz PCM) -> WebSocket -> Whisper decodes every ~1.5 s (live partial text)
-> on Stop, final text is saved to the DB -> dashboard CRUD via /api/transcriptions.

## Tips
- Use "Auto-detect" for Hindi+English mixes; try WHISPER_MODEL=medium for better accuracy (slower on CPU).
- Don't use `--reload` with large models if restarts feel slow.
