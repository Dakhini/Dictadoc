"""
recorder.py : moteur de capture de DictaDoc V2.

Enregistre la voix (micro) + une capture d'écran à chaque déclenchement
(clic de souris ou touche au choix), puis transcrit en local avec Whisper.
Produit un dossier capture_AAAAMMJJ_HHMMSS/ : step_NNN.png, narration.wav,
transcript.txt, steps.json (même format que la V1).
"""

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime

log = logging.getLogger("dictadoc")
SAMPLE_RATE = 16000
WHISPER_MODEL_SIZE = "small"
WM_KEYDOWN, WM_SYSKEYDOWN = 0x100, 0x104

BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.abspath(__file__))
)


def _monitor_bbox_at(x, y):
    from screeninfo import get_monitors

    for m in get_monitors():
        if m.x <= x < m.x + m.width and m.y <= y < m.y + m.height:
            return (m.x, m.y, m.x + m.width, m.y + m.height)
    return None  # hors de tout écran connu -> capture globale


def capture_key_name(timeout=None):
    """Attend l'appui sur une touche et renvoie (vk, nom). Échap est refusée (réservée à l'arrêt)."""
    from pynput import keyboard

    choix = {}
    done = threading.Event()

    def on_press(key):
        if key == keyboard.Key.esc:
            return
        vk = key.vk if isinstance(key, keyboard.KeyCode) else key.value.vk
        if vk is None:
            return
        char = getattr(key, "char", None)
        choix["vk"] = vk
        choix["nom"] = char if char else str(key).replace("Key.", "").upper()
        done.set()
        return False

    with keyboard.Listener(on_press=on_press) as listener:
        done.wait(timeout)
        listener.stop()
    if "vk" not in choix:
        return None
    return choix["vk"], choix["nom"]


_model = None
model_source = ""
RES_DIR = getattr(sys, "_MEIPASS", BASE_DIR)  # dossier des ressources embarquees dans l'.exe


def local_model_dir():
    """Modele Whisper utilisable sans reseau : modele_whisper a cote de l'application, sinon
    embarque dans l'.exe (build autonome). Renvoie None s'il n'y en a pas."""
    for base in (BASE_DIR, RES_DIR):
        d = os.path.join(base, "modele_whisper")
        if os.path.isfile(os.path.join(d, "model.bin")):
            return d
    return None


def _get_model(WhisperModel):
    """Charge Whisper une seule fois. Ordre : modele local/embarque, cache hors ligne, telechargement."""
    global _model, model_source
    if _model is None:
        local = local_model_dir()
        if local:
            _model, model_source = WhisperModel(local, device="cpu", compute_type="int8"), local
        else:
            model_dir = os.path.join(BASE_DIR, "modele_whisper")
            kw = {"download_root": model_dir} if os.path.isdir(model_dir) else {}
            _model = WhisperModel(WHISPER_MODEL_SIZE, device="cpu", compute_type="int8", **kw)
            model_source = "telechargement/cache"
        log.info("modele whisper charge: %s", model_source)
    return _model


class Recorder:
    """Une instance = un enregistrement. Appeler start(), puis stop() (ou Échap)."""

    def __init__(self, output_root, mode="click", vk=None, on_event=None, on_done=None):
        self.output_root = output_root
        self.mode = mode  # "click" ou "key"
        self.vk = vk
        self.on_event = on_event or (lambda *_: None)  # on_event("step", n) / ("status", texte)
        self.on_done = on_done or (lambda *_: None)  # on_done(dossier)
        self.folder = None
        self.recording = False
        self._steps = []
        self._frames = []
        self._lock = threading.Lock()
        self._start = 0.0
        self._stream = None
        self._kb = None
        self._mouse = None
        self._stopping = threading.Lock()
        self._grabs = []
        self._key_down = False

    # ------------------------------------------------------------------ capture
    def _grab(self, x, y, elapsed):
        from PIL import ImageGrab

        with self._lock:  # garde l'ordre et la numérotation
            n = len(self._steps) + 1
            name = f"step_{n:03d}.png"
            ImageGrab.grab(bbox=_monitor_bbox_at(x, y)).save(os.path.join(self.folder, name))
            self._steps.append({"index": n, "timestamp": round(elapsed, 2), "screenshot": name})
        self.on_event("step", n)

    def _trigger(self, x, y):
        if self.recording:
            t = threading.Thread(
                target=self._grab, args=(x, y, time.time() - self._start), daemon=True
            )
            self._grabs.append(t)
            t.start()

    # ------------------------------------------------------------------ cycle de vie
    def start(self):
        import sounddevice as sd
        from pynput import keyboard, mouse

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.folder = os.path.join(self.output_root, f"capture_{stamp}")
        os.makedirs(self.folder, exist_ok=True)

        try:
            self._start_inputs(sd, keyboard, mouse)
            log.info("record demarre mode=%s dossier=%s", self.mode, os.path.basename(self.folder))
        except Exception as e:
            log.error("record: demarrage impossible: %r", e)
            self.recording = False
            for obj in (self._kb, self._mouse):
                if obj:
                    obj.stop()
            if self._stream:
                try:
                    self._stream.close()
                except Exception:
                    pass
            try:
                os.rmdir(self.folder)  # dossier vide inutile
            except OSError:
                pass
            raise

    def _start_inputs(self, sd, keyboard, mouse):
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1, callback=lambda d, *_: self._frames.append(d.copy())
        )
        self._stream.start()
        self._start = time.time()
        self.recording = True

        mouse_ctrl = mouse.Controller()

        def key_filter(msg, data):
            # Mode touche : on avale la touche de capture pour qu'elle n'écrive rien.
            if self.mode == "key" and data.vkCode == self.vk:
                if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if not self._key_down:  # ignore la repetition automatique de Windows
                        self._key_down = True
                        x, y = mouse_ctrl.position
                        self._trigger(x, y)
                else:
                    self._key_down = False
                self._kb.suppress_event()
            return True

        def on_press(key):
            if key == keyboard.Key.esc:
                threading.Thread(target=self.stop, daemon=True).start()
                return False

        self._kb = keyboard.Listener(on_press=on_press, win32_event_filter=key_filter)
        self._kb.start()
        if self.mode == "click":
            self._mouse = mouse.Listener(
                on_click=lambda x, y, b, pressed: self._trigger(x, y) if pressed else None
            )
            self._mouse.start()

    def stop(self):
        if not self._stopping.acquire(blocking=False):  # un seul arrêt (Échap + bouton)
            return
        self.recording = False
        self.on_event("stopped", None)  # l'interface peut eteindre l'enseigne ON AIR
        threading.Thread(target=self._shutdown, daemon=True).start()  # ne fige pas l'interface

    def _shutdown(self):
        for listener in (self._kb, self._mouse):
            if listener:
                listener.stop()
        for t in list(self._grabs):  # attend les captures en cours
            t.join(timeout=5)
        if self._stream:
            self._stream.stop()
            self._stream.close()
        self._finalize()

    # ------------------------------------------------------------------ fin + transcription
    def _write_steps(self):
        with self._lock, open(os.path.join(self.folder, "steps.json"), "w", encoding="utf-8") as f:
            json.dump(self._steps, f, ensure_ascii=False, indent=2)

    def _finalize(self):
        import numpy as np
        import soundfile as sf

        self._write_steps()
        log.info("record arrete etapes=%d duree=%.0fs audio=%s", len(self._steps),
                 time.time() - self._start, "oui" if self._frames else "non")
        if not self._frames:
            self.on_done(self.folder)
            return

        audio = np.concatenate(self._frames, axis=0)
        wav_path = os.path.join(self.folder, "narration.wav")
        sf.write(wav_path, audio, SAMPLE_RATE)

        self.on_event("status", "TRANSCRIPTION...")
        try:
            from faster_whisper import WhisperModel

            model = _get_model(WhisperModel)
            segments, _ = model.transcribe(audio.astype("float32").flatten(), language="fr")
            segments = list(segments)

            with open(os.path.join(self.folder, "transcript.txt"), "w", encoding="utf-8") as f:
                for seg in segments:
                    f.write(f"[{seg.start:.1f}s -> {seg.end:.1f}s] {seg.text.strip()}\n")

            for step in self._steps:
                best, best_diff = "", float("inf")
                for seg in segments:
                    diff = abs((seg.start + seg.end) / 2 - step["timestamp"])
                    if diff < best_diff:
                        best_diff, best = diff, seg.text.strip()
                step["narration"] = best
            self._write_steps()
            log.info("transcription ok segments=%d", len(segments))
            try:  # transcription reussie : l'audio brut (donnee sensible) n'a plus d'utilite
                os.remove(wav_path)
            except OSError:
                pass
        except Exception as e:  # transcription facultative : on garde captures + audio
            log.warning("transcription echouee (audio conserve): %r", e)
            self.on_event("status", f"TRANSCRIPTION KO: {e}"[:60])
        self.on_done(self.folder)
