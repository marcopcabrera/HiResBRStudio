# window.py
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

from gettext import gettext as _
import json
import os
import sys
from pathlib import Path
import shutil
import tempfile
import threading
import unicodedata

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk

from .core.audio_probe import probe_audio
from .core.bluray_24bit import build_bluray_24bit_disc
from .core.disc_image import build_bluray_iso, build_dvd_iso
from .core.dvd_24bit import build_dvd_24bit_disc
from .core.tool_runner import cancel_current_process, has_tool, reset_cancel_state


# =============================================================================
# CONSTANTES Y FORMATOS SOPORTADOS
# =============================================================================

AUDIO_EXTS = {".flac", ".wav", ".aiff", ".aif", ".m4a", ".wv", ".ape", ".dsf", ".dff"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

DISC_TYPES = [
    {"label": "BD-R (25 GB)", "is_dvd": False, "cap_mb": 23840.0, "cap_name": "23.3 GB"},
    {"label": "BD-R DL (50 GB)", "is_dvd": False, "cap_mb": 47680.0, "cap_name": "46.6 GB"},
    {"label": "BDXL (100 GB)", "is_dvd": False, "cap_mb": 95360.0, "cap_name": "93.1 GB"},
    {"label": "DVD-5 (4.7 GB)", "is_dvd": True, "cap_mb": 4482.0, "cap_name": "4.37 GB"},
    {"label": "DVD-9 (8.5 GB)", "is_dvd": True, "cap_mb": 8140.0, "cap_name": "7.95 GB"},
]

DEFAULT_NAMES = {"bluray_audio.iso", "dvd_audio.iso", "BD_DISC", "DVD_DISC"}

APP_LANGUAGES = [
    ("system", _("System Default")),
    ("es", "Español"),
    ("en", "English"),
    ("pt_PT", "Português (Portugal)"),
    ("pt_BR", "Português (Brasil)"),
    ("ca", "Català"),
    ("de", "Deutsch"),
    ("eu", "Euskara"),
    ("fr", "Français"),
    ("gl", "Galego"),
    ("it", "Italiano"),
    ("ja", "日本語"),
    ("ru", "Русский"),
    ("zh_CN", "简体中文"),
]

# Hoja de estilos CSS personalizada de la aplicación
APP_CSS = """
/* =====================================================================
   ESTILO AUDIÓFILO MASTER GOLD / ÁMBAR PREMIUM
   ===================================================================== */

/* Tarjeta de portada en negro cine */
.cover-card {
    background-color: #000000;
}

.rounded-scroll {
    border-radius: 12px;
}

.tracks-list > row + row {
    border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.tracks-list > row.drop-hover {
    background-color: rgba(212, 154, 58, 0.20);
}

.drop-target-active {
    outline: 2px dashed #d49a3a;
    outline-offset: -2px;
}

.modal-dialog-box {
    background-color: @window_bg_color;
    border-radius: 16px;
    padding: 24px;
}

/* BOTONES EN ORO ÁMBAR PLANO CON TEXTO CAFÉ/CARBÓN OSCURO CÁLIDO */
button.suggested-action {
    background-color: #d49a3a;
    color: #12100e;            /* <-- Carbón cálido en lugar de negro duro */
    font-weight: bold;
    border-radius: 8px;
    border: none;
    box-shadow: none;
    outline: none;
    transition: background-color 150ms ease-in-out;
}

button.suggested-action:hover {
    background-color: #e2a845;
    color: #000000;
    border: none;
    box-shadow: none;
    outline: none;
}

button.suggested-action:active {
    background-color: #be862c;
    color: #000000;
    border: none;
    box-shadow: none;
    outline: none;
}

/* BARRA DE PROGRESO DE ESPACIO EN ORO AUDIÓFILO */
progressbar > trough > progress,
progressbar progress {
    background-color: #d49a3a;
    border-radius: 6px;
}

/* BORDES INFERIORES ADJUNTOS */
list.attached-top,
list.attached-top row,
.attached-top.boxed-list,
.attached-top.boxed-list > row {
    border-bottom-left-radius: 0;
    border-bottom-right-radius: 0;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.attached-bottom,
.attached-bottom.card,
aspectframe.attached-bottom {
    border-top-left-radius: 0;
    border-top-right-radius: 0;
    border-bottom-left-radius: 12px;
    border-bottom-right-radius: 12px;
}

window:backdrop button.suggested-action,
window:backdrop button.destructive-action,
window:backdrop button.flat {
    opacity: 0.65;

}

/* INTERRUPTORES (GtkSwitch / AdwSwitch) EN ORO ÁMBAR */
switch:checked,
switch:checked:hover,
switch:checked:focus {
    background-color: #d49a3a !important;
    border-color: #d49a3a !important;
}

switch:checked slider {
    background-color: #ffffff !important;
}

/* Para compatibilidad total con Libadwaita */
switch {
    --accent-bg-color: #d49a3a;
    --accent-color: #d49a3a;
}

"""


# =============================================================================
# GESTIÓN DE PREFERENCIAS Y PORTAL DE FLATPAK
# =============================================================================

CONFIG_DIR = Path.home() / ".config" / "hires-br-studio"
CONFIG_FILE = CONFIG_DIR / "settings.json"

DEFAULT_SETTINGS = {
    "temp_dir": str(Path.home() / ".cache" / "hires-br-studio"),
    "auto_clean_temp": True,
    "notify_on_finish": True,
    "target_lufs": 0,          # 0: -23 LUFS, 1: -18 LUFS, 2: -14 LUFS
    "cpu_threads": 0,          # 0: Auto, 1: 2 hilos, 2: 4 hilos, 3: 8 hilos
    "default_disc_type": 0,    # 0: BD-R 25GB, 1: DVD-5
    "default_output_format": 0,
    "default_tv_standard": 0,
    "app_language": "system",
}


def resolve_portal_path(p: Path) -> Path:
    """Resuelve rutas enmascaradas por el Document Portal de Flatpak."""
    if "/doc/" in str(p):
        for target in (p, p.parent):
            try:
                raw = os.getxattr(str(target), "user.document-portal.host-path")
                host_p = Path(raw.rstrip(b"\x00").decode("utf-8"))
                return host_p if target == p else (host_p / p.name)
            except OSError:
                pass
    return p


def load_settings() -> dict:
    """Carga las preferencias desde JSON fusionándolas con los valores por defecto."""
    result = dict(DEFAULT_SETTINGS)
    if CONFIG_FILE.is_file():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    result.update(data)
        except Exception as e:
            print(f"[AVISO] No se pudo leer settings.json: {e}")
    return result


def save_settings(settings: dict) -> None:
    """Guarda de forma persistente el diccionario de preferencias en disco."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=4)
    except Exception as e:
        print(f"[ERROR] No se pudo guardar settings.json: {e}")


# =============================================================================
# DIÁLOGO DE PREFERENCIAS (LIBADWAITA)
# =============================================================================

class PreferencesDialog(Adw.PreferencesWindow):
    """Ventana modal nativa de Preferencias organizada en pestañas."""

    def __init__(self, parent_window: Adw.ApplicationWindow, **kwargs):
        super().__init__(**kwargs)
        self.set_transient_for(parent_window)
        self.set_modal(True)
        self.set_search_enabled(False)
        self.set_resizable(False)
        self.set_default_size(580, 504)

        self.settings = load_settings()

        # PÁGINA 1: GENERAL
        page_general = Adw.PreferencesPage.new()
        page_general.set_title(_("General"))
        page_general.set_icon_name("preferences-other-symbolic")

        grp_storage = Adw.PreferencesGroup.new()
        grp_storage.set_title(GLib.markup_escape_text(_("Storage & Temporary Files")))
        grp_storage.set_description(GLib.markup_escape_text(_("Disk space used during master preparation")))

        row_temp = Adw.ActionRow.new()
        row_temp.set_title(_("Temporary working folder"))
        self.lbl_temp_path = row_temp

        box_temp_actions = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 6)
        box_temp_actions.set_valign(Gtk.Align.CENTER)

        self.btn_reset_temp = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        self.btn_reset_temp.set_tooltip_text(_("Reset to default folder (~/.cache)"))
        self.btn_reset_temp.add_css_class("flat")
        self.btn_reset_temp.connect("clicked", self._on_reset_temp_folder)

        btn_pick_temp = Gtk.Button.new_with_label(_("Change…"))
        btn_pick_temp.connect("clicked", self._on_pick_temp_folder)

        box_temp_actions.append(self.btn_reset_temp)
        box_temp_actions.append(btn_pick_temp)
        row_temp.add_suffix(box_temp_actions)
        self._update_temp_label()

        row_clean = Adw.ActionRow.new()
        row_clean.set_title(_("Automatic cleanup"))
        row_clean.set_subtitle(_("Delete temporary files on successful completion"))
        switch_clean = Gtk.Switch.new()
        switch_clean.set_valign(Gtk.Align.CENTER)
        switch_clean.set_active(self.settings.get("auto_clean_temp", True))
        switch_clean.connect("state-set", self._on_clean_switch_changed)
        row_clean.add_suffix(switch_clean)

        grp_storage.add(row_temp)
        grp_storage.add(row_clean)
        page_general.add(grp_storage)

        grp_notify = Adw.PreferencesGroup.new()
        grp_notify.set_title(_("Notifications"))
        row_notify = Adw.ActionRow.new()
        row_notify.set_title(_("Notify on completion"))
        row_notify.set_subtitle(_("Send a desktop notification when disc or ISO completes"))
        switch_notify = Gtk.Switch.new()
        switch_notify.set_valign(Gtk.Align.CENTER)
        switch_notify.set_active(self.settings.get("notify_on_finish", True))
        switch_notify.connect("state-set", self._on_notify_switch_changed)
        row_notify.add_suffix(switch_notify)
        grp_notify.add(row_notify)
        page_general.add(grp_notify)

        grp_lang = Adw.PreferencesGroup.new()
        grp_lang.set_title(_("Language"))
        row_lang = Adw.ActionRow.new()
        row_lang.set_title(_("Application language"))
        row_lang.set_subtitle(_("Restart the application to apply the change"))

        lang_labels = [name for _code, name in APP_LANGUAGES]
        drop_lang = Gtk.DropDown.new(Gtk.StringList.new(lang_labels), None)
        drop_lang.set_valign(Gtk.Align.CENTER)

        current_lang = self.settings.get("app_language", "system")
        current_idx = 0
        for i, (code, _name) in enumerate(APP_LANGUAGES):
            if code == current_lang:
                current_idx = i
                break
        drop_lang.set_selected(current_idx)
        drop_lang.connect("notify::selected", self._on_lang_changed)

        row_lang.add_suffix(drop_lang)
        grp_lang.add(row_lang)
        page_general.add(grp_lang)

        self.add(page_general)

        # PÁGINA 2: AUDIO
        page_audio = Adw.PreferencesPage.new()
        page_audio.set_title(_("Audio"))
        page_audio.set_icon_name("audio-x-generic-symbolic")

        grp_lufs = Adw.PreferencesGroup.new()
        grp_lufs.set_title(_("EBU R128 Normalization"))
        grp_lufs.set_description(_("Perceptual adjustment when 'Normalize loudness' is enabled"))

        row_lufs = Adw.ActionRow.new()
        row_lufs.set_title(_("Target Level (Target LUFS)"))
        lufs_model = Gtk.StringList.new([
            _("-23 LUFS (EBU R128 Standard / Film & TV)"),
            _("-18 LUFS (Audiophile / High Dynamic Range)"),
            _("-14 LUFS (Commercial / Streaming)"),
        ])
        drop_lufs = Gtk.DropDown.new(lufs_model, None)
        drop_lufs.set_valign(Gtk.Align.CENTER)
        drop_lufs.set_selected(self.settings.get("target_lufs", 0))
        drop_lufs.connect("notify::selected", self._on_lufs_changed)
        row_lufs.add_suffix(drop_lufs)
        grp_lufs.add(row_lufs)
        page_audio.add(grp_lufs)

        grp_perf = Adw.PreferencesGroup.new()
        grp_perf.set_title(_("Processor Performance"))
        row_threads = Adw.ActionRow.new()
        row_threads.set_title(_("Concurrent CPU threads"))
        threads_model = Gtk.StringList.new([
            _("Automatic (All cores)"),
            _("2 threads (Quiet / Lower heat)"),
            _("4 threads (Balanced)"),
            _("8 threads (High performance)"),
        ])
        drop_threads = Gtk.DropDown.new(threads_model, None)
        drop_threads.set_valign(Gtk.Align.CENTER)
        drop_threads.set_selected(self.settings.get("cpu_threads", 0))
        drop_threads.connect("notify::selected", self._on_threads_changed)
        row_threads.add_suffix(drop_threads)
        grp_perf.add(row_threads)
        page_audio.add(grp_perf)

        self.add(page_audio)

        # PÁGINA 3: DISCOS
        page_defaults = Adw.PreferencesPage.new()
        page_defaults.set_title(_("Discs"))
        page_defaults.set_icon_name("media-optical-symbolic")

        grp_defaults = Adw.PreferencesGroup.new()
        grp_defaults.set_title(_("Default Settings on Startup"))
        grp_defaults.set_description(_("Preselected options each time you open the application"))

        row_def_disc = Adw.ActionRow.new()
        row_def_disc.set_title(_("Default disc type"))
        disc_def_model = Gtk.StringList.new(["BD-R (25 GB)", "DVD-5 (4.7 GB)"])
        drop_def_disc = Gtk.DropDown.new(disc_def_model, None)
        drop_def_disc.set_valign(Gtk.Align.CENTER)
        drop_def_disc.set_selected(self.settings.get("default_disc_type", 0))
        drop_def_disc.connect("notify::selected", self._on_def_disc_changed)
        row_def_disc.add_suffix(drop_def_disc)
        grp_defaults.add(row_def_disc)

        row_def_out = Adw.ActionRow.new()
        row_def_out.set_title(_("Default output format"))
        out_def_model = Gtk.StringList.new([
            _("ISO Image (.iso)"),
            _("Folder (BDMV / VIDEO_TS)"),
        ])
        drop_def_out = Gtk.DropDown.new(out_def_model, None)
        drop_def_out.set_valign(Gtk.Align.CENTER)
        drop_def_out.set_selected(self.settings.get("default_output_format", 0))
        drop_def_out.connect("notify::selected", self._on_def_out_changed)
        row_def_out.add_suffix(drop_def_out)
        grp_defaults.add(row_def_out)

        row_def_tv = Adw.ActionRow.new()
        row_def_tv.set_title(_("Default TV standard (DVD)"))
        tv_def_model = Gtk.StringList.new([
            _("PAL (Europe / 25 fps)"),
            _("NTSC (Americas / Japan)"),
        ])
        drop_def_tv = Gtk.DropDown.new(tv_def_model, None)
        drop_def_tv.set_valign(Gtk.Align.CENTER)
        drop_def_tv.set_selected(self.settings.get("default_tv_standard", 0))
        drop_def_tv.connect("notify::selected", self._on_def_tv_changed)
        row_def_tv.add_suffix(drop_def_tv)
        grp_defaults.add(row_def_tv)

        page_defaults.add(grp_defaults)
        self.add(page_defaults)

    def _update_temp_label(self) -> None:
        p_str = self.settings.get("temp_dir", "")
        default_p = str(Path.home() / ".cache" / "hires-br-studio")
        is_default = (not p_str) or (p_str == default_p)

        self.btn_reset_temp.set_visible(not is_default)

        if is_default:
            self.lbl_temp_path.set_subtitle(_("Default (~/.cache/hires-br-studio)"))
            return

        p = resolve_portal_path(Path(p_str))
        home = Path.home()
        try:
            rel = p.relative_to(home)
            display_p = f"~/{rel}"
        except ValueError:
            display_p = str(p)

        self.lbl_temp_path.set_subtitle(display_p)

    def _on_reset_temp_folder(self, btn) -> None:
        default_p = str(Path.home() / ".cache" / "hires-br-studio")
        self.settings["temp_dir"] = default_p
        save_settings(self.settings)
        self._update_temp_label()

    def _on_pick_temp_folder(self, btn) -> None:
        dialog = Gtk.FileDialog.new()
        dialog.set_title(_("Select Temporary Folder"))
        dialog.set_accept_label(_("Select"))
        dialog.select_folder(self, None, self._on_temp_folder_selected)

    def _on_temp_folder_selected(self, dialog, result) -> None:
        try:
            folder = dialog.select_folder_finish(result)
            if folder:
                real_p = resolve_portal_path(Path(folder.get_path()))
                self.settings["temp_dir"] = str(real_p)
                save_settings(self.settings)
                self._update_temp_label()
        except GLib.Error:
            pass

    def _on_clean_switch_changed(self, switch, state: bool) -> None:
        self.settings["auto_clean_temp"] = state
        save_settings(self.settings)

    def _on_notify_switch_changed(self, switch, state: bool) -> None:
        self.settings["notify_on_finish"] = state
        save_settings(self.settings)

    def _on_lang_changed(self, dropdown, *args) -> None:
        idx = dropdown.get_selected()
        if 0 <= idx < len(APP_LANGUAGES):
            self.settings["app_language"] = APP_LANGUAGES[idx][0]
            save_settings(self.settings)

    def _on_lufs_changed(self, dropdown, *args) -> None:
        self.settings["target_lufs"] = dropdown.get_selected()
        save_settings(self.settings)

    def _on_threads_changed(self, dropdown, *args) -> None:
        self.settings["cpu_threads"] = dropdown.get_selected()
        save_settings(self.settings)

    def _on_def_disc_changed(self, dropdown, *args) -> None:
        self.settings["default_disc_type"] = dropdown.get_selected()
        save_settings(self.settings)

    def _on_def_out_changed(self, dropdown, *args) -> None:
        self.settings["default_output_format"] = dropdown.get_selected()
        save_settings(self.settings)

    def _on_def_tv_changed(self, dropdown, *args) -> None:
        self.settings["default_tv_standard"] = dropdown.get_selected()
        save_settings(self.settings)


# =============================================================================
# VENTANA PRINCIPAL DE LA APLICACIÓN
# =============================================================================

@Gtk.Template(resource_path="/io/github/marcopcabrera/HiResBRStudio/window.ui")
class HiresBrStudioWindow(Adw.ApplicationWindow):
    """Ventana principal de autoría con soporte responsivo de 2 y 3 columnas."""

    __gtype_name__ = "HiresBrStudioWindow"

    main_columns = Gtk.Template.Child()
    col_left = Gtk.Template.Child()
    col_center = Gtk.Template.Child()
    col_right = Gtk.Template.Child()
    section_settings = Gtk.Template.Child()
    lbl_settings_title = Gtk.Template.Child()

    btn_create_disc = Gtk.Template.Child()
    btn_add_tracks = Gtk.Template.Child()
    btn_clear_tracks = Gtk.Template.Child()
    btn_pick_cover = Gtk.Template.Child()
    btn_clear_cover = Gtk.Template.Child()
    btn_pick_destination = Gtk.Template.Child()

    stack_tracks = Gtk.Template.Child()
    list_tracks_box = Gtk.Template.Child()

    frame_cover = Gtk.Template.Child()
    picture_cover = Gtk.Template.Child()
    box_cover_placeholder = Gtk.Template.Child()
    row_cover = Gtk.Template.Child()
    lbl_cover_spec = Gtk.Template.Child()

    dropdown_disc_type = Gtk.Template.Child()
    row_tv_standard = Gtk.Template.Child()
    dropdown_tv_standard = Gtk.Template.Child()
    dropdown_sample_rate = Gtk.Template.Child()
    dropdown_output_format = Gtk.Template.Child()

    row_disc_space = Gtk.Template.Child()
    progress_disc_space = Gtk.Template.Child()
    switch_loudnorm = Gtk.Template.Child()

    row_destination = Gtk.Template.Child()
    lbl_dest_title = Gtk.Template.Child()
    lbl_dest_sub = Gtk.Template.Child()
    toast_overlay = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        user_prefs = load_settings()

        cache_root = Path.home() / ".cache" / "hires-br-studio"
        if cache_root.is_dir():
            shutil.rmtree(cache_root, ignore_errors=True)

        self.set_size_request(935, 658)
        self._three_columns = False
        self._estimated_mb = 0.0

        provider = Gtk.CssProvider()
        provider.load_from_data(APP_CSS.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        try:
            builder = Gtk.Builder.new_from_resource(
                "/io/github/marcopcabrera/HiResBRStudio/shortcuts-dialog.ui"
            )
            shortcuts_window = builder.get_object("help_overlay")
            self.set_help_overlay(shortcuts_window)
        except Exception as e:
            print(f"[AVISO] No se pudo cargar shortcuts-dialog.ui: {e}")

        action_about = Gio.SimpleAction.new("about", None)
        action_about.connect("activate", self.on_about_action)
        self.add_action(action_about)

        action_prefs = Gio.SimpleAction.new("preferences", None)
        action_prefs.connect("activate", self.on_preferences_action)
        self.add_action(action_prefs)

        action_shortcuts = Gio.SimpleAction.new("show-help-overlay", None)
        action_shortcuts.connect("activate", self.on_shortcuts_action)
        self.add_action(action_shortcuts)

        app = kwargs.get("application")
        if app:
            app.set_accels_for_action("win.show-help-overlay", ["<Primary>question"])
            app.set_accels_for_action("win.preferences", ["<Primary>comma"])

        key_controller = Gtk.EventControllerKey.new()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect("key-pressed", self._on_main_window_key_pressed)
        self.add_controller(key_controller)

        self.list_tracks_box.add_css_class("tracks-list")
        self.list_tracks_box.set_selection_mode(Gtk.SelectionMode.NONE)

        tracks_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        tracks_drop.connect("enter", self._on_ext_enter, self.stack_tracks)
        tracks_drop.connect("leave", self._on_ext_leave, self.stack_tracks)
        tracks_drop.connect("drop", self._on_ext_audio_drop)
        self.stack_tracks.add_controller(tracks_drop)

        cover_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        cover_drop.connect("enter", self._on_ext_enter, self.frame_cover)
        cover_drop.connect("leave", self._on_ext_leave, self.frame_cover)
        cover_drop.connect("drop", self._on_ext_cover_drop)
        self.frame_cover.add_controller(cover_drop)

        cover_click = Gtk.GestureClick.new()
        cover_click.connect("released", lambda *_: self.on_pick_cover_clicked(None))
        self.frame_cover.add_controller(cover_click)
        self.frame_cover.set_cursor_from_name("pointer")

        self.picture_cover.set_halign(Gtk.Align.FILL)
        self.picture_cover.set_valign(Gtk.Align.FILL)
        self.picture_cover.set_content_fit(Gtk.ContentFit.COVER)
        self.picture_cover.set_can_shrink(True)

        self.track_paths: list[Path] = []
        self._undo_tracks: list[Path] = []
        self.cover_path: Path | None = None
        self._custom_dir: Path | None = None
        self._custom_stem: str | None = None
        self.destination_path: Path | None = None
        self.progress_window: Gtk.Window | None = None

        self.disc_model = Gtk.StringList.new([d["label"] for d in DISC_TYPES])
        self.dropdown_disc_type.set_model(self.disc_model)

        self.tv_model = Gtk.StringList.new([
            _("PAL (Europe / 25 fps)"),
            _("NTSC (Americas / Japan)"),
        ])
        self.dropdown_tv_standard.set_model(self.tv_model)

        self.bd_rates_model = Gtk.StringList.new([
            "192 kHz (Studio Master)",
            _("96 kHz (High Fidelity)"),
            _("48 kHz (Standard)"),
        ])
        self.dvd_rates_model = Gtk.StringList.new([
            _("96 kHz (High Fidelity)"),
            _("48 kHz (Standard)"),
        ])
        self.dropdown_sample_rate.set_model(self.bd_rates_model)

        self.bd_output_model = Gtk.StringList.new([
            _("ISO Image (.iso)"),
            _("Folder (BDMV / VIDEO_TS)"),
        ])
        self.dvd_output_model = Gtk.StringList.new([
            _("ISO Image (.iso)"),
            _("Folder (BDMV / VIDEO_TS)"),
        ])
        self.dropdown_output_format.set_model(self.bd_output_model)

        def_disc = user_prefs.get("default_disc_type", 0)
        initial_disc_idx = 3 if def_disc == 1 else 0
        self.dropdown_disc_type.set_selected(initial_disc_idx)
        self.dropdown_tv_standard.set_selected(user_prefs.get("default_tv_standard", 0))
        self.dropdown_output_format.set_selected(user_prefs.get("default_output_format", 0))

        self.lbl_dest_sub.set_label(_("Not selected"))

        self.btn_add_tracks.connect("clicked", self.on_add_tracks_clicked)
        self.btn_clear_tracks.connect("clicked", self.on_clear_tracks_clicked)
        self.btn_pick_cover.connect("clicked", self.on_pick_cover_clicked)
        self.btn_clear_cover.connect("clicked", self.on_clear_cover_clicked)
        self.btn_pick_destination.connect("clicked", self.on_pick_destination_clicked)
        self.btn_create_disc.connect("clicked", self.on_create_disc_clicked)

        self.dropdown_disc_type.connect("notify::selected", self.on_disc_type_changed)
        self.dropdown_tv_standard.connect("notify::selected", lambda *_: self._update_cover_spec())
        self.dropdown_sample_rate.connect("notify::selected", lambda *_: self.update_capacity())
        self.dropdown_output_format.connect("notify::selected", self.on_output_format_changed)

        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("min-width: 1500px"))
        bp.connect("apply", lambda *_: self._set_three_columns(True))
        bp.connect("unapply", lambda *_: self._set_three_columns(False))
        self.add_breakpoint(bp)

        self.connect("notify::default-width", lambda *_: GLib.idle_add(self._update_cover_size))
        self.connect("notify::default-height", lambda *_: GLib.idle_add(self._update_cover_size))
        self.connect("notify::maximized", self._on_maximized_changed)

        self.on_disc_type_changed(self.dropdown_disc_type)
        self.btn_create_disc.set_sensitive(False)
        self.update_tracks_ui()
        self._update_cover_spec()
        self.update_capacity()

    # =========================================================================
    # ACCIONES DEL MENÚ
    # =========================================================================

    def on_about_action(self, action, param) -> None:
        """Muestra la ventana nativa Acerca de con créditos completos."""
        about = Adw.AboutDialog.new()
        about.set_application_name("Hi-Res BR Studio")
        about.set_developer_name("Marco P. Cabrera")
        about.set_version("1.0.0")
        about.set_application_icon("io.github.marcopcabrera.HiResBRStudio")

        about.set_website("https://github.com/marcopcabrera/HiResBRStudio")
        about.set_issue_url("https://github.com/marcopcabrera/HiResBRStudio/issues")

        about.set_license_type(Gtk.License.GPL_3_0)
        about.set_copyright("© 2026 Marco P. Cabrera")

        about.set_developers([
            f"Marco P. Cabrera ({_('Project Direction & Integration')})"
        ])
        about.set_designers([
            f"Marco P. Cabrera ({_('UX/UI Design')})"
        ])
        about.set_artists([
            "Marco P. Cabrera"
        ])
        about.set_translator_credits(
            f"Marco P. Cabrera ({_('English & Spanish')})\n"
            f"Susana Leão ({_('Portuguese - Portugal & Brazil')})"
        )

        about.add_acknowledgement_section(
            _("Free Projects and Multimedia Engines"),
            [
                _("The FFmpeg Project"),
                _("The tsMuxeR Community"),
                _("The dvdauthor Team"),
                _("The SoX Project"),
                _("mkisofs / genisoimage tools"),
            ],
        )
        about.add_acknowledgement_section(
            _("Technical Assistance"),
            [_("Gemini (AI Code Engine)")],
        )

        about.present(self)

    def on_preferences_action(self, action, param) -> None:
        dialog = PreferencesDialog(self)
        dialog.present()

    def on_shortcuts_action(self, action, param) -> None:
        builder = Gtk.Builder.new_from_resource(
            "/io/github/marcopcabrera/HiResBRStudio/shortcuts-dialog.ui"
        )
        shortcuts_win = builder.get_object("help_overlay")
        shortcuts_win.set_transient_for(self)
        shortcuts_win.present()

    # =========================================================================
    # MOTOR RESPONSIVO Y PORTADA
    # =========================================================================

    def _on_maximized_changed(self, *args) -> None:
        self.col_left.set_size_request(-1, -1)
        self.col_center.set_size_request(-1, -1)
        self.col_right.set_size_request(-1, -1)
        self.frame_cover.set_size_request(-1, -1)
        self.stack_tracks.set_size_request(-1, -1)
        for child in self.section_settings:
            if isinstance(child, Gtk.ScrolledWindow):
                child.set_size_request(-1, -1)
        GLib.timeout_add(50, self._update_cover_size)

    def _set_three_columns(self, enabled: bool) -> None:
        if enabled == self._three_columns:
            return
        self._three_columns = enabled

        if enabled:
            if self.section_settings.get_parent() is self.col_center:
                self.col_center.remove(self.section_settings)
                self.col_right.append(self.section_settings)
            self.col_right.set_visible(True)
            self.main_columns.set_homogeneous(False)
            self.main_columns.set_margin_bottom(14)
            self.lbl_settings_title.set_margin_top(0)

            self.col_center.set_hexpand(True)
            self.picture_cover.set_halign(Gtk.Align.FILL)
            self.picture_cover.set_valign(Gtk.Align.FILL)
            self.picture_cover.set_can_shrink(True)
            self._update_picture_content_fit()

            self.col_left.set_valign(Gtk.Align.START)
            self.col_center.set_valign(Gtk.Align.START)
            self.col_right.set_valign(Gtk.Align.START)

            self.stack_tracks.set_vexpand(False)
            if self.stack_tracks.get_parent():
                self.stack_tracks.get_parent().set_vexpand(False)

            self.frame_cover.set_vexpand(False)
            self.picture_cover.set_vexpand(False)

            self.section_settings.set_vexpand(False)
            for child in self.section_settings:
                if isinstance(child, Gtk.ScrolledWindow):
                    child.set_vexpand(False)
        else:
            if self.section_settings.get_parent() is self.col_right:
                self.col_right.remove(self.section_settings)
                self.col_center.append(self.section_settings)
            self.col_right.set_visible(False)
            self.main_columns.set_homogeneous(True)
            self.main_columns.set_margin_bottom(14)
            self.lbl_settings_title.set_margin_top(4)

            self.col_left.set_size_request(-1, -1)
            self.col_right.set_size_request(-1, -1)
            self.col_center.set_size_request(-1, -1)

            self.picture_cover.set_halign(Gtk.Align.FILL)
            self.picture_cover.set_valign(Gtk.Align.FILL)
            self.picture_cover.set_can_shrink(True)
            self._update_picture_content_fit()

            self.col_left.set_valign(Gtk.Align.FILL)
            self.col_center.set_valign(Gtk.Align.FILL)
            self.col_right.set_valign(Gtk.Align.FILL)

            self.stack_tracks.set_vexpand(True)
            if self.stack_tracks.get_parent():
                self.stack_tracks.get_parent().set_vexpand(True)

            self.section_settings.set_vexpand(True)
            for child in self.section_settings:
                if isinstance(child, Gtk.ScrolledWindow):
                    child.set_vexpand(True)
                    child.set_size_request(-1, -1)

            self.frame_cover.set_size_request(-1, -1)
            self.stack_tracks.set_size_request(-1, -1)
            self.section_settings.set_size_request(-1, -1)

        GLib.idle_add(self._update_cover_size)

    def _update_cover_size(self) -> bool:
        w = self.get_width() or self.get_default_width()
        h = self.get_height() or self.get_default_height()

        if self._three_columns:
            w_total = max(800, w - 64)
            h_avail = max(320, h - 160)

            min_side_w = 320
            max_center_w = w_total - (min_side_w * 2)
            max_cover_h = h_avail - 52

            w_from_h = int(max_cover_h * 16 / 9)
            h_from_w = int(max_center_w * 9 / 16)

            if w_from_h <= max_center_w:
                cover_h = max_cover_h
                center_w = w_from_h
            else:
                center_w = max_center_w
                cover_h = h_from_w

            side_w = max(min_side_w, (w_total - center_w) // 2)
            total_card_h = cover_h + 52

            self.col_left.set_size_request(side_w, -1)
            self.col_center.set_size_request(center_w, -1)
            self.col_right.set_size_request(side_w, -1)

            self.frame_cover.set_size_request(center_w, cover_h)
            self.stack_tracks.set_size_request(-1, cover_h)

            for child in self.section_settings:
                if isinstance(child, Gtk.ScrolledWindow):
                    child.set_size_request(-1, total_card_h)
        else:
            self.col_left.set_size_request(-1, -1)
            self.col_center.set_size_request(-1, -1)
            self.col_right.set_size_request(-1, -1)

            col_w = max(350, (w - 48) // 2)
            target_h = min(280, max(150, int(col_w * 9 / 16)))
            self.frame_cover.set_size_request(-1, target_h)
            self.stack_tracks.set_size_request(-1, -1)

            for child in self.section_settings:
                if isinstance(child, Gtk.ScrolledWindow):
                    child.set_size_request(-1, -1)

        return False

    def _update_picture_content_fit(self) -> None:
        if not self.cover_path or not Path(self.cover_path).is_file():
            self.picture_cover.set_content_fit(Gtk.ContentFit.CONTAIN)
            return

        try:
            info, img_w, img_h = GdkPixbuf.Pixbuf.get_file_info(str(self.cover_path))
            if img_w and img_h:
                ratio = img_w / img_h
                if ratio < 1.3:
                    self.picture_cover.set_content_fit(Gtk.ContentFit.CONTAIN)
                else:
                    self.picture_cover.set_content_fit(Gtk.ContentFit.COVER)
        except Exception:
            self.picture_cover.set_content_fit(Gtk.ContentFit.COVER)

    # =========================================================================
    # GESTIÓN DE RUTAS Y ETIQUETA INTELIGENTE DEL DISCO
    # =========================================================================

    def _resolve_portal_path(self, path: Path) -> Path:
        return resolve_portal_path(path)

    def _format_display_path(self, path: Path) -> str:
        real_path = self._resolve_portal_path(path)
        home = Path.home()
        try:
            rel = real_path.relative_to(home)
            return f"~/{rel}"
        except ValueError:
            return str(real_path)

    def _get_current_disc_info(self) -> dict:
        idx = self.dropdown_disc_type.get_selected()
        if 0 <= idx < len(DISC_TYPES):
            return DISC_TYPES[idx]
        return DISC_TYPES[0]

    def _update_cover_spec(self) -> None:
        disc = self._get_current_disc_info()
        if disc["is_dvd"]:
            is_pal = (self.dropdown_tv_standard.get_selected() == 0)
            self.lbl_cover_spec.set_label(
                _("Recommended 1024×576 px (16:9)") if is_pal else _("Recommended 854×480 px (16:9)")
            )
        else:
            self.lbl_cover_spec.set_label(_("Recommended 1920×1080 px (16:9)"))

    def _get_disc_volume_label(self) -> str:
        """
        Genera una etiqueta de volumen inteligente con jerarquía audiófila:
        1. Mismo artista y mismo álbum: 'Artista - Álbum'
        2. Mismo artista y varios álbumes: 'Artista - Mix'
        3. Varios artistas: Nombre de carpeta o 'Various Artists - Mix'
        Limpia espacios/guiones para evitar "___" en VLC.
        """
        import unicodedata

        if self._custom_stem:
            title = self._custom_stem
        elif self.track_paths:
            try:
                first_info = probe_audio(self.track_paths[0])

                distinct_albums = set()
                distinct_artists = set()
                primary_artist = ""

                for p in self.track_paths:
                    try:
                        inf = probe_audio(p)
                        if inf.album:
                            distinct_albums.add(inf.album.strip().lower())
                        if inf.artist:
                            clean_art = inf.artist.strip()
                            distinct_artists.add(clean_art.lower())
                            if not primary_artist:
                                primary_artist = clean_art
                    except Exception:
                        pass

                is_compilation = (len(distinct_albums) > 1 or len(distinct_artists) > 1)

                if is_compilation:
                    parent_name = self.track_paths[0].parent.name
                    generic_dirs = {"music", "música", "descargas", "downloads", "desktop", "escritorio", "home"}
                    if parent_name.lower() not in generic_dirs:
                        title = parent_name
                    else:
                        title = "Various Artists - Mix"
                elif len(distinct_albums) > 1:
                    artist = primary_artist or "Artist"
                    title = f"{artist} - Mix"
                else:
                    if first_info.album:
                        title = f"{first_info.artist} - {first_info.album}" if first_info.artist else first_info.album
                    else:
                        title = self.track_paths[0].parent.name

            except Exception:
                title = self.track_paths[0].parent.name
        else:
            disc = self._get_current_disc_info()
            return "DVD_AUDIO" if disc["is_dvd"] else "BLURAY_AUDIO"

        if not title:
            disc = self._get_current_disc_info()
            return "DVD_AUDIO" if disc["is_dvd"] else "BLURAY_AUDIO"

        # Normalización ASCII y limpieza de " - " para evitar "___" en VLC
        nfkd = unicodedata.normalize('NFKD', title)
        ascii_text = nfkd.encode('ASCII', 'ignore').decode('ASCII')

        import re
        clean = ascii_text.replace(" - ", "_").replace("-", "_")
        clean = re.sub(r'[^A-Za-z0-9_]+', '_', clean)
        clean = re.sub(r'_+', '_', clean).strip('_')

        return clean[:30] if clean else "HIRES_AUDIO"

    def _update_auto_destination(self) -> None:
        self._overwrite_confirmed_by_picker = False
        if self._custom_dir is not None or self._custom_stem is not None:
            base_dir = self._custom_dir if self._custom_dir else Path.home()
        elif self.track_paths:
            album_dir = self._resolve_portal_path(self.track_paths[0]).parent
            music_dir = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
            fallback_dir = Path(music_dir) if (music_dir and Path(music_dir).is_dir()) else Path.home()
            base_dir = album_dir if os.access(album_dir, os.W_OK) else fallback_dir
        else:
            self.destination_path = None
            self.lbl_dest_sub.set_label(_("Not selected"))
            return

        disc = self._get_current_disc_info()
        is_dvd = disc["is_dvd"]
        is_iso = (self.dropdown_output_format.get_selected() == 0)

        vol_name = self._get_disc_volume_label()

        if self._custom_stem:
            name = f"{self._custom_stem}.iso" if is_iso else self._custom_stem
        else:
            if is_iso:
                name = f"{vol_name}.iso"
            else:
                name = "DVD_DISC" if is_dvd else "BD_DISC"

        self.destination_path = base_dir / name
        self.lbl_dest_sub.set_label(self._format_display_path(self.destination_path))

    def _validate_state(self, is_overflow: bool = False) -> bool:
        has_tracks = len(self.track_paths) > 0
        has_destination = bool(self.destination_path)
        can_build = has_tracks and has_destination and (not is_overflow)
        self.btn_create_disc.set_sensitive(can_build)
        return can_build

    def show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        self.toast_overlay.add_toast(toast)

    # =========================================================================
    # DRAG & DROP EXTERNO Y PISTAS DE AUDIO
    # =========================================================================

    def _on_ext_enter(self, target, x, y, widget):
        widget.add_css_class("drop-target-active")
        return Gdk.DragAction.COPY

    def _on_ext_leave(self, target, widget):
        widget.remove_css_class("drop-target-active")

    def _on_ext_audio_drop(self, target, value, x, y) -> bool:
        self.stack_tracks.remove_css_class("drop-target-active")
        if not isinstance(value, Gdk.FileList):
            return False

        added = 0
        for gf in value.get_files():
            raw = gf.get_path()
            if not raw:
                continue
            p = self._resolve_portal_path(Path(raw))
            if p.is_dir():
                for child in sorted(p.iterdir(), key=lambda c: c.name.lower()):
                    if child.is_file() and child.suffix.lower() in AUDIO_EXTS:
                        self.track_paths.append(child)
                        added += 1
            elif p.is_file() and p.suffix.lower() in AUDIO_EXTS:
                self.track_paths.append(p)
                added += 1

        if added == 0:
            self.show_toast(_("No compatible audio tracks found."))
            return False

        self._update_auto_destination()
        self.update_tracks_ui()
        self.update_capacity()
        return True

    def _apply_cover_path(self, path: Path) -> None:
        self.cover_path = self._resolve_portal_path(path)
        display_str = self._format_display_path(self.cover_path)
        self.row_cover.set_subtitle(GLib.markup_escape_text(display_str))

        self._update_picture_content_fit()
        gfile = Gio.File.new_for_path(str(self.cover_path))
        self.picture_cover.set_file(gfile)
        self.box_cover_placeholder.set_visible(False)
        self.btn_clear_cover.set_visible(True)

    def _on_ext_cover_drop(self, target, value, x, y) -> bool:
        self.frame_cover.remove_css_class("drop-target-active")
        if not isinstance(value, Gdk.FileList):
            return False

        for gf in value.get_files():
            raw = gf.get_path()
            if not raw:
                continue
            p = self._resolve_portal_path(Path(raw))
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                self._apply_cover_path(p)
                return True

        self.show_toast(_("Invalid format for cover (use PNG, JPG, or WEBP)."))
        return False

    def on_disc_type_changed(self, dropdown, *args) -> None:
        disc = self._get_current_disc_info()
        is_dvd = disc["is_dvd"]
        cur_output_idx = self.dropdown_output_format.get_selected()
        if cur_output_idx not in (0, 1):
            cur_output_idx = 0

        self.row_tv_standard.set_visible(is_dvd)

        if is_dvd:
            if self.dropdown_sample_rate.get_model() != self.dvd_rates_model:
                self.dropdown_sample_rate.set_model(self.dvd_rates_model)
            if self.dropdown_output_format.get_model() != self.dvd_output_model:
                self.dropdown_output_format.set_model(self.dvd_output_model)
                self.dropdown_output_format.set_selected(cur_output_idx)
            self.btn_create_disc.set_label(_("Create DVD"))
        else:
            if self.dropdown_sample_rate.get_model() != self.bd_rates_model:
                self.dropdown_sample_rate.set_model(self.bd_rates_model)
            if self.dropdown_output_format.get_model() != self.bd_output_model:
                self.dropdown_output_format.set_model(self.bd_output_model)
                self.dropdown_output_format.set_selected(cur_output_idx)
            self.btn_create_disc.set_label(_("Create Blu-ray"))

        self._update_cover_spec()
        self._update_auto_destination()
        self.update_capacity()

    def on_output_format_changed(self, dropdown, *args) -> None:
        if dropdown.get_selected() in (0, 1):
            self._update_auto_destination()

    def on_add_tracks_clicked(self, button) -> None:
        dialog = Gtk.FileDialog.new()
        dialog.set_title(_("Select Hi-Res Audio Tracks"))
        dialog.set_accept_label(_("Add"))

        filter_audio = Gtk.FileFilter()
        filter_audio.set_name(_("Hi-Res Audio (FLAC, WAV, ALAC, DSD)"))
        for ext in AUDIO_EXTS:
            filter_audio.add_pattern(f"*{ext}")

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_audio)
        dialog.set_filters(filters)
        dialog.set_modal(True)
        dialog.open_multiple(self, None, self.on_tracks_selected_finish)

    def on_tracks_selected_finish(self, dialog, result) -> None:
        try:
            files = dialog.open_multiple_finish(result)
            if files:
                for i in range(files.get_n_items()):
                    path = self._resolve_portal_path(Path(files.get_item(i).get_path()))
                    self.track_paths.append(path)
                self._update_auto_destination()
                self.update_tracks_ui()
                self.update_capacity()
        except GLib.Error as e:
            if not e.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                print(f"[ERROR]: {e.message}")

    def on_clear_tracks_clicked(self, button) -> None:
        if not self.track_paths:
            return
        self._undo_tracks = list(self.track_paths)
        self.track_paths.clear()
        self._update_auto_destination()
        self.update_tracks_ui()
        self.update_capacity()

        toast = Adw.Toast.new(_("Tracklist cleared"))
        toast.set_button_label(_("Undo"))
        toast.connect("button-clicked", self._on_undo_clear_tracks)
        self.toast_overlay.add_toast(toast)

    def _on_undo_clear_tracks(self, toast) -> None:
        if not self._undo_tracks:
            return
        self.track_paths = list(self._undo_tracks)
        self._undo_tracks.clear()
        self._update_auto_destination()
        self.update_tracks_ui()
        self.update_capacity()

    def update_tracks_ui(self) -> None:
        self.btn_clear_tracks.set_visible(len(self.track_paths) > 0)

        while True:
            child = self.list_tracks_box.get_first_child()
            if not child:
                break
            self.list_tracks_box.remove(child)

        if not self.track_paths:
            self.stack_tracks.set_visible_child_name("empty")
            return

        self.stack_tracks.set_visible_child_name("list")
        for idx, track in enumerate(self.track_paths):
            title_str = f"{idx + 1}. {track.name}"
            try:
                info = probe_audio(track)
                mins = int(info.duration_sec // 60)
                secs = int(info.duration_sec % 60)
                rate_khz = f"{info.sample_rate / 1000:g} kHz"
                fmt_name = track.suffix.lstrip(".").upper() or info.codec_name.upper()

                meta_parts = []
                if info.artist and info.album:
                    meta_parts.append(f"{info.artist} - {info.album}")
                elif info.artist or info.album:
                    meta_parts.append(info.artist or info.album)
                meta_parts.append(f"{mins:02d}:{secs:02d}")
                music_line = " • ".join(meta_parts)

                # Línea 2: Información técnica audiófila en dorado premium
                if info.bits_per_sample and info.bits_per_sample < 24:
                    tech_line = f"{fmt_name} • <span foreground='#e5a83b'><b>{rate_khz} / {info.bits_per_sample}-bit ➔ 24-bit</b></span>"
                elif info.bits_per_sample:
                    tech_line = f"{fmt_name} • <span foreground='#e5a83b'><b>{rate_khz} / {info.bits_per_sample}-bit</b></span>"
                else:
                    tech_line = f"{fmt_name} • <span foreground='#e5a83b'><b>{rate_khz}</b></span>"

                sub_str = f"{GLib.markup_escape_text(music_line)}\n{tech_line}"
            except Exception:
                sub_str = GLib.markup_escape_text(track.suffix.lstrip(".").upper())

            safe_title = GLib.markup_escape_text(title_str)

            row = Adw.ActionRow()
            row.set_title(safe_title)
            row.set_subtitle(sub_str)
            row.set_subtitle_lines(2)
            row.set_cursor_from_name("grab")

            drag_icon = Gtk.Image.new_from_icon_name("list-drag-handle-symbolic")
            drag_icon.add_css_class("dim-label")
            drag_icon.set_valign(Gtk.Align.CENTER)
            row.add_prefix(drag_icon)

            drag_source = Gtk.DragSource.new()
            drag_source.set_actions(Gdk.DragAction.MOVE)
            drag_source.connect("prepare", self._on_track_drag_prepare, idx)
            drag_source.connect("drag-begin", self._on_track_drag_begin, row, safe_title, sub_str)
            drag_source.connect("drag-end", self._on_track_drag_end, row)
            drag_source.connect("drag-cancel", self._on_track_drag_cancel, row)
            row.add_controller(drag_source)

            drop_target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
            drop_target.connect("enter", self._on_track_drag_enter, row)
            drop_target.connect("leave", self._on_track_drag_leave, row)
            drop_target.connect("drop", self._on_track_drop, idx, row)
            row.add_controller(drop_target)

            del_btn = Gtk.Button(icon_name="user-trash-symbolic")
            del_btn.add_css_class("flat")
            del_btn.set_valign(Gtk.Align.CENTER)
            del_btn.set_cursor_from_name("default")
            del_btn.connect("clicked", lambda _, i=idx: self.remove_track(i))
            row.add_suffix(del_btn)
            self.list_tracks_box.append(row)

    def _on_track_drag_prepare(self, source, x, y, src_idx: int):
        val = GObject.Value(GObject.TYPE_STRING, f"track:{src_idx}")
        return Gdk.ContentProvider.new_for_value(val)

    def _on_track_drag_begin(self, source, drag, row, safe_title: str, sub_str: str):
        row.set_cursor_from_name("grabbing")
        preview = Adw.ActionRow()
        preview.set_title(safe_title)
        preview.set_subtitle(sub_str)
        preview.set_subtitle_lines(2)
        preview.set_size_request(row.get_width(), row.get_height())
        preview.add_css_class("card")
        icon = Gtk.Image.new_from_icon_name("list-drag-handle-symbolic")
        icon.add_css_class("dim-label")
        icon.set_valign(Gtk.Align.CENTER)
        preview.add_prefix(icon)

        drag_widget = Gtk.DragIcon.get_for_drag(drag)
        drag_widget.set_child(preview)
        drag_widget.set_cursor_from_name("grabbing")

    def _on_track_drag_end(self, source, drag, delete_data, row):
        row.set_cursor_from_name("grab")

    def _on_track_drag_cancel(self, source, drag, reason, row):
        row.set_cursor_from_name("grab")
        return False

    def _on_track_drag_enter(self, target, x, y, row):
        row.add_css_class("drop-hover")
        return Gdk.DragAction.MOVE

    def _on_track_drag_leave(self, target, row):
        row.remove_css_class("drop-hover")

    def _on_track_drop(self, target, value, x, y, dst_idx: int, row) -> bool:
        row.remove_css_class("drop-hover")
        row.set_cursor_from_name("grab")
        if not isinstance(value, str) or not value.startswith("track:"):
            return False
        src_idx = int(value.split(":", 1)[1])
        if src_idx == dst_idx or not (0 <= src_idx < len(self.track_paths)):
            return False
        item = self.track_paths.pop(src_idx)
        self.track_paths.insert(dst_idx, item)
        self.update_tracks_ui()
        return True

    def remove_track(self, index: int) -> None:
        if 0 <= index < len(self.track_paths):
            self.track_paths.pop(index)
            self._update_auto_destination()
            self.update_tracks_ui()
            self.update_capacity()

    def on_pick_cover_clicked(self, button) -> None:
        dialog = Gtk.FileDialog.new()
        dialog.set_title(_("Select Cover Image"))
        dialog.set_accept_label(_("Select"))

        filter_img = Gtk.FileFilter()
        filter_img.set_name(_("Images (PNG, JPG, WEBP)"))
        for ext in IMAGE_EXTS:
            filter_img.add_pattern(f"*{ext}")

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filter_img)
        dialog.set_filters(filters)
        dialog.set_modal(True)
        dialog.open(self, None, self.on_cover_selected_finish)

    def on_cover_selected_finish(self, dialog, result) -> None:
        try:
            file = dialog.open_finish(result)
            if file:
                self._apply_cover_path(Path(file.get_path()))
        except GLib.Error as e:
            if not e.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                print(f"[ERROR]: {e.message}")

    def on_clear_cover_clicked(self, button) -> None:
        self.cover_path = None
        self.picture_cover.set_filename(None)
        self.row_cover.set_subtitle(_("Not selected"))
        self.box_cover_placeholder.set_visible(True)
        self.btn_clear_cover.set_visible(False)

    def on_pick_destination_clicked(self, button) -> None:
        dialog = Gtk.FileDialog.new()
        is_iso = (self.dropdown_output_format.get_selected() == 0)

        if is_iso:
            dialog.set_title(_("Save ISO Image"))
            dialog.set_accept_label(_("Save"))
            disc = self._get_current_disc_info()
            default_name = "dvd_audio.iso" if disc["is_dvd"] else "bluray_audio.iso"
            initial_name = self.destination_path.name if self.destination_path else default_name
            dialog.set_initial_name(initial_name)

            filter_iso = Gtk.FileFilter()
            filter_iso.set_name(_("ISO Disc Image (*.iso)"))
            filter_iso.add_pattern("*.iso")
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(filter_iso)
            dialog.set_filters(filters)

            dialog.save(self, None, self.on_destination_selected_finish)
        else:
            dialog.set_title(_("Select Destination Folder"))
            dialog.set_accept_label(_("Select Folder"))
            dialog.select_folder(self, None, self.on_folder_selected_finish)

    def on_destination_selected_finish(self, dialog, result) -> None:
        try:
            file = dialog.save_finish(result)
            if file:
                chosen = self._resolve_portal_path(Path(file.get_path()))
                self._custom_dir = chosen.parent
                self._custom_stem = None if chosen.name in DEFAULT_NAMES else chosen.stem
                self.destination_path = chosen
                self._overwrite_confirmed_by_picker = True
                self.lbl_dest_sub.set_label(self._format_display_path(self.destination_path))
                self.update_capacity()
        except GLib.Error as e:
            if not e.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                print(f"[ERROR]: {e.message}")

    def on_folder_selected_finish(self, dialog, result) -> None:
        try:
            file = dialog.select_folder_finish(result)
            if file:
                self._custom_dir = self._resolve_portal_path(Path(file.get_path()))
                self._update_auto_destination()
                self.update_capacity()
        except GLib.Error as e:
            if not e.matches(Gtk.DialogError.quark(), Gtk.DialogError.DISMISSED):
                print(f"[ERROR]: {e.message}")

    def update_capacity(self) -> None:
        disc = self._get_current_disc_info()
        is_dvd = disc["is_dvd"]
        total_cap_mb = disc["cap_mb"]
        safe_cap_mb = total_cap_mb * 0.95
        sr_idx = self.dropdown_sample_rate.get_selected()

        if is_dvd:
            rate = 48000 if sr_idx == 1 else 96000
        else:
            rate = 192000 if sr_idx == 0 else (96000 if sr_idx == 1 else 48000)

        total_secs = 0.0
        for p in self.track_paths:
            try:
                total_secs += probe_audio(p).duration_sec
            except Exception:
                pass

        if total_secs > 0:
            if is_dvd:
                effective_secs = total_secs + 2.0
                audio_bps = rate * 6
                video_bps = 320_000
                bytes_per_sec = (audio_bps + video_bps) * 1.05
                fixed_overhead_mb = 6.0
            else:
                effective_secs = total_secs + 3.0
                if sr_idx == 0:
                    bytes_per_sec = 2_800_000
                elif sr_idx == 1:
                    bytes_per_sec = 2_200_000
                else:
                    bytes_per_sec = 1_850_000
                fixed_overhead_mb = 15.0

            used_mb = ((effective_secs * bytes_per_sec) / (1024 * 1024)) + fixed_overhead_mb
        else:
            used_mb = 0.0

        pct = min(1.0, used_mb / safe_cap_mb) if safe_cap_mb else 0.0
        mins = int(total_secs // 60)
        secs = int(total_secs % 60)

        used_str = f"{used_mb / 1024:.2f} GB" if used_mb >= 1024 else f"{used_mb:.0f} MB"
        self.row_disc_space.set_subtitle(
            f"{used_str} / {disc['cap_name']} ({pct*100:.1f}%) • {mins:02d}:{secs:02d}"
        )
        self.progress_disc_space.set_fraction(pct)

        is_overflow = (used_mb > safe_cap_mb)
        if is_overflow:
            self.row_disc_space.add_css_class("error")
        else:
            self.row_disc_space.remove_css_class("error")

        self._estimated_mb = used_mb
        self._validate_state(is_overflow=is_overflow)

    # =========================================================================
    # VALIDACIONES PREVIAS Y AUTORÍA
    # =========================================================================

    def _check_required_tools(self, is_dvd: bool, is_iso: bool) -> list[str]:
        missing = []
        if not has_tool("ffmpeg"):
            missing.append(_("FFmpeg (audio and video encoding)"))
        if not has_tool("ffprobe"):
            missing.append(_("FFprobe (audio metadata analysis)"))

        if is_dvd:
            if not has_tool("dvdauthor"):
                missing.append(_("dvdauthor (DVD-Video authoring)"))
        else:
            has_tsmuxer = has_tool("tsmuxer") or (Path.home() / ".local" / "bin" / "tsmuxer").is_file()
            if not has_tsmuxer:
                missing.append(_("tsMuxeR (Blu-ray BDMV muxing)"))

        if is_iso:
            if not (has_tool("mkisofs") or has_tool("genisoimage")):
                missing.append(_("mkisofs or genisoimage (ISO disc image creation)"))

        return missing

    def _show_missing_tools_dialog(self, missing_list: list[str]) -> None:
        items_str = "\n• " + "\n• ".join(missing_list)
        msg = (
            f"{_('The following tools are required on your system to create this disc:')}\n"
            f"{items_str}\n\n"
            f"{_('Please install them via your package manager or place them in ~/.local/bin/')}"
        )
        dialog = Adw.MessageDialog.new(self, _("Required tools not found"), msg)
        dialog.add_response("close", _("Understood"))
        dialog.set_default_response("close")
        dialog.set_close_response("close")
        dialog.present()

    def _check_disk_space(self, is_iso: bool) -> tuple[bool, str]:
        prefs = load_settings()
        custom_temp = prefs.get("temp_dir")

        dest_parent = self._resolve_portal_path(self.destination_path).parent
        if custom_temp and Path(custom_temp).is_dir() and os.access(custom_temp, os.W_OK):
            temp_dir = Path(custom_temp)
        elif "/doc/" not in str(dest_parent) and os.access(dest_parent, os.W_OK):
            temp_dir = dest_parent
        else:
            temp_dir = Path.home() / ".cache" / "hires-br-studio"

        temp_dir.mkdir(parents=True, exist_ok=True)
        dest_parent.mkdir(parents=True, exist_ok=True)

        est_mb = getattr(self, "_estimated_mb", 2000.0) or 2000.0
        temp_needed_mb = est_mb * 1.25
        iso_needed_mb = est_mb if is_iso else 0.0

        try:
            same_drive = (os.stat(temp_dir).st_dev == os.stat(dest_parent).st_dev)
        except Exception:
            same_drive = False

        temp_free_mb = shutil.disk_usage(temp_dir).free / (1024 * 1024)
        dest_free_mb = shutil.disk_usage(dest_parent).free / (1024 * 1024)

        def to_gb(mb: float) -> str:
            return f"{mb / 1024:.2f} GB" if mb >= 1024 else f"{mb:.0f} MB"

        if same_drive:
            total_needed_mb = temp_needed_mb + iso_needed_mb
            if dest_free_mb < total_needed_mb:
                msg = (
                    f"{_('Insufficient free disk space:')}\n\n"
                    f"• {_('Approximate space required:')} {to_gb(total_needed_mb)}\n"
                    f"• {_('Currently available space:')} {to_gb(dest_free_mb)}\n\n"
                    f"{_('Please free up disk space or choose another destination folder.')}"
                )
                return False, msg
        else:
            if temp_free_mb < temp_needed_mb:
                msg = (
                    f"{_('Insufficient space in temporary folder')} ({self._format_display_path(temp_dir)}):\n\n"
                    f"• {_('Required for processing:')} {to_gb(temp_needed_mb)}\n"
                    f"• {_('Available on that drive:')} {to_gb(temp_free_mb)}"
                )
                return False, msg
            if is_iso and dest_free_mb < iso_needed_mb:
                msg = (
                    f"{_('Insufficient space in destination folder')} ({self._format_display_path(dest_parent)}):\n\n"
                    f"• {_('Required for ISO image:')} {to_gb(iso_needed_mb)}\n"
                    f"• {_('Available on that drive:')} {to_gb(dest_free_mb)}"
                )
                return False, msg

        return True, ""

    def on_create_disc_clicked(self, button) -> None:
        if not self.track_paths:
            self.show_toast(_("Add at least one audio track."))
            return

        disc = self._get_current_disc_info()
        is_dvd = disc["is_dvd"]
        sr_idx = self.dropdown_sample_rate.get_selected()
        is_iso = (self.dropdown_output_format.get_selected() == 0)
        tv_standard = "pal" if self.dropdown_tv_standard.get_selected() == 0 else "ntsc"

        # 1. Comprobar herramientas externas
        missing_tools = self._check_required_tools(is_dvd, is_iso)
        if missing_tools:
            self._show_missing_tools_dialog(missing_tools)
            return

        # 2. Comprobar espacio en disco disponible
        space_ok, space_error_msg = self._check_disk_space(is_iso)
        if not space_ok:
            dialog_space = Adw.MessageDialog.new(
                self, _("Insufficient disk space"), space_error_msg
            )
            dialog_space.add_response("close", _("Understood"))
            dialog_space.set_default_response("close")
            dialog_space.set_close_response("close")
            dialog_space.present()
            return

        if is_dvd:
            rate = 48000 if sr_idx == 1 else 96000
            disc_label = _("Audio DVD 24-bit")
        else:
            rate = 192000 if sr_idx == 0 else (96000 if sr_idx == 1 else 48000)
            disc_label = _("Blu-ray Audio 24-bit")

        loudnorm = self.switch_loudnorm.get_active()

        # 3. Confirmación si el destino ya existe (solo si no fue verificado en "Examinar...")
        if self.destination_path.exists() and not getattr(self, "_overwrite_confirmed_by_picker", False):
            dialog_exist = Adw.MessageDialog.new(
                self,
                _("Destination already exists"),
                _("An ISO file or folder already exists at:\n{}\n\nDo you want to replace it?").format(
                    self._format_display_path(self.destination_path)
                ),
            )
            dialog_exist.add_response("cancel", _("Cancel"))
            dialog_exist.add_response("overwrite", _("Replace"))
            dialog_exist.set_response_appearance("overwrite", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog_exist.set_default_response("cancel")

            def on_response(dlg, resp):
                dlg.destroy()
                if resp == "overwrite":
                    if not is_iso and self.destination_path.is_dir():
                        shutil.rmtree(self.destination_path, ignore_errors=True)
                    self._proceed_with_creation(is_dvd, rate, loudnorm, is_iso, tv_standard, disc_label)

            dialog_exist.connect("response", on_response)
            dialog_exist.present()
            return

        self._overwrite_confirmed_by_picker = False
        self._proceed_with_creation(is_dvd, rate, loudnorm, is_iso, tv_standard, disc_label)

    def _proceed_with_creation(self, is_dvd, rate, loudnorm, is_iso, tv_standard, disc_label) -> None:
        reset_cancel_state()
        self.btn_create_disc.set_sensitive(False)

        # Título formateado gramaticalmente según cada idioma (ej: "Creando Audio DVD 24-bit" / "Audio DVD 24-bit を作成中")
        disc_title = _("Creating {}").format(disc_label)

        self.progress_window = Gtk.Window(
            title=disc_title,
            transient_for=self,
            modal=True,
            resizable=False,
            default_width=440,
            default_height=210,
        )
        self.progress_window.set_deletable(False)

        key_ctrl = Gtk.EventControllerKey.new()

        def on_key_pressed(controller, keyval, keycode, state):
            if keyval in (Gdk.KEY_Escape, Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
                return True
            return False

        key_ctrl.connect("key-pressed", on_key_pressed)
        self.progress_window.add_controller(key_ctrl)

        box_outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box_outer.add_css_class("modal-dialog-box")
        box_outer.add_css_class("card")

        self.modal_stack = Gtk.Stack()
        self.modal_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        # Vista de progreso
        box_progress = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        lbl_p_title = Gtk.Label(label=disc_title)
        lbl_p_title.add_css_class("title-3")
        lbl_p_title.set_xalign(0.5)

        self.modal_progress = Gtk.ProgressBar()
        self.modal_progress.set_pulse_step(0.02)

        self.lbl_modal_status = Gtk.Label(label=_("Starting master preparation…"))
        self.lbl_modal_status.add_css_class("caption")
        self.lbl_modal_status.add_css_class("dim-label")
        self.lbl_modal_status.set_xalign(0.5)
        self.lbl_modal_status.set_ellipsize(3)

        btn_ask_cancel = Gtk.Button(label=_("Cancel"))
        btn_ask_cancel.set_halign(Gtk.Align.CENTER)
        btn_ask_cancel.set_margin_top(6)
        btn_ask_cancel.connect("clicked", lambda *_: self.modal_stack.set_visible_child_name("confirm"))

        box_progress.append(lbl_p_title)
        box_progress.append(self.modal_progress)
        box_progress.append(self.lbl_modal_status)
        box_progress.append(btn_ask_cancel)

        # Vista de confirmación de cancelación
        box_confirm = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        lbl_c_title = Gtk.Label(label=_("Stop disc creation?"))
        lbl_c_title.add_css_class("title-3")
        lbl_c_title.set_xalign(0.5)

        lbl_c_sub = Gtk.Label(
            label=_("If you cancel now, progress will be lost and temporary files will be cleaned up.")
        )
        lbl_c_sub.add_css_class("caption")
        lbl_c_sub.add_css_class("dim-label")
        lbl_c_sub.set_wrap(True)
        lbl_c_sub.set_justify(Gtk.Justification.CENTER)

        box_confirm_btns = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=10, halign=Gtk.Align.CENTER
        )
        btn_resume = Gtk.Button(label=_("Continue Processing"))
        btn_resume.add_css_class("suggested-action")
        btn_resume.connect("clicked", lambda *_: self.modal_stack.set_visible_child_name("progress"))

        btn_confirm_cancel = Gtk.Button(label=_("Yes, Cancel"))
        btn_confirm_cancel.add_css_class("destructive-action")
        btn_confirm_cancel.connect("clicked", self._on_confirm_abort)

        box_confirm_btns.append(btn_resume)
        box_confirm_btns.append(btn_confirm_cancel)

        box_confirm.append(lbl_c_title)
        box_confirm.append(lbl_c_sub)
        box_confirm.append(box_confirm_btns)

        self.modal_stack.add_named(box_progress, "progress")
        self.modal_stack.add_named(box_confirm, "confirm")
        box_outer.append(self.modal_stack)

        self.progress_window.set_child(box_outer)
        self.modal_stack.set_visible_child_name("progress")

        self._pulse_timer_id = GLib.timeout_add(80, self._do_pulse)
        self.progress_window.present()

        self._active_thread = threading.Thread(
            target=self.run_process,
            args=(is_dvd, rate, loudnorm, is_iso, tv_standard),
            daemon=True,
        )
        self._active_thread.start()

    def _do_pulse(self) -> bool:
        if getattr(self, "progress_window", None) is not None:
            self.modal_progress.pulse()
            return True
        return False

    def _stop_progress_timer(self) -> None:
        tid = getattr(self, "_pulse_timer_id", 0)
        if tid:
            GLib.source_remove(tid)
            self._pulse_timer_id = 0

    def _close_progress_dialog(self) -> None:
        self._stop_progress_timer()
        win = getattr(self, "progress_window", None)
        if win is not None:
            self.progress_window = None
            win.destroy()

    def _set_stage_progress(self, target_frac: float, status_text: str) -> bool:
        if getattr(self, "progress_window", None) is None:
            return False
        self.lbl_modal_status.set_label(status_text)
        return False

    def _on_confirm_abort(self, button) -> None:
        self._close_progress_dialog()
        cancel_current_process()
        self.btn_create_disc.set_sensitive(True)
        self.update_capacity()

    def run_process(self, is_dvd: bool, rate: int, loudnorm: bool, is_iso: bool, tv_standard: str = "ntsc") -> None:
        tmp_dir_ctx = None
        work_dir = None

        prefs = load_settings()
        lufs_map = {0: -23.0, 1: -18.0, 2: -14.0}
        target_lufs = lufs_map.get(prefs.get("target_lufs", 0), -23.0)
        threads_map = {0: 0, 1: 2, 2: 4, 3: 8}
        threads = threads_map.get(prefs.get("cpu_threads", 0), 0)
        auto_clean = prefs.get("auto_clean_temp", True)
        notify = prefs.get("notify_on_finish", True)

        try:
            if is_iso:
                user_temp = prefs.get("temp_dir")
                dest_parent = self._resolve_portal_path(self.destination_path).parent
                if user_temp and Path(user_temp).is_dir() and os.access(user_temp, os.W_OK):
                    work_root = Path(user_temp)
                elif "/doc/" not in str(dest_parent) and os.access(dest_parent, os.W_OK):
                    work_root = dest_parent
                else:
                    work_root = Path.home() / ".cache" / "hires-br-studio"

                work_root.mkdir(parents=True, exist_ok=True)
                tmp_dir_ctx = tempfile.TemporaryDirectory(prefix=".hires_work_", dir=work_root)
                work_dir = Path(tmp_dir_ctx.name)
                self._execute_build(
                    work_dir, is_dvd, rate, loudnorm, is_iso=True,
                    tv_standard=tv_standard, target_lufs=target_lufs,
                    threads=threads, keep_temp=(not auto_clean),
                )
            else:
                self.destination_path.mkdir(parents=True, exist_ok=True)
                work_dir = self.destination_path
                self._execute_build(
                    work_dir, is_dvd, rate, loudnorm, is_iso=False,
                    tv_standard=tv_standard, target_lufs=target_lufs,
                    threads=threads, keep_temp=(not auto_clean),
                )

            GLib.idle_add(self.on_process_finished, self.destination_path, is_iso, notify)

        except (InterruptedError, Exception) as exc:
            if is_iso and self.destination_path.is_file():
                self.destination_path.unlink(missing_ok=True)
            elif not is_iso and work_dir and work_dir.is_dir():
                for sub in (".tmp", "tmp", "VIDEO_TS", "AUDIO_TS", "BDMV", "CERTIFICATE"):
                    shutil.rmtree(work_dir / sub, ignore_errors=True)
                try:
                    if not any(work_dir.iterdir()):
                        work_dir.rmdir()
                except OSError:
                    pass

            if isinstance(exc, InterruptedError):
                GLib.idle_add(self.on_process_cancelled)
            else:
                GLib.idle_add(self.on_process_error, str(exc))

        finally:
            if tmp_dir_ctx is not None and auto_clean:
                try:
                    tmp_dir_ctx.cleanup()
                except Exception:
                    pass

    def _get_fallback_app_icon(self, work_dir: Path) -> Path | None:
        """
        Crea un lienzo 1080p (1920x1080) negro puro con el logo centrado a 400px
        con máxima nitidez para que la TV no lo estire a toda la pantalla.
        """
        candidate_paths = [
            Path("/app/share/icons/hicolor/scalable/apps/io.github.marcopcabrera.HiResBRStudio.svg"),
            Path(sys.prefix) / "share" / "icons" / "hicolor" / "scalable" / "apps" / "io.github.marcopcabrera.HiResBRStudio.svg",
            Path(__file__).resolve().parent.parent / "data" / "icons" / "hicolor" / "scalable" / "apps" / "io.github.marcopcabrera.HiResBRStudio.svg",
            Path("data/icons/hicolor/scalable/apps/io.github.marcopcabrera.HiResBRStudio.svg"),
        ]

        icon_svg = next((p for p in candidate_paths if p.is_file()), None)
        if not icon_svg:
            return None

        try:
            out_png = work_dir / "default_app_cover.png"

            # 1. Crear un lienzo Full HD (1920x1080) de negro puro
            canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 1920, 1080)
            canvas.fill(0x00000000)

            # 2. TAMAÑO DEL LOGO: 400x400 píxeles nítidos
            logo_size = 400
            logo_pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon_svg), logo_size, logo_size, True)

            # 3. Centrar el logo en el lienzo
            x_pos = (1920 - logo_pixbuf.get_width()) // 2
            y_pos = (1080 - logo_pixbuf.get_height()) // 2

            # 4. Estampar el logo sobre el fondo negro conservando transparencias
            logo_pixbuf.composite(
                canvas,
                x_pos, y_pos,
                logo_pixbuf.get_width(), logo_pixbuf.get_height(),
                x_pos, y_pos,
                1.0, 1.0,
                GdkPixbuf.InterpType.BILINEAR,
                255,
            )

            canvas.savev(str(out_png), "png", [], [])
            return out_png if out_png.is_file() else None
        except Exception as e:
            print(f"[AVISO] No se pudo renderizar el logo por defecto: {e}")
            return None

    def _execute_build(
        self,
        work_dir: Path,
        is_dvd: bool,
        rate: int,
        loudnorm: bool,
        is_iso: bool,
        tv_standard: str = "ntsc",
        target_lufs: float = -23.0,
        threads: int = 0,
        keep_temp: bool = False,
    ) -> None:
        """
        Ejecuta el pipeline de autoría de audio 24-bit en segundo plano,
        empaquetando la estructura de carpetas y generando la imagen ISO final.
        """
        def report(frac: float, text: str) -> None:
            GLib.idle_add(self._set_stage_progress, frac, text)

        # 1. Copiar carátula si existe, o usar el logo oficial como portada de respaldo
        final_cover_path = None
        if self.cover_path:
            resolved_cover = self._resolve_portal_path(self.cover_path)
            if resolved_cover.is_file():
                local_cover = work_dir / f"cover_source{resolved_cover.suffix}"
                shutil.copy2(resolved_cover, local_cover)
                final_cover_path = local_cover
        else:
            final_cover_path = self._get_fallback_app_icon(work_dir)

        GLib.idle_add(self._set_stage_progress, 0.0, _("Starting track encoding…"))

        disc_vol_label = self._get_disc_volume_label()

        if is_dvd:
            res = build_dvd_24bit_disc(
                self.track_paths,
                work_dir,
                sample_rate=rate,
                tv_standard=tv_standard,
                cover_image=final_cover_path,
                loudnorm=loudnorm,
                target_lufs=target_lufs,
                threads=threads,
                keep_temp=keep_temp,
                progress_cb=report,
            )
            if is_iso:
                GLib.idle_add(self._set_stage_progress, 0.85, _("Packaging ISO image…"))
                build_dvd_iso(res.disc_root, self.destination_path, disc_vol_label)
        else:
            res = build_bluray_24bit_disc(
                self.track_paths,
                work_dir,
                sample_rate=rate,
                cover_image=final_cover_path,
                loudnorm=loudnorm,
                target_lufs=target_lufs,
                threads=threads,
                keep_temp=keep_temp,
                progress_cb=report,
            )
            if is_iso:
                GLib.idle_add(self._set_stage_progress, 0.85, _("Packaging ISO image…"))
                build_bluray_iso(res.disc_root, self.destination_path, disc_vol_label)

        GLib.idle_add(self._set_stage_progress, 1.0, _("Finished!"))

    def on_process_finished(self, final_path: Path, is_iso: bool, notify: bool = True) -> None:
        self._close_progress_dialog()
        self.update_capacity()
        msg = (
            _("ISO created: {}").format(final_path.name)
            if is_iso
            else _("Structure ready in: {}").format(final_path.name)
        )
        self.show_toast(msg)

        if notify:
            app = self.get_application()
            if app:
                try:
                    notif = Gio.Notification.new("Hi-Res BR Studio")
                    notif.set_body(f"{_('Disc created successfully!')}\n{final_path.name}")
                    notif.set_icon(Gio.ThemedIcon.new("io.github.marcopcabrera.HiResBRStudio"))
                    app.send_notification("disc-created", notif)
                except Exception:
                    pass

    def on_process_cancelled(self) -> None:
        reset_cancel_state()
        self._close_progress_dialog()
        self.update_capacity()
        self.show_toast(_("Operation cancelled. Temporary files removed."))

    def on_process_error(self, err_msg: str) -> None:
        reset_cancel_state()
        self._close_progress_dialog()
        self.update_capacity()
        self.show_toast(f"{_('Error:')} {err_msg}")
        print(f"[ERROR]: {err_msg}")

    # =========================================================================
    # ATAJOS DE TECLADO GLOBALES
    # =========================================================================

    def _on_main_window_key_pressed(self, controller, keyval, keycode, state) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)

        if keyval == Gdk.KEY_F1:
            self.on_shortcuts_action(None, None)
            return True

        if not ctrl:
            return False

        lower_key = Gdk.keyval_to_lower(keyval)

        if lower_key == Gdk.KEY_o:
            self.on_add_tracks_clicked(None)
            return True

        elif lower_key == Gdk.KEY_i:
            self.on_pick_cover_clicked(None)
            return True

        elif lower_key == Gdk.KEY_d:
            self.on_pick_destination_clicked(None)
            return True

        elif lower_key == Gdk.KEY_BackSpace:
            if self.track_paths:
                self.on_clear_tracks_clicked(None)
            return True

        elif lower_key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.btn_create_disc.get_sensitive():
                self.on_create_disc_clicked(None)
            return True

        elif lower_key == Gdk.KEY_comma:
            self.on_preferences_action(None, None)
            return True

        elif lower_key in (
            Gdk.KEY_question,
            Gdk.KEY_apostrophe,
            Gdk.KEY_questiondown,
            Gdk.KEY_slash,
            Gdk.KEY_F1,
        ):
            self.on_shortcuts_action(None, None)
            return True

        elif lower_key == Gdk.KEY_q:
            self.close()
            return True

        return False
