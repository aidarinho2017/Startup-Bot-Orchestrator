"""Admin bot: auth gate, stats, broadcast, link/text editing.

Access = Telegram-ID allowlist (router filter) + password (in-memory session
with TTL). All editable content lives in the DB, so edits take effect for users
within the content cache TTL, no restart needed.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Content, Link
from app.enums import Audience, Language
from app.services import admin_sessions
from app.services import broadcast
from app.services import content as content_service
from app.services import users

if TYPE_CHECKING:
    from app.bots.registry import BotRegistry

logger = logging.getLogger(__name__)

admin_router = Router(name="admin")

CONTENT_LABELS = {
    "welcome_text": "Приветствие /start",
    "template_text": "Шаблонный ответ",
    "link_block_text": "Блок ссылок (заголовок)",
    "gpt_system_prompt": "Промпт для GPT",
}
LINK_LABELS = {
    "gpt_link": "ChatGPT Startup Assistant — ссылка",
    "gemini_link": "Gemini Assistant — ссылка",
    "claude_skills_link": "Claude Skills for Startup Founders — ссылка",
}


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #
class IsAdmin(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        user = event.from_user
        return bool(user and user.id in get_settings().admin_id_set)


admin_router.message.filter(IsAdmin())
admin_router.callback_query.filter(IsAdmin())

async def _is_authed(session: AsyncSession, user_id: int) -> bool:
    return await admin_sessions.is_authenticated(session, user_id)


async def _mark_authed(session: AsyncSession, user_id: int) -> None:
    ttl = get_settings().admin_session_ttl_min
    await admin_sessions.mark_authenticated(session, user_id, ttl_minutes=ttl)


class AuthGate(StatesGroup):
    waiting_password = State()


class BroadcastFlow(StatesGroup):
    waiting_text = State()
    waiting_limit = State()
    confirm = State()


class EditContent(StatesGroup):
    waiting_value = State()


class EditLink(StatesGroup):
    waiting_value = State()


async def _require_auth(
    event: Message | CallbackQuery, state: FSMContext, session: AsyncSession
) -> bool:
    """Return True if authed; otherwise prompt for the password and return False."""
    if await _is_authed(session, event.from_user.id):
        return True
    await state.clear()
    await state.set_state(AuthGate.waiting_password)
    target = event.message if isinstance(event, CallbackQuery) else event
    await target.answer("🔒 Сессия истекла. Введите пароль:")
    if isinstance(event, CallbackQuery):
        await event.answer()
    return False


# --------------------------------------------------------------------------- #
# Keyboards
# --------------------------------------------------------------------------- #
def main_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Статистика", callback_data="menu:stats")
    kb.button(text="📣 Рассылка", callback_data="menu:broadcast")
    kb.button(text="🔗 Ссылки", callback_data="menu:links")
    kb.button(text="📝 Тексты", callback_data="menu:texts")
    kb.adjust(2)
    return kb.as_markup()


def home_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🏠 Меню", callback_data="menu:home")
    return kb.as_markup()


def language_kb(action: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for lang in Language:
        kb.button(text=lang.value, callback_data=f"{action}:lang:{lang.value}")
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.adjust(3, 1)
    return kb.as_markup()


def audience_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="Всем", callback_data="bc:aud:ALL")
    for lang in Language:
        kb.button(text=lang.value, callback_data=f"bc:aud:{lang.value}")
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.adjust(1, 3, 1)
    return kb.as_markup()


def confirm_kb(sendable: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🧪 Отправить тест", callback_data="bc:test")
    if sendable > 0:
        kb.button(text="✅ Отправить рассылку", callback_data="bc:send")
    kb.button(text="✖️ Отмена", callback_data="bc:cancel")
    kb.adjust(1)
    return kb.as_markup()


def _parse_broadcast_limit(text: str | None) -> int | None:
    raw = (text or "").strip()
    if not raw.isdigit():
        return None
    limit = int(raw)
    if limit < 1:
        return None
    return limit


async def _edit_or_send(event: CallbackQuery, text: str, markup=None) -> None:
    try:
        await event.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=markup, disable_web_page_preview=True)


# --------------------------------------------------------------------------- #
# Auth flow
# --------------------------------------------------------------------------- #
@admin_router.message(CommandStart())
async def cmd_start(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    if await _is_authed(session, message.from_user.id):
        await state.clear()
        await message.answer("Главное меню:", reply_markup=main_menu_kb())
    else:
        await state.clear()
        await state.set_state(AuthGate.waiting_password)
        await message.answer("🔒 Введите пароль для доступа к админ-панели:")


@admin_router.message(AuthGate.waiting_password)
async def process_password(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    if (message.text or "") == get_settings().admin_password:
        await _mark_authed(session, message.from_user.id)
        await state.clear()
        await message.answer("✅ Доступ разрешён.\n\nГлавное меню:", reply_markup=main_menu_kb())
    else:
        await message.answer("❌ Неверный пароль. Попробуйте ещё раз:")


@admin_router.callback_query(F.data == "menu:home")
async def cb_home(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    await state.clear()
    await _edit_or_send(cb, "Главное меню:", main_menu_kb())
    await cb.answer()


# --------------------------------------------------------------------------- #
# Stats
# --------------------------------------------------------------------------- #
@admin_router.callback_query(F.data == "menu:stats")
async def cb_stats(cb: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    if not await _require_auth(cb, state, session):
        return
    stats = await users.get_stats(session)
    by_lang = stats["by_language"]
    text = (
        "📊 <b>Пользователи</b>\n\n"
        f"Всего: {stats['total']}\n"
        f"RU: {by_lang[Language.RU]}\n"
        f"KZ: {by_lang[Language.KZ]}\n"
        f"EN: {by_lang[Language.EN]}"
    )
    # Stats text uses simple HTML; send without parse mode to keep it plain.
    await _edit_or_send(cb, text.replace("<b>", "").replace("</b>", ""), home_kb())
    await cb.answer()


# --------------------------------------------------------------------------- #
# Broadcast
# --------------------------------------------------------------------------- #
@admin_router.callback_query(F.data == "menu:broadcast")
async def cb_broadcast(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    await state.clear()
    await _edit_or_send(cb, "📣 Выберите аудиторию рассылки:", audience_kb())
    await cb.answer()


@admin_router.callback_query(F.data.startswith("bc:aud:"))
async def cb_audience(
    cb: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
    registry: "BotRegistry",
) -> None:
    if not await _require_auth(cb, state, session):
        return
    audience = Audience(cb.data.split(":")[2])
    await state.update_data(audience=audience.value)
    await state.set_state(BroadcastFlow.waiting_text)

    inactive = [l for l in audience.languages() if registry.bot_for(l) is None]
    note = ""
    if inactive:
        note = "\n⚠️ Не запущены: " + ", ".join(l.value for l in inactive)
    await _edit_or_send(
        cb, f"Аудитория: {audience.value}{note}\n\nОтправьте текст сообщения:"
    )
    await cb.answer()


@admin_router.message(BroadcastFlow.waiting_text)
async def bc_receive_text(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(message, state, session):
        return
    text = message.text or ""
    if not text.strip():
        await message.answer("Текст пустой. Отправьте сообщение для рассылки:")
        return

    await state.update_data(text=text)
    await state.set_state(BroadcastFlow.waiting_limit)
    await message.answer(
        "Введите лимит получателей на язык для этой рассылки "
        "(например: 50, 99 или 100):"
    )


@admin_router.message(BroadcastFlow.waiting_limit)
async def bc_receive_limit(
    message: Message, state: FSMContext, session: AsyncSession, registry: "BotRegistry"
) -> None:
    if not await _require_auth(message, state, session):
        return

    limit_per_language = _parse_broadcast_limit(message.text)
    if limit_per_language is None:
        await message.answer("Введите положительное число, например 50, 99 или 100:")
        return

    data = await state.get_data()
    audience = Audience(data["audience"])
    text = data.get("text", "")
    await state.update_data(limit_per_language=limit_per_language)
    await state.set_state(BroadcastFlow.confirm)

    counts = {
        lang: await users.count_active(session, lang)
        for lang in audience.languages()
    }
    limited_counts = {
        lang: min(count, limit_per_language) for lang, count in counts.items()
    }
    sendable = sum(
        count
        for lang, count in limited_counts.items()
        if registry.bot_for(lang) is not None
    )
    skipped = {
        lang: count
        for lang, count in limited_counts.items()
        if registry.bot_for(lang) is None and count > 0
    }

    preview = (
        "Подтвердите рассылку.\n\n"
        f"Аудитория: {audience.value}\n"
        f"Лимит: {limit_per_language} на язык\n"
        f"Будет отправлено: {sendable} польз."
    )
    if skipped:
        preview += "\n⚠️ Пропущены (бот не запущен): " + ", ".join(
            f"{l.value}: {c}" for l, c in skipped.items()
        )
    if sendable == 0:
        preview += "\n\nНет активных получателей — рассылку отправить нельзя."
    preview += "\n\n— — —\n" + text

    await message.answer(
        preview, reply_markup=confirm_kb(sendable), disable_web_page_preview=True
    )


@admin_router.callback_query(F.data == "bc:test", BroadcastFlow.confirm)
async def cb_bc_test(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession, bot: Bot
) -> None:
    if not await _require_auth(cb, state, session):
        return
    data = await state.get_data()
    try:
        await bot.send_message(
            cb.from_user.id, data.get("text", ""), disable_web_page_preview=True
        )
        await cb.answer("Тест отправлен вам ✅")
    except Exception:
        logger.exception("Test send failed")
        await cb.answer("Не удалось отправить тест.", show_alert=True)


@admin_router.callback_query(F.data == "bc:cancel")
async def cb_bc_cancel(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    await state.clear()
    await _edit_or_send(cb, "Рассылка отменена.\n\nГлавное меню:", main_menu_kb())
    await cb.answer()


@admin_router.callback_query(F.data == "bc:send", BroadcastFlow.confirm)
async def cb_bc_send(
    cb: CallbackQuery,
    state: FSMContext,
    session: AsyncSession,
) -> None:
    if not await _require_auth(cb, state, session):
        return
    data = await state.get_data()
    audience = Audience(data["audience"])
    text = data.get("text", "")
    limit_per_language = int(data["limit_per_language"])
    admin_chat = cb.from_user.id
    job = await broadcast.enqueue_job(
        session,
        audience,
        text,
        admin_chat_id=admin_chat,
        limit_per_language=limit_per_language,
    )
    await state.clear()
    await _edit_or_send(
        cb,
        "📣 Рассылка поставлена в очередь.\n"
        f"ID задания: {job.id}\n\n"
        "Отчёт придёт по завершении.",
    )
    await cb.answer()


async def _send_report_log(
    bot: Bot, admin_chat: int, report: broadcast.BroadcastReport
) -> None:
    if not report.log_csv:
        return

    document = BufferedInputFile(
        report.log_csv, filename=report.log_filename or "broadcast_log.csv"
    )
    try:
        await bot.send_document(
            chat_id=admin_chat, document=document, caption="CSV лог рассылки"
        )
    except Exception:
        logger.exception("Failed to send broadcast CSV log")
        try:
            await bot.send_message(
                admin_chat, "⚠️ Не удалось отправить CSV лог рассылки."
            )
        except Exception:
            logger.exception("Failed to notify admin about missing broadcast CSV log")


def _format_report(report: broadcast.BroadcastReport, audience: Audience) -> str:
    lines = [
        f"✅ Рассылка завершена (аудитория: {audience.value})",
        "",
    ]
    if report.limit_per_language:
        lines.append(f"Лимит: {report.limit_per_language} на язык")
    lines.extend(
        [
            f"Доставлено: {report.delivered}",
            f"Не доставлено: {report.failed}",
            f"Заблокировали бота: {report.blocked}",
        ]
    )
    if report.skipped:
        skipped_langs = ", ".join(l.value for l in report.skipped_languages)
        lines.append(f"Пропущено (бот не запущен — {skipped_langs}): {report.skipped}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Links editing
# --------------------------------------------------------------------------- #
@admin_router.callback_query(F.data == "menu:links")
async def cb_links(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    await state.clear()
    await _edit_or_send(
        cb, "🔗 Выберите язык для редактирования ссылок:", language_kb("links")
    )
    await cb.answer()


@admin_router.callback_query(F.data.startswith("links:lang:"))
async def cb_links_lang(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    language = Language(cb.data.split(":")[2])
    link = await session.get(Link, language)
    kb = InlineKeyboardBuilder()
    kb.button(
        text="✏️ ChatGPT", callback_data=f"links:field:{language.value}:gpt_link"
    )
    kb.button(
        text="✏️ Gemini", callback_data=f"links:field:{language.value}:gemini_link"
    )
    kb.button(
        text="✏️ Claude Skills",
        callback_data=f"links:field:{language.value}:claude_skills_link",
    )
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.adjust(2, 1, 1)
    text = (
        f"🔗 Ссылки ({language.value})\n\n"
        f"ChatGPT: {(link.gpt_link if link else None) or '—'}\n"
        f"Gemini: {(link.gemini_link if link else None) or '—'}\n"
        f"Claude Skills: {(link.claude_skills_link if link else None) or '—'}"
    )
    await _edit_or_send(cb, text, kb.as_markup())
    await cb.answer()


@admin_router.callback_query(F.data.startswith("links:field:"))
async def cb_links_field(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    _, _, lang_value, field = cb.data.split(":")
    await state.update_data(edit_lang=lang_value, edit_field=field)
    await state.set_state(EditLink.waiting_value)
    await _edit_or_send(
        cb,
        f"Отправьте новую ссылку для «{LINK_LABELS[field]}» ({lang_value}).\n"
        "Чтобы очистить — отправьте «-».",
    )
    await cb.answer()


@admin_router.message(EditLink.waiting_value)
async def links_receive_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if not await _require_auth(message, state, session):
        return
    data = await state.get_data()
    language = Language(data["edit_lang"])
    field = data["edit_field"]
    value = (message.text or "").strip()
    value = "" if value == "-" else value
    await content_service.update_link_field(session, language, field, value)
    await state.clear()
    await message.answer(
        f"✅ Ссылка обновлена ({language.value} · {LINK_LABELS[field]}).",
        reply_markup=home_kb(),
    )


# --------------------------------------------------------------------------- #
# Texts editing
# --------------------------------------------------------------------------- #
@admin_router.callback_query(F.data == "menu:texts")
async def cb_texts(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    await state.clear()
    await _edit_or_send(cb, "📝 Выберите язык для редактирования текстов:", language_kb("texts"))
    await cb.answer()


@admin_router.callback_query(F.data.startswith("texts:lang:"))
async def cb_texts_lang(
    cb: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    if not await _require_auth(cb, state, session):
        return
    language = Language(cb.data.split(":")[2])
    kb = InlineKeyboardBuilder()
    for field, label in CONTENT_LABELS.items():
        kb.button(text=label, callback_data=f"texts:field:{language.value}:{field}")
    kb.button(text="🏠 Меню", callback_data="menu:home")
    kb.adjust(1)
    await _edit_or_send(
        cb,
        f"📝 Тексты ({language.value}) — выберите что редактировать:",
        kb.as_markup(),
    )
    await cb.answer()


@admin_router.callback_query(F.data.startswith("texts:field:"))
async def cb_texts_field(cb: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    if not await _require_auth(cb, state, session):
        return
    _, _, lang_value, field = cb.data.split(":")
    language = Language(lang_value)
    await state.update_data(edit_lang=lang_value, edit_field=field)
    await state.set_state(EditContent.waiting_value)
    content = await session.get(Content, language)
    current = getattr(content, field, "") if content else ""
    await _edit_or_send(
        cb,
        f"«{CONTENT_LABELS[field]}» ({lang_value})\n\n"
        f"Текущее значение:\n— — —\n{current}\n— — —\n\n"
        "Отправьте новый текст:",
    )
    await cb.answer()


@admin_router.message(EditContent.waiting_value)
async def texts_receive_value(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if not await _require_auth(message, state, session):
        return
    data = await state.get_data()
    language = Language(data["edit_lang"])
    field = data["edit_field"]
    value = message.text or ""
    if not value.strip():
        await message.answer("Текст пустой. Отправьте непустой текст:")
        return
    await content_service.update_content_field(session, language, field, value)
    await state.clear()
    await message.answer(
        f"✅ Текст обновлён ({language.value} · {CONTENT_LABELS[field]}).",
        reply_markup=home_kb(),
    )


# --------------------------------------------------------------------------- #
# Fallback
# --------------------------------------------------------------------------- #
@admin_router.message()
async def fallback(
    message: Message, state: FSMContext, session: AsyncSession
) -> None:
    if not await _is_authed(session, message.from_user.id):
        await state.set_state(AuthGate.waiting_password)
        await message.answer("🔒 Введите пароль для доступа к админ-панели:")
        return
    await message.answer("Главное меню:", reply_markup=main_menu_kb())
