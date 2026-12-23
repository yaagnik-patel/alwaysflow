"""Windows microphone recording and zero-key System.Speech fallback transcription."""

from __future__ import annotations

import array
import math
import os
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable

from .audio.sources import write_wav

_PS_WORKER = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
[Console]::Out.WriteLine('READY')
[Console]::Out.Flush()
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $path = $line.Trim()
    if ($path -eq '__QUIT__') { break }
    if (-not $path -or -not (Test-Path -LiteralPath $path)) {
        [Console]::Out.WriteLine('ERR:missing_wav')
        [Console]::Out.Flush()
        continue
    }
    try {
        $rec.SetInputToWaveFile($path)
        $parts = New-Object System.Collections.Generic.List[string]
        while ($null -ne ($res = $rec.Recognize())) {
            if ($res.Text) { $parts.Add($res.Text.Trim()) }
        }
        $rec.SetInputToNull()
        $text = ($parts -join ' ').Trim()
        [Console]::Out.WriteLine('OK:' + $text)
    } catch {
        try { $rec.SetInputToNull() } catch {}
        [Console]::Out.WriteLine('ERR:' + $_.Exception.Message.Replace("`r", ' ').Replace("`n", ' '))
    }
    [Console]::Out.Flush()
}
"""


class WindowsSpeechRecognizer:
    """Persistent offline Windows System.Speech recognizer for WAV audio."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_WORKER],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=flags,
        )
        proc = self._proc
        assert proc.stdout is not None
        ready = proc.stdout.readline().strip()
        if ready != "READY":
            err = proc.stderr.read() if proc.stderr else ""
            self.close()
            raise RuntimeError(f"Windows speech engine failed to start: {ready} {err}".strip())
        return proc

    def warmup(self) -> None:
        try:
            with self._lock:
                self._ensure_started()
        except Exception:
            pass

    def transcribe_pcm(self, pcm: bytes, rate: int = 16000) -> str:
        if not pcm:
            return ""
        fd, wav_path = tempfile.mkstemp(prefix="alwaysflow_voice_", suffix=".wav")
        os.close(fd)
        try:
            write_wav(wav_path, pcm, rate)
            with self._lock:
                proc = self._ensure_started()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(wav_path + "\n")
                proc.stdin.flush()
                reply = proc.stdout.readline().strip()
            if reply.startswith("OK:"):
                return reply[3:].strip()
            if reply.startswith("ERR:"):
                raise RuntimeError(reply[4:].strip())
            raise RuntimeError(f"unexpected speech worker reply: {reply!r}")
        finally:
            try:
                Path(wav_path).unlink(missing_ok=True)
            except OSError:
                pass

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write("__QUIT__\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            pass


def pcm_rms(pcm: bytes) -> float:
    """Normalized RMS energy in [0.0, 1.0] for mono int16 PCM."""
    if len(pcm) < 2:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if not samples:
        return 0.0
    mean_sq = sum(s * s for s in samples) / len(samples)
    return min(1.0, math.sqrt(mean_sq) / 32768.0)


def record_microphone(
    stop_event: threading.Event,
    *,
    rate: int = 16000,
    max_seconds: float = 20.0,
    auto_silence_s: float = 1.4,
    on_level: Callable[[float], None] | None = None,
) -> tuple[bytes, int]:
    """Record mono int16 audio until ``stop_event`` is set or trailing silence finishes."""
    import sounddevice as sd

    chunks: list[bytes] = []
    block_ms = 30
    blocksize = rate * block_ms // 1000
    heard_speech = False
    silence_blocks = 0
    max_blocks = int(max_seconds * 1000 / block_ms)
    silence_limit = int(auto_silence_s * 1000 / block_ms)
    total_blocks = 0
    speech_threshold = 0.014

    def callback(indata, frames, time_info, status):
        nonlocal heard_speech, silence_blocks, total_blocks
        data = bytes(indata)
        chunks.append(data)
        total_blocks += 1
        level = pcm_rms(data)
        if on_level is not None:
            try:
                on_level(level)
            except Exception:
                pass
        if level >= speech_threshold:
            heard_speech = True
            silence_blocks = 0
        elif heard_speech:
            silence_blocks += 1
            if silence_blocks >= silence_limit:
                stop_event.set()
        if total_blocks >= max_blocks:
            stop_event.set()

    with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=blocksize, callback=callback):
        while not stop_event.is_set():
            stop_event.wait(0.05)

    # Validate readable WAV structure if non-empty
    pcm = b"".join(chunks)
    if len(pcm) % 2:
        pcm = pcm[:-1]
    return pcm, rate
