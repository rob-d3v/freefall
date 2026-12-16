"""The focused accessibility element of one process, through AT-SPI.

Runs as a script under the system Python (it needs PyGObject with Atspi,
which the venv usually lacks):  python3 atspi_focus.py PID
Prints one JSON object (role in macOS AX terms, title, ancestor, dialog,
secure) or {} when nothing is focused or the app is not accessible. Reads
names only: the text of a password field is never read.
"""

import json
import sys
import time

ROLES = {
    "entry": "AXTextField",
    "text": "AXTextArea",
    "password text": "AXSecureTextField",
    "push button": "AXButton",
    "toggle button": "AXButton",
    "button": "AXButton",
    "check box": "AXCheckBox",
    "radio button": "AXRadioButton",
    "combo box": "AXComboBox",
    "menu item": "AXMenuItem",
    "link": "AXLink",
    "page tab": "AXTab",
    "list item": "AXCell",
    "table cell": "AXCell",
    "terminal": "AXTextArea",
    "document web": "AXWebArea",
}
MAX_NODES = 4000
DEADLINE_S = 1.2


def main(pid):
    import gi

    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    start = time.monotonic()
    desktop = Atspi.get_desktop(0)
    app = None
    for i in range(desktop.get_child_count()):
        a = desktop.get_child_at_index(i)
        try:
            if a is not None and a.get_process_id() == pid:
                app = a
                break
        except Exception:
            continue
    if app is None:
        return {}
    seen = 0
    stack = [(app, [])]
    while stack and seen < MAX_NODES and time.monotonic() - start < DEADLINE_S:
        node, parents = stack.pop()
        seen += 1
        try:
            states = node.get_state_set()
            if states.contains(Atspi.StateType.FOCUSED) and node is not app:
                role = node.get_role_name() or ""
                name = node.get_name() or ""
                ancestor = next((p for p in reversed(parents) if p[1]), ("", ""))[1]
                dialog = next((p[1] for p in reversed(parents) if p[0] in ("dialog", "alert", "file chooser")), "")
                ax = ROLES.get(role, role)
                return {
                    "role": ax,
                    "subrole": "secure" if role == "password text" else "",
                    "title": name[:200],
                    "ancestor": ancestor[:200],
                    "dialog": dialog[:200],
                }
            if not states.contains(Atspi.StateType.SHOWING) and node is not app and parents:
                continue
            n = node.get_child_count()
            here = parents + [(node.get_role_name() or "", node.get_name() or "")]
            for i in range(min(n, 400)):
                child = node.get_child_at_index(i)
                if child is not None:
                    stack.append((child, here))
        except Exception:
            continue
    return {}


if __name__ == "__main__":
    try:
        print(json.dumps(main(int(sys.argv[1]))))
    except Exception:
        print("{}")
