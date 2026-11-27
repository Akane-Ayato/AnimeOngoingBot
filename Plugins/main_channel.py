"""
Manhwa MAIN channel: complete series posts made by hand with
    /manga_post <series detail url>      e.g. /manga_post https://b.toonking.xyz/api/local-manga?id=eleceed
    /manga_post <slug>                   shortcut for the same url
Poster (manhwa-main-poster design) + small-caps caption + four coloured buttons:
    [ʀᴇᴀᴅ ᴄʜᴀᴘᴛᴇʀs (blue)] [ᴜᴘᴅᴀᴛᴇꜱ (blue)]
    [Mᴀɪɴ Cʜɴʟ (red)]       [ᴄᴏᴍᴍᴜɴɪᴛʏ (green)]
Button colours are Kurigram ButtonStyle values. If Telegram ever refuses them the post is retried
with plain buttons, then as text.
"""
import logging
from typing import Optional
from urllib.parse import quote

from pyrogram import Client, enums, filters
from pyrogram.errors import RPCError
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
from Plugins import api_handler as api
from Plugins import postmaker
from Plugins.logger_error_handler import alert, safe
from Plugins.tg_utils import flood_safe
from Plugins.UI_design import LINE, NO_PREVIEW, esc, sc

log = logging.getLogger("AnimeBot.main_channel")

# button texts exactly as designed
TXT_READ = "ʀᴇᴀᴅ ᴄʜᴀᴘᴛᴇʀs"
TXT_UPDATES = "ᴜᴘᴅᴀᴛᴇꜱ"
TXT_MAIN = "Mᴀɪɴ Cʜɴʟ"
TXT_COMMUNITY = "ᴄᴏᴍᴍᴜɴɪᴛʏ"


def enabled() -> bool:
    return config.MANHWA_MAIN_CHANNEL_ID is not None


def build_markup(m: "api.Manhwa", styled: bool = True) -> InlineKeyboardMarkup:
    def btn(text: str, url: str, style) -> InlineKeyboardButton:
        return InlineKeyboardButton(text, url=url, style=style) if styled else InlineKeyboardButton(text, url=url)

    S = enums.ButtonStyle
    return InlineKeyboardMarkup([
        [btn(TXT_READ, postmaker.series_url(m), S.PRIMARY), btn(TXT_UPDATES, config.MAIN_UPDATES_URL, S.PRIMARY)],
        [btn(TXT_MAIN, config.MAIN_CHANNEL_URL, S.DANGER), btn(TXT_COMMUNITY, config.MAIN_COMMUNITY_URL, S.SUCCESS)],
    ])


async def post_main(client, m: "api.Manhwa"):
    """
    poster + coloured buttons -> poster + plain buttons -> text + plain buttons.
    Raises only if even the text post fails.
    """
    if not enabled():
        raise RuntimeError("MANHWA_MAIN_CHANNEL_ID is not set")
    poster = await postmaker.make_main_poster(m)
    caption = postmaker.build_main_caption(m)

    attempts = []
    if poster:
        attempts += [("poster+coloured buttons", True, True), ("poster+plain buttons", True, False)]
    attempts.append(("text+plain buttons", False, False))

    last_err: Optional[Exception] = None
    for idx, (label, with_photo, styled) in enumerate(attempts):
        markup = build_markup(m, styled=styled)
        try:
            if with_photo:
                msg = await flood_safe(
                    client.send_photo, config.MANHWA_MAIN_CHANNEL_ID, poster, caption=caption, reply_markup=markup
                )
            else:
                msg = await flood_safe(
                    client.send_message, config.MANHWA_MAIN_CHANNEL_ID, caption,
                    reply_markup=markup, link_preview_options=NO_PREVIEW,
                )
            if idx > 0:
                log.warning("main post for %s used fallback '%s' (last error: %s)", m.title, label, last_err)
                await alert(client, f"Main channel post used fallback '{label}'", f"{m.title}: {last_err}", key=f"main-fallback:{label}")
            return msg
        except RPCError as e:
            last_err = e
            log.warning("main channel attempt '%s' failed for %s: %s", label, m.title, e)
    raise last_err or RuntimeError("main channel post failed")


@Client.on_message(filters.command("manga_post") & filters.private & config.owner_only)
@safe
async def manga_post_cmd(client, message):
    if not enabled():
        return await message.reply_text(f"❐ {sc('Set MANHWA_MAIN_CHANNEL_ID in the config first.')}")
    args = message.command[1:]
    if not args:
        return await message.reply_text(
            f"❐ <b>{sc('Usage')}</b>\n<code>/manga_post https://b.toonking.xyz/api/local-manga?id=eleceed</code>\n"
            f"›› {sc('Or just the slug')} : <code>/manga_post eleceed</code>"
        )
    arg = args[0]
    url = arg if arg.lower().startswith(("http://", "https://")) else f"{config.MANHWA_API}?id={quote(arg, safe='-._~')}"

    status = await message.reply_text(f"❐ {sc('Reading the series...')}")
    try:
        m = await api.fetch_manga_detail(url)
    except api.ApiError as e:
        return await status.edit_text(f"❐ <b>{sc('Could not read that link')}</b>\n<pre>{esc(e)[:500]}</pre>")
    problem = api.slug_problem(m.slug)
    if problem:
        return await status.edit_text(f"❐ <b>{sc('Blocked')}</b> — {esc(problem)}\n<code>{esc(m.slug)[:120]}</code>")

    await status.edit_text(f"❐ {sc('Making the poster and posting')} <b>{esc(m.title)}</b>...")
    await post_main(client, m)
    await status.edit_text(
        f"❐ <b>{sc('Posted')}</b> {esc(m.title)}\n{LINE}\n"
        f"›› {sc('Channel')} : {sc('manhwa main')} · {sc('Chapters')} {esc(m.chapters)}",
        link_preview_options=NO_PREVIEW,
    )
