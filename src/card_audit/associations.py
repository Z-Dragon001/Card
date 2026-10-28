from __future__ import annotations

from dataclasses import dataclass

from card_audit.models import ApplicationRecord, OperatorApplicant


def operators_for(record: ApplicationRecord) -> list[OperatorApplicant]:
    """Plural crawler records, with a scalar fallback for explicit legacy sources."""
    if record.operators:
        return record.operators
    if any((record.operator_name,record.operator_id,record.operator_phone,record.operator_card_no)):
        return [OperatorApplicant(sequence=1,name=record.operator_name,person_id=record.operator_id,
                                  phone=record.operator_phone,card_no=record.operator_card_no)]
    return []


@dataclass(slots=True)
class AssociationIndex:
    """Immutable-by-convention source snapshot; the current engine builds scoped indexes once."""
    records: list[ApplicationRecord]

    @classmethod
    def build(cls,records: list[ApplicationRecord]) -> 'AssociationIndex':
        return cls(records=records)
