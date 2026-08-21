# Task Control — going live

Netlify only serves static files, so it can't run `main.py` (it's a Python/FastAPI
server). The split is:

- **`frontend/`** → deploy to **Netlify**
- **`backend/`** → deploy to **Render.com** (free tier, easiest fit for FastAPI)

## 1. Deploy the backend to Render

1. Push the `backend/` folder to a GitHub repo (or a repo containing it).
2. Go to https://render.com → New → **Web Service** → connect that repo.
3. Settings:
   - **Root directory:** `backend` (if it's part of a bigger repo)
   - **Runtime:** Python 3
   - **Build command:** `pip install -r requirements.txt`
   - **Start command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
     (Render also reads the included `Procfile` automatically)
4. Add environment variables (Render dashboard → Environment):
   - `JWT_SECRET` — any long random string, e.g. generate one with
     `python3 -c "import secrets; print(secrets.token_hex(32))"`.
     **Required** — without it, every server restart logs everyone out.
   - `ALLOWED_ORIGINS` — set this **after** step 2 below, once you know your
     Netlify URL, e.g. `https://your-site.netlify.app`
5. Deploy. Render gives you a URL like `https://task-control-api.onrender.com`.

**Note on the free tier:** Render's free web services spin down after 15
minutes of inactivity (first request after that takes ~30s to wake up), and
the SQLite file resets on redeploys/restarts since the free tier has no
persistent disk. Fine for a demo/personal project. If you need accounts and
tasks to survive redeploys long-term, add Render's free Postgres add-on and
swap the SQLite calls in `main.py` for it — say the word and I'll do that
migration.

## 2. Point the frontend at the backend

In `frontend/task_control.html`, near the top of the `<script>` block:

```js
const API_URL = "http://127.0.0.1:8000";
```

Change it to your Render URL:

```js
const API_URL = "https://task-control-api.onrender.com";
```

## 3. Deploy the frontend to Netlify

Easiest path — no git needed:

1. Go to https://app.netlify.com/drop
2. Drag the `frontend/` folder (containing `task_control.html` and
   `netlify.toml`) onto the page.
3. Netlify gives you a URL like `https://random-name-123.netlify.app`.

(Or connect the repo in Netlify like you did with Render, with `frontend` as
the base directory and publish directory `.` — the included `netlify.toml`
already sets that up.)

## 4. Close the loop: lock down CORS

Go back to Render → Environment → set:

```
ALLOWED_ORIGINS=https://random-name-123.netlify.app
```

(your actual Netlify URL from step 3). Redeploy the backend. This stops
random other websites from calling your API using someone's stolen token.

## What changed from the local version

- **Login is now email + password**, not username + password. The password
  must be 8+ characters with a letter, a number, and a special character
  (checked both in the browser and on the server).
- **Passwords/tasks persist** in a SQLite file on the backend instead of an
  in-memory dict, so they survive a server restart (except on Render's free
  tier, per the note above).
- **Tokens are real JWTs** with a 7-day expiry, instead of random strings
  matched in a dict — this also means restarting the server no longer
  silently invalidates tokens (as long as `JWT_SECRET` is fixed via env var).
- **CORS is restricted** to your Netlify origin instead of `*`, once you set
  `ALLOWED_ORIGINS`.
