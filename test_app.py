import os, subprocess, sys, tempfile, time, unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.db import db, now, init
from app.engine import tick


class TestShift(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(
            os.environ,
            DB_PATH=tmp.name + "/test.db",
            PUBLIC_URL="http://testserver",
            BUMP_DRY_RUN="1",
            JITTER_SECONDS="0",
            COOLDOWN_SECONDS="7200",
            SPACING_SECONDS="40",
            DISCORD_CLIENT_ID="123",
            DISCORD_CLIENT_SECRET="test",
        )
        env.start()
        self.addCleanup(env.stop)
        init()
        self.c = TestClient(app)
        self.creds = dict(username="test", password="password123")
        self.assertEqual(self.c.post("/register", json=self.creds).status_code, 200)
        self.c.post("/api/accounts", json={"label": "sample"}).raise_for_status()

    def server(self, n: int = 1, group: str = "") -> None:
        b = dict(
            guild_name="Test",
            guild_id=str(n),
            bot_name="DISBOARD",
            channel_name="bump",
            group_name=group,
        )
        self.c.post("/api/servers", json=b).raise_for_status()
        self.c.post(
            f"/api/servers/{n}/state", json={"state": "running"}
        ).raise_for_status()

    def test_T1(self) -> None:
        with self.c:
            start = time.monotonic()
            self.server()
            while time.monotonic() - start < 5:
                if "Dry run · scheduled" in self.c.get("/activity").text:
                    break
                time.sleep(0.1)
            else:
                self.fail("timeout")
            s = self.c.get("/api/servers").json()[0]
            self.assertEqual(s["next_bump"] - s["last_bump"], 7200)
            print(f"T1 {time.monotonic() - start:.2f}s, interval 7200s")

    def test_T6(self) -> None:
        self.server()
        # Kill a separate interpreter inside the update following the activity insert.
        code = """from app import engine
from app.db import db
from contextlib import contextmanager
import os
@contextmanager
def crash():
 with db() as c:
  c.set_trace_callback(lambda sql: os._exit(17) if sql.startswith('UPDATE servers SET last_bump') else None)
  yield c
engine.db=crash
engine.tick()"""
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 17)
        for _ in range(2):
            subprocess.run(
                [sys.executable, "-c", "from app.engine import tick;tick()"], check=True
            )
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM bumps").fetchone()[0], 1)

    def test_T8(self) -> None:
        self.server()
        self.c.post("/api/accounts/1/delete", json={}).raise_for_status()
        tick()
        s = self.c.get("/api/servers").json()[0]
        self.assertEqual(s["last_result"], "no account available")
        self.assertIn(s["eta"], [119, 120])
        self.assertFalse(self.c.get("/api/servers/1/health").json()["ok"])

    def test_access(self) -> None:
        self.server()
        self.c.post("/api/logout", json={})
        self.assertEqual(self.c.get("/api/servers").status_code, 401)
        self.assertEqual(
            self.c.get("/dashboard", follow_redirects=False).status_code, 307
        )
        self.c.post("/login", json=self.creds).raise_for_status()
        self.assertEqual(
            self.c.post("/api/accounts", json={"label": "sample"}).status_code, 400
        )
        self.c.post(
            "/register", json=dict(self.creds, username="other")
        ).raise_for_status()
        self.assertEqual(self.c.post("/api/servers/1/delete", json={}).status_code, 404)
        self.assertEqual(self.c.get("/api/servers").json(), [])

    def test_oauth(self) -> None:
        for expired in [False, True]:
            self.c.get("/auth/discord", follow_redirects=False)
            state = self.c.cookies["oauth"]
            if expired:
                with db() as c:
                    c.execute("UPDATE oauth_states SET created_at=?", (now() - 600,))
            url = "/auth/discord/callback?code=test&state=" + state
            with patch("app.discord.httpx.Client") as client:
                api = client.return_value.__enter__.return_value
                api.post.return_value.raise_for_status.return_value.json.return_value = {
                    "access_token": "sample"
                }
                api.get.return_value.raise_for_status.return_value.json.side_effect = [
                    {"id": "123"},
                    [{"permissions": "32", "name": "Example", "id": "123"}],
                ]
                self.assertEqual(
                    self.c.get(url, follow_redirects=False).status_code,
                    400 if expired else 303,
                )
                if not expired:
                    self.assertEqual(
                        self.c.get("/api/guilds").json()[0]["name"], "Example"
                    )
                self.c.cookies.set("oauth", state)
                self.assertEqual(self.c.get(url).status_code, 400)
                self.c.cookies.clear()

    def test_spacing(self) -> None:
        for n in range(1, 4):
            self.server(n, "group")
        later = now() + 500
        with db() as c:
            c.execute("UPDATE servers SET next_bump=? WHERE id=3", (later,))
        tick()
        a, b, d = self.c.get("/api/servers").json()
        self.assertEqual(a["next_bump"], later)
        self.assertEqual(b["next_bump"], d["last_bump"] + 40)

    def test_poll_and_delete(self) -> None:
        for n in range(1, 5):
            self.server(n)
        with ThreadPoolExecutor(6) as pool:
            reads = [pool.submit(self.c.get, "/api/servers") for _ in range(30)]
            tick()
            for f in reads:
                f.result().raise_for_status()
        with db() as c:
            self.assertEqual(c.execute("pragma busy_timeout").fetchone()[0], 5000)
            self.assertEqual(c.execute("pragma journal_mode").fetchone()[0], "wal")
            self.assertEqual(c.execute("SELECT count(*) FROM bumps").fetchone()[0], 3)
        self.c.post("/api/servers/1/delete", json={}).raise_for_status()
        with db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM bumps").fetchone()[0], 2)

    def test_team_access(self) -> None:
        self.server()
        viewer = TestClient(app)
        viewer.post(
            "/register", json=dict(self.creds, username="viewer")
        ).raise_for_status()
        member = {"username": "viewer"}
        self.c.post("/api/team/share", json=member).raise_for_status()
        self.assertIn("test · Test", viewer.get("/team").text)
        self.assertEqual(viewer.get("/api/servers").json(), [])
        self.assertEqual(viewer.post("/api/servers/1/delete", json={}).status_code, 404)
        self.c.post("/api/team/remove", json=member).raise_for_status()
        self.assertNotIn("test · Test", viewer.get("/team").text)

    def test_password_sessions(self) -> None:
        other = TestClient(app)
        other.post("/login", json=self.creds).raise_for_status()
        change = {"current": "wrong", "password": "replacement"}
        self.assertEqual(
            self.c.post("/api/security/password", json=change).status_code, 403
        )
        other.get("/api/summary").raise_for_status()
        change["current"] = self.creds["password"]
        self.c.post("/api/security/password", json=change).raise_for_status()
        self.assertEqual(other.get("/api/summary").status_code, 401)
        self.assertEqual(other.post("/login", json=self.creds).status_code, 401)
        self.c.get("/settings").raise_for_status()
        other.post(
            "/login", json=dict(self.creds, password=change["password"])
        ).raise_for_status()

    def test_dashboard(self) -> None:
        self.server()
        tick()
        self.assertEqual(len(self.c.get("/api/summary").json()["times"]), 1)
        self.c.post(
            "/api/preferences",
            json=dict(name="<Demo>", email="", reminders=False, extra=True, slots=3),
        ).raise_for_status()
        self.assertIn("&lt;Demo&gt;", self.c.get("/dashboard").text)
        for path in (
            "servers",
            "team",
            "billing",
            "settings",
            "activity",
            "accounts",
            "server/1",
        ):
            self.c.get("/" + path).raise_for_status()
            self.assertEqual(
                TestClient(app).get("/" + path, follow_redirects=False).status_code, 307
            )

    def test_queue_respects_due_time_and_cycles_simulated_labels(self) -> None:
        self.server()
        self.c.post("/api/accounts", json={"label": "second"}).raise_for_status()
        path = "/api/servers/1/simulation"
        with patch("app.engine.now", return_value=now() + 10) as clock:
            start = clock.return_value
            self.c.post(path, json={"cycle": True}).raise_for_status()
            tick()
            self.c.post(path, json={"queued": True}).raise_for_status()
            clock.return_value = start + 7199
            tick()
            s = self.c.get("/api/servers").json()[0]
            self.assertTrue(s["queued"])
            self.assertEqual(s["next_bump"], start + 7200)
            clock.return_value += 1
            tick()
            self.assertFalse(self.c.get("/api/servers").json()[0]["queued"])
            with db() as c:
                events = c.execute(
                    "SELECT account_id,detail FROM bumps ORDER BY id"
                ).fetchall()
                self.assertEqual([e[0] for e in events], [1, 2])
                self.assertEqual(events[-1][1], "Dry run · queued")

    def test_stalled_scheduler_is_visible_and_recovers(self) -> None:
        with self.c:
            with patch.object(app.state.heartbeat, "healthy", return_value=False):
                self.assertEqual(self.c.get("/healthz").status_code, 503)
                self.assertFalse(self.c.get("/api/summary").json()["scheduler"])
            self.assertEqual(self.c.get("/healthz").json(), {"ok": True})
            self.assertTrue(self.c.get("/api/summary").json()["scheduler"])
