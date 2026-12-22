"""The base of the collector's own models."""

from pydantic import BaseModel, ConfigDict


class Model(BaseModel):
    """Base of the collector's models: unknown fields are refused, values are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)
