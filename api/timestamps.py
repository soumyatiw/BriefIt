from datetime import datetime, timezone


def utc_iso(value: datetime) -> str:
    """Feedparser and the database store naive UTC timestamps."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()
