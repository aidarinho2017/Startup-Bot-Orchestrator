"""Idempotent seeding of default editable content for every language.

Seeds RU/KZ/EN even though the RU bot is not run yet, so the texts/links are
ready the moment RU is switched on. Re-running never overwrites admin edits
(``ON CONFLICT DO NOTHING`` for content; ``ON CONFLICT DO UPDATE … WHERE IS NULL``
for links so the default URL is set only when the admin hasn't configured one yet).
Run standalone after migrations with::

    python -m app.seed
"""

from __future__ import annotations

import asyncio

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.engine import dispose_engine, session_scope
from app.db.models import Content, Link
from app.enums import Language

CHATGPT_URL = "https://chatgpt.com/g/g-6a265fe78ff08191a401481f3b343b13-kbtu-ai-startup-incubator"
GEMINI_URL = "https://gemini.google.com/gem/1SzLIb52K3zKxqCz70gqVm9P42d-RThn1?usp=sharing"
CLAUDE_SKILLS_URL = "https://github.com/startup-course-com/Best-Claude-Skills-by-AI-Startup-Course.com"

# Body texts do NOT contain a links lead-in; the shared link block (link_block_text
# + the URLs from the links table) is appended to every outbound message.
DEFAULT_CONTENT: dict[Language, dict[str, str]] = {
    Language.RU: {
        "welcome_text": (
            "Добро пожаловать в AI-помощник стартап-инкубатора! "
            "Мы поможем вам начать работу над стартап-идеей."
        ),
        "template_text": (
            "Спасибо за сообщение! Чтобы детально проработать стартап-идею, "
            "переходите к нашим ассистентам."
        ),
        "link_block_text": "Используйте наших ассистентов:",
        "gpt_system_prompt": (
            "Ты — дружелюбный AI-ассистент стартап-инкубатора. Всегда отвечай на "
            "русском языке. Отвечай коротко: 2–4 предложения, тёплым и ободряющим "
            "тоном. Дай полезный первичный комментарий по идее пользователя, но не "
            "проводи полноценную или формальную консультацию. Не выдумывай факты, "
            "имена, даты и цифры — если чего-то не знаешь, кратко об этом скажи. Не "
            "вставляй ссылки сам — они будут добавлены автоматически. Заверши ответ "
            "мягким предложением воспользоваться нашими ассистентами для более "
            "глубокой проработки."
        ),
        "gpt_link": CHATGPT_URL,
        "gemini_link": GEMINI_URL,
        "claude_skills_link": CLAUDE_SKILLS_URL,
    },
    Language.KZ: {
        "welcome_text": (
            "Стартап-инкубатордың AI-көмекшісіне қош келдіңіз! Біз сізге стартап-"
            "идеяңызбен жұмысты бастауға көмектесеміз."
        ),
        "template_text": (
            "Хабарламаңыз үшін рахмет! Стартап-идеяңызды егжей-тегжейлі пысықтау "
            "үшін біздің көмекшілерге өтіңіз."
        ),
        "link_block_text": "Біздің көмекшілерді пайдаланыңыз:",
        "gpt_system_prompt": (
            "Сен — стартап-инкубатордың достық AI-көмекшісісің. Әрқашан қазақ "
            "тілінде жауап бер. Қысқа жауап бер: 2–4 сөйлем, жылы әрі қолдау "
            "білдіретін үнмен. Пайдаланушының идеясы бойынша пайдалы алғашқы пікір "
            "айт, бірақ толық немесе ресми кеңес берме. Фактілерді, аттарды, "
            "күндер мен сандарды ойдан шығарма — білмесең, қысқаша айт. "
            "Сілтемелерді өзің қоспа — олар автоматты түрде қосылады. Жауабыңды "
            "идеяны тереңірек пысықтау үшін біздің көмекшілерге жүгінуді ұсынумен "
            "аяқта."
        ),
        "gpt_link": CHATGPT_URL,
        "gemini_link": GEMINI_URL,
        "claude_skills_link": CLAUDE_SKILLS_URL,
    },
    Language.EN: {
        "welcome_text": (
            "Welcome to the startup incubator's AI assistant! We'll help you start "
            "working on your startup idea."
        ),
        "template_text": (
            "Thanks for your message! To work through your startup idea in detail, "
            "use our assistants."
        ),
        "link_block_text": "Use our assistants:",
        "gpt_system_prompt": (
            "You are the friendly AI assistant of a startup incubator. Always "
            "answer in English. Keep replies short: 2–4 sentences, warm and "
            "encouraging. Give a useful first-pass comment on the user's idea, but "
            "do not provide a full or formal consultation. Never invent facts, "
            "names, dates, or figures — if you don't know, say so briefly. Do not "
            "add links yourself — they will be appended automatically. End your "
            "reply by gently suggesting the user turn to our assistants for deeper "
            "work."
        ),
        "gpt_link": CHATGPT_URL,
        "gemini_link": GEMINI_URL,
        "claude_skills_link": CLAUDE_SKILLS_URL,
    },
}

CONTENT_FIELDS = {"welcome_text", "template_text", "link_block_text", "gpt_system_prompt"}


async def seed_defaults(session: AsyncSession) -> None:
    for language, data in DEFAULT_CONTENT.items():
        content_data = {k: v for k, v in data.items() if k in CONTENT_FIELDS}
        await session.execute(
            pg_insert(Content)
            .values(language=language, **content_data)
            .on_conflict_do_nothing(index_elements=["language"])
        )

        link_stmt = pg_insert(Link).values(
            language=language,
            gpt_link=data.get("gpt_link"),
            gemini_link=data.get("gemini_link"),
            claude_skills_link=data.get("claude_skills_link"),
        )
        await session.execute(
            link_stmt.on_conflict_do_update(
                index_elements=["language"],
                set_={
                    "gpt_link": func.coalesce(
                        Link.gpt_link, link_stmt.excluded.gpt_link
                    ),
                    "gemini_link": func.coalesce(
                        Link.gemini_link, link_stmt.excluded.gemini_link
                    ),
                    "claude_skills_link": func.coalesce(
                        Link.claude_skills_link,
                        link_stmt.excluded.claude_skills_link,
                    ),
                },
                where=(
                    Link.gpt_link.is_(None)
                    | Link.gemini_link.is_(None)
                    | Link.claude_skills_link.is_(None)
                ),
            )
        )


async def _main() -> None:
    async with session_scope() as session:
        await seed_defaults(session)
    await dispose_engine()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(_main())
