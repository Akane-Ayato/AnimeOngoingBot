"""
Owner approval for Adult-tagged manhwa.

Before such a title is uploaded the bot DMs the owner(s) a card with [Upload] and [Cancel].
Everything lives in MongoDB (collection `approvals`), so the answer may take days and survive any
number of restarts. While a request is pending the title is simply skipped (no repeated cards);
if newer chapters arrive meanwhile, the request is updated and the newest chapter is uploaded
when the owner finally presses Upload.

  MANHWA_APPROVAL_MODE=series  (default)  Upload = this chapter + every future chapter,
                                          Cancel = the title is never uploaded
  MANHWA_APPROVAL_MODE=chapter            every new chapter asks again
"""
import hashlib
import html
import logging
import time
from typing import Optional

from pyrogram import Client, filters
from pyrogram.errors import RPCError
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
from Database.mongodata import db
from Plugins import api_handler as api
from Plugins import postmaker
from Plugins.logger_error_handler import alert, safe
from Plugins.UI_design import LINE, NO_PREVIEW, esc, fmt_duration, kv, sc

log = logging.getLogger("AnimeBot.approvals")

# only the fields normalize_manhwa() and the poster need are stored with a request
_KEEP = (
    "id", "slug", "title", "latestChapter", "coverImage", "cover_url", "coverCard", "coverSidebar", "bannerImage",
    "genres", "tags", "rating", "synopsis", "description", "type", "format", "status", "isNsfw",
)


def approval_key(m: "api.Manhwa") -> str:
    return m.slug if config.MANHWA_APPROVAL_MODE == "series" else f"{m.slug}|{m.chapter}"


def approval_id(key: str) -> str:
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:16]     # fits Telegram's 64-byte callback_data


def _keyboard(aid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✓ " + sc("Upload"), callback_data=f"mpa:u:{aid}"),
        InlineKeyboardButton("✕ " + sc("Cancel"), callback_data=f"mpa:c:{aid}"),
    ]])


def card_text(doc: dict, footer: Optional[str] = None) -> str:
    m = api.normalize_manhwa(doc["raw"])
    link = html.escape(postmaker.series_url(m), quote=True)
    rows = [
        f"<b>{esc(m.title)[:300]}</b>",
        kv("Chapter", esc(m.chapter)),
        kv("Tags", esc(", ".join(m.tags[:6]) or "N/A")),
    ]
    if m.rating:
        rows.append(kv("Rating", f"{m.rating:g} / 10"))
    age = time.time() - doc.get("created", time.time())
    if footer is None and age > 120:
        rows.append(kv("Waiting", fmt_duration(age)))
    rows.append(f"›› <a href=\"{link}\">{sc('Open on site')}</a>")
    text = f"<blockquote>❐ <b>{sc('Approval needed')}</b></blockquote>\n{LINE}\n<blockquote>" + "\n".join(rows) + f"</blockquote>\n{LINE}\n"
    if footer is not None:
        return text + footer
    text += f"≡ {sc('Upload this manhwa to the channel?')}\n"
    if config.MANHWA_APPROVAL_MODE == "series":
        text += f"{sc('Upload also approves its future chapters. Cancel blocks it for good.')}"
    else:
        text += f"{sc('Every new chapter asks again.')}"
    return text


# ------------------------------------------------------------------ sending / editing cards
async def _send_request(client, doc: dict, only_to: Optional[int] = None) -> int:
    targets = [only_to] if only_to else list(config.OWNER_IDS)
    sent = 0
    for chat in targets:
        try:
            msg = await client.send_message(
                chat, card_text(doc), reply_markup=_keyboard(doc["_id"]), link_preview_options=NO_PREVIEW
            )
            await db.push_approval_message(doc["_id"], chat, msg.id)
            doc.setdefault("msgs", []).append({"chat_id": chat, "message_id": msg.id})
            sent += 1
        except Exception as e:      # owner never pressed /start, blocked the bot ...
            log.warning("approval card not delivered to %s: %s", chat, e)
    if not sent and not only_to:
        await alert(client, "Cannot send approval requests",
                    f"Nobody could be messaged about '{doc.get('title')}'. Press /start on the bot from your owner account.",
                    key="approval-undeliverable")
    return sent


async def _edit_cards(client, doc: dict, text: str, markup: Optional[InlineKeyboardMarkup] = None):
    for ref in doc.get("msgs") or []:
        try:
            await client.edit_message_text(
                ref["chat_id"], ref["message_id"], text, reply_markup=markup, link_preview_options=NO_PREVIEW
            )
        except RPCError as e:          # message deleted, or text unchanged: nothing to fix
            log.debug("could not edit approval card %s: %s", ref, e)


# ------------------------------------------------------------------ the gate used by the poller
async def gate(client, m: "api.Manhwa") -> str:
    """'post' = upload now, 'wait' = waiting for the owner, 'skip' = owner said no."""
    if not api.needs_approval(m):
        return "post"
    key = approval_key(m)
    aid = approval_id(key)
    doc = await db.get_approval(aid)
    now = int(time.time())

    if doc is None:
        doc = {
            "_id": aid, "key": key, "slug": m.slug, "chapter": m.chapter, "num": m.num, "title": m.title,
            "raw": {k: m.raw[k] for k in _KEEP if k in m.raw}, "status": "pending",
            "created": now, "updated": now, "msgs": [],
        }
        await db.save_approval(doc)
        await _send_request(client, doc)
        log.info("approval requested for %s (chapter %s)", m.title, m.chapter)
        return "wait"

    status = doc.get("status")
    if status == "approved":
        return "post"
    if status == "cancelled":
        return "skip"

    # still pending: keep the request up to date, never spam new cards
    newer = (m.num is not None and (doc.get("num") is None or m.num > doc["num"])) or (
        m.num is None and m.chapter != doc.get("chapter")
    )
    if newer:
        await db.update_approval(
            aid, chapter=m.chapter, num=m.num, title=m.title, raw={k: m.raw[k] for k in _KEEP if k in m.raw}
        )
    if not doc.get("msgs"):                      # nobody could be notified earlier: try again
        doc.update(chapter=m.chapter, title=m.title, raw={k: m.raw[k] for k in _KEEP if k in m.raw})
        await _send_request(client, doc)
    return "wait"


# ------------------------------------------------------------------ button presses
@Client.on_callback_query(filters.regex(r"^mpa:[uc]:[0-9a-f]{16}$"))
@safe
async def decision_cb(client, cq):
    if cq.from_user.id not in config.OWNER_IDS:
        return await cq.answer("Owner only.", show_alert=True)
    _, act, aid = cq.data.split(":")
    doc = await db.get_approval(aid)
    if not doc:
        return await cq.answer("This request no longer exists.", show_alert=True)
    who = esc(cq.from_user.first_name or cq.from_user.id)

    if doc.get("status") != "pending":                 # old card or a second owner / double click
        await cq.answer(f"Already {doc.get('status')}.", show_alert=True)
        mark = "✓" if doc.get("status") == "approved" else "✕"
        return await _edit_cards(client, doc, card_text(doc, footer=f"{mark} <b>{sc(str(doc.get('status')).capitalize())}</b>"))

    if act == "c":
        if not await db.claim_approval(aid, "pending", "cancelled", decided_by=cq.from_user.id):
            return await cq.answer("Already handled.", show_alert=True)
        await cq.answer("Cancelled.")
        tail = sc("It will not be uploaded.") if config.MANHWA_APPROVAL_MODE == "series" else sc("This chapter will not be uploaded.")
        return await _edit_cards(client, doc, card_text(doc, footer=f"✕ <b>{sc('Cancelled')}</b> · {who}\n{tail}"))

    # --- Upload
    if not await db.claim_approval(aid, "pending", "approved", decided_by=cq.from_user.id):
        return await cq.answer("Already handled.", show_alert=True)
    await cq.answer("Uploading...")
    doc = await db.get_approval(aid) or doc            # fresh copy: it may hold a newer chapter now
    await _edit_cards(client, doc, card_text(doc, footer=f"… <b>{sc('Approved')}</b> · {who} · {sc('uploading')}"))

    from Plugins import manhwa_handler                  # imported here: manhwa_handler imports this module
    m = api.normalize_manhwa(doc["raw"])
    try:
        async with manhwa_handler.manhwa_poller.lock:
            done = await db.get_manhwa(m.slug)          # the poller may have uploaded it already
            already = bool(
                done and not done.get("silent") and m.num is not None
                and done.get("last_num") is not None and done["last_num"] >= m.num
            )
            if not already:
                await manhwa_handler.post_manhwa(client, m, source="approved")
    except Exception as e:
        await db.update_approval(aid, status="pending")  # buttons come back so the owner can retry
        await alert(client, f"Approved upload failed: {m.title}", exc=e, key=f"approval-post:{aid}")
        doc["status"] = "pending"
        return await _edit_cards(
            client, doc, card_text(doc, footer=f"! <b>{sc('Upload failed')}</b> — {sc('press Upload to retry')}\n<pre>{esc(e)[:300]}</pre>"),
            _keyboard(aid),
        )
    tail = f"\n{sc('Future chapters upload automatically.')}" if config.MANHWA_APPROVAL_MODE == "series" else ""
    await _edit_cards(
        client, doc,
        card_text(doc, footer=f"✓ <b>{sc('Uploaded')}</b> · {sc('chapter')} {esc(m.chapter)} · {sc('approved by')} {who}{tail}"),
    )


# ------------------------------------------------------------------ /pending
@Client.on_message(filters.command("pending") & filters.private & config.owner_only)
@safe
async def pending_cmd(client, message):
    total = await db.count_approvals("pending")
    if not total:
        return await message.reply_text(f"❐ {sc('No manhwa are waiting for approval.')}")
    docs = await db.list_approvals("pending", 10)
    await message.reply_text(
        f"❐ <b>{total}</b> {sc('manhwa waiting for approval.')}\n"
        f"›› {sc('Sending the oldest')} {len(docs)} {sc('again with buttons.')}"
    )
    for d in docs:
        await _send_request(client, d, only_to=message.from_user.id)
