"""Audio capture & encoding command builders across ALSA, PipeWire, PulseAudio, and FFmpeg."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from digirec.config import AudioQualityConfig
from digirec.devices.models import CaptureDevice

_ALSA_FORMATS = {16: "S16_LE", 24: "S24_3LE", 32: "S32_LE"}
_PW_FORMATS = {16: "s16", 24: "s24", 32: "s32"}
_PA_FORMATS = {16: "s16le", 24: "s24le", 32: "s32le"}
_FFMPEG_PCM_CODECS = {16: "s16le", 24: "s24le", 32: "s32le"}


@dataclass(frozen=True)
class AudioBackendCommand:
    backend: str
    cmd: list[str]
    description: str


def build_capture_command(
    device: CaptureDevice,
    quality: AudioQualityConfig,
    *,
    use_plughw: bool = False,
) -> AudioBackendCommand:
    """Build raw PCM stdout capture command for a resolved CaptureDevice."""
    rate = quality.sample_rate
    channels = quality.channels
    bits = quality.bit_depth

    if device.backend == "alsa":
        card_id = device.card_id
        if card_id:
            prefix = "plughw" if use_plughw else "hw"
            spec = f"{prefix}:CARD={card_id},DEV={device.device_num}"
        elif device.card_index is not None:
            prefix = "plughw" if use_plughw else "hw"
            spec = f"{prefix}:{device.card_index},{device.device_num}"
        else:
            spec = "default"
        alsa_fmt = _ALSA_FORMATS.get(bits, "S16_LE")
        return AudioBackendCommand(
            backend="alsa",
            cmd=[
                "arecord",
                "-q",
                "-D",
                spec,
                "-t",
                "raw",
                "-f",
                alsa_fmt,
                "-c",
                str(channels),
                "-r",
                str(rate),
                "-",
            ],
            description=f"ALSA capture ({spec} @ {rate}Hz/{alsa_fmt}/{channels}ch)",
        )

    if device.backend == "pipewire":
        pw_fmt = _PW_FORMATS.get(bits, "s16")
        cmd = [
            "pw-record",
            "--raw",
            "--rate",
            str(rate),
            "--channels",
            str(channels),
            "--format",
            pw_fmt,
        ]
        if device.node_name:
            cmd.extend(["--target", device.node_name])
        cmd.append("-")
        return AudioBackendCommand(
            backend="pipewire",
            cmd=cmd,
            description=f"PipeWire capture ({device.node_name or 'default'} @ {rate}Hz/{pw_fmt})",
        )

    if device.backend in ("pulseaudio", "bluetooth"):
        pa_fmt = _PA_FORMATS.get(bits, "s16le")
        cmd = [
            "parec",
            "--raw",
            f"--rate={rate}",
            f"--channels={channels}",
            f"--format={pa_fmt}",
        ]
        if device.node_name:
            cmd.append(f"--device={device.node_name}")
        return AudioBackendCommand(
            backend=device.backend,
            cmd=cmd,
            description=f"PulseAudio capture ({device.node_name or 'default'} @ {rate}Hz/{pa_fmt})",
        )

    raise ValueError(f"Unsupported capture subprocess backend: {device.backend}")


def build_encoder_command(
    output_path: Path,
    quality: AudioQualityConfig,
) -> list[str]:
    """Build FFmpeg stdin-raw-PCM-to-container command for FLAC/MP3/Opus."""
    pcm_fmt = _FFMPEG_PCM_CODECS.get(quality.bit_depth, "s16le")
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        pcm_fmt,
        "-ar",
        str(quality.sample_rate),
        "-ac",
        str(quality.channels),
        "-i",
        "pipe:0",
    ]
    fmt = quality.audio_format
    if fmt == "flac":
        cmd.extend(["-c:a", "flac", "-compression_level", str(quality.flac_compression_level), str(output_path)])
    elif fmt == "mp3":
        cmd.extend(["-c:a", "libmp3lame", "-b:a", f"{quality.bitrate_kbps}k", str(output_path)])
    elif fmt == "opus":
        cmd.extend(["-c:a", "libopus", "-b:a", f"{quality.bitrate_kbps}k", "-f", "ogg", str(output_path)])
    else:
        raise ValueError(f"Encoder command is not needed for format: {fmt}")
    return cmd
