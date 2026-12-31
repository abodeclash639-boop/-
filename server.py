#!/usr/bin/env python3
import http.server
import json
import os
import socket
import threading

PORT = 8000
LOCK = threading.Lock()
SHARED_STATE = {
    'state': None,
    'buzzer': {'active': False, 'playerId': '', 'name': ''}
}

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'

class QuizHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Keep console clean

    def _send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith('/api/ping'):
            self._send_json({'app': 'sahat-altahadi', 'ok': True})
            return
        if self.path.startswith('/api/state'):
            with LOCK:
                self._send_json(SHARED_STATE)
            return
        if self.path == '/' or self.path.startswith('/?'):
            self.path = '/index.html'
        return super().do_GET()

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        raw = self.rfile.read(length).decode('utf-8') if length else '{}'
        try:
            body = json.loads(raw)
        except Exception:
            body = {}

        with LOCK:
            if self.path == '/api/ref-state':
                if 'state' in body:
                    SHARED_STATE['state'] = body['state']
                self._send_json({'ok': True})
                return
            if self.path == '/api/buzz':
                if not SHARED_STATE['buzzer']['active']:
                    SHARED_STATE['buzzer'] = {
                        'active': True,
                        'playerId': str(body.get('playerId', '')),
                        'name': str(body.get('name', 'لاعب'))
                    }
                    self._send_json({'won': True, 'buzzer': SHARED_STATE['buzzer']})
                else:
                    self._send_json({'won': False, 'buzzer': SHARED_STATE['buzzer']})
                return
            if self.path == '/api/buzz-reset':
                SHARED_STATE['buzzer'] = {'active': False, 'playerId': '', 'name': ''}
                self._send_json({'ok': True})
                return

        self._send_json({'error': 'not_found'}, 404)

if __name__ == '__main__':
    os.chdir(os.path.dirname(os.path.abspath(__file__)) or '.')
    ip = get_local_ip()
    print('=' * 52)
    print('  ساحة التحدي - سيرفر اللعب المحلي (بدون إنترنت)')
    print('=' * 52)
    print(f'  شاشة الحكم:   http://{ip}:{PORT}/?role=ref')
    print(f'  شاشة اللاعب:  http://{ip}:{PORT}/?role=player')
    print('  (تأكد إن كل الأجهزة متصلة بنفس نقطة الاتصال Hotspot)')
    print('=' * 52)
    server = http.server.ThreadingHTTPServer(('0.0.0.0', PORT), QuizHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nتم إيقاف السيرفر.')
