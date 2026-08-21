import os
import re
import sqlite3
import hashlib
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import FastAPI, HTTPException, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, field_validator

# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

DB_PATH = os.environ.get("DB_PATH", "tasks.db")
SECRET_KEY = os.environ.get("JWT_SECRET")  # MUST be set in production
if not SECRET_KEY:
    # only fine for local dev - real deploys must set JWT_SECRET as an env var
    SECRET_KEY = secrets.token_hex(32)
    print("WARNING: JWT_SECRET not set, using a random throwaway key. "
          "Every restart will invalidate all existing tokens. "
          "Set JWT_SECRET in your host's environment variables.")

JWT_ALGORITHM = "HS256"
TOKEN_EXPIRY_DAYS = 7

# comma-separated list of allowed frontend origins, e.g.
# ALLOWED_ORIGINS=https://your-site.netlify.app,http://localhost:5500
ALLOWED_ORIGINS = [
    o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "*").split(",") if o.strip()
]

PASSWORD_RULE = re.compile(
    r"^(?=.*[a-zA-Z])(?=.*\d)(?=.*[!@#$%^&*()\-_=+\[\]{};:'\",.<>/?~`|\\]).{8,}$"
)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# storage (SQLite - one file, no extra service to set up)
# ---------------------------------------------------------------------------


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                email TEXT PRIMARY KEY,
                salt TEXT NOT NULL,
                hash TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_email TEXT NOT NULL,
                name TEXT NOT NULL,
                FOREIGN KEY(user_email) REFERENCES users(email)
            )"""
        )


init_db()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str, salt: str) -> str:
    # NOTE: for a higher-traffic production app, swap this for bcrypt/argon2
    # (via passlib) - sha256+salt is fine for a small personal project like this.
    return hashlib.sha256((salt + password).encode()).hexdigest()


# ---------------------------------------------------------------------------
# request/response models
# ---------------------------------------------------------------------------


class LoginCredentials(BaseModel):
    email: EmailStr
    password: str


class RegisterCredentials(BaseModel):
    email: EmailStr
    password: str

    @field_validator("password")
    @classmethod
    def password_policy(cls, v: str) -> str:
        # only enforced at registration time - login just checks the password
        # you already have, so an old password never gets blocked by a
        # policy change
        if not PASSWORD_RULE.match(v):
            raise ValueError(
                "Password must be at least 8 characters and include a letter, "
                "a number, and a special character (e.g. ! @ # $ % &)."
            )
        return v


class TaskIn(BaseModel):
    name: str


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------


def make_token(email: str) -> str:
    payload = {
        "sub": email,
        "exp": datetime.now(timezone.utc) + timedelta(days=TOKEN_EXPIRY_DAYS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=JWT_ALGORITHM)


def get_current_user(authorization: Optional[str] = Header(None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing or invalid Authorization header")
    token = authorization[len("Bearer "):].strip()
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="session expired, please log in again")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="invalid token")
    return payload["sub"]


# ---------------------------------------------------------------------------
# auth routes
# ---------------------------------------------------------------------------


@app.post("/register")
def register(creds: RegisterCredentials):
    email = normalize_email(creds.email)
    with db() as conn:
        existing = conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="an account with this email already exists")

        salt = secrets.token_hex(8)
        conn.execute(
            "INSERT INTO users (email, salt, hash) VALUES (?, ?, ?)",
            (email, salt, hash_password(creds.password, salt)),
        )

    return {"message": "registered", "user": email}


@app.post("/login")
def login(creds: LoginCredentials):
    email = normalize_email(creds.email)
    with db() as conn:
        record = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

    if not record or hash_password(creds.password, record["salt"]) != record["hash"]:
        raise HTTPException(status_code=401, detail="invalid email or password")

    return {"token": make_token(email), "user": email}


@app.post("/logout")
def logout(user: str = Depends(get_current_user)):
    # JWTs are stateless, so "logout" is enforced client-side by discarding the
    # token. This endpoint exists so the frontend has something to call.
    return {"message": "logged out"}


@app.delete("/account")
def delete_account(user: str = Depends(get_current_user)):
    with db() as conn:
        conn.execute("DELETE FROM tasks WHERE user_email = ?", (user,))
        conn.execute("DELETE FROM users WHERE email = ?", (user,))
    return {"message": "account deleted"}


# ---------------------------------------------------------------------------
# task routes (all require a valid token)
# ---------------------------------------------------------------------------


@app.post("/task")
def add_item(task: TaskIn, user: str = Depends(get_current_user)):
    name = task.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="name cannot be empty")

    with db() as conn:
        cur = conn.execute(
            "INSERT INTO tasks (user_email, name) VALUES (?, ?)", (user, name)
        )
        task_id = cur.lastrowid

    return {"message": "Item added", "data": {"name": name}, "task_id": task_id}


@app.get("/tasklist")
def li(user: str = Depends(get_current_user)):
    with db() as conn:
        rows = conn.execute(
            "SELECT id, name FROM tasks WHERE user_email = ? ORDER BY id", (user,)
        ).fetchall()
    return {str(row["id"]): {"name": row["name"]} for row in rows}


@app.delete("/task/{task_id}")
def delete_item(task_id: int, user: str = Depends(get_current_user)):
    with db() as conn:
        existing = conn.execute(
            "SELECT 1 FROM tasks WHERE id = ? AND user_email = ?", (task_id, user)
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Task not found")
        conn.execute("DELETE FROM tasks WHERE id = ? AND user_email = ?", (task_id, user))

    return {"message": "Item deleted"}


@app.get("/")
def health():
    return {"status": "ok"}