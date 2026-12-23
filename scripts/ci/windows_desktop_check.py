"""Real Windows desktop check of the Python CLI's live parts: SendInput into a real window, the
Esc stop key (the user's, never the agent's), the window in front and the confirmation box."""

import asyncio
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WINDOW = """
import sys, tkinter as tk
r = tk.Tk(); r.title("Freefall check"); r.geometry("600x200+100+100"); r.attributes("-topmost", True)
v = tk.StringVar(); e = tk.Entry(r, textvariable=v, font=("Arial", 16)); e.pack(fill="x", pady=20)
v.trace_add("write", lambda *_: open(sys.argv[1], "w", encoding="utf-8").write(v.get()))
r.mainloop()
"""


def main() -> int:
    from freefall import front_window
    from freefall.act.events import OSEvent
    from freefall.act.interrupt import UserInputMonitor
    from freefall.act.windows import WindowsBackend
    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict, terminal_confirm
    from freefall.safety.killswitch import KillSwitch

    failures = []

    def check(name, ok, detail=""):
        print(f"{'ok  ' if ok else 'FAIL'} {name} {detail}", flush=True)
        if not ok:
            failures.append(name)

    typed = Path(tempfile.mkdtemp()) / "typed.txt"
    window = subprocess.Popen([sys.executable, "-c", WINDOW, str(typed)])
    kill = KillSwitch(1.5, 3)
    monitor = UserInputMonitor(kill).start()
    check("input monitor starts", monitor.error is None, str(monitor.error))
    try:
        time.sleep(4)
        backend = WindowsBackend()
        for kind in ("mouse_move", "mouse_down", "mouse_up"):
            backend.post(OSEvent(kind, x=300, y=165))
        time.sleep(0.5)
        front = front_window.active_window() or {}
        check("front window", front.get("title") == "Freefall check" and "python" in front.get("class", ""), str(front))
        text = "A\u00e7\u00e3o n\u00ba 1: S\u00e3o Jo\u00e3o, R$ 5,00"
        backend.post(OSEvent("unicode", text=text))
        time.sleep(1)
        got = typed.read_text(encoding="utf-8") if typed.exists() else ""
        check("accented text", got == text, repr(got))
        for _ in range(4):
            backend.post(OSEvent("key_down", key="escape"))
            backend.post(OSEvent("key_up", key="escape"))
        time.sleep(0.5)
        check("the agent's Esc does not stop it", not kill.stopped)

        os.environ["FREEFALL_CONFIRM"] = "desktop"
        keybd = ctypes.windll.user32.keybd_event  # untagged, like a person's key

        async def answer(*keys):
            task = asyncio.create_task(terminal_confirm(parse_line("press return"), Verdict("confirm", "risk 0.90 >= 0.6")))
            await asyncio.sleep(1.5)
            for k in keys:
                keybd(k, 0, 0, 0)
                keybd(k, 0, 2, 0)
                await asyncio.sleep(0.2)
            return await asyncio.wait_for(task, 10)

        check("Enter on the box is No", asyncio.run(answer(0x0D)) is False)
        check("moving to Yes is a yes", asyncio.run(answer(0x25, 0x0D)) is True)
        time.sleep(0.5)
        front = front_window.active_window() or {}
        check("focus goes back after a yes", front.get("title") == "Freefall check", str(front))
        start = time.monotonic()
        check("no answer is a no", front_window.message_box_yes("t", "t", 1500) is False, f"{time.monotonic() - start:.1f}s")
        for _ in range(3):
            keybd(0x1B, 0, 0, 0)
            keybd(0x1B, 0, 2, 0)
            time.sleep(0.1)
        time.sleep(0.5)
        check("the user's Esc x3 stops it", kill.stopped, str(kill.reason))
    finally:
        monitor.stop()
        window.kill()
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
