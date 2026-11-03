"""The same crawler field mapping for online responses and Excel imports."""
from __future__ import annotations

import json
import re

from card_audit.data_sources.excel import HEADER_ALIASES, parse_requested_card_types
from card_audit.models import (ApplicationRecord,BusinessType,OperatorApplicant,OperatorListCompleteness,
                               OperatorRequestState,RequestedCardType)
from card_audit.normalization import identifier,parse_datetime,phone,text


def normalize_fields(raw,business_type,status,*,source_file='',source_sheet='',source_row=0,source_version='live'):
    def get(field):return next((raw[a] for a in HEADER_ALIASES[field] if text(raw.get(a))), '')
    data={field:text(get(field)) for field in HEADER_ALIASES}
    for field in ('application_time','cancellation_time','established_at'):data[field]=parse_datetime(get(field))
    for field in ('application_no','unified_social_credit_code','agent_id','legal_person_id'):data[field]=identifier(data[field])
    for field in ('agent_phone','legal_person_phone'):data[field]=phone(data[field])
    cards=parse_requested_card_types(data['card_type']);operators=[];warnings=[]
    structured=text(raw.get('操作员_JSON'))
    if structured:
        try:
            items=json.loads(structured)
            if not isinstance(items,list) or any(not isinstance(o,dict) for o in items):raise ValueError('应为对象列表')
            for seq,o in enumerate(items,1):
                operators.append(OperatorApplicant(sequence=seq,name=text(o.get('姓名')),person_id=identifier(o.get('证件号码')),
                    phone=phone(o.get('电话')),card_no=identifier(o.get('卡号')),document_type=text(o.get('证件类型')),
                    source_sheet=source_sheet,source_row=source_row,raw_data=o))
        except (ValueError,TypeError) as exc:raise ValueError(f'操作员JSON无效：{exc}') from exc
    elif any(text(raw.get(k)) for k in ('操作员姓名','操作员证件号码','操作员电话')):
        columns=[[text(x) for x in re.split(r'[\n;；、|]+',text(raw.get(k)))] for k in ('操作员姓名','操作员证件号码','操作员电话','操作员卡号')]
        for idx in range(max(map(len,columns))):
            vals=[col[idx] if idx<len(col) else '' for col in columns]
            operators.append(OperatorApplicant(sequence=idx+1,name=vals[0],person_id=identifier(vals[1]),phone=phone(vals[2]),
                                               card_no=identifier(vals[3]),source_sheet=source_sheet,source_row=source_row))
    requested=RequestedCardType.OPERATOR in cards or bool(operators)
    state=OperatorRequestState.REQUESTED if requested else (OperatorRequestState.NONE if RequestedCardType.LEGAL in cards else OperatorRequestState.UNKNOWN)
    expected=text(raw.get('操作员数量'))
    complete=bool(structured) and (not expected or expected==str(len(operators)))
    completeness=OperatorListCompleteness.COMPLETE if complete or state==OperatorRequestState.NONE else OperatorListCompleteness.PARTIAL
    if requested and not complete:warnings.append('操作员明细或数量尚未完整核验')
    if get('application_time') and data['application_time'] is None:warnings.append('申请时间格式无法识别')
    if operators:data.update(operator_name=operators[0].name,operator_id=operators[0].person_id,operator_phone=operators[0].phone,operator_card_no=operators[0].card_no)
    data['application_status']=status
    return ApplicationRecord(**data,business_type=BusinessType(business_type),record_id=f'{BusinessType(business_type).value}:{data["application_no"]}',
        requested_card_types=cards,operators=operators,operator_request_state=state,operator_list_completeness=completeness,
        company_address_region=text(raw.get('企业地址（含省市区）')) or data['company_address'],source_file=source_file,
        source_sheet=source_sheet,source_row=source_row,source_version=source_version,raw_data=raw,data_warnings=warnings)
