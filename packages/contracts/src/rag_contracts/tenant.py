"""Tenant identity, authorization context, and classification constants."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Classification(StrEnum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"


CLASSIFICATION_RANK: dict[Classification, int] = {
    Classification.PUBLIC: 0,
    Classification.INTERNAL: 1,
    Classification.CONFIDENTIAL: 2,
    Classification.RESTRICTED: 3,
}


def classification_to_rank(value: Classification | str) -> int:
    """Convert a classification label to its ordered integer rank."""
    classification = value if isinstance(value, Classification) else Classification(value)
    return CLASSIFICATION_RANK[classification]


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Immutable tenant scope derived only from verified identity claims."""

    tenant_id: str
    user_id: str
    groups: tuple[str, ...] | frozenset[str] = ()
    roles: frozenset[str] = frozenset()
    max_classification: Classification | str | None = None
    trace_id: str | None = None
    max_classification_rank: int | None = None

    def __post_init__(self) -> None:
        if not self.tenant_id.strip():
            raise ValueError("tenant_id must be non-empty")
        if not self.user_id.strip():
            raise ValueError("user_id must be non-empty")
        if self.trace_id is not None and not self.trace_id.strip():
            raise ValueError("trace_id must be non-empty")

        tenant_id = self.tenant_id.strip()
        user_id = self.user_id.strip()
        groups = tuple(dict.fromkeys(group.strip() for group in self.groups if group.strip()))
        roles = frozenset(role.strip() for role in self.roles if role.strip())

        classification: Classification | None
        if self.max_classification is None:
            if self.max_classification_rank is None:
                classification = Classification.INTERNAL
            else:
                classification = next(
                    (
                        value
                        for value, rank_value in CLASSIFICATION_RANK.items()
                        if rank_value == self.max_classification_rank
                    ),
                    None,
                )
                if classification is None:
                    raise ValueError("max_classification_rank must be between 0 and 3")
        else:
            classification = (
                self.max_classification
                if isinstance(self.max_classification, Classification)
                else Classification(self.max_classification)
            )
        assert classification is not None
        derived_rank = classification_to_rank(classification)
        rank = (
            derived_rank
            if self.max_classification_rank is None
            else self.max_classification_rank
        )
        if not 0 <= rank <= 3:
            raise ValueError("max_classification_rank must be between 0 and 3")
        if self.max_classification is not None and rank != derived_rank:
            raise ValueError("max_classification and max_classification_rank disagree")

        object.__setattr__(self, "tenant_id", tenant_id)
        object.__setattr__(self, "user_id", user_id)
        object.__setattr__(self, "groups", groups)
        object.__setattr__(self, "roles", roles)
        object.__setattr__(self, "max_classification", classification)
        object.__setattr__(self, "trace_id", self.trace_id.strip() if self.trace_id else None)
        object.__setattr__(self, "max_classification_rank", rank)

    @property
    def effective_principals(self) -> tuple[str, ...]:
        """Return the user and groups used for document ACL matching."""
        return tuple(sorted({self.user_id, *self.groups}))
