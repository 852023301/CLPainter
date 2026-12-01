"""Read indicator stats from an existing dump without building or changing its chart."""

import json
from typing import Any


def cached_macd_stats(cache: Any) -> list:
    payload = (getattr(cache, "_chart_payload", None) or {}).get("macd_data")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return []
    stats = payload.get("stats") if isinstance(payload, dict) else None
    return stats if isinstance(stats, list) else []
