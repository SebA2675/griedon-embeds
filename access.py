import time

import discord
from fastapi import HTTPException

import db

CACHE_SECONDS = 60
_cache = {}


def invalidate_user(guild_id, user_id):
    _cache.pop((int(guild_id), str(user_id)), None)


def invalidate_guild(guild_id):
    gid = int(guild_id)
    for k in [k for k in _cache if k[0] == gid]:
        _cache.pop(k, None)


async def _get_perms(user_id, guild):
    key = (guild.id, str(user_id))
    now = time.time()
    hit = _cache.get(key)
    if hit and hit[1] > now:
        return hit[0]
    perms = {"admin": False, "editor": False, "webhooks": False}
    try:
        member = guild.get_member(int(user_id)) or await guild.fetch_member(int(user_id))
        if member is not None:
            gp = member.guild_permissions
            perms = {
                "admin": bool(gp.administrator),
                "editor": bool(db.is_editor(guild.id, user_id)),
                "webhooks": bool(gp.administrator or gp.manage_webhooks),
            }
    except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError, TypeError):
        perms = {"admin": False, "editor": False, "webhooks": False}
    _cache[key] = (perms, now + CACHE_SECONDS)
    return perms


async def is_admin(user_id, guild):
    perms = await _get_perms(user_id, guild)
    return bool(perms["admin"] or perms["editor"])


async def accessible_guilds(client, user_id, owner_id):
    allowed = set(db.list_allowed_ids())
    found = []
    for g in client.guilds:
        if user_id == owner_id:
            found.append(g)
        elif str(g.id) in allowed and await is_admin(user_id, g):
            r = db.get_active_restriction(g.id)
            if not r or r["level"] not in ("suspended", "blacklist"):
                found.append(g)
    return found


async def accessible_guilds_with_roles(client, user_id, owner_id):
    allowed = set(db.list_allowed_ids())
    found = []
    for g in client.guilds:
        if user_id == owner_id:
            found.append((g, "owner"))
        elif str(g.id) in allowed:
            perms = await _get_perms(user_id, g)
            if perms["admin"] or perms["editor"]:
                r = db.get_active_restriction(g.id)
                if not r or r["level"] not in ("suspended", "blacklist"):
                    found.append((g, "admin" if perms["admin"] else "editor"))
    return found


def _check_restriction(guild_id, user_id, owner_id):
    if user_id == owner_id:
        return
    r = db.get_active_restriction(guild_id)
    if r and r["level"] in ("suspended", "blacklist"):
        detail = f"This server is {r['level']}"
        if r.get("reason"):
            detail += f": {r['reason']}"
        raise HTTPException(403, detail)


def _resolve_approved_guild(client, user_id, owner_id, guild_id):
    try:
        guild = client.get_guild(int(guild_id))
    except (TypeError, ValueError):
        raise HTTPException(400, "Bad server id")
    if guild is None:
        raise HTTPException(404, "Server not found")
    _check_restriction(guild.id, user_id, owner_id)
    if user_id != owner_id:
        approved = str(guild.id) in set(db.list_allowed_ids())
        if not approved:
            raise HTTPException(403, "This server is not approved")
    return guild


async def require_guild(client, user_id, owner_id, guild_id):
    guild = _resolve_approved_guild(client, user_id, owner_id, guild_id)
    if user_id != owner_id and not await is_admin(user_id, guild):
        raise HTTPException(403, "You need to be an Administrator or Editor of that server")
    return guild


async def require_discord_admin(client, user_id, owner_id, guild_id):
    guild = _resolve_approved_guild(client, user_id, owner_id, guild_id)
    if user_id != owner_id:
        perms = await _get_perms(user_id, guild)
        if not perms["admin"]:
            raise HTTPException(403, "Only Discord Administrators can perform this action")
    return guild


async def require_webhook_perm(client, user_id, owner_id, guild_id):
    guild = _resolve_approved_guild(client, user_id, owner_id, guild_id)
    if user_id != owner_id:
        perms = await _get_perms(user_id, guild)
        if not perms["webhooks"]:
            raise HTTPException(403, "You need Administrator or Manage Webhooks permission")
    return guild
