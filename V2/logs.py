"""
logs.py : journal de DictaDoc V2 (fichier dictadoc.log, rotation 1 Mo x 3).

On y consigne les evenements et les erreurs (demarrage, debut/fin de record, transcription,
generation IA, reglages). Jamais : frappes clavier, texte de la narration, contenu des captures,
cle API. Les modules utilisent logging.getLogger("dictadoc").
"""

import logging
import os
from logging.handlers import RotatingFileHandler

from recorder import BASE_DIR

NAME = "dictadoc"
FILE = "dictadoc.log"
_log = logging.getLogger(NAME)
_log.setLevel(logging.INFO)
_log.propagate = False


def default_log_dir():
    return os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Dictadoc")


def fallback_log_dir():
    return os.path.join(BASE_DIR, "logs")


def setup(log_dir):
    """Active le journal dans log_dir. Si ce dossier n'est pas utilisable, bascule sur
    <application>/logs. Renvoie (dossier_utilise, avertissement_ou_None)."""
    for h in list(_log.handlers):
        _log.removeHandler(h)
        h.close()
    warning = None
    for candidate in (log_dir, fallback_log_dir()):
        try:
            os.makedirs(candidate, exist_ok=True)
            handler = RotatingFileHandler(
                os.path.join(candidate, FILE), maxBytes=1_000_000, backupCount=3, encoding="utf-8"
            )
        except OSError:
            warning = "DOSSIER DE LOGS INUTILISABLE, REPLI SUR LOGS/ DE L'APPLI"
            continue
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
        _log.addHandler(handler)
        if candidate != log_dir:
            _log.warning("dossier de logs %s inutilisable, repli ici", log_dir)
        else:
            warning = None
        return candidate, warning
    _log.addHandler(logging.NullHandler())  # aucun emplacement possible : on n'ecrit nulle part
    return None, "AUCUN DOSSIER DE LOGS UTILISABLE"
