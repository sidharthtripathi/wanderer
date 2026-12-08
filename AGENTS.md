# Wanderer

- Read `docs/product_doc.md` and `docs/spec.md` before changing the user journey.
  The README describes what can currently run.
- The pilot Android app uses the FastAPI service in `backend/ai-orchestrator`.
  `make seed` loads the Gurugram catalogue. `make lint test` checks both backend projects.
- Keep POI IDs, coordinates, routing, and current availability grounded in the
  catalogue or a provider. Preserve place-specific feedback separately from
  broad preferences. Default to silence for route highlights.
- Use a new numbered SQL migration for schema changes. Keep provider credentials
  out of source and use scripted providers in automated tests.
