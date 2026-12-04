"""Speaker test: a short chime at 35 % volume, first on the left speaker,
then on the right. Whether it was audible is judged by the person at the
laptop and entered on the server."""

import logging
import math
import os
import struct
import tempfile
import wave

from .util import run, which

log = logging.getLogger(__name__)

RATE = 44100
VOLUME = 35  # percent
NOTES = (523.25, 659.25, 783.99, 1046.5)  # C5 E5 G5 C6


def chime_frames():
    """Mono samples (floats -1..1) of a soft rising chime, about 1.2 s."""
    out = []
    step = 0.16  # seconds between notes
    length = 0.7  # ring time of each note
    total = int(RATE * (step * (len(NOTES) - 1) + length))
    for i in range(total):
        t = i / RATE
        v = 0.0
        for n, f in enumerate(NOTES):
            start = n * step
            if t < start:
                continue
            dt = t - start
            if dt > length:
                continue
            attack = min(1.0, dt / 0.01)
            env = attack * math.exp(-dt * 5.5)
            # a little of the octave makes it sound like a bell, not a beep
            v += env * (math.sin(2 * math.pi * f * dt) + 0.25 * math.sin(4 * math.pi * f * dt))
        out.append(v * 0.28)
    return out


def write_wav(path, side):
    """Stereo WAV with the chime on one side ("left" or "right")."""
    frames = bytearray()
    for v in chime_frames():
        s = max(-32767, min(32767, int(v * 32767)))
        frames += struct.pack("<hh", s, 0) if side == "left" else struct.pack("<hh", 0, s)
    frames += bytes(4 * int(RATE * 0.3))  # short pause after it
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))


def set_volume(percent=VOLUME):
    """Main volume to percent, unmuted; returns what was set."""
    done = []
    if which("amixer"):
        rc, _out, _err = run(["amixer", "-q", "-M", "sset", "Master", f"{percent}%", "unmute"], timeout=10)
        if rc == 0:
            done.append("ALSA Master")
        # these sit behind Master on many laptops; muted or at 0 they block it
        for ctl in ("PCM", "Speaker"):
            run(["amixer", "-q", "sset", ctl, "100%", "unmute"], timeout=10)
    if which("pactl"):
        rc, _out, _err = run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"], timeout=10)
        if rc == 0:
            run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=10)
            done.append("PulseAudio/PipeWire")
    return done


def player():
    for cmd in (["aplay", "-q"], ["paplay"], ["pw-play"]):
        if which(cmd[0]):
            return cmd
    return None


def speaker_test(say=print):
    """Play the chime left, then right. Returns (ok, error)."""
    cmd = player()
    if not cmd:
        return False, "no audio player found (aplay, paplay or pw-play)"
    mixers = set_volume()
    say(f"volume {VOLUME} %" + (f" ({', '.join(mixers)})" if mixers else " (no mixer found, volume unchanged)"))
    tmp = tempfile.mkdtemp(prefix="lrtk-sound-")
    try:
        for side in ("left", "right"):
            path = os.path.join(tmp, f"{side}.wav")
            write_wav(path, side)
            say(f"playing on the {side} speaker")
            rc, out, err = run(cmd + [path], timeout=30)
            if rc != 0:
                return False, f"{cmd[0]} failed: {((err or out) or '').strip()[:200] or rc}"
    finally:
        for name in os.listdir(tmp):
            os.remove(os.path.join(tmp, name))
        os.rmdir(tmp)
    return True, None
