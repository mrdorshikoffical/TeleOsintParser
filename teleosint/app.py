"""TeleOsint Parser — локальный сервер (только стандартная библиотека Python).

Работает и локально (127.0.0.1, автозапуск браузера), и на хостинге вроде
Render: там платформа сама задаёт PORT, сервер слушает 0.0.0.0 и браузер
не открывается.
"""
import json
import mimetypes
import os
import signal
import socket
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jobs
import cache
import runtime
import tele_parser as tp

BASE = runtime.RES_DIR


def _env_port(name, default):
    try:
        value = int(str(os.environ.get(name) or "").strip())
    except (TypeError, ValueError):
        return default
    return value if 0 < value < 65536 else default


_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_PLATFORM_PORT = bool(os.environ.get("PORT"))
_HOST_ENV = (os.environ.get("TELEOSINT_HOST") or "").strip()
# На хостинге (Render и т.п.) сервер обязан слушать 0.0.0.0 и не открывать браузер.
HOST = _HOST_ENV or ("0.0.0.0" if (_PLATFORM_PORT or os.environ.get("RENDER")) else "127.0.0.1")
HOSTED = bool(
    os.environ.get("RENDER")
    or os.environ.get("RENDER_EXTERNAL_URL")
    or _PLATFORM_PORT
    or HOST not in _LOCAL_HOSTS
)
PORT = _env_port("PORT", _env_port("TELEOSINT_PORT", 5077))
JOBS = jobs.JobManager()

EDGE_PATHS = (
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 r"Microsoft\Edge\Application\msedge.exe"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                 r"Microsoft\Edge\Application\msedge.exe"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""),
                 r"Microsoft\Edge\Application\msedge.exe"),
)
CHROME_PATHS = (
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                 r"Google\Chrome\Application\chrome.exe"),
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 r"Google\Chrome\Application\chrome.exe"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""),
                 r"Google\Chrome\Application\chrome.exe"),
)


def _first_existing(paths):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return ""


def open_page(url):
    """Открыть страницу в Edge.

    Chrome на некоторых машинах с расширениями/антивирусом зависает на
    локальном адресе, поэтому по умолчанию используем Edge. Если Edge не
    найден — браузер по умолчанию. Переопределить: TELEOSINT_BROWSER=default
    (или chrome, edge).
    """
    if HOSTED:
        return ""
    want = (os.environ.get("TELEOSINT_BROWSER") or "edge").strip().lower()
    if want in ("none", "off", "no", "0"):
        return ""
    if want in ("default", "system", "any"):
        try:
            webbrowser.open(url)
            return "браузер по умолчанию"
        except Exception:
            return ""
    exe = _first_existing(CHROME_PATHS) if want == "chrome" else _first_existing(EDGE_PATHS)
    if not exe and want == "chrome":
        exe = _first_existing(EDGE_PATHS)
    if exe:
        try:
            subprocess.Popen([exe, "--new-window", url], close_fds=True)
            return os.path.basename(exe)
        except OSError:
            pass
    try:
        webbrowser.open(url)
        return "браузер по умолчанию"
    except Exception:
        return ""


def _port_taken(port):
    """Занят ли порт. Проверка мгновенная: пробуем занять его сами."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    if excl is not None:
        try:
            s.setsockopt(socket.SOL_SOCKET, excl, 1)
        except OSError:
            pass
    try:
        s.bind((HOST, port))
        return False
    except OSError:
        return True
    finally:
        s.close()


def _existing_instance():
    """Адрес уже работающего сервера, если он отвечает."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in range(PORT, PORT + 3):
        if not _port_taken(port):
            continue
        url = f"http://{HOST}:{port}"
        try:
            with opener.open(url + "/api/init", timeout=3) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and "countries" in data:
            return url
    return ""


# --------------------------------------------------------------- состояние
# Вкладки и всё, что пользователь наработал, храним на сервере (SQLite),
# а не в localStorage: так они переживают закрытие программы и смену
# браузера (в Chrome и Edge localStorage разный).
UI_BUCKET = "ui"
TAB_BUCKET = "tabs"


def load_state():
    ui = cache.get(UI_BUCKET, "main")
    if not isinstance(ui, dict):
        ui = {}
    order = ui.get("tabOrder") if isinstance(ui.get("tabOrder"), list) else []
    tabs, seen = [], set()
    for tid in order:
        tab = cache.get(TAB_BUCKET, str(tid))
        if isinstance(tab, dict) and tab.get("id"):
            key = str(tab.get("id"))
            if key in seen:
                continue
            tabs.append(tab)
            seen.add(key)
    for key, tab in cache.all(TAB_BUCKET):
        if isinstance(tab, dict) and tab.get("id") and str(tab.get("id")) not in seen:
            tabs.append(tab)
            seen.add(str(tab.get("id")))
    return {"ui": ui, "tabs": tabs}


def save_ui(ui):
    if not isinstance(ui, dict):
        return False
    cache.set(UI_BUCKET, "main", ui)
    return True


def save_tab(tab):
    if not isinstance(tab, dict):
        return False
    tid = str(tab.get("id") or "").strip()[:120]
    if not tid:
        return False
    tab["id"] = tid
    cache.set(TAB_BUCKET, tid, tab)
    return True


def drop_tab(tid):
    tid = str(tid or "").strip()[:120]
    if not tid:
        return False
    cache.delete(TAB_BUCKET, tid)
    return True


def _self_check(port):
    """Проверяем, что сервер отвечает сам себе по HTTP.

    Если нет — почти всегда виноват антивирус/VPN, который перехватывает
    соединения к 127.0.0.1. Предупреждаем сразу, а не молчаливым зависанием.
    """
    try:
        with socket.create_connection((HOST, port), timeout=8) as s:
            s.sendall(b"GET /api/init HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
            head = s.recv(32)
        ok = head.startswith(b"HTTP/1.")
    except OSError:
        ok = False
    if not ok:
        print()
        print("ВНИМАНИЕ: сервер не смог подключиться сам к себе.")
        print("Обычно это значит, что соединения к 127.0.0.1 блокирует")
        print("антивирус, VPN или прокси. Добавьте программу в исключения")
        print("или отключите перехват локальных соединений.")


class Server(ThreadingHTTPServer):
    # На Windows SO_REUSEADDR позволяет "сесть" на занятый порт, поэтому там он
    # выключен; на Linux (Render) наоборот нужен для быстрого перезапуска.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True
    request_queue_size = 128

    def handle_error(self, request, client_address):
        # Браузер часто закрывает соединение при перезагрузке страницы —
        # это не ошибка сервера, не засоряем консоль трейсбеками.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, rel):
        full = os.path.normpath(os.path.join(BASE, rel))
        if not full.startswith(BASE + os.sep) or not os.path.isfile(full):
            return self._send(404, b"Not found", "text/plain")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if full.endswith(".js"):
            ctype = "application/javascript"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        if path == "/":
            return self._file("templates/index.html")
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if path == "/api/init":
            return self._send(200, {
                "countries": tp.get_countries(),
                "default": {"country": "RU", "city": "Москва"},
                "max_items": tp.MAX_ITEMS,
                "niches": [
                    {"id": "site", "name": "Сайт: у заведения его нет"},
                    {"id": "socials", "name": "Нет соцсетей"},
                    {"id": "logo", "name": "Нет логотипа"},
                ],
            })
        if path == "/api/state":
            return self._send(200, load_state())
        if path.startswith("/api/job/"):
            job_id = path[len("/api/job/"):].strip("/")
            job = JOBS.get(job_id)
            if not job:
                return self._send(404, {"error": "Задание не найдено", "items": []})
            qs = urllib.parse.parse_qs(parts.query)
            try:
                start = max(0, int((qs.get("from") or ["0"])[0]))
            except (TypeError, ValueError):
                start = 0
            try:
                take = int((qs.get("limit") or [str(jobs.BATCH)])[0])
            except (TypeError, ValueError):
                take = jobs.BATCH
            return self._send(200, job.snapshot(start, take))
        if path.startswith("/static/"):
            return self._file(path.lstrip("/"))
        self._send(404, b"Not found", "text/plain")

    def _json_body(self):
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            n = 0
        if n > 48 * 1024 * 1024:
            return None
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return None

    def do_POST(self):
        parts = urllib.parse.urlsplit(self.path)
        path = parts.path
        if path.startswith("/api/tab/") and path.endswith("/delete"):
            tid = path[len("/api/tab/"):-len("/delete")].strip("/")
            drop_tab(tid)
            return self._send(200, {"ok": True})
        if path == "/api/tab":
            data = self._json_body()
            if not isinstance(data, dict) or not save_tab(data.get("tab")):
                return self._send(400, {"error": "Некорректная вкладка"})
            return self._send(200, {"ok": True})
        if path == "/api/state":
            data = self._json_body()
            ui = data.get("ui") if isinstance(data, dict) else None
            if ui is None and isinstance(data, dict):
                ui = data
            if not save_ui(ui):
                return self._send(400, {"error": "Некорректное состояние"})
            return self._send(200, {"ok": True})
        if path.startswith("/api/job/") and path.endswith("/cancel"):
            job_id = path[len("/api/job/"):-len("/cancel")].strip("/")
            job = JOBS.get(job_id)
            if not job:
                return self._send(404, {"error": "Задание не найдено"})
            job.cancel()
            return self._send(200, {"ok": True})
        if path != "/search":
            return self._send(404, b"Not found", "text/plain")
        if JOBS.running():
            return self._send(409, {
                "error": "Дождитесь окончания текущего поиска или закройте его вкладку."
            })
        data = self._json_body()
        if data is None:
            return self._send(400, {"error": "Некорректный запрос"})

        country = str(data.get("country") or "BY").upper()
        if country not in tp.COUNTRIES:
            country = "BY"
        city = str(data.get("city") or "").strip()[:120] or "Гродно"
        try:
            limit = int(data.get("limit") or 300)
        except (TypeError, ValueError):
            limit = 300
        limit = max(1, min(tp.MAX_ITEMS, limit))
        instagram = bool(data.get("instagram"))
        niches = data.get("niches")
        if not isinstance(niches, list):
            niches = ["site"]
        niches = [n for n in niches if n in ("site", "socials", "logo")][:3] or ["site"]
        mode = data.get("mode")
        if mode not in ("search", "repeat", "new", "unseen"):
            mode = "search"
        exclude = data.get("exclude") if isinstance(data.get("exclude"), list) else []
        exclude = [str(x)[:300] for x in exclude[:8000]]
        force = bool(data.get("force")) or mode in ("repeat", "new")
        boost = bool(data.get("boost"))

        params = {
            "country": country,
            "city": city,
            "limit": limit,
            "instagram": instagram,
            "niches": niches,
            "mode": mode,
            "force": force,
            "boost": boost,
            "exclude": exclude,
        }
        job = JOBS.create(params)
        return self._send(200, {"job_id": job.id, "params": {k: v for k, v in params.items() if k != "exclude"}})


def main():
    # Локально: если сервер уже запущен (например, осталось окно от прошлого
    # раза), не поднимаем второй — просто открываем его в браузере.
    if not HOSTED:
        alive = _existing_instance()
        if alive:
            print("TeleOsint Parser уже запущен:", alive)
            print("Открываю:", alive)
            open_page(alive)
            return

    srv = None
    # На хостинге слушаем ровно тот порт, который дала платформа.
    ports = [PORT] if HOSTED else range(PORT, PORT + 20)
    for port in ports:
        try:
            srv = Server((HOST, port), Handler)
            break
        except OSError:
            continue
    if srv is None:
        if HOSTED:
            raise SystemExit(f"Не удалось занять порт {PORT}. Проверьте переменную PORT.")
        raise SystemExit("Нет свободного порта. Закройте старые окна с сервером и запустите снова.")
    port = srv.server_address[1]

    if HOSTED:
        print(f"TeleOsint Parser v4 запущен на {HOST}:{port} (режим хостинга)", flush=True)

        def _stop(signum, frame):
            # shutdown() нельзя звать прямо из обработчика сигнала в главном потоке.
            threading.Thread(target=srv.shutdown, daemon=True).start()

        for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
            if sig is None:
                continue
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass
        try:
            srv.serve_forever()
        finally:
            srv.server_close()
        return

    url = f"http://{HOST}:{port}"
    print("TeleOsint Parser v4 запущен:", url)
    print("Если окно браузера не открылось — вставьте этот адрес вручную.")
    print("Остановить: закройте это окно или нажмите Ctrl+C")
    threading.Thread(target=_self_check, args=(port,), daemon=True).start()
    threading.Timer(1.0, lambda: open_page(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
