from __future__ import annotations

from card_audit.enterprise_cache import EnterpriseCacheStore


def test_enterprise_cache_is_unique_by_credit_code_and_api_code(tmp_path):
    cache = EnterpriseCacheStore(tmp_path / "enterprise.db", ttl_days=30)
    cache.put("913100001", "410", {"available": True, "company_status": "存续"})
    cache.put("913100001", "2001", {"available": True, "legal_person_company_count": 3})
    cache.put("913100001", "410", {"available": True, "company_status": "注销"})

    assert cache.get_valid("913100001", "410")["company_status"] == "注销"
    assert cache.get_valid("913100001", "2001")["legal_person_company_count"] == 3
    assert cache.get_valid("913100002", "410") is None
