"""Publish fresh stories in bounded multilingual batches."""
import logging
import time

from sqlalchemy import func

from ai_engine.generation.briefs import generate_briefs, MIN_WORDS
from ai_engine.ingestion.article_text import read_article
from ai_engine.nodes.translate_node import SCRIPTS, valid
from ai_engine.state import PipelineState
from ai_engine.understanding.classifier import classify_category
from api.database import SessionLocal
from api.models import Article, Story, Summary, story_articles

logger = logging.getLogger(__name__)
EXCERPT = "Source excerpt: "
# Four calls per hourly run = 96 calls/day. Allow the token bucket to refill.
REQUEST_INTERVAL = 62
BATCH_SIZE = 1
MAX_BATCHES = 4


def summarize_node(state: PipelineState) -> dict:
    stats = dict(state.get("run_stats", {}))
    summarized = failed = translated = 0
    with SessionLocal() as db:
        latest = (db.query(story_articles.c.story_id, func.max(Article.published_at).label("date"))
                  .join(Article, Article.id == story_articles.c.article_id)
                  .group_by(story_articles.c.story_id).subquery())
        # Legacy one-line summaries must be eligible for regeneration.
        finished = {key for key, text in db.query(Summary.story_id, Summary.text)
                    .filter(Summary.language == "en")
                    if not text.startswith(EXCERPT) and len(text.split()) >= MIN_WORDS}
        ids = [row.story_id for row in db.query(latest.c.story_id)
               .filter(~latest.c.story_id.in_(finished))
               .order_by(latest.c.date.desc().nullslast(), latest.c.story_id.desc())
               .limit(3 * BATCH_SIZE * MAX_BATCHES)]
        snippets = {key: [] for key in ids}
        members = (db.query(story_articles.c.story_id, Article.title, Article.clean_text, Article.url)
                   .join(Article, Article.id == story_articles.c.article_id)
                   .filter(story_articles.c.story_id.in_(ids))
                   .order_by(Article.published_at.desc().nullslast()))
        for key, title, content, url in members:
            if len(snippets[key]) < 2:
                snippets[key].append((title, content or "", url))

    ids = []
    for key, sources in snippets.items():
        limit = 4400 // max(1, len(sources))
        texts = [read_article(url, content)[:limit] for _, content, url in sources]
        if sum(len(t.split()) for t in texts) < 100:
            continue
        snippets[key] = [f"{source[0]}\n{text}" for source, text in zip(sources, texts)]
        ids.append(key)
        if len(ids) == BATCH_SIZE * MAX_BATCHES:
            break
    available = True
    for start in range(0, len(ids), BATCH_SIZE):
        keys = ids[start:start + BATCH_SIZE]
        if start and available:
            time.sleep(REQUEST_INTERVAL)
        briefs = generate_briefs({key: snippets[key] for key in keys}) if available else {}
        if not briefs:
            available = False
            logger.warning("No provider response. Deferring remaining stories.")
        with SessionLocal.begin() as db:
            for key in keys:
                story = db.get(Story, key)
                story.category = classify_category(story.canonical_title, " ".join(snippets[key]))
                brief = briefs.get(key, {})
                previous = db.query(Summary).filter_by(story_id=key, language="en").first()
                if len(brief.get("en", "").split()) < MIN_WORDS:
                    failed += 1
                    continue
                if brief.get("sentiment") in {"Positive", "Neutral", "Negative"}:
                    story.sentiment = brief["sentiment"]
                story.perspective_note = brief.get("perspective") or None
                if previous:
                    db.query(Summary).filter_by(story_id=key).delete()
                db.add(Summary(story_id=key, language="en", text=brief["en"],
                               simplified_text=brief.get("simple") or None))
                summarized += 1
                for lang in SCRIPTS:
                    if valid(brief.get(lang), lang):
                        simple = brief.get(f"simple_{lang}")
                        db.add(Summary(story_id=key, language=lang, text=brief[lang],
                                       simplified_text=simple if valid(simple, lang) else None))
                        translated += 1
    return {"run_stats": {**stats, "summarized": summarized, "summarize_failed": failed,
                          "translated": translated}}
