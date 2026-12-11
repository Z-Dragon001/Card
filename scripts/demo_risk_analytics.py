"""Run the real application on synthetic data so the 风险分析 pages can be looked at and clicked through.

    uv run --extra dev python scripts/demo_risk_analytics.py            # then open the printed address
    uv run --extra dev python scripts/demo_risk_analytics.py --port 8765 --no-browser

Everything lives in a temporary folder that is deleted on exit: nothing under data/ is read or written, and Qichacha is
replaced by a local stub, so no paid call can be made. Log in with the default account (root / 123456 unless you changed it).
The demo uses the test data set of tests/test_risk_api.py, with "today" fixed to 2026-12-07 so the dates line up."""
from __future__ import annotations

import argparse
import pathlib
import shutil
import socket
import sys
import tempfile
import threading
import time
import webbrowser

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]


def free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise SystemExit('没有可用的端口')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    try:
        import httpx
        import uvicorn
        import test_risk_api as T
    except ImportError as exc:
        raise SystemExit(f'缺少依赖（{exc}）。请用：uv run --extra dev python scripts/demo_risk_analytics.py')

    work = pathlib.Path(tempfile.mkdtemp(prefix='card-audit-demo-'))
    try:
        client = T.risk_client(work)                       # app only; the server below runs its lifespan
        app = client.app
        T.profiles(client)
        app.state.risk_analytics.today = lambda: T.TODAY
        port = free_port(args.port)
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
        threading.Thread(target=server.run, daemon=True).start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        http = httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=60)
        assert http.post('/api/auth/login', json={'username': 'root', 'password': '123456'}).status_code == 200, '默认账号 root/123456 登录失败（演示数据库是全新的，应该可用）'
        from test_spider_source import write_spider
        write_spider(app.state.settings.spider_data_dir / '新办_已处理_20261201.xlsx', [T.row(no, code, '2026-09-10 10:00') for no, code in T.THREE_CODES.items()])
        app.state.data_source.refresh(force=True)
        T.attach_qcc(client, {T.THREE_CODES['N-T1']: {'739': [T.ABN]}, T.THREE_CODES['N-T2']: {'740': [T.SHI], '741': T.ZHI}})
        for no in T.THREE_CODES:
            assert http.post('/api/audits/single', json={'application_no': no, 'include_llm_summary': False}).status_code == 200
        T.qcc_status_mock(client, {'COMPG': ('注销', '2026-04-10')})     # the "补查" button can be tried: it talks to this stub only
        url = f'http://127.0.0.1:{port}/'
        print(f'\n演示系统已启动：{url}\n账号 root / 密码 123456（演示数据，退出后自动删除）\n进入「业务分析」，点上方的「风险分析」。按 Ctrl+C 退出。\n')
        if not args.no_browser:
            webbrowser.open(url)
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    main()
