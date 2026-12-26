"""Live, loopback-only dashboard. The optional recorder takes the same RGB frames."""
import argparse
from datetime import datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import math
from pathlib import Path
from queue import Queue, Empty
import subprocess
import sys
from threading import Thread
import time

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT, FPS = 1600, 900, 15
INK = "#132137"
DUST = "#566277"
LINE = "#D9DCD9"
PAPER = "#F6F5EF"
BLUE = "#2548CC"
RUST = "#B73C24"
PINE = "#09624F"
MINT = "#C9F78A"
WHITE = "#FFFFFF"


@lru_cache(maxsize=96)
def face(size, weight):
    default = "DejaVuSans" + ("Mono" if weight == "mono" else "")
    if weight in ("bold", "heavy"):
        default += "-Bold"
    try:
        if weight == "mono":
            return ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", size, index=0)
        return ImageFont.truetype("/System/Library/Fonts/Avenir Next.ttc", size,
                                  index={"bold": 2, "heavy": 0, "regular": 5}[weight])
    except OSError:
        return ImageFont.truetype(default + ".ttf", size)


def clock(value):
    date = datetime.fromisoformat(value)
    return date.strftime("%H:%M")


def lead(state):
    kind = state["decision"]
    shift = state["shift_close"]
    late = state["shift_arrival"]
    if kind == "start":
        return "Can I make my connection?", "First look at my two flights", "Plan loaded"
    if kind == "stale":
        return "An old report arrives out of order.", \
               f"Kept revision {state['rev']} over {state['received']}", "Older report ignored"
    if kind == "repeat":
        return "Same delay. No second alert." if state["risks"] else "Same report. Nothing changed.", \
               "Already processed", "Duplicate filtered"
    if late:
        what = f"Arrival {abs(late)} min " + ("later" if late > 0 else "earlier")
        return ("My first flight is " + str(late) + " min late." if late > 0 else what + "."), what, "Risk alert" if kind == "risk" else "Arrival updated"
    if shift:
        what = f"Boarding closes {abs(shift)} min " + ("later" if shift > 0 else "earlier")
        return what + ".", what, "Back on track" if kind == "recovery" else "Deadline updated"
    return "Checking both flights.", "Boarding desk refreshed", "Connection checked"


def guidance(state):
    kind, margin = state["decision"], state["margin"]
    if kind == "repeat":
        return "The agent recognizes a duplicate and keeps the current cutoff."
    if kind == "stale":
        return f"Revision {state['received']} is older than {state['rev']}. Keep the {clock(state['close'])} boarding cutoff."
    if margin < 0 and state["available"] < 0:
        return "Boarding closes before arrival. Ask the airline about alternatives."
    if kind == "risk":
        return f"I need {-margin} more min. Ask the crew about a faster transfer."
    if kind == "recovery":
        return "I can make the walk again, with my reserve intact."
    if margin < 0:
        return f"Now {-margin} min short. The margin changes, but I get no extra alert."
    return f"My plan needs {state['walk']} min to change gates and {state['reserve']} min in reserve."


def paint(history):
    s = history[-1]
    neg = s["margin"] < 0
    accent = RUST if neg else PINE if s["recoveries"] else BLUE
    soft = "#FFE3B1" if neg else MINT
    img = Image.new("RGB", (WIDTH, HEIGHT), PAPER)
    d = ImageDraw.Draw(img)

    def put(x, y, message, size, color=INK, weight="regular", width=1520, align="lm"):
        f = face(size, weight)
        while f.getlength(message) > width and size > 12:
            size -= 1
            f = face(size, weight)
        d.text((x, y), message, fill=color, anchor=align, font=f)

    def line(x1, y1, x2, y2, c=LINE, w=2):
        d.line((x1, y1, x2, y2), fill=c, width=w)

    def dot(x, y, radius, c):
        d.ellipse((x-radius, y-radius, x+radius, y+radius), fill=c)

    def tag(x, y, label, color=DUST, size=19):
        put(x, y, label, size, color, "mono")

    # Identity and route stay fixed while the source changes.
    dot(81, 68, 30, INK)
    for start in (65, 80):
        d.line([(start, 56), (start + 11, 68), (start, 80)], fill=MINT, width=5, joint="curve")
    put(126, 68, "Connection Guardian", 35, INK, "heavy")
    for i, code in enumerate(("SEA", "ORD", "BOS")):
        x = 935 + i*115
        put(x, 68, code, 25, INK, "bold", 74, "mm")
        if i < 2:
            line(x+39, 68, x+75, 68, DUST, 3)
            d.line([(x+66, 60), (x+75, 68), (x+66, 76)], fill=DUST, width=3)
    d.rounded_rectangle((1252, 43, 1546, 93), radius=25, outline="#BFC5C8", width=2)
    put(1399, 68, "SYNTHETIC FLIGHTS", 20, DUST, "mono", 278, "mm")
    line(54, 119, 1546, 119)
    headline, _, _ = lead(s)
    put(52, 182, headline, 63, INK, "heavy", 1450)
    put(55, 249, guidance(s), 32, DUST, "regular", 1490)

    # The deadline ruler has a fixed scale so the passenger sees what moved.
    d.rounded_rectangle((54, 302, 972, 779), radius=32, fill=accent)
    light = "#FBE4DA" if neg else "#E3ECFF" if accent == BLUE else "#DAF7EA"
    tag(100, 354, "ORD    /    GATE C7  TO  F12", light, 21)
    put(924, 354, "DEC 30   CST", 20, light, "mono", 226, "rm")
    label = "MIN SHORT" if neg else "MIN TO SPARE" if s["margin"] > 0 else "MIN LEFT OVER"
    value = str(abs(s["margin"]))
    size = 139
    while face(size, "heavy").getlength(value) > 268:
        size -= 1
    put(93, 463, value, size, WHITE, "heavy", 280)
    offset = int(face(size, "heavy").getlength(value)) + 119
    put(offset, 491, label, 26, soft, "heavy", 260)
    eq = f"{s['available']} min available" if s["available"] >= 0 else "Already closed"
    put(924, 439, eq, 29, WHITE, "bold", 290, "rm")
    put(924, 485, f"{s['walk'] + s['reserve']} min needed", 29, light, "regular", 290, "rm")
    def pos(key):
        dt = datetime.fromisoformat(s[key])
        minutes = (dt.day - 30) * 1440 + dt.hour * 60 + dt.minute - 17 * 60
        return max(102, min(924, round(102 + 822 * (minutes - 10) / 70)))

    a, b, cut = pos("arrival"), pos("target"), pos("close")
    y = 591
    line(102, y, 924, y, light, 2)
    for x in range(102, 925, 59):
        line(x, y+6, x, y+13, light, 2)
    line(min(a, b), y, max(a, b), y, soft, 12)
    line(cut, y-16, cut, y+15, WHITE, 4)
    dot(a, y, 13, WHITE)
    dot(a, y, 6, accent)
    d.polygon([(b-10, y-20), (b+10, y-20), (b, y-6)], fill=soft)
    line(b, y-2, b, y+15, soft, 3)
    for x, caption, key, color in [(101, "FG482 ARRIVAL", "arrival", WHITE),
                                   (399, "ARRIVE BY", "target", soft),
                                   (676, "FG216 CLOSES", "close", WHITE)]:
        tag(x, 666, caption, color, 19)
        put(x, 720, clock(s[key]), 48, color, "heavy")
    dot(101, 634, 7, WHITE)
    d.polygon([(391, 628), (407, 628), (399, 640)], fill=soft)
    line(677, 625, 677, 643, WHITE, 4)

    # Accepted revisions, skipped revisions and notices are distinct.
    d.rounded_rectangle((995, 302, 1546, 779), radius=32, fill=WHITE, outline=LINE, width=2)
    put(1030, 354, "Activity", 33, INK, "heavy")
    put(1507, 354, f"{s['step']:02d} / 06", 21, DUST, "mono", 160, "rm")
    line(1030, 393, 1509, 393)
    for i, row in enumerate(history[-6:]):
        y = 428 + 47*i
        focus = i == len(history[-6:]) - 1
        c = RUST if row["notice"] == "risk" else PINE if row["notice"] == "recovery" else INK
        if focus:
            d.rounded_rectangle((1013, y-21, 1526, y+21), radius=12, fill="#EDF1F4")
        dot(1039, y, 7 if row["notice"] else 4, c if row["notice"] else DUST)
        put(1064, y, lead(row)[2], 24, c if focus or row["notice"] else DUST,
            "bold" if focus or row["notice"] else "regular", 344)
        put(1502, y, f"{row['margin']:+d}m", 22, c, "mono", 84, "rm")
    line(1030, 699, 1509, 699)
    warnings = f"{s['risks']} risk alert" + ("" if s["risks"] == 1 else "s")
    recovered = "1 recovery" if s["recoveries"] == 1 else f"{s['recoveries']} recoveries"
    put(1030, 738, warnings, 26, RUST if s["risks"] else DUST, "bold", 229)
    put(1508, 738, recovered, 26, PINE if s["recoveries"] else DUST, "bold", 228, "rm")

    real = s["source"] == "sprite"
    put(93, 839, "Fly.io Sprite   /   Custom API connector" if real else "Offline   /   Local replay",
        24, INK, "bold", 755)
    put(1544, 839, "READ  " + s["checked"][11:19] + " UTC     /     REV " + str(s["rev"]),
        20, DUST, "mono", 570, "rm")
    return img


def frame(base, elapsed, index):
    img = base.copy()
    d = ImageDraw.Draw(img)
    color = BLUE if index < 6 else PINE
    r = 9 + 3 * math.sin(elapsed*3) if index < 6 else 10
    d.ellipse((66-r, 839-r, 66+r, 839+r), fill=color)
    if index == 6:
        d.line([(60, 839), (65, 844), (73, 835)], fill=WHITE, width=3)
    # One segment per received reading. The active segment sweeps while polling.
    for num in range(1, 7):
        x = 745 + 50*(num-1)
        past = index == 6 or num < index
        d.rounded_rectangle((x, 835, x+40, 843), radius=4, fill=color if past else LINE)
        if num == index and index < 6:
            dx = round(13 * (1 - math.cos(elapsed*2.7)))
            d.rounded_rectangle((x+dx,835,x+dx+14,843), radius=4, fill=color)
    return img


class Screen(BaseHTTPRequestHandler):
    stream = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/":
            data = b"""<!doctype html><meta name="viewport" content="width=device-width">
            <title>Connection Guardian</title><style>body{margin:0;background:#f6f5ef}
            img{display:block;width:100vw;height:100vh;object-fit:contain}</style>
            <img src="/screen" alt="Live connection margin">"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/screen":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=cgframe")
            self.end_headers()
            try:
                while True:
                    data = Screen.stream
                    if data:
                        self.wfile.write(b"--cgframe\r\nContent-Type: image/jpeg\r\n\r\n" + data + b"\r\n")
                    time.sleep(1/FPS)
            except OSError:
                pass
        else:
            self.send_error(404)


def reader(queue):
    try:
        for line in sys.stdin:
            queue.put(json.loads(line))
    finally:
        queue.put(None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default=8721, type=int)
    parser.add_argument("--record", help="New .mp4 path for a real-time screen recording")
    parser.add_argument("--hold", type=float, default=7)
    args = parser.parse_args()
    queue = Queue()
    Thread(target=reader, args=(queue,), daemon=True).start()
    http = ThreadingHTTPServer(("127.0.0.1", args.port), Screen)
    Thread(target=http.serve_forever, daemon=True).start()
    print(f"View at http://127.0.0.1:{http.server_port}", file=sys.stderr, flush=True)
    history, encoder, last = [], None, None
    try:
        row = queue.get(timeout=55)
        if row is None:
            sys.exit("No data. Check the feed.")
        if args.record:
            if not args.record.endswith(".mp4") or Path(args.record).exists():
                parser.error("Provide a new .mp4 file")
            encoder = subprocess.Popen(["ffmpeg", "-nostdin", "-loglevel", "error", "-n",
                "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}",
                "-framerate", str(FPS), "-i", "pipe:0", "-an", "-map_metadata", "-1",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", args.record], stdin=subprocess.PIPE)
        start, tick = time.monotonic(), 0
        while True:
            now = time.monotonic()
            if row:
                history.append(row)
                base = paint(history)
                last = now
                if row["notice"]:
                    print(row["notice"].upper(), "·", guidance(row), file=sys.stderr, flush=True)
            elapsed = now - last
            img = frame(base, elapsed, history[-1]["step"])
            out = BytesIO()
            img.save(out, format="JPEG", quality=91)
            Screen.stream = out.getvalue()
            if encoder:
                encoder.stdin.write(img.tobytes())
            tick += 1
            time.sleep(max(0, start + tick/FPS - time.monotonic()))
            if history[-1]["step"] == 6 and elapsed >= args.hold:
                break
            row = False
            try:
                row = queue.get_nowait()
                if row is None and history[-1]["step"] < 6:
                    sys.exit("Feed stopped early.")
            except Empty:
                pass
    finally:
        http.shutdown()
        http.server_close()
        if encoder:
            encoder.stdin.close()
            if encoder.wait():
                sys.exit("Screen recorder failed.")


if __name__ == "__main__":
    main()
