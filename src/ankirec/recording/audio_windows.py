"""
Windows audio recorder using WASAPI loopback via soundcard.
Merges the working recordingClasses.py pattern into the modular structure.

Dependencies: soundcard, soundfile, pywin32

Robustness notes (why the capture loop looks the way it does):
- WASAPI keeps captured audio in a ring buffer whose size we choose. If the
  Python thread isn't scheduled before that buffer fills (busy CPU, the
  screenshot thread holding the GIL, etc.), Windows overwrites the oldest
  audio and the result has audible skips. The buffer is therefore sized at
  ~1 s rather than ~85 ms, so short stalls are absorbed instead of dropped.
- The recording thread registers with MMCSS ("Pro Audio") so Windows
  schedules it ahead of normal-priority work when the machine is under load.
- soundcard's blocking record() polls WASAPI roughly every millisecond while
  it waits for data. We instead sleep between reads and drain whatever has
  accumulated, which cuts wake-ups from ~1000/s to ~50/s.
- Loopback devices deliver no packets at all while nothing is playing, so
  silent stretches are filled with zeros against a wall clock to keep the
  recording the same length as real time.
"""

import ctypes
import threading
import time
import gc
from pathlib import Path
from typing import Optional

try:
    import pythoncom
    import soundcard as sc
    import soundfile as sf
    import numpy as np
except ImportError as e:
    raise ImportError(
        f"""Missing Windows dependency '{e.name}'. Reinstall with:\n
          pipx uninstall ankirec
          pipx install --force "ankirec[windows]\"
          """
    ) from e

from .audio_recorder import AbstractAudioRecorder, AudioConfigProtocol


class _AudioThreadPriority:
    """Raises the calling thread's scheduling priority for audio capture.

    Uses MMCSS (the service Windows uses to keep audio glitch-free under load),
    falling back to a plain high thread priority if MMCSS is unavailable.
    Must be entered and exited on the same thread.
    """

    _THREAD_PRIORITY_HIGHEST = 2

    def __init__(self, task_name: str = "Pro Audio"):
        self._task_name = task_name
        self._mmcss_handle = None
        self._old_priority = None
        self.description = "normal"

    def __enter__(self):
        try:
            avrt = ctypes.WinDLL("avrt")
            avrt.AvSetMmThreadCharacteristicsW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
            avrt.AvSetMmThreadCharacteristicsW.restype = ctypes.c_void_p
            task_index = ctypes.c_ulong(0)
            handle = avrt.AvSetMmThreadCharacteristicsW(self._task_name, ctypes.byref(task_index))
            if handle:
                self._mmcss_handle = handle
                self._avrt = avrt
                self.description = f"MMCSS '{self._task_name}'"
                return self
        except Exception:
            pass

        try:
            kernel32 = ctypes.WinDLL("kernel32")
            kernel32.GetCurrentThread.restype = ctypes.c_void_p
            kernel32.GetThreadPriority.argtypes = [ctypes.c_void_p]
            kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
            thread = kernel32.GetCurrentThread()
            old = kernel32.GetThreadPriority(thread)
            if kernel32.SetThreadPriority(thread, self._THREAD_PRIORITY_HIGHEST):
                self._old_priority = old
                self._kernel32 = kernel32
                self.description = "THREAD_PRIORITY_HIGHEST"
        except Exception:
            pass
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            if self._mmcss_handle is not None:
                self._avrt.AvRevertMmThreadCharacteristics.argtypes = [ctypes.c_void_p]
                self._avrt.AvRevertMmThreadCharacteristics(self._mmcss_handle)
            elif self._old_priority is not None:
                self._kernel32.SetThreadPriority(self._kernel32.GetCurrentThread(), self._old_priority)
        except Exception:
            pass
        return False


class WindowsAudioRecorder(AbstractAudioRecorder):
    """Records system audio on Windows using WASAPI loopback."""

    # Size of the WASAPI capture buffer. This is how long the recording thread
    # can be starved of CPU before audio is lost.
    WASAPI_BUFFER_SECONDS = 1.0
    # How long the recording thread sleeps between reads. Must stay well below
    # WASAPI_BUFFER_SECONDS.
    POLL_INTERVAL_SECONDS = 0.02
    # How long no packets must arrive before the gap is treated as silence and
    # filled with zeros. A few device periods (~10 ms each) is enough to tell
    # silence apart from normal packet jitter.
    SILENCE_GRACE_SECONDS = 0.05
    # Block size used if this soundcard version lacks the non-blocking API.
    FALLBACK_BLOCK_FRAMES = 4096

    def __init__(self, config: AudioConfigProtocol):
        super().__init__(config)
        self.audio_file: Optional[Path] = None
        self._output_dir = Path(config.output_dir)
        self._output_dir.mkdir(parents=True, exist_ok=True)

        self.audio_data = []
        self._stop_event = threading.Event()
        self.mic = None

    @property
    def is_recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def start(self) -> None:
        """Start recording system audio using WASAPI loopback in background thread."""
        self.debug("Audio Recorder: Start (Windows)")

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Recording thread already running")

        # CRITICAL: Device selection ONLY — COM init/uninit scoped here
        try:
            pythoncom.CoInitialize()
            try:
                mic = self._select_loopback_device()
                self.debug(f"Using device: {mic.name}")
            finally:
                pythoncom.CoUninitialize()
        except Exception as e:
            raise RuntimeError(f"Failed to initialise audio device: {e}")

        # Now start recording thread with its own COM context.
        # The device is passed in directly so stop() clearing self.mic can't
        # race with the thread still opening it.
        with self._lock:
            self.mic = mic
            self.audio_file = self._output_dir / f"{self.config.timestamp}.wav"
            self.audio_data = []
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._record_loop,
                args=(mic,),
                name="ankirec-audio",
                daemon=False,
            )
            self._thread.start()

        self.debug("Recording thread started")

    def _record_loop(self, mic) -> None:
        """Recording thread loop with its own COM context."""
        recorder = None
        com_initialised = False

        try:
            # Initialise COM on this thread only
            pythoncom.CoInitialize()
            com_initialised = True

            with _AudioThreadPriority() as priority:
                self.debug(f"Recording thread priority: {priority.description}")

                # blocksize sets the WASAPI buffer length, i.e. how much audio
                # Windows will hold for us before it starts discarding.
                recorder = mic.recorder(
                    samplerate=self.config.sample_rate,
                    blocksize=int(self.config.sample_rate * self.WASAPI_BUFFER_SECONDS),
                )
                recorder.__enter__()
                self.debug("Recorder ready")

                if hasattr(recorder, "_capture_available_frames"):
                    self._capture_nonblocking(recorder)
                else:
                    self.debug("soundcard lacks non-blocking capture; using blocking reads")
                    self._capture_blocking(recorder)

        except Exception as e:
            self.error(f"Recording thread error: {e}")

        finally:
            # Cleanup in correct order
            if recorder is not None:
                try:
                    recorder.__exit__(None, None, None)
                    self.debug("Recorder context exited cleanly")
                except Exception as e:
                    self.debug(f"Error exiting recorder context: {e}")

            recorder = None

            if com_initialised:
                try:
                    pythoncom.CoUninitialize()
                except Exception as e:
                    self.debug(f"Error uninitialising COM: {e}")

            self._stop_event.set()
            self.debug("Recording thread cleanup complete")

    def _store(self, block) -> None:
        with self._lock:
            self.audio_data.append(block)

    def _capture_nonblocking(self, recorder) -> None:
        """Sleep, then drain everything WASAPI has buffered; repeat until stopped.

        Relies on soundcard's private _capture_available_frames(). record() with
        numframes=None returns exactly one WASAPI packet without polling when a
        packet is available, so reads here never block.
        """
        sample_rate = self.config.sample_rate
        channels = len(recorder.channelmap)

        start = time.perf_counter()
        last_packet = start
        frames = 0

        while True:
            # Read the flag before draining so the final pass after stop()
            # still collects the tail of the recording.
            stopping = self._stop_event.is_set()

            got_data = False
            while recorder._capture_available_frames() > 0:
                block = recorder.record(numframes=None)
                if len(block):
                    self._store(block)
                    frames += len(block)
                    got_data = True

            now = time.perf_counter()
            if got_data:
                last_packet = now
            elif now - last_packet > self.SILENCE_GRACE_SECONDS:
                # Loopback sends nothing while nothing is playing: pad with
                # silence so the file keeps pace with real time.
                missing = int((now - start) * sample_rate) - frames
                if missing > 0:
                    self._store(np.zeros((missing, channels), dtype=np.float32))
                    frames += missing

            if stopping:
                break
            self._stop_event.wait(self.POLL_INTERVAL_SECONDS)

    def _capture_blocking(self, recorder) -> None:
        """Fallback: soundcard's own blocking reads (polls internally)."""
        while not self._stop_event.is_set():
            data = recorder.record(numframes=self.FALLBACK_BLOCK_FRAMES)
            if data is None or len(data) == 0:
                self.debug("No data from recorder, stopping")
                break
            # Keep the block even if stop() arrived mid-read: it is real audio
            self._store(data)

    def stop(self) -> None:
        """Stop recording gracefully."""
        self.debug("Audio Recorder: Stop (Windows)")

        self._stop_event.set()

        # Wait for recording thread to finish (it does a final drain first)
        self._wait_for_thread(timeout=3)

        # Release device reference
        with self._lock:
            self.mic = None

    def get_output_audio(self) -> Path:
        """Get and return the compressed audio file."""

        # Copy audio data safely
        with self._lock:
            if self.audio_file is None:
                raise RuntimeError("No audio file was created")

            audio_file = self.audio_file
            audio_chunks = self.audio_data
            self.audio_data = []

        if len(audio_chunks) == 0:
            self.warning("No audio data was recorded - recording may have been interrupted")
            raise RuntimeError("No audio data recorded")

        # Concatenate and write audio
        try:
            self.debug(f"Concatenating {len(audio_chunks)} audio chunks")
            audio_data = np.concatenate(audio_chunks, axis=0)
            del audio_chunks

            # Normalise to prevent clipping
            max_val = np.max(np.abs(audio_data))
            self.debug(f"Audio peak level: {max_val:.3f}")

            if max_val > 1.0:
                self.warning(f"Audio clipped (peak: {max_val:.3f}). Normalising...")
                audio_data /= max_val

            # Add ~3 dB headroom for compression
            audio_data *= 0.7

            # Clip to valid range
            np.clip(audio_data, -1.0, 1.0, out=audio_data)

            self.debug(f"Writing audio: shape={audio_data.shape}, peak={np.max(np.abs(audio_data)):.3f}")
            sf.write(
                audio_file,
                audio_data,
                self.config.sample_rate,
                subtype="FLOAT",
            )
            self.debug(f"Audio file written to {audio_file}")

        except Exception as e:
            raise RuntimeError(f"Failed to write audio file: {e}")
        finally:
            audio_data = None
            gc.collect()

        # Compress to Opus
        return self.compress_audio(audio_file)

    @staticmethod
    def _select_loopback_device():
        """Find WASAPI loopback device. Must be called with COM initialised."""
        speaker = sc.default_speaker()
        if not speaker:
            raise RuntimeError("No default speaker found")

        # Exact match: the loopback of a speaker shares its device id
        try:
            return sc.get_microphone(speaker.id, include_loopback=True)
        except Exception:
            pass

        loopbacks = sc.all_microphones(include_loopback=True)
        if not loopbacks:
            raise RuntimeError("No loopback devices found")

        # Try to match loopback to default speaker
        name_match = next(
            (m for m in loopbacks if speaker.name.lower() in m.name.lower()),
            None,
        )
        if name_match:
            return name_match

        # Fallback: first loopback device with "loopback" in name
        lb_match = next(
            (m for m in loopbacks if "loopback" in m.name.lower()),
            None,
        )
        return lb_match or loopbacks[0]

    def __enter__(self):
        """Context manager support for automatic cleanup."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Ensure cleanup on context manager exit."""
        self.stop()
        return False
