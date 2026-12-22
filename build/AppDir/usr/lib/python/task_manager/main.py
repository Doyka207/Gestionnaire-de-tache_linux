"""Point d'entrée de l'application GTK4 / Libadwaita."""

from pathlib import Path
import sys
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk

from . import __app_id__
from .ui.window import TaskManagerWindow


class TaskManagerApp(Adw.Application):
    """Main Libadwaita Application."""

    def __init__(self) -> None:
        super().__init__(application_id=__app_id__)
        self.window: TaskManagerWindow | None = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        css_path = Path(__file__).parent / "ui" / "style.css"
        if css_path.is_file():
            provider = Gtk.CssProvider()
            provider.load_from_path(str(css_path))
            display = Gdk.Display.get_default()
            if display:
                Gtk.StyleContext.add_provider_for_display(
                    display,
                    provider,
                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                )

    def do_activate(self) -> None:
        if self.window is None:
            self.window = TaskManagerWindow(self)
        self.window.present()


def main(argv: list[str] | None = None) -> int:
    app = TaskManagerApp()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
