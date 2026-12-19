from ..base.mixin import VerboseMixin

import sys
import threading
import time
from pathlib import Path
from dataclasses import dataclass
from typing import Optional
from math import floor
from PIL import Image

@dataclass
class ScreenshotConfigProtocol:
    fps: int
    output_image_height_px: int
    image_compression_factor: int
    output_dir: Path
    timestamp: str
    screenshot_time: float


@dataclass
class Screenshot:
    """Minimal screenshot metadata"""
    filepath: Path
    timestamp: float


def _lower_current_thread_priority() -> None:
    """On Windows, drop the calling thread below normal priority so screen
    capture yields to the audio thread when the CPU is contended."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        THREAD_PRIORITY_BELOW_NORMAL = -1
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL)
    except Exception:
        pass


class ScreenshotTaker(VerboseMixin):
    """Lightweight screenshot capture for Windows and Linux"""

    def __init__(self, config: ScreenshotConfigProtocol):
        super().__init__()
        self.config = config
        self.screenshots: list[Screenshot] = []
        self._backend = self._init_backend()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.config.output_dir.mkdir(parents=True, exist_ok=True)

    def _init_backend(self) -> str:
        """Detect and initialise appropriate backend for OS"""
        try:
            import mss
            self.mss = mss
            return "mss"
        except ImportError:
            try:
                import PIL.ImageGrab
                self.pil_grab = PIL.ImageGrab
                return "pil"
            except ImportError:
                raise RuntimeError(
                    "No screenshot backend available. Install: pip install mss pillow"
                )

    def start(self) -> None:
        """Start capturing screenshots in a background thread"""
        self.debug("Screenshot Taker: Starting")

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Screenshot thread already running")

            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._capture_loop,
                daemon=False,
            )
            self._thread.start()

    def _capture_loop(self) -> None:
        """Main capture loop running in background thread"""
        _lower_current_thread_priority()
        sct = None
        try:
            interval = 1.0 / self.config.fps

            # One mss instance for the whole recording: creating one per frame
            # re-acquires device contexts and re-enumerates monitors every time.
            # It must be created on the thread that uses it.
            if self._backend == "mss":
                sct = self.mss.mss()

            next_frame = time.perf_counter()
            while not self._stop_event.is_set():
                self.take_screenshot(sct=sct)

                # Fixed-rate schedule that accounts for capture time. If a frame
                # overran, skip ahead rather than bursting to catch up.
                next_frame += interval
                now = time.perf_counter()
                if next_frame < now:
                    next_frame = now
                # Event.wait so stop() takes effect immediately, not after a sleep
                self._stop_event.wait(next_frame - now)

        except Exception as e:
            self.error(f"Capture loop error: {e}")
        finally:
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass
            with self._lock:
                count = len(self.screenshots)
            self.debug(f"Screenshot Taker: Loop ended ({count} frames)")

    def stop(self) -> None:
        """Signal screenshot thread to stop and wait for it to finish"""
        self.debug("Screenshot Taker: Stop signal received")
        self._stop_event.set()

        # Wait for thread to finish gracefully
        with self._lock:
            thread = self._thread
            self._thread = None

        if thread is not None and thread.is_alive():
            thread.join(timeout=3)
            if thread.is_alive():
                self.warning("Screenshot thread did not terminate within 3 s")

    def take_screenshot(self, sct=None) -> Optional[Screenshot]:
        """Capture and save screenshot. Pass an open mss instance to reuse it."""
        try:
            timestamp = time.time()
            
            with self._lock:
                counter = len(self.screenshots)

            # Capture
            if self._backend == "mss":
                img = self._capture_mss(sct)
            else:
                img = self._capture_pil()

            if img is None:
                return None

            # Save raw image (minimal compression, fast)
            filepath = self._save_raw_image(img, counter)
            if filepath is None:
                return None

            screenshot = Screenshot(filepath=filepath, timestamp=timestamp)
            
            with self._lock:
                self.screenshots.append(screenshot)

            # No per-frame logging: at 10-15 fps the Rich console output alone
            # costs noticeable CPU and GIL time while audio is recording.

            return screenshot

        except Exception as e:
            self.debug(f"Error taking screenshot: {e}")
            return None

    def _capture_mss(self, sct=None):
        """Capture using mss backend. Opens a temporary instance if none is given."""
        try:
            if sct is None:
                with self.mss.mss() as temp_sct:
                    return self._grab_mss(temp_sct)
            return self._grab_mss(sct)
        except Exception as e:
            self.error(f"mss capture failed: {e}")
            return None

    @staticmethod
    def _grab_mss(sct) -> Image.Image:
        screenshot = sct.grab(sct.monitors[1])
        # Let Pillow convert BGRX -> RGB in C. mss's .rgb property does the
        # conversion with Python-level byte slicing while holding the GIL.
        return Image.frombytes("RGB", screenshot.size, screenshot.raw, "raw", "BGRX")

    def _capture_pil(self):
        """Capture using PIL backend"""
        try:
            return self.pil_grab.grab()
        except Exception as e:
            self.error(f"PIL capture failed: {e}")
            return None

    def _save_raw_image(self, img, counter: int) -> Optional[Path]:
        """Save image as raw JPEG with minimal quality loss (for later processing)"""
        try:
            filename = f"{self.config.timestamp}_{int(counter)}.jpg"
            filepath = self.config.output_dir / filename
            
            # Most frames are thrown away and the chosen one is later resized
            # to output_image_height_px, so shrink by a whole factor first
            # (cheap box filter) while staying at or above the final height.
            # This cuts JPEG encoding and disk writes by factor² (4x on 4K).
            target_height = self.config.output_image_height_px
            if target_height > 0:
                factor = img.height // target_height
                if factor >= 2:
                    img = img.reduce(factor)

            # The chosen frame is re-encoded at the configured quality (at most
            # 95) after resizing, so 90 here is plenty
            img.save(filepath, 'JPEG', quality=90)
            return filepath

        except Exception as e:
            self.error(f"Error saving screenshot: {e}")
            return None

    def _process_screenshot(self, filepath: Path) -> Path:
        """Process screenshot at the end: resize, crop to 16:9, compress"""
        try:
            img = Image.open(filepath)

            # Step 1: Resize to exact height if specified
            if self.config.output_image_height_px > 0:
                target_height = self.config.output_image_height_px
                ratio = target_height / img.height
                new_width = int(img.width * ratio)
                img = img.resize(
                    (new_width, target_height),
                    Image.Resampling.LANCZOS
                )

            # Step 2: Force 16:9 aspect ratio by cropping
            target_ratio = 16 / 9
            current_ratio = img.width / img.height

            if current_ratio > target_ratio:
                # Image too wide, crop sides
                new_width = int(img.height * target_ratio)
                crop = (img.width - new_width) // 2
                img = img.crop((crop, 0, crop + new_width, img.height))
            elif current_ratio < target_ratio:
                # Image too tall, crop top/bottom
                new_height = int(img.width / target_ratio)
                crop = (img.height - new_height) // 2
                img = img.crop((0, crop, img.width, crop + new_height))

            # Step 3: Resize to exact target height again (cropping may have changed it)
            if self.config.output_image_height_px > 0:
                target_height = self.config.output_image_height_px
                ratio = target_height / img.height
                new_width = int(img.width * ratio)
                img = img.resize(
                    (new_width, target_height),
                    Image.Resampling.LANCZOS
                )

            # Step 4: Save with compression, overwriting original
            img.save(filepath, 'JPEG', quality=self._jpeg_quality(), optimize=True)

            self.debug(f"Processed: {filepath} ({img.width}×{img.height}px)")
            return filepath

        except Exception as e:
            self.error(f"Error processing screenshot: {e}")
            return filepath

    def _jpeg_quality(self) -> int:
        """Maps image_compression_factor (1-10, higher = smaller file) to JPEG quality.

        1 -> 95, 2 -> 90, 5 -> 75, 10 -> 50. Out-of-range values are clamped.
        """
        try:
            factor = int(self.config.image_compression_factor)
        except (AttributeError, TypeError, ValueError):
            factor = 5
        factor = max(1, min(10, factor))
        return 100 - 5 * factor

    def get_output_screenshot(self) -> Optional[Path]:
        """Select and process screenshot for output"""
        with self._lock:
            if not self.screenshots:
                self.warning("No screenshots available")
                return None

            target_index = floor(len(self.screenshots) * self.config.screenshot_time)
            target_index = min(target_index, len(self.screenshots) - 1)

            self.debug(f"Chose screenshot {target_index} out of {len(self.screenshots)}")

            filepath = self.screenshots[target_index].filepath

            # Clear screenshots when done
            self.screenshots = []

        # Process the selected screenshot (outside lock)
        return self._process_screenshot(filepath)

    def get_screenshot_at_fraction(self, fraction: float) -> Optional[Screenshot]:
        """Get screenshot at time fraction"""
        with self._lock:
            if not self.screenshots:
                return None
            return self.screenshots[0] if fraction >= self.config.screenshot_time else None

