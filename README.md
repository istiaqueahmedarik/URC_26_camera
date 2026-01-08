# Multi-Camera RTSP Streaming System with UDP Broadcast Discovery

A GStreamer-based RTSP streaming system with dynamic pipeline support and GTK+ GUI receiver.

## Features

### Server (`stream_cameras.py`)
- **Multi-camera RTSP streaming** over UDP transport
- **UDP broadcast** of camera status for auto-discovery
- **Low-latency H.264 encoding** with x264enc (zero-latency tuning)
- **Configurable** camera routes and device paths

### Receiver GUI (`receiver_gui.py`)
- **Auto-discovery** of cameras via UDP broadcast listening
- **Dynamic video windows** - add/remove streams on the fly
- **Dropdown selection** for streams and formats
- **Multiple simultaneous streams** support
- **Manual URL entry** for direct RTSP connection
- **GTK3 interface** with GStreamer video overlay integration

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                         SERVER                                   │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────────┐   │
│  │   Camera 1   │    │   Camera 2   │    │   Camera N       │   │
│  │ /dev/video0  │    │ /dev/video2  │    │ /dev/videoX      │   │
│  └──────┬───────┘    └──────┬───────┘    └────────┬─────────┘   │
│         │                   │                      │             │
│         └───────────────────┼──────────────────────┘             │
│                             │                                    │
│                    ┌────────┴────────┐                           │
│                    │  GStreamer      │                           │
│                    │  RTSP Server    │                           │
│                    │  (Port 8555)    │                           │
│                    └────────┬────────┘                           │
│                             │                                    │
│              ┌──────────────┴───────────────┐                    │
│              │                              │                    │
│     ┌────────┴────────┐          ┌──────────┴─────────┐         │
│     │   RTSP/UDP      │          │   UDP Broadcast    │         │
│     │   Streams       │          │   Status (5000)    │         │
│     └────────┬────────┘          └──────────┬─────────┘         │
└──────────────┼──────────────────────────────┼───────────────────┘
               │                              │
               │         Network              │
               │                              │
┌──────────────┼──────────────────────────────┼───────────────────┐
│              │         RECEIVER             │                    │
│     ┌────────┴────────┐          ┌──────────┴─────────┐         │
│     │   GStreamer     │          │   Camera Discovery │         │
│     │   RTSP Client   │          │   (UDP Listener)   │         │
│     └────────┬────────┘          └──────────┬─────────┘         │
│              │                              │                    │
│              └──────────────┬───────────────┘                    │
│                             │                                    │
│                    ┌────────┴────────┐                           │
│                    │    GTK3 GUI     │                           │
│                    │ Dynamic Windows │                           │
│                    │  + Dropdowns    │                           │
│                    └─────────────────┘                           │
└─────────────────────────────────────────────────────────────────┘
```

## Requirements

### System Dependencies

```bash
# GStreamer and GTK dependencies
sudo apt update
sudo apt install -y \
    gstreamer1.0-tools \
    gstreamer1.0-plugins-base \
    gstreamer1.0-plugins-good \
    gstreamer1.0-plugins-bad \
    gstreamer1.0-plugins-ugly \
    gstreamer1.0-libav \
    gstreamer1.0-x \
    gir1.2-gst-plugins-base-1.0 \
    gir1.2-gstreamer-1.0 \
    gir1.2-gst-rtsp-server-1.0 \
    gir1.2-gtk-3.0 \
    python3-gi \
    libcairo2-dev \
    libgirepository1.0-dev
```

### Python Environment

```bash
# Create virtual environment (optional)
python3 -m venv myenv
source myenv/bin/activate

# PyGObject should be available through system packages
# but if needed:
pip install PyGObject
```

## Usage

### 1. Start the Camera Server

```bash
# Activate environment
source myenv/bin/activate

# Run the server
python "stream_cameras .py"
```

The server will:
- Start RTSP streams on port 8555
- Broadcast camera status via UDP on port 5000

### 2. Configure Cameras

Edit `stream_cameras .py` and modify the `camera_config` dictionary:

```python
camera_config = {
    "/cam1": "/dev/video0",
    "/cam2": "/dev/video2",
    "/cam3": "/dev/video4",
}
```

Find your cameras with:
```bash
ls /dev/video*
```

### 3. Start the Receiver GUI

On another machine (or the same machine):

```bash
# Activate environment
source myenv/bin/activate

# Run the receiver
python receiver_gui.py
```

### 4. Using the GUI

1. **Auto-discovery**: Cameras will appear automatically in the dropdown
2. **Add windows**: Click "+ Add Video Window" for multiple streams
3. **Select stream**: Use the dropdown to pick a camera
4. **Play**: Click "▶ Play" to start the stream
5. **Manual URL**: Enter an RTSP URL directly if needed

## Stream URLs

Once the server is running, streams are available at:

```
rtsp://<SERVER_IP>:8555/cam1
rtsp://<SERVER_IP>:8555/cam2
...
```

### Server-side Profiles (reduce bandwidth / CPU for real)

By default, the receiver GUI's **Resolution** / **FPS** controls only affect **local playback**
(it scales / drops frames after the stream is already received). That does **not** reduce network usage.

To actually reduce network bandwidth and server CPU, the server can expose multiple RTSP mount points
with different capture/encode settings (profiles). In the default configuration provided in
[stream_cameras.py](stream_cameras.py), these routes are created:

```
rtsp://<SERVER_IP>:8555/cam1       # default profile (med)
rtsp://<SERVER_IP>:8555/cam1_low   # lower resolution/fps/bitrate
rtsp://<SERVER_IP>:8555/cam1_high  # higher resolution/bitrate
```

Selecting one of these profile URLs in the receiver will **actually change** what the server sends.

Test with VLC:
```bash
vlc rtsp://192.168.1.100:8555/cam1
```

Or with ffplay:
```bash
ffplay -rtsp_transport udp rtsp://192.168.1.100:8555/cam1
```

## Configuration Options

### Server Settings

| Parameter | Default | Description |
|-----------|---------|-------------|
| RTSP_PORT | 8555 | Port for RTSP streams |
| BROADCAST_PORT | 5000 | UDP port for camera status broadcast |
| Resolution | 640x480 | Video resolution |
| Framerate | 30 fps | Video framerate |
| Bitrate | 2000 kbps | H.264 encoding bitrate |

### Encoding Pipeline

The server uses this GStreamer pipeline:

```
v4l2src device=/dev/videoX 
! video/x-raw,width=640,height=480,framerate=30/1 
! videoconvert 
! x264enc tune=zerolatency speed-preset=ultrafast bitrate=2000 key-int-max=15 
! rtph264pay name=pay0 pt=96 config-interval=1
```

In profile mode, the same pipeline shape is used but `width/height/framerate/bitrate` change per profile.

### Receiver Pipeline

The client uses this pipeline for low-latency playback:

```
rtspsrc location="rtsp://..." latency=100 protocols=udp 
! rtph264depay 
! h264parse 
! avdec_h264 
! videoconvert 
! autovideosink
```

## UDP Broadcast Protocol

The server broadcasts JSON messages every 2 seconds:

```json
{
    "type": "camera_status",
    "server_ip": "192.168.1.100",
    "rtsp_port": "8555",
    "cameras": [
        {
            "route": "/cam1",
            "device": "/dev/video0",
            "rtsp_url": "rtsp://192.168.1.100:8555/cam1",
            "status": "active"
        }
    ],
    "timestamp": 1704672000.123,
    "formats": ["H264"],
    "resolutions": ["640x480", "1280x720", "1920x1080"]
}
```

## Troubleshooting

### No video output
```bash
# Check if camera device exists
ls -la /dev/video*

# Test camera with gst-launch
gst-launch-1.0 v4l2src device=/dev/video0 ! videoconvert ! autovideosink
```

### RTSP connection fails
```bash
# Check if server is running
netstat -tuln | grep 8555

# Test UDP broadcast reception
nc -u -l 5000
```

### GUI doesn't show video
```bash
# Ensure X11 forwarding if remote
export DISPLAY=:0

# Check GStreamer plugins
gst-inspect-1.0 rtspsrc
gst-inspect-1.0 avdec_h264
```

## License

MIT License - Free to use and modify.
