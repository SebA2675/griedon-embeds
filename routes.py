import asyncio
import hmac
import json
import re
import time
from typing import Annotated, Literal, Optional, Union

import discord
import csv
import hashlib
import secrets
import aiohttp
import io
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

import access
import automation
import builder
import db
import timeutil
import variables
import webhooks

MAX_PER_GUILD = 200
MAX_TEMPLATES = 100
MAX_IMPORT_ITEMS = 100
MAX_IMPORT_BYTES = 3000000
MAX_SCHEDULES_PER_MESSAGE = 20
MAX_SCHEDULES_PER_GUILD = 100

SAFE_MENTIONS = discord.AllowedMentions(
    everyone=False,
    roles=True,
    users=True,
    replied_user=False
)
MAX_PERSONAS = 25
MAX_SEQUENCES = 50


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MessageIn(StrictModel):
    name: str
    layout: dict


class MessageUpdateIn(StrictModel):
    name: str
    layout: dict
    version: StrictInt


class SendIn(StrictModel):
    guild_id: str
    channel_id: str
    variables: dict[str, str] = Field(default_factory=dict)
    thread_name: str = ""
    silent: StrictBool = False
    suppress_embeds: StrictBool = False
    publish: StrictBool = False
    ping_role_id: str = ""
    extra_channel_ids: list[str] = Field(default_factory=list, max_length=10)


class ScheduleToggleIn(StrictModel):
    active: StrictBool


class WebhookCreateIn(StrictModel):
    name: str


class AutomationIn(StrictModel):
    welcome_enabled: StrictBool = False
    welcome_channel_id: str = ""
    welcome_message_id: StrictInt = 0
    goodbye_enabled: StrictBool = False
    goodbye_channel_id: str = ""
    goodbye_message_id: StrictInt = 0


class KeywordIn(StrictModel):
    phrase: str
    match_type: Literal["contains", "exact", "starts"] = "contains"
    message_id: StrictInt
    channel_id: str = ""
    cooldown: StrictInt = Field(default=10, ge=1, le=86400)


class FeedIn(StrictModel):
    kind: Literal["rss", "youtube", "reddit"] = "rss"
    url: str
    channel_id: str
    message_id: StrictInt


class ServerSettingsIn(StrictModel):
    default_color: str = "#5865F2"
    default_footer: str = ""
    logo_url: str = ""
    timezone: str = "UTC"


class EditorIn(StrictModel):
    user_id: str


class ImportLinkIn(StrictModel):
    url: str


class TriggerCreateIn(StrictModel):
    channel_id: str


class CopyToIn(StrictModel):
    target_guild_id: str


class CustomCmdIn(StrictModel):
    name: str
    description: str = "Reply with a saved message"
    message_id: StrictInt

class BulkReplaceIn(StrictModel):
    find: str
    replace: str = ""

class StickyIn(StrictModel):
    channel_id: str
    message_id: StrictInt
    delay_seconds: StrictInt = Field(default=5, ge=3, le=60)

class ResponseDecideIn(StrictModel):
    decision: Literal["accepted", "denied"]
    role_id: str = ""
    dm_text: str = Field(default="", max_length=1500)


class UpdateIn(StrictModel):
    variables: dict[str, str] = Field(default_factory=dict)


class SequenceIn(StrictModel):
    name: str
    message_ids: list[StrictInt] = Field(min_length=1, max_length=10)


class SequencePostIn(StrictModel):
    channel_id: str


class AccessRequestIn(StrictModel):
    guild_id: str
    guild_name: str
    username: str


class AllowIn(StrictModel):
    guild_id: str
    name: str = ""


class RestrictIn(StrictModel):
    level: str  # warning | restricted | suspended | blacklist
    reason: str = ""
    internal_notes: str = ""
    expires_hours: int = 0
    leave_guild: bool = False


class PlatformSettingsIn(StrictModel):
    registration_mode: str = "open"
    maintenance_mode: bool = False
    global_notice: str = ""


class ImportIn(StrictModel):
    data: dict


class ScheduleIn(StrictModel):
    action: str
    channel_id: str = ""
    run_date: str
    run_time: str
    tz: str
    repeat: str = "once"
    replace_previous: bool = False


class PersonaIn(StrictModel):
    name: str
    avatar_url: str = ""


class HookSendIn(StrictModel):
    guild_id: str
    channel_id: str
    persona_id: int
    variables: dict[str, str] = Field(default_factory=dict)


ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
EMOJI_NAME_RE = re.compile(r"^\w{1,32}$")
VAR_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def check_id(v: str, what: str = "id") -> str:
    if not isinstance(v, str) or not ID_RE.fullmatch(v):
        raise ValueError(f"Invalid {what} id")
    return v


def check_https(v: str, what: str = "Link") -> str:
    if not isinstance(v, str):
        raise ValueError(f"{what} must be text")
    if len(v) > 2000:
        raise ValueError(f"{what} is too long")
    if v and not v.startswith("https://"):
        raise ValueError(f"{what} must start with https://")
    return v


def check_digits(v: Optional[str], what: str = "id") -> str:
    if v is None or v == "":
        return ""
    if not isinstance(v, str) or not v.isdigit() or len(v) > 25:
        raise ValueError(f"Invalid {what}")
    return v


class EmojiModel(StrictModel):
    id: str
    name: str
    animated: StrictBool = False

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        if not isinstance(v, str) or not v.isdigit() or len(v) > 25:
            raise ValueError("Invalid emoji")
        return v

    @field_validator("name")
    @classmethod
    def valid_name(cls, v):
        if not isinstance(v, str) or not EMOJI_NAME_RE.fullmatch(v):
            raise ValueError("Invalid emoji")
        return v


class LinkAction(StrictModel):
    type: Literal["link"]
    url: str = ""

    @field_validator("url")
    @classmethod
    def valid_url(cls, v):
        return check_https(v, "Link")


class ReplyAction(StrictModel):
    type: Literal["reply"]
    reply_id: str = ""

    @field_validator("reply_id")
    @classmethod
    def valid_ref(cls, v):
        return "" if v == "" else check_id(v, "reply")


class FormAction(StrictModel):
    type: Literal["form"]
    form_id: str = ""

    @field_validator("form_id")
    @classmethod
    def valid_ref(cls, v):
        return "" if v == "" else check_id(v, "form")


class RoleAction(StrictModel):
    type: Literal["role"]
    role_id: str = ""
    mode: Literal["toggle", "add", "remove"] = "toggle"

    @field_validator("role_id")
    @classmethod
    def valid_role(cls, v):
        return check_digits(v, "role")


class PageAction(StrictModel):
    type: Literal["page"]
    page_index: StrictInt = Field(default=0, ge=-2, le=24)


ActionModel = Annotated[Union[LinkAction, ReplyAction, FormAction, RoleAction, PageAction], Field(discriminator="type")]
OptionActionModel = Annotated[Union[ReplyAction, FormAction, RoleAction, PageAction], Field(discriminator="type")]


class RuleMixin(StrictModel):
    allowed_roles: list[str] = Field(default_factory=list, max_length=10)
    cooldown: StrictInt = Field(default=0, ge=0, le=86400)
    once: StrictBool = False
    max_uses: StrictInt = Field(default=0, ge=0, le=1000000)
    expires_at: StrictInt = Field(default=0, ge=0)

    @field_validator("allowed_roles")
    @classmethod
    def valid_roles(cls, v):
        for r in v:
            if not isinstance(r, str) or not r.isdigit() or len(r) > 25:
                raise ValueError("Invalid role")
        return v


class ButtonModel(RuleMixin):
    id: str
    label: str = Field(default="", max_length=80)
    style: Literal["grey", "blue", "green", "red"] = "grey"
    emoji: Optional[EmojiModel] = None
    action: ActionModel
    actions: list[ActionModel] = Field(default_factory=list, max_length=5)

    @model_validator(mode="before")
    @classmethod
    def legacy_link(cls, data):
        if isinstance(data, dict) and "action" not in data and "url" in data:
            copy = dict(data)
            copy["action"] = {"type": "link", "url": copy.pop("url") or ""}
            return copy
        return data

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "button")


class DropdownOptionModel(RuleMixin):
    id: str
    label: str = Field(default="", max_length=100)
    description: str = Field(default="", max_length=100)
    emoji: Optional[EmojiModel] = None
    action: OptionActionModel
    actions: list[OptionActionModel] = Field(default_factory=list, max_length=5)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "option")


class TextBlock(StrictModel):
    id: str
    type: Literal["text"]
    content: str = Field(default="", max_length=4000)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")


class SectionBlock(StrictModel):
    id: str
    type: Literal["section"]
    content: str = Field(default="", max_length=4000)
    side: Literal["button", "thumbnail"] = "button"
    button: Optional[ButtonModel] = None
    image: str = ""

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")

    @field_validator("image")
    @classmethod
    def valid_image(cls, v):
        return check_https(v, "Thumbnail link")

    @model_validator(mode="after")
    def check_side(self):
        if self.side == "button" and self.button is None:
            raise ValueError("Section button is missing")
        return self


class ImagesBlock(StrictModel):
    id: str
    type: Literal["images"]
    urls: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")

    @field_validator("urls")
    @classmethod
    def valid_urls(cls, v):
        return [check_https(u, "Image link") for u in v]


class DividerBlock(StrictModel):
    id: str
    type: Literal["divider"]
    spacing: Literal["small", "large"] = "small"
    line: StrictBool = True

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")


class ButtonRowBlock(StrictModel):
    id: str
    type: Literal["button_row"]
    buttons: list[ButtonModel] = Field(default_factory=list, max_length=5)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")


class DropdownBlock(StrictModel):
    id: str
    type: Literal["dropdown"]
    placeholder: str = Field(default="", max_length=150)
    min_values: StrictInt = Field(default=1, ge=1, le=25)
    max_values: StrictInt = Field(default=1, ge=1, le=25)
    options: list[DropdownOptionModel] = Field(default_factory=list, max_length=25)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")


ChildBlock = Annotated[
    Union[TextBlock, SectionBlock, ImagesBlock, DividerBlock, ButtonRowBlock, DropdownBlock],
    Field(discriminator="type"),
]


class BoxBlock(StrictModel):
    id: str
    type: Literal["box"]
    accent: str = "#5865F2"
    children: list[ChildBlock] = Field(default_factory=list, max_length=40)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "part")

    @field_validator("accent")
    @classmethod
    def valid_accent(cls, v):
        if not isinstance(v, str) or not HEX_RE.fullmatch(v):
            raise ValueError("Invalid box colour")
        return v


TopBlock = Annotated[
    Union[TextBlock, SectionBlock, ImagesBlock, DividerBlock, ButtonRowBlock, DropdownBlock, BoxBlock],
    Field(discriminator="type"),
]


class EmbedFieldModel(StrictModel):
    id: str
    name: str = Field(default="", max_length=256)
    value: str = Field(default="", max_length=1024)
    inline: StrictBool = False

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "field")


class EmbedModel(StrictModel):
    id: str
    title: str = Field(default="", max_length=256)
    description: str = Field(default="", max_length=4096)
    color: str = "#5865F2"
    url: str = ""
    author_name: str = Field(default="", max_length=256)
    author_url: str = ""
    author_icon: str = ""
    image: str = ""
    thumbnail: str = ""
    footer_text: str = Field(default="", max_length=2048)
    footer_icon: str = ""
    timestamp: StrictBool = False
    fields: list[EmbedFieldModel] = Field(default_factory=list, max_length=25)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "embed")

    @field_validator("color")
    @classmethod
    def valid_color(cls, v):
        if not isinstance(v, str) or not HEX_RE.fullmatch(v):
            raise ValueError("Invalid embed colour")
        return v

    @field_validator("url", "author_url", "author_icon", "image", "thumbnail", "footer_icon")
    @classmethod
    def valid_links(cls, v):
        return check_https(v, "Embed link")


class ReplyModel(StrictModel):
    id: str
    name: str = Field(default="", max_length=100)
    blocks: list[TopBlock] = Field(default_factory=list, max_length=40)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "reply")


class FormFieldModel(StrictModel):
    id: str
    label: str = Field(default="", max_length=45)
    style: Literal["short", "paragraph"] = "short"
    placeholder: str = Field(default="", max_length=100)
    required: StrictBool = True
    min_length: StrictInt = Field(default=0, ge=0, le=4000)
    max_length: StrictInt = Field(default=600, ge=1, le=4000)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "question")


class FormModel(StrictModel):
    id: str
    name: str = Field(default="", max_length=100)
    title: str = Field(default="", max_length=45)
    channel_id: str = ""
    thanks: str = Field(default="", max_length=1900)
    accept_role_id: str = ""
    accept_dm: str = Field(default="", max_length=1500)
    deny_dm: str = Field(default="", max_length=1500)
    fields: list[FormFieldModel] = Field(default_factory=list, max_length=5)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "form")

    @field_validator("channel_id")
    @classmethod
    def valid_chan(cls, v):
        return check_digits(v, "channel")


def count_v2_components(blocks) -> int:
    total = 0
    for b in blocks:
        total += 1
        if b.type == "box":
            total += count_v2_components(b.children)
        elif b.type == "button_row":
            total += len(b.buttons)
        elif b.type == "dropdown":
            total += 1
        elif b.type == "section":
            total += 2
    return total


def count_v2_chars(blocks) -> int:
    total = 0
    for b in blocks:
        if b.type in ("text", "section"):
            total += len(b.content)
        elif b.type == "box":
            total += count_v2_chars(b.children)
    return total


def check_v2_limits(blocks, label: str):
    if count_v2_components(blocks) > 40:
        raise ValueError(f"{label} cannot have more than 40 components")
    if count_v2_chars(blocks) > 4000:
        raise ValueError(f"{label} cannot have more than 4000 text characters")


class PageModel(StrictModel):
    id: str
    name: str = Field(default="", max_length=100)
    blocks: list[TopBlock] = Field(default_factory=list, max_length=40)
    content: str = Field(default="", max_length=2000)
    embeds: list[EmbedModel] = Field(default_factory=list, max_length=10)

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "page")


class VariableModel(StrictModel):
    id: str
    name: str
    default: str = ""

    @field_validator("id")
    @classmethod
    def valid_id(cls, v):
        return check_id(v, "variable")

    @field_validator("name")
    @classmethod
    def valid_name(cls, v):
        if not isinstance(v, str) or not VAR_NAME_RE.fullmatch(v):
            raise ValueError("Variable name must be 1-32 chars, letters/numbers/underscore only")
        return v


class LayoutModel(StrictModel):
    kind: Literal["layout", "classic"] = "layout"
    guild_id: Optional[str] = ""
    blocks: list[TopBlock] = Field(default_factory=list, max_length=40)
    content: str = Field(default="", max_length=2000)
    embeds: list[EmbedModel] = Field(default_factory=list, max_length=10)
    replies: list[ReplyModel] = Field(default_factory=list, max_length=25)
    forms: list[FormModel] = Field(default_factory=list, max_length=25)
    variables: list[VariableModel] = Field(default_factory=list, max_length=20)
    pages: list[PageModel] = Field(default_factory=list, max_length=25)

    @field_validator("guild_id")
    @classmethod
    def valid_guild(cls, v):
        return check_digits(v, "server id")

    @model_validator(mode="after")
    def check_limits(self):
        if self.kind == "classic":
            if len(self.blocks) > 5:
                raise ValueError("Max 5 rows of buttons and dropdowns")
            for b in self.blocks:
                if b.type not in ("button_row", "dropdown"):
                    raise ValueError("Classic messages only support buttons and dropdowns")
            total = sum(
                len(e.title)
                + len(e.description)
                + len(e.author_name)
                + len(e.footer_text)
                + sum(len(f.name) + len(f.value) for f in e.fields)
                for e in self.embeds
            )
            if total > 6000:
                raise ValueError("Embeds cannot exceed 6000 characters in total")
        else:
            check_v2_limits(self.blocks, "Main message")
        for r in self.replies:
            check_v2_limits(r.blocks, f'Reply "{r.name or r.id}"')
        for pg in self.pages:
            if self.kind != "classic":
                check_v2_limits(pg.blocks, f'Page "{pg.name or pg.id}"')
        return self


def bad(msg):
    raise HTTPException(400, msg)


def v_url(x, what):
    try:
        check_https(x, what)
    except ValueError as err:
        bad(str(err))


def check_layout(layout):
    if not isinstance(layout, dict):
        bad("layout must be an object")
    if len(json.dumps(layout)) > 200000:
        bad("Message is too large")
    try:
        LayoutModel.model_validate(layout)
    except ValidationError as err:
        first = err.errors()[0]
        msg = first.get("msg", "Invalid message layout")
        if msg.startswith("Value error, "):
            msg = msg[13:]
        loc = ".".join(str(x) for x in first.get("loc", []))
        bad(f"{msg} ({loc})" if loc else msg)


def clean_name(name):
    return str(name).strip()[:100] or "Untitled message"


def strip_guild_refs(x):
    if isinstance(x, list):
        for item in x:
            strip_guild_refs(item)
    elif isinstance(x, dict):
        if "role_id" in x:
            x["role_id"] = ""
        if "allowed_roles" in x:
            x["allowed_roles"] = []
        if "fields" in x and "channel_id" in x:
            x["channel_id"] = ""
        for value in x.values():
            strip_guild_refs(value)


def make_view(layout, message_id, page_index=0):
    try:
        return builder.build_payload(layout, message_id, page_index=page_index)
    except ValueError as err:
        raise HTTPException(400, str(err))


def channel_missing_perms(channel):
    perms = channel.permissions_for(channel.guild.me)
    missing = []
    if not perms.view_channel:
        missing.append("View Channel")
    if isinstance(channel, discord.Thread):
        if not perms.send_messages_in_threads:
            missing.append("Send Messages in Threads")
    elif isinstance(channel, discord.ForumChannel):
        if not perms.create_public_threads:
            missing.append("Create Public Threads")
        if not perms.send_messages_in_threads:
            missing.append("Send Messages in Threads")
    else:
        if not perms.send_messages:
            missing.append("Send Messages")
    if not perms.embed_links:
        missing.append("Embed Links")
    return missing


def find_channel(client, guild_id, channel_id):
    try:
        channel = client.get_channel(int(channel_id))
    except (TypeError, ValueError):
        raise HTTPException(400, "Bad channel id")

    allowed_types = (discord.TextChannel, discord.Thread, discord.ForumChannel)
    if not isinstance(channel, allowed_types) or str(channel.guild.id) != str(guild_id):
        raise HTTPException(404, "Channel not found")

    perms = channel.permissions_for(channel.guild.me)
    if isinstance(channel, discord.Thread):
        ok = perms.view_channel and perms.send_messages_in_threads
    elif isinstance(channel, discord.ForumChannel):
        ok = perms.view_channel and perms.create_public_threads and perms.send_messages_in_threads
    else:
        ok = perms.view_channel and perms.send_messages

    if not ok:
        missing = channel_missing_perms(channel)
        raise HTTPException(403, "Missing permission(s) in #" + channel.name + ": " + ", ".join(missing))

    return channel


def check_form_channels(layout, guild):
    for form in layout.get("forms", []):
        cid = str(form.get("channel_id", ""))
        if not cid.isdigit() or guild.get_channel(int(cid)) is None:
            name = form.get("name", "")
            raise HTTPException(400, f'Form "{name}" sends answers to a channel outside this server')


def discord_error(err):
    return HTTPException(400, "Discord refused the message: " + str(err)[:300])


def make_router(require_user, get_client, owner_id):
    router = APIRouter()

    async def user_guild(uid, guild_id):
        return await access.require_guild(get_client(), uid, owner_id, guild_id)

    async def require_discord_admin(uid, guild_id):
        return await access.require_discord_admin(get_client(), uid, owner_id, guild_id)

    async def require_webhook_perm(uid, guild_id):
        return await access.require_webhook_perm(get_client(), uid, owner_id, guild_id)

    async def load_message(message_id, uid):
        found = db.get_message(message_id)
        if not found:
            raise HTTPException(404, "Message not found")
        if found["guild_id"]:
            await user_guild(uid, found["guild_id"])
        elif uid != owner_id:
            raise HTTPException(403, "You can't open this message")
        return found

    def require_owner_user(authorization):
        uid = require_user(authorization)
        if uid != owner_id:
            raise HTTPException(403, "Only the bot owner can do this")
        return uid

    # ----- Messages -----

    @router.get("/messages")
    async def list_all(authorization: str = Header(default=None)):
        uid = require_user(authorization)
        if uid == owner_id:
            return db.list_messages(None)
        mine = await access.accessible_guilds(get_client(), uid, owner_id)
        return db.list_messages([str(g.id) for g in mine])

    @router.post("/messages")
    async def create(body: MessageIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        check_layout(body.layout)
        gid = str(body.layout.get("guild_id") or "")
        await user_guild(uid, gid)
        if db.count_messages(gid) >= MAX_PER_GUILD:
            raise HTTPException(400, "This server has reached the limit of saved messages")
        return db.create_message(clean_name(body.name), body.layout, gid)

    @router.get("/messages/{message_id}")
    async def read_one(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        return await load_message(message_id, uid)

    @router.put("/messages/{message_id}")
    async def save(message_id: int, body: MessageUpdateIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        check_layout(body.layout)
        gid = str(body.layout.get("guild_id") or found["guild_id"] or "")
        await user_guild(uid, gid)
        status, result = await asyncio.to_thread(
            db.update_message_checked, message_id, clean_name(body.name), body.layout, gid, body.version
        )
        if status == "not_found":
            raise HTTPException(404, "Message not found")
        if status == "conflict":
            return JSONResponse(
                {"detail": "Message was modified by someone else.", "current": result},
                status_code=409,
            )
        return result

    @router.delete("/messages/{message_id}")
    async def remove(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        found = db.get_message(message_id)
        db.delete_message(message_id)
        if found:
            db.log_audit(found["guild_id"], uid, "trash", f"Moved '{found['name']}' to trash")
        return {"deleted": True}

    # ----- Servers -----

    @router.get("/guilds")
    async def guilds(authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await access.accessible_guilds_with_roles(get_client(), uid, owner_id)
        stats = await asyncio.to_thread(db.guild_summary_stats)
        out = []
        for g, role in found:
            gid = str(g.id)
            st = stats.get(gid, {"count": 0, "last_edit": 0})
            out.append({
                "id": gid,
                "name": g.name,
                "icon_url": str(g.icon.url) if g.icon else "",
                "message_count": st["count"],
                "last_edit": st["last_edit"],
                "access_role": role,
                "member_count": getattr(g, "member_count", 0) or 0,
            })
        return out

    @router.get("/guilds/{guild_id}/overview")
    async def guild_overview(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        overview = await asyncio.to_thread(db.guild_overview_stats, guild.id)
        bk = await asyncio.to_thread(db.get_server_settings, guild.id)
        me = guild.me
        missing_perms = []
        if me:
            gp = me.guild_permissions
            if not gp.view_channel:
                missing_perms.append("View Channels")
            if not gp.send_messages:
                missing_perms.append("Send Messages")
            if not gp.embed_links:
                missing_perms.append("Embed Links")
            if not gp.manage_webhooks:
                missing_perms.append("Manage Webhooks")
            if not gp.manage_roles:
                missing_perms.append("Manage Roles")
        overview["guild"] = {
            "id": str(guild.id),
            "name": guild.name,
            "icon_url": str(guild.icon.url) if guild.icon else "",
            "member_count": getattr(guild, "member_count", 0) or 0,
            "missing_perms": missing_perms,
        }
        overview["brand_kit_configured"] = bool(bk and (bk.get("default_footer") or bk.get("updated_at")))
        return overview

    @router.get("/guilds/{guild_id}/members")
    async def guild_members(guild_id: str, q: str = "", authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await access.require_discord_admin(get_client(), uid, owner_id, guild_id)
        query = q.strip().lower()
        out = []
        for m in guild.members:
            if m.bot:
                continue
            uname = (m.name or "").lower()
            dname = (m.display_name or "").lower()
            if query and query not in uname and query not in dname and query not in str(m.id):
                continue
            out.append({
                "id": str(m.id),
                "username": m.name,
                "display_name": m.display_name,
                "avatar_url": str(m.display_avatar.url) if m.display_avatar else "",
            })
            if len(out) >= 25:
                break
        return out

    @router.get("/guilds/{guild_id}/channels")
    async def channels(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        result = []
        for ch in guild.text_channels:
            perms = ch.permissions_for(guild.me)
            if perms.view_channel and perms.send_messages:
                category = ch.category.name if ch.category else None
                kind = "news" if ch.is_news() else "text"
                result.append({"id": str(ch.id), "name": ch.name, "category": category, "type": kind})
        for fc in getattr(guild, "forums", []):
            perms = fc.permissions_for(guild.me)
            if perms.view_channel and perms.create_public_threads and perms.send_messages_in_threads:
                category = fc.category.name if fc.category else None
                result.append({"id": str(fc.id), "name": fc.name + " (Forum)", "category": category, "type": "forum"})
        for th in guild.threads:
            if th.archived:
                continue
            perms = th.permissions_for(guild.me)
            if perms.view_channel and perms.send_messages_in_threads:
                parent = th.parent.name if th.parent else "Thread"
                result.append({"id": str(th.id), "name": th.name + " (Thread)", "category": parent, "type": "thread"})
        return result

    @router.get("/guilds/{guild_id}/channels/{channel_id}/permissions")
    async def channel_permissions(guild_id: str, channel_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        ch = get_client().get_channel(int(channel_id)) if channel_id.isdigit() else None
        if ch is None or str(ch.guild.id) != str(guild.id):
            raise HTTPException(404, "Channel not found")
        perms = ch.permissions_for(guild.me)
        missing = channel_missing_perms(ch)
        return {
            "ok": len(missing) == 0,
            "missing": missing,
            "can_webhook": bool(perms.manage_webhooks),
            "is_news": bool(isinstance(ch, discord.TextChannel) and ch.is_news()),
            "is_forum": isinstance(ch, discord.ForumChannel),
        }

    @router.get("/guilds/{guild_id}/channels/{channel_id}/webhooks")
    async def list_channel_webhooks(guild_id: str, channel_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await require_webhook_perm(uid, guild_id)
        ch = find_channel(get_client(), guild_id, channel_id)
        if isinstance(ch, discord.Thread) and ch.parent:
            ch = ch.parent
        hooks = await webhooks.hooks_in(ch)
        return [{"id": str(h.id), "name": h.name, "is_mine": webhooks.is_mine(h, get_client())} for h in hooks]

    @router.post("/guilds/{guild_id}/channels/{channel_id}/webhooks")
    async def create_channel_webhook(guild_id: str, channel_id: str, body: WebhookCreateIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await require_webhook_perm(uid, guild_id)
        ch = find_channel(get_client(), guild_id, channel_id)
        if isinstance(ch, discord.Thread) and ch.parent:
            ch = ch.parent
        name = body.name.strip()[:80]
        if not name:
            bad("Webhook name is required")
        try:
            h = await ch.create_webhook(name=name, reason="Created from dashboard")
        except discord.Forbidden:
            raise webhooks.need_permission(ch)
        return {"id": str(h.id), "name": h.name, "is_mine": True}

    @router.delete("/guilds/{guild_id}/channels/{channel_id}/webhooks/{hook_id}")
    async def delete_channel_webhook(guild_id: str, channel_id: str, hook_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await require_webhook_perm(uid, guild_id)
        ch = find_channel(get_client(), guild_id, channel_id)
        if isinstance(ch, discord.Thread) and ch.parent:
            ch = ch.parent
        hooks = await webhooks.hooks_in(ch)
        target = next((h for h in hooks if str(h.id) == str(hook_id)), None)
        if not target:
            raise HTTPException(404, "Webhook not found")
        try:
            await target.delete(reason="Deleted from dashboard")
        except discord.Forbidden:
            raise webhooks.need_permission(ch)
        return {"deleted": True}

    @router.get("/guilds/{guild_id}/roles")
    async def roles(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        me = guild.me
        result = []

        for role in sorted(guild.roles, key=lambda r: r.position, reverse=True):
            if role.is_default() or role.managed:
                continue

            can = bool(me.guild_permissions.manage_roles and role < me.top_role)

            p = role.permissions
            dangerous = bool(
                p.administrator
                or p.manage_guild
                or p.manage_roles
                or p.ban_members
                or p.kick_members
            )

            result.append({
                "id": str(role.id),
                "name": role.name,
                "assignable": can,
                "dangerous": dangerous
            })

        return result

    @router.get("/emojis")
    async def all_emojis(authorization: str = Header(default=None)):
        uid = require_user(authorization)
        result = []

        for g in await access.accessible_guilds(get_client(), uid, owner_id):
            items = [
                {"id": str(e.id), "name": e.name, "animated": e.animated}
                for e in g.emojis
                if e.available
            ]
            if items:
                result.append({
                    "guild_id": str(g.id),
                    "guild_name": g.name,
                    "emojis": items
                })

        return result

    # ----- Posting -----

    @router.post("/messages/{message_id}/post")
    async def post_message(message_id: int, body: SendIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)

        if not found["guild_id"]:
            raise HTTPException(400, "Choose a server for this message first")

        if str(body.guild_id) != found["guild_id"]:
            raise HTTPException(400, "This message belongs to another server")

        guild = await user_guild(uid, found["guild_id"])
        check_form_channels(found["layout"], guild)
        channel = find_channel(get_client(), found["guild_id"], body.channel_id)
        mentions = SAFE_MENTIONS
        if body.ping_role_id and body.ping_role_id.isdigit():
            mentions = discord.AllowedMentions(
                everyone=False,
                roles=[discord.Object(int(body.ping_role_id))],
                users=True,
                replied_user=False,
            )

        async def _send_to(target_ch):
            v = make_view(variables.resolve_layout(found["layout"], guild=guild, channel=target_ch, overrides=body.variables), message_id)
            if body.ping_role_id and body.ping_role_id.isdigit() and found["layout"].get("kind") == "classic":
                v["content"] = f"<@&{body.ping_role_id}> " + (v.get("content") or "")
            kwargs = dict(v)
            if body.silent:
                kwargs["silent"] = True
            if body.suppress_embeds:
                kwargs["suppress_embeds"] = True
            if isinstance(target_ch, discord.ForumChannel):
                tname = body.thread_name.strip()[:100]
                if not tname:
                    raise HTTPException(400, "A thread title is required when posting to a Forum channel")
                twm = await target_ch.create_thread(name=tname, allowed_mentions=mentions, **kwargs)
                return twm.thread, twm.message
            msg = await target_ch.send(**kwargs, allowed_mentions=mentions)
            if body.publish and isinstance(target_ch, discord.TextChannel) and target_ch.is_news():
                try:
                    await msg.publish()
                except discord.HTTPException:
                    pass
            return target_ch, msg

        try:
            dest_ch, sent = await _send_to(channel)
            for extra_cid in body.extra_channel_ids:
                if extra_cid and str(extra_cid) != str(body.channel_id):
                    ech = find_channel(get_client(), found["guild_id"], extra_cid)
                    await _send_to(ech)
        except discord.HTTPException as err:
            raise discord_error(err)

        db.set_posted(message_id, found["guild_id"], str(dest_ch.id), str(sent.id))
        db.log_audit(found["guild_id"], uid, "post", f"Posted '{found['name']}' to #{dest_ch.name}")
        db.add_version(message_id, found["name"], found["layout"])
        return db.get_message(message_id)

    @router.post("/messages/{message_id}/update")
    async def update_posted(message_id: int, body: Optional[UpdateIn] = None, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        if not found["posted_message_id"]:
            raise HTTPException(400, "This message hasn't been posted yet")
        guild = await user_guild(uid, found["guild_id"])
        check_form_channels(found["layout"], guild)
        channel = find_channel(get_client(), found["guild_id"], found["channel_id"])
        overrides = body.variables if body else None
        view = make_view(variables.resolve_layout(found["layout"], guild=guild, channel=channel, overrides=overrides), message_id)
        try:
            if found["webhook_id"]:
                await webhooks.edit(
                    get_client(), channel, found["webhook_id"], found["posted_message_id"], view, SAFE_MENTIONS
                )
            else:
                target = await channel.fetch_message(int(found["posted_message_id"]))
                await target.edit(**view, allowed_mentions=SAFE_MENTIONS)
        except discord.NotFound:
            raise HTTPException(404, "The posted message was deleted. Post it again.")
        except discord.HTTPException as err:
            raise discord_error(err)
        db.add_version(message_id, found["name"], found["layout"])
        return db.get_message(message_id)

    @router.delete("/messages/{message_id}/posted")
    async def delete_posted(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        if not found["posted_message_id"]:
            raise HTTPException(400, "This message hasn't been posted yet")
        channel = find_channel(get_client(), found["guild_id"], found["channel_id"])
        try:
            if found["webhook_id"]:
                await webhooks.delete(get_client(), channel, found["webhook_id"], found["posted_message_id"])
            else:
                target = await channel.fetch_message(int(found["posted_message_id"]))
                await target.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException as err:
            raise discord_error(err)
        db.clear_posted(message_id)
        return db.get_message(message_id)

    # ----- Webhook presets and sending -----

    @router.get("/guilds/{guild_id}/personas")
    async def list_personas(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        return db.list_personas(str(guild.id))

    @router.post("/guilds/{guild_id}/personas")
    async def add_persona(guild_id: str, body: PersonaIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        gid = str(guild.id)
        name = body.name.strip()
        if not 1 <= len(name) <= 80:
            bad("The name must be 1 to 80 characters")
        avatar = body.avatar_url.strip()
        v_url(avatar, "Avatar link")
        if db.count_personas(gid) >= MAX_PERSONAS:
            raise HTTPException(400, "This server has reached the limit of webhook presets")
        return db.create_persona(gid, name, avatar)

    @router.delete("/personas/{persona_id}")
    async def remove_persona(persona_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = db.get_persona(persona_id)
        if not found:
            raise HTTPException(404, "Preset not found")
        await user_guild(uid, found["guild_id"])
        db.delete_persona(persona_id)
        return {"deleted": True}

    @router.post("/messages/{message_id}/post-webhook")
    async def post_webhook(message_id: int, body: HookSendIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        if not found["guild_id"]:
            raise HTTPException(400, "Choose a server for this message first")
        if str(body.guild_id) != found["guild_id"]:
            raise HTTPException(400, "This message belongs to another server")
        guild = await user_guild(uid, found["guild_id"])
        persona = db.get_persona(body.persona_id)
        if not persona or persona["guild_id"] != found["guild_id"]:
            raise HTTPException(404, "Preset not found")
        check_form_channels(found["layout"], guild)
        channel = find_channel(get_client(), found["guild_id"], body.channel_id)
        payload = make_view(variables.resolve_layout(found["layout"], guild=guild, channel=channel, overrides=body.variables), message_id)
        try:
            hook, sent = await webhooks.send(get_client(), channel, payload, persona, SAFE_MENTIONS)
        except discord.HTTPException as err:
            raise discord_error(err)
        db.set_posted_via_webhook(message_id, found["guild_id"], str(channel.id), str(sent.id), str(hook.id))
        db.add_version(message_id, found["name"], found["layout"])
        return db.get_message(message_id)

    @router.post("/messages/{message_id}/test")
    async def test_send(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)

        if not found["guild_id"]:
            raise HTTPException(400, "Choose a server for this message first")

        guild = await user_guild(uid, found["guild_id"])
        check_form_channels(found["layout"], guild)

        try:
            user = await get_client().fetch_user(int(uid))
            resolved = variables.resolve_layout(found["layout"], guild=guild, user=user)
            payload = builder.build_payload(resolved, message_id)
        except ValueError as err:
            raise HTTPException(400, str(err))

        try:
            await user.send(**payload, allowed_mentions=SAFE_MENTIONS)
        except discord.Forbidden:
            raise HTTPException(
                400,
                "I couldn't DM you. In Discord, allow direct messages from server members, then try again."
            )
        except discord.HTTPException as err:
            raise discord_error(err)

        return {"ok": True}

    # ----- Version history -----

    @router.get("/messages/{message_id}/versions")
    async def versions(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        return db.list_versions(message_id)

    @router.get("/messages/{message_id}/versions/{version_id}")
    async def one_version(message_id: int, version_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        found = db.get_version(message_id, version_id)
        if not found:
            raise HTTPException(404, "Version not found")
        return found

    # ----- Schedules -----

    @router.get("/messages/{message_id}/schedules")
    async def list_schedules(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        return db.list_schedules(message_id)

    @router.post("/messages/{message_id}/schedules")
    async def add_schedule(message_id: int, body: ScheduleIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        gid = found["guild_id"]

        if not gid:
            raise HTTPException(400, "Choose a server for this message first")

        guild = await user_guild(uid, gid)

        if body.action not in ("post", "update"):
            raise HTTPException(400, "Unknown action")

        if body.repeat not in timeutil.VALID_REPEATS:
            raise HTTPException(400, "Unknown repeat option")

        channel_id = ""

        if body.action == "post":
            channel = find_channel(get_client(), gid, body.channel_id)
            channel_id = str(channel.id)

        check_form_channels(found["layout"], guild)
        make_view(found["layout"], message_id)

        try:
            run_date, next_run = timeutil.first_run(
                body.run_date, body.run_time, body.tz, body.repeat
            )
        except ValueError as err:
            raise HTTPException(400, str(err))

        if db.count_schedules_message(message_id) >= MAX_SCHEDULES_PER_MESSAGE:
            raise HTTPException(400, "This message has too many schedules. Delete some first.")

        if db.count_schedules_guild(gid) >= MAX_SCHEDULES_PER_GUILD:
            raise HTTPException(400, "This server has reached the schedule limit")

        return db.create_schedule(
            message_id,
            gid,
            body.action,
            channel_id,
            run_date,
            body.run_time,
            body.tz,
            body.repeat,
            body.replace_previous and body.action == "post",
            next_run
        )

    @router.post("/schedules/{schedule_id}/toggle")
    async def toggle_schedule(schedule_id: int, body: ScheduleToggleIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = db.get_schedule(schedule_id)
        if not found:
            raise HTTPException(404, "Schedule not found")
        await user_guild(uid, found["guild_id"])
        return db.set_schedule_active(schedule_id, body.active)

    @router.delete("/schedules/{schedule_id}")
    async def remove_schedule(schedule_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = db.get_schedule(schedule_id)

        if not found:
            raise HTTPException(404, "Schedule not found")

        await user_guild(uid, found["guild_id"])
        db.delete_schedule(schedule_id)
        return {"deleted": True}

    # ----- Export, backup, import -----

    @router.get("/messages/{message_id}/export")
    async def export_message(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)

        return {
            "format": "embed-dashboard-message",
            "version": 1,
            "guild_id": found["guild_id"],
            "name": found["name"],
            "layout": found["layout"]
        }

    @router.get("/guilds/{guild_id}/backup")
    async def backup(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        gid = str(guild.id)

        msgs, tpls = await asyncio.to_thread(
            lambda: (db.list_messages_full(gid), db.list_templates_full(gid))
        )
        return {
            "format": "embed-dashboard-backup",
            "version": 1,
            "guild_id": gid,
            "exported_at": int(time.time()),
            "messages": [{"name": m["name"], "layout": m["layout"]} for m in msgs],
            "templates": [{"name": t["name"], "layout": t["layout"]} for t in tpls],
        }

    @router.get("/guilds/{guild_id}/deliveries")
    async def list_guild_deliveries(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return await asyncio.to_thread(db.list_guild_deliveries, guild_id, 25)

    @router.post("/guilds/{guild_id}/import")
    async def import_data(guild_id: str, body: ImportIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        gid = str(guild.id)
        data = body.data

        if len(json.dumps(data)) > MAX_IMPORT_BYTES:
            raise HTTPException(400, "That file is too large")

        source = str(data.get("guild_id") or "")
        foreign = source != gid
        kind = data.get("format")

        if kind == "embed-dashboard-message":
            items = [{"name": data.get("name"), "layout": data.get("layout")}]
            temps = []
        elif kind == "embed-dashboard-backup":
            items = data.get("messages", [])
            temps = data.get("templates", [])
        else:
            raise HTTPException(400, "This file isn't an export from this dashboard")

        if not isinstance(items, list) or not isinstance(temps, list):
            raise HTTPException(400, "The file is damaged")

        if len(items) > MAX_IMPORT_ITEMS or len(temps) > MAX_IMPORT_ITEMS:
            raise HTTPException(400, "Too many items in one file")

        if db.count_messages(gid) + len(items) > MAX_PER_GUILD:
            raise HTTPException(400, "This would go over the saved-message limit for this server")

        if db.count_templates(gid) + len(temps) > MAX_TEMPLATES:
            raise HTTPException(400, "This would go over the template limit for this server")

        def prepare(entries):
            ready = []
            for entry in entries:
                layout = entry.get("layout") if isinstance(entry, dict) else None
                if not isinstance(layout, dict):
                    raise HTTPException(400, "The file is damaged")
                check_layout(layout)
                ready.append((
                    clean_name(entry.get("name") or "Imported message"),
                    layout
                ))
            return ready

        ready_messages = prepare(items)
        ready_templates = prepare(temps)

        for name, layout in ready_messages:
            layout["guild_id"] = gid
            if foreign:
                strip_guild_refs(layout)
            db.create_message(name, layout, gid)

        for name, layout in ready_templates:
            layout["guild_id"] = gid
            if foreign:
                strip_guild_refs(layout)
            db.create_template(gid, name, layout)

        return {
            "messages": len(ready_messages),
            "templates": len(ready_templates),
            "stripped": foreign
        }

    # ----- Templates -----

    @router.get("/guilds/{guild_id}/templates")
    async def list_templates(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        return db.list_templates(str(guild.id))

    @router.post("/guilds/{guild_id}/templates")
    async def make_template(guild_id: str, body: MessageIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        gid = str(guild.id)

        check_layout(body.layout)

        if db.count_templates(gid) >= MAX_TEMPLATES:
            raise HTTPException(400, "This server has reached the template limit")

        layout = dict(body.layout)
        layout["guild_id"] = gid
        return db.create_template(gid, clean_name(body.name), layout)

    @router.get("/templates/{template_id}")
    async def read_template(template_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = db.get_template(template_id)

        if not found:
            raise HTTPException(404, "Template not found")

        await user_guild(uid, found["guild_id"])
        return found

    @router.delete("/templates/{template_id}")
    async def remove_template(template_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = db.get_template(template_id)

        if not found:
            raise HTTPException(404, "Template not found")

        await user_guild(uid, found["guild_id"])
        db.delete_template(template_id)
        return {"deleted": True}

    # ----- Owner-only server list -----

    @router.get("/admin/overview")
    async def admin_overview(authorization: str = Header(default=None)):
        require_owner_user(authorization)
        c = get_client()
        joined = list(c.guilds)
        storage, restrictions, counts, audit_recent, backups, settings = await asyncio.to_thread(
            lambda: (
                db.stats(),
                db.list_active_restrictions(),
                db.per_guild_admin_counts(),
                db.list_platform_audit(limit=10),
                db.list_backup_runs(limit=5),
                db.get_platform_settings(),
            )
        )
        total_members = sum((getattr(g, "member_count", 0) or 0) for g in joined)
        restricted_count = sum(1 for r in restrictions.values() if r["level"] in ("restricted", "suspended", "blacklist"))
        failed_24h = sum(counts["failed_24h"].values())
        return {
            "joined_servers": len(joined),
            "restricted_servers": restricted_count,
            "total_members": total_members,
            "failed_deliveries_24h": failed_24h,
            "storage": storage,
            "recent_audit": audit_recent,
            "backups": backups,
            "settings": settings,
        }

    @router.get("/admin/servers")
    async def admin_servers(
        q: str = "",
        status: str = "all",
        page: int = 1,
        limit: int = 50,
        authorization: str = Header(default=None),
    ):
        require_owner_user(authorization)
        joined_map = {str(g.id): g for g in get_client().guilds}
        allowed_rows, pending, requests, storage, meta_map, restrictions, counts = await asyncio.to_thread(
            lambda: (
                db.list_allowed(),
                db.list_pending(),
                db.list_access_requests(),
                db.stats(),
                db.list_guild_metadata(),
                db.list_active_restrictions(),
                db.per_guild_admin_counts(),
            )
        )
        seen_ids = set()
        all_rows = []
        for row in allowed_rows:
            seen_ids.add(row["guild_id"])
            all_rows.append((row["guild_id"], row["name"]))
        for gid, g in joined_map.items():
            if gid not in seen_ids:
                seen_ids.add(gid)
                all_rows.append((gid, g.name))

        query = q.strip().lower()
        allowed = []
        for gid, fallback_name in all_rows:
            g = joined_map.get(gid)
            meta = meta_map.get(gid, {})
            rest = restrictions.get(gid)
            name = (g.name if g else None) or meta.get("name") or fallback_name or "(unknown)"
            srv_status = rest["level"] if rest else ("active" if g else "left")
            if query and query not in name.lower() and query not in gid:
                continue
            if status != "all" and srv_status != status:
                continue
            allowed.append({
                "id": gid,
                "name": name,
                "icon_url": str(g.icon.url) if (g and g.icon) else "",
                "joined": g is not None,
                "status": srv_status,
                "restriction": rest,
                "member_count": (getattr(g, "member_count", 0) or 0) if g else meta.get("member_count_cached", 0),
                "owner_id": str(getattr(g, "owner_id", "") or meta.get("owner_id", "")),
                "messages": counts["messages"].get(gid, 0),
                "schedules": counts["schedules"].get(gid, 0),
                "editors": counts["editors"].get(gid, 0),
                "failed_24h": counts["failed_24h"].get(gid, 0),
                "first_seen_at": meta.get("first_seen_at", 0),
                "last_seen_at": meta.get("last_seen_at", 0),
            })

        total = len(allowed)
        p = max(1, page)
        lim = max(1, min(200, limit))
        paged = allowed[(p - 1) * lim : p * lim]
        return {
            "allowed": paged,
            "total": total,
            "page": p,
            "limit": lim,
            "pending": pending,
            "requests": requests,
            "storage": storage,
        }

    @router.get("/admin/servers/{guild_id}")
    async def admin_server_detail(guild_id: str, authorization: str = Header(default=None)):
        require_owner_user(authorization)
        if not guild_id.isdigit():
            raise HTTPException(400, "Bad server id")
        g = get_client().get_guild(int(guild_id))
        meta, rest, history, overview, editors, deliveries = await asyncio.to_thread(
            lambda: (
                db.get_guild_metadata(guild_id),
                db.get_active_restriction(guild_id),
                db.list_restriction_history(guild_id, limit=25),
                db.guild_overview_stats(guild_id),
                db.list_editors(guild_id),
                db.list_guild_deliveries(guild_id, limit=15),
            )
        )
        missing_perms = []
        if g and g.me:
            gp = g.me.guild_permissions
            for label, ok in [
                ("View Channels", gp.view_channel),
                ("Send Messages", gp.send_messages),
                ("Embed Links", gp.embed_links),
                ("Manage Webhooks", gp.manage_webhooks),
                ("Manage Roles", gp.manage_roles),
                ("Manage Messages", gp.manage_messages),
            ]:
                if not ok:
                    missing_perms.append(label)
        return {
            "id": guild_id,
            "name": (g.name if g else None) or (meta or {}).get("name") or "(unknown)",
            "icon_url": str(g.icon.url) if (g and g.icon) else "",
            "joined": g is not None,
            "owner_id": str(getattr(g, "owner_id", "") or (meta or {}).get("owner_id", "")),
            "member_count": (getattr(g, "member_count", 0) or 0) if g else (meta or {}).get("member_count_cached", 0),
            "metadata": meta,
            "restriction": rest,
            "restriction_history": history,
            "missing_perms": missing_perms,
            "overview": overview,
            "editors": editors,
            "deliveries": deliveries,
        }

    @router.post("/admin/servers/{guild_id}/restrict")
    async def admin_restrict_server(guild_id: str, body: RestrictIn, authorization: str = Header(default=None)):
        uid = require_owner_user(authorization)
        if not guild_id.isdigit():
            raise HTTPException(400, "Bad server id")
        level = body.level.strip().lower()
        if level not in ("warning", "restricted", "suspended", "blacklist"):
            raise HTTPException(400, "Invalid restriction level")
        expires_at = (int(time.time()) + body.expires_hours * 3600) if body.expires_hours > 0 else None
        rest = await asyncio.to_thread(
            db.set_server_restriction,
            guild_id,
            level,
            body.reason.strip(),
            body.internal_notes.strip(),
            uid,
            expires_at,
        )
        await asyncio.to_thread(
            db.log_platform_action,
            uid,
            f"restrict_{level}",
            "guild",
            guild_id,
            {"reason": body.reason.strip(), "leave_guild": bool(body.leave_guild)},
        )
        if body.leave_guild:
            guild = get_client().get_guild(int(guild_id))
            if guild is not None:
                await guild.leave()
                await asyncio.to_thread(db.mark_guild_left, guild_id)
        return {"ok": True, "restriction": rest}

    @router.post("/admin/servers/{guild_id}/lift-restriction")
    async def admin_lift_restriction(guild_id: str, authorization: str = Header(default=None)):
        uid = require_owner_user(authorization)
        if not guild_id.isdigit():
            raise HTTPException(400, "Bad server id")
        lifted = await asyncio.to_thread(db.lift_server_restriction, guild_id, uid)
        await asyncio.to_thread(db.log_platform_action, uid, "lift_restriction", "guild", guild_id, {"lifted": lifted})
        return {"ok": True, "lifted": lifted}

    @router.get("/admin/audit")
    async def admin_audit(q: str = "", action: str = "", limit: int = 100, authorization: str = Header(default=None)):
        require_owner_user(authorization)
        return await asyncio.to_thread(db.list_platform_audit, limit, q.strip(), action.strip())

    @router.get("/admin/settings")
    async def admin_get_settings(authorization: str = Header(default=None)):
        require_owner_user(authorization)
        return await asyncio.to_thread(db.get_platform_settings)

    @router.put("/admin/settings")
    async def admin_put_settings(body: PlatformSettingsIn, authorization: str = Header(default=None)):
        uid = require_owner_user(authorization)
        mode = body.registration_mode.strip().lower()
        if mode not in ("open", "restricted_onboarding", "paused"):
            raise HTTPException(400, "Invalid registration_mode")
        updates = {
            "registration_mode": mode,
            "maintenance_mode": bool(body.maintenance_mode),
            "global_notice": body.global_notice.strip()[:400],
        }
        saved = await asyncio.to_thread(db.set_platform_settings, updates, uid)
        await asyncio.to_thread(db.log_platform_action, uid, "update_platform_settings", "platform", "global", updates)
        return saved

    @router.post("/admin/users/{user_id}/revoke-sessions")
    async def admin_revoke_user(user_id: str, authorization: str = Header(default=None)):
        uid = require_owner_user(authorization)
        if not user_id.isdigit():
            raise HTTPException(400, "Bad user id")
        ts = await asyncio.to_thread(db.revoke_user_sessions, user_id)
        await asyncio.to_thread(db.log_platform_action, uid, "revoke_user_sessions", "user", user_id, {"valid_after": ts})
        return {"ok": True, "valid_after": ts}

    @router.post("/admin/allow")
    async def admin_allow(body: AllowIn, authorization: str = Header(default=None)):
        uid = require_owner_user(authorization)
        gid = body.guild_id.strip()

        if not gid.isdigit():
            raise HTTPException(400, "A server ID is only numbers")

        db.allow_guild(gid, body.name.strip()[:100])
        db.log_platform_action(uid, "allow_guild", "guild", gid, {"name": body.name.strip()[:100]})
        return {"ok": True}

    @router.delete("/admin/allow/{guild_id}")
    async def admin_remove(guild_id: str, authorization: str = Header(default=None)):
        uid = require_owner_user(authorization)

        if not guild_id.isdigit():
            raise HTTPException(400, "Bad server id")

        db.remove_allowed(guild_id)
        guild = get_client().get_guild(int(guild_id))

        if guild is not None:
            db.add_pending(guild_id, guild.name)
            await guild.leave()
            db.mark_guild_left(guild_id)

        db.log_platform_action(uid, "remove_and_leave_guild", "guild", guild_id, {})
        return {"ok": True}

    @router.delete("/admin/pending/{guild_id}")
    async def admin_dismiss(guild_id: str, authorization: str = Header(default=None)):
        require_owner_user(authorization)
        if not guild_id.isdigit():
            raise HTTPException(400, "Bad server id")
        db.remove_pending(guild_id)
        return {"ok": True}

    # ----- Variable preview -----

    @router.post("/messages/{message_id}/preview-variables")
    async def preview_variables(message_id: int, body: dict, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        vals = body.get("values", {})
        if not isinstance(vals, dict):
            bad("values must be an object")
        # Sanitise: only string values, known variable names
        layout = found["layout"]
        allowed = {v.get("name") for v in layout.get("variables", []) if isinstance(v, dict) and v.get("name")}
        clean = {}
        for k, v in vals.items():
            if isinstance(k, str) and k in allowed and isinstance(v, str) and len(v) <= 2000:
                clean[k] = v
        substituted = variables.substitute(layout, clean)
        return {"layout": substituted}

    # ----- Sequences -----

    @router.get("/guilds/{guild_id}/sequences")
    async def list_sequences(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        return db.list_sequences(str(guild.id))

    @router.post("/guilds/{guild_id}/sequences")
    async def create_sequence(guild_id: str, body: SequenceIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        gid = str(guild.id)
        name = body.name.strip()[:100]
        if not name:
            bad("Sequence name is required")
        if db.count_sequences(gid) >= MAX_SEQUENCES:
            raise HTTPException(400, "This server has reached the sequence limit")
        for mid in body.message_ids:
            m = db.get_message(mid)
            if not m or str(m.get("guild_id")) != gid:
                raise HTTPException(400, f"Message {mid} does not belong to this server")
        return db.create_sequence(gid, name, body.message_ids)

    @router.delete("/sequences/{seq_id}")
    async def remove_sequence(seq_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        seq = db.get_sequence(seq_id)
        if not seq:
            raise HTTPException(404, "Sequence not found")
        await user_guild(uid, seq["guild_id"])
        db.delete_sequence(seq_id)
        return {"deleted": True}

    @router.post("/sequences/{seq_id}/post-all")
    async def post_sequence(seq_id: int, body: SequencePostIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        seq = db.get_sequence(seq_id)
        if not seq:
            raise HTTPException(404, "Sequence not found")
        gid = seq["guild_id"]
        guild = await user_guild(uid, gid)
        channel = find_channel(get_client(), gid, body.channel_id)
        posted = 0
        for mid in seq["message_ids"]:
            m = db.get_message(mid)
            if not m or str(m.get("guild_id")) != gid:
                continue
            check_form_channels(m["layout"], guild)
            resolved = variables.resolve_layout(m["layout"], guild=guild, channel=channel)
            view = make_view(resolved, mid)
            try:
                sent = await channel.send(**view, allowed_mentions=SAFE_MENTIONS)
            except discord.HTTPException as err:
                raise discord_error(err)
            db.set_posted(mid, gid, str(channel.id), str(sent.id))
            db.add_version(mid, m["name"], m["layout"])
            posted += 1
        return {"posted": posted}

    _req_times: dict[str, list[float]] = {}

    @router.post("/request-access")
    async def request_access(body: AccessRequestIn, request: Request):
        ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "0")).split(",")[-1].strip()
        now = time.time()
        hits = [t for t in _req_times.get(ip, []) if now - t < 3600]
        if len(hits) >= 10:
            raise HTTPException(429, "Too many requests. Try again later.")
        hits.append(now)
        _req_times[ip] = hits

        gid = body.guild_id.strip()
        gname = body.guild_name.strip()[:100]
        uname = body.username.strip()[:100]
        if not gid.isdigit() or len(gid) < 15 or len(gid) > 25:
            bad("Server ID must be a valid Discord server ID (numbers only)")
        if not gname or not uname:
            bad("Server name and Discord username are required")
        db.create_access_request(gid, gname, uname)
        return {"ok": True}

    @router.post("/admin/requests/{req_id}/approve")
    async def admin_approve_request(req_id: int, authorization: str = Header(default=None)):
        require_owner_user(authorization)
        req = db.get_access_request(req_id)
        if not req:
            raise HTTPException(404, "Request not found")
        db.allow_guild(req["guild_id"], req["guild_name"])
        db.delete_access_request(req_id)
        return {"ok": True}

    @router.delete("/admin/requests/{req_id}")
    async def admin_dismiss_request(req_id: int, authorization: str = Header(default=None)):
        require_owner_user(authorization)
        db.delete_access_request(req_id)
        return {"ok": True}

    # ----- Click stats & Form responses (Phase 6) -----

    @router.get("/messages/{message_id}/stats")
    async def message_stats(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        return {"clicks": db.list_click_counts(message_id)}

    @router.get("/messages/{message_id}/responses")
    async def message_responses(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        return db.list_form_responses(message_id)

    @router.get("/messages/{message_id}/responses/csv")
    async def message_responses_csv(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        rows = db.list_form_responses(message_id)

        def safe_cell(val):
            s = str(val or "")
            if s.startswith(("=", "+", "-", "@", "\t", "\r")):
                return "'" + s
            return s

        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["ID", "Form ID", "User ID", "Username", "Status", "Submitted At", "Answers"])
        for r in rows:
            ans_str = " | ".join(f"{a.get('label', '')}: {a.get('answer', '')}" for a in r.get("answers", []))
            w.writerow([
                r["id"],
                safe_cell(r["form_id"]),
                safe_cell(r["user_id"]),
                safe_cell(r["username"]),
                safe_cell(r["status"]),
                r["created_at"],
                safe_cell(ans_str),
            ])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="responses-{message_id}.csv"'},
        )

    @router.post("/responses/{resp_id}/decide")
    async def decide_response(resp_id: int, body: ResponseDecideIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        resp = db.get_form_response(resp_id)
        if not resp:
            raise HTTPException(404, "Response not found")
        guild = await user_guild(uid, resp["guild_id"])
        updated = db.set_form_response_status(resp_id, body.decision)

        if body.decision == "accepted" and body.role_id and body.role_id.isdigit():
            role = guild.get_role(int(body.role_id))
            if role and guild.me.guild_permissions.manage_roles and role < guild.me.top_role and not role.managed:
                p = role.permissions
                if not (p.administrator or p.manage_guild or p.manage_roles):
                    try:
                        member = guild.get_member(int(resp["user_id"])) or await guild.fetch_member(int(resp["user_id"]))
                        await member.add_roles(role, reason="Form response accepted")
                    except discord.HTTPException:
                        pass

        if body.dm_text.strip():
            try:
                user = await get_client().fetch_user(int(resp["user_id"]))
                await user.send(body.dm_text.strip()[:1500], allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

        return updated

    # ----- Automation (Phase 7) -----

    @router.get("/guilds/{guild_id}/automation")
    async def get_guild_automation(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return {
            "settings": db.get_automation(guild_id),
            "keywords": db.list_keywords(guild_id),
            "feeds": db.list_feeds(guild_id),
            "stickies": db.list_stickies(guild_id),
        }

    @router.put("/guilds/{guild_id}/automation")
    async def save_guild_automation(guild_id: str, body: AutomationIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return db.save_automation(guild_id, body.model_dump())

    @router.post("/guilds/{guild_id}/keywords")
    async def add_keyword(guild_id: str, body: KeywordIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        if len(db.list_keywords(guild_id)) >= 50:
            bad("Max 50 keyword rules per server")
        phrase = body.phrase.strip()[:100]
        if not phrase:
            bad("Keyword phrase is required")
        row = db.create_keyword(guild_id, phrase, body.match_type, body.message_id, body.channel_id, body.cooldown)
        automation.reload_keywords()
        return row

    @router.delete("/keywords/{rule_id}")
    async def remove_keyword(rule_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        row = db.get_keyword(rule_id)
        if not row:
            raise HTTPException(404, "Rule not found")
        await user_guild(uid, row["guild_id"])
        db.delete_keyword(rule_id)
        automation.reload_keywords()
        return {"deleted": True}

    @router.post("/guilds/{guild_id}/feeds")
    async def add_feed(guild_id: str, body: FeedIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        if len(db.list_feeds(guild_id)) >= 20:
            bad("Max 20 feeds per server")
        url = body.url.strip()
        if not url.startswith("https://") or not automation.is_safe_public_url(url):
            bad("Feed URL must be a safe public https:// URL")
        return db.create_feed(guild_id, body.kind, url, body.channel_id, body.message_id)

    @router.delete("/feeds/{feed_id}")
    async def remove_feed(feed_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        row = db.get_feed(feed_id)
        if not row:
            raise HTTPException(404, "Feed not found")
        await user_guild(uid, row["guild_id"])
        db.delete_feed(feed_id)
        return {"deleted": True}

    @router.post("/guilds/{guild_id}/stickies")
    async def add_sticky(guild_id: str, body: StickyIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        find_channel(get_client(), guild_id, body.channel_id)
        row = db.set_sticky(guild_id, body.channel_id, body.message_id, body.delay_seconds)
        automation.reload_stickies()
        return row

    @router.delete("/stickies/{sticky_id}")
    async def remove_sticky(sticky_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        row = db.get_sticky(sticky_id)
        if not row:
            raise HTTPException(404, "Sticky not found")
        await user_guild(uid, row["guild_id"])
        db.delete_sticky(sticky_id)
        automation.reload_stickies()
        return {"deleted": True}

    # ----- Phase 8: Activity, Brand Kit, Trash, Editors, Bulk Replace, Data Rights -----

    @router.get("/guilds/{guild_id}/activity")
    async def guild_activity(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return db.list_audit(guild_id)

    @router.get("/guilds/{guild_id}/settings")
    async def get_guild_settings(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return db.get_server_settings(guild_id)

    @router.put("/guilds/{guild_id}/settings")
    async def put_guild_settings(guild_id: str, body: ServerSettingsIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        if not HEX_RE.fullmatch(body.default_color):
            bad("Invalid default colour")
        if body.logo_url:
            v_url(body.logo_url, "Logo URL")
        res = db.save_server_settings(guild_id, body.model_dump())
        db.log_audit(guild_id, uid, "brand_kit", "Updated server Brand Kit")
        return res

    @router.get("/guilds/{guild_id}/trash")
    async def list_guild_trash(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return db.list_trash(guild_id)

    @router.post("/messages/{message_id}/restore")
    async def restore_trashed_message(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        with db.closing(db.connect()) as conn:
            row = conn.execute("SELECT guild_id, name FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Message not found")
        await user_guild(uid, row["guild_id"])
        restored = db.restore_message(message_id)
        db.log_audit(row["guild_id"], uid, "restore", f"Restored '{row['name']}' from trash")
        return restored

    @router.delete("/messages/{message_id}/purge")
    async def purge_trashed_message(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        with db.closing(db.connect()) as conn:
            row = conn.execute("SELECT guild_id, name FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Message not found")
        await user_guild(uid, row["guild_id"])
        db.purge_message(message_id)
        db.log_audit(row["guild_id"], uid, "purge", f"Permanently deleted '{row['name']}'")
        return {"deleted": True}

    @router.get("/guilds/{guild_id}/editors")
    async def list_guild_editors(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return db.list_editors(guild_id)

    @router.post("/guilds/{guild_id}/editors")
    async def add_guild_editor(guild_id: str, body: EditorIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await require_discord_admin(uid, guild_id)
        target_uid = body.user_id.strip()
        if not target_uid.isdigit():
            bad("User ID must be numbers only")
        db.add_editor(guild_id, target_uid)
        access.invalidate_user(guild_id, target_uid)
        db.log_audit(guild_id, uid, "editor_add", f"Added editor {target_uid}")
        return {"ok": True}

    @router.delete("/guilds/{guild_id}/editors/{target_uid}")
    async def remove_guild_editor(guild_id: str, target_uid: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await require_discord_admin(uid, guild_id)
        db.remove_editor(guild_id, target_uid)
        access.invalidate_user(guild_id, target_uid)
        db.log_audit(guild_id, uid, "editor_remove", f"Removed editor {target_uid}")
        return {"deleted": True}

    @router.post("/guilds/{guild_id}/bulk-replace")
    async def bulk_replace(guild_id: str, body: BulkReplaceIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        find = body.find
        if not find:
            bad("Search text cannot be empty")
        msgs = db.list_messages_full(guild_id)
        changed = 0

        def _walk_replace(obj):
            if isinstance(obj, list):
                return [_walk_replace(x) for x in obj]
            if isinstance(obj, dict):
                return {k: _walk_replace(v) for k, v in obj.items()}
            if isinstance(obj, str):
                return obj.replace(find, body.replace)
            return obj

        for m in msgs:
            old_str = json.dumps(m["layout"], sort_keys=True)
            new_layout = _walk_replace(m["layout"])
            if json.dumps(new_layout, sort_keys=True) != old_str:
                check_layout(new_layout)
                db.update_message(m["id"], m["name"], new_layout, guild_id)
                changed += 1
        db.log_audit(guild_id, uid, "bulk_replace", f"Replaced '{find[:30]}' in {changed} message(s)")
        return {"updated": changed}

    @router.delete("/guilds/{guild_id}/data")
    async def wipe_guild_data(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await require_discord_admin(uid, guild_id)
        await asyncio.to_thread(db.delete_guild_data, guild_id)
        return {"deleted": True}

    # ----- Remaining PDF features: Import Link, Share Draft, Link Checker, Triggers, Custom Cmds -----

    @router.post("/guilds/{guild_id}/import-link")
    async def import_message_link(guild_id: str, body: ImportLinkIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        guild = await user_guild(uid, guild_id)
        m = re.search(r"discord\.com/channels/(\d+)/(\d+)/(\d+)", body.url.strip())
        if not m or m.group(1) != str(guild.id):
            bad("Paste a Discord message link from this server")
        ch = guild.get_channel_or_thread(int(m.group(2)))
        if ch is None:
            raise HTTPException(404, "Channel not found")
        try:
            msg = await ch.fetch_message(int(m.group(3)))
        except discord.HTTPException as err:
            raise discord_error(err)

        embeds = []
        for idx, em in enumerate(msg.embeds[:10]):
            embeds.append({
                "id": f"e{idx}",
                "title": (em.title or "")[:256],
                "description": (em.description or "")[:4096],
                "color": f"#{em.colour.value:06x}" if em.colour else "#5865F2",
                "url": em.url or "",
                "author_name": (em.author.name if em.author else "") or "",
                "author_url": (em.author.url if em.author else "") or "",
                "author_icon": (em.author.icon_url if em.author else "") or "",
                "image": (em.image.url if em.image else "") or "",
                "thumbnail": (em.thumbnail.url if em.thumbnail else "") or "",
                "footer_text": (em.footer.text if em.footer else "") or "",
                "footer_icon": (em.footer.icon_url if em.footer else "") or "",
                "timestamp": bool(em.timestamp),
                "fields": [
                    {"id": f"f{idx}_{fi}", "name": fl.name[:256], "value": fl.value[:1024], "inline": bool(fl.inline)}
                    for fi, fl in enumerate(em.fields[:25])
                ],
            })
        layout = {
            "kind": "classic",
            "guild_id": str(guild.id),
            "content": (msg.content or "")[:2000],
            "embeds": embeds,
            "blocks": [],
            "replies": [],
            "forms": [],
        }
        check_layout(layout)
        name = clean_name((embeds[0]["title"] if embeds else msg.content) or "Imported message")
        return db.create_message(name, layout, str(guild.id))

    @router.post("/messages/{message_id}/share")
    async def create_share(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        tok = secrets.token_urlsafe(24)
        exp = int(time.time()) + 7 * 86400
        db.create_share_link(tok, message_id, exp, uid)
        return {"token": tok, "expires_at": exp}

    @router.get("/share/{token}")
    async def read_share(token: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token):
            raise HTTPException(404, "Share link not found")
        link = db.get_share_link(token)
        if not link or int(link["expires_at"]) < int(time.time()):
            raise HTTPException(404, "Share link expired or not found")
        msg = db.get_message(link["message_id"])
        if not msg:
            raise HTTPException(404, "Message not found")
        layout = json.loads(json.dumps(msg["layout"]))
        layout["guild_id"] = ""
        strip_guild_refs(layout)
        return {"name": msg["name"], "layout": layout, "expires_at": link["expires_at"]}

    @router.post("/messages/{message_id}/check-links")
    async def check_message_links(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        urls = set()

        def _collect(obj):
            if isinstance(obj, list):
                for x in obj:
                    _collect(x)
            elif isinstance(obj, dict):
                for k, v in obj.items():
                    if k in ("url", "author_url", "author_icon", "image", "thumbnail", "footer_icon") and isinstance(v, str) and v.strip():
                        urls.add(v.strip())
                    elif k == "urls" and isinstance(v, list):
                        for u in v:
                            if isinstance(u, str) and u.strip():
                                urls.add(u.strip())
                    else:
                        _collect(v)

        _collect(found["layout"])
        broken = []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as sess:
            for u in list(urls)[:25]:
                if not u.startswith("https://") or not automation.is_safe_public_url(u):
                    broken.append({"url": u, "reason": "Unsafe or non-https URL"})
                    continue
                try:
                    async with sess.head(u, allow_redirects=False) as resp:
                        if resp.status >= 400:
                            broken.append({"url": u, "reason": f"HTTP {resp.status}"})
                except Exception:
                    broken.append({"url": u, "reason": "Unreachable"})
        return {"checked": len(urls), "broken": broken}

    @router.get("/messages/{message_id}/triggers")
    async def get_message_triggers(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await load_message(message_id, uid)
        return db.list_triggers(message_id)

    @router.post("/messages/{message_id}/triggers")
    async def add_message_trigger(message_id: int, body: TriggerCreateIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        gid = found["guild_id"]
        if not gid:
            bad("Choose a server for this message first")
        find_channel(get_client(), gid, body.channel_id)
        secret = secrets.token_urlsafe(24)
        thash = hashlib.sha256(secret.encode()).hexdigest()
        row = db.create_trigger(message_id, gid, body.channel_id, thash)
        row["secret"] = secret
        return row

    @router.delete("/triggers/{trigger_id}")
    async def remove_trigger(trigger_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        t = db.get_trigger(trigger_id)
        if not t:
            raise HTTPException(404, "Trigger not found")
        await user_guild(uid, t["guild_id"])
        db.delete_trigger(trigger_id)
        return {"deleted": True}

    @router.post("/trigger/{trigger_id}")
    async def fire_trigger(trigger_id: int, body: dict, authorization: str = Header(default=None)):
        t = db.get_trigger(trigger_id)
        if not t:
            raise HTTPException(404, "Trigger not found")
        secret = (authorization[7:] if authorization and authorization.startswith("Bearer ") else "") or str(body.get("secret") or "")
        if not secret or not hmac.compare_digest(hashlib.sha256(secret.encode()).hexdigest(), t["token_hash"]):
            raise HTTPException(401, "Invalid trigger secret")
        msg = db.get_message(t["message_id"])
        if not msg:
            raise HTTPException(404, "Message deleted")
        guild = get_client().get_guild(int(t["guild_id"]))
        ch = find_channel(get_client(), t["guild_id"], t["channel_id"])
        raw_vars = body.get("variables") if isinstance(body.get("variables"), dict) else {}
        clean = {str(k): str(v)[:2000] for k, v in raw_vars.items()}
        resolved = variables.resolve_layout(msg["layout"], guild=guild, channel=ch, overrides=clean)
        view = make_view(resolved, msg["id"])
        sent = await ch.send(**view, allowed_mentions=SAFE_MENTIONS)
        db.log_audit(t["guild_id"], "trigger", "trigger_post", f"Triggered '{msg['name']}' in #{ch.name}")
        return {"ok": True, "posted_id": str(sent.id)}

    @router.get("/guilds/{guild_id}/commands")
    async def get_guild_commands(guild_id: str, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        return db.list_custom_commands(guild_id)

    @router.post("/guilds/{guild_id}/commands")
    async def add_guild_command(guild_id: str, body: CustomCmdIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        await user_guild(uid, guild_id)
        name = re.sub(r"[^a-z0-9_-]", "", body.name.strip().lower())[:32]
        if not name:
            bad("Command name must use lowercase letters, numbers, - or _")
        if len(db.list_custom_commands(guild_id)) >= 15:
            bad("Max 15 custom commands per server")
        row = db.create_custom_command(guild_id, name, body.description.strip() or "Reply", body.message_id)
        return row

    @router.delete("/commands/{cmd_id}")
    async def remove_guild_command(cmd_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        c = db.get_custom_command(cmd_id)
        if not c:
            raise HTTPException(404, "Command not found")
        await user_guild(uid, c["guild_id"])
        db.delete_custom_command(cmd_id)
        return {"deleted": True}

    @router.post("/messages/{message_id}/copy-to")
    async def copy_message_to_guild(message_id: int, body: CopyToIn, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        target_gid = body.target_guild_id.strip()
        await user_guild(uid, target_gid)
        if db.count_messages(target_gid) >= MAX_PER_GUILD:
            raise HTTPException(400, "Target server has reached the saved-message limit")
        layout = json.loads(json.dumps(found["layout"]))
        if str(found.get("guild_id") or "") != target_gid:
            strip_guild_refs(layout)
        layout["guild_id"] = target_gid
        created = db.create_message(found["name"], layout, target_gid)
        db.log_audit(target_gid, uid, "copy_in", f"Copied '{found['name']}' into this server")
        return created

    @router.post("/messages/{message_id}/verify-posted")
    async def verify_posted_message(message_id: int, authorization: str = Header(default=None)):
        uid = require_user(authorization)
        found = await load_message(message_id, uid)
        if not found["posted_message_id"]:
            return {"exists": False, "message": found}
        ch = get_client().get_channel(int(found["channel_id"])) if str(found.get("channel_id") or "").isdigit() else None
        if ch is None:
            db.clear_posted(message_id)
            return {"exists": False, "message": db.get_message(message_id)}
        try:
            await ch.fetch_message(int(found["posted_message_id"]))
            return {"exists": True, "message": found}
        except discord.NotFound:
            db.clear_posted(message_id)
            return {"exists": False, "message": db.get_message(message_id)}
        except discord.HTTPException:
            return {"exists": True, "message": found}

    return router
