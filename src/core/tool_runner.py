# tool_runner.py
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

import os
from pathlib import Path
import shutil
import subprocess
from typing import Callable


# =============================================================================
# ESTADO GLOBAL DE EJECUCIÓN Y CANCELACIÓN
# =============================================================================

CURRENT_SUBPROCESS: subprocess.Popen | None = None
CANCEL_REQUESTED: bool = False


# =============================================================================
# DETECCIÓN DE ENTORNO SANDBOX Y HERRAMIENTAS DEL SISTEMA
# =============================================================================

def is_flatpak_sandbox() -> bool:
    """
    Determina si la aplicación se está ejecutando aislada dentro de un
    contenedor Flatpak comprobando la existencia del descriptor del sandbox.
    """
    return Path("/.flatpak-info").exists()


def has_tool(name: str) -> bool:
    """
    Comprueba la disponibilidad de un binario de línea de comandos.

    Busca primero en el PATH del entorno actual (/app/bin o sistema nativo).
    Si está dentro de un sandbox Flatpak sin el binario empaquetado internamente,
    consulta al sistema anfitrión mediante `flatpak-spawn --host`.

    Args:
        name: Nombre del ejecutable (ej. 'ffmpeg', 'tsmuxer', 'dvdauthor').

    Returns:
        True si la herramienta existe y es accesible, False en caso contrario.
    """
    if shutil.which(name) is not None:
        return True

    if is_flatpak_sandbox():
        if Path("/app/bin", name).is_file():
            return True
        try:
            proc = subprocess.run(
                ["flatpak-spawn", "--host", "which", name],
                capture_output=True,
                text=True,
            )
            return proc.returncode == 0
        except Exception:
            return False

    return False


# =============================================================================
# CONTROL DE CANCELACIÓN DE SUBPROCESOS
# =============================================================================

def cancel_current_process() -> None:
    """
    Activa la bandera de cancelación y finaliza inmediatamente el subproceso
    externo en ejecución (SIGTERM seguido de SIGKILL para asegurar limpieza).
    """
    global CANCEL_REQUESTED, CURRENT_SUBPROCESS
    CANCEL_REQUESTED = True

    if CURRENT_SUBPROCESS is not None:
        try:
            CURRENT_SUBPROCESS.terminate()
            CURRENT_SUBPROCESS.kill()
        except OSError:
            pass
        CURRENT_SUBPROCESS = None


def reset_cancel_state() -> None:
    """Reinicia los indicadores de cancelación antes de iniciar una nueva autoría."""
    global CANCEL_REQUESTED, CURRENT_SUBPROCESS
    CANCEL_REQUESTED = False
    CURRENT_SUBPROCESS = None


def check_cancelled() -> None:
    """
    Punto de control para abortar tareas largas entre etapas.

    Raises:
        InterruptedError: Si el usuario solicitó detener el proceso actual.
    """
    if CANCEL_REQUESTED:
        raise InterruptedError("Operación cancelada por el usuario.")


# =============================================================================
# EJECUTORES DE COMANDOS (NATIVO Y SANDBOX)
# =============================================================================

def _wrap_cmd(cmd: list[str], env: dict[str, str] | None = None) -> list[str]:
    """
    Adapta un comando para ejecutarse en el host si estamos dentro de Flatpak
    y la herramienta no está empaquetada localmente en /app/bin.

    Propaga mediante `--env` las variables de entorno modificadas que el binario
    anfitrión necesite (ej. VIDEO_FORMAT=PAL/NTSC para dvdauthor).

    Args:
        cmd: Lista de argumentos del comando original.
        env: Diccionario opcional de variables de entorno personalizadas.

    Returns:
        Lista de argumentos lista para pasarse a subprocess.Popen.
    """
    actual_cmd = list(cmd)
    if is_flatpak_sandbox():
        exe_name = Path(cmd[0]).name
        if not Path("/app/bin", exe_name).is_file():
            spawn_cmd = ["flatpak-spawn", "--host"]
            if env:
                for k, v in env.items():
                    if k not in os.environ or os.environ[k] != v:
                        spawn_cmd.append(f"--env={k}={v}")
            spawn_cmd.extend(cmd)
            actual_cmd = spawn_cmd
    return actual_cmd


def run_tool(
    cmd: list[str],
    env: dict[str, str] | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess:
    """
    Ejecuta una herramienta externa de forma síncrona capturando su salida,
    permitiendo interrupción inmediata desde otro hilo mediante `cancel_current_process`.

    Args:
        cmd: Comando y argumentos a ejecutar.
        env: Variables de entorno opcionales para el subproceso.
        check: Si es True, lanza CalledProcessError si el código de salida != 0.

    Returns:
        subprocess.CompletedProcess con stdout, stderr y returncode.

    Raises:
        InterruptedError: Si la operación fue cancelada durante o antes de ejecutarse.
        subprocess.CalledProcessError: Si `check=True` y el binario devuelve error.
    """
    global CURRENT_SUBPROCESS

    check_cancelled()
    actual_cmd = _wrap_cmd(cmd, env)

    proc = subprocess.Popen(
        actual_cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    CURRENT_SUBPROCESS = proc

    stdout, stderr = proc.communicate()
    CURRENT_SUBPROCESS = None

    check_cancelled()

    if check and proc.returncode != 0:
        raise subprocess.CalledProcessError(
            proc.returncode, actual_cmd, output=stdout, stderr=stderr
        )

    return subprocess.CompletedProcess(actual_cmd, proc.returncode, stdout, stderr)


def run_ffmpeg_progress(
    cmd: list[str],
    total_duration_sec: float,
    on_fraction: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess:
    """
    Ejecuta FFmpeg inyectando `-progress pipe:1` para leer el progreso de
    codificación cuadro a cuadro en tiempo real e informar a la barra modal.

    Args:
        cmd: Comando completo de FFmpeg (ej. `['ffmpeg', '-y', ...]`).
        total_duration_sec: Duración estimada total en segundos para calcular %.
        on_fraction: Callback que recibe un float entre 0.0 y 1.0 de progreso.

    Returns:
        subprocess.CompletedProcess con el resultado final de FFmpeg.

    Raises:
        InterruptedError: Si se solicita cancelación mientras FFmpeg procesa.
    """
    global CURRENT_SUBPROCESS

    check_cancelled()

    # Inyectar lectura estructurada de progreso por stdout silenciando estadísticas estándar
    prog_cmd = [cmd[0], "-progress", "pipe:1", "-nostats", *cmd[1:]]
    actual_cmd = _wrap_cmd(prog_cmd)

    proc = subprocess.Popen(
        actual_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    CURRENT_SUBPROCESS = proc
    total_us = max(1.0, total_duration_sec * 1_000_000.0)

    if proc.stdout is not None:
        for line in proc.stdout:
            # Comprobar cancelación en cada actualización de progreso de FFmpeg
            if CANCEL_REQUESTED:
                proc.terminate()
                proc.kill()
                proc.wait()
                CURRENT_SUBPROCESS = None
                raise InterruptedError("Operación cancelada por el usuario.")

            if on_fraction and line.startswith("out_time_us="):
                val = line.split("=", 1)[1].strip()
                try:
                    us = int(val)
                    on_fraction(min(1.0, max(0.0, us / total_us)))
                except ValueError:
                    pass

    stderr = proc.stderr.read() if proc.stderr is not None else ""
    rc = proc.wait()
    CURRENT_SUBPROCESS = None

    check_cancelled()
    return subprocess.CompletedProcess(actual_cmd, rc, "", stderr)
