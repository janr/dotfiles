"""Hold-to-record, offline transcription, and focused Kitty paste."""

import json
import os
import re
import signal
import subprocess
import tempfile
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from hypr_api import uses_lua
from workspace_apps import foreground_pi, pi_title

MAX_HOLD = 5 * 60


def focused_kitty():
    try:
        window = json.loads(subprocess.check_output(["hyprctl", "-j", "activewindow"], timeout=1))
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    address = window.get("address", "")
    if window.get("class") == "kitty" and re.fullmatch(r"0x[1-9a-f][0-9a-f]*", address):
        return address, window["pid"]
    return None


def pi_in_terminal(target):
    """Identify Pi only when its process can be tied to the titled Kitty window."""
    address, kitty_pid = target
    try:
        clients = json.loads(subprocess.check_output(["hyprctl", "-j", "clients"], timeout=0.5))
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    windows = [w for w in clients if w.get("pid") == kitty_pid]
    if len(windows) != 1:
        return None
    window = windows[0]
    if window.get("address") == address and pi_title(window.get("title", "")):
        return foreground_pi(kitty_pid)
    return None


def notify(message):
    print(f"Dictation: {message}", flush=True)
    try:
        subprocess.Popen(["notify-send", "Stream Deck dictation", message])
    except OSError:
        pass


def load_model():
    from faster_whisper import WhisperModel

    return WhisperModel("base.en", device="cpu", compute_type="int8", cpu_threads=4,
                        local_files_only=True)


def transcribe(model, path):
    import numpy as np

    with wave.open(str(path), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected 16 kHz mono signed 16-bit PCM")
        frames = wav.getnframes()
        pcm = wav.readframes(frames)
        if len(pcm) != frames * 2:
            raise ValueError("Incomplete WAV recording")
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    segments, _ = model.transcribe(audio, language="en", vad_filter=True, beam_size=3,
                                   condition_on_previous_text=False)
    # Paste a single line; never send a newline or terminal control characters.
    text = " ".join(segment.text for segment in segments)
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def shortcut(target, mods, key):
    address = f"address:{target[0]}"
    if uses_lua():
        args = [f"hl.dsp.send_shortcut({{ mods = {json.dumps(mods)}, "
                f"key = {json.dumps(key)}, window = {json.dumps(address)} }})"]
    else:
        args = ["sendshortcut", f"{mods},{key},{address}"]
    reply = subprocess.check_output(["hyprctl", "dispatch", *args], text=True, timeout=2)
    return reply.strip() == "ok"


def paste_or_copy(text, target, pi_pid=None):
    subprocess.run(["wl-copy", "--type", "text/plain;charset=utf-8"], input=text,
                   text=True, check=True, timeout=2)
    if focused_kitty() != target:
        notify("Focus changed. Transcript copied to clipboard instead.")
        return
    if not shortcut(target, "CTRL SHIFT", "V"):
        notify("Kitty paste failed. Transcript copied to clipboard instead.")
        return
    if pi_pid is not None:
        # The shortcut is delivered before Kitty has read the clipboard.
        time.sleep(0.25)
        if pi_in_terminal(target) != pi_pid or focused_kitty() != target:
            return
        if not shortcut(target, "", "Return"):
            notify("Transcript pasted, but Pi submission failed.")


class Dictation:
    def __init__(self, model):
        self.model = model
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.temp = tempfile.TemporaryDirectory(prefix="deck-dictation-", dir=os.environ["XDG_RUNTIME_DIR"])
        self.path = Path(self.temp.name) / "speech.wav"
        self.recorder = self.pending = self.target = self.pi_pid = None
        self.started = 0

    @property
    def state(self):
        if self.recorder is not None:
            return "recording"
        return "transcribing" if self.pending is not None else "idle"

    def press(self):
        if self.state != "idle":
            return
        self.target = focused_kitty()
        if self.target is None:
            notify("Focus a Kitty terminal before holding TALK.")
            return
        self.pi_pid = pi_in_terminal(self.target)
        self.path.unlink(missing_ok=True)
        self.recorder = subprocess.Popen([
            "pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", str(self.path),
        ])
        self.started = time.monotonic()

    def stop_recorder(self):
        proc, self.recorder = self.recorder, None
        if proc.poll() is not None:
            return False
        try:
            proc.send_signal(signal.SIGINT)
            # pw-record may report its stop as an interrupted stream. Only a
            # normally finalized WAV with samples is accepted on release.
            return proc.wait(timeout=1) in (0, 1)
        except ProcessLookupError:
            return False
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return False

    def release(self):
        if self.recorder is None:
            return
        if not self.stop_recorder():
            self.path.unlink(missing_ok=True)
            notify("Recording failed.")
        elif not self.path.exists() or self.path.stat().st_size < 8000:
            self.path.unlink(missing_ok=True)
        else:
            self.pending = self.pool.submit(transcribe, self.model, self.path)

    def tick(self):
        if self.recorder is not None:
            if self.recorder.poll() is not None or time.monotonic() - self.started >= MAX_HOLD:
                self.stop_recorder()
                self.path.unlink(missing_ok=True)
                notify(f"Recording stopped without transcription (recorder exited or {MAX_HOLD // 60}-minute limit).")
        if self.pending is not None and self.pending.done():
            try:
                text = self.pending.result()
                if text:
                    paste_or_copy(text, self.target, self.pi_pid)
                else:
                    notify("No speech detected.")
            except Exception as exc:
                notify(f"Could not finish dictation ({type(exc).__name__}).")
            finally:
                self.pending = None
                self.path.unlink(missing_ok=True)

    def close(self):
        if self.recorder is not None:
            self.stop_recorder()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.temp.cleanup()
