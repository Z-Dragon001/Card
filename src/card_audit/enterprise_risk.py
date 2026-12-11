"""Collect auditable company evidence; only an explicit successful empty list is negative."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from datetime import UTC, datetime

from card_audit.enterprise_profiles import credit_key
from card_audit.models import EnterpriseCheck
from card_audit.providers.qcc import ACCOUNT_ISSUES, QccQuery

API_SECTIONS = {'739': 'abnormal', '740': 'dishonest', '741': 'enforcement'}
# A registration status that means the company has been de-registered (注销, 注销（简易注销）…). 吊销 and 注销申请中 do not.
CANCELLED_STATUS = re.compile(r'注销(?:[（(].*[）)])?')
_LOCKS = [threading.RLock() for _ in range(64)]


def content(value) -> str:
    return str(value).strip() if value is not None else ''


def unverified_evidence(record, message):
    return {'evidence_type': 'enterprise_risk', 'hit': False, 'incomplete': True,
        'registration': {'company_name': record.company_name,
            'credit_code': credit_key(record.unified_social_credit_code), 'status': '',
            'complete': False, 'hit': False, 'message': message},
        **{name: {'records': [], 'complete': False, 'hit': False, 'message': message}
           for name in API_SECTIONS.values()}}


def enterprise_failure(raw: dict):
    """Why a check could not be completed for reasons that have nothing to do with the company.

    Returns ('account', issue, message) when the Qichacha account itself is the problem (out of balance, not purchased, bad key,
    rate limited), ('transient', '', message) for any other failed call, or None when every call got a real answer."""
    if raw.get('account_issue'):
        issue = raw['account_issue']
        return 'account', issue, raw.get('account_message') or ACCOUNT_ISSUES.get(issue, '企查查账户异常')
    if raw.get('provider_failed'):
        return 'transient', '', raw.get('provider_message') or '企查查调用失败'
    return None


class EnterpriseRiskService:
    def __init__(self, client, store, max_pages=100):
        self.client, self.store, self.max_pages = client, store, max_pages

    def check(self, record) -> EnterpriseCheck:
        code = credit_key(record.unified_social_credit_code)
        if not re.fullmatch(r'[0-9A-Z]{18}', code):
            message = '缺少有效的18位统一社会信用代码，企业核验未完成'
            return EnterpriseCheck(provider='qichacha', raw=unverified_evidence(record, message), message=message)
        # Bounded lock pool: concurrent audits of one company refresh in order.
        with _LOCKS[int(hashlib.sha256(code.encode()).hexdigest(), 16) % len(_LOCKS)]:
            return self._collect(record, code)

    def _collect(self, record, code):
        started = datetime.now(UTC).isoformat()
        check_id = str(uuid.uuid4())
        responses = {}
        state = {}
        basic = self._call(state, QccQuery(api_code='2001', search_key=code, refresh=True))
        responses['2001'] = [basic.model_dump(mode='json')]
        profile = basic.data if basic.success and isinstance(basic.data, dict) and basic.has_data else None
        identity_ok = bool(profile and credit_key(profile.get('CreditCode')) == code)
        if not identity_ok: profile = None
        registration = {'company_name': content(profile.get('Name')) if profile else record.company_name,
            'credit_code': code, 'status': content(profile.get('Status')) if profile else '',
            'complete': bool(profile and content(profile.get('Status'))), 'hit': False,
            'message': ''}
        registration['hit'] = bool(CANCELLED_STATUS.fullmatch(registration['status']))
        if not registration['complete']:
            registration['message'] = (basic.message if not basic.success else
                '企业资料未查到或信用代码不一致' if not identity_ok else '登记状态缺失')
        evidence = {'evidence_type': 'enterprise_risk', 'check_id': check_id,
                    'queried_at': started, 'registration': registration}
        for api_code, section in API_SECTIONS.items():
            if state.get('issue'):
                # The account is the problem, so every further call would fail (and some are billed): do not make them.
                evidence[section], responses[api_code] = {'records': [], 'complete': False, 'hit': False,
                    'message': '企查查账户异常，未发起查询'}, []
                continue
            evidence[section], responses[api_code] = self._records(code, api_code, state)
        evidence['hit'] = any(evidence[s]['hit'] for s in ['registration', *API_SECTIONS.values()])
        evidence['incomplete'] = not all(evidence[s]['complete'] for s in ['registration', *API_SECTIONS.values()])
        if state.get('issue'):
            evidence['account_issue'], evidence['account_message'] = state['issue'], state['issue_message']
        if state.get('failed'):
            evidence['provider_failed'], evidence['provider_message'] = True, state['failed']
        run = {'check_id': check_id, 'credit_code': code, 'started_at': started,
            'finished_at': datetime.now(UTC).isoformat(), 'complete': not evidence['incomplete'],
            'evidence': evidence, 'responses': responses}
        self.store.save(run, profile)
        return EnterpriseCheck(available=not evidence['incomplete'], provider='qichacha',
            company_status=registration['status'], raw=evidence,
            message=(f"{ACCOUNT_ISSUES[state['issue']]}，企业核验未完成" if state.get('issue')
                     else '企业核验存在未完成项目' if evidence['incomplete'] else '企业核验完成'))

    def _call(self, state, query):
        response = self.client.query(query)
        if not response.success:
            state.setdefault('failed', response.message or response.error or '企查查调用失败')
            if response.account_issue and not state.get('issue'):
                state['issue'], state['issue_message'] = response.account_issue, response.message or ACCOUNT_ISSUES[response.account_issue]
        return response

    def _records(self, code, api_code, state):
        result = {'records': [], 'complete': True, 'hit': False, 'message': ''}
        responses, seen = [], set()
        total = None
        def incomplete(message):
            result['complete'] = False
            result['message'] = message
        for page in range(1, self.max_pages + 1):
            response = self._call(state, QccQuery(api_code=api_code, search_key=code,
                                                 page_index=page, refresh=True))
            responses.append(response.model_dump(mode='json'))
            if not response.success:
                incomplete(response.message or '接口核验失败')
                break
            if not response.has_data:
                if page != 1 or (response.paging and content(response.paging.get('TotalRecords')) not in {'', '0'}):
                    incomplete('分页结果与记录总数不一致')
                break
            rows = response.data
            invalid = False
            for row in rows:
                if api_code == '739':
                    if any(content(row.get(k)) for k in ('RomoveReason','RemoveReason','RemoveDate','RemoveDecisionOffice')):
                        continue
                    if not any(content(row.get(k)) for k in ('AddReason','AddDate')):
                        invalid = True
                        continue
                elif not any(content(row.get(k)) for k in ('Id','Anno','Liandate')):
                    invalid = True
                    continue
                key = content(row.get('Id')) or json.dumps(row, sort_keys=True, ensure_ascii=False)
                if key in seen:
                    if api_code != '739': invalid = True
                    continue
                seen.add(key)
                result['records'].append(row)
            result['hit'] = bool(result['records'])
            if invalid:
                incomplete('记录字段不完整或分页返回重复记录')
                break
            if api_code == '739': break
            try:
                paging = response.paging or {}
                index, size, count = (int(paging[k]) for k in ('PageIndex','PageSize','TotalRecords'))
                if index != page or size != 20 or count <= 0 or (total is not None and count != total):
                    raise ValueError
                if len(rows) != min(size, max(0, count - (page - 1) * size)):
                    raise ValueError
                total = count
            except (KeyError, TypeError, ValueError):
                incomplete('分页信息缺失或不一致，无法确认记录是否完整')
                break
            if len(seen) == total: break
        else:
            incomplete('已达到单接口分页上限，仍有记录待核验')
        return result, responses
