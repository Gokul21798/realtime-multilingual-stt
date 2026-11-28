# Real-Time Multilingual Speech-to-Text Service (Procucev AI Assignment)

A full-stack real-time multilingual transcription web application built with **Python (FastAPI WebSockets)**, **React 18**, **PostgreSQL / SQLAlchemy**, and optional **Google Gemini API** multilingual refinement.

## Features
- **Real-Time Multilingual Speech-to-Text:** Live microphone streaming supporting mixed-language speech (Hindi + English `hi-IN`, Tamil + English `ta-IN`, English India `en-IN`).
- **FastAPI WebSocket Streaming (`/ws/transcribe`):** Low-latency bidirectional streaming with optional Gemini API cleanup when `GEMINI_API_KEY` is configured.
- **PostgreSQL / Relational DB CRUD Dashboard:** Create, search, view, inline-edit, and delete saved transcription sessions via REST APIs (`/api/transcriptions`).
- **Docker & Cloud Ready:** Includes `Dockerfile` and `docker-compose.yml` (with PostgreSQL 17) for 1-command local or cloud deployment (Render / Railway).

## Quick Start (Local)
```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
Open `http://localhost:8000` in Chrome or Edge.

## Run with Docker + PostgreSQL 17
```bash
docker compose up --build
```

## Run Tests
```bash
cd backend
pytest -v
```
