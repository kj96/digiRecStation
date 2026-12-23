"""Audio integrity inspection, capture backends, activity analysis, and live-stream fan-out."""

from digirec.audio.activity import (
    AudioActivityTracker,
    NoAudioSpan,
    PcmFrameMetrics,
    SilenceSpan,
    analyze_pcm_frame,
    analyze_wav_activity,
)
from digirec.audio.backends import AudioBackendCommand, build_capture_command, build_encoder_command
from digirec.audio.integrity import (
    AudioFileInfo,
    WavRepairResult,
    build_wav_header,
    inspect_audio_file,
    inspect_wav_header,
    parse_recording_timestamp,
    repair_wav_header,
)
from digirec.audio.live_stream import LiveStreamServer, compute_pcm_levels

__all__ = [
    "AudioActivityTracker",
    "AudioBackendCommand",
    "AudioFileInfo",
    "LiveStreamServer",
    "NoAudioSpan",
    "PcmFrameMetrics",
    "SilenceSpan",
    "WavRepairResult",
    "analyze_pcm_frame",
    "analyze_wav_activity",
    "build_capture_command",
    "build_encoder_command",
    "build_wav_header",
    "compute_pcm_levels",
    "inspect_audio_file",
    "inspect_wav_header",
    "parse_recording_timestamp",
    "repair_wav_header",
]
