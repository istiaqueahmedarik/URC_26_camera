import sys
import os
import socket
import json
import threading
import platform
import gi

try:
    gi.require_version('Gtk', '3.0')
    gi.require_version('Gst', '1.0')
    gi.require_version('GstVideo', '1.0')
except ValueError as e:
    print(f"Error: {e}")
    print("Please ensure you have installed GTK3 and GStreamer")
    if platform.system() == "Linux":
        print("Run: sudo apt install gir1.2-gtk-3.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-gtk3")
    elif platform.system() == "Windows":
        print("Install MSYS2 and run: pacman -S mingw-w64-x86_64-gtk3 mingw-w64-x86_64-gstreamer")
    sys.exit(1)

from gi.repository import Gtk, Gst, GstVideo, GLib, Gdk


def detect_display_backend():
    system = platform.system()

    if system == "Windows":
        return "windows"
    elif system == "Darwin":
        return "macos"
    elif system == "Linux":
        wayland_display = os.environ.get('WAYLAND_DISPLAY')
        xdg_session = os.environ.get('XDG_SESSION_TYPE', '').lower()

        if wayland_display or xdg_session == 'wayland':
            return "wayland"

        x_display = os.environ.get('DISPLAY')
        if x_display or xdg_session == 'x11':
            return "x11"

        return "x11"

    return "unknown"


DISPLAY_BACKEND = detect_display_backend()
print(f"[Platform] Detected display backend: {DISPLAY_BACKEND}")

if DISPLAY_BACKEND == "x11":
    try:
        gi.require_version('GdkX11', '3.0')
        from gi.repository import GdkX11
        HAS_X11 = True
    except (ValueError, ImportError):
        HAS_X11 = False
        print("[Platform] GdkX11 not available, will use gtksink fallback")
else:
    HAS_X11 = False


class CameraDiscovery:

    def __init__(self, listen_port=5000):
        self.listen_port = listen_port
        self.running = False
        self.thread = None
        self.cameras = []
        self.server_info = {}
        self.on_update_callback = None

        # Create UDP socket for listening
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # 1 second timeout for checking running status
        self.sock.settimeout(1.0)

    def set_on_update(self, callback):
        self.on_update_callback = callback

    def _listen_loop(self):
        try:
            self.sock.bind(('', self.listen_port))
            print(
                f"[Discovery] Listening for camera broadcasts on port {self.listen_port}")
        except Exception as e:
            print(f"[Discovery] Error binding to port: {e}")
            return

        while self.running:
            try:
                data, addr = self.sock.recvfrom(4096)
                message = json.loads(data.decode('utf-8'))

                if message.get('type') == 'camera_status':
                    self.server_info = {
                        'server_ip': message.get('server_ip'),
                        'rtsp_port': message.get('rtsp_port'),
                        'formats': message.get('formats', ['H264']),
                        'resolutions': message.get('resolutions', ['640x480'])
                    }
                    self.cameras = message.get('cameras', [])

                    print(
                        f"[Discovery] Received update from {addr[0]}: {len(self.cameras)} cameras")

                    # Call the update callback on the main thread
                    if self.on_update_callback:
                        GLib.idle_add(self.on_update_callback,
                                      self.cameras, self.server_info)

            except socket.timeout:
                continue
            except json.JSONDecodeError as e:
                print(f"[Discovery] Invalid JSON received: {e}")
            except Exception as e:
                if self.running:
                    print(f"[Discovery] Error: {e}")

    def start(self):
        if not self.running:
            self.running = True
            self.thread = threading.Thread(
                target=self._listen_loop, daemon=True)
            self.thread.start()

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2.0)
        self.sock.close()
        print("[Discovery] Stopped")


class VideoWindow(Gtk.Box):
    RESOLUTIONS = ["Auto", "1920x1080", "1280x720",
                   "854x480", "640x480", "640x360", "320x240"]
    FPS_OPTIONS = ["Auto", "60", "30", "25", "20", "15", "10", "5"]
    BUFFER_MODES = ["Low Latency", "Balanced", "Smooth"]
    PROTOCOLS = ["UDP", "TCP", "UDP+TCP"]

    def __init__(self, parent_app, window_id):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=5)

        self.parent_app = parent_app
        self.window_id = window_id
        self.pipeline = None
        self.videosink = None
        self.current_url = None
        self.video_widget = None
        self._stream_meta_by_url = {}

        self.set_size_request(400, 300)
        self.set_margin_start(5)
        self.set_margin_end(5)
        self.set_margin_top(5)
        self.set_margin_bottom(5)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)

        self.title_label = Gtk.Label(label=f"Video {window_id}")
        self.title_label.set_xalign(0)
        header.pack_start(self.title_label, True, True, 0)

        close_btn = Gtk.Button(label="✕")
        close_btn.connect("clicked", self.on_close)
        header.pack_end(close_btn, False, False, 0)

        self.pack_start(header, False, False, 0)

        self.video_frame = Gtk.Frame()
        self.video_frame.set_size_request(400, 250)

        self.placeholder = Gtk.Label(label="No video")
        self.placeholder.override_background_color(
            Gtk.StateFlags.NORMAL,
            Gdk.RGBA(0, 0, 0, 1)
        )
        self.placeholder.override_color(
            Gtk.StateFlags.NORMAL,
            Gdk.RGBA(0.5, 0.5, 0.5, 1)
        )
        self.video_frame.add(self.placeholder)
        self.pack_start(self.video_frame, True, True, 0)

        controls1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)

        self.stream_combo = Gtk.ComboBoxText()
        self.stream_combo.set_entry_text_column(0)
        self.stream_combo.append_text("Select Stream...")
        self.stream_combo.set_active(0)
        controls1.pack_start(self.stream_combo, True, True, 0)

        self.play_btn = Gtk.Button(label="▶ Play")
        self.play_btn.connect("clicked", self.on_play)
        controls1.pack_start(self.play_btn, False, False, 0)

        self.stop_btn = Gtk.Button(label="⏹ Stop")
        self.stop_btn.connect("clicked", self.on_stop)
        self.stop_btn.set_sensitive(False)
        controls1.pack_start(self.stop_btn, False, False, 0)

        self.pack_start(controls1, False, False, 0)

        settings_expander = Gtk.Expander(label="⚙ Stream Settings")
        settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        settings_box.set_margin_start(10)
        settings_box.set_margin_end(10)
        settings_box.set_margin_top(5)
        settings_box.set_margin_bottom(5)

        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        res_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        res_label = Gtk.Label(label="Resolution:")
        res_box.pack_start(res_label, False, False, 0)
        self.resolution_combo = Gtk.ComboBoxText()
        for res in self.RESOLUTIONS:
            self.resolution_combo.append_text(res)
        self.resolution_combo.set_active(0)
        self.resolution_combo.set_tooltip_text(
            "Output resolution (Auto = original)")
        res_box.pack_start(self.resolution_combo, False, False, 0)
        row1.pack_start(res_box, False, False, 0)

        fps_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        fps_label = Gtk.Label(label="FPS:")
        fps_box.pack_start(fps_label, False, False, 0)
        self.fps_combo = Gtk.ComboBoxText()
        for fps in self.FPS_OPTIONS:
            self.fps_combo.append_text(fps)
        self.fps_combo.set_active(0)
        self.fps_combo.set_tooltip_text("Frame rate limit (Auto = original)")
        fps_box.pack_start(self.fps_combo, False, False, 0)
        row1.pack_start(fps_box, False, False, 0)

        settings_box.pack_start(row1, False, False, 0)

        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        enc_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        enc_label = Gtk.Label(label="Encoding:")
        enc_box.pack_start(enc_label, False, False, 0)
        self.format_combo = Gtk.ComboBoxText()
        self.format_combo.append_text("H264")
        self.format_combo.append_text("H265/HEVC")
        self.format_combo.append_text("MJPEG")
        self.format_combo.append_text("VP8")
        self.format_combo.append_text("VP9")
        self.format_combo.set_active(0)
        self.format_combo.set_tooltip_text("Video encoding format")
        enc_box.pack_start(self.format_combo, False, False, 0)
        row2.pack_start(enc_box, False, False, 0)

        proto_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        proto_label = Gtk.Label(label="Protocol:")
        proto_box.pack_start(proto_label, False, False, 0)
        self.protocol_combo = Gtk.ComboBoxText()
        for proto in self.PROTOCOLS:
            self.protocol_combo.append_text(proto)
        self.protocol_combo.set_active(0)
        self.protocol_combo.set_tooltip_text("RTSP transport protocol")
        proto_box.pack_start(self.protocol_combo, False, False, 0)
        row2.pack_start(proto_box, False, False, 0)

        settings_box.pack_start(row2, False, False, 0)

        row3 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        buf_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        buf_label = Gtk.Label(label="Buffer:")
        buf_box.pack_start(buf_label, False, False, 0)
        self.buffer_combo = Gtk.ComboBoxText()
        for mode in self.BUFFER_MODES:
            self.buffer_combo.append_text(mode)
        self.buffer_combo.set_active(0)
        self.buffer_combo.set_tooltip_text(
            "Buffer mode affects latency vs smoothness")
        buf_box.pack_start(self.buffer_combo, False, False, 0)
        row3.pack_start(buf_box, False, False, 0)

        lat_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        lat_label = Gtk.Label(label="Latency (ms):")
        lat_box.pack_start(lat_label, False, False, 0)
        self.latency_spin = Gtk.SpinButton.new_with_range(0, 2000, 50)
        self.latency_spin.set_value(0)
        self.latency_spin.set_tooltip_text(
            "RTSP buffer latency in milliseconds")
        lat_box.pack_start(self.latency_spin, False, False, 0)
        row3.pack_start(lat_box, False, False, 0)

        settings_box.pack_start(row3, False, False, 0)

        row4 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        self.sync_check = Gtk.CheckButton(label="A/V Sync")
        self.sync_check.set_active(True)
        self.sync_check.set_tooltip_text("Synchronize audio and video")
        row4.pack_start(self.sync_check, False, False, 0)

        self.drop_check = Gtk.CheckButton(label="Drop Late Frames")
        self.drop_check.set_active(False)
        self.drop_check.set_tooltip_text("Drop frames that arrive too late")
        row4.pack_start(self.drop_check, False, False, 0)

        self.hw_decode_check = Gtk.CheckButton(label="HW Decode")
        self.hw_decode_check.set_active(False)
        self.hw_decode_check.set_tooltip_text(
            "Try hardware-accelerated decoding (if available)")
        row4.pack_start(self.hw_decode_check, False, False, 0)

        settings_box.pack_start(row4, False, False, 0)

        settings_expander.add(settings_box)
        self.pack_start(settings_expander, False, False, 0)

        self.status_label = Gtk.Label(label="Ready")
        self.status_label.set_xalign(0)
        self.pack_start(self.status_label, False, False, 0)

    def update_stream_list(self, cameras):
        self._stream_meta_by_url = {
            c.get('rtsp_url'): c for c in cameras if c.get('rtsp_url')}

        current_text = self.stream_combo.get_active_text()

        model = self.stream_combo.get_model()
        while len(model) > 1:
            self.stream_combo.remove(1)

        for cam in cameras:
            label = cam.get('label') or cam.get('route') or 'Unknown'
            rtsp_url = cam.get('rtsp_url')
            if rtsp_url:
                self.stream_combo.append_text(f"{label} ({rtsp_url})")
            else:
                self.stream_combo.append_text(str(label))

        if current_text:
            model = self.stream_combo.get_model()
            for i, row in enumerate(model):
                if row[0] == current_text:
                    self.stream_combo.set_active(i)
                    break

    def on_play(self, button):
        selected = self.stream_combo.get_active_text()
        if not selected or selected == "Select Stream...":
            self.status_label.set_text("Please select a stream first")
            return

        try:
            url_start = selected.index("(") + 1
            url_end = selected.index(")")
            rtsp_url = selected[url_start:url_end]
        except ValueError:
            self.status_label.set_text("Invalid stream selection")
            return

        meta = self._stream_meta_by_url.get(rtsp_url) or {}
        codec = (meta.get('codec') or '').upper()
        codec_to_ui = {
            'H264': 'H264',
            'AVC': 'H264',
            'H265': 'H265/HEVC',
            'HEVC': 'H265/HEVC',
            'MJPEG': 'MJPEG',
            'JPEG': 'MJPEG',
            'VP8': 'VP8',
            'VP9': 'VP9',
        }
        desired = codec_to_ui.get(codec)
        if desired:
            model = self.format_combo.get_model()
            for i, row in enumerate(model):
                if row[0] == desired:
                    self.format_combo.set_active(i)
                    break

        self.play_stream(rtsp_url)

    def play_stream(self, rtsp_url):
        self.stop_pipeline()

        self.current_url = rtsp_url
        self.status_label.set_text(f"Connecting to {rtsp_url}...")

        settings = self._get_stream_settings()

        videosink_str = self._get_video_sink()

        pipeline_str = self._build_pipeline(rtsp_url, settings, videosink_str)

        print(f"[Video {self.window_id}] Platform: {DISPLAY_BACKEND}")
        print(f"[Video {self.window_id}] Settings: {settings}")
        print(f"[Video {self.window_id}] Pipeline: {pipeline_str}")

        try:
            self.pipeline = Gst.parse_launch(pipeline_str)
        except Exception as e:
            self.status_label.set_text(f"Pipeline error: {e}")
            print(f"[Video {self.window_id}] Failed to create pipeline: {e}")
            return

        self.videosink = self.pipeline.get_by_name("videosink")

        self._setup_video_display()

        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.enable_sync_message_emission()
        bus.connect("message", self.on_bus_message)
        bus.connect("sync-message::element", self.on_sync_message)

        ret = self.pipeline.set_state(Gst.State.PLAYING)

        if ret == Gst.StateChangeReturn.FAILURE:
            self.status_label.set_text("Failed to start pipeline")
            self.pipeline = None
        else:
            self.status_label.set_text(f"Playing: {rtsp_url}")
            self.play_btn.set_sensitive(False)
            self.stop_btn.set_sensitive(True)
            self.title_label.set_text(f"Video {self.window_id} - Playing")

    def _get_stream_settings(self):
        resolution = self.resolution_combo.get_active_text()
        if resolution == "Auto":
            resolution = None

        fps = self.fps_combo.get_active_text()
        if fps == "Auto":
            fps = None
        else:
            fps = int(fps)

        encoding = self.format_combo.get_active_text()

        protocol = self.protocol_combo.get_active_text()
        protocol_map = {
            "UDP": "udp",
            "TCP": "tcp",
            "UDP+TCP": "udp+tcp"
        }
        protocol = protocol_map.get(protocol, "udp")

        buffer_mode = self.buffer_combo.get_active_text()
        base_latency = int(self.latency_spin.get_value())

        if buffer_mode == "Low Latency":
            latency = max(0, base_latency - 50)
        elif buffer_mode == "Smooth":
            latency = base_latency + 200
        else:  # Balanced
            latency = base_latency

        sync = self.sync_check.get_active()
        drop_late = self.drop_check.get_active()
        hw_decode = self.hw_decode_check.get_active()

        return {
            'resolution': resolution,
            'fps': fps,
            'encoding': encoding,
            'protocol': protocol,
            'latency': latency,
            'sync': sync,
            'drop_late': drop_late,
            'hw_decode': hw_decode,
            'buffer_mode': buffer_mode
        }

    def _build_pipeline(self, rtsp_url, settings, videosink_str):
        pipeline_parts = [
            f'rtspsrc location="{rtsp_url}" latency={settings["latency"]} protocols={settings["protocol"]}'
        ]

        encoding = settings['encoding']
        if encoding == "H264":
            pipeline_parts.append('! rtph264depay')
            pipeline_parts.append('! h264parse')
            if settings['hw_decode']:
                pipeline_parts.append('! queue')
                pipeline_parts.append('! decodebin')
            else:
                pipeline_parts.append('! avdec_h264')
        elif encoding == "H265/HEVC":
            pipeline_parts.append('! rtph265depay')
            pipeline_parts.append('! h265parse')
            if settings['hw_decode']:
                pipeline_parts.append('! queue')
                pipeline_parts.append('! decodebin')
            else:
                pipeline_parts.append('! avdec_h265')
        elif encoding == "MJPEG":
            pipeline_parts.append('! rtpjpegdepay')
            pipeline_parts.append('! jpegdec')
        elif encoding == "VP8":
            pipeline_parts.append('! rtpvp8depay')
            pipeline_parts.append('! vp8dec')
        elif encoding == "VP9":
            pipeline_parts.append('! rtpvp9depay')
            pipeline_parts.append('! vp9dec')

        pipeline_parts.append('! videoconvert')

        if settings['fps']:
            pipeline_parts.append(f'! videorate')
            pipeline_parts.append(
                f'! video/x-raw,framerate={settings["fps"]}/1')

        if settings['resolution']:
            width, height = settings['resolution'].split('x')
            pipeline_parts.append('! videoscale')
            pipeline_parts.append(
                f'! video/x-raw,width={width},height={height}')
        else:
            pipeline_parts.append('! videoscale')

        sink_options = []
        if not settings['sync']:
            sink_options.append('sync=false')
        if settings['drop_late']:
            sink_options.append('max-lateness=20000000')  # 20ms in nanoseconds

        if sink_options:
            videosink_with_options = videosink_str.replace(
                'name=videosink', f'name=videosink {" ".join(sink_options)}')
            pipeline_parts.append(f'! {videosink_with_options}')
        else:
            pipeline_parts.append(f'! {videosink_str}')

        return ' '.join(pipeline_parts)

    def _get_video_sink(self):
        if DISPLAY_BACKEND == "wayland":
            return "gtksink name=videosink"
        elif DISPLAY_BACKEND == "x11" and HAS_X11:
            return "xvimagesink name=videosink"
        elif DISPLAY_BACKEND == "windows":
            return "d3dvideosink name=videosink"
        elif DISPLAY_BACKEND == "macos":
            return "glimagesink name=videosink"
        else:
            return "gtksink name=videosink"

    def _setup_video_display(self):
        if not self.videosink:
            return

        if DISPLAY_BACKEND == "wayland" or (DISPLAY_BACKEND == "x11" and not HAS_X11):
            self.video_widget = self.videosink.get_property("widget")
            if self.video_widget:
                child = self.video_frame.get_child()
                if child:
                    self.video_frame.remove(child)
                self.video_frame.add(self.video_widget)
                self.video_widget.set_hexpand(True)
                self.video_widget.set_vexpand(True)
                self.video_widget.show()
                print(f"[Video {self.window_id}] Using gtksink widget")
        elif DISPLAY_BACKEND == "x11" and HAS_X11:
            self._setup_x11_video_area()
        elif DISPLAY_BACKEND == "windows":
            self._setup_windows_video_area()
        else:
            try:
                self.video_widget = self.videosink.get_property("widget")
                if self.video_widget:
                    child = self.video_frame.get_child()
                    if child:
                        self.video_frame.remove(child)
                    self.video_frame.add(self.video_widget)
                    self.video_widget.set_hexpand(True)
                    self.video_widget.set_vexpand(True)
                    self.video_widget.show()
            except Exception:
                pass

    def _setup_x11_video_area(self):
        self.video_area = Gtk.DrawingArea()
        self.video_area.set_hexpand(True)
        self.video_area.set_vexpand(True)

        child = self.video_frame.get_child()
        if child:
            self.video_frame.remove(child)
        self.video_frame.add(self.video_area)
        self.video_area.show()

        self.video_area.connect("realize", self._on_x11_realize)

        if self.video_area.get_realized():
            self._on_x11_realize(self.video_area)

    def _on_x11_realize(self, widget):
        window = widget.get_window()
        if window and self.videosink:
            xid = window.get_xid()
            self.videosink.set_window_handle(xid)
            print(f"[Video {self.window_id}] Set X11 window handle: {xid}")

    def _setup_windows_video_area(self):
        self.video_area = Gtk.DrawingArea()
        self.video_area.set_hexpand(True)
        self.video_area.set_vexpand(True)

        child = self.video_frame.get_child()
        if child:
            self.video_frame.remove(child)
        self.video_frame.add(self.video_area)
        self.video_area.show()

        self.video_area.connect("realize", self._on_windows_realize)

        if self.video_area.get_realized():
            self._on_windows_realize(self.video_area)

    def _on_windows_realize(self, widget):
        window = widget.get_window()
        if window and self.videosink:
            if platform.system() == "Windows":
                try:
                    import ctypes
                    gdk_window = window
                    hwnd = gdk_window.get_property("hwnd")
                    if hwnd:
                        self.videosink.set_window_handle(hwnd)
                        print(
                            f"[Video {self.window_id}] Set Windows HWND: {hwnd}")
                except Exception as e:
                    print(f"[Video {self.window_id}] Failed to get HWND: {e}")

    def on_sync_message(self, bus, message):
        struct = message.get_structure()
        if not struct:
            return

        if struct.get_name() == "prepare-window-handle":
            if DISPLAY_BACKEND == "x11" and HAS_X11 and hasattr(self, 'video_area'):
                window = self.video_area.get_window()
                if window:
                    xid = window.get_xid()
                    message.src.set_window_handle(xid)
                    print(f"[Video {self.window_id}] Sync: Set X11 XID {xid}")

    def on_bus_message(self, bus, message):
        t = message.type

        if t == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            self.status_label.set_text(f"Error: {err.message}")
            print(f"[Video {self.window_id}] Error: {err.message}")
            print(f"[Video {self.window_id}] Debug: {debug}")
            self.stop_pipeline()

        elif t == Gst.MessageType.EOS:
            self.status_label.set_text("End of stream")
            self.stop_pipeline()

        elif t == Gst.MessageType.STATE_CHANGED:
            if message.src == self.pipeline:
                old, new, pending = message.parse_state_changed()
                print(
                    f"[Video {self.window_id}] State: {old.value_nick} -> {new.value_nick}")
                if new == Gst.State.PLAYING:
                    self.status_label.set_text(f"Playing: {self.current_url}")

    def on_stop(self, button):
        self.stop_pipeline()

    def stop_pipeline(self):
        if self.pipeline:
            self.pipeline.set_state(Gst.State.NULL)
            self.pipeline = None

        child = self.video_frame.get_child()
        if child and child != self.placeholder:
            self.video_frame.remove(child)
            self.video_frame.add(self.placeholder)
            self.placeholder.show()

        self.video_widget = None
        if hasattr(self, 'video_area'):
            self.video_area = None

        self.videosink = None
        self.current_url = None
        self.status_label.set_text("Stopped")
        self.play_btn.set_sensitive(True)
        self.stop_btn.set_sensitive(False)
        self.title_label.set_text(f"Video {self.window_id}")

    def on_close(self, button):
        self.stop_pipeline()
        self.parent_app.remove_video_window(self)


class ReceiverGUI(Gtk.Window):

    def __init__(self):
        super().__init__(title="RTSP Camera Receiver")

        self.set_default_size(900, 700)
        self.connect("destroy", self.on_destroy)

        Gst.init(None)

        self.discovery = CameraDiscovery(listen_port=5000)
        self.discovery.set_on_update(self.on_cameras_updated)

        self.video_windows = []
        self.next_window_id = 1
        self.cameras = []
        self.server_info = {}

        self._build_ui()

        self.discovery.start()

    def _build_ui(self):
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        main_box.set_margin_start(10)
        main_box.set_margin_end(10)
        main_box.set_margin_top(10)
        main_box.set_margin_bottom(10)
        self.add(main_box)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        title = Gtk.Label(label="RTSP Camera Receiver")
        title.set_markup("<b><big>RTSP Camera Receiver</big></b>")
        header.pack_start(title, False, False, 0)

        self.server_status = Gtk.Label(label="Waiting for server broadcast...")
        self.server_status.set_xalign(0)
        header.pack_start(self.server_status, True, True, 20)

        add_btn = Gtk.Button(label="+ Add Video Window")
        add_btn.connect("clicked", self.on_add_video_window)
        header.pack_end(add_btn, False, False, 0)

        manual_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        manual_label = Gtk.Label(label="Manual URL:")
        manual_box.pack_start(manual_label, False, False, 0)

        self.manual_entry = Gtk.Entry()
        self.manual_entry.set_placeholder_text(
            "rtsp://192.168.1.100:8555/cam1")
        self.manual_entry.set_width_chars(40)
        manual_box.pack_start(self.manual_entry, True, True, 0)

        manual_connect_btn = Gtk.Button(label="Connect")
        manual_connect_btn.connect("clicked", self.on_manual_connect)
        manual_box.pack_start(manual_connect_btn, False, False, 0)

        header.pack_end(manual_box, False, False, 10)

        main_box.pack_start(header, False, False, 0)

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        main_box.pack_start(separator, False, False, 5)

        info_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        self.cameras_label = Gtk.Label(label="Discovered Cameras: None")
        self.cameras_label.set_xalign(0)
        info_box.pack_start(self.cameras_label, True, True, 0)

        refresh_btn = Gtk.Button(label="🔄 Refresh")
        refresh_btn.set_tooltip_text("Cameras auto-refresh via UDP broadcast")
        info_box.pack_end(refresh_btn, False, False, 0)

        main_box.pack_start(info_box, False, False, 0)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)

        self.video_container = Gtk.FlowBox()
        self.video_container.set_valign(Gtk.Align.START)
        self.video_container.set_max_children_per_line(3)
        self.video_container.set_selection_mode(Gtk.SelectionMode.NONE)
        self.video_container.set_homogeneous(False)

        scrolled.add(self.video_container)
        main_box.pack_start(scrolled, True, True, 0)

        status_bar = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=10)

        self.status_label = Gtk.Label(
            label="Ready - Listening for camera broadcasts on port 5000")
        self.status_label.set_xalign(0)
        status_bar.pack_start(self.status_label, True, True, 0)

        main_box.pack_start(status_bar, False, False, 0)

        self.on_add_video_window(None)

    def on_cameras_updated(self, cameras, server_info):
        self.cameras = cameras
        self.server_info = server_info

        if server_info:
            self.server_status.set_text(
                f"Server: {server_info.get('server_ip', '?')}:{server_info.get('rtsp_port', '?')}"
            )

        if cameras:
            camera_names = ", ".join([c.get('route', '?') for c in cameras])
            self.cameras_label.set_text(f"Discovered Cameras: {camera_names}")
        else:
            self.cameras_label.set_text("Discovered Cameras: None")

        for video_window in self.video_windows:
            video_window.update_stream_list(cameras)

        self.status_label.set_text(f"Updated: Found {len(cameras)} camera(s)")

    def on_add_video_window(self, button):
        video_window = VideoWindow(self, self.next_window_id)
        self.next_window_id += 1

        self.video_container.add(video_window)
        self.video_windows.append(video_window)

        video_window.update_stream_list(self.cameras)

        video_window.show_all()

        self.status_label.set_text(
            f"Added video window {video_window.window_id}")

    def remove_video_window(self, video_window):
        if video_window in self.video_windows:
            self.video_windows.remove(video_window)

            parent = video_window.get_parent()
            if parent:
                self.video_container.remove(parent)

            video_window.destroy()
            self.status_label.set_text(
                f"Removed video window {video_window.window_id}")

    def on_manual_connect(self, button):
        url = self.manual_entry.get_text().strip()
        if not url:
            self.status_label.set_text("Please enter an RTSP URL")
            return

        video_window = VideoWindow(self, self.next_window_id)
        self.next_window_id += 1

        self.video_container.add(video_window)
        self.video_windows.append(video_window)
        video_window.update_stream_list(self.cameras)
        video_window.show_all()

        GLib.timeout_add(100, lambda: video_window.play_stream(url))

        self.status_label.set_text(f"Connecting to {url}")

    def on_destroy(self, widget):
        for video_window in self.video_windows:
            video_window.stop_pipeline()

        self.discovery.stop()

        Gtk.main_quit()


def main():
    app = ReceiverGUI()
    app.show_all()

    try:
        Gtk.main()
    except KeyboardInterrupt:
        print("\nShutting down...")


if __name__ == "__main__":
    main()
