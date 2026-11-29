import json
import os
import hashlib
import sqlite3
import time
from contextlib import closing

DB_PATH = "data.db"


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def text_hash(text):
    try:
        text = json.dumps(json.loads(text), sort_keys=True, separators=(",", ":"))
    except ValueError:
        pass
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def init_db():
    with closing(connect()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                guild_id TEXT,
                channel_id TEXT,
                posted_message_id TEXT,
                layout_json TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS allowed_guilds (
                guild_id TEXT PRIMARY KEY,
                name TEXT,
                added_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_guilds (
                guild_id TEXT PRIMARY KEY,
                name TEXT,
                seen_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                name TEXT NOT NULL,
                layout_json TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                name TEXT,
                layout_json TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                guild_id TEXT NOT NULL,
                action TEXT NOT NULL,
                channel_id TEXT,
                run_date TEXT NOT NULL,
                run_time TEXT NOT NULL,
                tz TEXT NOT NULL,
                repeat_kind TEXT NOT NULL,
                replace_previous INTEGER NOT NULL DEFAULT 0,
                next_run INTEGER,
                last_run INTEGER,
                last_status TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS button_uses (
                message_id INTEGER NOT NULL,
                component_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                last_used INTEGER NOT NULL,
                uses INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (message_id, component_id, user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS webhook_personas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                name TEXT NOT NULL,
                avatar_url TEXT,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS token_state (
                user_id TEXT PRIMARY KEY,
                valid_after INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sequences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                name TEXT NOT NULL,
                message_ids_json TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_guild ON messages(guild_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS access_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                guild_name TEXT NOT NULL,
                username TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS click_counts (
                message_id INTEGER NOT NULL,
                component_id TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (message_id, component_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS form_responses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                guild_id TEXT NOT NULL,
                form_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                username TEXT NOT NULL,
                answers_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sequences_guild ON sequences(guild_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS automation_settings (
                guild_id TEXT PRIMARY KEY,
                welcome_enabled INTEGER NOT NULL DEFAULT 0,
                welcome_channel_id TEXT NOT NULL DEFAULT '',
                welcome_message_id INTEGER NOT NULL DEFAULT 0,
                goodbye_enabled INTEGER NOT NULL DEFAULT 0,
                goodbye_channel_id TEXT NOT NULL DEFAULT '',
                goodbye_message_id INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS keyword_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                phrase TEXT NOT NULL,
                match_type TEXT NOT NULL DEFAULT 'contains',
                message_id INTEGER NOT NULL,
                channel_id TEXT NOT NULL DEFAULT '',
                cooldown INTEGER NOT NULL DEFAULT 10,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS feeds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'rss',
                url TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                last_seen TEXT NOT NULL DEFAULT '',
                last_check INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS stickies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                channel_id TEXT NOT NULL UNIQUE,
                message_id INTEGER NOT NULL,
                last_posted_id TEXT NOT NULL DEFAULT '',
                delay_seconds INTEGER NOT NULL DEFAULT 5,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_form_resp_msg ON form_responses(message_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_kw_guild ON keyword_rules(guild_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                action TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS server_settings (
                guild_id TEXT PRIMARY KEY,
                default_color TEXT NOT NULL DEFAULT '#5865F2',
                default_footer TEXT NOT NULL DEFAULT '',
                logo_url TEXT NOT NULL DEFAULT '',
                timezone TEXT NOT NULL DEFAULT 'UTC',
                updated_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_editors (
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                added_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_feeds_guild ON feeds(guild_id)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS share_links (
                token TEXT PRIMARY KEY,
                message_id INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                created_by TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trigger_urls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                guild_id TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS custom_commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                UNIQUE(guild_id, name)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_guild ON audit_log(guild_id, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_versions_message ON versions(message_id, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(active, next_run)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_schedules_message ON schedules(message_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_templates_guild ON templates(guild_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_personas_guild ON webhook_personas(guild_id)")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
        if "deleted_at" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN deleted_at INTEGER NOT NULL DEFAULT 0")
        if "webhook_id" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN webhook_id TEXT")
        for col in ("layout_hash", "version_hash"):
            if col not in cols:
                conn.execute(f"ALTER TABLE messages ADD COLUMN {col} TEXT")
        for row in conn.execute("SELECT id, layout_json FROM messages WHERE layout_hash IS NULL").fetchall():
            conn.execute("UPDATE messages SET layout_hash = ? WHERE id = ?", (text_hash(row["layout_json"]), row["id"]))
        latest = conn.execute(
            "SELECT message_id, layout_json FROM versions WHERE id IN (SELECT MAX(id) FROM versions GROUP BY message_id)"
        ).fetchall()
        for row in latest:
            conn.execute(
                "UPDATE messages SET version_hash = ? WHERE id = ? AND version_hash IS NULL",
                (text_hash(row["layout_json"]), row["message_id"]),
            )
        rows = conn.execute("SELECT id, layout_json FROM messages WHERE guild_id IS NULL").fetchall()
        for row in rows:
            try:
                gid = json.loads(row["layout_json"]).get("guild_id")
            except ValueError:
                gid = None
            if gid:
                conn.execute("UPDATE messages SET guild_id = ? WHERE id = ?", (str(gid), row["id"]))
        if "version" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        scols = {r["name"] for r in conn.execute("PRAGMA table_info(schedules)").fetchall()}
        if "schedule_revision" not in scols:
            conn.execute("ALTER TABLE schedules ADD COLUMN schedule_revision INTEGER NOT NULL DEFAULT 1")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schedule_deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                schedule_id INTEGER NOT NULL,
                scheduled_for INTEGER NOT NULL,
                action TEXT NOT NULL,
                channel_id TEXT,
                message_name TEXT NOT NULL,
                layout_json TEXT NOT NULL,
                replace_previous INTEGER NOT NULL DEFAULT 0,
                schedule_revision INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'pending',
                claim_token TEXT,
                claimed_at INTEGER,
                retry_at INTEGER,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                UNIQUE(schedule_id, scheduled_for)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sched_deliv_due ON schedule_deliveries(status, retry_at)")
        conn.commit()


def row_changed(row):
    if not row["posted_message_id"] or not row["layout_hash"] or not row["version_hash"]:
        return False
    return row["layout_hash"] != row["version_hash"]


def is_changed(message_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
    return row_changed(row) if row else False


def to_dict(row, full=True):
    data = {
        "id": row["id"],
        "name": row["name"],
        "guild_id": row["guild_id"],
        "channel_id": row["channel_id"],
        "posted_message_id": row["posted_message_id"],
        "webhook_id": row["webhook_id"],
        "updated_at": row["updated_at"],
        "version": row["version"] if "version" in row.keys() else 1,
        "changed": row_changed(row),
    }
    if full:
        data["layout"] = json.loads(row["layout_json"])
    return data


def list_messages(guild_ids=None):
    with closing(connect()) as conn:
        if guild_ids is None:
            rows = conn.execute("SELECT * FROM messages WHERE deleted_at = 0 ORDER BY updated_at DESC").fetchall()
        elif not guild_ids:
            return []
        else:
            marks = ",".join("?" for _ in guild_ids)
            rows = conn.execute(
                f"SELECT * FROM messages WHERE deleted_at = 0 AND guild_id IN ({marks}) ORDER BY updated_at DESC",
                list(guild_ids),
            ).fetchall()
    return [to_dict(r, full=False) for r in rows]


def list_messages_full(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute("SELECT * FROM messages WHERE guild_id = ? ORDER BY id", (guild_id,)).fetchall()
    return [to_dict(r) for r in rows]


def count_messages(guild_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM messages WHERE deleted_at = 0 AND guild_id = ?", (guild_id,)).fetchone()
    return row["n"]


def get_message(message_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM messages WHERE id = ? AND deleted_at = 0", (message_id,)).fetchone()
    return to_dict(row) if row else None


CACHE_SECONDS = 60
_cache = {}


def forget(message_id):
    _cache.pop(int(message_id), None)


def get_message_cached(message_id):
    """For button clicks only: a message kept in memory for about a minute."""
    message_id = int(message_id)
    hit = _cache.get(message_id)
    now = time.time()
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    message = get_message(message_id)
    if message is None:
        _cache.pop(message_id, None)
        return None
    if len(_cache) > 200:
        _cache.clear()
    _cache[message_id] = (now, message)
    return message


def create_message(name, layout, guild_id):
    now = int(time.time())
    text = json.dumps(layout)
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO messages (name, guild_id, layout_json, layout_hash, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, guild_id, text, text_hash(text), now, now),
        )
        conn.commit()
        new_id = cur.lastrowid
    return get_message(new_id)


def update_message(message_id, name, layout, guild_id):
    forget(message_id)
    text = json.dumps(layout)
    with closing(connect()) as conn:
        cur = conn.execute(
            """
            UPDATE messages SET
                name = ?,
                layout_json = ?,
                layout_hash = ?,
                updated_at = ?,
                version = version + 1,
                posted_message_id = CASE WHEN guild_id = ? THEN posted_message_id ELSE NULL END,
                channel_id = CASE WHEN guild_id = ? THEN channel_id ELSE NULL END,
                webhook_id = CASE WHEN guild_id = ? THEN webhook_id ELSE NULL END,
                guild_id = ?
            WHERE id = ?
            """,
            (name, text, text_hash(text), int(time.time()), guild_id, guild_id, guild_id, guild_id, message_id),
        )
        conn.commit()
        changed = cur.rowcount
    return get_message(message_id) if changed else None


def update_message_checked(message_id, name, layout, guild_id, expected_version):
    forget(message_id)
    text = json.dumps(layout)
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute(
            """
            UPDATE messages SET
                name = ?,
                layout_json = ?,
                layout_hash = ?,
                updated_at = ?,
                version = version + 1,
                posted_message_id = CASE WHEN guild_id = ? THEN posted_message_id ELSE NULL END,
                channel_id = CASE WHEN guild_id = ? THEN channel_id ELSE NULL END,
                webhook_id = CASE WHEN guild_id = ? THEN webhook_id ELSE NULL END,
                guild_id = ?
            WHERE id = ? AND version = ? AND deleted_at = 0
            """,
            (name, text, text_hash(text), now, guild_id, guild_id, guild_id, guild_id, message_id, int(expected_version)),
        )
        conn.commit()
        changed = cur.rowcount
    if changed:
        return "ok", get_message(message_id)
    current = get_message(message_id)
    if not current:
        return "not_found", None
    return "conflict", current


def delete_message(message_id):
    forget(message_id)
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute("UPDATE messages SET deleted_at = ? WHERE id = ?", (now, message_id))
        conn.execute("DELETE FROM schedules WHERE message_id = ?", (message_id,))
        conn.commit()
        return cur.rowcount > 0


def set_posted(message_id, guild_id, channel_id, posted_message_id):
    forget(message_id)
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE messages SET guild_id = ?, channel_id = ?, posted_message_id = ?, webhook_id = NULL WHERE id = ?",
            (guild_id, channel_id, posted_message_id, message_id),
        )
        conn.commit()


def set_posted_via_webhook(message_id, guild_id, channel_id, posted_message_id, webhook_id):
    forget(message_id)
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE messages SET guild_id = ?, channel_id = ?, posted_message_id = ?, webhook_id = ? WHERE id = ?",
            (guild_id, channel_id, posted_message_id, webhook_id, message_id),
        )
        conn.commit()


def clear_posted(message_id):
    forget(message_id)
    with closing(connect()) as conn:
        conn.execute("UPDATE messages SET posted_message_id = NULL, webhook_id = NULL WHERE id = ?", (message_id,))
        conn.commit()


# ---------- Templates ----------

def template_dict(row, full=True):
    data = {
        "id": row["id"],
        "guild_id": row["guild_id"],
        "name": row["name"],
        "created_at": row["created_at"],
    }
    if full:
        data["layout"] = json.loads(row["layout_json"])
    return data


def list_templates(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM templates WHERE guild_id = ? ORDER BY name COLLATE NOCASE", (guild_id,)
        ).fetchall()
    return [template_dict(r, full=False) for r in rows]


def list_templates_full(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute("SELECT * FROM templates WHERE guild_id = ? ORDER BY id", (guild_id,)).fetchall()
    return [template_dict(r) for r in rows]


def count_templates(guild_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM templates WHERE guild_id = ?", (guild_id,)).fetchone()
    return row["n"]


def get_template(template_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM templates WHERE id = ?", (template_id,)).fetchone()
    return template_dict(row) if row else None


def create_template(guild_id, name, layout):
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO templates (guild_id, name, layout_json, created_at) VALUES (?, ?, ?, ?)",
            (guild_id, name, json.dumps(layout), int(time.time())),
        )
        conn.commit()
        new_id = cur.lastrowid
    return get_template(new_id)


def delete_template(template_id):
    with closing(connect()) as conn:
        cur = conn.execute("DELETE FROM templates WHERE id = ?", (template_id,))
        conn.commit()
        return cur.rowcount > 0


# ---------- Version history ----------

def add_version(message_id, name, layout, keep=20):
    text = json.dumps(layout)
    with closing(connect()) as conn:
        last = conn.execute(
            "SELECT layout_json FROM versions WHERE message_id = ? ORDER BY id DESC LIMIT 1", (message_id,)
        ).fetchone()
        if last and last["layout_json"] == text:
            conn.execute("UPDATE messages SET version_hash = ? WHERE id = ?", (text_hash(text), message_id))
            conn.commit()
            return
        conn.execute(
            "INSERT INTO versions (message_id, name, layout_json, created_at) VALUES (?, ?, ?, ?)",
            (message_id, name, text, int(time.time())),
        )
        conn.execute("UPDATE messages SET version_hash = ? WHERE id = ?", (text_hash(text), message_id))
        conn.execute(
            """
            DELETE FROM versions WHERE message_id = ? AND id NOT IN (
                SELECT id FROM versions WHERE message_id = ? ORDER BY id DESC LIMIT ?
            )
            """,
            (message_id, message_id, keep),
        )
        conn.commit()


def list_versions(message_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT id, name, created_at FROM versions WHERE message_id = ? ORDER BY id DESC", (message_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_version(message_id, version_id):
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT * FROM versions WHERE id = ? AND message_id = ?", (version_id, message_id)
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "created_at": row["created_at"],
        "layout": json.loads(row["layout_json"]),
    }


# ---------- Schedules ----------

def schedule_dict(row):
    return {
        "id": row["id"],
        "message_id": row["message_id"],
        "guild_id": row["guild_id"],
        "action": row["action"],
        "channel_id": row["channel_id"] or "",
        "run_date": row["run_date"],
        "run_time": row["run_time"],
        "tz": row["tz"],
        "repeat": row["repeat_kind"],
        "replace_previous": bool(row["replace_previous"]),
        "next_run": row["next_run"],
        "last_run": row["last_run"],
        "last_status": row["last_status"],
        "active": bool(row["active"]),
    }


def create_schedule(message_id, guild_id, action, channel_id, run_date, run_time, tz, repeat,
                    replace_previous, next_run):
    with closing(connect()) as conn:
        cur = conn.execute(
            """
            INSERT INTO schedules (message_id, guild_id, action, channel_id, run_date, run_time, tz,
                                   repeat_kind, replace_previous, next_run, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (message_id, guild_id, action, channel_id, run_date, run_time, tz, repeat,
             1 if replace_previous else 0, next_run, int(time.time())),
        )
        conn.commit()
        new_id = cur.lastrowid
    return get_schedule(new_id)


def get_schedule(schedule_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
    return schedule_dict(row) if row else None


def list_schedules(message_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM schedules WHERE message_id = ? ORDER BY active DESC, next_run", (message_id,)
        ).fetchall()
    return [schedule_dict(r) for r in rows]


def count_schedules_message(message_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM schedules WHERE message_id = ?", (message_id,)).fetchone()
    return row["n"]


def count_schedules_guild(guild_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM schedules WHERE guild_id = ?", (guild_id,)).fetchone()
    return row["n"]


def delete_schedule(schedule_id):
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE schedule_deliveries SET status = 'skipped', last_error = 'Schedule deleted', updated_at = ? WHERE schedule_id = ? AND status = 'pending'",
            (now, schedule_id),
        )
        cur = conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
        conn.commit()
        return cur.rowcount > 0


def due_schedules(now):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM schedules WHERE active = 1 AND next_run IS NOT NULL AND next_run <= ? ORDER BY next_run",
            (now,),
        ).fetchall()
    return [schedule_dict(r) for r in rows]


def finish_schedule(schedule_id, last_run, status, next_run, run_date, active):
    with closing(connect()) as conn:
        conn.execute(
            """
            UPDATE schedules SET last_run = ?, last_status = ?, next_run = ?, run_date = ?, active = ?
            WHERE id = ?
            """,
            (last_run, status[:300], next_run, run_date, 1 if active else 0, schedule_id),
        )
        conn.commit()


# ---------- Approved servers ----------

def list_allowed():
    with closing(connect()) as conn:
        rows = conn.execute("SELECT * FROM allowed_guilds ORDER BY added_at").fetchall()
    return [dict(r) for r in rows]


def list_allowed_ids():
    return [r["guild_id"] for r in list_allowed()]


def allowed_count():
    with closing(connect()) as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM allowed_guilds").fetchone()["n"]


def allow_guild(guild_id, name):
    with closing(connect()) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO allowed_guilds (guild_id, name, added_at) VALUES (?, ?, ?)",
            (guild_id, name, int(time.time())),
        )
        conn.execute("DELETE FROM pending_guilds WHERE guild_id = ?", (guild_id,))
        conn.commit()


def remove_allowed(guild_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM allowed_guilds WHERE guild_id = ?", (guild_id,))
        conn.commit()


def add_pending(guild_id, name):
    with closing(connect()) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO pending_guilds (guild_id, name, seen_at) VALUES (?, ?, ?)",
            (guild_id, name, int(time.time())),
        )
        conn.commit()


def list_pending():
    with closing(connect()) as conn:
        rows = conn.execute("SELECT * FROM pending_guilds ORDER BY seen_at DESC").fetchall()
    return [dict(r) for r in rows]


def remove_pending(guild_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM pending_guilds WHERE guild_id = ?", (guild_id,))
        conn.commit()


# ---------- Button rules (cooldown and one-use) ----------

def get_use(message_id, component_id, user_id):
    with closing(connect()) as conn:
        return conn.execute(
            "SELECT last_used, uses FROM button_uses WHERE message_id = ? AND component_id = ? AND user_id = ?",
            (message_id, component_id, str(user_id)),
        ).fetchone()


def record_use(message_id, component_id, user_id):
    with closing(connect()) as conn:
        conn.execute(
            """
            INSERT INTO button_uses (message_id, component_id, user_id, last_used, uses)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(message_id, component_id, user_id)
            DO UPDATE SET last_used = excluded.last_used, uses = uses + 1
            """,
            (message_id, component_id, str(user_id), int(time.time())),
        )
        conn.commit()


# ---------- Webhook presets ----------

def persona_dict(row):
    return {
        "id": row["id"],
        "guild_id": row["guild_id"],
        "name": row["name"],
        "avatar_url": row["avatar_url"] or "",
    }


def list_personas(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM webhook_personas WHERE guild_id = ? ORDER BY name COLLATE NOCASE", (guild_id,)
        ).fetchall()
    return [persona_dict(r) for r in rows]


def count_personas(guild_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM webhook_personas WHERE guild_id = ?", (guild_id,)).fetchone()
    return row["n"]


def get_persona(persona_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM webhook_personas WHERE id = ?", (persona_id,)).fetchone()
    return persona_dict(row) if row else None


def create_persona(guild_id, name, avatar_url):
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO webhook_personas (guild_id, name, avatar_url, created_at) VALUES (?, ?, ?, ?)",
            (guild_id, name, avatar_url, int(time.time())),
        )
        conn.commit()
        new_id = cur.lastrowid
    return get_persona(new_id)


def delete_persona(persona_id):
    with closing(connect()) as conn:
        cur = conn.execute("DELETE FROM webhook_personas WHERE id = ?", (persona_id,))
        conn.commit()
        return cur.rowcount > 0


# ---------- Housekeeping ----------

def cleanup():
    """Remove rows that belong to messages that no longer exist. Returns how many rows were removed."""
    removed = 0
    with closing(connect()) as conn:
        for table in ("versions", "schedules", "button_uses"):
            cur = conn.execute(
                f"DELETE FROM {table} WHERE message_id NOT IN (SELECT id FROM messages)"
            )
            removed += cur.rowcount
        conn.commit()
    return removed


def stats():
    with closing(connect()) as conn:
        counts = {}
        for table in ("messages", "versions", "schedules", "templates", "button_uses", "webhook_personas"):
            counts[table] = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
    try:
        size = os.path.getsize(DB_PATH)
    except OSError:
        size = 0
    return {"size_bytes": size, "counts": counts}


# ---------- Logout (token revocation) ----------

_valid_after = {}


def get_valid_after(user_id):
    """Tokens issued before this time (unix seconds) are no longer accepted."""
    user_id = str(user_id)
    if user_id not in _valid_after:
        with closing(connect()) as conn:
            row = conn.execute("SELECT valid_after FROM token_state WHERE user_id = ?", (user_id,)).fetchone()
        _valid_after[user_id] = row["valid_after"] if row else 0
    return _valid_after[user_id]


def revoke_tokens(user_id):
    user_id = str(user_id)
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO token_state (user_id, valid_after) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET valid_after = excluded.valid_after",
            (user_id, now),
        )
        conn.commit()
    _valid_after[user_id] = now

def _seq_row(row):
    d = dict(row)
    d["message_ids"] = json.loads(d.pop("message_ids_json", "[]"))
    return d


def list_sequences(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM sequences WHERE guild_id = ? ORDER BY updated_at DESC",
            (str(guild_id),),
        ).fetchall()
    return [_seq_row(r) for r in rows]


def count_sequences(guild_id):
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM sequences WHERE guild_id = ?",
            (str(guild_id),),
        ).fetchone()
    return int(row["n"])


def get_sequence(seq_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM sequences WHERE id = ?", (seq_id,)).fetchone()
    return _seq_row(row) if row else None


def create_sequence(guild_id, name, message_ids):
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute(
            """
            INSERT INTO sequences (guild_id, name, message_ids_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(guild_id), name, json.dumps([int(x) for x in message_ids]), now, now),
        )
        conn.commit()
        sid = cur.lastrowid
    return get_sequence(sid)


def delete_sequence(seq_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM sequences WHERE id = ?", (seq_id,))
        conn.commit()
def guild_summary_stats():
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT guild_id, COUNT(*) AS cnt, MAX(updated_at) AS last_edit FROM messages GROUP BY guild_id"
        ).fetchall()
    return {str(r["guild_id"]): {"count": int(r["cnt"]), "last_edit": int(r["last_edit"] or 0)} for r in rows if r["guild_id"]}


def list_access_requests():
    with closing(connect()) as conn:
        rows = conn.execute("SELECT * FROM access_requests ORDER BY created_at DESC LIMIT 100").fetchall()
    return [dict(r) for r in rows]


def get_access_request(req_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM access_requests WHERE id = ?", (req_id,)).fetchone()
    return dict(row) if row else None


def create_access_request(guild_id, guild_name, username):
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO access_requests (guild_id, guild_name, username, created_at) VALUES (?, ?, ?, ?)",
            (str(guild_id), guild_name[:100], username[:100], now),
        )
        conn.commit()
        rid = cur.lastrowid
    return get_access_request(rid)


def delete_access_request(req_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM access_requests WHERE id = ?", (req_id,))
        conn.commit()
def set_schedule_active(schedule_id, active):
    with closing(connect()) as conn:
        conn.execute("UPDATE schedules SET active = ? WHERE id = ?", (1 if active else 0, schedule_id))
        conn.commit()
    return get_schedule(schedule_id)
def increment_click(message_id, component_id):
    with closing(connect()) as conn:
        conn.execute(
            """
            INSERT INTO click_counts (message_id, component_id, count)
            VALUES (?, ?, 1)
            ON CONFLICT(message_id, component_id) DO UPDATE SET count = count + 1
            """,
            (message_id, str(component_id)),
        )
        conn.commit()


def get_click_count(message_id, component_id):
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT count FROM click_counts WHERE message_id = ? AND component_id = ?",
            (message_id, str(component_id)),
        ).fetchone()
    return int(row["count"]) if row else 0


def list_click_counts(message_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT component_id, count FROM click_counts WHERE message_id = ?",
            (message_id,),
        ).fetchall()
    return {r["component_id"]: int(r["count"]) for r in rows}


def add_form_response(message_id, guild_id, form_id, user_id, username, answers):
    now = int(time.time())
    with closing(connect()) as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) AS n FROM form_responses WHERE message_id = ? AND form_id = ?",
            (message_id, str(form_id)),
        ).fetchone()["n"]
        if cnt >= 5000:
            conn.execute(
                """
                DELETE FROM form_responses WHERE id IN (
                    SELECT id FROM form_responses WHERE message_id = ? AND form_id = ?
                    ORDER BY created_at ASC LIMIT 1
                )
                """,
                (message_id, str(form_id)),
            )
        cur = conn.execute(
            """
            INSERT INTO form_responses (message_id, guild_id, form_id, user_id, username, answers_json, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (message_id, str(guild_id), str(form_id), str(user_id), str(username)[:100], json.dumps(answers), now),
        )
        conn.commit()
        return cur.lastrowid


def list_form_responses(message_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM form_responses WHERE message_id = ? ORDER BY created_at DESC LIMIT 500",
            (message_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["answers"] = json.loads(d.pop("answers_json", "[]"))
        out.append(d)
    return out


def get_form_response(resp_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM form_responses WHERE id = ?", (resp_id,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["answers"] = json.loads(d.pop("answers_json", "[]"))
    return d


def set_form_response_status(resp_id, status):
    with closing(connect()) as conn:
        conn.execute("UPDATE form_responses SET status = ? WHERE id = ?", (status, resp_id))
        conn.commit()
    return get_form_response(resp_id)
def get_automation(guild_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM automation_settings WHERE guild_id = ?", (str(guild_id),)).fetchone()
    if not row:
        return {
            "guild_id": str(guild_id),
            "welcome_enabled": False,
            "welcome_channel_id": "",
            "welcome_message_id": 0,
            "goodbye_enabled": False,
            "goodbye_channel_id": "",
            "goodbye_message_id": 0,
        }
    d = dict(row)
    d["welcome_enabled"] = bool(d["welcome_enabled"])
    d["goodbye_enabled"] = bool(d["goodbye_enabled"])
    return d


def save_automation(guild_id, data):
    with closing(connect()) as conn:
        conn.execute(
            """
            INSERT INTO automation_settings (
                guild_id, welcome_enabled, welcome_channel_id, welcome_message_id,
                goodbye_enabled, goodbye_channel_id, goodbye_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                welcome_enabled = excluded.welcome_enabled,
                welcome_channel_id = excluded.welcome_channel_id,
                welcome_message_id = excluded.welcome_message_id,
                goodbye_enabled = excluded.goodbye_enabled,
                goodbye_channel_id = excluded.goodbye_channel_id,
                goodbye_message_id = excluded.goodbye_message_id
            """,
            (
                str(guild_id),
                1 if data.get("welcome_enabled") else 0,
                str(data.get("welcome_channel_id") or ""),
                int(data.get("welcome_message_id") or 0),
                1 if data.get("goodbye_enabled") else 0,
                str(data.get("goodbye_channel_id") or ""),
                int(data.get("goodbye_message_id") or 0),
            ),
        )
        conn.commit()
    return get_automation(guild_id)


def list_keywords(guild_id=None):
    with closing(connect()) as conn:
        if guild_id is None:
            rows = conn.execute("SELECT * FROM keyword_rules WHERE enabled = 1").fetchall()
        else:
            rows = conn.execute("SELECT * FROM keyword_rules WHERE guild_id = ? ORDER BY id DESC", (str(guild_id),)).fetchall()
    return [dict(r) for r in rows]


def create_keyword(guild_id, phrase, match_type, message_id, channel_id="", cooldown=10):
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO keyword_rules (guild_id, phrase, match_type, message_id, channel_id, cooldown, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
            (str(guild_id), phrase[:100], match_type, int(message_id), str(channel_id or ""), int(cooldown), now),
        )
        conn.commit()
        kid = cur.lastrowid
        row = conn.execute("SELECT * FROM keyword_rules WHERE id = ?", (kid,)).fetchone()
    return dict(row)


def get_keyword(rule_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM keyword_rules WHERE id = ?", (rule_id,)).fetchone()
    return dict(row) if row else None


def delete_keyword(rule_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM keyword_rules WHERE id = ?", (rule_id,))
        conn.commit()


def list_feeds(guild_id=None):
    with closing(connect()) as conn:
        if guild_id is None:
            rows = conn.execute("SELECT * FROM feeds").fetchall()
        else:
            rows = conn.execute("SELECT * FROM feeds WHERE guild_id = ? ORDER BY id DESC", (str(guild_id),)).fetchall()
    return [dict(r) for r in rows]


def create_feed(guild_id, kind, url, channel_id, message_id):
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO feeds (guild_id, kind, url, channel_id, message_id, last_seen, last_check, last_error, created_at) VALUES (?, ?, ?, ?, ?, '', 0, '', ?)",
            (str(guild_id), kind, url[:500], str(channel_id), int(message_id), now),
        )
        conn.commit()
        fid = cur.lastrowid
        row = conn.execute("SELECT * FROM feeds WHERE id = ?", (fid,)).fetchone()
    return dict(row)


def get_feed(feed_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM feeds WHERE id = ?", (feed_id,)).fetchone()
    return dict(row) if row else None


def update_feed_state(feed_id, last_seen, last_check, last_error=""):
    with closing(connect()) as conn:
        conn.execute(
            "UPDATE feeds SET last_seen = ?, last_check = ?, last_error = ? WHERE id = ?",
            (str(last_seen)[:300], int(last_check), str(last_error)[:200], feed_id),
        )
        conn.commit()


def delete_feed(feed_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
        conn.commit()


def list_stickies(guild_id=None):
    with closing(connect()) as conn:
        if guild_id is None:
            rows = conn.execute("SELECT * FROM stickies").fetchall()
        else:
            rows = conn.execute("SELECT * FROM stickies WHERE guild_id = ? ORDER BY id DESC", (str(guild_id),)).fetchall()
    return [dict(r) for r in rows]


def set_sticky(guild_id, channel_id, message_id, delay_seconds=5):
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            """
            INSERT INTO stickies (guild_id, channel_id, message_id, last_posted_id, delay_seconds, created_at)
            VALUES (?, ?, ?, '', ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                message_id = excluded.message_id,
                delay_seconds = excluded.delay_seconds
            """,
            (str(guild_id), str(channel_id), int(message_id), int(delay_seconds), now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM stickies WHERE channel_id = ?", (str(channel_id),)).fetchone()
    return dict(row)


def update_sticky_posted(channel_id, posted_id):
    with closing(connect()) as conn:
        conn.execute("UPDATE stickies SET last_posted_id = ? WHERE channel_id = ?", (str(posted_id), str(channel_id)))
        conn.commit()


def get_sticky(sticky_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM stickies WHERE id = ?", (sticky_id,)).fetchone()
    return dict(row) if row else None


def delete_sticky(sticky_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM stickies WHERE id = ?", (sticky_id,))
        conn.commit()
def list_trash(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT id, name, guild_id, deleted_at, updated_at FROM messages WHERE guild_id = ? AND deleted_at > 0 ORDER BY deleted_at DESC",
            (str(guild_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def restore_message(message_id):
    with closing(connect()) as conn:
        conn.execute("UPDATE messages SET deleted_at = 0 WHERE id = ?", (message_id,))
        conn.commit()
    return get_message(message_id)


def purge_message(message_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
        conn.execute("DELETE FROM versions WHERE message_id = ?", (message_id,))
        conn.execute("DELETE FROM schedules WHERE message_id = ?", (message_id,))
        conn.execute("DELETE FROM button_uses WHERE message_id = ?", (message_id,))
        conn.execute("DELETE FROM click_counts WHERE message_id = ?", (message_id,))
        conn.execute("DELETE FROM form_responses WHERE message_id = ?", (message_id,))
        conn.commit()


def log_audit(guild_id, user_id, action, detail=""):
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO audit_log (guild_id, user_id, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (str(guild_id or ""), str(user_id), str(action)[:60], str(detail)[:300], now),
        )
        conn.commit()


def list_audit(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE guild_id = ? ORDER BY created_at DESC LIMIT 100",
            (str(guild_id),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_server_settings(guild_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM server_settings WHERE guild_id = ?", (str(guild_id),)).fetchone()
    if not row:
        return {"guild_id": str(guild_id), "default_color": "#5865F2", "default_footer": "", "logo_url": "", "timezone": "UTC", "updated_at": 0}
    return dict(row)


def save_server_settings(guild_id, data):
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            """
            INSERT INTO server_settings (guild_id, default_color, default_footer, logo_url, timezone, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                default_color = excluded.default_color,
                default_footer = excluded.default_footer,
                logo_url = excluded.logo_url,
                timezone = excluded.timezone,
                updated_at = excluded.updated_at
            """,
            (
                str(guild_id),
                str(data.get("default_color") or "#5865F2")[:16],
                str(data.get("default_footer") or "")[:300],
                str(data.get("logo_url") or "")[:500],
                str(data.get("timezone") or "UTC")[:64],
                now,
            ),
        )
        conn.commit()
    return get_server_settings(guild_id)


def is_editor(guild_id, user_id):
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT 1 FROM guild_editors WHERE guild_id = ? AND user_id = ?",
            (str(guild_id), str(user_id)),
        ).fetchone()
    return row is not None


def list_editors(guild_id):
    with closing(connect()) as conn:
        rows = conn.execute("SELECT * FROM guild_editors WHERE guild_id = ? ORDER BY added_at DESC", (str(guild_id),)).fetchall()
    return [dict(r) for r in rows]


def add_editor(guild_id, user_id):
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO guild_editors (guild_id, user_id, added_at) VALUES (?, ?, ?)",
            (str(guild_id), str(user_id), now),
        )
        conn.commit()


def remove_editor(guild_id, user_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM guild_editors WHERE guild_id = ? AND user_id = ?", (str(guild_id), str(user_id)))
        conn.commit()


def delete_guild_data(guild_id):
    gid = str(guild_id)
    with closing(connect()) as conn:
        for tbl in (
            "messages", "templates", "schedules", "webhook_personas", "sequences",
            "form_responses", "automation_settings", "keyword_rules", "feeds",
            "stickies", "audit_log", "server_settings", "guild_editors",
        ):
            conn.execute(f"DELETE FROM {tbl} WHERE guild_id = ?", (gid,))
        conn.commit()
def create_share_link(token, message_id, expires_at, created_by):
    with closing(connect()) as conn:
        conn.execute(
            "INSERT INTO share_links (token, message_id, expires_at, created_by) VALUES (?, ?, ?, ?)",
            (token, message_id, int(expires_at), str(created_by)),
        )
        conn.commit()


def get_share_link(token):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM share_links WHERE token = ?", (token,)).fetchone()
    return dict(row) if row else None


def list_triggers(message_id):
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT id, message_id, guild_id, channel_id, created_at FROM trigger_urls WHERE message_id = ? ORDER BY id DESC",
            (message_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_trigger(message_id, guild_id, channel_id, token_hash):
    now = int(time.time())
    with closing(connect()) as conn:
        cur = conn.execute(
            "INSERT INTO trigger_urls (message_id, guild_id, channel_id, token_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (message_id, str(guild_id), str(channel_id), token_hash, now),
        )
        conn.commit()
        tid = cur.lastrowid
    return {"id": tid, "message_id": message_id, "guild_id": str(guild_id), "channel_id": str(channel_id), "created_at": now}


def get_trigger(trigger_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM trigger_urls WHERE id = ?", (trigger_id,)).fetchone()
    return dict(row) if row else None


def delete_trigger(trigger_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM trigger_urls WHERE id = ?", (trigger_id,))
        conn.commit()


def list_custom_commands(guild_id=None):
    with closing(connect()) as conn:
        if guild_id is None:
            rows = conn.execute("SELECT * FROM custom_commands").fetchall()
        else:
            rows = conn.execute("SELECT * FROM custom_commands WHERE guild_id = ? ORDER BY name", (str(guild_id),)).fetchall()
    return [dict(r) for r in rows]


def create_custom_command(guild_id, name, description, message_id):
    now = int(time.time())
    with closing(connect()) as conn:
        conn.execute(
            """
            INSERT INTO custom_commands (guild_id, name, description, message_id, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                description = excluded.description,
                message_id = excluded.message_id
            """,
            (str(guild_id), name[:32].lower(), description[:100], int(message_id), now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM custom_commands WHERE guild_id = ? AND name = ?", (str(guild_id), name[:32].lower())).fetchone()
    return dict(row)


def get_custom_command(cmd_id):
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM custom_commands WHERE id = ?", (cmd_id,)).fetchone()
    return dict(row) if row else None


def delete_custom_command(cmd_id):
    with closing(connect()) as conn:
        conn.execute("DELETE FROM custom_commands WHERE id = ?", (cmd_id,))
        conn.commit()


# ---------- Persistent schedule deliveries ----------

def _delivery_dict(row):
    d = dict(row)
    d["layout"] = json.loads(d.pop("layout_json"))
    d["replace_previous"] = bool(d["replace_previous"])
    return d


def materialize_and_advance_schedules(now, max_late_seconds, advance_fn):
    """Atomically materialize at most 1 latest occurrence per due schedule and advance schedules.next_run."""
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM schedules WHERE active = 1 AND next_run IS NOT NULL AND next_run <= ? ORDER BY next_run",
            (now,),
        ).fetchall()
        for r in rows:
            s = schedule_dict(r)
            msg = conn.execute("SELECT * FROM messages WHERE id = ? AND deleted_at = 0", (s["message_id"],)).fetchone()
            slot = int(s["next_run"])
            next_slot = slot
            new_date = s["run_date"]
            active = True

            if s["repeat"] == "once":
                next_slot = None
                active = False
            else:
                try:
                    cur_slot = slot
                    cur_date = s["run_date"]
                    # Jump forward past `now` in one pass, keeping `slot` as the latest missed slot <= now
                    for _ in range(10000):
                        nd, ns = advance_fn(cur_date, s["run_time"], s["tz"], s["repeat"], now, current_ts=cur_slot)
                        if ns is None or ns > now:
                            new_date, next_slot = nd, ns
                            break
                        slot = ns
                        cur_date = nd
                        cur_slot = ns
                except ValueError:
                    next_slot = None
                    active = False

            if msg and str(msg["guild_id"] or "") == s["guild_id"]:
                too_late = (now - slot) > max_late_seconds
                status = "skipped" if too_late else "pending"
                err = "Skipped: bot offline past delivery window" if too_late else None
                conn.execute(
                    """
                    INSERT OR IGNORE INTO schedule_deliveries (
                        schedule_id, scheduled_for, action, channel_id, message_name,
                        layout_json, replace_previous, schedule_revision, status,
                        retry_at, attempt_count, last_error, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        s["id"], slot, s["action"], s["channel_id"], msg["name"],
                        msg["layout_json"], 1 if s["replace_previous"] else 0,
                        int(r["schedule_revision"]) if "schedule_revision" in r.keys() else 1,
                        status, slot if not too_late else None, err, now, now,
                    ),
                )
            conn.execute(
                "UPDATE schedules SET next_run = ?, run_date = ?, active = ? WHERE id = ?",
                (next_slot, new_date, 1 if active else 0, s["id"]),
            )
        conn.commit()


def claim_due_deliveries(now, claim_token, claim_ttl=180):
    stale_before = now - claim_ttl
    with closing(connect()) as conn:
        conn.execute(
            """
            UPDATE schedule_deliveries
            SET status = 'processing', claim_token = ?, claimed_at = ?, updated_at = ?
            WHERE (status = 'pending' AND retry_at IS NOT NULL AND retry_at <= ?)
               OR (status = 'processing' AND claimed_at IS NOT NULL AND claimed_at < ?)
            """,
            (claim_token, now, now, now, stale_before),
        )
        rows = conn.execute(
            "SELECT * FROM schedule_deliveries WHERE status = 'processing' AND claim_token = ? ORDER BY scheduled_for",
            (claim_token,),
        ).fetchall()
        conn.commit()
    return [_delivery_dict(r) for r in rows]


def verify_claim(delivery_id, claim_token):
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT 1 FROM schedule_deliveries WHERE id = ? AND status = 'processing' AND claim_token = ?",
            (delivery_id, claim_token),
        ).fetchone()
    return row is not None


def renew_claim(delivery_id, claim_token, now):
    with closing(connect()) as conn:
        cur = conn.execute(
            "UPDATE schedule_deliveries SET claimed_at = ?, updated_at = ? WHERE id = ? AND status = 'processing' AND claim_token = ?",
            (now, now, delivery_id, claim_token),
        )
        conn.commit()
    return cur.rowcount > 0


def complete_delivery(delivery_id, schedule_id, claim_token, now, status_text):
    with closing(connect()) as conn:
        cur = conn.execute(
            """
            UPDATE schedule_deliveries
            SET status = 'sent', claim_token = NULL, last_error = NULL, updated_at = ?
            WHERE id = ? AND status = 'processing' AND claim_token = ?
            """,
            (now, delivery_id, claim_token),
        )
        if cur.rowcount > 0:
            conn.execute(
                "UPDATE schedules SET last_run = ?, last_status = ? WHERE id = ?",
                (now, status_text[:300], schedule_id),
            )
        conn.commit()
    return cur.rowcount > 0


def retry_or_fail_delivery(delivery_id, schedule_id, claim_token, now, next_retry_at, err_text, max_attempts=3, permanent=False):
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT attempt_count FROM schedule_deliveries WHERE id = ? AND status = 'processing' AND claim_token = ?",
            (delivery_id, claim_token),
        ).fetchone()
        if not row:
            return None
        attempts = int(row["attempt_count"]) + 1
        if permanent or attempts >= max_attempts:
            cur = conn.execute(
                """
                UPDATE schedule_deliveries
                SET status = 'failed', claim_token = NULL, attempt_count = ?, last_error = ?, updated_at = ?
                WHERE id = ? AND status = 'processing' AND claim_token = ?
                """,
                (attempts, err_text[:300], now, delivery_id, claim_token),
            )
            if cur.rowcount > 0:
                conn.execute(
                    "UPDATE schedules SET last_run = ?, last_status = ? WHERE id = ?",
                    (now, err_text[:300], schedule_id),
                )
            conn.commit()
            return "failed"
        conn.execute(
            """
            UPDATE schedule_deliveries
            SET status = 'pending', claim_token = NULL, claimed_at = NULL,
                retry_at = ?, attempt_count = ?, last_error = ?, updated_at = ?
            WHERE id = ? AND status = 'processing' AND claim_token = ?
            """,
            (next_retry_at, attempts, err_text[:300], now, delivery_id, claim_token),
        )
        conn.execute(
            "UPDATE schedules SET last_run = ?, last_status = ? WHERE id = ?",
            (now, f"Retry {attempts}/{max_attempts}: {err_text}"[:300], schedule_id),
        )
        conn.commit()
        return "retrying"


def list_guild_deliveries(guild_id, limit=25):
    with closing(connect()) as conn:
        rows = conn.execute(
            """
            SELECT d.id, d.schedule_id, d.scheduled_for, d.action, d.channel_id,
                   d.message_name, d.status, d.attempt_count, d.last_error, d.updated_at
            FROM schedule_deliveries d
            JOIN schedules s ON s.id = d.schedule_id
            WHERE s.guild_id = ?
            ORDER BY d.id DESC
            LIMIT ?
            """,
            (str(guild_id), int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]
