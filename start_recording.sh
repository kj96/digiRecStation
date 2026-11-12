#!/usr/bin/env bash
set -u

# ==============================================================================
# CONFIGURATION
# ==============================================================================
# Max duration per audio file in minutes (can also be overridden via systemd env)
MAX_DURATION_MINS="${MAX_DURATION_MINS:-30}"

OUTPUT_DIR="/home/ka/.recordings/digiv1.1"
ALSA_DEVICE="hw:CARD=Device,DEV=0"
CARD_PROC_PATH="/proc/asound/Device"
SAMPLE_RATE=48000
CHANNELS=1
FORMAT="S16_LE"

DURATION_SECS=$((MAX_DURATION_MINS * 60))
CURRENT_FILE=""
ARECORD_PID=""
STOP_REQUESTED=0

mkdir -p "$OUTPUT_DIR"

# ==============================================================================
# WAV HEADER REPAIR & DISK FLUSH
# ==============================================================================
# Repairs the RIFF (offset 4) and data (offset 40) byte-size headers if arecord
# aborts early due to a sudden USB disconnect, and flushes OS RAM buffers to SD.
finalize_wav() {
    local file="$1"
    [[ -z "$file" || ! -f "$file" ]] && return 0

    local size
    size=$(stat -c%s "$file" 2>/dev/null || echo 0)

    # Delete empty stub files (a bare WAV header with 0 audio is 44 bytes)
    if (( size <= 44 )); then
        rm -f "$file"
        return 0
    fi

    python3 - "$file" << 'EOF'
import os, struct, sys
path = sys.argv[1]
size = os.path.getsize(path)
if size > 44:
    with open(path, "r+b") as f:
        f.seek(4)
        f.write(struct.pack("<I", size - 8))
        f.seek(40)
        f.write(struct.pack("<I", size - 44))
        f.flush()
        os.fsync(f.fileno())
EOF
    sync "$file" 2>/dev/null || sync
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] Saved & finalized: $file (${size} bytes)"
}

# ==============================================================================
# SIGNAL HANDLING (Graceful Service Stop / Reboot)
# ==============================================================================
cleanup() {
    STOP_REQUESTED=1
    echo "[$(date +'%Y-%m-%d %H:%M:%S')] Stop signal received. Flushing in-progress recording..."
    if [[ -n "$ARECORD_PID" ]] && kill -0 "$ARECORD_PID" 2>/dev/null; then
        kill -INT "$ARECORD_PID" 2>/dev/null
        wait "$ARECORD_PID" 2>/dev/null
    fi
    finalize_wav "$CURRENT_FILE"
    exit 0
}

trap cleanup SIGINT SIGTERM SIGHUP

# ==============================================================================
# MAIN RECORDING LOOP
# ==============================================================================
# Wait for ALSA device nodes to settle after USB plug-in
sleep 5

echo "[$(date +'%Y-%m-%d %H:%M:%S')] Starting chunked recording (${MAX_DURATION_MINS}m per file)..."

while (( STOP_REQUESTED == 0 )); do
    # Verify the USB audio card is physically present before starting a chunk
    if [[ ! -e "$CARD_PROC_PATH" ]]; then
        echo "[$(date +'%Y-%m-%d %H:%M:%S')] USB receiver disconnected. Exiting cleanly."
        exit 0
    fi

    TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
    CURRENT_FILE="${OUTPUT_DIR}/recording_${TIMESTAMP}.wav"

    # Run arecord in background and wait so Bash can trap signals immediately
    /usr/bin/arecord -D "$ALSA_DEVICE" \
        -f "$FORMAT" \
        -c "$CHANNELS" \
        -r "$SAMPLE_RATE" \
        -d "$DURATION_SECS" \
        "$CURRENT_FILE" &
    ARECORD_PID=$!

    wait "$ARECORD_PID"
    EXIT_CODE=$?
    ARECORD_PID=""

    # Always repair header and fsync the chunk whether it finished or disconnected
    finalize_wav "$CURRENT_FILE"
    CURRENT_FILE=""

    # If arecord exited with an error (e.g., sudden USB unplug)
    if (( EXIT_CODE != 0 && STOP_REQUESTED == 0 )); then
        echo "[$(date +'%Y-%m-%d %H:%M:%S')] arecord exited with code ${EXIT_CODE}. Checking hardware state..."
        sleep 2
        if [[ ! -e "$CARD_PROC_PATH" ]]; then
            echo "[$(date +'%Y-%m-%d %H:%M:%S')] USB device removed. Session complete."
            exit 0
        fi
        echo "[$(date +'%Y-%m-%d %H:%M:%S')] Transient USB glitch detected; resuming in new file..."
    fi
done
