"""Build the Essential News play queue from per-source items."""
from backend.newsfeeds import Item


def _mode_ok(item: Item, mode: str) -> bool:
    if mode == "shorts":
        return item.is_short is True
    if mode == "full":
        return item.is_short is False
    return True


def build_queue(by_source: dict[str, list[Item]], modes: dict[str, str],
                played: set[str], now: float, max_age_hours: float = 24,
                per_channel: int = 5) -> list[Item]:
    max_age = max_age_hours * 3600
    lists: list[list[Item]] = []
    for source, items in by_source.items():
        if not items:
            continue
        ordered = sorted(items, key=lambda i: i.published, reverse=True)
        if ordered[0].kind == "podcast":
            candidates = ordered[:1]  # only the newest episode counts
            mode = "mixed"
        else:
            candidates = ordered
            mode = modes.get(source, "mixed")
        chosen = [i for i in candidates
                  if i.id not in played and now - i.published <= max_age
                  and _mode_ok(i, mode)][:per_channel]
        if chosen:
            lists.append(chosen)
    lists.sort(key=lambda lst: lst[0].published, reverse=True)

    queue: list[Item] = []
    for rank in range(max((len(lst) for lst in lists), default=0)):
        queue.extend(lst[rank] for lst in lists if rank < len(lst))
    return queue


def next_playable(queue: list[Item], can_play_video: bool) -> Item | None:
    for item in queue:
        if item.kind == "youtube" and not can_play_video:
            continue
        return item
    return None
