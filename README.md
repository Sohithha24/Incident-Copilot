# AI DevOps Incident Copilot

An end-to-end assistant for operations teams: ingest production-style logs, retrieve similar past incidents with RAG (vector search), and run a multi-phase analysis pipeline (triage, root cause, remediation, postmortem) using Anthropic Claude—with optional observability via Langfuse.

## What it does

- **Ingest** log files from `data/logs/`, chunk and embed them for semantic search.
- **Retrieve** the most relevant chunks for a new incident using an in-memory Qdrant index.
- **Analyze** with specialized agents (sequential Anthropic flow, or CrewAI when available): severity triage, root cause, fix steps, and a postmortem-style report.
- **Persist** incident history and feedback under `data/` for dashboards and history views.
- **Expose** a FastAPI backend and a Next.js UI for analysis, monitoring, and history.

## Architecture overview

```mermaid
flowchart LR
  subgraph ui [Web UI]
    Next[Next.js]
  end
  subgraph api [API]
    FastAPI[FastAPI / Uvicorn]
  end
  subgraph pipeline [Pipeline]
    Ingest[Ingest + embeddings]
    Qdrant[Qdrant in-memory]
    Crew[Incident crew / Claude]
  end
  subgraph obs [Observability]
    LF[Langfuse optional]
  end
  Next -->|HTTP| FastAPI
  FastAPI --> Ingest
  Ingest --> Qdrant
  FastAPI --> Crew
  Crew --> Qdrant
  Crew --> LF
```

High level: the browser talks to the API; the API loads or builds an embedding index from `data/logs`, queries Qdrant for context, then calls Claude (with traces sent to Langfuse if configured).

## Tech stack

| Area        | Technologies |
|------------|---------------|
| Backend    | Python 3.11, FastAPI, Uvicorn, Anthropic SDK, Langfuse |
| RAG / ML   | sentence-transformers, NumPy, Qdrant (in-memory client) |
| Agents     | Custom sequential pipeline; optional CrewAI |
| Frontend   | Next.js 14, React 18, Tailwind CSS, Recharts, jsPDF |
| Containers | Docker, Docker Compose |

## Prerequisites

- **Docker Desktop** (or Docker Engine + Compose plugin) for the recommended quick start, **or**
- **Python 3.11+** and **Node.js 20+** for manual setup
- An **Anthropic API key** (required for analysis)
- **Langfuse** keys (optional; tracing and metrics work when configured)

## Quick start with Docker

1. **Clone the repository**

   ```bash
   git clone <your-repo-url>
   cd incident-copilot
   ```

2. **Create environment file**

   ```bash
   copy .env.example .env
   ```

   On macOS/Linux:

   ```bash
   cp .env.example .env
   ```

   Edit `.env` and set your real API keys (see [Environment variables](#environment-variables)).

3. **Start the stack**

   ```bash
   docker compose up --build
   ```

4. **Open the app**

   - UI: [http://localhost:3000](http://localhost:3000)
   - API: [http://localhost:8000](http://localhost:8000) (e.g. `GET /health`, `GET /metrics`)

The compose file mounts `./data` to `/app/data` so incident history and logs persist across container restarts.

## Manual setup without Docker

### Backend

From the repository root (with Python 3.11 and a virtual environment):

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r backend/requirements.txt
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

Ensure `src/` is on the path as in the project (running `uvicorn backend.main:app` from root matches the documented layout).

### Frontend

```bash
cd frontend
npm install
copy ..\.env.example .env.local
```

Set `NEXT_PUBLIC_API_URL=http://localhost:8000` in `frontend/.env.local`, then:

```bash
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

## Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `ANTHROPIC_API_KEY` | Yes | Anthropic API key for Claude |
| `ANTHROPIC_MODEL` | No | Model id (default varies by deployment) |
| `ANTHROPIC_MAX_TOKENS` | No | Max tokens for completions |
| `LANGFUSE_PUBLIC_KEY` | No | Langfuse public key |
| `LANGFUSE_SECRET_KEY` | No | Langfuse secret key |
| `LANGFUSE_HOST` | No | Langfuse host (e.g. `https://us.cloud.langfuse.com`) |
| `NEXT_PUBLIC_API_URL` | Frontend | Backend base URL (Compose sets this for containers) |
| `CORS_ORIGINS` | Backend | Allowed browser origins (defaults include localhost:3000/3001) |

Copy `.env.example` to `.env` and fill in values. Never commit `.env`.

## Project structure

```text
incident-copilot/
├── backend/           # FastAPI app (main.py, requirements.txt, Dockerfile)
├── frontend/          # Next.js app (app/, components/, Dockerfile)
├── src/               # Core pipeline: ingest, RAG, incident crew, Langfuse helpers
├── data/
│   └── logs/          # Sample and real-style log files for indexing
├── docker-compose.yml # Backend + frontend services
├── .env.example       # Template for secrets
└── README.md
```

## How to use the system

1. **Dashboard** — Open the home page for incident metrics and severity trends.
2. **Analyze** — Paste a log snippet or upload a `.log` / `.txt` file; wait for triage, root cause, fixes, and postmortem.
3. **History** — Browse past incidents; open a row for full detail (log, RAG matches, etc.).
4. **Monitoring** — View API health, charts, and Langfuse-related stats when configured.

Use the **Download Postmortem** action on the analyze page (when available) to export a PDF summary.

## Sample logs to test with

Place files under `data/logs/` (included in the repo for demos). Examples:

| File | Useful for |
|------|------------|
| `sample.log` | General smoke test |
| `linux.log` | Linux/syslog-style errors |
| `apache.log` | Web server / HTTP errors |
| `apache_503.log` | HTTP 5xx / availability |
| `kubernetes_crash.log` | Pod / crash loop style |
| `memory_oom.log` | OOM patterns |
| `disk_full.log` | Disk space issues |
| `network_timeout.log` | Timeout / connectivity |
| `hadoop.log`, `zookeeper.log`, `openssh.log` | Stack-specific snippets |

You can paste excerpts from these into **Analyze** or upload copies as files.

## License

See the repository license file if present.
