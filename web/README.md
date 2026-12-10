# web/

Local RAG's own interface: React, TypeScript, Vite, Tailwind and shadcn/ui.
`npm run build` writes `web/dist`, which `interface/server.py` serves and
`build.py` bundles. People who use the app never need Node.

Needs Node 22.12 or newer.

```bash
npm ci
```

## Work on it

With sample data, no Python needed:

```bash
npm run dev:fake
```

With the real server, from the repository root in one terminal and `web/` in
another (`/api` is forwarded; set the same `LOCALRAG_API_TOKEN` for both if you
use one):

```bash
python -m interface.server --port 8765
```

```bash
npm run dev
```

In the app itself, build it and start the launcher from the repository root:

```bash
npm --prefix web run build
```

```bash
LOCALRAG_UI=web python launcher.py
```

Before a pull request: `npm run lint`, `npm test` and `npm run build` (which
also checks types). CI runs the same.

## Layout

```
src/
  api.ts         Typed client for /api, and the only file that may call fetch
  api-types.ts   What the server sends and expects
  fake-api.ts    Sample data for dev:fake; not part of the real build
  app.tsx        The shell: sidebar and the open screen
  index.css      Design tokens (light and dark), under shadcn/ui's names
  components/    Shared pieces; ui/ holds shadcn/ui components
  screens/       Chat (#63), Library (#64), Settings (#65)
  lib/           Router, theme, loading, dates, conversations (threads.ts), citations
```

- Add a shadcn/ui component with `npx shadcn@latest add NAME`.
- Use the colour tokens (`bg-muted`, `text-primary`), not fixed colours, so
  both themes work.
- Fonts ship with the app. Load nothing from the internet: the app works offline.
- Don't keep settings in the browser's storage. The app's port changes at every
  launch, and storage belongs to one port.
