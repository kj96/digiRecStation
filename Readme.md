




# reload service
sudo systemctl daemon-reload
# Start service
sudo systemctl start usb-mic-record.service




#  ## Udev Trigger Rule
#
#   sudo nano /etc/udev/rules.d/99-usb-mic.rules 
#
#   ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTRS{idVendor}=="4c4a", ATTRS{idProduct}=="4155", RUN+="/bin/systemctl start usb-mic-record.service"
#
#   # Save the file
#
#   # Reload rules
sudo udevadm control --reload-rules




# Check device disconnect event logs 
journalctl -u usb-mic-record.service -n 10
