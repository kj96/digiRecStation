

# Plug USB mic and record

 - When usb dongle is present it start to record nd save



### Record Path: /home/ka/.recordings/



## create the Recording Script
nano /opt/digiRecStation/start_recording.sh




## Create a Systemd Background Service
sudo nano /etc/systemd/system/usb-mic-record.service

```toml
[Unit]
Description=Auto Record USB Mic

[Service]
Type=simple
ExecStart=/opt/digiRecStation/start_recording.sh
User=ka
```


sudo systemctl daemon-reload

sudo systemctl start usb-mic-record.service




## Create the Udev Trigger Rule

sudo nano /etc/udev/rules.d/99-usb-mic.rules

```
ACTION=="add", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTRS{idVendor}=="4c4a", ATTRS{idProduct}=="4155", RUN+="/bin/systemctl start usb-mic-record.service"
```

sudo udevadm control --reload-rules



