# SPDX-License-Identifier: GPL-3.0-only
"""The installer's interface: choose packages by category, then the steps run in the terminal.

Only the Python standard library is used, so that it works on a bare console.
The work itself is done by steps.sh, one step at a time.
"""
import codecs
import curses
import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import tty
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
STEPS = str(REPO / "installer" / "steps.sh")
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
LOG = STATE / "linux-setup" / "install.log"
STAMP = time.strftime("%Y%m%d-%H%M%S")
BACKUP = Path.home() / ".linux-setup-backup" / STAMP

ANSI = re.compile(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|[@-Z\\-_])")
COUNT = re.compile(r"^\(\s*(\d+)/(\d+)\)")
PACKAGE = re.compile(r"^[a-z0-9@._+][a-z0-9@._+-]*$")

SMALL = (60, 16)            # columns, lines


# ---------------------------------------------------------------- choices

class Item:
    def __init__(self, name, on, info=""):
        self.name, self.on, self.info = name, on, info


class Category:
    def __init__(self, section, name, items, packages=True):
        self.section, self.name, self.items, self.packages = section, name, items, packages

    @property
    def chosen(self):
        return [i for i in self.items if i.on]

    def mark(self):
        n = len(self.chosen)
        return "[ ]" if n == 0 else "[x]" if n == len(self.items) else "[-]"

    def toggle(self):
        on = len(self.chosen) < len(self.items)
        for i in self.items:
            i.on = on


OPTIONS = {
    "Caelestia": (True, "Hyprland, the Caelestia shell, foot, fish, Thunar, sound, Bluetooth. Its own installer asks what you want."),
    "User configs": (True, "Copies config/ to your home folder. Files it replaces are backed up first."),
    "System files": (True, "Copies etc/portable/ to /etc: login screen, firewall, en_US locale, US keyboard."),
    "Services": (True, "Enables the login screen, network, Bluetooth, firewall (blocks incoming connections, SSH too) and more."),
    "Ask before each package": (False, "Shows AUR build files and pacman's questions, and waits for your answers."),
    "Preview only": (False, "Runs every step without changing anything, to see what would happen."),
}


def read_packages(section, filename, on):
    categories, current = [], None
    for line in (REPO / "packages" / filename).read_text().splitlines():
        line = line.split("#")[0].strip()
        if line.startswith("["):
            current = Category(section, line.strip("[]"), [])
            categories.append(current)
        elif line:
            current.items.append(Item(line, on))
    return categories


def load_choices():
    return [
        Category("SETUP", "What to do", [Item(n, on, info) for n, (on, info) in OPTIONS.items()], packages=False),
        *read_packages("CORE", "core.txt", True),
        *read_packages("GAMING", "gaming.txt", False),
        *read_packages("DEVELOPMENT", "dev.txt", False),
        *read_packages("EXTRAS", "extras.txt", False),
    ]


def pacman(*args):
    env = {**os.environ, "LC_ALL": "C"}
    return subprocess.run(["pacman", *args], capture_output=True, text=True, env=env).stdout


def load_details(categories):
    """Fill in descriptions from the package databases. Returns the installed packages."""
    items = [i for c in categories if c.packages for i in c.items]
    found, name = {}, None
    for line in pacman("-Si", *[i.name for i in items]).splitlines():
        key, _, value = line.partition(" : ")
        if key.strip() == "Name":
            name = value.strip()
        elif key.strip() == "Description":
            found.setdefault(name, value.strip())
    for i in items:
        i.info = found.get(i.name, "Not in your repos: comes from the AUR.")
    return set(pacman("-Qq").split())


# ---------------------------------------------------------------- drawing

class Screen:
    def __init__(self, win):
        self.win = win
        curses.raw()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.color = {}
        if curses.has_colors():
            curses.use_default_colors()
            for n, (name, c) in enumerate(dict(title=curses.COLOR_MAGENTA, ok=curses.COLOR_GREEN, bad=curses.COLOR_RED,
                                               warn=curses.COLOR_YELLOW, dim=curses.COLOR_CYAN).items(), 1):
                curses.init_pair(n, c, -1)
                self.color[name] = curses.color_pair(n)

    def style(self, name):
        return self.color.get(name, 0)

    def text(self, y, x, s, attr=0, width=None):
        h, w = self.win.getmaxyx()
        room = w - x - 1 if width is None else min(width, w - x - 1)
        if not 0 <= y < h or room <= 0:
            return
        s = "".join(ch if ch.isprintable() else " " for ch in s)
        if len(s) > room:
            s = s[:max(room - 1, 0)] + ("~" if room > 1 else "")
        try:
            self.win.addstr(y, x, s, attr)
        except curses.error:
            pass

    def line(self, y):
        self.text(y, 0, "-" * (self.win.getmaxyx()[1] - 1), self.style("dim"))

    def begin(self, title, right=""):
        """Clear the screen and draw the title. False when the window is too small."""
        self.win.erase()
        h, w = self.win.getmaxyx()
        if w < SMALL[0] or h < SMALL[1]:
            self.text(0, 0, f"Make the window at least {SMALL[0]}x{SMALL[1]}.")
            return False
        self.text(0, 1, title, self.style("title") | curses.A_BOLD)
        self.text(0, max(w - len(right) - 2, 0), right, self.style("dim"))
        self.line(1)
        return True

    def footer(self, *lines):
        h = self.win.getmaxyx()[0]
        for n, s in enumerate(lines):
            self.text(h - len(lines) + n, 1, s, self.style("dim"))

    def key(self, timeout=-1):
        self.win.timeout(timeout)
        return self.win.getch()


UP, DOWN = (curses.KEY_UP, ord("k")), (curses.KEY_DOWN, ord("j"))
ENTER, QUIT = (10, 13, curses.KEY_ENTER), (ord("q"), 3)     # 3 is Ctrl+C
ESC = 27


def scroll(position, height, total):
    return max(0, min(position - height // 2, total - height))


# ---------------------------------------------------------------- choosing

class Chooser:
    def __init__(self, screen, categories, installed):
        self.s, self.cats, self.installed = screen, categories, installed
        self.cat, self.item, self.right = 0, 0, False

    def rows(self):
        rows, section = [], None
        for n, c in enumerate(self.cats):
            if c.section != section:
                section = c.section
                rows.append((None, section))
            rows.append((n, c.name))
        return rows

    def draw(self):
        s = self.s
        count = sum(len(c.chosen) for c in self.cats if c.packages)
        if not s.begin("linux-setup", f"{count} packages chosen"):
            return
        h, w = s.win.getmaxyx()
        top, height, left = 2, h - 6, min(42, w // 2)
        rows = self.rows()
        at = next(i for i, r in enumerate(rows) if r[0] == self.cat)
        first = scroll(at, height, len(rows))
        for y, (n, name) in enumerate(rows[first:first + height], top):
            if n is None:
                s.text(y, 1, name, s.style("title") | curses.A_BOLD, left - 2)
                continue
            c = self.cats[n]
            attr = 0
            if n == self.cat:
                attr = curses.A_BOLD if self.right else curses.A_REVERSE
            total = f"{len(c.chosen)}/{len(c.items)}"
            s.text(y, 2, f"{c.mark()} {c.name}".ljust(left - 10)[:left - 10] + total.rjust(6), attr)
        c = self.cats[self.cat]
        first = scroll(self.item, height, len(c.items))
        for y, i in enumerate(c.items[first:first + height], top):
            n = first + y - top
            attr = curses.A_REVERSE if self.right and n == self.item else 0
            s.text(y, left + 1, f"[{'x' if i.on else ' '}] {i.name}", attr)
            if c.packages and i.name in self.installed:
                s.text(y, left + 6 + len(i.name), "installed", s.style("ok"))
        for y in range(top, top + height):
            s.text(y, left - 1, "|", s.style("dim"))
        s.line(h - 4)
        if self.right and c.items:
            s.text(h - 3, 1, c.items[self.item].info)
        elif c.packages:
            s.text(h - 3, 1, "Right arrow: choose single packages.")
        else:
            s.text(h - 3, 1, "Right arrow: choose what the installer does.")
        s.footer("arrows move   space tick   a tick all/none   + add a package", "enter continue   q quit")

    def run(self):
        """True to go on, False to quit."""
        while True:
            self.draw()
            k = self.s.key()
            c = self.cats[self.cat]
            if k in UP + DOWN:
                step = -1 if k in UP else 1
                if self.right:
                    self.item = (self.item + step) % len(c.items)
                else:
                    self.cat, self.item = (self.cat + step) % len(self.cats), 0
            elif k in (curses.KEY_RIGHT, ord("l")):
                self.right = True
            elif k in (curses.KEY_LEFT, ord("h"), ESC):
                self.right = False
            elif k == 9:
                self.right = not self.right
            elif k == ord(" "):
                if self.right:
                    c.items[self.item].on = not c.items[self.item].on
                elif c.packages:
                    c.toggle()
                else:
                    self.right = True       # these options do different things: tick them one by one
            elif k == ord("a") and c.packages:
                c.toggle()
            elif k == ord("+"):
                self.add()
            elif k in ENTER:
                return True
            elif k in QUIT:
                return False

    def add(self):
        name, note = "", ""
        while True:
            self.draw()
            h, w = self.s.win.getmaxyx()
            self.s.text(h - 3, 1, " " * (w - 3))
            self.s.text(h - 3, 1, f"Package name: {name}_   {note}", curses.A_BOLD)
            k = self.s.key()
            if k in ENTER and name:
                if not PACKAGE.match(name):
                    note = "(not a valid name)"
                    continue
                break
            if k in ENTER + (ESC, 3):
                return
            if k in (curses.KEY_BACKSPACE, 127, 8):
                name = name[:-1]
            elif 32 < k < 127:
                name += chr(k)
        for n, c in enumerate(self.cats):
            for m, i in enumerate(c.items):
                if c.packages and i.name == name:
                    i.on, self.cat, self.item, self.right = True, n, m, True
                    return
        if self.cats[-1].section != "YOURS":
            self.cats.append(Category("YOURS", "Added by you", []))
        self.cats[-1].items.append(Item(name, True))
        load_details([self.cats[-1]])
        self.cat, self.item, self.right = len(self.cats) - 1, len(self.cats[-1].items) - 1, True


# ---------------------------------------------------------------- steps

class Step:
    def __init__(self, title, *args, terminal=False):
        self.title, self.args, self.terminal = title, args, terminal
        self.state, self.part = "waiting", 0.0


def plan(categories):
    options = {i.name: i.on for i in categories[0].items}
    ask, preview = options["Ask before each package"], options["Preview only"]
    chosen = [c for c in categories if c.packages and c.chosen]
    names = {i.name for c in chosen for i in c.chosen}
    steps = []

    def add(title, *args, terminal=False):
        steps.append(Step(title, *args, terminal=terminal and not preview))

    if names or options["Caelestia"]:
        add("Update the system", "update", terminal=ask)
        gaming = any(c.section == "GAMING" for c in chosen)
        add("Basics and paru", "foundation", *(["gaming"] if gaming else []),
            *(["rustup"] if "rustup" in names else []), terminal=ask)
    for c in chosen:
        add(f"Packages: {c.name}", "install", *[i.name for i in c.chosen], terminal=ask)
    if options["Caelestia"]:
        done = (STATE / "caelestia" / "dots-state.json").exists()
        add("Caelestia: programs", "caelestia-deps", terminal=ask)
        add("Caelestia: its installer", "caelestia", terminal=not done)
    if options["User configs"]:
        add("Copy user configs", "configs")
    if "podman" in names:
        add("Set up Podman", "podman")
    if options["System files"]:
        add("Copy system files", "system")
    if options["Services"]:
        add("Enable services", "services")
    return steps, preview, ask


def review(screen, steps, preview, ask):
    first = 0
    while True:
        if screen.begin("Ready to start", "PREVIEW: nothing will change" if preview else ""):
            h, _ = screen.win.getmaxyx()
            height = h - 7
            first = max(0, min(first, len(steps) - height))
            for y, st in enumerate(steps[first:first + height], 2):
                extra = f"  ({len(st.args) - 1})" if st.args[0] == "install" else ""
                extra += "  asks questions" if st.terminal else ""
                screen.text(y, 2, f"{first + y - 1:2}. {st.title}{extra}")
            if not steps:
                screen.text(3, 2, "Nothing is chosen.")
            screen.line(h - 5)
            if not preview and not ask:
                screen.text(h - 4, 1, "AUR packages are built from scripts written by users. They are not shown to you", screen.style("warn"))
                screen.text(h - 3, 1, 'unless you tick "Ask before each package".', screen.style("warn"))
            screen.footer("enter start   arrows scroll   esc back   q quit")
        k = screen.key()
        if k in ENTER and steps:
            return "start"
        if k in (ESC, curses.KEY_LEFT):
            return "back"
        if k in QUIT:
            return "quit"
        first += (k in DOWN) - (k in UP)


# ---------------------------------------------------------------- running

SAVE, RESTORE = "\x1b7", "\x1b8"
CLEARS = re.compile(rb"\x1b\[[23]?J|\x1b\[[0-9;]*r|\x1bc|\x1b\[\?(?:1049|1047|47|6)[hl]")
# The start of an escape sequence or character whose rest has not arrived yet.
PARTIAL = re.compile(rb"(?:\x1b(?:\[[0-9;?<=> ]*|\][^\x07\x1b]*|[()])?|[\xc0-\xff][\x80-\xbf]{0,2})\Z")
WHOLE = re.compile(rb"(?:[\xc0-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2})\Z")
PROMPT = re.compile(r"(?i)(password|passphrase)[^\n]*:\s*\**\s*\Z")
CTRL_C, CTRL_Q = b"\x03", b"\x11"


def worker(commands, results):
    """Run the steps one after another. They share one terminal session, so sudo asks once."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    over = threading.Event()

    def keep_sudo():
        while not over.wait(50):
            subprocess.run(["sudo", "-n", "-v"], stdin=subprocess.DEVNULL, capture_output=True)

    for line in commands:
        request = json.loads(line)
        termios.tcflush(0, termios.TCIFLUSH)
        code = subprocess.call(request["command"], env={**os.environ, **request["env"]},
                               preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        if request["command"][0] == "sudo" and code == 0:
            threading.Thread(target=keep_sudo, daemon=True).start()
        termios.tcdrain(1)
        results.write(f"{code}\n")
        results.flush()
    over.set()


class Runner:
    """Shows the steps in the normal terminal, between a progress line and a password line.

    The steps run in a terminal of their own (a pty) that is as big as the space between the lines.
    What they print is passed on unchanged.
    """

    def __init__(self, steps, preview, ask):
        self.steps, self.preview, self.ask = steps, preview, ask
        self.warnings, self.stop, self.current = [], False, None
        self.started = time.time()
        self.tail, self.line, self.held = "", "", b""
        self.typed, self.question = 0, None
        self.resized = False
        LOG.parent.mkdir(parents=True, exist_ok=True)
        self.log = LOG.open("a", encoding="utf-8")
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    # ---- the screen

    def out(self, data):
        data = data.encode() if isinstance(data, str) else data
        while data:
            try:
                data = data[os.write(1, data):]
            except BlockingIOError:
                select.select([], [1], [])

    def measure(self):
        self.cols, self.rows = os.get_terminal_size(1)
        fcntl.ioctl(self.pty, termios.TIOCSWINSZ, struct.pack("HHHH", max(self.rows - 4, 1), self.cols, 0, 0))

    def bars(self):
        """Draw both lines without disturbing what the steps print."""
        w, blink = self.cols - 1, int(time.time() * 2) % 2
        spent = int(time.time() - self.started)
        finished = sum(s.state != "waiting" and s.state != "running" for s in self.steps)
        share = (finished + (self.current.part if self.current else 0)) / len(self.steps)
        key = "Ctrl+Q" if self.asking() else "q"
        hint = f"stopping after this step ({key}: go on)" if self.stop else f"{key}: stop after this step"
        filled = int(12 * share)
        left = (f" [{'#' * filled}{'.' * (12 - filled)}] {share:4.0%}  {min(finished + 1, len(self.steps))}/{len(self.steps)}"
                f"  {self.current.title if self.current else ''}")
        right = f"{spent // 60}:{spent % 60:02}  {hint} "
        top = left[:max(w - len(right) - 1, 0)].ljust(max(w - len(right), 0)) + right
        if self.question:
            low, look = f" {self.question}", "\x1b[1;33m"
        elif self.needs_password():
            low = f" PASSWORD NEEDED, type it and press Enter: {'*' * self.typed}{'_' if blink else ' '}"
            look = "\x1b[1;7;33m" if blink else "\x1b[1;33m"
        else:
            low, look = " Password: not needed now", "\x1b[2;37m"
        rule = "-" * w
        # ?6 makes positions count from the top of the middle part, which full-screen programs need.
        self.out(f"{SAVE}\x1b[?6l\x1b[3;{self.rows - 2}r\x1b[0m"
                 f"\x1b[1;1H\x1b[2K\x1b[1;35m{top[:w]}\x1b[0m\x1b[2;1H\x1b[2K\x1b[36m{rule}\x1b[0m"
                 f"\x1b[{self.rows - 1};1H\x1b[2K\x1b[36m{rule}\x1b[0m\x1b[{self.rows};1H\x1b[2K{look}{low[:w]}\x1b[0m"
                 f"\x1b[?6h{RESTORE}")

    def open_screen(self):
        self.out("\x1b[0m\x1b[2J")
        self.bars()
        self.out("\x1b[1;1H")

    def close_screen(self):
        self.out(f"\x1b[?6l\x1b[r\x1b[0m\x1b[?25h\x1b[1;1H\x1b[2K\x1b[2;1H\x1b[2K"
                 f"\x1b[{self.rows};1H\x1b[2K\x1b[{self.rows - 1};1H\x1b[2K")

    # ---- the steps

    def asking(self):
        return bool(self.current and (self.current.terminal or self.ask))

    def needs_password(self):
        flags = termios.tcgetattr(self.pty)[3]
        if flags & termios.ECHO:
            return False
        return bool(flags & termios.ICANON or PROMPT.search(self.tail))

    def record(self, data):
        """Write plain text to the log, and look for progress and notes in it."""
        text = ANSI.sub("", self.decoder.decode(data))
        self.tail = (self.tail + text)[-300:]
        *lines, self.line = (self.line + text).replace("\r\n", "\n").split("\n")
        self.line = self.line[-4000:]
        for line in lines:
            line = line.rstrip("\r").split("\r")[-1].rstrip()       # a progress line: keep its last state
            if not line:
                continue
            self.log.write(line + "\n")
            found = COUNT.match(line)
            if found and int(found[2]) and self.current:
                self.current.part = min(int(found[1]) / int(found[2]), 1)
            if line.startswith("NOTE: ") and line[6:] not in self.warnings:
                self.warnings.append(line[6:])
        self.log.flush()

    def pass_output(self):
        try:
            data = os.read(self.pty, 65536)
        except OSError:
            return False
        if not data:
            return False
        self.record(data)
        # Never draw the lines in the middle of an escape sequence or character.
        data, self.held = self.held + data, b""
        partial = PARTIAL.search(data)
        if partial and not WHOLE.search(data) and len(partial[0]) < 200:
            data, self.held = data[:partial.start()], partial[0]
        self.out(data)
        if CLEARS.search(data):
            self.bars()
        return True

    def pass_keys(self):
        keys = os.read(0, 1024)
        if self.needs_password():
            for b in keys:
                if b in (10, 13, 3, 21):
                    self.typed = 0
                elif b in (8, 127):
                    self.typed = max(self.typed - 1, 0)
                elif b >= 32 and not 0x80 <= b < 0xC0:
                    self.typed += 1
        elif keys == CTRL_Q or (not self.asking() and keys in (b"q", b"Q", CTRL_C)):
            self.stop = not self.stop
            self.bars()
            return
        os.write(self.pty, keys)
        self.bars()

    def execute(self, command, interactive=False):
        env = {"DRY": "1" if self.preview else "0", "BACKUP": str(BACKUP), "INTERACTIVE": "1" if interactive else "0",
               "SUDO_PROMPT": "[sudo] password for %p: "}
        self.typed, drawn = 0, 0.0
        self.commands.write(json.dumps({"command": command, "env": env}) + "\n")
        self.commands.flush()
        while True:
            ready = select.select([self.pty, 0, self.results], [], [], 0.25)[0]
            if self.resized:
                self.resized = False
                self.measure()
                self.bars()
                self.out(f"\x1b[{self.rows};1H")
            if self.pty in ready and not self.pass_output():
                return 1
            if 0 in ready:
                self.pass_keys()
            if self.results in ready and self.pty not in ready:
                answer = self.results.readline()
                return int(answer) if answer else 1
            if time.time() - drawn > 0.25:
                drawn = time.time()
                if not self.needs_password():
                    self.typed = 0
                self.bars()

    def choose(self, question, keys):
        self.question = question
        termios.tcflush(0, termios.TCIFLUSH)
        try:
            while True:
                if self.resized:
                    self.resized = False
                    self.measure()
                self.bars()
                if select.select([0], [], [], 0.5)[0]:
                    key = os.read(0, 1024).decode("utf-8", "replace").lower()
                    if key == "\x03" and "q" in keys:
                        return "q"
                    if key in keys:
                        return key
        finally:
            self.question = None

    def say(self, text):
        self.out(f"\r\n\x1b[1;35m==> {text}\x1b[0m\r\n")
        self.log.write(f"==> {text}\n")
        self.log.flush()

    def run_step(self, step):
        self.current, interactive = step, step.terminal or self.ask
        while True:
            step.state, step.part = "running", 0.0
            self.say(step.title)
            if self.execute(["bash", STEPS, *step.args], interactive) == 0:
                step.state = "done"
                return
            step.state, self.current = "failed", None
            key = self.choose(f"{step.title} failed.  r: retry  a: retry and ask me everything  s: skip  q: stop", "rasq")
            if key in "sq":
                self.stop = self.stop or key == "q"
                return
            self.current, interactive = step, interactive or key == "a"

    def run(self):
        """True when the steps ran, False when sudo was refused."""
        command_out, command_in = os.pipe()
        result_out, result_in = os.pipe()
        pid, self.pty = pty.fork()
        if pid == 0:
            try:
                os.close(command_in)
                os.close(result_out)
                worker(os.fdopen(command_out), os.fdopen(result_in, "w"))
            finally:
                os._exit(0)
        os.close(command_out)
        os.close(result_in)
        self.commands, self.results = os.fdopen(command_in, "w"), os.fdopen(result_out)
        self.log.write(f"##### {time.strftime('%F %T')}{' (preview)' if self.preview else ''}\n")
        before = termios.tcgetattr(0)
        signal.signal(signal.SIGWINCH, lambda *_: setattr(self, "resized", True))
        tty.setraw(0)
        try:
            self.measure()
            self.open_screen()
            if not self.preview:
                self.say("Administrator rights")
                if self.execute(["sudo", "-v"]) != 0:
                    return False
            for step in self.steps:
                if self.stop:
                    step.state = "skipped"
                else:
                    self.run_step(step)
                self.current = None
            return True
        finally:
            signal.signal(signal.SIGWINCH, signal.SIG_DFL)
            self.close_screen()
            termios.tcsetattr(0, termios.TCSAFLUSH, before)
            self.commands.close()

    def summary(self):
        failed = [s.title for s in self.steps if s.state == "failed"]
        skipped = [s.title for s in self.steps if s.state == "skipped"]
        print("\n" + ("The preview is finished. Nothing was changed." if self.preview else
                      "Stopped before the end." if skipped else
                      "Finished, with problems." if failed else "Everything is installed."))
        for title, group in (("Failed", failed), ("Not run", skipped), ("Please check", self.warnings)):
            if group:
                print(f"\n{title}:", *group, sep="\n  ")
        print()
        if BACKUP.exists():
            print(f"Replaced files: {BACKUP}")
        print(f"Full log: {LOG}")
        if not self.preview:
            print("\nRun the installer again to finish what is missing." if failed or skipped else
                  "\nRestart the computer to start the desktop.")
        return bool(failed or skipped)


def choose(win, state):
    """The full-screen part. Returns (steps, preview, ask), or None to quit."""
    screen = Screen(win)
    screen.begin("linux-setup")
    screen.text(3, 1, "Reading the package lists...")
    win.refresh()
    state.setdefault("categories", load_choices())
    categories = state["categories"]
    chooser = Chooser(screen, categories, load_details(categories))
    while chooser.run():
        steps, preview, ask = plan(categories)
        answer = review(screen, steps, preview, ask)
        if answer == "quit":
            return None
        if answer == "start":
            return steps, preview, ask
    return None


def main():
    os.environ.setdefault("ESCDELAY", "25")
    state = {}
    while True:
        chosen = curses.wrapper(choose, state)
        if not chosen:
            return 0
        runner = Runner(*chosen)
        if not runner.run():
            print("\nThe installer needs administrator rights. Nothing was changed.")
            return 1
        problems = runner.summary()
        if not runner.preview:
            return int(problems)
        input("\nPress Enter to go back to the choices.")


if __name__ == "__main__":
    sys.exit(main())
