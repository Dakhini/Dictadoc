@echo off
REM Construit DictaDoc_V2_Autonome.exe : portable ET autonome (modele Whisper "small" embarque, aucun telechargement).
REM Prerequis : dossier modele_whisper\ present dans V2 (config.json, model.bin, tokenizer.json, vocabulary.txt).
REM   py -3.12 -c "from huggingface_hub import snapshot_download as s; s('Systran/faster-whisper-small', local_dir='modele_whisper', allow_patterns=['config.json','model.bin','tokenizer.json','vocabulary.*','preprocessor_config.json'])"
cd /d "%~dp0"
py -3.12 -m PyInstaller --noconfirm --onefile --windowed --name DictaDoc_V2_Autonome ^
  --distpath dist --workpath build_auto --specpath build_auto ^
  --add-data "%~dp0PressStart2P.ttf;." --add-data "%~dp0modele_whisper;modele_whisper" ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all sounddevice ^
  --collect-all onnxruntime --collect-binaries av ^
  --hidden-import keyring.backends.Windows --collect-submodules keyring ^
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 ^
  --paths "%~dp0." "%~dp0dictadoc_v2.py"
if not defined NOPAUSE pause
