"""Zero-dependency DSP audio activity, silence window, and dead-mic detection.

Uses DC-removed AC RMS and sample-range variance so cheap USB ADC offsets
(e.g., Jieli receivers) do not mask digital silence or dead wireless links.
"""

from __future__ import annotations

import array
from dataclasses import asdict, dataclass
import math
from pathlib import Path
import struct
import sys
from typing import Any

from digirec.audio.integrity import _locate_wav_chunks, read_recording_metadata, write_recording_metadata


@dataclass(frozen=True)
class PcmFrameMetrics:
    rms_norm: float
    peak_norm: float
    ac_rms_db: float
    dc_offset: float
    ac_peak_lsb: int
    is_flatline: bool


@dataclass(frozen=True)
class SilenceSpan:
    start_secs: float
    end_secs: float
    duration_secs: float
    avg_db: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NoAudioSpan:
    start_secs: float
    end_secs: float
    duration_secs: float
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_pcm_frame(
    pcm_bytes: bytes,
    bit_depth: int = 16,
    *,
    dead_signal_threshold_db: float = -78.0,
    dead_peak_lsb_threshold: int = 4,
) -> PcmFrameMetrics:
    """Analyze PCM frame after removing DC offset to measure true signal energy & flatline."""
    if not pcm_bytes:
        return PcmFrameMetrics(0.0, 0.0, -96.0, 0.0, 0, True)

    sampled: list[int] = []
    max_val = 32768.0
    lsb_scale = 1

    if bit_depth == 16 and len(pcm_bytes) >= 2:
        aligned = len(pcm_bytes) - (len(pcm_bytes) % 2)
        arr = array.array("h")
        arr.frombytes(pcm_bytes[:aligned])
        if sys.byteorder != "little":
            arr.byteswap()
        if not arr:
            return PcmFrameMetrics(0.0, 0.0, -96.0, 0.0, 0, True)
        stride = max(1, len(arr) // 512)
        sampled = list(arr[::stride])
        max_val = 32768.0
        lsb_scale = 1
    elif bit_depth == 32 and len(pcm_bytes) >= 4:
        aligned = len(pcm_bytes) - (len(pcm_bytes) % 4)
        arr_i = array.array("i")
        arr_i.frombytes(pcm_bytes[:aligned])
        if sys.byteorder != "little":
            arr_i.byteswap()
        if not arr_i:
            return PcmFrameMetrics(0.0, 0.0, -96.0, 0.0, 0, True)
        stride = max(1, len(arr_i) // 512)
        sampled = list(arr_i[::stride])
        max_val = 2147483648.0
        lsb_scale = 65536
    else:
        step = 3
        usable = len(pcm_bytes) - (len(pcm_bytes) % step)
        if usable < 3:
            return PcmFrameMetrics(0.0, 0.0, -96.0, 0.0, 0, True)
        hop = max(step, (usable // step // 512) * step)
        sampled = [
            int.from_bytes(pcm_bytes[idx : idx + 3], "little", signed=True)
            for idx in range(0, usable, hop)
        ]
        max_val = 8388608.0
        lsb_scale = 256

    n = len(sampled)
    if n == 0:
        return PcmFrameMetrics(0.0, 0.0, -96.0, 0.0, 0, True)

    mean = sum(sampled) / float(n)
    min_s = min(sampled)
    max_s = max(sampled)
    peak_to_peak_lsb = int((max_s - min_s) // max(1, lsb_scale))

    sum_sq = 0.0
    ac_peak = 0.0
    for s in sampled:
        ac = s - mean
        abs_ac = abs(ac)
        if abs_ac > ac_peak:
            ac_peak = abs_ac
        sum_sq += ac * ac

    rms_norm = min(1.0, math.sqrt(sum_sq / float(n)) / max_val)
    peak_norm = min(1.0, ac_peak / max_val)
    ac_rms_db = round(20.0 * math.log10(max(rms_norm, 1e-5)), 1)
    is_flatline = (peak_to_peak_lsb <= dead_peak_lsb_threshold) or (ac_rms_db <= dead_signal_threshold_db)

    return PcmFrameMetrics(
        rms_norm=round(rms_norm, 4),
        peak_norm=round(peak_norm, 4),
        ac_rms_db=ac_rms_db,
        dc_offset=round(mean, 2),
        ac_peak_lsb=peak_to_peak_lsb,
        is_flatline=is_flatline,
    )


class AudioActivityTracker:
    """Tracks continuous silence windows (>= min_duration) and dead/no-audio timeouts."""

    def __init__(
        self,
        *,
        silence_min_duration_secs: float = 60.0,
        silence_threshold_db: float = -48.0,
        no_audio_timeout_secs: float = 15.0,
        dead_signal_threshold_db: float = -78.0,
        dead_peak_lsb_threshold: int = 4,
        break_grace_secs: float = 0.6,
    ) -> None:
        self.silence_min_duration_secs = float(silence_min_duration_secs)
        self.silence_threshold_db = float(silence_threshold_db)
        self.no_audio_timeout_secs = float(no_audio_timeout_secs)
        self.dead_signal_threshold_db = float(dead_signal_threshold_db)
        self.dead_peak_lsb_threshold = int(dead_peak_lsb_threshold)
        self.break_grace_secs = float(break_grace_secs)

        self.audio_input_state: str = "active"  # "active", "silent", "unavailable"
        self.audio_input_reason: str | None = None
        self.last_db: float = -96.0
        self.current_silence_secs: float = 0.0
        self.current_unavailable_secs: float = 0.0

        self._silence_start: float | None = None
        self._silence_break_start: float | None = None
        self._silence_db_sum: float = 0.0
        self._silence_samples: int = 0
        self._last_elapsed: float = 0.0

        self._last_live_signal_elapsed: float = 0.0
        self._live_recovery_start: float | None = None
        self._last_pcm_elapsed: float = 0.0
        self._unavail_start: float | None = None
        self._unavail_reason: str = ""

        self.silence_spans: list[SilenceSpan] = []
        self.no_audio_spans: list[NoAudioSpan] = []

    def feed_pcm(self, pcm_bytes: bytes, elapsed_secs: float, bit_depth: int = 16) -> PcmFrameMetrics:
        """Feed a PCM frame at chunk-relative elapsed_secs."""
        metrics = analyze_pcm_frame(
            pcm_bytes,
            bit_depth=bit_depth,
            dead_signal_threshold_db=self.dead_signal_threshold_db,
            dead_peak_lsb_threshold=self.dead_peak_lsb_threshold,
        )
        self.last_db = metrics.ac_rms_db
        self._last_pcm_elapsed = elapsed_secs
        self._last_elapsed = elapsed_secs

        # 1. Dead-link / battery-dead flatline detection with brief click debounce
        if metrics.is_flatline:
            self._live_recovery_start = None
            dead_dur = elapsed_secs - self._last_live_signal_elapsed
            if dead_dur >= self.no_audio_timeout_secs:
                if self._unavail_start is None:
                    self._unavail_start = self._last_live_signal_elapsed
                self._unavail_reason = (
                    "No audio signal coming from device (mic muted, out of range, or battery dead)"
                )
                self.current_unavailable_secs = round(elapsed_secs - self._unavail_start, 1)
                self.audio_input_state = "unavailable"
                self.audio_input_reason = self._unavail_reason
            else:
                self.current_unavailable_secs = 0.0
        else:
            if self._unavail_start is not None:
                if self._live_recovery_start is None:
                    self._live_recovery_start = elapsed_secs
                if (elapsed_secs - self._live_recovery_start) >= self.break_grace_secs:
                    self._close_unavail_if_open(self._live_recovery_start)
                    self._last_live_signal_elapsed = elapsed_secs
                    self._live_recovery_start = None
                    self.current_unavailable_secs = 0.0
                else:
                    self.current_unavailable_secs = round(elapsed_secs - self._unavail_start, 1)
            else:
                self._last_live_signal_elapsed = elapsed_secs
                self._live_recovery_start = None
                self.current_unavailable_secs = 0.0

        # 2. Configurable silence window detection with brief click debounce
        if metrics.ac_rms_db <= self.silence_threshold_db:
            self._silence_break_start = None
            if self._silence_start is None:
                self._silence_start = elapsed_secs
                self._silence_db_sum = metrics.ac_rms_db
                self._silence_samples = 1
            else:
                self._silence_db_sum += metrics.ac_rms_db
                self._silence_samples += 1
            self.current_silence_secs = round(elapsed_secs - self._silence_start, 1)
            if self.audio_input_state != "unavailable":
                self.audio_input_state = "silent"
                self.audio_input_reason = (
                    f"Quiet / silence ({self.current_silence_secs:.0f}s <= {self.silence_threshold_db:.0f} dBFS)"
                )
        else:
            if self._silence_start is not None:
                if self._silence_break_start is None:
                    self._silence_break_start = elapsed_secs
                if (elapsed_secs - self._silence_break_start) >= self.break_grace_secs:
                    self._close_silence_if_open(self._silence_break_start)
                    self._silence_break_start = None
                    self.current_silence_secs = 0.0
                    if self.audio_input_state != "unavailable":
                        self.audio_input_state = "active"
                        self.audio_input_reason = None
            else:
                self.current_silence_secs = 0.0
                if self.audio_input_state != "unavailable":
                    self.audio_input_state = "active"
                    self.audio_input_reason = None

        return metrics

    def check_stall(self, elapsed_secs: float) -> None:
        """Check whether PCM stream itself has stalled without delivering frames."""
        self._last_elapsed = elapsed_secs
        stall_dur = elapsed_secs - self._last_pcm_elapsed
        if stall_dur >= self.no_audio_timeout_secs:
            if self._unavail_start is None:
                self._unavail_start = self._last_pcm_elapsed
            self._unavail_reason = "Audio stream stalled (no PCM frames received from device)"
            self.current_unavailable_secs = round(elapsed_secs - self._unavail_start, 1)
            self.audio_input_state = "unavailable"
            self.audio_input_reason = self._unavail_reason

    def _close_silence_if_open(self, end_secs: float) -> None:
        if self._silence_start is None:
            return
        dur = end_secs - self._silence_start
        if dur >= self.silence_min_duration_secs:
            avg_db = round(self._silence_db_sum / max(1, self._silence_samples), 1)
            self.silence_spans.append(
                SilenceSpan(
                    start_secs=round(self._silence_start, 2),
                    end_secs=round(end_secs, 2),
                    duration_secs=round(dur, 2),
                    avg_db=avg_db,
                )
            )
        self._silence_start = None
        self._silence_db_sum = 0.0
        self._silence_samples = 0

    def _close_unavail_if_open(self, end_secs: float) -> None:
        if self._unavail_start is None:
            return
        dur = end_secs - self._unavail_start
        if dur >= self.no_audio_timeout_secs:
            self.no_audio_spans.append(
                NoAudioSpan(
                    start_secs=round(self._unavail_start, 2),
                    end_secs=round(end_secs, 2),
                    duration_secs=round(dur, 2),
                    reason=self._unavail_reason,
                )
            )
        self._unavail_start = None
        self._unavail_reason = ""

    def snapshot(self, elapsed_secs: float | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return completed plus currently qualifying live silence and unavailable spans."""
        now_t = elapsed_secs if elapsed_secs is not None else self._last_elapsed
        sil = [s.to_dict() for s in self.silence_spans]
        if self._silence_start is not None and (now_t - self._silence_start) >= self.silence_min_duration_secs:
            avg_db = round(self._silence_db_sum / max(1, self._silence_samples), 1)
            sil.append(
                SilenceSpan(
                    start_secs=round(self._silence_start, 2),
                    end_secs=round(now_t, 2),
                    duration_secs=round(now_t - self._silence_start, 2),
                    avg_db=avg_db,
                ).to_dict()
            )
        unavail = [u.to_dict() for u in self.no_audio_spans]
        if self._unavail_start is not None and (now_t - self._unavail_start) >= self.no_audio_timeout_secs:
            unavail.append(
                NoAudioSpan(
                    start_secs=round(self._unavail_start, 2),
                    end_secs=round(now_t, 2),
                    duration_secs=round(now_t - self._unavail_start, 2),
                    reason=self._unavail_reason,
                ).to_dict()
            )
        return sil, unavail

    def finalize(self, total_duration_secs: float | None = None) -> dict[str, Any]:
        """Close open spans at chunk end and return summary dictionary."""
        end_t = total_duration_secs if total_duration_secs is not None else self._last_elapsed
        self._close_silence_if_open(end_t)
        self._close_unavail_if_open(end_t)
        silence_total = round(sum(s.duration_secs for s in self.silence_spans), 2)
        unavail_total = round(sum(s.duration_secs for s in self.no_audio_spans), 2)
        return {
            "silence_spans": [s.to_dict() for s in self.silence_spans],
            "no_audio_spans": [s.to_dict() for s in self.no_audio_spans],
            "silence_total_secs": silence_total,
            "no_audio_total_secs": unavail_total,
            "silence_min_duration_secs": self.silence_min_duration_secs,
            "silence_threshold_db": self.silence_threshold_db,
            "no_audio_timeout_secs": self.no_audio_timeout_secs,
            "dead_signal_threshold_db": self.dead_signal_threshold_db,
            "dead_peak_lsb_threshold": self.dead_peak_lsb_threshold,
            "break_grace_secs": self.break_grace_secs,
        }


def analyze_wav_activity(
    wav_path: Path | str,
    *,
    silence_min_duration_secs: float = 60.0,
    silence_threshold_db: float = -48.0,
    no_audio_timeout_secs: float = 15.0,
    dead_signal_threshold_db: float = -78.0,
    dead_peak_lsb_threshold: int = 4,
    break_grace_secs: float = 0.6,
    cache_to_sidecar: bool = True,
) -> dict[str, Any] | None:
    """Scan a WAV file sequentially in 0.5s windows to detect silence and dead-mic spans."""
    path = Path(wav_path)
    if not path.exists() or path.suffix.lower() != ".wav" or path.stat().st_size <= 44:
        return None

    with open(path, "rb") as handle:
        head = handle.read(65536)
        parsed = _locate_wav_chunks(head)
        if not parsed.get("valid_magic") or not parsed.get("fmt") or not parsed.get("data"):
            return None

        fmt = parsed["fmt"]
        data = parsed["data"]
        byte_rate = int(fmt.get("byte_rate") or 0)
        bit_depth = int(fmt.get("bits_per_sample") or 16)
        block_align = max(1, int(fmt.get("block_align") or 2))
        if byte_rate <= 0:
            return None

        payload_offset = int(data["data_payload_offset"])
        file_size = path.stat().st_size
        total_payload = max(0, file_size - payload_offset)
        total_dur = total_payload / float(byte_rate)

        tracker = AudioActivityTracker(
            silence_min_duration_secs=silence_min_duration_secs,
            silence_threshold_db=silence_threshold_db,
            no_audio_timeout_secs=no_audio_timeout_secs,
            dead_signal_threshold_db=dead_signal_threshold_db,
            dead_peak_lsb_threshold=dead_peak_lsb_threshold,
            break_grace_secs=break_grace_secs,
        )

        # Sample a compact 4KB slice every 0.5s using seek() to cut SD card read I/O on Pi 3B
        step_bytes = max(block_align, ((byte_rate // 2) // block_align) * block_align)
        sample_bytes = min(step_bytes, max(block_align, (4096 // block_align) * block_align))
        offset = 0
        while offset < total_payload:
            handle.seek(payload_offset + offset)
            chunk = handle.read(sample_bytes)
            if not chunk:
                break
            offset += step_bytes
            elapsed = min(total_dur, offset / float(byte_rate))
            tracker.feed_pcm(chunk, elapsed, bit_depth=bit_depth)

    summary = tracker.finalize(total_duration_secs=round(total_dur, 2))
    if cache_to_sidecar:
        meta = read_recording_metadata(path)
        meta.update(summary)
        write_recording_metadata(path, meta)
    return summary
