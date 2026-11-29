import asyncio
import os
import sqlite3
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import access
import backup
import db
import timeutil


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    p = str(tmp_path / "test.db")
    monkeypatch.setattr(db, "DB_PATH", p)
    db.init_db()
    return p


def test_sqlite_pragmas_and_wal_snapshot(temp_db):
    with db.connect() as conn:
        jm = conn.execute("PRAGMA journal_mode").fetchone()[0]
        bt = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        sm = conn.execute("PRAGMA synchronous").fetchone()[0]
    assert jm.lower() == "wal"
    assert bt == 30000
    assert fk == 1
    assert sm == 1  # NORMAL

    db.create_message("Sample", {"guild_id": "1", "blocks": [], "replies": [], "forms": []}, "1")
    raw = backup.snapshot()
    assert len(raw) > 0

    check_path = temp_db + ".check"
    with open(check_path, "wb") as f:
        f.write(raw)
    c = sqlite3.connect(check_path)
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
    c.close()


def test_optimistic_locking_409_and_404(temp_db):
    m = db.create_message("Draft", {"guild_id": "1", "blocks": [], "replies": [], "forms": []}, "1")
    assert m["version"] == 1

    st, updated = db.update_message_checked(m["id"], "Draft 2", {"guild_id": "1", "blocks": [], "replies": [], "forms": []}, "1", 1)
    assert st == "ok"
    assert updated["version"] == 2

    st2, cur = db.update_message_checked(m["id"], "Stale", {"guild_id": "1", "blocks": [], "replies": [], "forms": []}, "1", 1)
    assert st2 == "conflict"
    assert cur["version"] == 2
    assert cur["name"] == "Draft 2"

    st3, missing = db.update_message_checked(999999, "Nope", {"guild_id": "1", "blocks": [], "replies": [], "forms": []}, "1", 1)
    assert st3 == "not_found"
    assert missing is None


def test_scheduler_deliveries_claims_and_outage_policy(temp_db):
    m = db.create_message("Daily", {"guild_id": "10", "blocks": [{"id": "b1", "type": "text", "content": "hi"}], "replies": [], "forms": []}, "10")
    now = int(time.time())
    # Create an overdue recurring daily schedule (2 days behind) -> outage policy must materialize at most 1 latest slot
    s = db.create_schedule(m["id"], "10", "post", "20", "2026-01-01", "12:00", "UTC", "daily", False, now - 7200)
    db.materialize_and_advance_schedules(now, 3600, timeutil.advance)

    # Next run must now be strictly in the future
    s_after = db.get_schedule(s["id"])
    assert s_after["next_run"] > now

    # Claim due deliveries (the 2h-old slot was >3600s late so marked skipped; queue a fresh one within window)
    s2 = db.create_schedule(m["id"], "10", "post", "20", "2026-01-01", "12:00", "UTC", "once", False, now - 10)
    db.materialize_and_advance_schedules(now, 3600, timeutil.advance)
    claimed = db.claim_due_deliveries(now, "tok_a", 180)
    assert len(claimed) == 1
    d = claimed[0]
    assert db.verify_claim(d["id"], "tok_a") is True
    assert db.verify_claim(d["id"], "tok_stale") is False

    # Stale token cannot complete or retry
    assert db.complete_delivery(d["id"], s2["id"], "tok_stale", now, "OK") is False
    assert db.retry_or_fail_delivery(d["id"], s2["id"], "tok_stale", now, now + 60, "err") is None

    # 3 failed attempts -> failed
    assert db.retry_or_fail_delivery(d["id"], s2["id"], "tok_a", now, now + 60, "err1", max_attempts=3) == "retrying"
    db.claim_due_deliveries(now + 60, "tok_b", 180)
    assert db.retry_or_fail_delivery(d["id"], s2["id"], "tok_b", now + 60, now + 180, "err2", max_attempts=3) == "retrying"
    db.claim_due_deliveries(now + 180, "tok_c", 180)
    assert db.retry_or_fail_delivery(d["id"], s2["id"], "tok_c", now + 180, None, "err3", max_attempts=3) == "failed"


def test_permission_tiers_and_invalidation(temp_db):
    access._cache.clear()
    db.allow_guild("100", "Test Guild")
    db.add_editor("100", "222")

    admin_member = SimpleNamespace(guild_permissions=SimpleNamespace(administrator=True, manage_webhooks=True))
    editor_member = SimpleNamespace(guild_permissions=SimpleNamespace(administrator=False, manage_webhooks=False))
    hook_member = SimpleNamespace(guild_permissions=SimpleNamespace(administrator=False, manage_webhooks=True))

    members = {111: admin_member, 222: editor_member, 333: hook_member}
    guild = MagicMock()
    guild.id = 100
    guild.get_member = lambda uid: members.get(uid)
    guild.fetch_member = AsyncMock(side_effect=AssertionError("should not fetch"))
    client = MagicMock()
    client.get_guild = lambda gid: guild if gid == 100 else None

    async def run():
        # Editor can access guild workspace, but CANNOT run Discord-admin-only actions or webhook admin
        await access.require_guild(client, "222", "999", "100")
        with pytest.raises(Exception):
            await access.require_discord_admin(client, "222", "999", "100")
        with pytest.raises(Exception):
            await access.require_webhook_perm(client, "222", "999", "100")

        # manage_webhooks member allowed on webhooks, blocked from Discord admin
        await access.require_webhook_perm(client, "333", "999", "100")
        with pytest.raises(Exception):
            await access.require_discord_admin(client, "333", "999", "100")

        # Removing editor + invalidating cache immediately revokes access
        db.remove_editor("100", "222")
        access.invalidate_user("100", "222")
        with pytest.raises(Exception):
            await access.require_guild(client, "222", "999", "100")

    asyncio.run(run())


def test_server_restrictions_audit_and_platform_settings(temp_db):
    db.allow_guild("500", "Test Guild")
    db.upsert_guild_metadata("500", "Test Guild", "111", 42)
    assert db.get_guild_metadata("500")["member_count_cached"] == 42

    # Suspend server -> access.require_guild blocks normal admin, allows owner
    db.set_server_restriction("500", "suspended", "Abuse check", "internal note", "999", expires_at=None)
    assert db.get_active_restriction("500")["level"] == "suspended"

    admin_member = SimpleNamespace(guild_permissions=SimpleNamespace(administrator=True, manage_webhooks=True))
    guild = MagicMock()
    guild.id = 500
    guild.get_member = lambda uid: admin_member if uid == 111 else None
    client = MagicMock()
    client.get_guild = lambda gid: guild if gid == 500 else None

    async def run():
        with pytest.raises(Exception):
            await access.require_guild(client, "111", "999", "500")
        # Owner bypasses restriction for inspection
        await access.require_guild(client, "999", "999", "500")

        db.lift_server_restriction("500", "999")
        assert db.get_active_restriction("500") is None
        await access.require_guild(client, "111", "999", "500")

    asyncio.run(run())

    db.log_platform_action("999", "restrict_suspended", "guild", "500", {"reason": "Abuse check"})
    audit = db.list_platform_audit(limit=10, q="500")
    assert len(audit) == 1 and audit[0]["action"] == "restrict_suspended"

    saved = db.set_platform_settings({"registration_mode": "open", "maintenance_mode": False, "global_notice": "Hello"}, "999")
    assert saved["global_notice"] == "Hello"
    assert db.guild_overview_stats("500")["messages"] == 0
