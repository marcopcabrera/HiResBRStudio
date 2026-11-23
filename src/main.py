# main.py
#
# Copyright 2026 Marco P. Cabrera
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

import sys
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Gtk, Gio, Adw
from .window import HiresBrStudioWindow


class HiresBrStudioApplication(Adw.Application):
    """The main application singleton class."""

    def __init__(self):
        super().__init__(
            application_id='io.github.marcopcabrera.HiResBRStudio',
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
            resource_base_path='/io/github/marcopcabrera/HiResBRStudio',
        )
        self.create_action('quit', lambda *_: self.quit(), ['<control>q'])
        self.create_action('about', self.on_about_action)
        self.create_action('preferences', self.on_preferences_action)

    def do_activate(self):
        """Called when the application is activated."""
        Gtk.Window.set_default_icon_name('io.github.marcopcabrera.HiResBRStudio')
        win = self.props.active_window
        if not win:
            win = HiresBrStudioWindow(application=self)
        win.present()

    def on_about_action(self, *args):
        """Redirige siempre a la ventana Acerca de de window.py"""
        win = self.props.active_window
        if win and hasattr(win, "on_about_action"):
            win.on_about_action(None, None)

    def on_preferences_action(self, widget, _):
        """Abre la ventana de Preferencias"""
        win = self.props.active_window
        if win and hasattr(win, "on_preferences_action"):
            win.on_preferences_action(None, None)

    def create_action(self, name, callback, shortcuts=None):
        """Add an application action."""
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)
        if shortcuts:
            self.set_accels_for_action(f"app.{name}", shortcuts)


def main(version):
    """The application's entry point."""
    app = HiresBrStudioApplication()
    return app.run(sys.argv)
