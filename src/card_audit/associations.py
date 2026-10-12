from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from card_audit.models import ApplicationRecord, EvidenceSubject, OperatorApplicant
from card_audit.normalization import address, mailing_address, person_key, phone, region


def operators_for(record: ApplicationRecord) -> list[OperatorApplicant]:
    """Return the plural operator view while keeping old records readable."""
    if record.operators:
        return record.operators
    if any((record.operator_name, record.operator_id, record.operator_phone, record.operator_card_no)):
        return [
            OperatorApplicant(
                sequence=1,
                name=record.operator_name,
                person_id=record.operator_id,
                phone=record.operator_phone,
                card_no=record.operator_card_no,
            )
        ]
    return []


@dataclass(slots=True)
class AssociationIndex:
    records: list[ApplicationRecord]
    companies_by_legal: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    companies_by_operator: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    records_by_operator: dict[str, list[ApplicationRecord]] = field(
        default_factory=lambda: defaultdict(list)
    )
    records_by_legal: dict[str, list[ApplicationRecord]] = field(
        default_factory=lambda: defaultdict(list)
    )
    legal_people_by_operator: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    roles_by_person: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    companies_by_person: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    phones_by_person: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    people_by_phone: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    person_occurrences_by_phone: dict[str, list[EvidenceSubject]] = field(
        default_factory=lambda: defaultdict(list)
    )
    person_occurrences_by_key: dict[str, list[EvidenceSubject]] = field(
        default_factory=lambda: defaultdict(list)
    )
    person_labels: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    companies_by_business_address: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    records_by_business_address: dict[str, list[ApplicationRecord]] = field(
        default_factory=lambda: defaultdict(list)
    )
    companies_by_mailing_address: dict[str, set[str]] = field(
        default_factory=lambda: defaultdict(set)
    )
    records_by_mailing_address: dict[str, list[ApplicationRecord]] = field(
        default_factory=lambda: defaultdict(list)
    )
    records_by_region: dict[str, list[ApplicationRecord]] = field(
        default_factory=lambda: defaultdict(list)
    )

    @classmethod
    def build(cls, records: list[ApplicationRecord]) -> "AssociationIndex":
        index = cls(records=records)
        for record in records:
            company = record.unified_social_credit_code or record.company_name
            legal_key = person_key(record.legal_person_id, record.legal_person_name)
            agent_key = person_key(record.agent_id, record.agent_name)

            if legal_key:
                index.companies_by_legal[legal_key].add(company)
                index.records_by_legal[legal_key].append(record)
            for operator in operators_for(record):
                operator_key = person_key(operator.person_id, operator.name)
                if not operator_key:
                    continue
                index.companies_by_operator[operator_key].add(company)
                index.records_by_operator[operator_key].append(record)
                if legal_key:
                    index.legal_people_by_operator[operator_key].add(legal_key)

            role_values = [
                (
                    "法人",
                    legal_key,
                    record.legal_person_name,
                    record.legal_person_id,
                    record.legal_person_phone,
                ),
                (
                    "经办人",
                    agent_key,
                    record.agent_name,
                    record.agent_id,
                    record.agent_phone,
                ),
            ]
            role_values.extend(
                (
                    "操作员",
                    person_key(operator.person_id, operator.name),
                    operator.name,
                    operator.person_id,
                    operator.phone,
                )
                for operator in operators_for(record)
            )
            for role, key, label, person_id, role_phone in role_values:
                if not key:
                    continue
                index.roles_by_person[key].add(role)
                index.companies_by_person[key].add(company)
                if label:
                    index.person_labels[key].add(label)
                normalized_phone = phone(role_phone)
                occurrence = EvidenceSubject(
                    role=role,
                    name=label,
                    person_id=person_id,
                    phone=normalized_phone,
                    application_no=record.application_no,
                    company_name=record.company_name,
                    unified_social_credit_code=record.unified_social_credit_code,
                    application_time=record.application_time,
                    source_sheet=record.source_sheet,
                    source_row=record.source_row,
                )
                if not any(
                    item.application_no == occurrence.application_no
                    and item.role == occurrence.role
                    and item.person_id == occurrence.person_id
                    and item.name == occurrence.name
                    for item in index.person_occurrences_by_key[key]
                ):
                    index.person_occurrences_by_key[key].append(occurrence)
                if normalized_phone:
                    index.phones_by_person[key].add(normalized_phone)
                    index.people_by_phone[normalized_phone].add(key)
                    if not any(
                        item.application_no == occurrence.application_no
                        and item.role == occurrence.role
                        and item.person_id == occurrence.person_id
                        and item.name == occurrence.name
                        for item in index.person_occurrences_by_phone[normalized_phone]
                    ):
                        index.person_occurrences_by_phone[normalized_phone].append(
                            occurrence
                        )

            business_address = address(record.company_address)
            normalized_mailing = mailing_address(
                record.mailing_info,
                (
                    record.agent_name,
                    record.legal_person_name,
                    *(operator.name for operator in operators_for(record)),
                ),
            )
            if business_address:
                index.companies_by_business_address[business_address].add(company)
                index.records_by_business_address[business_address].append(record)
            if normalized_mailing:
                index.companies_by_mailing_address[normalized_mailing].add(company)
                index.records_by_mailing_address[normalized_mailing].append(record)
            record_region = region(record.company_address)
            if record_region:
                index.records_by_region[record_region].append(record)
        return index

    def person_label(self, key: str) -> str:
        labels = sorted(self.person_labels.get(key, set()))
        return "/".join(labels) or key

    def person_occurrences_for_phone(self, number: str) -> list[EvidenceSubject]:
        """Return de-duplicated application occurrences for a normalized phone."""
        return [
            item.model_copy(deep=True)
            for item in self.person_occurrences_by_phone.get(phone(number), [])
        ]

    def person_occurrences_for_key(self, key: str) -> list[EvidenceSubject]:
        """Return de-duplicated role/application occurrences for one person."""
        return [
            item.model_copy(deep=True)
            for item in self.person_occurrences_by_key.get(key, [])
        ]
