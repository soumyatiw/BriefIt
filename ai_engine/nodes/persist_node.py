"""Expire news after the pipeline has committed fresh stories and summaries."""
from ai_engine.state import PipelineState
from api.database import SessionLocal
from scripts.delete_old_news import prune_news


def persist_node(state: PipelineState) -> dict:
    with SessionLocal.begin() as db:
        articles, stories = prune_news(db)
    return {"run_stats": {**state.get("run_stats", {}), "expired_articles": articles,
                          "expired_stories": stories}}
