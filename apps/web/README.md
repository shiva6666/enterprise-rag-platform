# apps/web

Minimal Phase 1 Next.js frontend:
- Dev HS256 JWT persona switcher (`grp:eng` vs `grp:finance`) to visually verify ACL isolation
- Document upload panel (PDF, DOCX, Markdown, HTML, TXT) with classification + ACL group tags
- SSE streaming chat pane (`POST /v1/chat/stream`) with inline clickable `[S#]` citation pills and source provenance drawer

## Run Locally

```bash
cd apps/web
npm install
npm run dev
```

Open http://localhost:3000 (expects `rag-api` on `http://127.0.0.1:8000`; override via `NEXT_PUBLIC_API_BASE`).

## Run in the Full Docker Stack

From the repository root, run `make up` to build and start the API, worker, and web app with their infrastructure dependencies. The web image uses Next.js standalone output and runs its production server on `http://127.0.0.1:3000`; Docker builds it without requiring Node.js on the host. See the [root setup guide](../../README.md#run-the-full-stack-with-docker) for startup, logs, and shutdown commands.
