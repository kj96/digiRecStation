"""WAV/FLAC/compressed audio inspection, RIFF/data header repair, and stub cleanup."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
from typing import Any

_FILENAME_TS_RE = re.compile(r"(\d{8})_(\d{6})")


@dataclass(frozen=True)
class AudioFileInfo:
    path: str
    filename: str
    format: str
    size_bytes: int
    duration_secs: float | None
    sample_rate: int | None
    channels: int | None
    bits_per_sample: int | None
    integrity: str  # "valid", "repaired", "corrupt_header", "empty_stub", "unverified", "missing"
    repairable: bool
    detail: str
    started_at: str | None = None
    device_name: str | None = None
    recovered: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WavRepairResult:
    action: str  # "repaired", "unchanged", "deleted_stub", "error", "missing"
    repaired: bool
    size_bytes: int
    duration_secs: float | None
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_wav_header(
    sample_rate: int,
    channels: int,
    bit_depth: int = 16,
    data_size: int = 0,
) -> bytes:
    """Construct a standard 44-byte canonical PCM WAV header."""
    byte_rate = sample_rate * channels * (bit_depth // 8)
    block_align = channels * (bit_depth // 8)
    riff_size = max(36, 36 + data_size) & 0xFFFFFFFF
    data_chunk_size = max(0, data_size) & 0xFFFFFFFF
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM format
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bit_depth,
        b"data",
        data_chunk_size,
    )


def parse_recording_timestamp(filename: str) -> str | None:
    """Extract ISO timestamp from filenames like recording_20261224_023329.wav."""
    m = _FILENAME_TS_RE.search(filename)
    if not m:
        return None
    try:
        dt = datetime.strptime(f"{m.group(1)}_{m.group(2)}", "%Y%m%d_%H%M%S")
        return dt.isoformat()
    except ValueError:
        return None


def _locate_wav_chunks(header_bytes: bytes) -> dict[str, Any]:
    """Scan RIFF subchunks cleanly to locate fmt and data chunks at any offset."""
    if len(header_bytes) < 12 or header_bytes[:4] != b"RIFF" or header_bytes[8:12] != b"WAVE":
        return {"valid_magic": False}

    declared_riff_size = struct.unpack_from("<I", header_bytes, 4)[0]
    offset = 12
    fmt_info: dict[str, int] | None = None
    data_info: dict[str, int] | None = None

    while offset + 8 <= len(header_bytes):
        chunk_id = header_bytes[offset : offset + 4]
        chunk_size = struct.unpack_from("<I", header_bytes, offset + 4)[0]
        payload_offset = offset + 8
        if chunk_id == b"fmt " and payload_offset + 16 <= len(header_bytes):
            audio_fmt, channels, sample_rate, byte_rate, block_align, bits = struct.unpack_from(
                "<HHIIHH", header_bytes, payload_offset
            )
            fmt_info = {
                "audio_format": audio_fmt,
                "channels": channels,
                "sample_rate": sample_rate,
                "byte_rate": byte_rate,
                "block_align": block_align,
                "bits_per_sample": bits,
            }
        elif chunk_id == b"data":
            data_info = {
                "data_header_offset": offset,
                "data_size_offset": offset + 4,
                "data_payload_offset": payload_offset,
                "declared_data_size": chunk_size,
            }
            break

        # Advance to next chunk (RIFF chunks are word-aligned)
        step = chunk_size + (chunk_size % 2)
        if step == 0 and chunk_id != b"data":
            # Avoid infinite loop on zero-sized bogus chunks
            offset = payload_offset
        else:
            offset = payload_offset + step

    return {
        "valid_magic": True,
        "declared_riff_size": declared_riff_size,
        "fmt": fmt_info,
        "data": data_info,
    }


def inspect_wav_header(path: Path | str) -> AudioFileInfo:
    """Inspect a WAV file header for RIFF/data consistency without loading full audio."""
    file_path = Path(path)
    if not file_path.exists():
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format="wav",
            size_bytes=0,
            duration_secs=None,
            sample_rate=None,
            channels=None,
            bits_per_sample=None,
            integrity="missing",
            repairable=False,
            detail="File does not exist",
        )

    size = file_path.stat().st_size
    started_at = parse_recording_timestamp(file_path.name)

    if size <= 44:
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format="wav",
            size_bytes=size,
            duration_secs=0.0,
            sample_rate=None,
            channels=None,
            bits_per_sample=None,
            integrity="empty_stub",
            repairable=False,
            detail=f"Empty WAV stub ({size} bytes <= 44)",
            started_at=started_at,
        )

    with open(file_path, "rb") as handle:
        head = handle.read(65536)

    parsed = _locate_wav_chunks(head)
    if not parsed.get("valid_magic"):
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format="wav",
            size_bytes=size,
            duration_secs=None,
            sample_rate=None,
            channels=None,
            bits_per_sample=None,
            integrity="corrupt_header",
            repairable=False,
            detail="Missing RIFF/WAVE magic header",
            started_at=started_at,
        )

    fmt = parsed.get("fmt") or {}
    data = parsed.get("data")
    if not data:
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format="wav",
            size_bytes=size,
            duration_secs=None,
            sample_rate=fmt.get("sample_rate"),
            channels=fmt.get("channels"),
            bits_per_sample=fmt.get("bits_per_sample"),
            integrity="corrupt_header",
            repairable=False,
            detail="Missing WAV data chunk header",
            started_at=started_at,
        )

    payload_offset = data["data_payload_offset"]
    actual_data_bytes = max(0, size - payload_offset)
    expected_riff_size = size - 8
    byte_rate = fmt.get("byte_rate") or 0
    duration = round(actual_data_bytes / byte_rate, 3) if byte_rate > 0 else None

    if actual_data_bytes == 0:
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format="wav",
            size_bytes=size,
            duration_secs=0.0,
            sample_rate=fmt.get("sample_rate"),
            channels=fmt.get("channels"),
            bits_per_sample=fmt.get("bits_per_sample"),
            integrity="empty_stub",
            repairable=False,
            detail="WAV has zero audio payload bytes",
            started_at=started_at,
        )

    riff_mismatch = parsed["declared_riff_size"] != expected_riff_size
    data_mismatch = data["declared_data_size"] != actual_data_bytes
    if riff_mismatch or data_mismatch:
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format="wav",
            size_bytes=size,
            duration_secs=duration,
            sample_rate=fmt.get("sample_rate"),
            channels=fmt.get("channels"),
            bits_per_sample=fmt.get("bits_per_sample"),
            integrity="corrupt_header",
            repairable=True,
            detail=(
                f"Header size mismatch (RIFF={parsed['declared_riff_size']} vs {expected_riff_size}, "
                f"data={data['declared_data_size']} vs {actual_data_bytes})"
            ),
            started_at=started_at,
        )

    return AudioFileInfo(
        path=str(file_path),
        filename=file_path.name,
        format="wav",
        size_bytes=size,
        duration_secs=duration,
        sample_rate=fmt.get("sample_rate"),
        channels=fmt.get("channels"),
        bits_per_sample=fmt.get("bits_per_sample"),
        integrity="valid",
        repairable=False,
        detail="Valid PCM WAV header",
        started_at=started_at,
    )


def repair_wav_header(path: Path | str, *, delete_stub: bool = True) -> WavRepairResult:
    """Repair RIFF and data chunk sizes on a WAV file and fsync to storage."""
    file_path = Path(path)
    if not file_path.exists():
        return WavRepairResult(
            action="missing",
            repaired=False,
            size_bytes=0,
            duration_secs=None,
            detail="File not found",
        )

    size = file_path.stat().st_size
    if size <= 44:
        if delete_stub:
            file_path.unlink(missing_ok=True)
            return WavRepairResult(
                action="deleted_stub",
                repaired=False,
                size_bytes=size,
                duration_secs=0.0,
                detail=f"Deleted empty stub WAV ({size} bytes <= 44)",
            )
        return WavRepairResult(
            action="error",
            repaired=False,
            size_bytes=size,
            duration_secs=0.0,
            detail=f"WAV too small ({size} bytes)",
        )

    with open(file_path, "r+b") as handle:
        head = handle.read(65536)
        parsed = _locate_wav_chunks(head)
        if not parsed.get("valid_magic") or not parsed.get("data"):
            return WavRepairResult(
                action="error",
                repaired=False,
                size_bytes=size,
                duration_secs=None,
                detail="Cannot repair WAV without valid RIFF/WAVE and data chunk markers",
            )

        data = parsed["data"]
        fmt = parsed.get("fmt") or {}
        payload_offset = data["data_payload_offset"]
        actual_data_bytes = max(0, size - payload_offset)
        if actual_data_bytes == 0:
            if delete_stub:
                handle.close()
                file_path.unlink(missing_ok=True)
                return WavRepairResult(
                    action="deleted_stub",
                    repaired=False,
                    size_bytes=size,
                    duration_secs=0.0,
                    detail="Deleted WAV stub with zero payload bytes",
                )
            return WavRepairResult(
                action="error",
                repaired=False,
                size_bytes=size,
                duration_secs=0.0,
                detail="Zero audio payload bytes",
            )

        expected_riff_size = size - 8
        byte_rate = fmt.get("byte_rate") or 0
        duration = round(actual_data_bytes / byte_rate, 3) if byte_rate > 0 else None

        needs_patch = (
            parsed["declared_riff_size"] != expected_riff_size
            or data["declared_data_size"] != actual_data_bytes
        )
        if needs_patch:
            handle.seek(4)
            handle.write(struct.pack("<I", expected_riff_size & 0xFFFFFFFF))
            handle.seek(data["data_size_offset"])
            handle.write(struct.pack("<I", actual_data_bytes & 0xFFFFFFFF))

        handle.flush()
        os.fsync(handle.fileno())

    try:
        dir_fd = os.open(file_path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass

    return WavRepairResult(
        action="repaired" if needs_patch else "unchanged",
        repaired=needs_patch,
        size_bytes=size,
        duration_secs=duration,
        detail=(
            f"Repaired RIFF ({expected_riff_size}) and data ({actual_data_bytes}) sizes"
            if needs_patch
            else "WAV header already valid; fsynced"
        ),
    )


def _sidecar_path(audio_path: Path) -> Path:
    return audio_path.with_name(f".{audio_path.name}.meta.json")


def write_recording_metadata(audio_path: Path, meta: dict[str, Any]) -> None:
    """Persist hidden metadata sidecar for recordings without polluting directory listing."""
    sidecar = _sidecar_path(audio_path)
    try:
        sidecar.write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def read_recording_metadata(audio_path: Path) -> dict[str, Any]:
    """Read hidden sidecar metadata if present."""
    sidecar = _sidecar_path(audio_path)
    if not sidecar.exists():
        return {}
    try:
        loaded = json.loads(sidecar.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def inspect_audio_file(path: Path | str, *, use_ffprobe: bool = False) -> AudioFileInfo:
    """Inspect any supported recording (.wav, .flac, .mp3, .opus, .ogg)."""
    file_path = Path(path)
    ext = file_path.suffix.lower().lstrip(".")
    sidecar = read_recording_metadata(file_path)

    if ext == "wav":
        base = inspect_wav_header(file_path)
        return AudioFileInfo(
            path=base.path,
            filename=base.filename,
            format=base.format,
            size_bytes=base.size_bytes,
            duration_secs=base.duration_secs,
            sample_rate=base.sample_rate,
            channels=base.channels,
            bits_per_sample=base.bits_per_sample,
            integrity="repaired" if (base.integrity == "valid" and sidecar.get("recovered")) else base.integrity,
            repairable=base.repairable,
            detail=base.detail,
            started_at=sidecar.get("started_at") or base.started_at,
            device_name=sidecar.get("device_name"),
            recovered=bool(sidecar.get("recovered", False)),
        )

    if not file_path.exists():
        return AudioFileInfo(
            path=str(file_path),
            filename=file_path.name,
            format=ext or "unknown",
            size_bytes=0,
            duration_secs=None,
            sample_rate=None,
            channels=None,
            bits_per_sample=None,
            integrity="missing",
            repairable=False,
            detail="File does not exist",
        )

    size = file_path.stat().st_size
    started_at = sidecar.get("started_at") or parse_recording_timestamp(file_path.name)
    duration: float | None = sidecar.get("duration_secs")
    sample_rate: int | None = sidecar.get("sample_rate")
    channels: int | None = sidecar.get("channels")
    bits: int | None = sidecar.get("bit_depth")
    integrity = "valid" if size > 0 else "empty_stub"
    detail = f"{ext.upper()} recording ({size} bytes)"

    if use_ffprobe and shutil.which("ffprobe") and size > 0:
        try:
            proc = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(file_path),
                ],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                probe = json.loads(proc.stdout)
                fmt = probe.get("format") or {}
                if fmt.get("duration") is not None:
                    duration = round(float(fmt["duration"]), 3)
                streams = probe.get("streams") or []
                if streams:
                    s0 = streams[0]
                    if s0.get("sample_rate"):
                        sample_rate = int(s0["sample_rate"])
                    if s0.get("channels"):
                        channels = int(s0["channels"])
                integrity = "valid"
                detail = "Verified via ffprobe"
            else:
                integrity = "corrupt_header"
                detail = (proc.stderr or "ffprobe validation failed").strip()
        except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
            detail = f"Probe error: {exc}"

    return AudioFileInfo(
        path=str(file_path),
        filename=file_path.name,
        format=ext or "unknown",
        size_bytes=size,
        duration_secs=duration,
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=bits,
        integrity=integrity,
        repairable=False,
        detail=detail,
        started_at=started_at,
        device_name=sidecar.get("device_name"),
        recovered=bool(sidecar.get("recovered", False)),
    )
