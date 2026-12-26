"""Accounts, login sessions and role checks."""
import hashlib
import hmac
import os
import secrets
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import AfterValidator, BaseModel, Field

from db import get_db

router = APIRouter()
THIQA_URL = os.environ.get("THIQA_URL", "http://127.0.0.1:8001")  # the page links to it
Role = Literal["technician", "engineer", "supervisor"]
SESSION_SECONDS = 8 * 60 * 60  # one work shift
CONNECT_SECONDS = 5 * 60
MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I/L


def not_reserved(name):
    if name.strip().lower() in ("sensor", "thiqa"):
        raise ValueError("This name is reserved for automatic reports")
    return name


Username = Annotated[str, Field(min_length=1, max_length=50), AfterValidator(not_reserved)]


class Login(BaseModel):
    username: Username
    password: str = Field(min_length=8, max_length=200)


class NewUser(Login):
    role: Role


class PasswordChange(BaseModel):
    current: str = Field(min_length=1, max_length=200)
    new: str = Field(min_length=8, max_length=200)


class UserUpdate(BaseModel):
    # Only the fields that are sent are changed
    username: Username | None = None
    password: str | None = Field(None, min_length=8, max_length=200)
    role: Literal["technician", "engineer"] | None = None
    active: bool | None = None


class Code(BaseModel):
    code: str


class Secret(BaseModel):
    secret: str


def hash_password(password, salt=None):
    # The salt makes equal passwords look different in the database
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return salt.hex() + ":" + digest.hex()


def password_matches(password, stored):
    salt = bytes.fromhex(stored.split(":")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


def hash_token(token):
    """Only this is stored, so a stolen database cannot be used to log in as someone.

    A fast hash is enough here: a token is long and random, so it cannot be guessed.
    """
    return hashlib.sha256((token or "").encode()).hexdigest()


# Checked when the username does not exist, so both answers take the same time
UNKNOWN_USER_HASH = hash_password(secrets.token_urlsafe(16))


def check_password(username, password):
    """Return the user if the password is right. Too many wrong tries lock the name for a while."""
    now = int(time.time())
    # Count the try before checking it, so many tries at the same moment are all counted
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM login_attempts WHERE created_at <= ?", (now - LOCK_SECONDS,))
        tries = db.execute("SELECT count(*) FROM login_attempts WHERE username = ?", (username,)).fetchone()[0]
        if tries >= MAX_ATTEMPTS:
            raise HTTPException(429, f"Too many wrong passwords. Try again in {LOCK_SECONDS // 60} minutes.")
        db.execute("INSERT INTO login_attempts VALUES (?, ?)", (username, now))
        row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not password_matches(password, row["password_hash"] if row else UNKNOWN_USER_HASH) or row is None:
        return None
    with get_db() as db:
        db.execute("DELETE FROM login_attempts WHERE username = ?", (username,))
    return dict(row)


def set_password(db, user, password):
    """Change the password, and log the person out everywhere, including Claude."""
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user["id"]))
    db.execute("DELETE FROM login_attempts WHERE username = ?", (user["username"],))
    log_out_everywhere(db, user["id"])


def log_out_everywhere(db, user_id):
    db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM connections WHERE user_id = ?", (user_id,))


def current_user(session: str | None = Cookie(None)):
    with get_db() as db:
        row = db.execute("""
            SELECT users.id, username, role FROM sessions
            JOIN users ON users.id = sessions.user_id
            WHERE token = ? AND expires_at > ? AND active = 1
        """, (hash_token(session), int(time.time()))).fetchone()
    if row is None:
        raise HTTPException(401, "Please log in")
    return dict(row)


def require_role(*roles):
    def check(user=Depends(current_user)):
        if user["role"] not in roles:
            raise HTTPException(403, "Your role cannot do this")
        return user
    return check


def start_session(db, response, user_id):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),))
    db.execute("INSERT INTO sessions VALUES (?, ?, ?)",
               (hash_token(token), user_id, int(time.time()) + SESSION_SECONDS))
    # httponly: JavaScript cannot read it. samesite: other sites cannot send it.
    response.set_cookie("session", token, httponly=True, samesite="strict", max_age=SESSION_SECONDS)


@router.get("/setup")
def setup_needed():
    with get_db() as db:
        return {"needed": db.execute("SELECT 1 FROM users").fetchone() is None}


@router.post("/setup")
def create_first_supervisor(login: Login, response: Response):
    with get_db() as db:
        # One statement, so two requests at once cannot both create an account
        cursor = db.execute("""
            INSERT INTO users (username, password_hash, role)
            SELECT ?, ?, 'supervisor' WHERE NOT EXISTS (SELECT 1 FROM users)
        """, (login.username, hash_password(login.password)))
        if cursor.rowcount == 0:
            raise HTTPException(403, "Setup is already finished")
        start_session(db, response, cursor.lastrowid)
    return {"username": login.username, "role": "supervisor"}


@router.post("/login")
def log_in(login: Login, response: Response):
    user = check_password(login.username, login.password)
    if user is None:
        raise HTTPException(401, "Wrong username or password")
    if not user["active"]:
        raise HTTPException(403, "This account is deactivated. Ask your supervisor.")
    with get_db() as db:
        start_session(db, response, user["id"])
    return {"username": user["username"], "role": user["role"]}


@router.post("/logout")
def log_out(response: Response, session: str | None = Cookie(None)):
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token = ?", (hash_token(session),))
    response.delete_cookie("session")
    return {"ok": True}


@router.get("/me")
def me(user=Depends(current_user)):
    return {**user, "thiqa": THIQA_URL}


@router.post("/me/password")
def change_my_password(change: PasswordChange, response: Response, user=Depends(current_user)):
    if check_password(user["username"], change.current) is None:
        raise HTTPException(400, "The current password is wrong")
    with get_db() as db:
        set_password(db, user, change.new)
        start_session(db, response, user["id"])  # stay logged in here only
    return {"ok": True}


# --- Connecting Claude to a person's account, without giving it the password ---
# 1. Claude's MCP server asks for a connection and gets a secret and a short code.
# 2. The person opens the page, logs in, checks the code and presses Allow.
# 3. The MCP server trades the secret for its own session, once.

@router.post("/connect/start")
def start_connection():
    secret = secrets.token_urlsafe(32)
    code = "".join(secrets.choice(CODE_LETTERS) for _ in range(6))
    now = int(time.time())
    with get_db() as db:
        db.execute("DELETE FROM connections WHERE expires_at <= ?", (now,))
        db.execute("INSERT INTO connections (secret, code, expires_at) VALUES (?, ?, ?)",
                   (hash_token(secret), code, now + CONNECT_SECONDS))
    return {"secret": secret, "code": code}


@router.post("/connect/allow")
def allow_connection(body: Code, user=Depends(current_user)):
    with get_db() as db:
        cursor = db.execute("""
            UPDATE connections SET user_id = ?
            WHERE code = ? AND user_id IS NULL AND expires_at > ?
        """, (user["id"], body.code, int(time.time())))
        if cursor.rowcount == 0:
            raise HTTPException(404, "This request has expired or was already used")
    return {"ok": True}


@router.post("/connect/finish")
def finish_connection(body: Secret, response: Response):
    with get_db() as db:
        row = db.execute("SELECT * FROM connections WHERE secret = ? AND expires_at > ?",
                         (hash_token(body.secret), int(time.time()))).fetchone()
        if row is None:
            raise HTTPException(404, "This request has expired")
        if row["user_id"] is None:
            raise HTTPException(409, "Waiting for the person to press Allow")
        db.execute("DELETE FROM connections WHERE secret = ?", (hash_token(body.secret),))
        start_session(db, response, row["user_id"])
    return {"ok": True}


@router.get("/users")
def list_users(user=Depends(require_role("supervisor"))):
    with get_db() as db:
        return [dict(row) for row in db.execute("SELECT id, username, role, active FROM users")]


@router.post("/users")
def add_user(new: NewUser, user=Depends(require_role("supervisor"))):
    with get_db() as db:
        if db.execute("SELECT 1 FROM users WHERE username = ?", (new.username,)).fetchone():
            raise HTTPException(409, "This username is taken")
        db.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                   (new.username, hash_password(new.password), new.role))
    return {"username": new.username, "role": new.role}


@router.patch("/users/{user_id}")
def edit_user(user_id: int, update: UserUpdate, user=Depends(require_role("supervisor"))):
    with get_db() as db:
        row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Account not found")
        if row["role"] == "supervisor":
            raise HTTPException(403, "Supervisor accounts cannot be edited here")

        if update.username and update.username != row["username"]:
            taken = db.execute("SELECT 1 FROM users WHERE username = ? AND id != ?",
                               (update.username, user_id)).fetchone()
            if taken:
                raise HTTPException(409, "This username is taken")
            db.execute("UPDATE users SET username = ? WHERE id = ?", (update.username, user_id))
            # Keep the person's old reports and repairs under the new name
            db.execute("UPDATE faults SET reported_by = ? WHERE reported_by = ?", (update.username, row["username"]))
            db.execute("UPDATE faults SET assigned_to = ? WHERE assigned_to = ?", (update.username, row["username"]))
        if update.role:
            db.execute("UPDATE users SET role = ? WHERE id = ?", (update.role, user_id))
        if update.password:
            set_password(db, {"id": user_id, "username": update.username or row["username"]}, update.password)
        if update.active is not None:
            db.execute("UPDATE users SET active = ? WHERE id = ?", (update.active, user_id))
        if update.active is False:
            log_out_everywhere(db, user_id)
        return dict(db.execute("SELECT id, username, role, active FROM users WHERE id = ?", (user_id,)).fetchone())
