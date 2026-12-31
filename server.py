#!/usr/bin/env python3
"""Sahat Al-Tahadi: single-origin PWA + lightweight multiplayer room server.
Uses only Python's standard library. Suitable for a small Render/Fly/Railway-style
web service, or for a local Wi-Fi/hotspot game.
"""
import json
import os
import secrets
import socket
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get('PORT', '8000'))
LOCK = threading.RLock()
ROOMS = {}
ROOM_TTL_SECONDS = 8 * 60 * 60
MAX_BODY_BYTES = 1_000_000


def now():
    return time.time()


def cleanup_rooms():
    current = now()
    cutoff = current - ROOM_TTL_SECONDS
    for code in list(ROOMS):
        room = ROOMS[code]
        if room['last_activity'] < cutoff:
            del ROOMS[code]
            continue
        # Remove disconnected participants so the host count stays accurate.
        stale_before = current - 35
        for player_token in list(room['players']):
            if room['players'][player_token]['last_seen'] < stale_before:
                del room['players'][player_token]


def json_default(value):
    return str(value)


class QuizHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def log_message(self, fmt, *args):
        # Keep shared-host logs readable; uncomment for debugging.
        pass

    def send_json(self, payload, status=200):
        data = json.dumps(payload, ensure_ascii=False, separators=(',', ':'), default=json_default).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        self.send_header('Pragma', 'no-cache')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Accept')
        self.end_headers()
        self.wfile.write(data)

    def read_json(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            length = 0
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError('حجم الطلب أكبر من المسموح')
        raw = self.rfile.read(length) if length else b'{}'
        try:
            value = json.loads(raw.decode('utf-8'))
            return value if isinstance(value, dict) else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError('بيانات JSON غير صحيحة')

    def get_room_and_role(self, code, token):
        room = ROOMS.get(code)
        if not room:
            return None, None
        if secrets.compare_digest(str(token or ''), room['host_token']):
            return room, 'host'
        player = room['players'].get(str(token or ''))
        if player:
            return room, 'player'
        return room, None

    def do_OPTIONS(self):
        # GitHub Pages frontend -> Render API requires a successful CORS preflight.
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Accept')
        self.send_header('Access-Control-Max-Age', '86400')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == '/api/ping':
            self.send_json({'ok': True, 'app': 'sahat-altahadi', 'mode': 'rooms'})
            return

        if path.startswith('/api/room/') and path.endswith('/snapshot'):
            parts = path.strip('/').split('/')
            if len(parts) != 4:
                self.send_json({'ok': False, 'error': 'رابط الغرفة غير صحيح'}, 404)
                return
            code = parts[2]
            query = parse_qs(parsed.query)
            token = query.get('token', [''])[0]
            with LOCK:
                cleanup_rooms()
                room, role = self.get_room_and_role(code, token)
                if not room or not role:
                    self.send_json({'ok': False, 'error': 'الغرفة غير موجودة أو انتهت صلاحية الاتصال'}, 404)
                    return
                room['last_activity'] = now()
                if role == 'host':
                    room['host_last_seen'] = now()
                else:
                    room['players'][token]['last_seen'] = now()
                players = [
                    {'name': p['name'], 'joinedAt': int(p['joined_at'])}
                    for p in room['players'].values()
                ]
                self.send_json({
                    'ok': True,
                    'role': role,
                    'code': code,
                    'state': room['state'],
                    'revision': room['revision'],
                    'buzzer': room['buzzer'],
                    'buzzer_revision': room['buzzer_revision'],
                    'state_updated_at': room.get('state_updated_at', 0),
                    'players': players,
                    'hostOnline': (now() - room['host_last_seen']) < 18
                })
            return

        if path == '/' or path == '/index.html':
            self.path = '/index.html'
        return super().do_GET()

    def do_POST(self):
        try:
            body = self.read_json()
        except ValueError as exc:
            self.send_json({'ok': False, 'error': str(exc)}, 400)
            return

        path = urlparse(self.path).path
        with LOCK:
            cleanup_rooms()

            if path == '/api/room/create':
                for _ in range(100):
                    code = f'{secrets.randbelow(10000):04d}'
                    if code not in ROOMS:
                        break
                else:
                    self.send_json({'ok': False, 'error': 'تعذر إنشاء كود غرفة الآن، حاول مجدداً'}, 503)
                    return
                token = secrets.token_urlsafe(24)
                timestamp = now()
                ROOMS[code] = {
                    'host_token': token,
                    'players': {},
                    'state': None,
                    'revision': 0,
                    'state_updated_at': 0,
                    'buzzer': None,
                    'buzzer_revision': 0,
                    'created_at': timestamp,
                    'last_activity': timestamp,
                    'host_last_seen': timestamp,
                }
                self.send_json({'ok': True, 'code': code, 'token': token})
                return

            if path == '/api/room/join':
                code = str(body.get('code', '')).strip()
                name = str(body.get('name', 'لاعب')).strip()[:24] or 'لاعب'
                room = ROOMS.get(code)
                if not room:
                    self.send_json({'ok': False, 'error': 'لم نعثر على الغرفة. تأكد من الكود وأن الحكم أنشأها.'}, 404)
                    return
                if len(room['players']) >= 40:
                    self.send_json({'ok': False, 'error': 'الغرفة ممتلئة (الحد 40 لاعباً)'}, 409)
                    return
                token = secrets.token_urlsafe(24)
                room['players'][token] = {'name': name, 'joined_at': now(), 'last_seen': now()}
                room['last_activity'] = now()
                self.send_json({'ok': True, 'code': code, 'token': token, 'name': name,
                                'players': len(room['players'])})
                return

            if path.startswith('/api/room/'):
                parts = path.strip('/').split('/')
                if len(parts) != 4:
                    self.send_json({'ok': False, 'error': 'الطلب غير معروف'}, 404)
                    return
                _, _, code, action = parts
                token = str(body.get('token', ''))
                room, role = self.get_room_and_role(code, token)
                if not room or not role:
                    self.send_json({'ok': False, 'error': 'انتهى الاتصال بالغرفة. أعد الانضمام.'}, 404)
                    return
                room['last_activity'] = now()
                if role == 'host':
                    room['host_last_seen'] = now()
                else:
                    room['players'][token]['last_seen'] = now()

                if action == 'state':
                    if role != 'host':
                        self.send_json({'ok': False, 'error': 'الحكم فقط يستطيع تحديث حالة اللعبة'}, 403)
                        return
                    new_state = body.get('state')
                    if not isinstance(new_state, dict):
                        self.send_json({'ok': False, 'error': 'حالة اللعبة غير صحيحة'}, 400)
                        return
                    if new_state != room['state']:
                        room['state'] = new_state
                        room['revision'] += 1
                        room['state_updated_at'] = now()
                    self.send_json({'ok': True, 'revision': room['revision']})
                    return

                if action == 'buzz':
                    if role != 'player':
                        self.send_json({'ok': False, 'error': 'زر الجرس متاح للاعبين فقط'}, 403)
                        return
                    if room['buzzer'] is None:
                        player = room['players'][token]
                        room['buzzer'] = {'active': True, 'playerId': token,
                                          'name': player['name'], 'at': now()}
                        room['buzzer_revision'] += 1
                        self.send_json({'ok': True, 'won': True, 'buzzer': room['buzzer'],
                                        'buzzer_revision': room['buzzer_revision']})
                    else:
                        self.send_json({'ok': True, 'won': False, 'buzzer': room['buzzer'],
                                        'buzzer_revision': room['buzzer_revision']})
                    return

                if action == 'buzz-manual':
                    if role != 'host':
                        self.send_json({'ok': False, 'error': 'الحكم فقط يستطيع تشغيل الجرس يدوياً'}, 403)
                        return
                    if room['buzzer'] is None:
                        room['buzzer'] = {'active': True, 'playerId': 'host',
                                          'name': 'الحكم (يدوي)', 'at': now()}
                        room['buzzer_revision'] += 1
                    self.send_json({'ok': True, 'buzzer': room['buzzer'],
                                    'buzzer_revision': room['buzzer_revision']})
                    return

                if action == 'buzz-reset':
                    if role != 'host':
                        self.send_json({'ok': False, 'error': 'الحكم فقط يستطيع إعادة ضبط الجرس'}, 403)
                        return
                    room['buzzer'] = None
                    room['buzzer_revision'] += 1
                    self.send_json({'ok': True, 'buzzer_revision': room['buzzer_revision']})
                    return

                if action == 'leave':
                    if role == 'player':
                        room['players'].pop(token, None)
                    self.send_json({'ok': True})
                    return

                if action == 'close':
                    if role != 'host':
                        self.send_json({'ok': False, 'error': 'الحكم فقط يستطيع إغلاق الغرفة'}, 403)
                        return
                    del ROOMS[code]
                    self.send_json({'ok': True})
                    return

            self.send_json({'ok': False, 'error': 'not_found'}, 404)


def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return '127.0.0.1'


if __name__ == '__main__':
    os.chdir(BASE_DIR)
    ip = get_local_ip()
    print('=' * 60)
    print('  ساحة التحدي — سيرفر التطبيق والغرف المتعددة')
    print('=' * 60)
    print(f'  افتح على جهاز الحكم: http://{ip}:{PORT}/')
    print('  وصّل بقية الهواتف بنفس شبكة Wi-Fi أو نقطة الاتصال وافتح الرابط نفسه.')
    print('  للعب عبر الإنترنت: انشر المجلد كـ Python Web Service مع PORT المخصص من الاستضافة.')
    print('=' * 60)
    server = ThreadingHTTPServer(('0.0.0.0', PORT), QuizHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nتم إيقاف السيرفر.')
