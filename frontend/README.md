# Frontend

Next.js (App Router) + React + TypeScript. Dashboard, chat UI and widget will live here.

## Commands (run from this folder)

```powershell
npm install        # install libraries
npm run dev        # start at http://localhost:3000
npm run lint       # code checks
npx tsc --noEmit   # type check
```

## Configuration

`NEXT_PUBLIC_API_URL` sets the backend address (default `http://localhost:8000`). See `.env.example`. Variables starting with `NEXT_PUBLIC_` are visible in the browser, so never put secrets in them.

## More

Full setup and troubleshooting: [docs/DEVELOPMENT_GUIDE.md](../docs/DEVELOPMENT_GUIDE.md). Notes for AI coding tools: [AGENTS.md](AGENTS.md).
