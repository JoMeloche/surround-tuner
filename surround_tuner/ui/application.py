from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import __version__, paths
from ..ownership import owner_lock, window_lock
from ..session import Session
from .controller import Controller
from .window import MainWindow

HERE = Path(__file__).parent


class Application(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=paths.APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        GLib.set_application_name("Surround Tuner")
        self.ctl: Controller | None = None
        self.session: Session | None = None
        self.window: MainWindow | None = None
        self._locks = (window_lock(paths.app_dir()), owner_lock(paths.app_dir()))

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
            # Find devices, then apply the saved profile.
            self.ctl.refresh_sinks(then=self.ctl.apply)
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
