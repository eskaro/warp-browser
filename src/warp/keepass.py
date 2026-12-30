"""Клиент браузерной интеграции KeePassXC (тот же протокол, что у расширения KeePassXC-Browser).
Соединение — напрямую с сокетом KeePassXC; шифрование NaCl (см. nacl_lite)."""
import base64
import json
import os
import socket

from . import nacl_lite as nl

SOCKET_NAME = "org.keepassxc.KeePassXC.BrowserServer"


class KeePassError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def socket_candidates():
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return [f"{rt}/{SOCKET_NAME}",
            f"{rt}/app/org.keepassxc.KeePassXC/{SOCKET_NAME}",
            f"{rt}/snap.keepassxc/{SOCKET_NAME}"]


def find_socket():
    for p in socket_candidates():
        if os.path.exists(p):
            return p
    return None


def _b64(b):
    return base64.b64encode(b).decode()


def _unb64(s):
    return base64.b64decode(s)


class Session:
    """Одно соединение: обмен ключами + зашифрованные запросы."""

    def __init__(self, path, timeout=10):
        self.pk, self.sk = nl.keypair()
        self.client_id = _b64(os.urandom(24))
        self.server_pk = None
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        try:
            self.sock.connect(path)
        except OSError as e:
            raise KeePassError("KeePassXC не запущен или интеграция с браузерами выключена "
                               "(KeePassXC → Настройки → Интеграция с браузером)") from e
        self._change_keys()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def _recv(self, expected, timeout):
        self.sock.settimeout(timeout)
        buf = b""
        while True:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout as e:
                raise KeePassError("KeePassXC не ответил вовремя") from e
            if not chunk:
                raise KeePassError("KeePassXC закрыл соединение")
            buf += chunk
            try:
                msg = json.loads(buf.decode())
            except ValueError:
                continue
            buf = b""
            if msg.get("action") in ("database-locked", "database-unlocked") and expected not in (msg.get("action"),):
                continue  # служебные уведомления
            return msg

    @staticmethod
    def _check(msg):
        # KeePassXC на успешный set-login пишет error="success"; настоящая ошибка — success="false" или другой текст
        if msg.get("success") == "false" or msg.get("error") not in (None, "", "success"):
            raise KeePassError(msg.get("error") or "Ошибка KeePassXC", msg.get("errorCode"))

    def _change_keys(self):
        nonce = os.urandom(24)
        req = {"action": "change-public-keys", "publicKey": _b64(self.pk), "nonce": _b64(nonce), "clientID": self.client_id}
        self.sock.sendall(json.dumps(req).encode())
        resp = self._recv("change-public-keys", 10)
        self._check(resp)
        if resp.get("nonce") != _b64(nl.increment_nonce(nonce)):
            raise KeePassError("Неверный ответ KeePassXC (nonce)")
        self.server_pk = _unb64(resp["publicKey"])

    def request(self, action, inner=None, trigger_unlock=False, timeout=10):
        inner = dict(inner or {})
        inner["action"] = action
        nonce = os.urandom(24)
        enc = nl.box(json.dumps(inner).encode(), nonce, self.server_pk, self.sk)
        req = {"action": action, "message": _b64(enc), "nonce": _b64(nonce), "clientID": self.client_id}
        if trigger_unlock:
            req["triggerUnlock"] = "true"
        self.sock.sendall(json.dumps(req).encode())
        resp = self._recv(action, timeout)
        self._check(resp)
        if resp.get("nonce") != _b64(nl.increment_nonce(nonce)):
            raise KeePassError("Неверный ответ KeePassXC (nonce)")
        try:
            plain = nl.box_open(_unb64(resp["message"]), _unb64(resp["nonce"]), self.server_pk, self.sk)
        except (ValueError, KeyError) as e:
            raise KeePassError("Не удалось расшифровать ответ KeePassXC") from e
        out = json.loads(plain.decode())
        self._check(out)
        return out


class KeePass:
    """Высокий уровень: ассоциации хранятся в файле, по одной на базу данных."""

    def __init__(self, store_path):
        self.store_path = store_path
        self.assoc = {}
        try:
            with open(store_path, encoding="utf-8") as f:
                self.assoc = json.load(f)
        except (OSError, ValueError):
            pass

    def _save(self):
        os.makedirs(os.path.dirname(self.store_path), exist_ok=True)
        with open(self.store_path, "w", encoding="utf-8") as f:
            json.dump(self.assoc, f, indent=2)
        os.chmod(self.store_path, 0o600)

    def _session(self):
        path = find_socket()
        if not path:
            raise KeePassError("KeePassXC не запущен или интеграция с браузерами выключена "
                               "(KeePassXC → Настройки → Интеграция с браузером)")
        return Session(path)

    def status(self):
        """-> 'off' | 'locked' | 'unassociated' | 'ready'"""
        if not find_socket():
            return "off"
        try:
            s = self._session()
        except KeePassError:
            return "off"
        try:
            try:
                h = s.request("get-databasehash")["hash"]
            except KeePassError:
                return "locked"
            return "ready" if h in self.assoc else "unassociated"
        finally:
            s.close()

    def associate(self):
        """Просит KeePassXC подтвердить новое подключение (появится окно в KeePassXC). -> имя подключения."""
        s = self._session()
        try:
            h = s.request("get-databasehash", trigger_unlock=True, timeout=120)["hash"]
            id_pk, _id_sk = nl.keypair()
            r = s.request("associate", {"key": _b64(s.pk), "idKey": _b64(id_pk)}, timeout=180)
            self.assoc[h] = {"id": r["id"], "key": _b64(id_pk)}
            self._save()
            return r["id"]
        finally:
            s.close()

    def _current(self, s):
        """Хеш базы + проверка подключения. KeePassXC требует test-associate в этом же соединении."""
        h = s.request("get-databasehash", trigger_unlock=True, timeout=60)["hash"]
        if h not in self.assoc:
            raise KeePassError("Эта база KeePassXC ещё не подключена к WARP")
        a = self.assoc[h]
        try:
            s.request("test-associate", {"id": a["id"], "key": a["key"]})
        except KeePassError as e:
            raise KeePassError("Подключение к базе недействительно — подключите WARP заново") from e
        return h, a

    def unlock(self):
        """Просит KeePassXC показать окно разблокировки базы."""
        s = self._session()
        try:
            s.request("get-databasehash", trigger_unlock=True, timeout=180)
        finally:
            s.close()

    def get_logins(self, url):
        s = self._session()
        try:
            _h, a = self._current(s)
            keys = [{"id": v["id"], "key": v["key"]} for v in self.assoc.values()]
            try:
                r = s.request("get-logins", {"url": url, "keys": keys}, timeout=90)
            except KeePassError as e:
                if e.code == "15" or "No logins found" in str(e):  # для сайта нет записей — это не ошибка
                    return []
                raise
            return [{"login": e.get("login", ""), "password": e.get("password", ""),
                     "name": e.get("name", ""), "uuid": e.get("uuid", "")} for e in r.get("entries", [])]
        finally:
            s.close()

    def set_login(self, url, login, password, uuid=""):
        s = self._session()
        try:
            _h, a = self._current(s)
            nonce = _b64(os.urandom(24))
            s.request("set-login", {"url": url, "submitUrl": url, "id": a["id"], "nonce": nonce,
                                    "login": login, "password": password, "group": "", "groupUuid": "", "uuid": uuid},
                      timeout=120)  # при обновлении записи KeePassXC сам просит подтверждения
        finally:
            s.close()
