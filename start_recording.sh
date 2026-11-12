#!/bin/bash
# Wait for ALSA device files to fully populate after plug-in


sleep 5
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")

# Use CARD=Device to automatically track the mic regardless of card number
/usr/bin/arecord -D hw:CARD=Device,DEV=0 -f S16_LE -c 1 -r 48000 /home/ka/.recordings/digiv1.1/recording_${TIMESTAMP}.wav
