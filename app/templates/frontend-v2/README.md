# HIS Pro Frontend v2.0

This directory is an independent visual and interaction revision of the HIS Pro frontend.
The existing `app/templates/initial frontend` application remains unchanged.

## Run

```powershell
npm install
npm run dev
```

V2 runs on `http://127.0.0.1:5174` by default.

## Architecture

- Existing API and route contracts remain compatible.
- Pages are lazy-loaded and server data uses bounded React Query caching.
- WebSocket events update tenant-scoped caches without polling every page visit.
- Navigation and quick actions are derived from the signed-in role and enabled modules.

## Security boundaries

- Access tokens remain in memory; refresh and CSRF use server-issued cookies.
- Facility, branch, role, and module guards wrap protected routes.
- Cross-origin API URLs are rejected before credentials can be attached.
- Realtime events are checked against the current facility, user, role, and branch.
- The backend remains the final authorization and tenant-isolation authority.

## Vercel staging connection

Create a separate Vercel project for this branch and set its Root Directory to
`app/templates/frontend-v2`. Configure these project environment variables:

- `VITE_API_BASE_URL=/api/v1`
- `HF_BACKEND_URL=https://ohmatt160-his-pro-staging.hf.space` for the current staging Space
- `HF_TOKEN=<server-side Hugging Face read token>` (required by the proxy)
- `HF_REALTIME_WS_URL=<direct WSS endpoint>` only to override the endpoint
  derived from `HF_BACKEND_URL`; use a direct backend URL, never the Vercel proxy

The Vercel API proxy forwards HTTP requests to `HF_BACKEND_URL`, keeping the
backend host and optional token server-side. Do not add `HF_TOKEN` with a `VITE_`
prefix. The public `/api/realtime-config` endpoint derives the WSS address from
server-side `HF_BACKEND_URL` without returning `HF_TOKEN`. The browser connects
directly to the backend because Vercel's HTTP proxy cannot proxy WebSocket
upgrades. The backend must allow the exact Vercel origin in `ALLOWED_ORIGINS`.
Set `PUBLIC_APP_ORIGIN` and the staging backend's allowed frontend origin to the
Vercel deployment origin so email links and browser-origin checks are correct.

## Hospital subdomains

The canonical URL format is `<facility-subdomain>.his-pro.com`; the facility
subdomain is resolved from the immutable `canonical_subdomain` stored by HIS.Pro.
For production, configure `TENANT_BASE_DOMAIN=his-pro.com` in both the production
Vercel project and production backend, and set `PUBLIC_APP_ORIGIN=https://his-pro.com`
in Vercel. The backend uses the tenant base domain to validate tenant-specific
WebSocket origins and binds each socket origin to the authenticated facility.
Add the apex and wildcard domain to the production Vercel project and publish the
DNS/TLS records Vercel provides. Keep the staging project on its Vercel preview
origin and staging backend; do not route the customer domain to staging.

Use the branch's preview deployment for pilot testing. Production secrets and
production backend URLs belong only in the production project's settings.
