# External API Verification & Setup Status (Phase 9B)

**Verification Date:** 2026-12-08  
**Environment Inspection:** Local development environment checked safely without logging or printing any secret values.

---

## 1. Current Local Configuration Status

| Integration | Env Flags Checked | Current Local Status | Behavior Observed |
| :--- | :--- | :--- | :--- |
| **Gemini AI (`google-genai`, Interactions API)** | `HAS_GEMINI_KEY=False`<br>`GEMINI_MODEL=gemini-3.5-flash-lite`<br>`AI_ENABLED=True` | **Pending live API key** | Deterministic local fallbacks execute cleanly across Candidate Overview, AI Resume Search, Follow-Up Suggestions, AI Interview Summary (`deterministic-fallback` badge verified live in Chrome), and Private Feedback Draft. External calls enforce `store=False` when configured. |
| **Daily.co Video Rooms** | `HAS_DAILY_KEY=False`<br>`VIDEO_PROVIDER=daily` | **Pending live API key** | Missing credentials display a safe actionable notice instead of crashing; manual HTTPS meeting links (`https://...`) work end-to-end with time-windowed participant authorization (`Join Interview` / `Join Meeting`) and `.ics` calendar downloads. |
| **GitHub REST API** | `HAS_GITHUB_TOKEN=False`<br>`GITHUB_API_BASE_URL=https://api.github.com` | **Unauthenticated live path active (60 req/hr limit)** | Live public lookup succeeded on initial `octocat` smoke test in Phase 9A and hit GitHub's unauthenticated rate limit on subsequent automated runs (`GitHub API rate limit reached. Try again later or configure GITHUB_API_TOKEN.`), displaying neutral `"Analysis unavailable"` / `N/A` cleanly without blocking hiring workflows. |

---

## 2. Live Verification Scope & Test Coverage

- **Live External Calls Executed Without Paid Billing:**
  - Public GitHub REST API verified live (success + unauthenticated rate-limit graceful fallback).
  - Live **Gemini** and **Daily.co** HTTP calls require personal API keys (`GEMINI_API_KEY`, `DAILY_API_KEY`) which are **not yet present in local `.env`**. Billing or paid quotas were **not** enabled.
- **Mocked & Integration Test Verification (`hirelens_ai_test`):**
  - Mocked Google GenAI SDK tests cover `store=False`, schema validation, retry/rate-limit handling, prompt-size limits, and fallback output persistence.
  - Mocked Daily.co API tests cover private room creation, room reuse, short-lived meeting token generation, time-window guards, and missing-key fallback.
  - Manual HTTPS link scheduling, `.ics` export, and Chrome UI verification cover full non-API fallback paths end-to-end.

---

## 3. Manual Setup Instructions (Free Tier Only)

Before enabling live Gemini AI and Daily.co video rooms for Phase 9C deployment, add your own free-tier keys to `.env` (never commit `.env`):

### A. Google Gemini API (`GEMINI_API_KEY`)
1. Open Google AI Studio and create a **free-tier** API key (do **not** enable billing automatically unless intentionally desired).
2. Add to `.env`:
   ```env
   GEMINI_API_KEY=your-gemini-api-key
   GEMINI_MODEL=gemini-3.5-flash-lite
   AI_ENABLED=True
   ```
3. Restart `runserver`, sign in as HR/Interviewer, open an interview workspace or resume dossier, and click **Generate AI Summary** or **AI Extract** to confirm structured `generated` output (replacing `deterministic-fallback`).

### B. Daily.co Video API (`DAILY_API_KEY`)
1. Sign in to Daily.co (free developer tier) and copy your API key (plus optional `DAILY_DOMAIN` if restricting rooms to a named subdomain).
2. Add to `.env`:
   ```env
   DAILY_API_KEY=your-daily-api-key
   DAILY_API_BASE_URL=https://api.daily.co/v1
   DAILY_DOMAIN=
   VIDEO_PROVIDER=daily
   ```
3. Restart `runserver`, open any scheduled interview detail page (`/workspace/interviews/<id>/`), and click **Create Daily.co Private Room** to verify room URL persistence and token-authenticated joining.

### C. GitHub Personal Access Token (Optional `GITHUB_API_TOKEN`)
1. Generate a read-only fine-grained or classic public-repo token on GitHub if analyzing many profiles per hour (raises unauthenticated limit from `60/hr` to `5,000/hr`).
2. Add to `.env`:
   ```env
   GITHUB_API_TOKEN=your-github-token
   ```
