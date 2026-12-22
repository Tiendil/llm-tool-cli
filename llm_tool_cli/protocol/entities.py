import enum
from collections.abc import Hashable
from typing import NewType

AggregationKey = NewType("AggregationKey", tuple[Hashable, ...])


class Protocol(enum.StrEnum):
    human = "human"
    llm = "llm"
    automation = "automation"
