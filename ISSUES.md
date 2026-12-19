# ISSUES — jumprope-api

Full-codebase audit, 2026-12-19. Research only; no code was changed. The app has its own list in `jumprope-app/ISSUES.md`. Issues that involve both repos say so.

Ranked by severity and return on effort. IDs are stable: say "fix API-1 to API-4".

Verification: I read all Python source. `uv run pytest` passes (16 tests). I confirmed each finding by reading the code and, for the cross-repo ones, the app code that calls it. I did not run anything against a live database or AI provider.

## Status (2026-12-19 fix round, branch `claude/sleepy-cori-d8lvwn`)
- **Fixed:** API-1, API-2 (server side; uuid identity with legacy-hash fallback), API-3, API-4, API-5, API-6, API-7 (1 digest/day), API-8 (token rotation + rate limiting), API-9, API-10, API-11.
- **Fully fixed:** API-13 (`package.json`/`bun.lock` removed; unused `sync_id` columns dropped).
- **Partly fixed:** API-14 (sync DB work on the event loop is not changed; fine on Vercel).
- **Deferred by decision:** API-12 (legacy `sync_token` query param kept for now).
- **Before deploying:** run `alembic upgrade head` (migrations `c41d9e7a2b60` and `e5a8b3c1d9f2`). It fails with a clear error if duplicate emails exist. Verify the new `AVAILABLE_MODELS` ids against each provider.

---

## API-1 — The profile sync lets a phone overwrite the account's email, which can lock people out
- **Location:** `utils.py:33-41` (`sync_user_profile`), used by every `/sync/*` route. Triggered from app `app/profile.tsx:112-116` and `lib/sync.ts` `syncUserProfile`.
- **Severity:** high
- **Plain English:** If someone changes or clears the email on their phone's profile screen, the server quietly changes their login email too, so they (or someone else) may no longer be able to sign in.
- **Details:** `sync_user_profile` copies every field of the client's `UserProfileSchema` onto the DB row with `setattr`, including `email`, `ai_enabled` and `api_key`. The app's profile screen lets you edit email freely (`email.trim() || undefined` becomes `NULL` when cleared). The next sync writes that to the server.
  - **Cleared email:** `/auth/signin` can't find the account, so the user is locked out.
  - **Email set to someone else's address:** `user_profile.email` has no unique constraint (checked `models/user_profile.py` and `alembic/versions/dda6c3f8d77e_initial_migration.py`), so two rows end up with the same email. `sign_in` uses `.first()`, so the real owner may get matched to the wrong row and their password fails. That is a lockout of another person's account.
  - **Signup race:** two simultaneous signups with the same email both get through, because nothing in the DB prevents it.
- **Suggested fix:**
  - Stop syncing `email` (and anything auth-related) through `/sync/*`. Use an explicit allow-list of fields such as `name`, `image`, `ai_*` and `api_key`.
  - Add a unique index on `lower(email)` with an Alembic migration (check for existing duplicates first).
  - If email changes are wanted, add a dedicated endpoint that requires the password.
- **Business logic:** yes. It decides whether users can change their login email from the app, so ask first.

## API-2 — Signing in on a new or reinstalled phone overwrites the cloud copies of old workouts
- **Location:** `routes/sync.py:31-45` (workouts), `:56-70` (goals), `:101-115` (charts). `utils.py:43-45` (`get_obj_hash`). Triggered by the app sign-in flow (`app/onboarding.tsx:120-135` sets `syncEnabled: true`).
- **Severity:** high
- **Plain English:** If you reinstall the app or use a second phone and sign in, the new phone's workouts replace the old ones saved in the cloud instead of being added next to them, so your backup quietly loses data.
- **Details:** The server identifies a record as `sha256(sync_token + local_sqlite_id)`. Local ids are SQLite AUTOINCREMENT values starting at 1 on every install. On a new install signed into the same account, local workout #1 hashes to the same `sync_id` as the old phone's workout #1, and `sync_workouts` overwrites it with `setattr`. Goals and charts behave the same way. The README says sync is upload-only, so nothing is ever pulled down first to avoid this.
- **Suggested fix:**
  - Give every record a client-generated UUID (a new column plus a migration in the app) and use that as the identity.
  - Keep `hash(token, local_id)` only as a fallback for old app versions.
  - Alternatively, include a per-install device id in the hash.
- **Business logic:** no, but it needs an app release and a migration on both sides.

## API-3 — The Claude (and some other) model choices are mapped to retired models
- **Location:** `ai/agent.py:118-224` (`AVAILABLE_MODELS`, `get_llm`)
- **Severity:** high (needs a provider check)
- **Plain English:** When a user picks a Claude model in the app, the server actually asks for a different, years-old model that no longer exists, so the AI coach fails for them.
- **Details:**
  - The Claude mapping sends `claude-sonnet-5` to `claude-3-5-sonnet-latest`, `claude-opus-4-8` to `claude-3-opus-20240229`, and `claude-sonnet-4-6` to `claude-3-5-sonnet-20240620`. These Claude 3.x models have been retired by Anthropic.
  - The Gemini default is `gemini-1.5-flash`, which is retired, and `gemma-4-31b` maps to `gemma-2-27b-it`.
  - `grok-2-latest` and `gpt-03-mini`/`o3-mini` are probably stale too.
  - Even where a mapping isn't retired, the user gets a model other than the one they picked.
  - I did not call the providers. Confirm against each provider's current model list.
- **Suggested fix:** Drop the mapping tables and pass the chosen id straight through. Keep `AVAILABLE_MODELS` as the single list of current ids, and add a test that every default is in that list.
- **Business logic:** yes, because the model list users see changes.

## API-4 — The AI's goal progress for weekly duration and skip rate is wrong
- **Location:** `ai/functions.py:620, 641-645` (`get_goals`)
- **Severity:** medium
- **Plain English:** The AI coach tells users wrong numbers about their duration and skip-rate goals, for example saying they did 60 times more minutes than they did.
- **Details:**
  - `duration_week` is a sum of seconds, but the app stores `weekly_duration` in minutes (app `lib/goalTracking.ts:276-283`, unit "min"). Progress is therefore inflated 60×.
  - `skip_rate_goal` "current" is `skips_today / number_of_workouts_today`, which is skips per workout, not skips per minute. The app uses the latest workout's `avg_skips_per_minute`.
  - Both use server-local `date.today()` in UTC, not the user's day.
- **Suggested fix:**
  - Divide the duration by 60.
  - Use the duration-weighted `avg_skips_per_minute` (or the latest workout's, to match the app).
  - Have the app send its timezone, or today's date, with `/ask-agent`.
- **Business logic:** no (bug fix).

## API-5 — A chat breaks permanently once the AI calls the same tool twice in one turn
- **Location:** `ai/agent.py:289-319` (`load_chat_history_for_langchain`)
- **Severity:** medium
- **Plain English:** If the AI looks up two workouts at once, that conversation starts erroring on every later message.
- **Details:** When history is rebuilt, `last_tool_calls_map` is keyed by tool name. With two `get_workout_details` calls in one model turn, both tool results get the second call's id. The first call has no matching result, and OpenAI and Anthropic reject this ("tool_call_id ... did not have response messages"). The fallback id `call_fallback_*` also never matches a call. I confirmed this by tracing the code. It is not reproduced against a provider.
- **Suggested fix:** Store the provider's tool-call id with each call and result (`tc["id"]`) and pair results to calls by id or position, not by name.

## API-6 — A write the user rejected is stored as done, so the AI believes it happened
- **Location:** `ai/agent.py:440-464` and `ai/functions.py:691-747`. App side: `app/hooks/useAIChat.ts:166-168` (`rejectTool`).
- **Severity:** medium
- **Plain English:** If the AI offers to log a workout and the user taps "Reject", the AI still remembers it as logged and may talk about it later as if it exists.
- **Details:** `create_workout`, `mark_rest_day` and `set_goal` just echo their arguments, and that echo is saved as the tool result before the user decides. `rejectTool` in the app only changes local UI state and tells the server nothing.
- **Suggested fix:** Save write-tool results as `{"status": "pending_approval"}`. Have the client report approve or reject when it continues (for example with an `approved: bool` on `/ask-agent` when `continue_conversation`), and update the stored result.
- **Business logic:** no.

## API-7 — Weekly digests have no limit, and failed ones leave junk chats behind
- **Location:** `routes/ai.py:81-126`
- **Severity:** medium
- **Plain English:** Anyone can generate digests endlessly, and when one fails a stray "Weekly Digest" chat stays in the user's history and uses up one of their 3 daily chats.
- **Details:** `/generate-weekly-digest` skips the 3-per-day check used by `/ask-agent`. It creates a real `Conversation` that is deleted only if a final response arrives (`if final_response_text:`). On an error, or a client disconnect, the conversation stays. It then appears in `/conversations/` and counts toward `daily_conversations_count`.
- **Suggested fix:** Run the digest without a persisted conversation (or delete it in a `finally`), and add a per-day digest limit.
- **Business logic:** yes, adding a digest limit is a product decision.

## API-8 — Password sign-in has no brute-force protection
- **Location:** `routes/auth.py:95-127`, `:129-171`
- **Severity:** medium
- **Plain English:** Someone can try millions of passwords against an account, because nothing slows them down.
- **Details:**
  - There is no rate limiting or lockout on `/auth/signin` or `/auth/change-password`.
  - Scrypt at n=16384 costs about 50 ms of CPU per guess. That slows attackers a little, but it also makes the endpoint cheap to use for CPU exhaustion on Vercel.
  - Changing the password doesn't rotate the `sync_token`. The token is the real long-lived credential, so a leaked token stays valid forever.
- **Suggested fix:** Add per-IP and per-email throttling (for example a small table, or Upstash). Rotate the `sync_token` on password change, return it, and have the app store it.
- **Business logic:** rotating the token on password change logs out other devices, so ask first.

## API-9 — Raw error text is sent to the app
- **Location:** `routes/ai.py:72-74`, `:122-124`
- **Severity:** low
- **Plain English:** When the AI provider fails, the app may show the user a raw technical error message that can include internal details.
- **Details:** `yield ... 'message': str(e)` forwards provider and SQL exception text. The app shows it in a toast (`lib/aiCoach/ask.ts`). Provider errors can echo request details.
- **Suggested fix:** Map known cases (invalid key, quota, model not found) to friendly messages, and log the rest server-side.

## API-10 — Sync lookups scan the whole table, one row at a time
- **Location:** `routes/sync.py:31-45, 56-70, 101-115`, and the models (`sync_id` has no index)
- **Severity:** low
- **Plain English:** Syncing gets slower as more people use the app, because the server searches every saved workout for each workout it receives.
- **Details:** There is one `SELECT ... WHERE sync_id = ?` per record, and `sync_id` is unindexed on `workout`, `goals` and `charts`.
- **Suggested fix:** Add an index (unique per table) on `sync_id`. Fetch all matching rows in one `IN (...)` query, or use `INSERT ... ON CONFLICT DO UPDATE`.

## API-11 — The server doesn't check that AI is turned on
- **Location:** `routes/ai.py:29-34`, `:81-86`
- **Severity:** low
- **Plain English:** The "AI off" switch is only enforced by the app, so an old app version or a bug could still send the user's health data to the AI provider.
- **Details:** Neither endpoint checks `user.ai_enabled`. The app checks it, and the comment in `lib/aiCoach/weeklyDigest.ts` says "Nothing may reach the AI provider while AI is off".
- **Suggested fix:** Return 403 when `not user.ai_enabled`.

## API-12 — Old app versions can still send the sync token in the URL
- **Location:** `auth_token.py:19-20`
- **Severity:** low
- **Plain English:** Old app versions put the account's secret key in web addresses, where it can end up in server logs.
- **Suggested fix:** Set a removal date once 3.0.0 and 3.0.1 are gone, then drop the `sync_token` query parameter.

## API-13 — Dead code and unused dependencies
- **Location:** various
- **Severity:** low
- **Plain English:** Leftover files and libraries that nothing uses make the code harder to read and the deployment bigger.
- **Details (each verified with `rg`):**
  - `ai/tools.py`: the whole file is unused. The tool schemas are redefined as Pydantic classes in `ai/agent.py:27-61`, so it's duplicated and drifts.
  - `utils.py:4-5`: `axiom_py` and `AxiomHandler` are imported but only used in commented-out code (`:11-13`). Remove the imports, the comments and the `axiom-py` dependency.
  - `pyproject.toml` lists `google-genai` and `langchain-community`, which nothing imports, and `langchain`, which is only used through `langchain_core`.
  - `routes/__init__.py` re-exports `ai, sync, conversations` but not `auth`. It is unused: `app.py` imports the modules directly.
  - `package.json` and `bun.lock` exist only to pin the `vercel` CLI. That should be a dev tool, not part of the repo's runtime.
  - `ai/agent.py:63-64`: `dummy_tool_func` exists only to satisfy `StructuredTool`. `llm.bind_tools` accepts Pydantic classes directly, which removes the eight wrappers.
  - The `sync_id` columns on `user_profile`, `conversation` and `conversation_message` are never written.
- **Suggested fix:** Delete them, then run `uv lock` and the tests.

## API-14 — Minor correctness and maintenance issues
- **Severity:** low
- **Plain English:** Small issues that make some AI answers slightly off or make the code harder to change safely.
- **Details:**
  - `ai/functions.py:658-659`: `get_chart_data` "7d" returns 8 days of data (`today - 7` inclusive).
  - `ai/functions.py:544`: a bare `except:` hides bad rest-day rows.
  - `ai/prompts.py:4`: "improving his jump rope fitness" assumes the user's gender. Use "their".
  - `routes/ai.py:44`: `datetime.utcnow()` is deprecated, and the daily limit resets at UTC midnight, not the user's midnight.
  - `routes/ai.py:107`: the digest finds the final response by string-matching the serialized SSE line. It's fragile, so have `ask_agent` yield structured events and serialize in the route.
  - The async routes do synchronous DB work on the event loop (`routes/ai.py`, and `save_conversation_message` inside the stream). This is fine on Vercel's one-request-per-instance model but would block under uvicorn with concurrency.
  - `signup` accepts a client-chosen `sync_token` (`routes/auth.py:70`). A client could pick a weak, guessable token, and a duplicate causes a 500. Generate tokens only on the server unless an old app version needs this.

---

## Not covered
- No load or performance testing, and no live calls to AI providers. API-3 and API-5 are confirmed from the code only.
- `alembic/env.py`, `alembic.ini` and `requirements.txt` were only skimmed. There was no dependency CVE scan.
- Vercel project settings, environment variables and deployed configuration (for example whether `API_KEY_ENCRYPTION_KEY` is set in production).
- Agent-facing files: the API repo has no `CLAUDE.md`, `AGENTS.md` or skills, so there was nothing to audit. The README is current.
