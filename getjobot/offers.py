"""The offer lists as text: what the program, not Claude, writes under an answer.

Standard library only. Job text is untrusted: each value is put on one line and cut, so a title cannot
imitate another offer or a heading.
"""

from typing import Any

NEW, SENT = "new_top_offers", "sent_offers"
LIST_TOOLS = (NEW, SENT)
SECTIONS = {"top": "Top 5", "more": "More"}
MAX_FIELD = 150
MAX_LINK = 500


def one_line(value: str | None, limit: int = MAX_FIELD) -> str:
    text = " ".join((value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def offer_text(position: int, offer: dict[str, Any]) -> str:
    heading = " · ".join(filter(None, (one_line(offer[key]) for key in ("title", "company", "location"))))
    state = offer.get("state", "waiting")
    facts = [offer["why"], f"CV fit {offer['cv_fit']}/10" if offer["cv_fit"] is not None else "",
             "" if state == "waiting" else f"now: {state}"]
    return "\n".join(filter(None, (f"{position}. {heading}", " · ".join(filter(None, facts)),
                                   one_line(offer["url"], MAX_LINK))))


def numbered(offers: list[dict[str, Any]]) -> list[str]:
    """One block per offer, a section's name before its first one."""
    blocks, section = [], None
    for position, offer in enumerate(offers, 1):
        if offer["section"] != section:
            section = offer["section"]
            blocks.append(SECTIONS[section])
        blocks.append(offer_text(position, offer))
    return blocks


def new_text(found: dict[str, Any]) -> str:
    counts = [f"Still being checked: {found['still_checking']}.",
              f"Held, interview style unknown: {found['held']}.",
              f"Earlier offers waiting for your decision: {found['waiting_decision']}."]
    if found["more_left"]:
        counts.append(f"{found['more_left']} more ready: ask \"show more\".")
    return "\n\n".join([*(numbered(found["offers"]) or ["No new offers."]), "\n".join(counts)])


def sent_text(found: dict[str, Any]) -> str:
    blocks = numbered(found["offers"]) or ["No offers were sent yet."]
    if found["sent_at"]:
        blocks.insert(0, f"Last list, sent {found['sent_at'][:10]}:")
    return "\n\n".join([*blocks, f"Offers waiting for your decision: {found['waiting_decision']}."])


def message(said: str, lists: dict[str, dict[str, Any]]) -> str:
    """Claude's answer with the offer lists under it."""
    shown = [text(lists[tool]) for tool, text in ((NEW, new_text), (SENT, sent_text)) if tool in lists]
    return "\n\n".join(filter(None, [said, *shown]))
