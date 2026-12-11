from __future__ import annotations

from collections import defaultdict
import re
from datetime import date, datetime, timedelta, timezone

from card_audit.models import BusinessType
from card_audit.rules import address_region
from card_audit.data_sources.spider import VOLUME_STATUSES
from card_audit.review_state import latest_completed_audits,review_freshness,has_unverified_checks
from card_audit.enterprise_profiles import credit_key

LABELS={'NEW':'新办','REPLACE':'补办','CANCEL':'注销','CHANGE':'变更'}


def today_cn():
    return datetime.now(timezone(timedelta(hours=8))).date()


def industry_statistics(records, profiles):
    groups={};known=0;unknown=0;companies=set();known_companies=set();unknown_companies=set()
    missing_codes=0;refresh_pending=0;fetched=[]
    for record in records:
        code=credit_key(record.unified_social_credit_code)
        if code:companies.add(code)
        else:missing_codes+=1
        profile=profiles.get(code,{})
        name=str(profile.get('industry_name') or '').strip()
        if not name:
            unknown+=1
            if code:unknown_companies.add(code)
            continue
        known+=1;known_companies.add(code)
        key=str(profile.get('industry_code') or name)
        group=groups.setdefault(key,{'code':profile.get('industry_code',''),'name':name,
                                    'applications':0,'processed':0,'company_codes':set()})
        group['applications']+=1
        group['processed']+=int(record.application_status=='已处理')
        group['company_codes'].add(code)
        if profile.get('profile_fetched_at'):fetched.append(profile['profile_fetched_at'])
        if not profile.get('last_attempt_complete',True):refresh_pending+=1
    total=len(records)
    rows=[]
    for group in groups.values():
        company_count=len(group.pop('company_codes'))
        rows.append(group|{'companies':company_count,'share':round(group['applications']/total*100,2) if total else 0})
    rows.sort(key=lambda r:(-r['applications'],r['name']))
    return rows,{'applications':total,'companies':len(companies),'known_applications':known,
        'unknown_applications':unknown,'known_companies':len(known_companies),'unknown_companies':len(unknown_companies),
        'missing_code_applications':missing_codes,'coverage_rate':round(100*known/total,2) if total else 0,
        'refresh_pending_applications':refresh_pending,'oldest_fetched_at':min(fetched) if fetched else None,
        'latest_fetched_at':max(fetched) if fetched else None}


def build_statistics(records,audits,date_from=None,date_to=None,business_type=None,enterprise_profiles=None,today=None):
    today=today or today_cn()
    end=date_to or today
    start=date_from or end-timedelta(days=365)
    if start>end:raise ValueError('开始日期不能晚于结束日期')
    current_records={(r.business_type,r.application_no):r for r in records}
    volume=[r for r in current_records.values() if r.application_status in VOLUME_STATUSES]
    latest=latest_completed_audits(audits)
    overview=[]
    for kind in BusinessType:
        rows=[r for r in volume if r.business_type==kind]
        dates=[r.application_time.date() for r in rows if r.application_time]
        complete=sum(r.application_status=='已处理' for r in rows)
        reviewed=[(r,latest[(r.business_type,r.application_no)]) for r in rows
                  if (r.business_type,r.application_no) in latest]
        human=lambda a:getattr(a,'human_review',None) or {}
        freshness=lambda r,a:(getattr(a,'freshness',{}) or review_freshness(r,a))
        breakdown={}
        for r,a in reviewed:
            state=freshness(r,a)
            if state.get('needs_reaudit'):breakdown[state.get('status','UNKNOWN')]=breakdown.get(state.get('status','UNKNOWN'),0)+1
        high=[(r,a) for r,a in reviewed if a.risk_level=='HIGH']
        overview.append(dict(business_type=kind.value,label=LABELS[kind.value],applications=len(rows),
            completed=complete,today_applications=sum(1 for d in dates if d==today),
            completion_rate=100*complete/len(rows) if rows else 0,
            high_risk=len(high),computed_high_risk=sum((getattr(a,'computed_risk_level',None) or a.risk_level)=='HIGH' for _,a in reviewed),
            human_reviewed=sum(human(a).get('active',False) for _,a in reviewed),
            redetermine=sum(bool(human(a).get('stale') or (human(a).get('active') and human(a).get('new_facts'))) for _,a in reviewed),
            human_downgraded_from_high=sum(bool(human(a).get('active')) and (getattr(a,'computed_risk_level',None) or a.risk_level)=='HIGH'
                and a.risk_level!='HIGH' for _,a in reviewed),
            reaudit_breakdown=breakdown,
            new_facts=sum(human(a).get('new_facts',False) for _,a in reviewed),audited=len(reviewed),unaudited=len(rows)-len(reviewed),
            audit_coverage_rate=100*len(reviewed)/len(rows) if rows else 0,
            unverified=sum(has_unverified_checks(a) for _,a in reviewed),
            reaudit_required=sum((getattr(a,'freshness',{}) or review_freshness(r,a))['needs_reaudit'] for r,a in reviewed),
            high_risk_needs_reaudit=sum((getattr(a,'freshness',{}) or review_freshness(r,a))['needs_reaudit'] for r,a in high),
            date_from=min(dates).isoformat() if dates else None,date_to=max(dates).isoformat() if dates else None))
    selected=[r for r in volume if (business_type is None or r.business_type==business_type)
              and r.application_time and start<=r.application_time.date()<=end]
    def month_bucket():
        return {'applications':0,'processed':0,'by_business':{k.value:{'applications':0,'processed':0} for k in BusinessType}}
    trend=defaultdict(month_bucket)
    regions=defaultdict(lambda:{'applications':0,'processed':0})
    other={'applications':0,'processed':0};unresolved={'applications':0,'processed':0}
    cursor=start.replace(day=1)
    while cursor<=end:
        trend[cursor.strftime('%Y-%m')]
        cursor=(cursor.replace(day=28)+timedelta(days=4)).replace(day=1)
    for r in selected:
        processed=int(r.application_status=='已处理')
        month=r.application_time.strftime('%Y-%m')
        bucket=trend[month];bucket['applications']+=1;bucket['processed']+=processed
        part=bucket['by_business'][r.business_type.value];part['applications']+=1;part['processed']+=processed
        address=r.company_address_region or r.company_address
        area=address_region(address)
        if area.startswith('湖北省'):
            target=regions[area]
        elif re.match(r'^(?:北京|天津|上海|重庆|河北|山西|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖南|广东|海南|四川|贵州|云南|陕西|甘肃|青海|台湾|内蒙古|广西|西藏|宁夏|新疆|香港|澳门)',address):
            target=other
        else:target=unresolved
        target['applications']+=1;target['processed']+=processed
    industries,industry_coverage=industry_statistics(selected,enterprise_profiles or {})
    return dict(overview=overview,industries=industries,industry_coverage=industry_coverage,
        trend=[{'month':m,**v} for m,v in sorted(trend.items())],
        regions=[{'region':k,**v} for k,v in sorted(regions.items(),key=lambda p:(-p[1]['applications'],p[0]))],
        other_provinces=other,unresolved_region=unresolved,
        composition=[{'business_type':o['business_type'],'label':o['label'],'applications':o['applications']} for o in overview],
        filters={'date_from':start.isoformat(),'date_to':end.isoformat(),'business_type':business_type.value if business_type else None},
        totals={'applications':len(selected),'processed':sum(r.application_status=='已处理' for r in selected)},
        review_coverage={key:sum(row[key] for row in overview) for key in
            ['applications','audited','unaudited','unverified','reaudit_required','high_risk_needs_reaudit','human_reviewed','new_facts','computed_high_risk','redetermine','human_downgraded_from_high']}
            |{'reaudit_breakdown':{k:sum(row['reaudit_breakdown'].get(k,0) for row in overview)
                for k in sorted({k for row in overview for k in row['reaudit_breakdown']})}},
        definitions={'volume_statuses':sorted(VOLUME_STATUSES),'processed_status':'已处理',
            'high_risk':'全量六种状态申请单，跨实时和批量取每单最新完成审核，优先采用有效人工结论；出现新事实保留人工结论并提示',
            'review_coverage':'已审核含尚有未核验项目的完成结果；未审核、未核验和数据待复核分别统计',
            'today_applications':'今日（北京时间）申请时间落在当天的六种业务状态申请单，不受趋势筛选影响',
            'overview':'全量业务数据；趋势、地图和行业使用相同的独立筛选条件',
            'industry':'按申请时间和业务类型筛选，使用本地最近一次成功获取的国标行业门类；申请单按业务类型+申请单号去重，企业按统一社会信用代码去重；占比分母含行业待补齐申请，分析不调用外部接口'},generated_at=datetime.now(timezone(timedelta(hours=8))).isoformat())


def statistics_report(statistics,provider):
    total=sum(o['applications'] for o in statistics['overview'])
    text=f'全量数据共有{total}张业务申请单。'
    lines=[text]
    for o in statistics['overview']:
        lines.append(f"{o['label']}：申请{o['applications']}张，已处理{o['completed']}张，已处理占比{o['completion_rate']:.1f}%，最新完成审核高风险{o['high_risk']}张，已审核{o['audited']}张、未审核{o['unaudited']}张，今日申请{o['today_applications']}张。")
    f=statistics['filters'];t=statistics['totals']
    lines.append(f"趋势范围：{f['date_from']}至{f['date_to']}，{'全部业务' if not f['business_type'] else LABELS[f['business_type']]}；申请{t['applications']}张，已处理{t['processed']}张。")
    industry=statistics.get('industry_coverage',{})
    if industry:
        lines.append(f"同一筛选范围内，国标行业已识别{industry['known_applications']}单、待补齐{industry['unknown_applications']}单，行业覆盖率{industry['coverage_rate']:.2f}%。行业使用本地最近一次成功获取的企业资料，不代表申请当时的历史行业。")
        if statistics['industries']:
            top=statistics['industries'][0]
            lines.append(f"已识别行业中申请最多的是{top['name']}，共{top['applications']}单、{top['companies']}家企业，占筛选申请总数{top['share']:.2f}%。")
    if statistics['trend']:
        peak=max(statistics['trend'],key=lambda x:x['applications'])
        if peak['applications']:lines.append(f"申请量最高月份为{peak['month']}，共有{peak['applications']}张。")
    if statistics['regions']:
        top=statistics['regions'][0];lines.append(f"筛选范围内湖北申请最多的地区为{top['region']}，共{top['applications']}张；地区集中度需结合审核证据研判。")
    lines.append('申请量使用六种业务状态；已处理量按申请单状态为“已处理”统计。高风险在相同申请集合中按跨来源最新完成审核去重；未审核和未核验不视为无明显风险。')
    coverage=statistics['review_coverage']
    lines.append(f"尚有{coverage['unverified']}张申请存在未核验项目，{coverage['reaudit_required']}张申请需要复核快照与当前数据，其中上次高风险{coverage['high_risk_needs_reaudit']}张。")
    fallback='\n\n'.join(lines)
    if not hasattr(provider,'_request_json'):return fallback,'statistics'
    try:
        response=provider._request_json('根据提供的制卡业务聚合统计撰写中文分析报告。说明全量概览与趋势筛选范围，忠实保留统计口径，不推测未提供原因。仅返回JSON：report（字符串）。',statistics)
        report=response.get('report')
        if not isinstance(report,str) or not report.strip():raise ValueError('报告为空')
        return report[:30000],f'llm:{provider.model}'
    except Exception:
        return fallback,'statistics:model_fallback'
