"""Labels and the validated answer shape of the reply classifier.

Needed so the model's JSON is checked before the app uses it (an invalid answer is a failure,
never text to use) and so the model can only ever name the six real categories; "unclear" and
"unclassified" are decided by the app (D-094), and "other" only by a person. ReplyLabel mirrors
mail.models.ReplyCategory instead of importing it, because `ai` sits below `mail`
(ARCHITECTURE.md); a test fails if the two differ. classify.py builds its request and reads its
answer with these types.
"""

import enum
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ReplyLabel(enum.StrEnum):
    """Reply categories by the same values as mail.models.ReplyCategory (a mirror)."""

    INTERESTED = "interested"
    NOT_NOW = "not_now"
    NOT_INTERESTED = "not_interested"
    OUT_OF_OFFICE = "out_of_office"
    WRONG_PERSON = "wrong_person"
    UNSUBSCRIBE = "unsubscribe"
    UNCLEAR = "unclear"  # set by the app: confidence below the threshold
    UNCLASSIFIED = "unclassified"  # set by the app: the AI was unavailable or answered badly
    OTHER = "other"  # set only by a person when marking a reply handled


# The only labels the model may choose from (D-030).
MODEL_LABELS: Final = (
    ReplyLabel.INTERESTED,
    ReplyLabel.NOT_NOW,
    ReplyLabel.NOT_INTERESTED,
    ReplyLabel.OUT_OF_OFFICE,
    ReplyLabel.WRONG_PERSON,
    ReplyLabel.UNSUBSCRIBE,
)


class ClassifierOutput(BaseModel):
    """The model's answer: one of the six categories and a confidence from 0 to 1."""

    model_config = ConfigDict(extra="ignore")

    category: ReplyLabel
    confidence: float = Field(ge=0, le=1)

    @field_validator("category")
    @classmethod
    def _model_may_not_pick_app_labels(cls, value: ReplyLabel) -> ReplyLabel:
        """Reject "unclear", "unclassified" and "other": the model may never decide those."""
        if value not in MODEL_LABELS:
            raise ValueError("category is not one the model may choose")
        return value


def build_response_schema() -> dict[str, Any]:
    """Return the JSON schema the provider is asked to follow."""
    return {
        "type": "object",
        "properties": {
            "category": {"type": "string", "enum": [label.value for label in MODEL_LABELS]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "required": ["category", "confidence"],
    }
