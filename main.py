from builtins import Exception
import pygame
import random
import math
import sys
import os
import struct
import socket
import threading
import json
import time
import uuid
import ctypes

pygame.init()
WIDTH, HEIGHT = 800, 600
PORT = 9876
DISCOVERY_PORT = 9877
BEACON_INTERVAL = 1.0
HOST_TIMEOUT = 3.5

# ---------------- 窗口位置 / 标题辅助 ----------------
def get_screen_size():
    try:
        if sys.platform.startswith("win"):
            return ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
    except Exception:
        pass
    return 1920, 1080

def move_window(x, y):
    try:
        if sys.platform.startswith("win"):
            hwnd = pygame.display.get_wm_info()["window"]
            # SWP_NOSIZE | SWP_NOZORDER
            ctypes.windll.user32.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0, 0x0001 | 0x0004)
    except Exception:
        pass

screen = pygame.display.set_mode((WIDTH, HEIGHT))
clock = pygame.time.Clock()

# ---------------- 本机信息 ----------------
def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def get_default_name():
    try:
        n = socket.gethostname()
        return n[:12] if n else "Player"
    except Exception:
        return "Player"

player_name = get_default_name()

def set_window_role(role):
    sw, sh = get_screen_size()
    if role == "menu":
        pygame.display.set_caption(f"弹球地牢 - 菜单 [PID {os.getpid()}]")
        off = (os.getpid() % 5) * 40
        move_window(60 + off, 40 + off)
    elif role == "single":
        pygame.display.set_caption("弹球地牢 - 单人模式")
        move_window(max(20, (sw - WIDTH) // 2), max(20, (sh - HEIGHT) // 2))
    elif role == "host":
        pygame.display.set_caption(f"弹球地牢 - 主机 P1 [{player_name}]")
        if sw >= WIDTH * 2:
            move_window(10, 40)
        else:
            move_window(20, 30)
    elif role == "client":
        pygame.display.set_caption(f"弹球地牢 - 客户端 P2 [{player_name}]")
        if sw >= WIDTH * 2:
            move_window(WIDTH + 10, 40)
        else:
            move_window(180, 100)

set_window_role("menu")

# ---------------- UDP 发现 ----------------
class Discovery:
    def __init__(self):
        self.mode = None
        self.sock = None
        self.running = False
        self.hosts = {}
        self.lock = threading.Lock()
        self.sid = str(uuid.uuid4())[:8]
        self.get_state = lambda: "waiting"

    def start_broadcast(self, name, game_port, get_state):
        self.mode = "host"
        self.name = name
        self.game_port = game_port
        self.get_state = get_state
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.running = True
        threading.Thread(target=self._broadcast_loop, daemon=True).start()

    def _broadcast_loop(self):
        while self.running:
            try:
                msg = json.dumps({
                    "t": "beacon",
                    "name": self.name,
                    "port": self.game_port,
                    "state": self.get_state(),
                    "sid": self.sid,
                }).encode("utf-8")
                self.sock.sendto(msg, ("255.255.255.255", DISCOVERY_PORT))
            except Exception:
                pass
            time.sleep(BEACON_INTERVAL)

    def start_listen(self):
        self.mode = "client"
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.bind(("", DISCOVERY_PORT))
        self.sock.settimeout(0.5)
        self.running = True
        threading.Thread(target=self._listen_loop, daemon=True).start()

    def _listen_loop(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
                msg = json.loads(data.decode("utf-8"))
                if msg.get("t") == "beacon":
                    ip = addr[0]
                    key = f"{ip}:{msg.get('sid', '')}"
                    with self.lock:
                        self.hosts[key] = {
                            "ip": ip,
                            "name": msg.get("name", "?"),
                            "port": msg.get("port", PORT),
                            "state": msg.get("state", "waiting"),
                            "last_seen": time.time(),
                        }
            except socket.timeout:
                continue
            except Exception:
                pass

    def get_hosts(self):
        now = time.time()
        result = []
        with self.lock:
            for k in list(self.hosts.keys()):
                if now - self.hosts[k]["last_seen"] > HOST_TIMEOUT:
                    del self.hosts[k]
            result = sorted(self.hosts.values(), key=lambda x: x["ip"])
        return result

    def stop(self):
        self.running = False
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None

# ---------------- TCP 网络 ----------------
class Network:
    def __init__(self, player_name="Player"):
        self.role = None
        self.sock = None
        self.conn = None
        self.connected = False
        self.messages = []
        self.pending = []
        self.lock = threading.Lock()
        self.running = False
        self.player_name = player_name
        self.connect_state = None  # None / "connecting" / "accepted" / "rejected" / "error"

    def start_host(self):
        self.role = "host"
        self.running = True
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", PORT))
        self.sock.listen(2)
        self.sock.settimeout(1.0)
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        while self.running and not self.connected:
            try:
                conn, addr = self.sock.accept()
                conn.settimeout(0.5)
                try:
                    data = conn.recv(4096)
                    hello = json.loads(data.decode("utf-8"))
                    if hello.get("t") == "hello":
                        with self.lock:
                            self.pending.append({
                                "conn": conn,
                                "addr": addr,
                                "name": hello.get("name", "Guest"),
                            })
                        conn.settimeout(None)
                    else:
                        conn.close()
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
            except socket.timeout:
                continue
            except Exception:
                break

    def get_pending(self):
        with self.lock:
            if self.pending:
                return self.pending.pop(0)
            return None

    def accept_pending(self, pending):
        self.conn = pending["conn"]
        try:
            line = (json.dumps({"t": "accept"}) + "\n").encode("utf-8")
            self.conn.sendall(line)
        except Exception:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None
            return False
        self.connected = True
        threading.Thread(target=self._recv_loop, args=(self.conn,), daemon=True).start()
        return True

    def reject_pending(self, pending):
        conn = pending["conn"]
        try:
            line = (json.dumps({"t": "reject"}) + "\n").encode("utf-8")
            conn.sendall(line)
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass

    def start_client(self, host):
        self.role = "client"
        self.running = True
        self.connect_state = "connecting"
        threading.Thread(target=self._connect_loop, args=(host,), daemon=True).start()

    def _connect_loop(self, host):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(3.0)
        try:
            sock.connect((host, PORT))
            hello = {"t": "hello", "name": self.player_name}
            sock.sendall((json.dumps(hello) + "\n").encode("utf-8"))
            sock.settimeout(15.0)
            data = sock.recv(4096)
            resp = json.loads(data.decode("utf-8"))
            if resp.get("t") == "accept":
                self.sock = sock
                self.conn = sock
                self.connected = True
                self.connect_state = "accepted"
                sock.settimeout(None)
                threading.Thread(target=self._recv_loop, args=(sock,), daemon=True).start()
            elif resp.get("t") == "reject":
                sock.close()
                self.connect_state = "rejected"
            else:
                sock.close()
                self.connect_state = "error"
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            self.connect_state = "error"

    def _recv_loop(self, sock):
        buf = b""
        while self.running and self.connected:
            try:
                data = sock.recv(8192)
                if not data:
                    self.connected = False
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        msg = json.loads(line.decode("utf-8"))
                        with self.lock:
                            self.messages.append(msg)
                    except Exception:
                        pass
            except Exception:
                self.connected = False
                break

    def send(self, data):
        if not self.connected or not self.conn:
            return
        try:
            line = (json.dumps(data) + "\n").encode("utf-8")
            self.conn.sendall(line)
        except Exception:
            self.connected = False

    def get_messages(self):
        with self.lock:
            msgs = self.messages.copy()
            self.messages.clear()
        return msgs

    def close(self):
        self.running = False
        self.connected = False
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass

# ---------------- 存档 ----------------
SAVE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "save.dat")
SAVE_MAGIC = b"BDUN"
SAVE_VERSION = 1
SAVE_XOR_KEY = 0x5A
SAVE_HEADER = 12
SAVE_TOTAL = 16

def _xor_bytes(data, key):
    return bytes(b ^ key for b in data)

def load_highscore():
    try:
        with open(SAVE_FILE, "rb") as f:
            raw = f.read()
        if len(raw) != SAVE_TOTAL:
            return 0
        data = _xor_bytes(raw, SAVE_XOR_KEY)
        magic, version, value, checksum = struct.unpack("<4sIII", data)
        if magic != SAVE_MAGIC or version != SAVE_VERSION:
            return 0
        if (sum(data[:SAVE_HEADER]) & 0xFFFFFFFF) != checksum:
            return 0
        if value > 1_000_000_000:
            return 0
        return value
    except (FileNotFoundError, OSError, struct.error):
        return 0

def save_highscore(value):
    try:
        head = struct.pack("<4sII", SAVE_MAGIC, SAVE_VERSION, value)
        checksum = sum(head) & 0xFFFFFFFF
        payload = head + struct.pack("<I", checksum)
        encrypted = _xor_bytes(payload, SAVE_XOR_KEY)
        with open(SAVE_FILE, "wb") as f:
            f.write(encrypted)
    except (OSError, struct.error):
        pass

# ---------------- 字体 ----------------
def load_font(size, candidates):
    for font_path in candidates:
        try:
            return pygame.font.Font(font_path, size)
        except (FileNotFoundError, OSError):
            continue
    return pygame.font.Font(None, size)

FONT_BIG = load_font(64, [
    "C:/Windows/Fonts/STXINGKA.TTF",
    "C:/Windows/Fonts/STXINWEI.TTF",
    "C:/Windows/Fonts/STLITI.TTF",
    "C:/Windows/Fonts/msyhbd.ttc",
])
FONT = load_font(28, [
    "C:/Windows/Fonts/STKAITI.TTF",
    "C:/Windows/Fonts/simkai.ttf",
    "C:/Windows/Fonts/msyh.ttc",
])
FONT_SMALL = load_font(18, [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
])
FONT_COMBO = load_font(48, [
    "C:/Windows/Fonts/STXINGKA.TTF",
    "C:/Windows/Fonts/msyhbd.ttc",
])
FONT_SYMBOL = load_font(20, [
    "C:/Windows/Fonts/seguisym.ttf",
    "C:/Windows/Fonts/seguiemj.ttf",
    "C:/Windows/Fonts/msyh.ttc",
])

BG = (18, 20, 28)
WHITE = (240, 240, 240)
GRAY = (150, 150, 160)
ACCENT = (100, 180, 255)
RED = (240, 90, 90)
YELLOW = (250, 220, 100)
GOLD = (255, 200, 60)
GREEN = (100, 220, 140)

# ---------------- 全局状态 ----------------
mode = "single"
net = None
discovery = None
state = "MENU"
score1 = 0
score2 = 0
lives1 = 3
lives2 = 3
highscore = load_highscore()
new_record = False
winner = None
level = 1
paddle_width = 100
ball_speed = 8
score_mult = 1
combo = 0
temp_mult = 1
balls = []
bricks = []
drops = []
paddle = None
paddle2 = None
upgrade_choices = []
input_error = ""
current_pending = None
selected_index = 0
scan_hosts_cache = []

UPGRADES = [
    ("加长挡板", "宽度 +30", "paddle"),
    ("多球", "额外分裂一个球", "multiball"),
    ("生命 +1", "增加一条命", "life"),
    ("球速降低", "球速 -10%", "slow"),
    ("分数 x2", "本局得分翻倍", "score"),
    ("砖块减少", "下一关砖块更少", "fewer"),
]

DROP_TYPES = ["paddle", "multiball", "life", "slow", "score"]

DROP_COLORS = {
    "paddle": (100, 180, 255),
    "multiball": (180, 120, 240),
    "life": (240, 90, 90),
    "slow": (100, 220, 200),
    "score": (250, 220, 100),
}

# ---------------- 实体 ----------------
class Ball:
    def __init__(self, x, y, vx, vy, last_hitter=1):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = 8
        self.last_hitter = last_hitter

class Paddle:
    def __init__(self, x, y, w, h):
        self.rect = pygame.Rect(x, y, w, h)

class Brick:
    def __init__(self, x, y, w, h, color, hp=1, kind="normal"):
        self.rect = pygame.Rect(x, y, w, h)
        self.color = color
        self.hp = hp
        self.max_hp = hp
        self.kind = kind
        self.alive = True

class Drop:
    def __init__(self, x, y, kind):
        self.x = x
        self.y = y
        self.kind = kind
        self.vy = 3
        self.radius = 12
        self.alive = True

# ---------------- 生成/重置 ----------------
def create_ball(pad, x=None, y=None, last_hitter=1):
    if x is None:
        x = pad.rect.centerx
    if y is None:
        y = pad.rect.top - 14
    vx = random.choice([-1, 1]) * ball_speed * 0.7
    vy = -ball_speed
    return Ball(x, y, vx, vy, last_hitter)

def generate_level(lv):
    result = []
    cols = 10
    rows = min(2 + lv, 7)
    bw, bh = 68, 22
    gap = 6
    total_w = cols * bw + (cols - 1) * gap
    start_x = (WIDTH - total_w) // 2
    start_y = 80
    colors = [
        (220, 80, 80), (240, 160, 60), (240, 220, 80),
        (100, 200, 120), (80, 160, 240), (160, 120, 240),
        (220, 100, 180),
    ]
    for r in range(rows):
        for c in range(cols):
            if random.random() < 0.12:
                continue
            x = start_x + c * (bw + gap)
            y = start_y + r * (bh + gap)
            base_color = colors[r % len(colors)]
            hp = 1
            kind = "normal"
            roll = random.random()
            if lv >= 2 and roll < 0.12:
                hp = 2
            if lv >= 3 and roll < 0.05:
                hp = 3
            if lv >= 2 and 0.18 <= roll < 0.24:
                kind = "explosive"
            if lv >= 4 and 0.24 <= roll < 0.28:
                kind = "unbreakable"
                hp = -1
            result.append(Brick(x, y, bw, bh, base_color, hp, kind))
    if not result:
        result.append(Brick(start_x, start_y, bw, bh, colors[0]))
    if not any(b.kind != "unbreakable" for b in result):
        result.append(Brick(start_x, start_y, bw, bh, colors[0]))
    return result

def reset_game(init_paddle2=False):
    global score1, score2, lives1, lives2, level, paddle_width, ball_speed
    global score_mult, combo, temp_mult, balls, bricks, drops, paddle, paddle2
    global new_record, winner
    score1 = 0
    score2 = 0
    lives1 = 3
    lives2 = 3
    new_record = False
    winner = None
    level = 1
    paddle_width = 100
    ball_speed = 8
    score_mult = 1
    temp_mult = 1
    combo = 0
    if init_paddle2:
        paddle = Paddle(WIDTH // 4 - paddle_width // 2, HEIGHT - 40, paddle_width, 14)
        paddle2 = Paddle(WIDTH * 3 // 4 - paddle_width // 2, HEIGHT - 40, paddle_width, 14)
    else:
        paddle = Paddle((WIDTH - paddle_width) // 2, HEIGHT - 40, paddle_width, 14)
        paddle2 = None
    bricks = generate_level(level)
    if init_paddle2:
        balls = [create_ball(paddle, x=WIDTH // 2, y=HEIGHT // 2 + 100, last_hitter=0)]
    else:
        balls = [create_ball(paddle)]
    drops = []

def end_game():
    global highscore, new_record
    if mode == "single" and score1 > highscore:
        highscore = score1
        new_record = True
        save_highscore(highscore)
    else:
        new_record = False

def clamp_to_half(pad, half):
    if pad is None:
        return
    if half == "left":
        min_x = pad.rect.width // 2
        max_x = WIDTH // 2
    elif half == "right":
        min_x = WIDTH // 2
        max_x = WIDTH - pad.rect.width // 2
    else:
        min_x = pad.rect.width // 2
        max_x = WIDTH - pad.rect.width // 2
    pad.rect.centerx = max(min_x, min(max_x, pad.rect.centerx))

def check_battle_win():
    if lives1 <= 0 and lives2 <= 0:
        return "DRAW"
    if lives1 <= 0:
        return "P2"
    if lives2 <= 0:
        return "P1"
    if not any(b.alive and b.kind != "unbreakable" for b in bricks):
        if score1 > score2:
            return "P1"
        elif score2 > score1:
            return "P2"
        else:
            return "DRAW"
    return None

# ---------------- 碰撞 ----------------
def ball_collides_rect(ball, rect):
    cx = max(rect.left, min(ball.x, rect.right))
    cy = max(rect.top, min(ball.y, rect.bottom))
    dx = ball.x - cx
    dy = ball.y - cy
    return dx * dx + dy * dy <= ball.radius * ball.radius

def resolve_brick_collision(ball, brick):
    bx = ball.x - brick.rect.centerx
    by = ball.y - brick.rect.centery
    if abs(bx) / brick.rect.width > abs(by) / brick.rect.height:
        ball.vx *= -1
        if bx > 0:
            ball.x = brick.rect.right + ball.radius
        else:
            ball.x = brick.rect.left - ball.radius
    else:
        ball.vy *= -1
        if by > 0:
            ball.y = brick.rect.bottom + ball.radius
        else:
            ball.y = brick.rect.top - ball.radius

def explode(brick, bricks):
    cx, cy = brick.rect.centerx, brick.rect.centery
    radius = 110
    for b in bricks:
        if b.alive and b is not brick and b.kind != "unbreakable":
            dx = b.rect.centerx - cx
            dy = b.rect.centery - cy
            if dx * dx + dy * dy <= radius * radius:
                b.alive = False

def apply_paddle_width(w):
    global paddle_width
    paddle_width = w
    for pad in (paddle, paddle2):
        if pad:
            old_cx = pad.rect.centerx
            pad.rect.width = paddle_width
            pad.rect.centerx = old_cx

def apply_drop(drop, player=1):
    global lives1, lives2, ball_speed, score_mult, temp_mult, balls
    if drop.kind == "paddle":
        apply_paddle_width(min(220, paddle_width + 20))
    elif drop.kind == "multiball":
        if balls:
            extra = [Ball(b.x, b.y, -b.vx, b.vy, b.last_hitter) for b in balls]
            balls.extend(extra)
        else:
            balls.append(create_ball(paddle))
    elif drop.kind == "life":
        if mode == "single":
            lives1 += 1
        else:
            if player == 1:
                lives1 += 1
            else:
                lives2 += 1
    elif drop.kind == "slow":
        ball_speed = max(3.5, ball_speed * 0.9)
        for b in balls:
            b.vx *= 0.9
            b.vy *= 0.9
    elif drop.kind == "score":
        temp_mult *= 2

def apply_upgrade(idx):
    global lives1, ball_speed, score_mult, bricks, balls
    name, desc, key = upgrade_choices[idx]
    if key == "paddle":
        apply_paddle_width(min(220, paddle_width + 30))
    elif key == "multiball":
        if balls:
            extra = [Ball(b.x, b.y, -b.vx, b.vy, b.last_hitter) for b in balls]
            balls.extend(extra)
        else:
            balls.append(create_ball(paddle))
    elif key == "life":
        lives1 += 1
    elif key == "slow":
        ball_speed = max(3.5, ball_speed * 0.9)
        for b in balls:
            b.vx *= 0.9
            b.vy *= 0.9
    elif key == "score":
        score_mult *= 2
    bricks = generate_level(level)
    if key == "fewer":
        for b in bricks:
            if random.random() < 0.25:
                b.alive = False
    if not balls:
        balls = [create_ball(paddle)]

def broadcast_state():
    if not net or not net.connected:
        return
    msg = {
        "t": "state",
        "balls": [[b.x, b.y, b.vx, b.vy, b.last_hitter] for b in balls],
        "bricks": [[b.rect.x, b.rect.y, b.rect.width, b.rect.height,
                    list(b.color), b.hp, b.kind, b.alive] for b in bricks],
        "drops": [[d.x, d.y, d.kind] for d in drops],
        "p1x": paddle.rect.centerx if paddle else 0,
        "score1": score1,
        "score2": score2,
        "lives1": lives1,
        "lives2": lives2,
        "level": level,
        "combo": combo,
        "state": state,
        "pw": paddle_width,
        "mult": score_mult * temp_mult,
        "winner": winner,
        "upgrades": [list(u) for u in upgrade_choices] if state == "UPGRADE" else None,
    }
    net.send(msg)

# ---------------- 更新 ----------------
def update_single():
    global state, score1, lives1, balls, bricks, drops, level, upgrade_choices
    global combo, ball_speed, temp_mult
    if state != "PLAYING":
        return

    if not any(b.alive and b.kind != "unbreakable" for b in bricks):
        if level >= 5:
            end_game()
            state = "WIN"
            return
        else:
            level += 1
            ball_speed = min(10, ball_speed * 1.05)
            combo = 0
            upgrade_choices = random.sample(UPGRADES, 3)
            state = "UPGRADE"
            return

    mx, _ = pygame.mouse.get_pos()
    paddle.rect.centerx = mx
    clamp_to_half(paddle, "full")

    for ball in balls[:]:
        ball.x += ball.vx
        ball.y += ball.vy

        if ball.x - ball.radius < 0:
            ball.x = ball.radius
            ball.vx = abs(ball.vx)
        elif ball.x + ball.radius > WIDTH:
            ball.x = WIDTH - ball.radius
            ball.vx = -abs(ball.vx)
        if ball.y - ball.radius < 0:
            ball.y = ball.radius
            ball.vy = abs(ball.vy)
        if ball.y - ball.radius > HEIGHT:
            balls.remove(ball)
            continue

        if ball.vy > 0 and ball_collides_rect(ball, paddle.rect):
            ball.y = paddle.rect.top - ball.radius
            offset = (ball.x - paddle.rect.centerx) / (paddle.rect.width / 2)
            offset = max(-1.0, min(1.0, offset))
            speed = max(ball_speed, math.hypot(ball.vx, ball.vy))
            angle = offset * (math.pi / 3)
            ball.vx = speed * math.sin(angle)
            ball.vy = -speed * math.cos(angle)
            ball.last_hitter = 1
            temp_mult = 1

        for brick in bricks:
            if brick.alive and ball_collides_rect(ball, brick.rect):
                resolve_brick_collision(ball, brick)
                if brick.kind == "unbreakable":
                    pass
                else:
                    brick.hp -= 1
                    if brick.hp <= 0:
                        brick.alive = False
                        combo += 1
                        score1 += 10 * combo * score_mult * temp_mult
                        if random.random() < 0.15:
                            drops.append(Drop(brick.rect.centerx, brick.rect.centery, random.choice(DROP_TYPES)))
                        if brick.kind == "explosive":
                            explode(brick, bricks)
                break

    if not balls:
        lives1 -= 1
        combo = 0
        drops.clear()
        if lives1 <= 0:
            end_game()
            state = "GAME_OVER"
            return
        else:
            balls = [create_ball(paddle)]

    for drop in drops[:]:
        drop.y += drop.vy
        if drop.y - drop.radius > HEIGHT:
            drops.remove(drop)
            continue
        if drop.y + drop.radius >= paddle.rect.top and drop.y - drop.radius <= paddle.rect.bottom:
            if paddle.rect.left <= drop.x <= paddle.rect.right:
                apply_drop(drop, player=1)
                drops.remove(drop)

def update_host():
    global state, score1, score2, lives1, lives2, balls, bricks, drops, level
    global upgrade_choices, combo, ball_speed, temp_mult, winner

    if not net or not net.connected:
        state = "DISCONNECTED"
        return

    for msg in net.get_messages():
        if msg.get("t") == "paddle" and paddle2:
            paddle2.rect.centerx = msg["x"]
            clamp_to_half(paddle2, "right")

    if state != "PLAYING":
        broadcast_state()
        return

    mx, _ = pygame.mouse.get_pos()
    paddle.rect.centerx = mx
    clamp_to_half(paddle, "left")

    for ball in balls[:]:
        ball.x += ball.vx
        ball.y += ball.vy

        if ball.x - ball.radius < 0:
            ball.x = ball.radius
            ball.vx = abs(ball.vx)
        elif ball.x + ball.radius > WIDTH:
            ball.x = WIDTH - ball.radius
            ball.vx = -abs(ball.vx)
        if ball.y - ball.radius < 0:
            ball.y = ball.radius
            ball.vy = abs(ball.vy)

        if ball.y - ball.radius > HEIGHT:
            balls.remove(ball)
            if ball.last_hitter == 2:
                lives2 -= 1
            else:
                lives1 -= 1
            w = check_battle_win()
            if w:
                winner = w
                end_game()
                state = "WIN"
                broadcast_state()
                return
            continue

        hit = False
        for pad, hitter in ((paddle, 1), (paddle2, 2)):
            if pad and ball.vy > 0 and ball_collides_rect(ball, pad.rect):
                ball.y = pad.rect.top - ball.radius
                offset = (ball.x - pad.rect.centerx) / (pad.rect.width / 2)
                offset = max(-1.0, min(1.0, offset))
                speed = max(ball_speed, math.hypot(ball.vx, ball.vy))
                angle = offset * (math.pi / 3)
                ball.vx = speed * math.sin(angle)
                ball.vy = -speed * math.cos(angle)
                ball.last_hitter = hitter
                temp_mult = 1
                hit = True
                break
        if hit:
            continue

        for brick in bricks:
            if brick.alive and ball_collides_rect(ball, brick.rect):
                resolve_brick_collision(ball, brick)
                if brick.kind == "unbreakable":
                    pass
                else:
                    brick.hp -= 1
                    if brick.hp <= 0:
                        brick.alive = False
                        combo += 1
                        gained = 10 * combo * score_mult * temp_mult
                        if ball.last_hitter == 2:
                            score2 += gained
                        else:
                            score1 += gained
                        if random.random() < 0.15:
                            drops.append(Drop(brick.rect.centerx, brick.rect.centery, random.choice(DROP_TYPES)))
                        if brick.kind == "explosive":
                            explode(brick, bricks)
                break

    if not balls:
        w = check_battle_win()
        if w:
            winner = w
            end_game()
            state = "WIN"
            broadcast_state()
            return
        combo = 0
        drops.clear()
        balls = [create_ball(paddle, x=WIDTH // 2, y=HEIGHT // 2 + 100, last_hitter=0)]

    for drop in drops[:]:
        drop.y += drop.vy
        if drop.y - drop.radius > HEIGHT:
            drops.remove(drop)
            continue
        for pad, player in ((paddle, 1), (paddle2, 2)):
            if not pad:
                continue
            if drop.y + drop.radius >= pad.rect.top and drop.y - drop.radius <= pad.rect.bottom:
                if pad.rect.left <= drop.x <= pad.rect.right:
                    apply_drop(drop, player=player)
                    drops.remove(drop)
                    break

    # 砖块清空时立即结算
    w = check_battle_win()
    if w:
        winner = w
        end_game()
        state = "WIN"
        broadcast_state()
        return

    broadcast_state()

def update_client():
    global state, score1, score2, lives1, lives2, balls, bricks, drops
    global level, upgrade_choices, combo, score_mult, temp_mult, paddle_width, winner

    if not net or not net.connected:
        state = "DISCONNECTED"
        return

    mx, _ = pygame.mouse.get_pos()
    if state == "PLAYING":
        net.send({"t": "paddle", "x": mx})
    if paddle2:
        paddle2.rect.centerx = mx
        clamp_to_half(paddle2, "right")

    for msg in net.get_messages():
        if msg.get("t") != "state":
            continue
        balls = [Ball(b[0], b[1], b[2], b[3], b[4]) for b in msg["balls"]]
        new_bricks = []
        for b in msg["bricks"]:
            brick = Brick(b[0], b[1], b[2], b[3], tuple(b[4]), b[5], b[6])
            brick.alive = b[7]
            new_bricks.append(brick)
        bricks = new_bricks
        drops = [Drop(d[0], d[1], d[2]) for d in msg["drops"]]
        paddle_width = msg["pw"]
        if paddle:
            paddle.rect.width = paddle_width
            paddle.rect.centerx = msg["p1x"]
        if paddle2:
            paddle2.rect.width = paddle_width
        score1 = msg["score1"]
        score2 = msg["score2"]
        lives1 = msg["lives1"]
        lives2 = msg["lives2"]
        level = msg["level"]
        combo = msg["combo"]
        state = msg["state"]
        score_mult = msg["mult"]
        temp_mult = 1
        winner = msg.get("winner")
        if msg.get("upgrades"):
            upgrade_choices = [tuple(u) for u in msg["upgrades"]]

def update():
    # 仅游戏相关状态才跑核心更新，避免扫描/等待界面误触发断线
    if state not in ("PLAYING", "UPGRADE", "GAME_OVER", "WIN"):
        return
    if mode == "single":
        update_single()
    elif mode == "host":
        update_host()
    elif mode == "client":
        update_client()

# ---------------- 绘制 ----------------
def brick_color(brick):
    if brick.kind == "unbreakable":
        return (120, 120, 130)
    if brick.kind == "explosive":
        return (255, 140, 50)
    if brick.hp == 1:
        return brick.color
    factor = max(0.4, 1.0 - (brick.hp - 1) * 0.25)
    return tuple(int(c * factor) for c in brick.color)

def draw_game():
    screen.fill(BG)
    for brick in bricks:
        if brick.alive:
            c = brick_color(brick)
            pygame.draw.rect(screen, c, brick.rect, border_radius=4)
            if brick.hp > 1:
                pygame.draw.rect(screen, (255, 255, 255), brick.rect, 1, border_radius=4)
    if paddle:
        pygame.draw.rect(screen, ACCENT, paddle.rect, border_radius=6)
    if paddle2:
        pygame.draw.rect(screen, GREEN, paddle2.rect, border_radius=6)
    for ball in balls:
        color = WHITE
        if mode in ("host", "client"):
            if ball.last_hitter == 1:
                color = ACCENT
            elif ball.last_hitter == 2:
                color = GREEN
        pygame.draw.circle(screen, color, (int(ball.x), int(ball.y)), ball.radius)
    for drop in drops:
        c = DROP_COLORS.get(drop.kind, WHITE)
        pygame.draw.circle(screen, c, (int(drop.x), int(drop.y)), drop.radius)
        pygame.draw.circle(screen, WHITE, (int(drop.x), int(drop.y)), drop.radius, 1)

def draw_hud():
    s3 = FONT_SMALL.render(f"关卡: {level}/5", True, WHITE)
    screen.blit(s3, (WIDTH // 2 - s3.get_width() // 2, 12))

    if mode == "single":
        s1 = FONT_SMALL.render(f"分数: {score1}", True, WHITE)
        screen.blit(s1, (15, 12))
        hs = FONT_SMALL.render(f"最高分: {highscore}", True, GOLD)
        screen.blit(hs, (15, 36))
        life_label = FONT_SMALL.render("生命: ", True, RED)
        screen.blit(life_label, (WIDTH - 190, 12))
        hearts = FONT_SYMBOL.render("♥ " * lives1, True, RED)
        screen.blit(hearts, (WIDTH - 190 + life_label.get_width(), 10))
        total_mult = score_mult * temp_mult
        if total_mult > 1:
            color = YELLOW if temp_mult > 1 else GOLD
            ms = FONT_SMALL.render(f"倍率 x{total_mult}", True, color)
            screen.blit(ms, (WIDTH - 190, 36))
    else:
        p1_s = FONT_SMALL.render(f"P1: {score1}", True, ACCENT)
        screen.blit(p1_s, (15, 12))
        p1_l = FONT_SMALL.render("生命 ", True, ACCENT)
        screen.blit(p1_l, (15, 36))
        p1_h = FONT_SYMBOL.render("♥ " * max(0, lives1), True, ACCENT)
        screen.blit(p1_h, (15 + p1_l.get_width(), 34))

        p2_s = FONT_SMALL.render(f"P2: {score2}", True, GREEN)
        screen.blit(p2_s, (WIDTH - 130, 12))
        p2_l = FONT_SMALL.render("生命 ", True, GREEN)
        screen.blit(p2_l, (WIDTH - 130, 36))
        p2_h = FONT_SYMBOL.render("♥ " * max(0, lives2), True, GREEN)
        screen.blit(p2_h, (WIDTH - 130 + p2_l.get_width(), 34))

        total_mult = score_mult * temp_mult
        if total_mult > 1:
            color = YELLOW if temp_mult > 1 else GOLD
            ms = FONT_SMALL.render(f"x{total_mult}", True, color)
            screen.blit(ms, (WIDTH // 2 - ms.get_width() // 2, 36))

        tag = "主机 P1" if mode == "host" else "客户端 P2"
        ts = FONT_SMALL.render(tag, True, GREEN if mode == "client" else ACCENT)
        screen.blit(ts, (15, 60))

    if combo >= 2:
        cs = FONT_COMBO.render(f"x{combo}", True, YELLOW)
        screen.blit(cs, (WIDTH // 2 - cs.get_width() // 2, 500))

def draw_menu():
    screen.fill(BG)
    t = FONT_BIG.render("弹球地牢", True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 80))
    st = FONT.render("打砖块 + 肉鸽强化", True, GRAY)
    screen.blit(st, (WIDTH // 2 - st.get_width() // 2, 170))
    hs = FONT.render(f"最高分: {highscore}", True, GOLD)
    screen.blit(hs, (WIDTH // 2 - hs.get_width() // 2, 215))

    name_line = FONT_SMALL.render(f"你的昵称: {player_name}", True, ACCENT)
    screen.blit(name_line, (WIDTH // 2 - name_line.get_width() // 2, 255))

    options = [
        ("空格  单人模式", WHITE),
        ("H     作为主机（对战）", GREEN),
        ("C     扫描局域网加入（对战）", ACCENT),
    ]
    for i, (text, color) in enumerate(options):
        opt = FONT.render(text, True, color)
        screen.blit(opt, (WIDTH // 2 - opt.get_width() // 2, 300 + i * 50))

    hints = [
        "对战：P1 控制左侧，P2 控制右侧，共享砖块",
        "谁最后碰球谁得分，球掉谁的命归谁",
    ]
    for i, h in enumerate(hints):
        hint = FONT_SMALL.render(h, True, GRAY)
        screen.blit(hint, (WIDTH // 2 - hint.get_width() // 2, 480 + i * 26))

def draw_host_wait():
    screen.fill(BG)
    t = FONT.render("等待玩家加入...", True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 140))
    label = FONT_SMALL.render("本机 IP（朋友输入 / 或自动发现）", True, GRAY)
    screen.blit(label, (WIDTH // 2 - label.get_width() // 2, 220))
    ip = get_local_ip()
    ip_text = FONT_BIG.render(ip, True, GOLD)
    screen.blit(ip_text, (WIDTH // 2 - ip_text.get_width() // 2, 250))
    hint = FONT_SMALL.render(f"端口 {PORT}   你的昵称: {player_name}", True, GRAY)
    screen.blit(hint, (WIDTH // 2 - hint.get_width() // 2, 350))
    hint2 = FONT_SMALL.render("客户端按 C 自动发现你的主机", True, GRAY)
    screen.blit(hint2, (WIDTH // 2 - hint2.get_width() // 2, 385))
    hint3 = FONT_SMALL.render("按 ESC 取消", True, GRAY)
    screen.blit(hint3, (WIDTH // 2 - hint3.get_width() // 2, 425))

def draw_challenge():
    screen.fill(BG)
    t = FONT.render("收到挑战请求", True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 140))

    if current_pending:
        name = current_pending.get("name", "?")
        ip = current_pending["addr"][0]
        n_text = FONT_BIG.render(name, True, ACCENT)
        screen.blit(n_text, (WIDTH // 2 - n_text.get_width() // 2, 220))
        ip_text = FONT_SMALL.render(f"来自 {ip}", True, GRAY)
        screen.blit(ip_text, (WIDTH // 2 - ip_text.get_width() // 2, 290))

    y = FONT.render("Y   接受", True, GREEN)
    screen.blit(y, (WIDTH // 2 - 120, 370))
    n = FONT.render("N   拒绝", True, RED)
    screen.blit(n, (WIDTH // 2 + 20, 370))

    hint = FONT_SMALL.render("接受后将开始对战", True, GRAY)
    screen.blit(hint, (WIDTH // 2 - hint.get_width() // 2, 460))

def draw_scanning():
    screen.fill(BG)
    t = FONT.render("扫描局域网主机...", True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 70))

    if not scan_hosts_cache:
        wait = FONT_SMALL.render("搜索中，请稍候...", True, GRAY)
        screen.blit(wait, (WIDTH // 2 - wait.get_width() // 2, 260))
    else:
        list_y = 130
        for i, h in enumerate(scan_hosts_cache):
            is_sel = (i == selected_index)
            playable = (h["state"] == "waiting")
            bg_rect = pygame.Rect(120, list_y + i * 60, WIDTH - 240, 50)
            if is_sel:
                pygame.draw.rect(screen, (45, 55, 85), bg_rect, border_radius=8)
                pygame.draw.rect(screen, ACCENT, bg_rect, 2, border_radius=8)
            name_color = WHITE if playable else GRAY
            status_color = GREEN if playable else RED
            status_text = "可加入" if playable else "游戏中"

            name_str = f"{h['name']}  ({h['ip']})"
            ns = FONT_SMALL.render(name_str, True, name_color)
            screen.blit(ns, (140, list_y + i * 60 + 15))

            ss = FONT_SMALL.render(status_text, True, status_color)
            screen.blit(ss, (WIDTH - 160, list_y + i * 60 + 15))

    if input_error:
        err = FONT_SMALL.render(input_error, True, RED)
        screen.blit(err, (WIDTH // 2 - err.get_width() // 2, 500))

    hint = FONT_SMALL.render("↑ ↓ 选择   Enter 连接   ESC 取消", True, GRAY)
    screen.blit(hint, (WIDTH // 2 - hint.get_width() // 2, 550))

def draw_connecting():
    screen.fill(BG)
    t = FONT.render("正在连接...", True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 200))
    hint = FONT_SMALL.render("等待主机接受请求，请稍候", True, GRAY)
    screen.blit(hint, (WIDTH // 2 - hint.get_width() // 2, 280))
    hint2 = FONT_SMALL.render("按 ESC 取消", True, GRAY)
    screen.blit(hint2, (WIDTH // 2 - hint2.get_width() // 2, 330))

def draw_upgrade():
    overlay = pygame.Surface((WIDTH, HEIGHT))
    overlay.set_alpha(190)
    overlay.fill((0, 0, 0))
    screen.blit(overlay, (0, 0))
    t = FONT.render("选择强化", True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 140))
    box_w, box_h = 200, 140
    gap = 30
    total = 3 * box_w + 2 * gap
    sx = (WIDTH - total) // 2
    for i, (name, desc, key) in enumerate(upgrade_choices):
        x = sx + i * (box_w + gap)
        y = 220
        rect = pygame.Rect(x, y, box_w, box_h)
        pygame.draw.rect(screen, (45, 50, 70), rect, border_radius=10)
        pygame.draw.rect(screen, ACCENT, rect, 2, border_radius=10)
        num = FONT.render(str(i + 1), True, ACCENT)
        screen.blit(num, (x + 12, y + 8))
        ns = FONT.render(name, True, WHITE)
        screen.blit(ns, (x + box_w // 2 - ns.get_width() // 2, y + 48))
        ds = FONT_SMALL.render(desc, True, GRAY)
        screen.blit(ds, (x + box_w // 2 - ds.get_width() // 2, y + 92))
    h = FONT_SMALL.render("按 1 / 2 / 3 选择", True, GRAY)
    screen.blit(h, (WIDTH // 2 - h.get_width() // 2, 400))

def draw_center(title, sub, hint, record_text=None, record_color=GOLD):
    t = FONT_BIG.render(title, True, WHITE)
    screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 170))
    s = FONT.render(sub, True, GRAY)
    screen.blit(s, (WIDTH // 2 - s.get_width() // 2, 270))
    if record_text:
        rs = FONT.render(record_text, True, record_color)
        screen.blit(rs, (WIDTH // 2 - rs.get_width() // 2, 320))
    h = FONT_SMALL.render(hint, True, GRAY)
    screen.blit(h, (WIDTH // 2 - h.get_width() // 2, 380))

# ---------------- 清理工具 ----------------
def cleanup_network():
    global net, discovery, mode, current_pending
    if net:
        try:
            net.close()
        except Exception:
            pass
        net = None
    if discovery:
        try:
            discovery.stop()
        except Exception:
            pass
        discovery = None
    current_pending = None
    set_window_role("menu")

def get_host_state_for_beacon():
    if state in ("HOST_WAIT", "CHALLENGE_RECEIVED"):
        return "waiting"
    return "playing"

# ---------------- 主循环 ----------------
running = True
while running:
    clock.tick(60)

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
            continue

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                if state in ("HOST_WAIT", "CHALLENGE_RECEIVED", "SCANNING", "CONNECTING",
                             "PLAYING", "GAME_OVER", "WIN", "DISCONNECTED") and mode in ("host", "client"):
                    cleanup_network()
                    state = "MENU"
                    mode = "single"
                    input_error = ""
                else:
                    running = False
                continue

            # ---- 菜单 ----
            if state == "MENU":
                if event.key == pygame.K_SPACE:
                    cleanup_network()
                    mode = "single"
                    set_window_role("single")
                    reset_game(init_paddle2=False)
                    state = "PLAYING"
                elif event.key == pygame.K_h:
                    cleanup_network()
                    mode = "host"
                    set_window_role("host")
                    net = Network(player_name)
                    net.start_host()
                    discovery = Discovery()
                    discovery.start_broadcast(player_name, PORT, get_host_state_for_beacon)
                    state = "HOST_WAIT"
                elif event.key == pygame.K_c:
                    cleanup_network()
                    mode = "client"
                    set_window_role("client")
                    discovery = Discovery()
                    discovery.start_listen()
                    selected_index = 0
                    scan_hosts_cache = []
                    input_error = ""
                    state = "SCANNING"

            # ---- 挑战确认 ----
            elif state == "CHALLENGE_RECEIVED":
                if event.key == pygame.K_y:
                    if current_pending and net:
                        ok = net.accept_pending(current_pending)
                        current_pending = None
                        if ok:
                            # 拒绝其他排队的连接
                            while True:
                                extra = net.get_pending()
                                if not extra:
                                    break
                                net.reject_pending(extra)
                            reset_game(init_paddle2=True)
                            state = "PLAYING"
                            if discovery:
                                discovery.stop()
                                discovery = None
                        else:
                            state = "HOST_WAIT"
                elif event.key == pygame.K_n:
                    if current_pending and net:
                        net.reject_pending(current_pending)
                        current_pending = None
                        state = "HOST_WAIT"

            # ---- 扫描列表 ----
            elif state == "SCANNING":
                if event.key == pygame.K_UP:
                    if scan_hosts_cache:
                        selected_index = (selected_index - 1) % len(scan_hosts_cache)
                elif event.key == pygame.K_DOWN:
                    if scan_hosts_cache:
                        selected_index = (selected_index + 1) % len(scan_hosts_cache)
                elif event.key == pygame.K_RETURN:
                    if scan_hosts_cache and 0 <= selected_index < len(scan_hosts_cache):
                        target = scan_hosts_cache[selected_index]
                        if target["state"] == "waiting":
                            input_error = ""
                            if net:
                                try:
                                    net.close()
                                except Exception:
                                    pass
                            net = Network(player_name)
                            net.start_client(target["ip"])
                            state = "CONNECTING"

            # ---- 强化 ----
            elif state == "UPGRADE":
                if mode != "client" and event.key in (pygame.K_1, pygame.K_2, pygame.K_3):
                    apply_upgrade(event.key - pygame.K_1)
                    state = "PLAYING"
                    if mode == "host":
                        broadcast_state()

            # ---- 结束重开 ----
            elif state in ("GAME_OVER", "WIN") and event.key == pygame.K_r:
                if mode != "client":
                    reset_game(init_paddle2=(mode == "host"))
                    state = "PLAYING"
                    if mode == "host":
                        broadcast_state()

            # ---- 断线 ----
            elif state == "DISCONNECTED":
                cleanup_network()
                state = "MENU"
                mode = "single"

    # ---- HOST_WAIT: 轮询 pending ----
    if state == "HOST_WAIT" and net:
        p = net.get_pending()
        if p:
            current_pending = p
            state = "CHALLENGE_RECEIVED"

    # ---- SCANNING: 刷新列表 ----
    if state == "SCANNING" and discovery:
        scan_hosts_cache = discovery.get_hosts()
        if scan_hosts_cache and selected_index >= len(scan_hosts_cache):
            selected_index = 0
        if not scan_hosts_cache:
            selected_index = 0

    # ---- CONNECTING: 检查连接状态 ----
    if state == "CONNECTING" and net:
        cs = net.connect_state
        if cs == "accepted":
            reset_game(init_paddle2=True)
            state = "PLAYING"
            if discovery:
                discovery.stop()
                discovery = None
        elif cs == "rejected":
            input_error = "主机拒绝了你的请求"
            try:
                net.close()
            except Exception:
                pass
            net = None
            state = "SCANNING"
        elif cs == "error":
            input_error = "连接失败（检查 IP / 防火墙）"
            try:
                net.close()
            except Exception:
                pass
            net = None
            state = "SCANNING"

    # ---- 断线检测 ----
    if mode in ("host", "client") and state in ("PLAYING", "UPGRADE", "GAME_OVER", "WIN"):
        if net and not net.connected and state != "DISCONNECTED":
            state = "DISCONNECTED"

    update()

    if state == "MENU":
        draw_menu()
    elif state == "HOST_WAIT":
        draw_host_wait()
    elif state == "CHALLENGE_RECEIVED":
        draw_challenge()
    elif state == "SCANNING":
        draw_scanning()
    elif state == "CONNECTING":
        draw_connecting()
    elif state == "PLAYING":
        draw_game()
        draw_hud()
    elif state == "UPGRADE":
        draw_game()
        draw_hud()
        draw_upgrade()
    elif state == "GAME_OVER":
        draw_game()
        draw_hud()
        if new_record:
            draw_center("游戏结束", f"得分: {score1}", "按 R 重新开始", "★ 新纪录！★")
        else:
            draw_center("游戏结束", f"得分: {score1}", "按 R 重新开始", f"最高分: {highscore}")
    elif state == "WIN":
        draw_game()
        draw_hud()
        if mode == "single":
            if new_record:
                draw_center("通关！", f"最终得分: {score1}", "按 R 再来一局", "★ 新纪录！★")
            else:
                draw_center("通关！", f"最终得分: {score1}", "按 R 再来一局", f"最高分: {highscore}")
        else:
            if winner == "DRAW":
                draw_center("平局！", f"P1: {score1}    P2: {score2}", "按 R 再来一局")
            elif winner == "P1":
                draw_center("P1 获胜！", f"P1: {score1}    P2: {score2}", "按 R 再来一局")
            elif winner == "P2":
                draw_center("P2 获胜！", f"P1: {score1}    P2: {score2}", "按 R 再来一局")
            else:
                draw_center("结束", f"P1: {score1}    P2: {score2}", "按 R 再来一局")
    elif state == "DISCONNECTED":
        draw_center("连接断开", "按任意键返回菜单", "")

    pygame.display.flip()

cleanup_network()
pygame.quit()
sys.exit()