"""Store the exact plan for the map linked by an API response."""

from uuid import UUID, uuid4

from django.core.cache import cache


MAP_PLAN_TTL_SECONDS = 24 * 60 * 60


def save_map_plan(plan: dict) -> UUID:
    plan_id = uuid4()
    cache.set(f"map-plan:{plan_id.hex}", plan, timeout=MAP_PLAN_TTL_SECONDS)
    return plan_id


def load_map_plan(plan_id: UUID) -> dict | None:
    return cache.get(f"map-plan:{plan_id.hex}")
