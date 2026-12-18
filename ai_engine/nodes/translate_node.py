"""Repair missing or mislabeled translations independently, newest stories first."""
import logging
import re

from sqlalchemy import func

from ai_engine.generation.translator import _translate_via_google
from ai_engine.state import PipelineState
from api.database import SessionLocal
from api.models import Article, Summary, story_articles

logger = logging.getLogger(__name__)
SCRIPTS = {"hi": r"[\u0900-\u097f]", "ta": r"[\u0b80-\u0bff]", "te": r"[\u0c00-\u0c7f]"}


def valid(text, lang):
    return bool(text and re.search(SCRIPTS[lang], text))


def translate(text, lang):
    # The hourly Groq budget is reserved for multilingual brief generation.
    result = _translate_via_google([text], lang)
    return result[0] if result else None


def translate_node(state: PipelineState) -> dict:
    translated = state.get("run_stats", {}).get("translated", 0)
    failed = skipped = 0
    with SessionLocal() as db:
        dates = (db.query(story_articles.c.story_id, func.max(Article.published_at).label("latest"))
                 .join(Article, Article.id == story_articles.c.article_id)
                 .group_by(story_articles.c.story_id).subquery())
        english = (db.query(Summary.story_id, Summary.text, Summary.simplified_text)
                   .join(dates, dates.c.story_id == Summary.story_id)
                   .filter(Summary.language == "en")
                   .order_by(dates.c.latest.desc().nullslast()).all())
        existing = {(s.story_id, s.language): s for s in
                    db.query(Summary.id, Summary.story_id, Summary.language,
                             Summary.text, Summary.simplified_text)
                    .filter(Summary.language.in_(SCRIPTS))}
    for source in english:
        for lang in SCRIPTS:
            row = existing.get((source.story_id, lang))
            main = row.text if row and valid(row.text, lang) else None
            simple = row.simplified_text if row and valid(row.simplified_text, lang) else None
            if main:
                skipped += 1
                continue
            if failed >= 3 or translated + failed >= 90:
                break
            main = main or translate(source.text, lang)
            if not valid(main, lang):
                failed += 1
                logger.warning("Translation unavailable for story %s in %s", source.story_id, lang)
                continue
            if source.simplified_text and not simple:
                simple = translate(source.simplified_text, lang)
                if not valid(simple, lang):
                    simple = None
            with SessionLocal.begin() as db:
                target = db.get(Summary, row.id) if row else Summary(story_id=source.story_id, language=lang)
                target.text = main
                target.simplified_text = simple
                db.add(target)
            translated += 1
    return {"run_stats": {**state.get("run_stats", {}), "translated": translated,
                          "translate_failed": failed, "translate_skipped": skipped}}
