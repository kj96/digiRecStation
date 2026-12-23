---
name: audio-disconnect-audit
description: Reproduce and verify sudden USB disconnect recovery, chunk rollover boundaries, WAV/FLAC header repair integrity, and empty stub file cleanup in digiRecStation. Use when auditing recording resilience or diagnosing truncated or unplayable audio files. Don't use for frontend CSS/UI styling or Bluetooth scanning.
---

# Audio Disconnect Audit

Test and verify that sudden USB unplugs, signal interrupts, and chunk rollovers always yield valid, playable audio files with zero empty stubs.

## Workflow

1. **Verify Signal & Disconnect Finalization**
   - Confirm `SIGINT`, `SIGTERM`, and `SIGHUP` terminate the capture subprocess cleanly, wait for exit, repair headers, and flush via `os.fsync()`.
   - Confirm `<= 44`-byte stub WAV files (header-only captures from instant disconnects) are deleted automatically.

2. **Test Chunk Rollover & Sudden Truncation**
   - Run automated recovery tests without hardware:
     ```bash
     pytest -q -k "wav or disconnect or rollover or stub"
     ```
   - Inspect [wav-flac-integrity.md](./references/wav-flac-integrity.md) for byte-offset header repair rules.

3. **Validate Output Media Integrity**
   - Verify repaired files parse cleanly using Python's `wave` module AND `ffprobe`:
     ```bash
     ffprobe -v error -show_entries format=duration,size -show_entries stream=sample_rate,channels,codec_name <file>
     ```
   - Confirm reported `RIFF` size (`file_size - 8`) and `data` chunk size (`file_size - data_offset - 8`, typically `file_size - 44`) match actual bytes on disk.

4. **Audit Live-Stream Decoupling**
   - Simulate a dropped or stalled live-stream consumer while writing a synthetic chunk; confirm zero missed writes or dropped disk bytes.
