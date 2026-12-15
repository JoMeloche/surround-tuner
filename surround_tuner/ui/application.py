from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import __version__, paths
from ..ownership import owner_lock, window_lock
from ..session import Session
from . import autostart, tray_menu
from .controller import Controller
from .tray import Tray
from .window import MainWindow

HERE = Path(__file__).parent
# How long to stay hidden without a tray (it may still be starting, or restarting).
TRAY_GRACE_S = 30


class Application(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=paths.APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        GLib.set_application_name("Surround Tuner")
        self.ctl: Controller | None = None
        self.session: Session | None = None
        self.window: MainWindow | None = None
        self._locks = (window_lock(paths.app_dir()), owner_lock(paths.app_dir()))
        self.tray: Tray | None = None
        self._background = False
        self._grace = 0
        self.add_main_option("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Start in the system tray, without a window", None)

    def do_handle_local_options(self, options: GLib.VariantDict) -> int:
        if options.contains("background"):
            self._background = True
            try:
                self.register(None)
            except GLib.Error:
                return 1
            if self.get_is_remote():
                return 0  # already running; leave its window alone
        return -1

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(str(HERE / "icons"))
        css = Gtk.CssProvider()
        css.load_from_path(str(HERE / "style.css"))
        Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        for name, cb in (("about", self._about), ("open-config", self._open_config),
                         ("updates", lambda *_: self.window.show_updates(check=True)),
                         ("whats-new", lambda *_: self.window.show_whats_new()),
                         ("quit", lambda *_: self.quit())):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_activate(self) -> None:
        if self.window is None:
            # Ask the background process to step aside, and wait until it has.
            for lock in self._locks:
                lock.acquire(timeout=4)
            self.ctl = Controller()
            self.session = Session(self.ctl)
            self.window = MainWindow(self, self.ctl, self.session)
            self.session.start()
            self.window.connect("close-request", self._close_request)
            self._add_tray()
            # Find devices, then apply the saved profile.
            self.ctl.refresh_sinks(then=self.ctl.apply)
        if self._background:
            self._background = False
            self._quit_if_stranded()
        else:
            self.window.present()

    # ---- tray ------------------------------------------------------------------

    def _add_tray(self) -> None:
        bus = self.get_dbus_connection()
        if bus is None:
            return
        self.tray = Tray(
            bus,
            items=lambda: tray_menu.menu_items(self.ctl.profile, autostart.is_enabled()),
            tooltip=lambda: tray_menu.status_text(self.ctl.profile),
            on_open=self._open_from_tray,
            on_item=self._tray_item,
            on_active=lambda _active: self._quit_if_stranded(),
        )
        self.ctl.on_changed(self.tray.update)

    def _close_request(self, window) -> bool:
        if self.tray is not None and self.tray.active:
            window.set_visible(False)
            return True
        return False  # no tray to come back from: close, which quits

    def _quit_if_stranded(self) -> None:
        """Without a window or a tray icon nothing can reach the app, so quit
        after a while. The audio engine is a separate service and keeps going."""
        if self._grace:
            GLib.source_remove(self._grace)
            self._grace = 0
        if self.tray is not None and self.tray.active:
            return

        def check() -> bool:
            self._grace = 0
            if not self.window.get_visible():
                self.quit()
            return GLib.SOURCE_REMOVE

        self._grace = GLib.timeout_add_seconds(TRAY_GRACE_S, check)

    def _open_from_tray(self, token: str | None = None) -> None:
        if token:
            self.window.set_startup_id(token)
        self.window.present()

    def do_shutdown(self) -> None:
        if self.session is not None:
            self.session.stop()
            self.ctl.levels.close()
            self.ctl.finish()
        # The background process takes over from here, if it is on.
        for lock in self._locks:
            lock.release()
        Adw.Application.do_shutdown(self)

    def _tray_item(self, item: int) -> None:
        profile = self.ctl.profile
        if item == tray_menu.OPEN:
            self._open_from_tray()
        elif item == tray_menu.PROCESSING:
            profile.enabled = not profile.enabled
            self.ctl.replace_profile(profile)  # also updates the window's switches
        elif item == tray_menu.VIRTUAL3D:
            profile.virtual3d.enabled = not profile.virtual3d.enabled
            self.ctl.replace_profile(profile)
        elif item == tray_menu.NIGHT:
            profile.night.enabled = not profile.night.enabled
            self.ctl.replace_profile(profile)
        elif item == tray_menu.AUTOSTART:
            autostart.set_enabled(self.get_dbus_connection(), not autostart.is_enabled(), self._autostart_done)
        elif item == tray_menu.QUIT:
            self.quit()

    def _autostart_done(self, error: str | None) -> None:
        self.tray.update()
        if error:
            self.window.present()
            self.window.toast(error)

    def _about(self, *_args) -> None:
        about = Adw.AboutWindow(
            transient_for=self.window,
            application_name="Surround Tuner",
            application_icon=paths.APP_ID,
            version=__version__,
            developer_name="Surround Tuner contributors",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/jomeloche/surround-tuner",
            issue_url="https://github.com/jomeloche/surround-tuner/issues",
            comments="Virtual surround, bass redirection, EQ and more for 7.1 speakers on Linux, "
                     "built on PipeWire.",
        )
        about.present()

    def _open_config(self, *_args) -> None:
        paths.app_dir().mkdir(parents=True, exist_ok=True)
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(paths.app_dir()))).launch(self.window, None, None)
