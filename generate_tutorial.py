content = r"""# Deep Dive: Python Real-Time Video Steaming with GStreamer

This tutorial provides a comprehensive breakdown of `stream_cameras.py` (The Server) and `receiver_gui.py` (The Client). We will explore the architecture, the GStreamer pipelines, the networking protocols, and the GUI integration.

---

## 🏗️ 1. Architecture Overview

This system is designed to stream video from a Linux computer (e.g., a Raspberry Pi or a laptop on a rover) to a client computer (the Mission Control) over a local network.

### High-Level Block Diagram

```text
+----------------------+                           +-----------------------+
|   SERVER (Robot)     |                           |    CLIENT (Laptop)    |
| stream_cameras.py    |                           | receiver_gui.py       |
|                      |         Network           |                       |
|  [Camera /dev/video0]|                           | [GUI Window]          |
|          |           |                           |      |                |
|  [GStreamer Pipeline]|  ---------------------->  | [GStreamer Decoder]   |
|  (Encode H.264/RTP)  |      RTSP Stream (Video)  | (Decode -> Display)   |
|          |           |                           |                       |
|  [UDP Broadcaster]   |  - - - - - - - - - - - -> | [UDP Listener]        |
|  "I am here! IP:..." |      UDP Broadcast (Disc.)| "Oh, found a camera!" |
+----------------------+                           +-----------------------+
```

### Key Technologies
*   **Python**: The glue code that manages the logic.
*   **GStreamer**: The core multimedia framework. It handles capturing, processing, encoding, sending, receiving, decoding, and displaying video.
*   **RTSP (Real Time Streaming Protocol)**: The standard control protocol for the video stream. It acts like a remote control (Play, Pause, Setup).
*   **RTP (Real-time Transport Protocol)**: The actual packets of video data flying over the network.
*   **UDP Broadcast**: A discovery mechanism so you don't have to manually type IP addresses.
*   **GTK+ (via PyGObject)**: The graphics library used for the user interface on the receiver.

---

## 🏭 2. The Engine: GStreamer Pipelines Explained

GStreamer works by connecting "Elements" together into a "Phone Line". Data flows from a **Source** to a **Sink**.

### The Anatomy of a Pipeline
Example: `v4l2src ! videoconvert ! x264enc ! rtph264pay ! udpsink`

1.  **Source (`v4l2src`)**: "Video 4 Linux 2 Source". This talks to the Linux kernel driver to get raw image data from the USB webcam.
2.  **Filter/Converter (`videoconvert`)**: Cameras output raw data in different color formats (YUY2, RGB, etc.). The encoder needs a specific format (usually I420). This element automatically translates the colors.
3.  **Encoder (`x264enc`)**: 
    *   **Raw Video**: 1920x1080 at 30fps is ~1.5 Gigabits per second. Too big for WiFi!
    *   **Encoded Video**: H.264 compresses this down to ~2-5 Megabits per second by only storing *changes* between frames.
    *   *Parameters*: `tune=zerolatency` tells the encoder "Don't buffer frames to look for better compression, send them NOW."
4.  **Payloader (`rtph264pay`)**: You can't just send a raw H.264 file stream over the network. It needs to be chopped into network packets with timestamps. RTP does this.
5.  **Sink**: In our case, the `GstRtspServer` manages the sink internally (sending it to the client).

---

## 📤 3. Deep Dive: The Server (`stream_cameras.py`)

This script has two main jobs: running the RTSP Server and broadcasting existence.

### Class: `CameraStatusBroadcaster` (The Discovery Logic)
This runs in a separate **Thread**. Why? Because the main thread is busy waiting for RTSP connections.
*   **Socket Creation**: `socket(AF_INET, SOCK_DGRAM)`. `DGRAM` means UDP. `SO_BROADCAST` is essential—it allows sending to `255.255.255.255` (everyone).
*   **The Loop**: Every 2 seconds, it packages a JSON object containing `[route, rtsp_port, width, height]` and blasts it out.

### Class: `MultiCamRTSPServer` (The Video Logic)
This uses `GstRtspServer`.
*   **Factory Pattern**: We don't create a pipeline immediately. We create a `GstRtspServer.RTSPMediaFactory`.
*   **The Launch String**: We give the factory a string description of the pipeline (e.g., `( v4l2src ... ! x264enc ... ! pay0 )`). 
*   **Lazy Execution**: The camera is **OFF** until a client connects. When you click "Play" in the receiver, the Server instantiates the pipeline and turns the camera on. When you disconnect, it destroys it.

### Codec Comparison (Why multiple profiles?)
We define profiles in `STREAM_PROFILES`:
*   **H.264 (`x264enc`)**: Good compression, standard compatibility. Requires CPU on the sender to compress.
    *   *High*: 720p, high bitrate (Clear picture, higher bandwidth).
    *   *Low*: 540p, low bitrate (Blurry, but works on bad WiFi).
*   **MJPEG (`rtpjpegpay`)**: Motion JPEG. It's just a stream of JPEG images.
    *   *Why use it?* Many cameras do hardware JPEG compression. If we use MJPEG, the CPU doesn't have to work hard to compress video; it just passes the camera's data along. Great for low-power Raspberry Pis.
*   **VP8/VP9**: Web-standard codecs. Good alternatives if H.264 licensing is a concern.

---

## 📺 4. Deep Dive: The Client (`receiver_gui.py`)

This is a GTK application. It needs to integrate the GStreamer video window into a GTK widget.

### The Display Backend (`detect_display_backend`)
This is crucial for cross-platform support.
*   **Linux (X11)**: Uses `xvimagesink` or `gtksink`. We need to pass the **XID** (Window ID) to GStreamer so it knows which rectangle to draw in.
*   **Linux (Wayland)**: X11 hacks don't work. We must use `gtksink` which provides a proper GTK widget.
*   **Windows**: Uses `d3dvideosink` (Direct3D). We pass the `HWND` (Windows Handle).

### Pipeline Construction (`_build_pipeline`)
The receiver builds a pipeline dynamically based on user settings:
1.  **Source**: `rtspsrc location=... latency=0`.
    *   `latency=0`: Tells GStreamer "Don't buffer 2 seconds of video to ensure smoothness. Play it instant, even if it jitters."
2.  **Depayloader**: `rtph264depay`. Opens the RTP network envelopes.
3.  **Parser**: `h264parse`. Organizes the H.264 byte stream so the decoder can read it.
4.  **Decoder**: `avdec_h264` (Standard software decoder) or `decodebin` (Auto-selects, potentially hardware).
5.  **Sink**: The video display element selected by the backend check.

### Threading Model
*   **GUI Thread**: The GTK Main Loop handles button clicks and window drawing.
*   **GStreamer Bus**: GStreamer runs in its own threads. It communicates with the GUI via the `bus`.
    *   `bus.connect("message", ...)`: This acts like an interrupt. When an error happens or a new frame is ready, GStreamer signals the GUI thread.
    *   `Gdk.threads_enter()` / `leave()`: (Implicit in Python 3/Gtk3) Ensures we don't crash GTK by updating the UI from a background thread.

---

## 🛠️ 5. Advanced Concepts & Tuning

### Latency vs. Smoothness
*   **Jitter Buffer**: Network packets arrive at uneven intervals. A buffer smooths this out (e.g., waiting 200ms).
*   **Low Latency**: We set `latency=0` or `100` ms. This is critical for driving a robot. You want to see the obstacle *now*, not 2 seconds ago. If a packet is lost, you effectively see a glitch, rather than a pause.

### UDP vs TCP
*   **UDP (Default)**: "Fire and forget". Fastest. If a packet drops, the video artifacts briefly, but the stream keeps going.
*   **TCP**: "Reliable". If a packet drops, it asks for it again. This causes the video to pause/buffer. Terrible for real-time control, good for recording security footage.

---

## 🐛 6. Troubleshooting Guide

#### "Error: Gst not found"
*   You are missing the GStreamer system libraries. `pip install` only installs Python bindings. You need `sudo apt install gstreamer1.0-tools ...`

#### Video is green / corrupted / gray artifacts
*   **Packet Loss**: Your WiFi is too weak for the bitrate.
    *   *Fix*: Switch to "Low" profile.
    *   *Fix*: Lower the FPS.
*   **Decoding Error**: The keyframe (I-frame) was lost. The decoder needs a full image to fix the picture. It will fix itself in a few seconds (or set `key-int-max` lower on server).

#### "No Video" (Black Screen)
*   **Firewall**: 
    *   Port `8554` (RTSP) needs to be open (TCP).
    *   Port `5000` (Broadcast) needs to be open (UDP).
    *   RTP ports (usually a range like `50000-50004`) need to be open (UDP).
*   **Wrong Device**: The server might be trying to open `/dev/video0` but your camera is at `/dev/video2`. Check `v4l2-ctl --list-devices`.

#### High Latency (Video is 2 seconds behind)
*   Check the "Buffer" setting in the receiver. Set it to "Low Latency".
*   Some cameras have internal buffers.
*   The `x264enc` on the server might be trying to look ahead. Ensure `tune=zerolatency` is used.
"""

with open("tutorial.md", "w") as f:
    f.write(content)
