import asyncio
import math
import secrets
import time

import discord
from fastapi import HTTPException

import automation
import backup
import db
import timeutil
import webhooks
from routes import SAFE_MENTIONS, check_form_channels, find_channel, make_view

CHECK_SECONDS = 30
MAX_LATE_SECONDS = 3600
CLAIM_TTL_SECONDS = 180
DISCORD_REQ_TIMEOUT = 45.0
MAX_ATTEMPTS = 3

_tick_lock = asyncio.Lock()


async def delete_previous(client, message):
    try:
        channel = client.get_channel(int(message["channel_id"]))
        if channel is None:
            return
        target = await asyncio.wait_for(
            channel.fetch_message(int(message["posted_message_id"])),
            timeout=DISCORD_REQ_TIMEOUT,
        )
        await asyncio.wait_for(target.delete(), timeout=DISCORD_REQ_TIMEOUT)
    except (discord.HTTPException, asyncio.TimeoutError, ValueError, TypeError):
        pass


class _PermanentFailure(Exception):
    pass


async def _deliver_one(client, d, claim_token):
    if not db.verify_claim(d["id"], claim_token):
        return None  # Lost claim; do not touch external Discord API

    msg = db.get_message(d["message_id"])
    if not msg:
        raise _PermanentFailure("Failed: the message was deleted")

    guild_id = str(msg["guild_id"] or "")
    r = db.get_active_restriction(guild_id)
    if r and r["level"] in ("restricted", "suspended", "blacklist"):
        raise _PermanentFailure(f"Skipped: server is {r['level']}")
    guild = client.get_guild(int(guild_id)) if guild_id.isdigit() else None
    if guild is None:
        raise _PermanentFailure("Failed: the bot is not in that server any more")

    try:
        check_form_channels(d["layout"], guild)
    except HTTPException as err:
        raise _PermanentFailure("Failed: " + str(err.detail)[:200])

    view = make_view(d["layout"], msg["id"])

    if d["action"] == "post":
        try:
            channel = find_channel(client, guild_id, d["channel_id"])
        except HTTPException as err:
            raise _PermanentFailure("Failed: " + str(err.detail)[:200])

        if d["replace_previous"] and msg["posted_message_id"]:
            await delete_previous(client, msg)
            if not db.renew_claim(d["id"], claim_token, int(time.time())):
                return None

        if not db.verify_claim(d["id"], claim_token):
            return None

        sent = await asyncio.wait_for(
            channel.send(**view, allowed_mentions=SAFE_MENTIONS),
            timeout=DISCORD_REQ_TIMEOUT,
        )
        db.set_posted(msg["id"], guild_id, str(channel.id), str(sent.id))
    else:
        if not msg["posted_message_id"]:
            raise _PermanentFailure("Failed: this message hasn't been posted yet")
        try:
            channel = find_channel(client, guild_id, msg["channel_id"])
        except HTTPException as err:
            raise _PermanentFailure("Failed: " + str(err.detail)[:200])

        if not db.verify_claim(d["id"], claim_token):
            return None

        if msg["webhook_id"]:
            await asyncio.wait_for(
                webhooks.edit(client, channel, msg["webhook_id"], msg["posted_message_id"], view, SAFE_MENTIONS),
                timeout=DISCORD_REQ_TIMEOUT,
            )
        else:
            target = await asyncio.wait_for(
                channel.fetch_message(int(msg["posted_message_id"])),
                timeout=DISCORD_REQ_TIMEOUT,
            )
            await asyncio.wait_for(
                target.edit(**view, allowed_mentions=SAFE_MENTIONS),
                timeout=DISCORD_REQ_TIMEOUT,
            )

    db.add_version(msg["id"], d["message_name"], d["layout"])
    return "OK"


async def tick(client):
    async with _tick_lock:
        now = int(time.time())
        await asyncio.to_thread(db.materialize_and_advance_schedules, now, MAX_LATE_SECONDS, timeutil.advance)
        claim_token = secrets.token_hex(16)
        deliveries = await asyncio.to_thread(db.claim_due_deliveries, now, claim_token, CLAIM_TTL_SECONDS)

        for d in deliveries:
            cur_now = int(time.time())
            try:
                res = await _deliver_one(client, d, claim_token)
                if res is not None:
                    await asyncio.to_thread(db.complete_delivery, d["id"], d["schedule_id"], claim_token, cur_now, "OK")
                    print(f"Schedule {d['schedule_id']} delivery {d['id']}: OK")
            except _PermanentFailure as err:
                await asyncio.to_thread(
                    db.retry_or_fail_delivery, d["id"], d["schedule_id"], claim_token,
                    cur_now, None, str(err), MAX_ATTEMPTS, True,
                )
                print(f"Schedule {d['schedule_id']} delivery {d['id']}: {err}")
            except (discord.NotFound, discord.Forbidden) as err:
                msg = f"Failed: Discord refused it ({str(err)[:150]})"
                await asyncio.to_thread(
                    db.retry_or_fail_delivery, d["id"], d["schedule_id"], claim_token,
                    cur_now, None, msg, MAX_ATTEMPTS, True,
                )
                print(f"Schedule {d['schedule_id']} delivery {d['id']}: {msg}")
            except (discord.HTTPException, asyncio.TimeoutError) as err:
                base_delay = 60 * (3 ** int(d.get("attempt_count") or 0))
                ra = getattr(err, "retry_after", None)
                if ra is not None:
                    try:
                        base_delay = max(math.ceil(float(ra)), base_delay)
                    except (TypeError, ValueError):
                        pass
                next_retry = cur_now + base_delay
                msg = "Timed out waiting for Discord (ambiguous outcome)" if isinstance(err, asyncio.TimeoutError) else f"Discord error ({str(err)[:120]})"
                state = await asyncio.to_thread(
                    db.retry_or_fail_delivery, d["id"], d["schedule_id"], claim_token,
                    cur_now, next_retry, msg, MAX_ATTEMPTS, False,
                )
                print(f"Schedule {d['schedule_id']} delivery {d['id']}: {state} ({msg})")
            except Exception as err:
                msg = f"Unexpected error: {type(err).__name__}: {str(err)[:120]}"
                await asyncio.to_thread(
                    db.retry_or_fail_delivery, d["id"], d["schedule_id"], claim_token,
                    cur_now, cur_now + 60, msg, MAX_ATTEMPTS, False,
                )
                print(f"Schedule {d['schedule_id']} delivery {d['id']}: {msg}")


_last_cleanup = 0.0


async def maybe_cleanup():
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < 86400:
        return
    _last_cleanup = now
    removed = await asyncio.to_thread(db.cleanup)
    if removed:
        print(f"Cleanup: removed {removed} leftover rows")


async def _feeds_loop(client):
    await client.wait_until_ready()
    while not client.is_closed():
        try:
            await automation.check_feeds(client)
        except Exception as err:
            print("Feeds error:", type(err).__name__)
        await asyncio.sleep(60)


async def _backup_loop(client):
    await client.wait_until_ready()
    while not client.is_closed():
        try:
            await backup.maybe_backup()
        except Exception as err:
            print("Backup error:", type(err).__name__)
        await asyncio.sleep(300)


async def run_loop(client):
    await client.wait_until_ready()
    print("Scheduler started.")
    asyncio.create_task(_feeds_loop(client))
    asyncio.create_task(_backup_loop(client))

    while not client.is_closed():
        try:
            await tick(client)
        except Exception as err:
            print("Scheduler error:", err)
        try:
            await maybe_cleanup()
        except Exception as err:
            print("Cleanup error:", type(err).__name__)
        await asyncio.sleep(CHECK_SECONDS)
