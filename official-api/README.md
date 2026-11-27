# Official fleet API (experimental)
Deploy this directory as a separate Vercel project, root directory official-api, using Hobby only if eligible. Set TRANSIT_BRIDGE_TOKEN as a secret environment variable. Do not commit it.
GET /api/fleet?q=K23&limit=20 with Authorization: Bearer <token>.
Supports K23, K16, B16, K86, M86. Catalog frozen 2026-11-27; refresh before production. M86 matching unresolved. No ETA support. No Croma fallback. No background polling. Check upstream usage terms and Vercel free limits before deployment.
