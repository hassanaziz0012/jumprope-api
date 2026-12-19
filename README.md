# Jumprope Tracker — API

The backend for [Jumprope Tracker](https://jumprope.hassandev.me), a free, offline-first, open-source jump rope workout tracker.

Website: [jumprope.hassandev.me](https://jumprope.hassandev.me) · API: [jumprope-api.vercel.app](https://jumprope-api.vercel.app)

The app works fully offline. This API only powers the optional features, both off by default:

- **Cloud Sync** (`routes/sync.py`, `routes/auth.py`): account sign-up and an upload-only copy of your workouts, goals, rest days, and charts. It cannot restore them to a phone.
- **AI Training Coach** (`routes/ai.py`, `routes/conversations.py`): personalized coaching chats and the weekly digest.

## Tech Stack

- **Framework**: [FastAPI](https://fastapi.tiangolo.com/)
- **Database**: PostgreSQL (NeonDB) via SQLAlchemy + Alembic migrations
- **Hosting**: Vercel

## See Also

- [Website](https://jumprope.hassandev.me)
- [Mobile App](https://github.com/hassanaziz0012/jumprope-app)
- [Landing Page](https://github.com/hassanaziz0012/jumprope-landing-page)

## Author

Built by [Hassan Aziz](https://hassandev.me).

## Security

- Set `API_KEY_ENCRYPTION_KEY` (a Fernet key) so AI provider keys are encrypted in the database. Without it they are stored in plain text. Generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Changing or losing it means users have to save their API key again.
- After setting it, run `python -m scripts.secure_existing_data` (add `--apply` to write) once to clean up older rows.
- `ENABLE_ADMIN=1` mounts an admin panel with no login. Local use only.
- Run tests with `uv run pytest`.

## Deploying

Deploys go through Vercel's git integration. If you need the Vercel CLI, run it with `bunx vercel` (it is not pinned in this repo).
