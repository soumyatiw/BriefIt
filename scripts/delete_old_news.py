"""Expire news relative to the newest valid UTC publication date."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from api.database import SessionLocal
from api.models import Article, Interaction, Story, Summary, story_articles as links


def prune_news(db: Session) -> tuple[int, int]:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    latest = db.scalar(select(func.max(Article.published_at)).where(Article.published_at <= now))
    if latest is None:
        return 0, 0

    cutoff = datetime.combine(latest.date() - timedelta(days=14), datetime.min.time())
    expired = select(Article.id).where(Article.published_at < cutoff)
    # Keep mixed-age stories and undated members. Remove newly orphaned
    # stories even if the pipeline only created them this morning.
    affected = select(links.c.story_id).where(links.c.article_id.in_(expired))
    retained = select(links.c.story_id).where(~links.c.article_id.in_(expired))
    obsolete = select(Story.id).where(
        ~Story.id.in_(retained),
        Story.id.in_(affected) | (Story.created_at < cutoff),
    )
    ids = list(db.scalars(obsolete))
    if ids:
        for model in (Interaction, Summary):
            db.execute(delete(model).where(model.story_id.in_(ids)))
    db.execute(delete(links).where(links.c.article_id.in_(expired)))
    result = db.execute(delete(Article).where(Article.published_at < cutoff))
    if ids:
        db.execute(delete(Story).where(Story.id.in_(ids)))
    return result.rowcount, len(ids)


if __name__ == "__main__":
    with SessionLocal.begin() as session:
        articles, stories = prune_news(session)
    print(f"Expired {articles} articles and {stories} stories")
