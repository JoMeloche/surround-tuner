"""Feeds live levels to a page while it is on screen."""

from __future__ import annotations

from typing import Callable

from gi.repository import GLib, Gtk

from ...engine.meters import Ballistics

FRAME_S = 1 / 30


class LevelFeed:
    """Listens to the given taps while ``widget`` is mapped and its window can
    be seen, and calls ``on_frame(moved, dt)`` about 30 times a second.

    ``self[tap]`` holds the moving levels of a tap.
    """

    def __init__(self, ctl, widget: Gtk.Widget, taps: tuple[str, ...],
                 on_frame: Callable[[bool, float], None]) -> None:
        self.ctl = ctl
        self.widget = widget
        self.taps = taps
        self.on_frame = on_frame
        self._levels: dict[str, Ballistics] = {}
        self._cursor: dict[str, tuple[object, int]] = {}
        self._running = False
        self._tick_id = 0
        self._last = 0
        self._window: Gtk.Window | None = None
        self._window_handler = 0
        self._reset()
        widget.connect("map", self._mapped)
        widget.connect("unmap", self._unmapped)

    def __getitem__(self, tap: str) -> Ballistics:
        return self._levels[tap]

    @property
    def failed(self) -> bool:
        taps = [self.ctl.levels.tap(t, self.ctl.profile) for t in self.taps]
        return any(t is not None and t.failed for t in taps)

    def _reset(self) -> None:
        self._levels = {t: Ballistics() for t in self.taps}
        self._cursor = {}

    # ---- running only while visible ----------------------------------------

    def _mapped(self, _w) -> None:
        root = self.widget.get_root()
        if isinstance(root, Gtk.Window):
            self._window = root
            # "suspended" is set when the window is minimised or fully covered.
            self._window_handler = root.connect("notify::suspended", lambda *_: self._update())
        self._update()

    def _unmapped(self, _w) -> None:
        if self._window is not None:
            self._window.disconnect(self._window_handler)
            self._window = None
        self._update()

    def _update(self) -> None:
        want = self.widget.get_mapped() and not (self._window and self._window.is_suspended())
        if want == self._running:
            return
        self._running = want
        if want:
            self._reset()
            for t in self.taps:
                self.ctl.levels.acquire(t, self.ctl.profile)
            self._last = GLib.get_monotonic_time()
            self._tick_id = self.widget.add_tick_callback(self._tick)
        else:
            self.widget.remove_tick_callback(self._tick_id)
            for t in self.taps:
                self.ctl.levels.release(t)

    def _tick(self, _w, _clock) -> bool:
        now = GLib.get_monotonic_time()
        dt = (now - self._last) / 1e6
        if dt < FRAME_S * 0.9:
            return GLib.SOURCE_CONTINUE
        self._last = now
        moved = False
        for name in self.taps:
            tap = self.ctl.levels.tap(name, self.ctl.profile)
            seen, seq = self._cursor.get(name, (None, 0))
            if tap is not seen:  # first frame, or the channel count changed
                self._levels[name] = Ballistics()
                seq, moved = 0, True
            seq, peaks = tap.since(seq)
            self._cursor[name] = (tap, seq)
            moved |= self._levels[name].update(peaks, dt)
        self.on_frame(moved, dt)
        return GLib.SOURCE_CONTINUE
