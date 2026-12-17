"""
docgen.py : generation de documentation.md par une IA via une API "compatible OpenAI"
(Gemini, Mistral, Groq, OpenRouter, Ollama, OpenAI...). Aucune dependance en plus : urllib.

Seul le contenu d'un record est envoye (captures reduites + steps.json + transcript.txt),
et uniquement quand l'utilisateur clique sur le bouton. Jamais l'audio.
"""

import base64
import io
import json
import logging
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

log = logging.getLogger("dictadoc")
KEY_SERVICE = "DictaDoc"
KEY_USER = "ai_api_key"
MAX_IMAGES = 40
MAX_IMAGE_WIDTH = 1280
RETRY_DELAYS = [5, 15, 30]  # secondes avant chaque nouvel essai (erreurs 5xx)

PROMPT = """Tu es rédacteur technique. Je te fournis l'enregistrement d'une procédure réalisée à l'écran :
- des captures d'écran numérotées (step_001.png, step_002.png, ...), prises dans l'ordre, une par action ;
- pour chaque capture : son numéro, son horodatage et le texte dit à voix haute à ce moment-là ;
- la transcription complète et horodatée de la narration.

Ta mission : rédiger la documentation pas à pas de cette procédure, en Markdown, en français.

PROCÉDURE
1. Lis les textes pour comprendre l'objectif et le déroulé.
2. Regarde chaque capture, dans l'ordre, pour voir ce qui est réellement à l'écran (menus, boutons, champs, valeurs).
3. Pour chaque étape, croise l'image avec la narration. Si les deux divergent, fie-toi à l'image pour les noms des éléments de l'interface et à la narration pour l'intention.

STRUCTURE DE LA RÉPONSE (obligatoire, dans cet ordre, avec ces marqueurs exacts)
FICHIER: <thème de la procédure en 2 à 5 mots collés en CamelCase, sans accents ni espaces ni ponctuation, ex. SauvegardeClusterSQL>
=== DONNEES SENSIBLES ===
<liste des données sensibles détectées, ou le mot Aucune>
=== DOCUMENTATION ===
<le document Markdown>

FORMAT DU DOCUMENT
- Un titre et une courte introduction (objectif de la procédure), déduits de la narration.
- Une section « Prérequis » uniquement si des prérequis sont mentionnés.
- Des étapes numérotées. Chaque étape : une phrase d'action à l'impératif (« Cliquez sur **Paramètres** »), le nom exact des éléments d'interface en gras, puis l'image au format ![Étape N](step_00N.png).
- Les explications ou mises en garde dites à voix haute vont dans une remarque sous l'étape (ligne commençant par « > Remarque : »).
- Fusionne les clics qui forment une seule action logique. Ignore les clics parasites sans effet visible.
- Si plusieurs captures sont fusionnées dans une étape, intègre chacune d'elles.
- Termine par une section « À vérifier ».

RÈGLES
- Ne rien inventer. Si un point n'est ni visible à l'écran ni dit à voix haute, ne le déduis pas : note-le dans « À vérifier ».
- La transcription automatique contient des erreurs : corrige-les d'après ce qui est affiché à l'écran.
- Données sensibles : repère les données personnelles ou secrets visibles sur les captures (mots de passe, noms, adresses e-mail, identifiants, noms de serveurs ou d'URL internes, jetons). Dans la section DONNEES SENSIBLES, indique pour chacune la capture concernée et ce qui est visible. Ne recopie jamais un mot de passe ou un secret, ni dans cette section, ni dans le document : le document doit pouvoir être partagé tel quel.
- Si une capture est illisible ou manquante, dis-le au lieu de supposer son contenu.
- Réponds uniquement avec la structure ci-dessus, sans phrase d'introduction ni bloc de code englobant."""


class DocError(Exception):
    """Erreur lisible par l'utilisateur."""


class RetryableError(DocError):
    """Erreur serveur temporaire (surcharge, indisponibilite) : on peut reessayer."""


# ---------------------------------------------------------------------- cle API
def get_key():
    try:
        import keyring

        return keyring.get_password(KEY_SERVICE, KEY_USER) or ""
    except Exception:
        return ""


def set_key(value):
    """Enregistre (ou efface si vide) la cle dans le gestionnaire d'identifiants Windows."""
    import keyring

    if value:
        keyring.set_password(KEY_SERVICE, KEY_USER, value)
    else:
        try:
            keyring.delete_password(KEY_SERVICE, KEY_USER)
        except Exception:
            pass


# ---------------------------------------------------------------------- HTTP
def _check_url(base):
    u = urlparse(base)
    local = u.hostname in ("localhost", "127.0.0.1", "::1")
    if u.scheme != "https" and not (u.scheme == "http" and local):
        raise DocError("ADRESSE: HTTPS OBLIGATOIRE (SAUF LOCALHOST)")
    if not u.hostname:
        raise DocError("ADRESSE INVALIDE")
    return base.rstrip("/")


def _request(url, key, payload=None, timeout=300):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:  # message d'erreur du serveur, utile pour comprendre (modele inconnu, quota...)
            body = json.loads(e.read().decode("utf-8", "replace"))
            body = body[0] if isinstance(body, list) and body else body
            detail = str(body.get("error", {}).get("message", ""))[:110]
        except Exception:
            pass
        if e.code in (500, 502, 503, 504):
            raise RetryableError(f"HTTP {e.code}: SERVICE SURCHARGE. {detail}".strip())
        hints = {401: "CLE REFUSEE", 403: "ACCES REFUSE", 404: "ADRESSE/MODELE INTROUVABLE",
                 429: "QUOTA ATTEINT, REESSAIE PLUS TARD", 413: "ENVOI TROP VOLUMINEUX"}
        raise DocError(f"HTTP {e.code}: {hints.get(e.code, 'ERREUR SERVEUR')} {detail}".strip())
    except urllib.error.URLError as e:
        raise DocError(f"CONNEXION IMPOSSIBLE: {e.reason}"[:60])
    except (TimeoutError, OSError):
        raise DocError("DELAI DEPASSE")
    except ValueError:
        raise DocError("REPONSE ILLISIBLE")


_NOT_CHAT = ("tts", "embed", "image", "imagen", "veo", "aqa", "audio", "live", "robotics", "whisper", "moderation")


def list_models(base_url, key):
    """Liste les modeles proposes (adresse + cle verifiees, rien d'autre n'est envoye).
    Garde ceux utilisables pour du texte/image, sans le prefixe 'models/'."""
    base = _check_url(base_url)
    res = _request(base + "/models", key, timeout=30)
    ids = [m.get("id", "") for m in res.get("data", [])] if isinstance(res, dict) else []
    ids = [i.split("/", 1)[1] if i.startswith("models/") else i for i in ids if i]
    return sorted(i for i in ids if not any(w in i.lower() for w in _NOT_CHAT))


# ---------------------------------------------------------------------- generation
def _image_part(path):
    from PIL import Image

    with Image.open(path) as im:
        im = im.convert("RGB")
        if im.width > MAX_IMAGE_WIDTH:
            im = im.resize((MAX_IMAGE_WIDTH, round(im.height * MAX_IMAGE_WIDTH / im.width)))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=75)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}


def generate_doc(folder, base_url, model, key, on_progress=None):
    """Genere folder/documentation.md. Renvoie le chemin. Leve DocError en cas de probleme."""
    base = _check_url(base_url)
    if not model:
        raise DocError("MODELE NON RENSEIGNE")
    steps_path = os.path.join(folder, "steps.json")
    try:
        with open(steps_path, encoding="utf-8") as f:
            steps = json.load(f)
    except (OSError, ValueError):
        raise DocError("STEPS.JSON ILLISIBLE")
    steps = [s for s in steps if os.path.isfile(os.path.join(folder, s.get("screenshot", "")))]
    if not steps:
        raise DocError("AUCUNE CAPTURE DANS CE RECORD")
    if len(steps) > MAX_IMAGES:
        raise DocError(f"TROP DE CAPTURES ({len(steps)} > {MAX_IMAGES})")

    content = [{"type": "text", "text": "Voici les étapes enregistrées, dans l'ordre."}]
    for i, s in enumerate(steps, 1):
        if on_progress:
            on_progress(f"PREPARATION {i}/{len(steps)}")
        txt = s.get("narration", "").strip() or "(rien de dit à ce moment)"
        content.append({"type": "text", "text": f"{s['screenshot']} (à {s['timestamp']}s) - narration : {txt}"})
        content.append(_image_part(os.path.join(folder, s["screenshot"])))
    tr = os.path.join(folder, "transcript.txt")
    if os.path.isfile(tr):
        with open(tr, encoding="utf-8") as f:
            content.append({"type": "text", "text": "Transcription complète :\n" + f.read()})

    if on_progress:
        on_progress("ENVOI A L'IA... (1 A 2 MIN)")
    log.info("generation IA: hote=%s modele=%s captures=%d", urlparse(base).hostname, model, len(steps))
    payload = {"model": model, "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": content}]}
    for attempt, wait in enumerate(RETRY_DELAYS + [None]):
        try:
            res = _request(base + "/chat/completions", key, payload)
            break
        except RetryableError as e:
            log.warning("generation IA: %s (essai %d)", e, attempt + 1)
            if wait is None:
                raise DocError(f"{e} ESSAIE UN AUTRE MODELE OU PLUS TARD"[:120])
            for left in range(wait, 0, -1):
                if on_progress:
                    on_progress(f"SERVICE OCCUPE, NOUVEL ESSAI {attempt + 1}/{len(RETRY_DELAYS)} DANS {left}s")
                time.sleep(1)
            if on_progress:
                on_progress("NOUVEL ESSAI...")
    try:
        md = res["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, AttributeError):
        raise DocError("REPONSE IA VIDE OU INATTENDUE")
    if not md:
        raise DocError("REPONSE IA VIDE")
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```$", md, re.S)  # retire un bloc de code englobant
    if m:
        md = m.group(1).strip()

    theme, sensitive, doc = _split_answer(md)
    name = "DICTADOC-" + theme if theme else "DICTADOC-Documentation"

    # Dossier a partager : <nom>/<nom>.md + <nom>/images/ (uniquement les captures citees)
    pkg = _free_dir(os.path.dirname(os.path.abspath(folder)), name)
    os.makedirs(pkg)
    cited = sorted(set(re.findall(r"step_\d{3}\.png", doc)))
    cited = [c for c in cited if os.path.isfile(os.path.join(folder, c))]
    if cited:
        os.makedirs(os.path.join(pkg, "images"))
        for c in cited:
            shutil.copy2(os.path.join(folder, c), os.path.join(pkg, "images", c))
        doc = re.sub(r"(?<![\w/])(step_\d{3}\.png)", r"images/\1", doc)
    out = os.path.join(pkg, os.path.basename(pkg) + ".md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc + "\n")

    # Donnees sensibles : restent dans le dossier de capture, hors du dossier a partager
    sens_path = None
    if sensitive and not re.match(r"^\W*aucune?\b", sensitive, re.I):
        sens_path = _free_path(folder, os.path.basename(pkg) + "_DONNEES-SENSIBLES.md")
        with open(sens_path, "w", encoding="utf-8") as f:
            f.write("# Données sensibles détectées - NE PAS DIFFUSER\n\n" + sensitive + "\n")
    log.info("generation IA ok: %d caracteres, dossier=%s, images=%d, sensibles=%s", len(doc),
             os.path.basename(pkg), len(cited), "oui" if sens_path else "non")
    return out, sens_path


def _split_answer(md):
    """Separe la reponse en (theme, donnees_sensibles, documentation). Tolerant : si les marqueurs
    manquent, tout est traite comme documentation."""
    theme = ""
    m = re.match(r"^\s*FICHIER\s*:\s*([^\n]+)\n", md)
    if m:
        theme = re.sub(r"[^A-Za-z0-9]", "", m.group(1))[:40]
        md = md[m.end():]
    m = re.search(r"===\s*DONNEES SENSIBLES\s*===\s*\n(.*?)\n\s*===\s*DOCUMENTATION\s*===\s*\n(.*)\Z", md, re.S)
    if m:
        return theme, m.group(1).strip(), m.group(2).strip()
    return theme, "", re.sub(r"^\s*===[^\n]*===\s*\n", "", md).strip()


def _free_dir(parent, name):
    """Nom de dossier libre : ajoute -2, -3... si un dossier du meme nom existe."""
    path, n = os.path.join(parent, name), 2
    while os.path.exists(path):
        path = os.path.join(parent, f"{name}-{n}")
        n += 1
    return path


def _free_path(folder, name):
    """Evite d'ecraser un document existant : ajoute -2, -3... si besoin."""
    root, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{root}-{n}{ext}")
        n += 1
    return path
