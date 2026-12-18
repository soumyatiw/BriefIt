"""
GET /feed?lang=en&category=technology&offset=0&limit=20
Returns stories that have at least one English summary (pipeline-processed only).
Supports pagination via offset for the "Load more" button.

GET /feed/total — returns the total count of summarized stories for pagination math.
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from api.database import get_db
from api.timestamps import utc_iso
from api.models.article import Article
from api.models.story import Story, story_articles as sa_table
from api.models.summary import Summary
from api.security import get_current_user_id_optional

router = APIRouter(prefix="/feed", tags=["feed"])

VALID_LANGS = {"en", "hi", "ta", "te"}
PAGE_SIZE   = 20


@router.get("/total")
def get_feed_total(
    category: str | None = Query(None),
    db: Session = Depends(get_db),
):
    """Returns the total count of summarized stories — used by the frontend to decide
    whether to show the Load More button."""
    q = (
        db.query(func.count(Story.id))
        .join(Summary, (Summary.story_id == Story.id) & (Summary.language == "en"))
    )
    if category:
        q = q.filter(Story.category == category)
    total = q.scalar() or 0
    return {"total": total}


@router.get("")
def get_feed(
    lang: str = Query("en"),
    category: str | None = Query(None),
    limit: int = Query(PAGE_SIZE, ge=1, le=50),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user_id: int | None = Depends(get_current_user_id_optional),
):
    if lang not in VALID_LANGS:
        lang = "en"

    # Sort by the most recent article published_at within each story,
    # so truly fresh stories always float to the top of the feed.
    latest_article_date = (
        db.query(sa_table.c.story_id, func.max(Article.published_at).label("latest"))
        .join(Article, Article.id == sa_table.c.article_id)
        .group_by(sa_table.c.story_id)
        .subquery()
    )

    # Inner-join to summaries — only stories WITH an English summary row are included.
    query = (
        db.query(Story)
        .join(Summary, (Summary.story_id == Story.id) & (Summary.language == "en"))
        .outerjoin(latest_article_date, latest_article_date.c.story_id == Story.id)
        .order_by(latest_article_date.c.latest.desc().nullslast(), Story.created_at.desc(), Story.id.desc())
    )
    if category:
        query = query.filter(Story.category == category)

    total = query.order_by(None).count()
    stories = query.offset(offset).limit(limit).all()

    story_ids = [story.id for story in stories]
    summaries = {
        (row.story_id, row.language): row
        for row in db.query(Summary).filter(
            Summary.story_id.in_(story_ids), Summary.language.in_({"en", lang})
        )
    }
    articles = {story_id: [] for story_id in story_ids}
    members = (
        db.query(sa_table.c.story_id, Article)
        .join(Article, Article.id == sa_table.c.article_id)
        .options(joinedload(Article.source))
        .filter(sa_table.c.story_id.in_(story_ids))
        .order_by(Article.published_at.desc().nullslast())
    )
    for story_id, article in members:
        articles[story_id].append(article)

    results = []
    for story in stories:
        summary = summaries.get((story.id, lang)) or summaries.get((story.id, "en"))
        member_articles = articles[story.id]
        sources_list = [
            {"name": a.source.name, "url": a.url, "title": a.title}
            for a in member_articles
            if a.source
        ]
        pub_dates = [a.published_at for a in member_articles if a.published_at]
        latest_pub = max(pub_dates) if pub_dates else None

        results.append({
            "id":           story.id,
            "title":        story.canonical_title,
            "category":     story.category,
            "sentiment":    story.sentiment,
            "summary":      summary.text if summary else "",
            "language":     summary.language if summary else lang,
            "source_count": len(sources_list),
            "created_at":   utc_iso(story.created_at),
            "published_at": utc_iso(latest_pub or story.created_at),
            "sources":      sources_list,
        })

    has_more = (offset + len(results)) < total
    return {
        "stories":  results,
        "count":    len(results),
        "offset":   offset,
        "total":    total,
        "has_more": has_more,
    }
