"""Conservative reply delivery to a verified foreground Codex tmux pane."""

import os
import re
import stat
import subprocess
import uuid
from pathlib import Path

from .discovery import process_environment, open_rollouts


class ReplyError(Exception):
    pass


def validate_message(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ReplyError("Wpisz wiadomość (maksymalnie 4000 znaków).")
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        raise ReplyError("Wiadomość musi być jednowierszowa, bez znaków sterujących.")
    return value


def reply_reason(agent):
    if agent.get("parent"):
        return "Natywny subagent Codexa: odpowiedz przez jego agenta nadrzędnego."
    if not agent.get("pid") or not agent.get("path") or not agent.get("pane"):
        return "Brak jednoznacznego powiązania żywego procesu Codexa z panelem tmux."
    if agent.get("status") != "idle":
        return "Wysyłanie dostępne po zakończeniu bieżącej tury."
    return None


def tmux_call(socket, *args):
    try:
        result = subprocess.run(
            ["tmux", "-S", socket, *args], check=True,
            capture_output=True, text=True, timeout=4,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise ReplyError("Nie udało się wykonać operacji tmux; sprawdź stan panelu.") from error


def verified_target(agent):
    reason = reply_reason(agent)
    if reason:
        raise ReplyError(reason)
    pid, pane = agent["pid"], agent["pane"]
    if not re.fullmatch(r"%[0-9]+", pane):
        raise ReplyError("Nieprawidłowy identyfikator panelu.")
    proc = Path("/proc") / str(pid)
    try:
        if proc.stat().st_uid != os.getuid():
            raise ReplyError("Proces należy do innego użytkownika.")
        env = process_environment(proc)
        argv = (proc / "cmdline").read_bytes().split(b"\0")
        if not any(re.search(rb"(^|/)(codex|codex\.js|codex-[^/]+)$", arg) for arg in argv[:4]):
            raise ReplyError("Proces nie jest już procesem Codexa.")
        if env.get("TMUX_PANE") != pane or agent["path"] not in set(open_rollouts(proc)):
            raise ReplyError("Sesja lub panel zmieniły się; odśwież dashboard.")
        socket = env.get("TMUX", "").rsplit(",", 2)[0]
        info = os.stat(socket)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            raise ReplyError("Nie można zweryfikować gniazda tmux.")
        tty, dead, mode = tmux_call(socket, "display-message", "-p", "-t", pane,
                                   "#{pane_tty}|#{pane_dead}|#{pane_in_mode}").split("|")
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        group, foreground = int(fields[2]), int(fields[5])
        if dead != "0" or mode != "0" or group <= 0 or group != foreground:
            raise ReplyError("Codex nie jest w aktywnym panelu wejściowym.")
        if os.readlink(proc / "fd" / "0") != tty:
            raise ReplyError("Terminal procesu nie odpowiada panelowi tmux.")
    except (OSError, ValueError, IndexError) as error:
        raise ReplyError("Nie można potwierdzić aktywnego panelu Codexa.") from error
    return socket, pane


def send_reply(agent, message):
    message = validate_message(message)
    socket, pane = verified_target(agent)
    buffer = "omx-monitor-" + uuid.uuid4().hex
    try:
        # Send text through stdin, not through tmux command parsing.
        subprocess.run(
            ["tmux", "-S", socket, "load-buffer", "-b", buffer, "-"],
            input=message, text=True, capture_output=True, check=True, timeout=4,
        )
        verified_target(agent)
        tmux_call(socket, "paste-buffer", "-p", "-d", "-b", buffer, "-t", pane)
        verified_target(agent)
        tmux_call(socket, "send-keys", "-t", pane, "Enter")
    except (OSError, subprocess.SubprocessError, ReplyError) as error:
        raise ReplyError("Wysyłanie przerwane. Tekst mógł trafić do panelu; sprawdź terminal przed ponowieniem.") from error
    finally:
        try:
            tmux_call(socket, "delete-buffer", "-b", buffer)
        except ReplyError:
            pass
    return {"ok": True, "message": "Tekst i Enter przekazano do panelu. Odpowiedź pojawi się w logu, jeśli Codex ją przyjął."}
