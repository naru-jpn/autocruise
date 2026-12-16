"""An isolated in-memory device. Manual input and replay use the same hit regions."""

from functools import lru_cache
from textwrap import wrap
from threading import RLock
from time import monotonic, sleep

from autocruise.core.interaction import tap_position
from autocruise.core.models import DeviceInfo, Observation
from autocruise.devices.rein import ReinError

from .art import BLUE, BOOKS, INK, Canvas

DEVICE = DeviceInfo(
    serial="library",
    platform="demo",
    model="Library (demo)",
    kind="local",
    screen_width=390,
    screen_height=760,
    screen_scale=2,
)
APP = "demo.library"


def slug(i):
    return "book-" + BOOKS[i][0].lower().replace(" ", "-")


@lru_cache(maxsize=24)
def render(selected, saved, shelf, offset, confirm, loading, search, typing):
    c = Canvas()
    if selected is None:
        c.text(23, 43, "Reading list" if shelf else "Library", 34, bold=True)
        c.text(334, 45, "Browse" if shelf else "Saved", 16, BLUE, True, True)
        c.element("browse" if shelf else "reading-list", "Browse" if shelf else "Saved", 285, 20, 96, 48)
        books = list(saved) if shelf else list(range(len(BOOKS)))
        if not books:
            c.element("empty", "No saved books", 30, 304, 330, 54, "text")
            c.text(195, 331, "No saved books", 21, bold=True, center=True)
            c.text(195, 365, "Choose a book in Library to save it.", 16, center=True)
        if not shelf:
            c.box(23, 82, 344, 42, "#E9ECEC", 10)
            c.d.ellipse((76, 189, 102, 215), outline=INK, width=3)
            c.d.line((99, 212, 111, 224), fill=INK, width=3)
            c.text(66, 103, "Search titles" if not search else search, 16)
            c.element("search", "Search titles", 23, 82, 344, 42)
            if search or typing:
                books = [i for i in books if search.lower() in BOOKS[i][0].lower()]
                c.text(326, 103, "Clear", 14, BLUE, True, True)
                c.elements[-1].frame.width = 270
                c.element("clear", "Clear", 294, 82, 72, 42)
                if not books:
                    c.text(195, 315, "No matching titles", 20, bold=True, center=True)
        if typing:
            for n, i in enumerate(books):
                top = 145 + n * 55
                c.text(26, top + 24, BOOKS[i][0], 18, bold=True)
                c.text(212, top + 24, BOOKS[i][1], 15)
                c.element(slug(i), BOOKS[i][0], 20, top, 350, 50)
            for row, keys in enumerate(("qwertyuiop", "asdfghjkl", "zxcvbnm")):
                for col, letter in enumerate(keys):
                    x = 195 - 19 * len(keys) + 38 * col
                    y = 506 + row * 54
                    c.box(x, y, 35, 46, "#E4E9EF", 6)
                    c.text(x + 17, y + 23, letter.upper(), 16, center=True)
                    c.element("key-" + letter, letter.upper(), x, y, 35, 46)
            for index, (key, title) in enumerate(
                (("delete", "Delete"), ("space", "Space"), ("done", "Done"))
            ):
                x = 7 + 126 * index
                c.box(x, 677, 120, 48, "#DCE5F3", 7)
                c.text(x + 60, 701, title, 16, BLUE, True, True)
                c.element(key, title, x, 677, 120, 48)
            return c.jpeg(), c.elements
        for n, i in enumerate(books[offset : offset + 4]):
            x, y = 23 + 181 * (n % 2), (92 if shelf else 148) + 282 * (n // 2)
            title, author, _ = BOOKS[i]
            c.jacket(i, x, y, 163)
            c.text(x, y + 241, title, 17, bold=True)
            c.text(x, y + 262, author, 14, "#526170")
            c.element(slug(i), title, x, y, 163, 270)
        if len(books) > 4:
            c.text(195, 730, "Previous books" if offset else "More books", 15, BLUE, True, True)
            c.element("page", "Previous books" if offset else "More books", 62, 710, 266, 42)
    elif confirm:
        c.jacket(selected, 121, 98, 148)
        c.text(195, 353, "Remove " + BOOKS[selected][0] + "?", 24, bold=True, center=True)
        c.text(195, 392, "It will stay in the library.", 16, center=True)
        c.button("confirm-remove", "Remove from reading list", 463)
        c.button("cancel", "Cancel", 530, False)
    else:
        title, author, description = BOOKS[selected]
        c.text(24, 39, "‹  Reading list" if shelf else "‹  Library", 18, BLUE, True)
        c.element("back", "Back", 12, 9, 165, 59)
        c.jacket(selected, 85, 80, 220)
        c.text(195, 423, title, 31, bold=True, center=True)
        c.text(195, 459, author, 18, "#526170", center=True)
        c.element("title", title, 23, 397, 344, 49, "text")
        for j, line in enumerate(wrap(description, 37)):
            c.text(195, 511 + 24 * j, line, 16, center=True)
        if loading:
            c.text(195, 671, "Saving…", 17, center=True)
        elif selected in saved:
            c.text(195, 613, "Saved to reading list", 16, BLUE, True, True)
            c.element("saved", "Saved to reading list", 64, 591, 262, 44, "text")
            c.button("remove", "Remove from list", 650, False)
        else:
            c.button("save-book", "Save to reading list", 650)
    return c.jpeg(), c.elements


class Library:
    def __init__(self):
        self.lock = RLock()
        self.reset()

    def reset(self):
        with self.lock:
            self.selected = None
            self.saved = []
            self.shelf = self.confirm = False
            self.offset = 0
            self.loading = 0
            self.typing = False
            self.search = ""

    def list_devices(self):
        return [DEVICE]

    def resolve_device(self, serial=None):
        if serial and serial != DEVICE.serial:
            raise ReinError("Select Library in this demo.", code="not_found")
        return DEVICE

    def screen(self):
        if self.loading and monotonic() >= self.loading:
            self.saved.append(self.selected)
            self.loading = 0
        return render(
            self.selected,
            tuple(self.saved),
            self.shelf,
            self.offset,
            self.confirm,
            bool(self.loading),
            self.search,
            self.typing,
        )

    def observe(self, device, step, **kwargs):
        with self.lock:
            image, elements = self.screen()
            return Observation(
                step=step,
                elements=elements,
                screenshot_bytes=image,
                platform="demo",
                current_app=APP,
                screen_width=390,
                screen_height=760,
                fresh=True,
            )

    observe_for_review = observe

    def send_gesture(self, serial, start, end, duration):
        self.resolve_device(serial)
        with self.lock:
            _, elements = self.screen()
            if self.loading:
                return
            if end:
                if any(el.id == "page" for el in elements) and abs(end[1] - start[1]) > 30:
                    self.offset = 2 if end[1] < start[1] else 0
                return
            x, y = start
            for el in elements:
                f = el.frame
                if el.role == "tap" and f.x <= x < f.x + f.width and f.y <= y < f.y + f.height:
                    self.choose(el.id)
                    return

    def choose(self, key):
        if key.startswith("key-") or key == "space":
            self.search = (self.search + (" " if key == "space" else key[-1]))[:18]
        elif key == "delete":
            self.search = self.search[:-1]
        elif key == "done":
            self.typing = False
        elif key in ("browse", "reading-list"):
            self.typing = False
            self.shelf = key == "reading-list"
            self.offset = 0
            self.search = ""
        elif key == "page":
            self.offset = 0 if self.offset else 2
        elif key == "back":
            self.selected = None
        elif key == "cancel":
            self.confirm = False
        elif key == "save-book":
            self.loading = monotonic() + 0.32
        elif key == "remove":
            self.confirm = True
        elif key == "confirm-remove":
            self.saved.remove(self.selected)
            if len(self.saved) <= 4:
                self.offset = 0
            self.confirm = False
        elif key == "clear":
            self.search = ""
        elif key == "search":
            self.typing = True
            self.offset = 0
        elif key.startswith("book-"):
            self.typing = False
            self.selected = next(i for i in range(len(BOOKS)) if slug(i) == key)

    def activate_app(self, serial, app):
        if app != APP:
            raise ValueError("Only Library is available in the demo.")

    def relaunch_app(self, serial, app):
        self.activate_app(serial, app)
        self.reset()

    def act(self, device, action, elements):
        sleep(0.17)
        with self.lock:
            if action.kind == "tap":
                el = elements[action.target]
                point = tap_position(el, action.at, 390, 760) if action.at else el.frame.center
                self.send_gesture(device.serial, point, None, 0)
            elif action.kind == "tap_xy":
                self.send_gesture(device.serial, (action.x, action.y), None, 0)
            elif action.kind == "back":
                if not self.loading:
                    self.choose("done" if self.typing else "cancel" if self.confirm else "back")
            elif action.kind == "swipe":
                g = action.swipe
                self.send_gesture(
                    device.serial,
                    (390 * g.start.x, 760 * g.start.y),
                    (390 * g.end.x, 760 * g.end.y),
                    g.duration_ms,
                )
            elif action.kind in ("scroll_up", "scroll_down"):
                self.send_gesture(
                    device.serial, (195, 380), (195, 180 if action.kind == "scroll_down" else 600), 300
                )
            elif action.kind == "type" and self.selected is None and not self.shelf:
                self.search = (action.text or "")[:18]
                self.typing = False
                self.offset = 0
            else:
                raise ReinError("Unsupported Library action", code="unsupported")
