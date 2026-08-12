from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from card_audit.models import ApplicationRecord
from card_audit.normalization import address, person_key, phone, region


@dataclass(slots=True)
class AssociationIndex:
    records: list[ApplicationRecord]
    companies_by_legal: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    companies_by_operator: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    records_by_operator: dict[str, list[ApplicationRecord]] = field(default_factory=lambda: defaultdict(list))
    records_by_legal: dict[str, list[ApplicationRecord]] = field(default_factory=lambda: defaultdict(list))
    legal_people_by_operator: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    roles_by_person: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    companies_by_person: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    phones_by_person: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    people_by_phone: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    person_labels: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    companies_by_business_address: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    companies_by_mailing_address: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    records_by_region: dict[str, list[ApplicationRecord]] = field(default_factory=lambda: defaultdict(list))

    @classmethod
    def build(cls, records: list[ApplicationRecord]) -> "AssociationIndex":
        index = cls(records=records)
        for record in records:
            company = record.unified_social_credit_code or record.company_name
            legal_key = person_key(record.legal_person_id, record.legal_person_name)
            operator_key = person_key(record.operator_id, record.operator_name)
            agent_key = person_key(record.agent_id, record.agent_name)

            if legal_key:
                index.companies_by_legal[legal_key].add(company)
                index.records_by_legal[legal_key].append(record)
            if operator_key:
                index.companies_by_operator[operator_key].add(company)
                index.records_by_operator[operator_key].append(record)
                if legal_key:
                    index.legal_people_by_operator[operator_key].add(legal_key)

            for role, key, label, role_phone in (
                ("法人", legal_key, record.legal_person_name, record.legal_person_phone),
                ("操作员", operator_key, record.operator_name, record.operator_phone),
                ("经办人", agent_key, record.agent_name, record.agent_phone),
            ):
                if not key:
                    continue
                index.roles_by_person[key].add(role)
                index.companies_by_person[key].add(company)
                if label:
                    index.person_labels[key].add(label)
                normalized_phone = phone(role_phone)
                if normalized_phone:
                    index.phones_by_person[key].add(normalized_phone)
                    index.people_by_phone[normalized_phone].add(key)

            business_address = address(record.company_address)
            mailing_address = address(record.mailing_info)
            if business_address:
                index.companies_by_business_address[business_address].add(company)
            if mailing_address:
                index.companies_by_mailing_address[mailing_address].add(company)
            record_region = region(record.company_address)
            if record_region:
                index.records_by_region[record_region].append(record)
        return index

    def person_label(self, key: str) -> str:
        labels = sorted(self.person_labels.get(key, set()))
        return "/".join(labels) or key

