"""Private, local speech output. The browser grants a voice for this service run."""
import queue
import threading
import uuid
from dataclasses import dataclass, field

import speech
import voices


@dataclass
class Job:
    owner: str
    mode: str
    stop: threading.Event = field(default_factory=threading.Event)
    status: str = "accepted"


class AgentAudio:
    def __init__(self):
        self.lock = threading.RLock()
        self.voice = None
        self.job = None
        self.messages = {}

    def settings(self, voice):
        if voice is not None:
            voices.reference(voice)
        with self.lock:
            if self.voice != voice:
                self.cancel()
                self.messages.clear()
                self.voice = voice

    def publish(self, job, wav):
        with self.lock:
            if job.stop.is_set():
                raise speech.Cancelled
            # A short in-memory fallback for hosts that only display the text block.
            if len(self.messages) == 8:
                self.messages.pop(next(iter(self.messages)))
            path = f"/message/{uuid.uuid4().hex}/"
            self.messages[path] = wav
            job.status = "finished"
            return path

    def info(self, owner=None):
        with self.lock:
            job = self.job
            if job and owner is not None and owner != job.owner:
                job = None
            return {"voice": self.voice, "status": job.status if job else "idle",
                    "mode": job.mode if job else None}

    def cancel(self, owner=None):
        with self.lock:
            job = self.job
            if job and (owner is None or job.owner == owner) and job.status in ("accepted", "playing", "generating"):
                job.stop.set()
                job.status = "stopping"

    def begin(self, owner, mode, model, text):
        with self.lock:
            if not self.voice:
                raise voices.InvalidInput("请先在试听室的「Agent 语音」中允许本次使用。")
            data = {"model": model, "voice": self.voice, "text": text}
            speech.validate(data)
            self.job = Job(owner, mode)
            return self.job, data


def speak(job, data, busy):
    """Keep the single-model lock until the last sample has played or been dropped."""
    audio = queue.SimpleQueue()
    failed = threading.Event()

    def output():
        try:
            import numpy as np
            import sounddevice as sd
            # Wait for a short lead instead of playing the first 80 ms in isolation.
            lead = bytearray()
            while len(lead) < 38400:
                chunk = audio.get()
                if chunk is None:
                    audio.put(None)
                    break
                lead.extend(chunk)
            if not lead or job.stop.is_set():
                return
            rms = np.sqrt(np.mean(np.frombuffer(lead, "<i2").astype(float) ** 2))
            gain = min(1, 2068 / max(1, rms))
            with sd.RawOutputStream(samplerate=24000, channels=1, dtype="int16", latency="low") as stream:
                job.status = "playing"
                while lead is not None:
                    pcm = (np.frombuffer(lead, "<i2") * gain).astype("<i2").tobytes()
                    for pos in range(0, len(pcm), 1920):
                        if job.stop.is_set():
                            stream.abort()
                            return
                        stream.write(pcm[pos:pos + 1920])
                    lead = audio.get()
        except Exception:
            failed.set()
            job.stop.set()

    player = threading.Thread(target=output, daemon=True)
    try:
        job.status = "generating"
        player.start()
        speech.synthesize(data, audio.put, job.stop)
    except speech.Cancelled:
        pass
    except Exception:
        failed.set()
        job.stop.set()
    finally:
        audio.put(None)
        if player.ident is not None:
            player.join()
        job.status = "failed" if failed.is_set() else "stopped" if job.stop.is_set() else "finished"
        busy.release()
