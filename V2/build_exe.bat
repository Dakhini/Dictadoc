@echo off
REM Construit DictaDoc_V2.exe : un seul fichier portable (V2\dist\DictaDoc_V2.exe), sans console.
REM Necessite Python 3.12 + pyinstaller (pip install pyinstaller) + les dependances de requirements.txt.
cd /d "%~dp0"
py -3.12 -m PyInstaller --noconfirm --onefile --windowed --name DictaDoc_V2 ^
  --distpath dist --workpath build --specpath build ^
  --add-data "%~dp0PressStart2P.ttf;." ^
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all sounddevice ^
  --collect-all onnxruntime --collect-binaries av ^
  --hidden-import keyring.backends.Windows --collect-submodules keyring ^
  --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 ^
  --paths "%~dp0." "%~dp0dictadoc_v2.py"
if not defined NOPAUSE pause
