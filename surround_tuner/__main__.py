"""Entry point: ``python3 -m surround_tuner`` or the ``surround-tuner`` launcher."""

from __future__ import annotations

import sys


def main() -> int:
    if "--agent" in sys.argv[1:]:
        from .agent import main as agent_main

        return agent_main()

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from .ui.application import Application

    return Application().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
