"""
dictadoc_v2.py : DictaDoc V2, petite fenetre pixel art.

  - RECORD   : lance l'enregistrement (captures + voix), Echap pour arreter
  - SETTINGS : declencheur (clic ou touche au choix) et dossier de depot
  - Liste    : tous les records (capture_*) du dossier configure ; double-clic = ouvrir

Lancement : python dictadoc_v2.py   (ou DictaDoc_V2.exe, voir build_exe.bat)
"""

import ctypes
import json
import logging
import os
import queue
import shutil
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import filedialog
from urllib.parse import urlparse

import docgen
import logs
from recorder import BASE_DIR, Recorder, capture_key_name

log = logging.getLogger("dictadoc")
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(BASE_DIR, "dictadoc_config.json")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GEMINI_MODEL = "gemini-flash-latest"
DEFAULT_CONFIG = {
    "output_dir": BASE_DIR, "mode": "click", "vk": None, "key_name": "",
    "log_dir": logs.default_log_dir(),
    "ai_base_url": GEMINI_URL, "ai_model": GEMINI_MODEL,  # la cle API n'est PAS ici (gestionnaire Windows)
}

# Palette (type Sweetie-16)
BG, PANEL, DARK = "#1a1c2c", "#333c57", "#0d0e17"
TEXT, DIM = "#f4f4f4", "#94b0c2"
YELLOW, GREEN, RED, BLUE, CYAN = "#ffcd75", "#38b764", "#b13e53", "#3b5dc9", "#41a6f6"

FONT_NAME = "Press Start 2P"
FONT_FALLBACK = "Courier New"


def load_pixel_font():
    """Charge la police pixel embarquee (sans l'installer). Renvoie le nom de famille a utiliser."""
    path = os.path.join(RES_DIR, "PressStart2P.ttf")
    try:
        if os.path.exists(path):
            ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)  # FR_PRIVATE
            return FONT_NAME
    except Exception:
        pass
    return FONT_FALLBACK


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update(data)
    except (OSError, ValueError):
        pass
    if not isinstance(cfg["output_dir"], str) or not cfg["output_dir"] or cfg["output_dir"].startswith("\\\\"):
        cfg["output_dir"] = BASE_DIR
    if cfg["mode"] not in ("click", "key"):
        cfg["mode"] = "click"
    if not isinstance(cfg["log_dir"], str) or not cfg["log_dir"] or cfg["log_dir"].startswith("\\\\"):
        cfg["log_dir"] = DEFAULT_CONFIG["log_dir"]
    for k in ("ai_base_url", "ai_model"):
        if not isinstance(cfg[k], str):
            cfg[k] = DEFAULT_CONFIG[k]
    if not isinstance(cfg["vk"], int):
        cfg["vk"] = None
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def list_records(folder):
    """Renvoie [(nom, chemin, date, nb_etapes, a_transcript)] du plus recent au plus ancien."""
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        path = os.path.join(folder, name)
        if not (name.startswith("capture_") and os.path.isdir(path)):
            continue
        try:
            files = os.listdir(path)
            date = datetime.strptime(name[8:], "%Y%m%d_%H%M%S")
        except (OSError, ValueError):
            continue
        steps = sum(1 for x in files if x.startswith("step_") and x.endswith(".png"))
        out.append((name, path, date, steps, "transcript.txt" in files))
    out.sort(key=lambda r: r[2], reverse=True)
    return out


# ---------------------------------------------------------------------- widgets pixel
class PixelButton(tk.Canvas):
    """Bouton a bordure epaisse et ombre dure ; s'enfonce au clic."""

    def __init__(self, master, text, command, font, w=150, h=44, color=BLUE, fg=TEXT):
        super().__init__(master, width=w + 4, height=h + 4, bg=master["bg"], highlightthickness=0)
        self.text, self.command, self.font = text, command, font
        self.w, self.h, self.color, self.fg = w, h, color, fg
        self.enabled = True
        self._down = False
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def _draw(self):
        self.delete("all")
        off = 2 if self._down else 0
        body = self.color if self.enabled else PANEL
        self.create_rectangle(4, 4, self.w + 4, self.h + 4, fill=DARK, width=0)  # ombre
        self.create_rectangle(off, off, self.w + off, self.h + off, fill=DARK, width=0)  # bordure
        self.create_rectangle(off + 3, off + 3, self.w + off - 3, self.h + off - 3, fill=body, width=0)
        self.create_text(
            self.w // 2 + off, self.h // 2 + off, text=self.text, font=self.font,
            fill=self.fg if self.enabled else DIM,
        )

    def configure_button(self, text=None, color=None, enabled=None):
        if text is not None:
            self.text = text
        if color is not None:
            self.color = color
        if enabled is not None:
            self.enabled = enabled
        self._draw()

    def _press(self, _):
        if self.enabled:
            self._down = True
            self._draw()

    def _release(self, e):
        if not self._down:
            return
        self._down = False
        self._draw()
        if 0 <= e.x <= self.w + 4 and 0 <= e.y <= self.h + 4:
            self.command()


TRASH = [
    "...###...", "#########", "#########", ".#.....#.", ".#.#.#.#.",
    ".#.#.#.#.", ".#.#.#.#.", ".#.#.#.#.", ".#.....#.", "..#####..",
]


class RecordList(tk.Frame):
    """Liste de records dessinee a la main : lignes aerees, selection jaune, corbeille a 2 temps
    (un clic = CONFIRM, un 2e clic dessus = supprime, un clic ailleurs = annule)."""

    ROW_H = 56
    TR_W = 84  # largeur de la zone corbeille / CONFIRM

    def __init__(self, master, font_s, font_m, on_open, on_delete):
        super().__init__(master, bg=DARK, padx=3, pady=3)
        self.f_s, self.f_m, self.on_open, self.on_delete = font_s, font_m, on_open, on_delete
        self.items, self.selected, self.confirm = [], None, None
        self.canvas = tk.Canvas(self, bg=DARK, highlightthickness=0)
        sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview, width=14)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Double-Button-1>", self._double)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.configure(yscrollincrement=self.ROW_H // 2)

    def set_items(self, items):
        """items : liste de (texte_date, nb_etapes, a_transcript)."""
        self.items, self.selected, self.confirm = items, None, None
        self.draw()

    def cancel_confirm(self):
        if self.confirm is not None:
            self.confirm = None
            self.draw()

    def draw(self):
        c = self.canvas
        c.delete("all")
        w, h = max(c.winfo_width(), 100), max(c.winfo_height(), 50)
        if not self.items:
            c.create_text(w // 2, 40, text="AUCUN RECORD", font=self.f_m, fill=DIM)
            c.create_text(w // 2, 76, text="DANS CE DOSSIER", font=self.f_s, fill=DIM)
            c.configure(scrollregion=(0, 0, w, h))
            return
        tx = w - self.TR_W - 6  # debut de la zone corbeille
        for i, (date, steps, txt) in enumerate(self.items):
            y, mid = i * self.ROW_H, i * self.ROW_H + self.ROW_H // 2
            sel = i == self.selected
            fg = DARK if sel else TEXT
            c.create_rectangle(0, y + 2, w, y + self.ROW_H - 2, fill=YELLOW if sel else PANEL, width=0)
            c.create_text(14, mid - 9, text=date, font=self.f_m, anchor="w", fill=fg)
            label = f"{steps} ETAPE" + ("S" if steps > 1 else "")
            c.create_text(14, mid + 15, text=label, font=self.f_s, anchor="w", fill=DARK if sel else DIM)
            bx = tx - 60
            c.create_rectangle(bx, mid - 10, bx + 52, mid + 10, fill=GREEN if txt else RED, width=0)
            c.create_text(bx + 26, mid, text="TXT" if txt else "---", font=self.f_s, fill=TEXT)
            if self.confirm == i:  # la corbeille devient un bouton CONFIRM
                c.create_rectangle(tx + 4, mid - 15, w - 8, mid + 15, fill=DARK, width=0)
                c.create_rectangle(tx + 7, mid - 12, w - 11, mid + 12, fill=RED, width=0)
                c.create_text((tx + w) // 2 - 2, mid, text="CONFIRM", font=self.f_s, fill=TEXT)
            else:
                px, gx, gy = 3, (tx + w) // 2 - 14, mid - 15
                for r, row in enumerate(TRASH):
                    for k, ch in enumerate(row):
                        if ch == "#":
                            c.create_rectangle(gx + k * px, gy + r * px, gx + (k + 1) * px, gy + (r + 1) * px,
                                               fill=DARK if sel else DIM, width=0)
        c.configure(scrollregion=(0, 0, w, max(len(self.items) * self.ROW_H, h)))

    def _row_at(self, e):
        i = int(self.canvas.canvasy(e.y) // self.ROW_H)
        return i if 0 <= i < len(self.items) else None

    def _in_trash(self, e):
        return e.x >= max(self.canvas.winfo_width(), 100) - self.TR_W - 6

    def _click(self, e):
        i = self._row_at(e)
        if i is not None and self._in_trash(e):
            if self.confirm == i:  # 2e clic sur CONFIRM : suppression
                self.confirm = None
                self.draw()
                self.on_delete(i)
            else:  # 1er clic : la corbeille devient CONFIRM
                self.confirm = i
                self.draw()
            return
        self.confirm = None  # clic ailleurs dans la liste : annule
        self.selected = i
        self.draw()

    def _double(self, e):
        i = self._row_at(e)
        if i is not None and not self._in_trash(e):
            self.selected = i
            self.draw()
            self.on_open(i)

    def _wheel(self, e):
        self.confirm = None
        self.canvas.yview_scroll(-1 * (e.delta // 120), "units")
        self.draw()


MIC = [
    "...####...", "..######..", "..######..", "..######..", "..######..", ".#.####.#.",
    ".#......#.", "..#....#..", "...####...", "....##....", "....##....", "..######..",
]


def draw_mic(canvas, x, y, px=4, color=YELLOW):
    for r, row in enumerate(MIC):
        for c, ch in enumerate(row):
            if ch == "#":
                canvas.create_rectangle(
                    x + c * px, y + r * px, x + (c + 1) * px, y + (r + 1) * px, fill=color, width=0
                )


REC_DOT = [".###.", "#####", "#####", "#####", ".###."]


class OnAirSign:
    """Enseigne legere pendant l'enregistrement : point rouge qui clignote + 'ON AIR' + signature,
    en texte rouge sur fond transparent. Sans bordure, au-dessus de tout, non cliquable."""

    W, H = 232, 64
    KEY = "#010101"  # couleur rendue transparente par Windows
    RED, SOFT, DIM_RED = "#ff3b3b", "#ff3b3b", "#6e1d25"

    def __init__(self, root, fonts):
        self.root, self.fonts = root, fonts
        self.win, self.on, self.job = None, True, None

    def show(self):
        if self.win:
            return
        w = self.win = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=self.KEY)
        w.attributes("-transparentcolor", self.KEY)
        w.geometry(f"{self.W}x{self.H}+{w.winfo_screenwidth() - self.W - 24}+20")
        self.canvas = tk.Canvas(w, width=self.W, height=self.H, bg=self.KEY, highlightthickness=0)
        self.canvas.pack()
        w.update_idletasks()
        self._click_through()
        self.on = True
        self._draw()
        self.job = self.root.after(700, self._blink)

    def _click_through(self):
        """Ni clic ni focus : la fenetre laisse tout passer."""
        try:
            u = ctypes.windll.user32
            hwnd = u.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            ex = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000)  # layered|transparent|toolwindow|noactivate
        except Exception:
            log.warning("enseigne ON AIR: impossible de la rendre non cliquable")

    def _draw(self):
        c = self.canvas
        c.delete("all")
        dot = self.RED if self.on else self.DIM_RED
        px, x0, y0 = 5, 4, 8
        for r, row in enumerate(REC_DOT):
            for k, ch in enumerate(row):
                if ch == "#":
                    c.create_rectangle(x0 + k * px, y0 + r * px, x0 + (k + 1) * px, y0 + (r + 1) * px, fill=dot, width=0)
        c.create_text(40, 21, text="ON AIR", font=self.fonts[0], fill=self.RED, anchor="w")
        c.create_text(6, 52, text="POWERED BY DICTADOC", font=self.fonts[1], fill=self.SOFT, anchor="w")

    def _blink(self):
        if not self.win:
            return
        self.on = not self.on
        self._draw()
        self.job = self.root.after(700, self._blink)

    def hide(self):
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        if self.win:
            self.win.destroy()
            self.win = None


# ---------------------------------------------------------------------- application
class App:
    def __init__(self):
        self.root = tk.Tk()
        family = load_pixel_font()
        if family not in tkfont.families(self.root):
            family = FONT_FALLBACK
        self.f_s = (family, -8)
        self.f_m = (family, -16)
        self.f_l = (family, -24)

        self.cfg = load_config()
        used, warn = logs.setup(self.cfg["log_dir"])
        log.info("DictaDoc V2 demarre (mode=%s, logs=%s)", self.cfg["mode"], used)
        self.log_warning = warn
        self.recorder = None
        self.dialog = None
        self.sign = OnAirSign(self.root, (self.f_m, self.f_s))
        self.closing = False
        self.gen_confirm = False  # envoi IA en attente de confirmation
        self.gen_busy = False  # generation IA en cours
        self.busy = False  # enregistrement ou transcription en cours
        self.t0 = 0.0
        self.steps = 0
        self.events = queue.Queue()
        self.records = []

        r = self.root
        r.title("DICTADOC V2")
        r.configure(bg=BG)
        r.geometry("480x680")
        r.minsize(440, 560)

        # en-tete
        head = tk.Canvas(r, height=64, bg=BG, highlightthickness=0)
        head.pack(fill="x", padx=16, pady=(14, 4))
        draw_mic(head, 4, 6)
        head.create_text(60, 20, text="DICTADOC", font=self.f_l, fill=YELLOW, anchor="w")
        head.create_text(62, 52, text="V2 - DOCUMENTE EN FAISANT", font=self.f_s, fill=DIM, anchor="w")

        # boutons
        bar = tk.Frame(r, bg=BG)
        bar.pack(fill="x", padx=16, pady=8)
        self.btn_rec = PixelButton(bar, "RECORD", self.toggle_record, self.f_m, w=200, color=RED)
        self.btn_rec.pack(side="left")
        self.btn_set = PixelButton(bar, "SETTINGS", self.open_settings, self.f_m, w=200, color=BLUE)
        self.btn_set.pack(side="right")

        # statut
        self.status = tk.Label(r, text="PRET", font=self.f_s, bg=PANEL, fg=GREEN, anchor="w", justify="left", padx=10, pady=8, wraplength=420)
        self.status.pack(fill="x", padx=18, pady=(4, 8))

        # liste
        tk.Label(r, text="MES RECORDS", font=self.f_m, bg=BG, fg=YELLOW, anchor="w").pack(fill="x", padx=18)
        self.rlist = RecordList(r, self.f_s, self.f_m, self.open_record, self.delete_record)
        self.rlist.pack(fill="both", expand=True, padx=18, pady=(6, 4))

        self.btn_gen = PixelButton(r, "GENERATE IA DOC", self.generate_doc, self.f_m, w=432, color=GREEN)
        self.btn_gen.pack(padx=18, pady=(6, 8))

        self.hint = tk.Label(r, text="", font=self.f_s, bg=BG, fg=DIM, anchor="w")
        self.hint.pack(fill="x", padx=18, pady=(0, 10))

        self.refresh_list()
        self.update_hint()
        if self.log_warning:
            self.set_status(self.log_warning, YELLOW)
        r.bind_all("<Button-1>", self._outside_click, add="+")
        r.after(200, self.poll)
        r.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---- helpers
    def trigger_label(self):
        if self.cfg["mode"] == "key":
            return f"TOUCHE [{self.cfg['key_name'] or '?'}]"
        return "CLIC SOURIS"

    def update_hint(self):
        self.hint.config(text=f"DECLENCHEUR: {self.trigger_label()}  |  2x CLIC = OUVRIR")

    def set_status(self, text, color=GREEN):
        self.status.config(text=text, fg=color)

    def refresh_list(self):
        self.records = list_records(self.cfg["output_dir"])
        self.rlist.set_items([(f"{d:%d/%m %H:%M}", steps, txt) for _, _, d, steps, txt in self.records])

    def _outside_click(self, e):
        # tout clic hors de la liste annule une confirmation en attente (la liste gere ses propres clics)
        if e.widget is not self.rlist.canvas:
            self.rlist.cancel_confirm()
        if e.widget is not self.btn_gen:
            self.cancel_gen_confirm()

    def cancel_gen_confirm(self):
        if self.gen_confirm:
            self.gen_confirm = False
            self.btn_gen.configure_button(text="GENERATE IA DOC", color=GREEN)
            self.set_status("ENVOI ANNULE", GREEN)

    def delete_record(self, i):
        if self.busy or self.gen_busy:
            self.set_status("SUPPRESSION IMPOSSIBLE PENDANT UNE TACHE", YELLOW)
            return
        if not 0 <= i < len(self.records):
            return
        name, path = self.records[i][0], self.records[i][1]
        root = os.path.realpath(self.cfg["output_dir"])
        # garde-fous : uniquement un dossier capture_* reel, enfant direct du dossier des records
        if (os.path.islink(path) or os.path.dirname(os.path.realpath(path)) != root
                or not name.startswith("capture_") or not os.path.isdir(path)):
            log.warning("suppression refusee: %s", name)
            self.set_status("SUPPRESSION REFUSEE (DOSSIER NON STANDARD)", RED)
            return
        try:
            shutil.rmtree(path)
        except OSError as e:
            log.warning("suppression echouee: %s: %r", name, e)
            self.set_status(f"SUPPRESSION ECHOUEE: {e.strerror or 'ERREUR'}"[:60], RED)
        else:
            log.info("record supprime: %s", name)
            self.set_status(f"RECORD SUPPRIME: {name}"[:60], GREEN)
        self.refresh_list()

    def open_record(self, i):
        if 0 <= i < len(self.records):
            os.startfile(self.records[i][1])

    # ---- generation IA
    def generate_doc(self):
        if self.busy or self.gen_busy:
            return
        sel = self.rlist.selected
        if sel is None or sel >= len(self.records):
            self.set_status("SELECTIONNE UN RECORD DANS LA LISTE", YELLOW)
            return
        name, folder, _, steps, _ = self.records[sel]
        url, model, key = self.cfg["ai_base_url"], self.cfg["ai_model"], docgen.get_key()
        host = urlparse(url).hostname or "?"
        local = host in ("localhost", "127.0.0.1", "::1")
        if not key and not local:
            self.set_status("CONFIGURE L'IA DANS SETTINGS (CLE)", YELLOW)
            return
        if steps == 0:
            self.set_status("CE RECORD N'A AUCUNE CAPTURE", YELLOW)
            return
        if not local and not self.gen_confirm:  # 1er clic : le bouton devient CONFIRM
            self.gen_confirm = True
            self.btn_gen.configure_button(text="CONFIRM", color=RED)
            self.set_status(f"{steps} CAPTURE(S) + TEXTE SERONT ENVOYES A {host}. CONFIRM = ENVOYER, CLIC AILLEURS = ANNULER", YELLOW)
            return
        self.gen_confirm = False
        self.gen_busy = True
        self.btn_gen.configure_button(text="GENERATION...", color=PANEL, enabled=False)
        self.set_status("PREPARATION...", YELLOW)

        def work():
            try:
                res = docgen.generate_doc(folder, url, model, key, lambda m: self.events.put(("aistatus", m)))
                self.events.put(("aidone", res))
            except docgen.DocError as e:
                self.events.put(("aierror", str(e)))
            except Exception as e:  # erreur inattendue : on la montre, on ne plante pas
                self.events.put(("aierror", f"ERREUR: {type(e).__name__}"))

        threading.Thread(target=work, daemon=True).start()

    def gen_finished(self):
        self.gen_busy = False
        self.btn_gen.configure_button(text="GENERATE IA DOC", color=GREEN, enabled=True)

    # ---- enregistrement
    def toggle_record(self):
        if self.recorder and self.recorder.recording:
            self.recorder.stop()
            self.btn_rec.configure_button(text="...", color=PANEL, enabled=False)
            self.set_status("ARRET...", YELLOW)
            return
        if self.busy or self.gen_busy:
            return
        if self.cfg["mode"] == "key" and not self.cfg["vk"]:
            self.set_status("CHOISIS UNE TOUCHE DANS SETTINGS", YELLOW)
            return
        try:
            os.makedirs(self.cfg["output_dir"], exist_ok=True)
            self.recorder = Recorder(
                self.cfg["output_dir"], self.cfg["mode"], self.cfg["vk"],
                on_event=lambda kind, v: self.events.put((kind, v)),
                on_done=lambda folder: self.events.put(("done", folder)),
            )
            self.recorder.start()
        except Exception as e:
            self.recorder = None
            self.sign.hide()
            self.set_status(f"ERREUR: {e}"[:48], RED)
            return
        self.busy = True
        self.steps = 0
        self.t0 = time.time()
        self.btn_rec.configure_button(text="STOP", color=GREEN)
        self.btn_set.configure_button(enabled=False)
        self.root.iconify()  # la fenetre ne doit pas apparaitre dans les captures
        self.sign.show()  # enseigne ON AIR (legere, transparente)

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "step":
                    self.steps = value
                elif kind == "stopped":
                    self.sign.hide()
                elif kind == "status":
                    self.restore_window()
                    self.btn_rec.configure_button(text="...", color=PANEL, enabled=False)
                    self.set_status(value, YELLOW)
                elif kind == "aistatus":
                    self.set_status(value, YELLOW)
                elif kind == "aidone":
                    doc, sens = value
                    self.gen_finished()
                    pkg = os.path.basename(os.path.dirname(doc))
                    if sens:
                        self.set_status(f"{pkg} CREE. DONNEES SENSIBLES: LIRE {os.path.basename(sens)}", YELLOW)
                    else:
                        self.set_status(f"{pkg} CREE", GREEN)
                    self.refresh_list()
                    os.startfile(os.path.dirname(doc))
                elif kind == "aierror":
                    log.warning("generation IA echouee: %s", value)
                    self.gen_finished()
                    self.set_status(value[:120], RED)
                elif kind == "aitest":
                    if self.dialog and self.dialog.win.winfo_exists():
                        self.dialog.test_done(*value)
                elif kind == "key":
                    if self.dialog and self.dialog.win.winfo_exists():
                        self.dialog.key_done(value)
                elif kind == "done":
                    self.sign.hide()
                    self.restore_window()
                    self.busy = False
                    self.recorder = None
                    self.btn_rec.configure_button(text="RECORD", color=RED, enabled=True)
                    self.btn_set.configure_button(enabled=True)
                    self.set_status(f"TERMINE: {os.path.basename(value)}"[:48], GREEN)
                    self.refresh_list()
                    if self.closing:
                        self.finish_close()
                        return
        except queue.Empty:
            pass
        if self.recorder and self.recorder.recording:
            sec = int(time.time() - self.t0)
            self.set_status(f"REC {sec // 60:02d}:{sec % 60:02d}  {self.steps} ETAPES  ECHAP=STOP", RED)
        self.root.after(200, self.poll)

    def restore_window(self):
        if self.root.state() == "iconic":
            self.root.deiconify()
            self.root.lift()
            self.btn_rec.configure_button(text="...", color=PANEL, enabled=False)

    # ---- settings
    def open_settings(self):
        if self.busy:
            return
        self.dialog = SettingsDialog(self)

    def on_close(self):
        if self.busy:  # ne pas perdre le record : on ferme quand tout est ecrit
            self.closing = True
            if self.recorder and self.recorder.recording:
                self.recorder.stop()
            self.set_status("FERMETURE APRES SAUVEGARDE...", YELLOW)
            return
        self.finish_close()

    def finish_close(self):
        self.sign.hide()
        self.root.destroy()
        os._exit(0)  # tue les threads de listeners restants


class SettingsDialog:
    def __init__(self, app):
        self.app = app
        self.cfg = dict(app.cfg)
        self.win = tk.Toplevel(app.root)
        w = self.win
        w.title("SETTINGS")
        w.configure(bg=BG)
        h = min(900, w.winfo_screenheight() - 90)
        w.geometry(f"480x{h}")
        w.resizable(False, False)
        w.transient(app.root)
        w.grab_set()
        f = app.f_s

        foot = tk.Frame(w, bg=BG)  # empaquete en premier : toujours visible meme si la fenetre est courte
        foot.pack(side="bottom", fill="x", padx=20, pady=14)
        PixelButton(foot, "SAUVER", self.save, f, w=130, h=36, color=GREEN).pack(side="left")
        PixelButton(foot, "ANNULER", w.destroy, f, w=130, h=36, color=PANEL).pack(side="right")

        tk.Label(w, text="SETTINGS", font=app.f_l, bg=BG, fg=YELLOW).pack(pady=(12, 6))

        # declencheur
        tk.Label(w, text="DECLENCHER UNE CAPTURE AVEC :", font=f, bg=BG, fg=TEXT, anchor="w").pack(fill="x", padx=20)
        row = tk.Frame(w, bg=BG)
        row.pack(fill="x", padx=20, pady=8)
        self.b_click = PixelButton(row, "CLIC", lambda: self.set_mode("click"), f, w=130, h=36)
        self.b_click.pack(side="left")
        self.b_key = PixelButton(row, "TOUCHE", lambda: self.set_mode("key"), f, w=130, h=36)
        self.b_key.pack(side="left", padx=14)

        self.key_btn = PixelButton(w, "", self.choose_key, f, w=290, h=36, color=BLUE)
        self.key_btn.pack(anchor="w", padx=20)
        tk.Label(w, text="(ECHAP = ARRET, NON ASSIGNABLE)", font=f, bg=BG, fg=DIM).pack(anchor="w", padx=20, pady=(6, 14))

        # dossier
        tk.Label(w, text="DOSSIER DES RECORDS :", font=f, bg=BG, fg=TEXT, anchor="w").pack(fill="x", padx=20)
        self.dir_label = tk.Label(w, text="", font=f, bg=PANEL, fg=CYAN, anchor="w", padx=8, pady=8, wraplength=410, justify="left")
        self.dir_label.pack(fill="x", padx=20, pady=8)
        PixelButton(w, "PARCOURIR", self.choose_dir, f, w=180, h=36).pack(anchor="w", padx=20)

        # logs
        tk.Label(w, text="DOSSIER DES LOGS :", font=f, bg=BG, fg=TEXT, anchor="w").pack(fill="x", padx=20, pady=(14, 0))
        self.log_label = tk.Label(w, text="", font=f, bg=PANEL, fg=CYAN, anchor="w", padx=8, pady=8, wraplength=410, justify="left")
        self.log_label.pack(fill="x", padx=20, pady=6)
        row3 = tk.Frame(w, bg=BG)
        row3.pack(fill="x", padx=20)
        PixelButton(row3, "PARCOURIR", self.choose_log_dir, f, w=150, h=34).pack(side="left")
        PixelButton(row3, "OUVRIR", self.open_log_dir, f, w=110, h=34, color=PANEL).pack(side="left", padx=12)
        PixelButton(row3, "DEFAUT", self.default_log_dir, f, w=110, h=34, color=PANEL).pack(side="left")

        # IA
        tk.Label(w, text="IA (DOC AUTOMATIQUE) :", font=f, bg=BG, fg=TEXT, anchor="w").pack(fill="x", padx=20, pady=(18, 4))
        self.e_url = self._entry(w, "ADRESSE API (COMPATIBLE OPENAI)", self.cfg["ai_base_url"])
        self.e_model = self._entry(w, "MODELE", self.cfg["ai_model"])
        self.e_key = self._entry(w, "CLE API (GARDEE DANS WINDOWS)", "", secret=True)
        self.key_info = tk.Label(w, text="", font=f, bg=BG, fg=DIM, anchor="w")
        self.key_info.pack(fill="x", padx=20, pady=(4, 6))
        self.clear_key = False
        row2 = tk.Frame(w, bg=BG)
        row2.pack(fill="x", padx=20, pady=4)
        PixelButton(row2, "GEMINI", self.preset_gemini, f, w=100, h=34, color=PANEL).pack(side="left")
        PixelButton(row2, "TESTER", self.test_ai, f, w=100, h=34, color=BLUE).pack(side="left", padx=12)
        PixelButton(row2, "EFFACER CLE", self.erase_key, f, w=150, h=34, color=PANEL).pack(side="left")
        row2b = tk.Frame(w, bg=BG)
        row2b.pack(fill="x", padx=20, pady=4)
        PixelButton(row2b, "MODELE SUIVANT", self.next_model, f, w=210, h=34, color=PANEL).pack(side="left")
        tk.Label(row2b, text="(APRES TESTER)", font=f, bg=BG, fg=DIM).pack(side="left", padx=10)
        self.models = []
        self.ai_status = tk.Label(w, text="", font=f, bg=BG, fg=DIM, anchor="w", justify="left", wraplength=430)
        self.ai_status.pack(fill="x", padx=20, pady=(8, 0))


        self.refresh()

    def _entry(self, parent, label, value, secret=False):
        tk.Label(parent, text=label, font=self.app.f_s, bg=BG, fg=DIM, anchor="w").pack(fill="x", padx=20, pady=(6, 2))
        e = tk.Entry(
            parent, font=self.app.f_s, bg=PANEL, fg=TEXT, insertbackground=YELLOW, relief="flat",
            highlightthickness=2, highlightbackground=DARK, highlightcolor=YELLOW, show="*" if secret else "",
        )
        e.insert(0, value)
        e.pack(fill="x", padx=20, ipady=6)
        return e

    def preset_gemini(self):
        for e, v in ((self.e_url, GEMINI_URL), (self.e_model, GEMINI_MODEL)):
            e.delete(0, "end")
            e.insert(0, v)

    def erase_key(self):
        self.clear_key = True
        self.e_key.delete(0, "end")
        self.refresh()

    def test_ai(self):
        url, typed = self.e_url.get().strip(), self.e_key.get().strip()
        key = typed or ("" if self.clear_key else docgen.get_key())
        self.ai_status.config(text="TEST EN COURS...", fg=YELLOW)

        def work():
            try:
                models = docgen.list_models(url, key)
                log.info("test IA ok: %d modeles", len(models))
                self.app.events.put(("aitest", (True, f"OK: {len(models)} MODELES DISPONIBLES", models)))
            except docgen.DocError as e:
                log.warning("test IA echoue: %s", e)
                self.app.events.put(("aitest", (False, str(e), [])))
            except Exception as e:
                self.app.events.put(("aitest", (False, f"ERREUR: {type(e).__name__}", [])))

        threading.Thread(target=work, daemon=True).start()

    def test_done(self, ok, msg, models=None):
        self.ai_status.config(text=msg[:110], fg=GREEN if ok else RED)
        if models:
            self.models = models

    def next_model(self):
        if not self.models:
            self.ai_status.config(text="CLIQUE D'ABORD SUR TESTER", fg=YELLOW)
            return
        cur = self.e_model.get().strip()
        nxt = self.models[(self.models.index(cur) + 1) % len(self.models)] if cur in self.models else self.models[0]
        self.e_model.delete(0, "end")
        self.e_model.insert(0, nxt)
        self.ai_status.config(text=f"{self.models.index(nxt) + 1}/{len(self.models)} - PENSE A SAUVER", fg=DIM)

    def refresh(self):
        has = bool(docgen.get_key()) and not self.clear_key
        self.key_info.config(text="CLE: ENREGISTREE (LAISSE VIDE = GARDER)" if has else "CLE: AUCUNE", fg=GREEN if has else DIM)
        click = self.cfg["mode"] == "click"
        self.b_click.configure_button(color=YELLOW if click else PANEL, enabled=True)
        self.b_click.fg = DARK if click else TEXT
        self.b_key.configure_button(color=PANEL if click else YELLOW, enabled=True)
        self.b_key.fg = TEXT if click else DARK
        self.b_click._draw()
        self.b_key._draw()
        name = self.cfg["key_name"] or "AUCUNE"
        self.key_btn.configure_button(text=f"TOUCHE: [{name}]  CHANGER", enabled=not click)
        self.dir_label.config(text=self.cfg["output_dir"])
        self.log_label.config(text=self.cfg["log_dir"])

    def set_mode(self, mode):
        self.cfg["mode"] = mode
        self.refresh()

    def choose_key(self):
        self.key_btn.configure_button(text="APPUIE SUR UNE TOUCHE...", color=RED)

        def work():
            res = capture_key_name(timeout=15)
            self.app.events.put(("key", res))

        threading.Thread(target=work, daemon=True).start()

    def key_done(self, res):
        if not self.win.winfo_exists():
            return
        if res:
            self.cfg["vk"], self.cfg["key_name"] = res
        self.key_btn.color = BLUE
        self.refresh()

    def choose_dir(self):
        d = filedialog.askdirectory(parent=self.win, initialdir=self.cfg["output_dir"])
        if d and not os.path.normpath(d).startswith("\\\\"):  # refuse les chemins reseau UNC
            self.cfg["output_dir"] = os.path.normpath(d)
            self.refresh()

    def choose_log_dir(self):
        d = filedialog.askdirectory(parent=self.win, initialdir=self.cfg["log_dir"] if os.path.isdir(self.cfg["log_dir"]) else None)
        if d and not os.path.normpath(d).startswith("\\\\"):  # refuse les chemins reseau UNC
            self.cfg["log_dir"] = os.path.normpath(d)
            self.refresh()

    def default_log_dir(self):
        self.cfg["log_dir"] = logs.default_log_dir()
        self.refresh()

    def open_log_dir(self):
        d = self.cfg["log_dir"]
        if os.path.isdir(d):
            os.startfile(d)
        else:
            self.ai_status.config(text="CE DOSSIER N'EXISTE PAS ENCORE", fg=YELLOW)

    def save(self):
        if self.cfg["mode"] == "key" and not self.cfg["vk"]:
            self.cfg["mode"] = "click"  # pas de touche choisie : retombe sur le clic
        self.cfg["ai_base_url"] = self.e_url.get().strip() or GEMINI_URL
        self.cfg["ai_model"] = self.e_model.get().strip() or GEMINI_MODEL
        typed = self.e_key.get().strip()
        try:
            if typed:
                docgen.set_key(typed)
            elif self.clear_key:
                docgen.set_key("")
        except Exception:
            self.app.set_status("CLE NON ENREGISTREE (GESTIONNAIRE WINDOWS)", RED)
        old_log_dir = self.app.cfg["log_dir"]
        self.app.cfg.update(self.cfg)
        if self.cfg["log_dir"] != old_log_dir:
            used, warn = logs.setup(self.cfg["log_dir"])
            if warn:
                self.app.set_status(warn, YELLOW)
        log.info("reglages sauvegardes mode=%s ia_hote=%s ia_modele=%s cle_modifiee=%s",
                 self.cfg["mode"], urlparse(self.cfg["ai_base_url"]).hostname, self.cfg["ai_model"],
                 "oui" if typed else ("effacee" if self.clear_key else "non"))
        if not save_config(self.app.cfg):
            self.app.set_status("REGLAGES NON SAUVES (DOSSIER PROTEGE)", YELLOW)
        self.app.update_hint()
        self.app.refresh_list()
        self.win.destroy()


def selftest():
    """Charge Whisper et transcrit 2 s de silence. Ecrit le resultat dans selftest.txt (a cote de l'appli)."""
    import numpy as np

    out = os.path.join(BASE_DIR, "selftest.txt")
    try:
        from faster_whisper import WhisperModel

        import recorder

        model = recorder._get_model(WhisperModel)
        segments, _ = model.transcribe(np.zeros(32000, dtype="float32"), language="fr")
        list(segments)
        msg, code = f"OK modele={recorder.model_source}", 0
    except Exception as e:
        msg, code = f"ECHEC {type(e).__name__}: {e}", 1
    with open(out, "w", encoding="utf-8") as f:
        f.write(msg + "\n")
    return code


def main():
    # .exe sans console : stdout/stderr valent None, ce qui fait planter les barres de progression
    # (telechargement du modele Whisper). On les redirige vers le vide.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    if "--selftest" in sys.argv:  # verification sans interface : le modele Whisper est-il utilisable ?
        raise SystemExit(selftest())
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # rendu pixel net, sans flou d'echelle Windows
    except Exception:
        pass
    App().root.mainloop()


if __name__ == "__main__":
    main()
