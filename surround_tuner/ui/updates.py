"""In-app updates: the updater's state, its dialog and the sidebar card."""

from __future__ import annotations

import re
import shutil
import threading
from typing import Callable

from gi.repository import Adw, GLib, Gtk, Pango

from .. import __version__, changelog, updates
from ..changelog import Notes

RECHECK_SECONDS = 12 * 60 * 60

IDLE = "idle"
CHECKING = "checking"
CURRENT = "current"
AVAILABLE = "available"
DOWNLOADING = "downloading"
INSTALLING = "installing"
READY = "ready"
ERROR = "error"

BUSY = (CHECKING, DOWNLOADING, INSTALLING)


class Updater:
    """Does the work on a thread and tells the UI when its state changes.

    It lives as long as the window, so an update carries on when the dialog
    is closed.
    """

    def __init__(self) -> None:
        self.settings = updates.Settings()
        self.where = updates.installation()
        updates.clear_downloads()  # left over if the app was closed mid-download
        self.state = IDLE
        self.update: updates.Update | None = None
        self.error = ""
        self.done = 0
        self.total = 0
        self._installing = False
        self._cancel = threading.Event()
        # Held to decide whether cancelling or installing came first.
        self._lock = threading.Lock()
        self._listeners: list[Callable[[], None]] = []

    def listen(self, cb: Callable[[], None]) -> None:
        self._listeners.append(cb)

    def unlisten(self, cb: Callable[[], None]) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    def _set(self, state: str) -> None:
        self.state = state
        for cb in list(self._listeners):
            cb()

    @property
    def can_install(self) -> bool:
        return bool(self.update and self.update.bundle and self.where.can_update)

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0

    # ---- checking ---------------------------------------------------------

    def start_auto_check(self) -> None:
        GLib.timeout_add_seconds(2, self._auto_check, False)
        GLib.timeout_add_seconds(RECHECK_SECONDS, self._auto_check, True)

    def _auto_check(self, again: bool) -> bool:
        if self.settings.auto_check and self.state in (IDLE, CURRENT):
            self.check(quiet=True)
        return GLib.SOURCE_CONTINUE if again else GLib.SOURCE_REMOVE

    def check(self, quiet: bool = False) -> None:
        """Look for a new version. A quiet check never reports a failure."""
        if self.state in BUSY or self.state == READY:
            return
        self._set(CHECKING)

        def finish(found, error: str) -> None:
            self.error = error
            if error:
                self._set(IDLE if quiet else ERROR)
                return
            self.update = found
            self._set(AVAILABLE if found else CURRENT)

        def work() -> None:
            found, error = None, ""
            try:
                found = updates.check()
            except updates.UpdateError as exc:
                error = str(exc)
            except Exception as exc:  # report, never leave the dialog spinning
                error = f"Could not check for updates: {exc}"
            _on_main(finish, found, error)

        threading.Thread(target=work, daemon=True).start()

    # ---- installing -------------------------------------------------------

    def install(self) -> None:
        if self.state in BUSY or self.state == READY or not self.can_install:
            return
        bundle = self.update.bundle
        self._cancel = cancel = threading.Event()
        self._installing = False
        self.done, self.total = 0, bundle.size
        self._set(DOWNLOADING)

        shown = -1

        def progress(done: int, total: int) -> None:
            nonlocal shown
            percent = done * 100 // total if total else 0
            if percent != shown:
                shown = percent
                _on_main(moved, done)

        def moved(done: int) -> None:
            if not cancel.is_set() and self.state == DOWNLOADING:
                self.done = done
                self._set(DOWNLOADING)

        def finish(state: str, error: str = "") -> None:
            if not cancel.is_set():
                self.error = error
                self._set(state)

        def work() -> None:
            try:
                path = updates.download(bundle, progress, cancel)
                with self._lock:
                    if cancel.is_set():
                        shutil.rmtree(path.parent, ignore_errors=True)
                        return
                    self._installing = True
                _on_main(finish, INSTALLING)
                updates.install(path, self.where)
                _on_main(finish, READY)
            except updates.Cancelled:
                pass  # cancel() already updated the state
            except updates.UpdateError as exc:
                _on_main(finish, ERROR, str(exc))
            except Exception as exc:
                _on_main(finish, ERROR, f"The update failed: {exc}")

        threading.Thread(target=work, daemon=True).start()

    def cancel(self) -> None:
        with self._lock:
            if self.state != DOWNLOADING or self._installing:
                return
            self._cancel.set()
        self._set(AVAILABLE)

    def retry(self) -> None:
        if self.can_install:
            self.install()
        else:
            self.check()


def _on_main(fn: Callable, *args) -> None:
    GLib.idle_add(lambda: (fn(*args), GLib.SOURCE_REMOVE)[1])


def _mb(size: int) -> str:
    return f"{size / 1e6:.0f} MB" if size >= 1e7 else f"{size / 1e6:.1f} MB"


# ---- release notes -------------------------------------------------------------


def notes_view(notes: list[Notes] | tuple[Notes, ...], headings: bool = True) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    for i, entry in enumerate(notes):
        if headings:
            title = Gtk.Box(spacing=8, margin_top=16 if i else 0)
            name = Gtk.Label(label=f"Version {entry.version}", xalign=0)
            name.add_css_class("title-4")
            title.append(name)
            if entry.date:
                date = Gtk.Label(label=_nice_date(entry.date), xalign=0, valign=Gtk.Align.BASELINE)
                date.add_css_class("dim-label")
                title.append(date)
            box.append(title)
        parsed = changelog.blocks(entry.body)
        if not parsed:
            parsed = [changelog.Block("text", "No notes were written for this version.")]
        for block in parsed:
            box.append(_block_widget(block))
    return box


def _block_widget(block: changelog.Block) -> Gtk.Widget:
    label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, hexpand=True)
    markup = changelog.to_markup(block.text)
    try:
        Pango.parse_markup(_without_links(markup), -1, "\0")
        label.set_markup(markup)
    except GLib.Error:
        label.set_text(block.text)
    if block.kind == "heading":
        label.add_css_class("heading")
        label.set_margin_top(6)
        return label
    if block.kind == "bullet":
        row = Gtk.Box(spacing=8)
        dot = Gtk.Label(label="•", valign=Gtk.Align.START)
        dot.add_css_class("accent")
        row.append(dot)
        row.append(label)
        return row
    return label


def _without_links(markup: str) -> str:
    # <a> is GtkLabel's own addition, which Pango's parser doesn't know.
    return re.sub(r"</?a\b[^>]*>", "", markup)


def _nice_date(iso: str) -> str:
    date = GLib.Date()
    date.set_parse(iso)
    if not date.valid():
        return iso
    moment = GLib.DateTime.new_local(date.get_year(), int(date.get_month()), date.get_day(), 0, 0, 0)
    return moment.format("%-d %B %Y") if moment else iso


class WhatsNewDialog(Adw.Dialog):
    """The notes that shipped with this copy; works offline."""

    def __init__(self, since: str = "") -> None:
        super().__init__(title="What’s new", content_width=520, content_height=560)
        notes = changelog.load()
        if since:
            notes = [n for n in notes if changelog.is_newer(n.version, since)] or notes[:1]
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        content = notes_view(notes)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(24 if side != "top" else 12)
        scroller = Gtk.ScrolledWindow(child=content, hscrollbar_policy=Gtk.PolicyType.NEVER, focusable=True)
        view.set_content(scroller)
        self.set_child(view)
        # Otherwise the first link gets the focus, and the notes open scrolled down to it.
        self.set_focus(scroller)


# ---- the update dialog -----------------------------------------------------------


class UpdateDialog(Adw.Dialog):
    def __init__(self, updater: Updater, restart: Callable[[], None]) -> None:
        super().__init__(title="Updates", content_width=520, content_height=580)
        self.updater = updater
        self._shown_update: updates.Update | None = None

        # ---- a page for "nothing to install" states --------------------------
        self.status = Adw.StatusPage(vexpand=True)
        self.spinner = Gtk.Spinner(width_request=36, height_request=36, halign=Gtk.Align.CENTER)
        self.status_button = Gtk.Button(halign=Gtk.Align.CENTER)
        self.status_button.add_css_class("pill")
        self.status_button.connect("clicked", lambda _b: self.updater.retry())
        status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        status_box.append(self.spinner)
        status_box.append(self.status_button)
        self.status.set_child(status_box)

        # ---- the new version: header, notes, actions -------------------------
        header = Gtk.Box(spacing=16)
        header.add_css_class("update-hero")
        icon = Gtk.Image.new_from_icon_name("st-update-symbolic")
        icon.set_pixel_size(40)
        header.append(icon)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER)
        self.title = Gtk.Label(xalign=0, wrap=True)
        self.title.add_css_class("update-title")
        self.subtitle = Gtk.Label(xalign=0, wrap=True)
        self.subtitle.add_css_class("hero-status")
        titles.append(self.title)
        titles.append(self.subtitle)
        header.append(titles)

        self.notes = Adw.Bin(margin_top=20, margin_bottom=12)
        scrolled_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                               margin_top=6, margin_bottom=12, margin_start=24, margin_end=24)
        scrolled_box.append(header)
        scrolled_box.append(self.notes)
        scroller = Gtk.ScrolledWindow(child=scrolled_box, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)

        self.message = Gtk.Label(wrap=True, xalign=0.5, justify=Gtk.Justification.CENTER)
        self.progress = Gtk.ProgressBar()
        self.primary = Gtk.Button(halign=Gtk.Align.CENTER)
        self.primary.add_css_class("pill")
        self.primary.connect("clicked", lambda _b: self._primary_action())
        self.secondary = Gtk.Button(halign=Gtk.Align.CENTER)
        self.secondary.add_css_class("pill")
        self.secondary.connect("clicked", lambda _b: self._secondary_action())
        self._primary_action: Callable[[], None] = lambda: None
        self._secondary_action: Callable[[], None] = lambda: None
        self._restart = restart
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        buttons.append(self.secondary)
        buttons.append(self.primary)
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                          margin_top=12, margin_bottom=18, margin_start=24, margin_end=24)
        actions.append(self.message)
        actions.append(self.progress)
        actions.append(buttons)

        details = Adw.ToolbarView(bottom_bar_style=Adw.ToolbarStyle.RAISED)
        details.set_content(scroller)
        details.add_bottom_bar(actions)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self.status, "status")
        self.stack.add_named(details, "details")

        # ---- frame -----------------------------------------------------------
        self.auto = Adw.SwitchRow(title="Check automatically", subtitle="When the app opens, and twice a day")
        self.auto.set_active(updater.settings.auto_check)
        self.auto.connect("notify::active", self._auto_changed)
        self.auto_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE,
                                     margin_top=6, margin_bottom=24, margin_start=24, margin_end=24)
        self.auto_list.add_css_class("boxed-list")
        self.auto_list.append(self.auto)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(self.stack)
        page.append(self.auto_list)

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(page)
        self.set_child(view)

        updater.listen(self._sync)
        self.connect("closed", lambda _d: updater.unlisten(self._sync))
        self._sync()
        # Start on the main button rather than on a link in the notes.
        self.set_focus(self.primary if self.stack.get_visible_child_name() == "details" else self.status_button)

    def _auto_changed(self, row, _p) -> None:
        self.updater.settings.auto_check = row.get_active()
        self.updater.settings.save()

    def _sync(self) -> None:
        u = self.updater
        has_details = u.update is not None and u.state not in (CHECKING, CURRENT, IDLE)
        self.stack.set_visible_child_name("details" if has_details else "status")
        self.auto_list.set_visible(not has_details)
        if has_details:
            self._sync_details()
        else:
            self._sync_status()

    def _sync_status(self) -> None:
        u = self.updater
        checking = u.state == CHECKING
        self.spinner.set_visible(checking)
        self.spinner.set_spinning(checking)
        self.status_button.set_visible(not checking)
        if checking:
            self._status_page(None, "Checking for updates…", "")
        elif u.state == ERROR:
            self._status_page("network-error-symbolic", "Couldn’t check for updates", u.error)
            self.status_button.set_label("Try again")
        elif u.state == CURRENT:
            self._status_page("st-check-symbolic", "You’re up to date",
                              f"Surround Tuner {__version__} is the newest version.")
            self.status_button.set_label("Check again")
        else:
            self._status_page("st-update-symbolic", "Updates", f"You have Surround Tuner {__version__}.")
            self.status_button.set_label("Check now")

    def _status_page(self, icon: str | None, title: str, text: str) -> None:
        self.status.set_icon_name(icon)
        self.status.set_title(title)
        self.status.set_description(GLib.markup_escape_text(text))

    def _sync_details(self) -> None:
        u = self.updater
        update = u.update
        if update is not self._shown_update:
            self._shown_update = update
            self.notes.set_child(notes_view(update.notes, headings=len(update.notes) > 1))

        self.title.set_label(f"Surround Tuner {update.version}")
        size = f" · {_mb(update.bundle.size)} download" if u.can_install and update.bundle.size else ""
        self.subtitle.set_label(f"Installed: {__version__}{'' if u.state == READY else size}")

        self.progress.set_visible(u.state in (DOWNLOADING, INSTALLING))
        self.message.remove_css_class("error")
        self.message.remove_css_class("numeric")

        if u.state == AVAILABLE and u.can_install:
            self._actions("Your sound keeps playing while it installs.",
                          ("Later", self._close), ("Update", u.install))
        elif u.state == AVAILABLE:
            reason = ("There’s no ready-made build for this PC in this version."
                      if u.where.can_update else
                      "This copy runs from its source folder. Update it with “git pull”.")
            self._actions(reason, ("Later", self._close), ("Open download page", self._open_page))
        elif u.state == DOWNLOADING:
            self.progress.set_fraction(u.fraction)
            self.message.add_css_class("numeric")
            self._actions(f"Downloading… {_mb(u.done)} of {_mb(u.total)}", ("Cancel", u.cancel), None)
        elif u.state == INSTALLING:
            self._actions("Installing… You can keep using the app.", None, None)
            GLib.timeout_add(120, self._pulse)
        elif u.state == READY:
            self._actions("Installed. Reopen the app to start using it.",
                          ("Later", self._close), ("Restart now", self._restart))
        elif u.state == ERROR:
            self.message.add_css_class("error")
            self._actions(u.error, ("Open download page", self._open_page), ("Try again", u.retry))

    def _actions(self, message: str, secondary, primary) -> None:
        self.message.set_label(message)
        for button, spec in ((self.secondary, secondary), (self.primary, primary)):
            button.set_visible(spec is not None)
            if spec:
                button.set_label(spec[0])
        if secondary:
            self._secondary_action = secondary[1]
        if primary:
            self._primary_action = primary[1]
            self.primary.add_css_class("suggested-action")

    def _pulse(self) -> bool:
        if self.updater.state != INSTALLING or self.get_root() is None:
            return GLib.SOURCE_REMOVE
        self.progress.pulse()
        return GLib.SOURCE_CONTINUE

    def _close(self) -> None:
        self.close()

    def _open_page(self) -> None:
        Gtk.UriLauncher.new(self.updater.update.page).launch(self.get_root(), None, None)


# ---- the sidebar card --------------------------------------------------------------


class UpdateCard(Gtk.Revealer):
    """Sits at the bottom of the sidebar while there is an update to act on."""

    def __init__(self, updater: Updater, on_click: Callable[[], None]) -> None:
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        self.updater = updater
        row = Gtk.Box(spacing=12)
        row.append(Gtk.Image.new_from_icon_name("st-update-symbolic"))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        self.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.title.add_css_class("heading")
        self.subtitle = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.subtitle.add_css_class("caption")
        self.subtitle.add_css_class("numeric")
        self.bar = Gtk.ProgressBar(margin_top=4)
        text.append(self.title)
        text.append(self.subtitle)
        text.append(self.bar)
        row.append(text)
        button = Gtk.Button(child=row, margin_top=6, margin_bottom=12, margin_start=12, margin_end=12)
        button.add_css_class("update-card")
        button.connect("clicked", lambda _b: on_click())
        self.set_child(button)
        updater.listen(self._sync)
        self._sync()

    def _sync(self) -> None:
        u = self.updater
        if u.update is None or u.state in (IDLE, CURRENT):
            self.set_reveal_child(False)
            return
        if u.state == CHECKING:
            return
        title, subtitle = {
            AVAILABLE: ("Update available", f"Version {u.update.version}"),
            DOWNLOADING: ("Downloading update", f"{u.fraction:.0%}"),
            INSTALLING: ("Installing update", f"Version {u.update.version}"),
            READY: ("Update installed", "Restart to finish"),
            ERROR: ("Update didn’t finish", "Click for details"),
        }[u.state]
        self.title.set_label(title)
        self.subtitle.set_label(subtitle)
        self.bar.set_visible(u.state == DOWNLOADING)
        self.bar.set_fraction(u.fraction)
        self.set_reveal_child(True)
