from __future__ import annotations

from gi.repository import Adw, Gtk

from ..session import Session
from .background import Background
from .controller import Controller
from .pages.autoeq import AutoEqPage
from .pages.bass import BassPage
from .pages.centre import CentrePage
from .pages.equalizer import EqualizerPage
from .pages.overview import OverviewPage
from .pages.phone_remote import PhoneRemotePage
from .pages.profiles import ProfilesPage
from .pages.room import RoomPage
from .pages.speakers import SpeakersPage
from .pages.surround import SurroundPage
from .pages.tv_input import TvInputPage
from .pages.virtual3d import Virtual3DPage
from .profile_menu import ProfileMenu


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, ctl: Controller, session: Session) -> None:
        super().__init__(application=app, title="Surround Tuner")
        self.set_default_size(1120, 760)
        self.set_size_request(360, 480)
        self.ctl = ctl
        self.session = session
        background = Background(ctl, session)

        self.pages = [
            OverviewPage(ctl),
            ProfilesPage(ctl, session, background),
            SpeakersPage(ctl),
            BassPage(ctl),
            EqualizerPage(ctl),
            SurroundPage(ctl),
            Virtual3DPage(ctl),
            CentrePage(ctl),
            TvInputPage(ctl),
            RoomPage(ctl),
            AutoEqPage(ctl),
            PhoneRemotePage(ctl, session, background),
        ]
        soon: set[str] = set()

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        for page in self.pages:
            self.stack.add_named(page, page.page_id)

        # ---- sidebar ---------------------------------------------------------
        self.sidebar = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.sidebar.add_css_class("navigation-sidebar")
        for page in self.pages:
            row = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
            row.append(Gtk.Image.new_from_icon_name(page.page_icon))
            label = Gtk.Label(label=page.page_title, xalign=0, hexpand=True)
            row.append(label)
            if page.page_id in soon:
                badge = Gtk.Label(label="Soon")
                badge.add_css_class("soon-badge")
                row.append(badge)
            self.sidebar.append(row)
        self.sidebar.connect("row-selected", self._row_selected)

        side_view = Adw.ToolbarView()
        side_header = Adw.HeaderBar()
        side_header.set_title_widget(Adw.WindowTitle(title="Surround Tuner", subtitle="Sound Blaster-style audio"))
        menu = Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Menu")
        menu.set_menu_model(self._menu())
        side_header.pack_end(menu)
        side_view.add_top_bar(side_header)
        side_view.set_content(Gtk.ScrolledWindow(child=self.sidebar, vexpand=True))
        sidebar_page = Adw.NavigationPage(title="Surround Tuner", child=side_view)

        # ---- content ---------------------------------------------------------
        self.content_title = Adw.WindowTitle(title="Overview")
        content_header = Adw.HeaderBar()
        content_header.set_title_widget(self.content_title)
        content_header.pack_start(ProfileMenu(ctl, lambda: self.show_page("profiles")))
        self.banner = Adw.Banner(button_label="Retry")
        self.banner.connect("button-clicked", lambda _b: ctl.apply())
        content_view = Adw.ToolbarView()
        content_view.add_top_bar(content_header)
        content_view.add_top_bar(self.banner)
        content_view.set_content(self.stack)
        self.content_page = Adw.NavigationPage(title="Overview", child=content_view)

        self.split = Adw.NavigationSplitView(sidebar=sidebar_page, content=self.content_page)
        self.split.set_min_sidebar_width(220)
        self.split.set_max_sidebar_width(280)

        self.toasts = Adw.ToastOverlay(child=self.split)
        self.set_content(self.toasts)

        # Collapse the sidebar on narrow windows (phones, small TV UIs).
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)

        ctl.on_status(self._status)
        ctl.on_switched(self._switched)
        self.sidebar.select_row(self.sidebar.get_row_at_index(0))

    def _menu(self):
        from gi.repository import Gio

        menu = Gio.Menu()
        menu.append("Open config folder", "app.open-config")
        menu.append("About Surround Tuner", "app.about")
        return menu

    def show_page(self, page_id: str) -> None:
        for i, page in enumerate(self.pages):
            if page.page_id == page_id:
                self.sidebar.select_row(self.sidebar.get_row_at_index(i))

    def _row_selected(self, box, row) -> None:
        if row is None:
            return
        page = self.pages[row.get_index()]
        self.stack.set_visible_child(page)
        self.content_title.set_title(page.page_title)
        self.content_page.set_title(page.page_title)
        self.split.set_show_content(True)

    def _status(self, result) -> None:
        if result.action == "error":
            self.banner.set_title(f"Audio engine: {result.message}")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

    def _switched(self, saved, auto: bool) -> None:
        if auto:
            self.toast(f"Switched to “{saved.name}”")

    def toast(self, text: str, button: str | None = None, action=None) -> None:
        toast = Adw.Toast(title=text, timeout=6 if button else 3, use_markup=False)
        if button:
            toast.set_button_label(button)
            toast.connect("button-clicked", lambda _t: action())
        self.toasts.add_toast(toast)
