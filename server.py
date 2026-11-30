# -*- coding: utf-8 -*-
"""Local server for the BA student usage site.

Serves the static folder and exposes:
  GET /api/status   -> local data meta + whether upstream has newer seasons
  GET /api/refresh  -> download + merge new seasons, returns a summary
"""
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import updater  # noqa: E402

PORT = int(os.environ.get('BA_PORT', '8777'))
_manifest_cache = {'at': 0, 'jp': []}
_lock = threading.Lock()


def upstream_jp(force=False):
    now = time.time()
    if not force and now - _manifest_cache['at'] < 300 and _manifest_cache['jp']:
        return _manifest_cache['jp']
    try:
        m = updater.fetch_manifest()
        jp = (m.get('databases') or m).get('JP') or []
        _manifest_cache['jp'] = jp
        _manifest_cache['at'] = now
        return jp
    except Exception as e:
        print('manifest fetch failed:', e)
        return _manifest_cache['jp']


def local_meta():
    try:
        data = updater.load_data(os.path.join(HERE, 'data.js'))
        return data['meta'], {r['db'] for r in data['raids'].values()}
    except Exception as e:
        return {'error': str(e)}, set()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=HERE, **kw)

    def log_message(self, fmt, *args):
        if '/api/' in (args[0] if args else ''):
            sys.stderr.write('[%s] %s\n' % (time.strftime('%H:%M:%S'), fmt % args))

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        p = urlparse(self.path).path.lower()
        if p.endswith(('.js', '.css', '.html', '.webp', '.png', '/')) or p in ('', '/index.html'):
            self.send_header('Cache-Control', 'no-store, must-revalidate')
        super().end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ('/', ''):
            self.send_response(302)
            self.send_header('Location', '/index.html')
            self.end_headers()
            return
        if path == '/api/status':
            meta, known = local_meta()
            jp = upstream_jp()
            new = [m for m in jp if m.get('db') and m['db'] not in known]
            return self._json({'ok': True, 'mode': 'server', 'meta': meta,
                               'upstream': {'count': len(jp), 'newCount': len(new),
                                            'latest': max((m.get('date') or '') for m in jp) if jp else None}})
        if path == '/api/refresh':
            with _lock:
                try:
                    summary = updater.update_site(HERE, log=lambda *a: print('[update]', *a))
                    _manifest_cache['at'] = 0
                    return self._json(summary)
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    return self._json({'ok': False, 'error': str(e)}, 500)
        return super().do_GET()


def pick_port(start):
    for p in range(start, start + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(('127.0.0.1', p)) != 0:
                return p
    return start


def main():
    port = pick_port(PORT)
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    url = f'http://127.0.0.1:{port}/index.html'
    print('=' * 58)
    print('  碧蓝档案 · 学生出场率查询')
    print('  本地地址 :', url)
    print('  关闭窗口或按 Ctrl+C 结束')
    print('=' * 58)
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止')
    finally:
        srv.server_close()


if __name__ == '__main__':
    main()
