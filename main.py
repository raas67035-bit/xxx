import os, json, threading, sqlite3, secrets, hashlib, logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal, Any
from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict
from . import discord, engine
from .db import db, init, now

load_dotenv()
logging.basicConfig(
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
    level=os.getenv("LOG_LEVEL", "INFO"),
)
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    if os.getenv("BUMP_DRY_RUN", "1") != "1":
        raise RuntimeError("Only dry run is supported")
    for key, minimum in [
        ("COOLDOWN_SECONDS", 1),
        ("JITTER_SECONDS", 0),
        ("SPACING_SECONDS", 0),
    ]:
        if key in os.environ and not minimum <= int(os.environ[key]) <= 31536000:
            raise RuntimeError(key)
    init()
    stop = threading.Event()
    app.state.heartbeat = engine.Heartbeat()
    worker = threading.Thread(
        target=engine.run, args=(stop, app.state.heartbeat), daemon=True
    )
    app.state.worker = worker
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory="app/static"))
templates = Jinja2Templates(directory="app/templates")


@app.middleware("http")
async def guard(r: Request, call_next: Any) -> Response:
    p = r.url.path
    if (
        p.startswith("/api/")
        or p
        in [
            "/dashboard",
            "/accounts",
            "/activity",
            "/servers",
            "/billing",
            "/settings",
            "/team",
        ]
        or p.startswith("/server/")
    ):
        from starlette.concurrency import run_in_threadpool

        try:
            user = await run_in_threadpool(current, r.cookies.get("sid", ""))
        except sqlite3.Error:
            return JSONResponse({"detail": "Database unavailable"}, 503)
        if not user:
            return (
                JSONResponse({"detail": "Sign in required"}, 401)
                if p.startswith("/api/")
                else RedirectResponse("/login")
            )
        r.state.uid = user[0]
        r.state.username = user[1]
    if r.method == "POST" and (
        r.headers.get("content-type", "").split(";")[0] != "application/json"
        or r.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"detail": "Same-site JSON required"}, 415)
    res = await call_next(r)
    res.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        }
    )
    return res


def current(sid: str) -> sqlite3.Row | None:
    with db() as c:
        return c.execute(
            "SELECT users.id,username FROM sessions JOIN users ON user_id=users.id WHERE sid=? AND sessions.created_at>?",
            (sid, now() - 604800),
        ).fetchone()


@app.exception_handler(sqlite3.Error)
async def failure(r: Request, e: sqlite3.Error) -> Response:
    if isinstance(e, sqlite3.IntegrityError):
        return JSONResponse({"detail": "Already exists"}, 400)
    logging.error("[db] %s", type(e).__name__)
    return JSONResponse({"detail": "Database unavailable"}, 503)


def scheduler_ready() -> bool:
    worker = getattr(app.state, "worker", None)
    return bool(worker and worker.is_alive() and app.state.heartbeat.healthy())


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    if not scheduler_ready():
        raise HTTPException(503, "Scheduler unavailable")
    with db() as c:
        c.execute("SELECT id FROM servers LIMIT 1")
    return {"ok": True}


def session(uid: int, res: Response) -> Response:
    sid = secrets.token_urlsafe(32)
    with db() as c:
        c.execute("DELETE FROM sessions WHERE created_at<=?", (now() - 604800,))
        c.execute("INSERT INTO sessions VALUES(?,?,?)", (sid, uid, now()))
    res.set_cookie(
        "sid",
        sid,
        secure=discord.base().startswith("https:"),
        httponly=True,
        samesite="lax",
        max_age=604800,
    )
    return res


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[A-Za-z0-9_.-]{3,32}$")
    password: str = Field(min_length=8, max_length=256)


def digest(password: str, salt: str) -> str:
    return (
        salt
        + ":"
        + hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt), 120000
        ).hex()
    )


@app.post("/register")
def register(body: Credentials) -> Response:
    hashed = digest(body.password, secrets.token_hex(16))
    with db() as c:
        uid = c.execute(
            "INSERT INTO users(username,pw_hash,created_at) VALUES(?,?,?) RETURNING id",
            (body.username, hashed, now()),
        ).fetchone()[0]
    return session(uid, JSONResponse({"ok": True}))


@app.post("/login")
def login(body: Credentials) -> Response:
    with db() as c:
        u = c.execute(
            "SELECT * FROM users WHERE username=?", (body.username,)
        ).fetchone()
    stored = u["pw_hash"] if u else "00" * 16
    if not secrets.compare_digest(digest(body.password, stored.split(":")[0]), stored):
        raise HTTPException(401, "Invalid username or password")
    return session(u["id"], JSONResponse({"ok": True}))


@app.post("/api/logout")
def logout(r: Request) -> Response:
    with db() as c:
        c.execute("DELETE FROM sessions WHERE sid=?", (r.cookies["sid"],))
    res = JSONResponse({"ok": True})
    res.delete_cookie("sid")
    return res


app.get("/auth/discord")(discord.start)


@app.get(os.getenv("OAUTH_REDIRECT", "/auth/discord/callback"))
def callback(request: Request, state: str = "", code: str = "") -> Response:
    uid, guilds = discord.identity(request, state, code)
    with db() as c:
        user = c.execute(
            "INSERT INTO users(discord_id,username,guilds,created_at) VALUES(?,?,?,?) ON CONFLICT(discord_id) DO UPDATE SET guilds=excluded.guilds RETURNING id",
            (uid, "Discord:" + uid, guilds, now()),
        ).fetchone()[0]
    res = RedirectResponse("/dashboard", 303)
    res.delete_cookie("oauth")
    return session(user, res)


@app.get("/")
def root() -> Response:
    return RedirectResponse("/dashboard")


@app.get("/login")
@app.get("/dashboard")
@app.get("/servers")
@app.get("/billing")
@app.get("/settings")
@app.get("/team")
@app.get("/accounts")
@app.get("/activity")
@app.get("/server/{server_id}")
def page(request: Request, server_id: int | None = None) -> Response:
    view = request.url.path.split("/")[1]
    ctx: dict[str, Any] = dict(
        scheduler=scheduler_ready(),
        view=view,
        oauth=discord.configured(),
        server_id=None,
    )
    if view != "login":
        uid = request.state.uid
        with db() as c:
            c.execute("INSERT OR IGNORE INTO preferences(user_id) VALUES(?)", (uid,))
            ctx["prefs"] = c.execute(
                "SELECT p.*,u.created_at,u.discord_id FROM preferences p JOIN users u ON u.id=p.user_id WHERE p.user_id=?",
                (uid,),
            ).fetchone()
            ctx["count"] = c.execute(
                "SELECT count(*) FROM servers WHERE user_id=?", (uid,)
            ).fetchone()[0]
            ctx["interval"] = int(os.getenv("COOLDOWN_SECONDS", "7200")) / 60
            if view == "team":
                ctx["members"] = c.execute(
                    "SELECT u.id,u.username FROM viewers v JOIN users u ON u.id=v.member WHERE v.owner=?",
                    (uid,),
                ).fetchall()
                ctx["shared"] = c.execute(
                    "SELECT u.username,s.guild_name,s.state,s.next_bump FROM viewers v JOIN users u ON u.id=v.owner LEFT JOIN servers s ON s.user_id=v.owner WHERE v.member=?",
                    (uid,),
                ).fetchall()
            if view == "server":
                owned(c, uid, server_id or 0)
                ctx["server_id"] = server_id
            ctx["accounts"] = c.execute(
                "SELECT * FROM accounts WHERE user_id=?", (uid,)
            ).fetchall()
            if view == "activity":
                ctx["events"] = c.execute(
                    "SELECT b.*,s.guild_name,s.bot_name,a.label FROM bumps b JOIN servers s ON s.id=b.server_id LEFT JOIN accounts a ON a.id=b.account_id WHERE s.user_id=? ORDER BY b.id DESC LIMIT 200",
                    (uid,),
                ).fetchall()
    return templates.TemplateResponse(request=request, name="index.html", context=ctx)


def owned(c: sqlite3.Connection, uid: int, id: int) -> sqlite3.Row:
    s = c.execute(
        "SELECT * FROM servers WHERE id=? AND user_id=?", (id, uid)
    ).fetchone()
    if not s:
        raise HTTPException(404, "Server not found")
    return s


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=40)


@app.post("/api/accounts")
def add(r: Request, b: Profile) -> dict[str, int]:
    with db() as c:
        return {
            "id": c.execute(
                "INSERT INTO accounts(user_id,label,created_at) VALUES(?,?,?) RETURNING id",
                (r.state.uid, b.label, now()),
            ).fetchone()[0]
        }


@app.post("/api/accounts/{id}/{action}")
def account(
    r: Request, id: int, action: Literal["delete", "toggle"]
) -> dict[str, bool]:
    sql = (
        "DELETE FROM accounts"
        if action == "delete"
        else "UPDATE accounts SET enabled=NOT enabled"
    )
    with db() as c:
        if not c.execute(sql + " WHERE id=? AND user_id=?", (id, r.state.uid)).rowcount:
            raise HTTPException(404, "Profile not found")
    return {"ok": True}


@app.get("/api/guilds")
def guilds(r: Request) -> list[dict[str, str]]:
    with db() as c:
        used = {
            s[0]
            for s in c.execute(
                "SELECT guild_id FROM servers WHERE user_id=?", (r.state.uid,)
            )
        }
        return [
            g
            for g in json.loads(
                c.execute(
                    "SELECT guilds FROM users WHERE id=?", (r.state.uid,)
                ).fetchone()[0]
            )
            if g["id"] not in used
        ]


@app.get("/api/servers")
def servers(r: Request) -> list[dict[str, Any]]:
    with db() as c:
        return [
            dict(s)
            for s in c.execute(
                "SELECT s.*,coalesce(o.queued,0) queued,coalesce(o.cycle,0) cycle,coalesce(o.position,0) position,CASE WHEN state='running' THEN max(0,next_bump-?) END eta FROM servers s LEFT JOIN simulation_options o ON s.id=o.server_id WHERE user_id=? ORDER BY s.id DESC",
                (now(), r.state.uid),
            )
        ]


class Setup(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    guild_name: str = Field(min_length=1, max_length=100)
    guild_id: str = Field(default="", pattern="^[0-9]{0,20}$")
    channel_name: str = Field(min_length=1, max_length=100)
    bot_name: Literal["DISBOARD", "Discadia", "OneBump"]
    group_name: str = Field(default="", max_length=50)


@app.post("/api/servers")
def create(r: Request, b: Setup) -> dict[str, int]:
    with db() as c:
        return {
            "id": c.execute(
                "INSERT INTO servers(user_id,guild_id,guild_name,channel_name,bot_name,group_name,next_bump,created_at) VALUES(?,?,?,?,?,?,?,?) RETURNING id",
                (
                    r.state.uid,
                    b.guild_id or secrets.token_hex(10),
                    b.guild_name,
                    b.channel_name,
                    b.bot_name,
                    b.group_name,
                    now(),
                    now(),
                ),
            ).fetchone()[0]
        }


@app.post("/api/servers/{id}/edit")
def edit(r: Request, id: int, b: Setup) -> dict[str, bool]:
    with db() as c:
        owned(c, r.state.uid, id)
        c.execute(
            "UPDATE servers SET guild_name=?,channel_name=?,bot_name=?,group_name=? WHERE id=?",
            (b.guild_name, b.channel_name, b.bot_name, b.group_name, id),
        )
    return {"ok": True}


class State(BaseModel):
    state: Literal["running", "paused"]


@app.post("/api/servers/{id}/state")
def change(r: Request, id: int, b: State) -> dict[str, bool]:
    with db() as c:
        owned(c, r.state.uid, id)
        c.execute("UPDATE servers SET state=? WHERE id=?", (b.state, id))
    return {"ok": True}


class SimulationOptions(BaseModel):
    queued: bool | None = None
    cycle: bool | None = None


@app.post("/api/servers/{id}/simulation")
def simulation(r: Request, id: int, b: SimulationOptions) -> dict[str, bool]:
    with db() as c:
        server = owned(c, r.state.uid, id)
        if b.queued and server["state"] != "running":
            raise HTTPException(409, "Start this server first")
        c.execute(
            "INSERT OR IGNORE INTO simulation_options(server_id) VALUES(?)", (id,)
        )
        c.execute(
            """UPDATE simulation_options SET queued=coalesce(?,queued),
               cycle=coalesce(?,cycle) WHERE server_id=?""",
            (b.queued, b.cycle, id),
        )
    return {"ok": True}


@app.post("/api/servers/{id}/{action}")
def action(r: Request, id: int, action: Literal["delete", "bump"]) -> dict[str, bool]:
    with db() as c:
        s = owned(c, r.state.uid, id)
        if action == "delete":
            c.execute("DELETE FROM servers WHERE id=?", (id,))
        elif s["state"] == "running":
            c.execute(
                "UPDATE servers SET next_bump=?,last_result='manual' WHERE id=?",
                (now(), id),
            )
        else:
            raise HTTPException(409, "Start this server first")
    return {"ok": True}


@app.get("/api/servers/{id}/health")
def health(r: Request, id: int) -> dict[str, Any]:
    with db() as c:
        owned(c, r.state.uid, id)
        labels = [
            a[0]
            for a in c.execute(
                "SELECT label FROM accounts WHERE user_id=? AND enabled", (r.state.uid,)
            )
        ]
    return dict(ok=bool(labels), profiles=labels, mode="Dry run only")


from fastapi.exceptions import RequestValidationError


@app.exception_handler(RequestValidationError)
async def invalid(r: Request, e: RequestValidationError) -> Response:
    return JSONResponse(
        {
            "detail": "Check "
            + ", ".join(str(x["loc"][-1]) if x["loc"] else "input" for x in e.errors())
        },
        400,
    )


@app.get("/api/summary")
def summary(r: Request) -> dict[str, Any]:
    with db() as c:
        uid = r.state.uid
        times = c.execute(
            "SELECT ts FROM bumps b JOIN servers s ON b.server_id=s.id WHERE s.user_id=? AND b.ok AND ts>=?",
            (uid, now() - 8 * 86400),
        )
        return dict(
            scheduler=scheduler_ready(),
            times=[x[0] for x in times],
            accounts=[
                dict(a)
                for a in c.execute(
                    "SELECT label,enabled FROM accounts WHERE user_id=? ORDER BY id",
                    (uid,),
                )
            ],
        )


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=40)
    email: str = Field(max_length=254, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$")
    extra: bool
    reminders: bool
    slots: Literal[1, 3, 6, 12, 24, 48, 100]


@app.post("/api/preferences")
def preferences(r: Request, b: Preferences) -> dict[str, bool]:
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO preferences(user_id,name,email,extra,reminders,slots) VALUES(?,?,?,?,?,?)",
            (r.state.uid, b.name, b.email, b.extra, b.reminders, b.slots),
        )
    return {"ok": True}


class NewPassword(BaseModel):
    current: str = Field(max_length=256)
    password: str = Field(min_length=8, max_length=256)


@app.post("/api/security/{action}")
def security(
    r: Request, action: Literal["password", "sessions"], b: NewPassword | None = None
) -> dict[str, bool]:
    uid = r.state.uid
    if action == "password":
        if not b:
            raise HTTPException(400, "Enter both passwords")
        with db() as c:
            old = c.execute("SELECT pw_hash FROM users WHERE id=?", (uid,)).fetchone()[
                0
            ]
        if not old or not secrets.compare_digest(
            digest(b.current, old.split(":")[0]), old
        ):
            raise HTTPException(403, "Check your current password")
        hashed = digest(b.password, secrets.token_hex(16))
    with db() as c:
        if (
            action == "password"
            and not c.execute(
                "UPDATE users SET pw_hash=? WHERE id=? AND pw_hash=?",
                (hashed, uid, old),
            ).rowcount
        ):
            raise HTTPException(409, "Try again")
        c.execute(
            "DELETE FROM sessions WHERE user_id=? AND sid<>?", (uid, r.cookies["sid"])
        )
    return {"ok": True}


class Member(BaseModel):
    username: str = Field(min_length=1, max_length=64)


@app.post("/api/team/{action}")
def team(r: Request, action: Literal["share", "remove"], b: Member) -> dict[str, bool]:
    with db() as c:
        uid = r.state.uid
        member = c.execute(
            "SELECT id FROM users WHERE username=? AND id!=?", (b.username, uid)
        ).fetchone()
        if not member:
            raise HTTPException(400, "Enter another local username")
        if action == "share":
            c.execute("INSERT INTO viewers VALUES(?,?)", (uid, member[0]))
        else:
            c.execute(
                "DELETE FROM viewers WHERE owner=? AND member=?", (uid, member[0])
            )
    return {"ok": True}
