"""Rough request-budget estimate for the live sync schedule.

The numbers are intentionally conservative: every list partition costs two
requests (one page + one verification pass) and every record needs a detail
fetch plus, for roughly three quarters of the records, an operator fetch.
Finish and face are treated as one-off after the P1 changes.
"""
from __future__ import annotations

from .models import HOT_STATUSES,TERMINAL_STATUSES,WARM_STATUSES


OPERATOR_SHARE=0.74
REQUESTS_PER_RECORD=1+OPERATOR_SHARE


def capacity_per_minute(settings):
    floor=float(settings.min_request_interval_seconds)
    ceiling=max(3.0,floor)
    average_interval=(floor+ceiling)/2
    return 60/(average_interval+settings.pause_seconds/settings.pause_every)


def planned_request_rate(settings,*,total_records=0,terminal_records=0):
    capacity=capacity_per_minute(settings)
    businesses=len(settings.business_types);statuses=list(settings.statuses)
    terminal=[status for status in statuses if status in TERMINAL_STATUSES]
    live=[status for status in statuses if status not in TERMINAL_STATUSES]
    hot=[status for status in statuses if status in HOT_STATUSES]
    warm=[status for status in statuses if status in WARM_STATUSES]

    list_rate=0.0
    if settings.start_date:
        list_rate+=businesses*len(hot)*2*60/settings.hot_interval_seconds
        list_rate+=businesses*len(warm)*2*60/settings.warm_interval_seconds
        list_rate+=businesses*len(live)*settings.recent_days*2*60/settings.recent_interval_seconds
        list_rate+=businesses*len(terminal)*settings.recent_days*2*60/settings.terminal_scan_interval_seconds

    terminal=max(0,min(int(terminal_records),int(total_records)))
    active=max(0,int(total_records)-terminal)
    component_rate=(terminal*REQUESTS_PER_RECORD/(settings.final_detail_interval_seconds/60)
                    +active*REQUESTS_PER_RECORD/(settings.active_detail_interval_seconds/60))
    total_rate=list_rate+component_rate
    ratio=total_rate/capacity if capacity else 0
    warning=''
    if ratio>0.9:
        warning=(f'预计需求 {total_rate:.1f} 次/分钟，当前节流上限 {capacity:.1f} 次/分钟；'
                 '建议把热数据扫描调到 180 秒以上、近期回看降到 1 天，或先提高节流上限再扩大范围。')
    return {'capacity_per_minute':round(capacity,2),'list_rate':round(list_rate,2),
            'component_rate':round(component_rate,2),'total_rate':round(total_rate,2),
            'ratio':round(ratio,2),'over_budget':ratio>0.9,'warning':warning,
            'requests_per_record':round(REQUESTS_PER_RECORD,2)}
