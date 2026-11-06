"""Explicit live probe: one company, one request per selected interface, no retry."""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from card_audit.config import Settings
from card_audit.enterprise_cache import EnterpriseCacheStore
from card_audit.providers.qcc import ENDPOINTS, QccClient, QccQuery


def run_probe(settings: Settings, output: Path, api_codes: list[str], *,
              search_key: str | None = None, client: QccClient | None = None) -> int:
    if search_key is None:
        if settings.data_source_type != 'spider':
            raise ValueError('自动取样仅支持当前 spider 业务库；其他数据源请指定 --search-key')
        with sqlite3.connect(settings.spider_db_path.resolve().as_uri() + '?mode=ro', uri=True) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT company_name,credit_code FROM applications "
                "WHERE length(credit_code)=18 AND company_name<>'' "
                "ORDER BY application_time DESC,application_no DESC LIMIT 1"
            ).fetchone()
        if row is None:
            raise ValueError('当前数据库没有可用的企业示例，请指定 --search-key')
        sample = dict(row)
        search_key = sample['credit_code']
    else:
        sample = {'search_key': search_key}
    queries = [QccQuery(api_code=code, search_key=search_key, refresh=True) for code in api_codes]
    if client is None:
        client = QccClient(settings.qcc_api_key.get_secret_value(), settings.qcc_secret_key.get_secret_value(),
                           timeout=settings.qcc_timeout_seconds,
                           cache=EnterpriseCacheStore(settings.enterprise_cache_db_path, settings.enterprise_cache_ttl_days))
    output.mkdir(parents=True, exist_ok=False)
    manifest = {'sample': sample, 'source_database': str(settings.spider_db_path) if 'credit_code' in sample else None,
                'started_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                'live_requests': True, 'page_scope': '每个接口仅请求第 1 页，每页最多 20 条，不自动翻页', 'calls': []}
    all_success = True
    for index, query in enumerate(queries):
        if index:
            time.sleep(1)
        result = client.query(query)
        (output / f'{query.api_code}.json').write_text(json.dumps(result.payload, ensure_ascii=False, indent=2), encoding='utf-8')
        entry = result.model_dump(mode='json', exclude={'payload'})
        entry['endpoint'] = 'https://api.qichacha.com' + ENDPOINTS[query.api_code][0]
        entry['response_file'] = f'{query.api_code}.json'
        manifest['calls'].append(entry)
        (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({key: entry[key] for key in ('api_code', 'http_status', 'status', 'success', 'message', 'order_number')}, ensure_ascii=False), flush=True)
        all_success = all_success and result.success
    print(f'响应已保存：{output.resolve()}', flush=True)
    return 0 if all_success else 1


def main() -> int:
    parser = argparse.ArgumentParser(description='真实调用企查查，默认从当前业务库取一家企业，每个接口查询一页；会消耗已开通接口额度。')
    parser.add_argument('--search-key', help='企业名称或统一社会信用代码；省略时从业务库读取一家企业')
    parser.add_argument('--api-codes', nargs='+', choices=list(ENDPOINTS), default=list(ENDPOINTS))
    parser.add_argument('--output', type=Path, default=Path('data/qcc_live') / datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S-%f'))
    args = parser.parse_args()
    try:
        return run_probe(Settings(), args.output, args.api_codes, search_key=args.search_key)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f'企查查复测未完成：{type(exc).__name__}；请检查参数、数据库和输出目录。')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
