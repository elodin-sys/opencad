"""Display policy for assembly review volumes across handoffs and galleries."""

VOLUME_OPACITY = 0.18


def is_review_volume(role: str, display: str = "physical") -> bool:
    return role == "fluid" or display == "envelope"
