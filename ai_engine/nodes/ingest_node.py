from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from api.database import SessionLocal
from api.models.source import Source
from api.models.article import Article
from ai_engine.ingestion.rss_scraper import parse_feed
from ai_engine.ingestion.html_scraper import fetch_and_parse
from ai_engine.state import PipelineState

# Keep this in sync with any "type": "static" entries in sources.json.
STATIC_SELECTORS: dict[str, dict] = {}

# Hard cap on *new* articles per pipeline run (already-seen URLs don't count).
INGEST_BATCH_LIMIT = 60


def ingest_node(state: PipelineState) -> dict:
    db: Session = SessionLocal()
    raw_articles: list[dict] = []
    errors: list[str] = []
    try:
        # Pre-load all known URLs so we only count *new* articles toward the cap.
        existing_urls: set[str] = {row[0] for row in db.query(Article.url).all()}

        sources = db.query(Source).all()
        if not sources:
            raise RuntimeError("No feeds configured. Run python -m scripts.seed_sources")
        now = datetime.utcnow()
        cutoff = now - timedelta(hours=48)
        for source in sources:
            try:
                if source.type == "rss":
                    articles = parse_feed(source.url)
                elif source.type == "static":
                    config = STATIC_SELECTORS.get(source.name)
                    if not config:
                        print(f"[ingest_node] no selector config for '{source.name}', skipping")
                        continue
                    articles = fetch_and_parse(source.url, config)
                else:
                    continue

                for a in articles:
                    # Only spend embedding slots on articles eligible for clustering.
                    if not a.get("published_at") or not cutoff <= a["published_at"] <= now:
                        continue
                    if a["url"] in existing_urls:
                        continue
                    existing_urls.add(a["url"])
                    a["source_id"] = source.id
                    raw_articles.append(a)

                source.health_status = "ok"
            except Exception as e:
                errors.append(f"{source.name}: {e}")
                source.health_status = "error"
            finally:
                source.last_scraped_at = datetime.utcnow()
        raw_articles.sort(key=lambda a: a["published_at"], reverse=True)
        del raw_articles[INGEST_BATCH_LIMIT:]
        db.commit()
    finally:
        db.close()

    print(f"[ingest_node] fetched {len(raw_articles)} genuinely new articles")
    return {
        "raw_articles": raw_articles,
        "run_stats": {"ingested": len(raw_articles), "ingest_errors": errors},
    }
