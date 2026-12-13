"""DLN-101 Guts Man: builds dbt models over the lab's eval data. In training."""

import os
from pathlib import Path

from light_labs import config
from light_labs.core import skills

HERE = Path(__file__).resolve().parent
ENTRY = config.robot("Guts Man")

NAME = ENTRY["name"]
# His model in dln.json once a dbt-model fight has picked one ("tbd: ..." until then);
# GUTS_MAN_MODEL tries another by hand. Empty: he has none and writes nothing.
MODEL = os.environ.get("GUTS_MAN_MODEL") or (
    ENTRY["model"].removeprefix("ollama:") if ENTRY["model"].startswith("ollama:") else ""
)


def system_prompt(text=""):
    """Persona + skills; on-match skills load when `text` triggers them."""
    loaded = skills.for_robot(ENTRY.get("skills", []))
    return "\n\n".join(
        part for part in ((HERE / "persona.md").read_text(), skills.render(loaded, text)) if part
    )
