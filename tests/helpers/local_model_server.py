"""HTTP child process for lifecycle tests only, without actual inference."""
import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

parser = argparse.ArgumentParser()
parser.add_argument('--port', type=int)
parser.add_argument('--alias')
parser.add_argument('--list-devices',action='store_true')
args, _ = parser.parse_known_args()
if args.list_devices:
    if os.environ.get('CARD_AUDIT_TEST_GPU_PROBE')=='block':time.sleep(60)
    print('Available devices:')
    raise SystemExit(0)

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
        self.reply({'choices': [{'message': {'content': '{"ok":true}'}}]})

    def log_message(self, *_):
        pass

HTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
