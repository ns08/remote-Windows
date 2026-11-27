import base64
import io
import json
import os
import platform
import socket
import sys
import threading
import time
import urllib.request
import winreg

from PIL import ImageGrab

AUTH_URL = "https://ss752723.stars.ne.jp/remote_auth/auth_api.php"
RELAY_URL = "https://ss752723.stars.ne.jp/remote_auth/relay_api.php"
CFG_FILE = os.path.join(os.path.expanduser("~"), ".remote_target_windows_daemon.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "RemoteTargetWindowsDaemon"


def register_startup():
    if not getattr(sys, "frozen", False):
        return
    try:
        cmd = f'"{sys.executable}" --background'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
    except Exception:
        pass


def post_json(url: str, payload: dict) -> dict:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as res:
        return json.loads(res.read().decode("utf-8"))


def load_cfg() -> dict:
    if not os.path.exists(CFG_FILE):
        return {}
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as fp:
            return json.load(fp)
    except Exception:
        return {}


def save_cfg(cfg: dict):
    with open(CFG_FILE, "w", encoding="utf-8") as fp:
        json.dump(cfg, fp, ensure_ascii=False, indent=2)


class BackgroundTarget:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.channel_id = cfg.get("channel_id", "")
        self.session_token = cfg.get("session_token", "")
        self.assigned_port = int(cfg.get("assigned_port", 24001))
        self.last_msg_id = 0
        self.sharing = False
        self.memos = []

    def auth_loop(self):
        while True:
            lid = (self.cfg.get("login_id") or "").strip()
            pw = self.cfg.get("password") or ""
            ck = (self.cfg.get("connect_key") or "").strip()
            sa = self.cfg.get("secret_answer") or ""
            if lid and pw and ck and sa:
                try:
                    res = post_json(AUTH_URL, {
                        "action": "login_local_connect",
                        "login_id": lid,
                        "password": pw,
                        "connect_key": ck,
                        "secret_answer": sa,
                        "role": "target",
                    })
                    if res.get("ok"):
                        self.channel_id = res["channel_id"]
                        self.session_token = res["session_token"]
                        self.assigned_port = int(res.get("assigned_port", 24001))
                        self.cfg.update({
                            "channel_id": self.channel_id,
                            "session_token": self.session_token,
                            "assigned_port": self.assigned_port,
                        })
                        save_cfg(self.cfg)
                        return
                except Exception:
                    pass
            time.sleep(5)

    def send_relay(self, payload: dict):
        if not self.channel_id or not self.session_token:
            return
        try:
            post_json(RELAY_URL, {
                "action": "send",
                "role": "target",
                "channel_id": self.channel_id,
                "session_token": self.session_token,
                "payload": payload,
            })
        except Exception:
            pass

    def handle_cmd(self, cmd: dict):
        ctype = cmd.get("type", "")
        if ctype == "request_screen_share":
            self.sharing = True
        elif ctype == "stop_screen_share":
            self.sharing = False
        elif ctype == "tool_memo_add":
            txt = str(cmd.get("text", "")).strip()
            if txt:
                self.memos.append({"time": time.strftime("%m/%d %H:%M"), "text": txt})
            self.send_relay({"type": "tool_result", "tool": "memo_add", "data": {"count": len(self.memos), "memos": self.memos}})
        elif ctype == "tool_memo_list":
            self.send_relay({"type": "tool_result", "tool": "memo_list", "data": {"count": len(self.memos), "memos": self.memos}})
        elif ctype == "tool_memo_clear":
            self.memos.clear()
            self.send_relay({"type": "tool_result", "tool": "memo_clear", "data": {"count": 0, "memos": []}})
        elif ctype == "tool_device_info":
            self.send_relay({
                "type": "tool_result",
                "tool": "device_info",
                "data": {"os": "windows", "platform": platform.platform(), "hostname": socket.gethostname(), "port": self.assigned_port},
            })

    def poll_loop(self):
        while True:
            if not self.channel_id or not self.session_token:
                self.auth_loop()
            try:
                res = post_json(RELAY_URL, {
                    "action": "poll",
                    "role": "target",
                    "channel_id": self.channel_id,
                    "session_token": self.session_token,
                    "after_id": self.last_msg_id,
                })
                if res.get("ok"):
                    self.last_msg_id = int(res.get("after_id", self.last_msg_id))
                    for item in res.get("messages", []):
                        raw = item.get("payload")
                        cmd = json.loads(raw) if isinstance(raw, str) else (raw or {})
                        self.handle_cmd(cmd)
                elif res.get("error") in ("unauthorized", "invalid_session"):
                    self.channel_id = ""
                    self.session_token = ""
            except Exception:
                pass
            time.sleep(0.5)

    def screen_loop(self):
        while True:
            if self.sharing and self.channel_id and self.session_token:
                try:
                    shot = ImageGrab.grab()
                    shot.thumbnail((640, 360))
                    buf = io.BytesIO()
                    shot.save(buf, format="JPEG", quality=50)
                    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                    self.send_relay({
                        "type": "screen_frame",
                        "width": shot.width,
                        "height": shot.height,
                        "port": self.assigned_port,
                        "mime": "image/jpeg",
                        "frame_base64": b64,
                        "ts": int(time.time() * 1000),
                    })
                except Exception:
                    pass
            time.sleep(0.6)

    def start_forever(self):
        register_startup()
        self.auth_loop()
        threading.Thread(target=self.poll_loop, daemon=True).start()
        threading.Thread(target=self.screen_loop, daemon=True).start()
        while True:
            time.sleep(3600)


def main():
    cfg = load_cfg()
    if len(sys.argv) >= 5 and "--background" not in sys.argv:
        cfg["login_id"] = sys.argv[1]
        cfg["password"] = sys.argv[2]
        cfg["connect_key"] = sys.argv[3]
        cfg["secret_answer"] = sys.argv[4]
        save_cfg(cfg)
    BackgroundTarget(cfg).start_forever()


if __name__ == "__main__":
    main()
