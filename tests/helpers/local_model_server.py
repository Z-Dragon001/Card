"""HTTP child process for lifecycle tests only, without actual inference."""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

parser = argparse.ArgumentParser()
parser.add_argument('--port', type=int)
parser.add_argument('--alias')
parser.add_argument('--reasoning')
parser.add_argument('--list-devices',action='store_true')
args, _ = parser.parse_known_args()
if args.list_devices:
    if os.environ.get('CARD_AUDIT_TEST_GPU_PROBE')=='block':time.sleep(60)
    print('Available devices:')
    if os.environ.get('CARD_AUDIT_TEST_CANN'):
        print('  CANN'+os.environ['CARD_AUDIT_TEST_CANN']+': Ascend910B (32768 MiB, 30000 MiB free)')
    raise SystemExit(0)

if os.environ.get('CARD_AUDIT_TEST_CANN'):
    import sys
    device='CANN'+os.environ['CARD_AUDIT_TEST_CANN']
    assert sys.argv[sys.argv.index('--device')+1]==device
    assert int(sys.argv[sys.argv.index('--n-gpu-layers')+1])>0
    assert sys.argv[sys.argv.index('--split-mode')+1]=='none'
    if not os.environ.get('CARD_AUDIT_TEST_NO_OFFLOAD'):
        print('load_tensors: '+device+' model buffer size = 1000 MiB',flush=True)
        print('load_tensors: offloaded 25/25 layers to GPU',flush=True)

class Handler(BaseHTTPRequestHandler):
    def reply(self, value):
        content = json.dumps(value).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        self.reply({'status': 'ok'} if self.path == '/health' else {'data': [{'id': args.alias}]})

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        if os.environ.get('CARD_AUDIT_TEST_THINKING') and args.reasoning != 'off':
            self.reply({'choices': [{'message': {'content': '', 'reasoning_content': 'test reasoning'}, 'finish_reason': 'length'}]})
            return
        self.reply({'choices': [{'message': {'content': '{"ok":true}'}}]})

    def log_message(self, *_):
        pass

HTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
