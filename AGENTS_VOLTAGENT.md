# Agents VoltAgent pour DictaDoc

Source : `../VoltAgent/categories/` (dossier `Agents-IA/VoltAgent`).
Copie dans le projet : `.claude/agents/` (les `.md` sont chargés automatiquement par Claude Code).

Pour en récupérer un autre : `cp <categorie>/<agent>.md ../../Dictadoc/.claude/agents/` depuis `VoltAgent/categories/`.

## Agents installés

| Agent | Catégorie source | Utilité pour DictaDoc |
|---|---|---|
| `python-pro` | 02-language-specialists | Code Python de `capture_doc.py` / `capture_doc_touche.py` (typage, threads, audio) |
| `build-engineer` | 06-developer-experience | Build des `.exe` portables (PyInstaller, taille, temps de démarrage) |
| `debugger` | 04-quality-security | Bugs de capture, audio, hooks clavier/souris |
| `code-reviewer` | 04-quality-security | Revue de code avant commit |
| `test-automator` | 04-quality-security | Tests automatisés (logique pure, mocks audio/écran) |
| `qa-expert` | 04-quality-security | Plan de test manuel Windows (SmartScreen, multi-écrans, poste hors-ligne) |
| `security-auditor` | 04-quality-security | Données sensibles : captures d'écran, micro, écoute clavier, faux positifs antivirus |
| `documentation-engineer` | 06-developer-experience | README, `PROMPT_IA.md`, doc utilisateur |
| `dependency-manager` | 06-developer-experience | `requirements.txt`, mises à jour, vulnérabilités, poids du `.exe` |
| `ml-engineer` | 05-data-ai | Intégration Whisper local (choix du modèle, performances CPU, cache hors-ligne) |

## Autres agents du catalogue, utiles à l'occasion

| Agent | Catégorie source | Quand |
|---|---|---|
| `powershell-5.1-expert` | 02-language-specialists | Scripts `.bat` / PowerShell de lancement |
| `cli-developer` | 06-developer-experience | Si DictaDoc gagne des options en ligne de commande |
| `ai-engineer` | 05-data-ai | Génération de doc par IA (prompt, pipeline) |
| `accessibility-tester` | 04-quality-security | Si une interface graphique est ajoutée |
| `ui-ux-tester` | 04-quality-security | Idem |
| `api-documenter` | 07-specialized-domains | Si une API est exposée |
| `penetration-tester` | 04-quality-security | Test offensif poussé (accord préalable) |
