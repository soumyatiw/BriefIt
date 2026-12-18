"""Regression tests using a disposable in-memory database only."""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.database import Base, get_db
from api.main import app
from api.models import Article, Interaction, Source, Story, Summary, User, story_articles
from ai_engine.nodes import summarize_node as generation, translate_node as translation
from scripts.delete_old_news import prune_news
from ai_engine.generation.briefs import parse_brief
from ai_engine.ingestion.article_text import extract_body, read_article

PARAGRAPH = " ".join(["An example sentence with ten words describing the story here."] * 16)


class NewsTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", poolclass=StaticPool,
                               connect_args={"check_same_thread": False})
        with engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        Base.metadata.create_all(engine)
        self.engine = engine
        self.sessions = sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)

        def db_override():
            with self.sessions() as db:
                yield db

        app.dependency_overrides[get_db] = db_override
        self.addCleanup(app.dependency_overrides.pop, get_db)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        with self.sessions.begin() as db:
            db.add(Source(id=1, name="Test", url="test", category="general", language="en", type="rss"))

    def story(self, db, key, date):
        db.add(Article(id=key, title="News", source_id=1, url=str(key),
                       published_at=date, clean_text=PARAGRAPH))
        db.add(Story(id=key, canonical_title="Library", created_at=datetime(2020, 1, 1)))
        db.flush()
        db.execute(story_articles.insert().values(story_id=key, article_id=key))

    def test_auth(self):
        credentials = dict(email="reader@example.com", password="test-pass")
        self.assertEqual(self.client.post("/auth/register", json=credentials).status_code, 201)
        bad = self.client.post("/auth/login", json={**credentials, "password": "incorrect"})
        self.assertEqual(bad.status_code, 401)
        token = self.client.post("/auth/login", json=credentials).json()["access_token"]
        me = self.client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(me.json()["email"], credentials["email"])

    def test_feed_queries_are_batched(self):
        with self.sessions.begin() as db:
            for key in range(1, 21):
                self.story(db, key, datetime(2025, 2, key))
                db.add(Summary(story_id=key, language="en", text="News"))
        queries = []
        event.listen(self.engine, "before_cursor_execute", lambda *args: queries.append(args[2]))
        data = self.client.get("/feed?lang=ta").json()
        self.assertEqual(data["count"], 20)
        self.assertEqual(data["stories"][0]["language"], "en")
        self.assertEqual(len(queries), 4)

    def test_retention(self):
        latest = datetime(2025, 2, 20, 22)
        with self.sessions.begin() as db:
            for key, days in enumerate([0, 15, 14, 30], 1):
                self.story(db, key, (latest - timedelta(days=days)).replace(hour=0 if days else 22))
            db.execute(story_articles.insert().values(story_id=1, article_id=4))
            db.add(User(id=1, email="reader@example.com", password_hash="test"))
            db.flush()
            db.add(Interaction(user_id=1, story_id=2, type="bookmark"))
            db.add(Summary(story_id=2, language="hi", text="पुराना"))
        with self.sessions.begin() as db:
            self.assertEqual(prune_news(db), (2, 2))
            self.assertEqual(prune_news(db), (0, 0))
            self.assertEqual({s.id for s in db.query(Story)}, {1, 3})
            self.assertEqual(db.query(Interaction).count(), 0)
            self.assertEqual(db.query(Summary).count(), 0)

    def test_source_extraction(self):
        html = b'<script type="application/ld+json">{"@graph":[{"articleBody":"Full story"}]}</script>'
        self.assertEqual(extract_body(html), "Full story")
        self.assertEqual(extract_body(b"<amp-story-page>Offer details</amp-story-page>"
                                      b"<amp-story-page>Related Stories</amp-story-page>"), "Offer details")
        with patch("ai_engine.ingestion.article_text.requests.get") as get:
            self.assertEqual(read_article("https://localhost/admin", "rss"), "rss")
            get.assert_not_called()

    def test_paragraph_validation(self):
        source = ["The city library opened on Saturday."]
        sentence = {"evidence": "The city library opened", "en": "word " * 15, "hi": "आज", "ta": "இன்று", "te": "నేడు"}
        self.assertEqual(parse_brief({"sentences": [sentence] * 9}, source), {})
        self.assertEqual(len(parse_brief({"sentences": [sentence] * 10}, source)["en"].split()), 150)
        self.assertEqual(parse_brief({"sentences": [sentence] * 10}, ["No matching evidence"]), {})

    def test_hourly_budget(self):
        with self.sessions.begin() as db:
            for key in range(1, 22):
                self.story(db, key, datetime(2025, 2, key))
        def generate(batch):
            return {key: {"en": PARAGRAPH, "hi": "आज", "ta": "இன்று", "te": "నేడు",
                          "sentiment": "Positive", "simple_hi": "आज"} for key in batch}
        with patch.object(generation, "SessionLocal", self.sessions), patch.object(
            generation, "REQUEST_INTERVAL", 0
        ), patch.object(generation, "generate_briefs", side_effect=generate) as calls:
            stats = generation.summarize_node({})["run_stats"]
            self.assertEqual(calls.call_count, 4)
            self.assertEqual(stats["summarized"], 4)
            self.assertEqual(stats["translated"], 12)
        self.assertEqual(self.client.get("/stories/21").json()["summaries"]["hi"]["simplified_text"], "आज")

    def test_feed_and_partial_translation(self):
        with self.sessions.begin() as db:
            self.story(db, 1, datetime(2025, 2, 20))
            self.story(db, 2, datetime(2025, 2, 19))
            db.add(Summary(story_id=2, language="en", text="Yesterday"))
            db.add(Summary(story_id=2, language="hi", text="कल"))
            db.add(Summary(story_id=2, language="ta", text="Yesterday"))
        with patch.object(generation, "SessionLocal", self.sessions), patch.object(
            generation, "REQUEST_INTERVAL", 0
        ), patch.object(
            generation, "generate_briefs", side_effect=[{}, {1: {"en": PARAGRAPH}}, {}]
        ):
            generation.summarize_node({})
            self.assertEqual(self.client.get("/feed").json()["stories"][0]["id"], 2)
            generation.summarize_node({})
            first = self.client.get("/feed").json()["stories"][0]
            self.assertEqual(first["id"], 1)
            self.assertEqual(first["published_at"], "2025-02-20T00:00:00+00:00")
            self.assertEqual(first["summary"], PARAGRAPH)
        values = {"hi": "आज", "ta": "இன்று", "te": "నేడు"}
        with patch.object(translation, "SessionLocal", self.sessions), patch.object(
            translation, "translate", side_effect=lambda text, lang: values[lang]
        ):
            self.assertEqual(translation.translate_node({})["run_stats"]["translated"], 5)
            self.assertEqual(translation.translate_node({})["run_stats"]["translated"], 0)
        for lang, expected in values.items():
            feed = self.client.get("/feed", params={"lang": lang}).json()["stories"]
            self.assertEqual(feed[0]["summary"], expected)
        self.assertEqual(self.client.get("/stories/2").json()["summaries"]["hi"]["text"], "कल")
