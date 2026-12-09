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
        return "Natywny subagent wymaga przekazania wiadomości przez Orchestratora."
    if not agent.get("pid") or not agent.get("path"):
        return "Brak żywego procesu z otwartym transkryptem tego agenta."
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


def find_tmux_pane(env, tty):
    """Match the actual controlling terminal, not the focus or inherited pane ID."""
    sockets = set()
    inherited = env.get("TMUX", "").rsplit(",", 2)[0]
    if inherited:
        sockets.add(inherited)
    for path in (Path("/tmp") / f"tmux-{os.getuid()}").glob("*"):
        sockets.add(str(path))
    matches = set()
    for socket in sockets:
        try:
            info = os.stat(socket)
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                continue
            rows = tmux_call(socket, "list-panes", "-a", "-F", "#{pane_id}|#{pane_tty}|#{pane_dead}")
            for line in rows.splitlines():
                pane, terminal, dead = line.split("|")
                if terminal == tty and dead == "0" and re.fullmatch(r"%[0-9]+", pane):
                    matches.add((socket, pane))
        except (OSError, ValueError, ReplyError):
            continue
    if len(matches) != 1:
        raise ReplyError("Nie znaleziono jednoznacznego panelu tmux dla terminala " + tty + ".")
    return next(iter(matches))


def verified_target(agent):
    reason = reply_reason(agent)
    if reason:
        raise ReplyError(reason)
    pid = agent["pid"]
    proc = Path("/proc") / str(pid)
    try:
        if proc.stat().st_uid != os.getuid():
            raise ReplyError("Proces należy do innego użytkownika.")
        env = process_environment(proc)
        argv = (proc / "cmdline").read_bytes().split(b"\0")
        if not any(re.search(rb"(^|/)(codex|codex\.js|codex-[^/]+)$", arg) for arg in argv[:4]):
            raise ReplyError("Proces nie jest już procesem Codexa.")
        if agent["path"] not in set(open_rollouts(proc)):
            raise ReplyError("Transkrypt nie jest już otwarty przez proces Codexa.")
        tty = os.readlink(proc / "fd" / "0")
        socket, pane = find_tmux_pane(env, tty)
        pane_tty, dead, mode = tmux_call(socket, "display-message", "-p", "-t", pane,
                                        "#{pane_tty}|#{pane_dead}|#{pane_in_mode}").split("|")
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        group, foreground = int(fields[2]), int(fields[5])
        if dead != "0" or mode != "0" or group <= 0 or group != foreground:
            raise ReplyError("Codex nie jest w aktywnym panelu wejściowym.")
        if pane_tty != tty:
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
        if verified_target(agent) != (socket, pane):
            raise ReplyError("Panel zmienił się przed wysłaniem.")
        tmux_call(socket, "paste-buffer", "-p", "-d", "-b", buffer, "-t", pane)
        if verified_target(agent) != (socket, pane):
            raise ReplyError("Panel zmienił się przed Enter.")
        tmux_call(socket, "send-keys", "-t", pane, "Enter")
    except (OSError, subprocess.SubprocessError, ReplyError) as error:
        raise ReplyError("Wysyłanie przerwane. Tekst mógł trafić do panelu; sprawdź terminal przed ponowieniem.") from error
    finally:
        try:
            tmux_call(socket, "delete-buffer", "-b", buffer)
        except ReplyError:
            pass
    return {"ok": True, "message": "Tekst i Enter przekazano do panelu. Odpowiedź pojawi się w logu, jeśli Codex ją przyjął."}
