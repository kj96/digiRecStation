# WAV & FLAC Integrity Rules

- **Standard 44-byte PCM WAV Header:**
  - Bytes `0..3`: `b"RIFF"`
  - Bytes `4..7`: `uint32_le` (`file_size - 8`)
  - Bytes `8..11`: `b"WAVE"`
  - Bytes `36..39`: `b"data"`
  - Bytes `40..43`: `uint32_le` (`file_size - 44`)
- **Non-44-byte WAV Headers (e.g., FFmpeg `LIST`/`INFO` chunks):**
  - Scan chunks starting at offset `12` (`id` + `uint32_le size`) to locate the true `data` chunk rather than assuming offset `40` when extra metadata chunks exist!
  - Repair `RIFF` size at offset `4` (`file_size - 8`) and the discovered `data` chunk size at `data_header_offset + 4` (`file_size - data_payload_offset`).
- **Stub Cleanup:**
  - Any `.wav` file with size `<= 44` bytes (or `0` payload frames) is removed after finalization.
- **FLAC / Ogg / MP3:**
  - Validate with `ffprobe` / container sync checks; warn users in UI that `wav` and chunked `flac` tolerate sudden power loss better than buffered compressed streams.
