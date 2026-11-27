import base64
import io
import json
import os
import platform
import socket
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext
import urllib.request

from PIL import ImageGrab

AUTH_URL = "https://ss752723.stars.ne.jp/remote_auth/auth_api.php"
RELAY_URL = "https://ss752723.stars.ne.jp/remote_auth/relay_api.php"
CACHE_FILE = os.path.join(os.path.expanduser("~"), ".remote_target_windows_cache.json")


def http_post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


class WindowsRemoteTargetApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Remote Target - Windows (ss752723)")
        self.root.geometry("540x520")

        self.channel_id = ""
        self.session_token = ""
        self.assigned_port = 24001
        self.last_msg_id = 0
        self.running = False
        self.screen_share_active = False
        self.memos = []

        self._build_ui()
        cache = self._load_cache()
        if cache.get("has_connected_once"):
            self._populate_cache_fields(cache)
            self.reconnect_from_cache()

    def _build_ui(self):
        pad = {"padx": 10, "pady": 4}
        tk.Label(self.root, text="ログインID").pack(anchor="w", **pad)
        self.login_id_var = tk.StringVar()
        tk.Entry(self.root, textvariable=self.login_id_var).pack(fill="x", **pad)

        tk.Label(self.root, text="パスワード").pack(anchor="w", **pad)
        self.password_var = tk.StringVar()
        tk.Entry(self.root, textvariable=self.password_var, show="*").pack(fill="x", **pad)

        tk.Label(self.root, text="接続キー").pack(anchor="w", **pad)
        self.connect_key_var = tk.StringVar()
        tk.Entry(self.root, textvariable=self.connect_key_var).pack(fill="x", **pad)

        tk.Label(self.root, text="秘密の質問の回答").pack(anchor="w", **pad)
        self.secret_answer_var = tk.StringVar()
        tk.Entry(self.root, textvariable=self.secret_answer_var, show="*").pack(fill="x", **pad)

        btn_row = tk.Frame(self.root)
        btn_row.pack(fill="x", padx=10, pady=8)
        tk.Button(btn_row, text="認証して接続", command=self.connect_manual).pack(side="left", padx=4)
        self.reconnect_btn = tk.Button(btn_row, text="前回接続へ再接続", command=self.reconnect_from_cache)
        self.reconnect_btn.pack(side="left", padx=4)
        self.share_btn = tk.Button(btn_row, text="画面共有 開始/停止", command=self.toggle_screen_share)
        self.share_btn.pack(side="left", padx=4)

        self.status_var = tk.StringVar(value="状態: 未接続")
        tk.Label(self.root, textvariable=self.status_var, anchor="w").pack(fill="x", padx=10, pady=4)

        self.log_box = scrolledtext.ScrolledText(self.root, height=12, state="disabled")
        self.log_box.pack(fill="both", expand=True, padx=10, pady=6)

    def log(self, msg: str):
        def _append():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", f"[{time.strftime('%H:%M:%S')}] {msg}\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.root.after(0, _append)

    def _load_cache(self) -> dict:
        if not os.path.exists(CACHE_FILE):
            return {}
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_cache(self, data: dict):
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _populate_cache_fields(self, cache: dict):
        self.login_id_var.set(cache.get("login_id", ""))
        self.password_var.set(cache.get("password", ""))
        self.connect_key_var.set(cache.get("connect_key", ""))
        self.secret_answer_var.set(cache.get("secret_answer", ""))

    def connect_manual(self):
        lid = self.login_id_var.get().strip()
        pw = self.password_var.get()
        ck = self.connect_key_var.get().strip()
        sa = self.secret_answer_var.get()
        if not lid or not pw or not ck or not sa:
            messagebox.showwarning("入力不足", "すべての項目を入力してください。")
            return
        threading.Thread(target=self._do_login, args=(lid, pw, ck, sa), daemon=True).start()

    def reconnect_from_cache(self):
        cache = self._load_cache()
        if not cache.get("has_connected_once"):
            self.status_var.set("状態: 前回接続キャッシュなし")
            return
        self._populate_cache_fields(cache)
        threading.Thread(
            target=self._do_login,
            args=(
                cache.get("login_id", ""),
                cache.get("password", ""),
                cache.get("connect_key", ""),
                cache.get("secret_answer", ""),
            ),
            daemon=True,
        ).start()

    def _do_login(self, lid: str, pw: str, ck: str, sa: str):
        self.root.after(0, lambda: self.status_var.set("状態: 認証中..."))
        try:
            res = http_post_json(
                AUTH_URL,
                {
                    "action": "login_local_connect",
                    "login_id": lid,
                    "password": pw,
                    "connect_key": ck,
                    "secret_answer": sa,
                    "role": "target",
                },
            )
            if not res.get("ok"):
                err = res.get("error", "auth_failed")
                self.root.after(0, lambda: self.status_var.set(f"状態: 認証失敗 ({err})"))
                return

            self.channel_id = res["channel_id"]
            self.session_token = res["session_token"]
            self.assigned_port = int(res.get("assigned_port", 24001))
            self._save_cache(
                {
                    "has_connected_once": True,
                    "login_id": lid,
                    "password": pw,
                    "connect_key": ck,
                    "secret_answer": sa,
                    "channel_id": self.channel_id,
                    "session_token": self.session_token,
                    "assigned_port": self.assigned_port,
                }
            )
            self.root.after(
                0,
                lambda: self.status_var.set(f"状態: 接続済 (Port={self.assigned_port})"),
            )
            self.log(f"チャネル接続完了: {self.channel_id}")
            if not self.running:
                self.running = True
                threading.Thread(target=self._poll_loop, daemon=True).start()
                threading.Thread(target=self._screen_loop, daemon=True).start()
        except Exception as e:
            self.root.after(0, lambda: self.status_var.set(f"状態: 通信エラー ({e})"))

    def toggle_screen_share(self):
        self.screen_share_active = not self.screen_share_active
        self.log(f"画面共有: {'開始' if self.screen_share_active else '停止'}")

    def _send_relay(self, payload: dict):
        if not self.channel_id or not self.session_token:
            return
        try:
            http_post_json(
                RELAY_URL,
                {
                    "action": "send",
                    "role": "target",
                    "channel_id": self.channel_id,
                    "session_token": self.session_token,
                    "payload": payload,
                },
            )
        except Exception:
            pass

    def _poll_loop(self):
        while self.running:
            try:
                res = http_post_json(
                    RELAY_URL,
                    {
                        "action": "poll",
                        "role": "target",
                        "channel_id": self.channel_id,
                        "session_token": self.session_token,
                        "after_id": self.last_msg_id,
                    },
                )
                if res.get("ok"):
                    self.last_msg_id = int(res.get("after_id", self.last_msg_id))
                    for m in res.get("messages", []):
                        raw = m.get("payload")
                        cmd = json.loads(raw) if isinstance(raw, str) else (raw or {})
                        self._handle_command(cmd)
            except Exception:
                pass
            time.sleep(0.5)

    def _handle_command(self, cmd: dict):
        ctype = cmd.get("type", "")
        if ctype == "request_screen_share":
            self.screen_share_active = True
            self.log("操作元からの要求で画面共有を開始しました")
        elif ctype == "stop_screen_share":
            self.screen_share_active = False
            self.log("操作元からの要求で画面共有を停止しました")
        elif ctype == "tool_memo_add":
            txt = str(cmd.get("text", "")).strip()
            if txt:
                self.memos.append({"time": time.strftime("%m/%d %H:%M"), "text": txt})
            self._send_relay({"type": "tool_result", "tool": "memo_add", "data": {"count": len(self.memos), "memos": self.memos}})
        elif ctype == "tool_memo_list":
            self._send_relay({"type": "tool_result", "tool": "memo_list", "data": {"count": len(self.memos), "memos": self.memos}})
        elif ctype == "tool_memo_clear":
            self.memos.clear()
            self._send_relay({"type": "tool_result", "tool": "memo_clear", "data": {"count": 0, "memos": []}})
        elif ctype == "tool_calc":
            expr = str(cmd.get("expression", ""))
            allowed = set("0123456789+-*/(). ")
            try:
                if not expr or any(c not in allowed for c in expr):
                    raise ValueError("invalid expression")
                val = eval(expr, {"__builtins__": {}}, {})
                self._send_relay({"type": "tool_result", "tool": "calc", "data": {"ok": True, "expression": expr, "result": val}})
            except Exception as e:
                self._send_relay({"type": "tool_result", "tool": "calc", "data": {"ok": False, "error": str(e)}})
        elif ctype == "tool_device_info":
            self._send_relay({
                "type": "tool_result",
                "tool": "device_info",
                "data": {
                    "os": "windows",
                    "platform": platform.platform(),
                    "hostname": socket.gethostname(),
                    "assigned_port": self.assigned_port,
                },
            })
        elif ctype == "tool_set_clipboard":
            txt = str(cmd.get("text", ""))
            def _clip():
                self.root.clipboard_clear()
                self.root.clipboard_append(txt)
            self.root.after(0, _clip)
            self.log("クリップボードを更新しました")

    def _screen_loop(self):
        while self.running:
            if self.screen_share_active and self.channel_id and self.session_token:
                try:
                    img = ImageGrab.grab()
                    img.thumbnail((640, 360))
                    buf = io.BytesIO()
                    img.save(buf, format="JPEG", quality=50)
                    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                    self._send_relay({
                        "type": "screen_frame",
                        "width": img.width,
                        "height": img.height,
                        "port": self.assigned_port,
                        "mime": "image/jpeg",
                        "frame_base64": b64,
                        "ts": int(time.time() * 1000),
                    })
                except Exception:
                    pass
            time.sleep(0.6)


if __name__ == "__main__":
    root = tk.Tk()
    app = WindowsRemoteTargetApp(root)
    root.mainloop()
